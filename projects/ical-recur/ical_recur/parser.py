"""Unfold and parse a single VCALENDAR into events and timezones."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ical_recur.errors import ICalError, UnknownTimezoneError
from ical_recur.expand import absolute_duration
from ical_recur.models import Calendar, Event, RDate, RecurrenceOverride
from ical_recur.rrule import parse_rrule
from ical_recur.tz import Observance, VTimeZone
from ical_recur.values import is_date_value, parse_date_or_datetime, parse_duration, parse_offset, unescape_text


def parse(text: str) -> Calendar:
    """Parse one iCalendar object and return its events and embedded zones.

    A stream of several VCALENDAR objects is merged in order. A VEVENT that
    carries RECURRENCE-ID is not its own event. It is attached to the first
    VEVENT with the same UID so expand() can replace that one instance.
    """

    roots = _parse_components(unfold(text))
    calendars = [root for root in roots if root["name"] == "VCALENDAR"]
    if not calendars:
        raise ICalError("Input does not contain a VCALENDAR component")

    calendar = Calendar()
    pending: list[tuple[dict, object]] = []
    for root in calendars:
        zones = [_build_timezone(child) for child in root["children"] if child["name"] == "VTIMEZONE"]
        for zone in zones:
            calendar.timezones[zone.key] = zone
        lookup = _tz_lookup(calendar.timezones)
        for child in root["children"]:
            if child["name"] != "VEVENT":
                continue
            if _first(child, "RECURRENCE-ID") is not None:
                pending.append((child, lookup))
                continue
            calendar.events.append(_build_event(child, lookup))
    for child, lookup in pending:
        _attach_override(calendar.events, child, lookup)
    return calendar


def unfold(text: str) -> list[str]:
    """Unfold RFC 5545 content lines.

    A line break followed by a single space or tab is removed, together with
    that one whitespace character.
    """

    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in text.split("\n"):
        if line == "":
            continue
        if lines and line[0] in (" ", "\t"):
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def parse_content_line(line: str) -> tuple[str, dict[str, str], str]:
    """Split one unfolded content line into name, parameters, and value."""

    in_quote = False
    colon = -1
    for index, char in enumerate(line):
        if char == '"':
            in_quote = not in_quote
        elif char == ":" and not in_quote:
            colon = index
            break
    if colon < 0:
        raise ICalError(f"Invalid content line (missing ':'): {line!r}")

    left = line[:colon]
    value = line[colon + 1 :]
    tokens: list[str] = []
    buffer: list[str] = []
    in_quote = False
    for char in left:
        if char == '"':
            in_quote = not in_quote
            buffer.append(char)
        elif char == ";" and not in_quote:
            tokens.append("".join(buffer))
            buffer = []
        else:
            buffer.append(char)
    tokens.append("".join(buffer))
    if not tokens or not tokens[0].strip():
        raise ICalError(f"Invalid content line: {line!r}")

    name = tokens[0].strip().upper()
    params: dict[str, str] = {}
    for token in tokens[1:]:
        if not token.strip():
            continue
        if "=" not in token:
            raise ICalError(f"Invalid parameter {token!r}")
        key, raw = token.split("=", 1)
        key = key.strip().upper()
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            raw = raw[1:-1]
        params[key] = raw
    return name, params, value


def _parse_components(lines: list[str]) -> list[dict]:
    roots: list[dict] = []
    stack: list[dict] = []
    for line in lines:
        name, params, value = parse_content_line(line)
        if name == "BEGIN":
            component = {"name": value.strip().upper(), "props": [], "children": []}
            if stack:
                stack[-1]["children"].append(component)
            else:
                roots.append(component)
            stack.append(component)
        elif name == "END":
            ended = value.strip().upper()
            if not stack or stack[-1]["name"] != ended:
                raise ICalError(f"Mismatched END:{value.strip()}")
            stack.pop()
        else:
            if not stack:
                raise ICalError(f"Property {name} appears outside a component")
            stack[-1]["props"].append((name, params, value))
    if stack:
        raise ICalError(f"Unclosed component {stack[-1]['name']}")
    return roots


def _build_timezone(component: dict) -> VTimeZone:
    tzid = _text(_require(component, "TZID"))
    observances: list[Observance] = []
    for child in component["children"]:
        if child["name"] not in {"STANDARD", "DAYLIGHT"}:
            continue
        observances.append(_build_observance(child))
    if not observances:
        raise ICalError(f"VTIMEZONE {tzid!r} has no STANDARD or DAYLIGHT component")
    return VTimeZone(tzid, observances)


def _build_observance(component: dict) -> Observance:
    raw_name, params, value = _require(component, "DTSTART")
    del raw_name
    if params.get("TZID"):
        raise ICalError("VTIMEZONE DTSTART must not have a TZID")
    dtstart = parse_date_or_datetime(value, params, None)
    if not isinstance(dtstart, datetime) or dtstart.tzinfo is not None:
        raise ICalError("VTIMEZONE DTSTART must be a floating local DATE-TIME")
    offset_from = parse_offset(_value(_require(component, "TZOFFSETFROM")))
    offset_to = parse_offset(_value(_require(component, "TZOFFSETTO")))
    rules = tuple(parse_rrule(item[2], parse_until=_parse_until) for item in _all(component, "RRULE"))
    rdates: list[datetime] = []
    for _name, rparams, rvalue in _all(component, "RDATE"):
        for item in _split_datetime_list(rvalue, rparams, None):
            if not isinstance(item, datetime) or item.tzinfo is not None:
                raise ICalError("VTIMEZONE RDATE values must be floating local DATE-TIME")
            rdates.append(item)
    tzname_prop = _first(component, "TZNAME")
    tzname = unescape_text(tzname_prop[2]) if tzname_prop else None
    return Observance(component["name"], dtstart, offset_from, offset_to, rules, tuple(rdates), tzname)


def _build_event(component: dict, lookup) -> Event:
    start_prop = _require(component, "DTSTART")
    dtstart = parse_date_or_datetime(start_prop[2], start_prop[1], lookup)
    summary_prop = _first(component, "SUMMARY")
    uid_prop = _first(component, "UID")
    summary = unescape_text(summary_prop[2]) if summary_prop else None
    uid = unescape_text(uid_prop[2]) if uid_prop else None
    tzid = start_prop[1].get("TZID")

    nominal = None
    exact = timedelta(0)
    duration_prop = _first(component, "DURATION")
    end_prop = _first(component, "DTEND")
    if end_prop is not None:
        dtend = parse_date_or_datetime(end_prop[2], end_prop[1], lookup)
        exact = absolute_duration(dtstart, dtend)
    elif duration_prop is not None:
        nominal = parse_duration(duration_prop[2])
    elif is_date_value(dtstart):
        exact = timedelta(days=1)
    else:
        exact = timedelta(0)

    rules = [parse_rrule(item[2], parse_until=_parse_until) for item in _all(component, "RRULE")]
    rdates: list[RDate] = []
    for _name, params, value in _all(component, "RDATE"):
        rdates.extend(_parse_rdates(value, params, lookup))
    exdates = []
    for _name, params, value in _all(component, "EXDATE"):
        exdates.extend(_split_datetime_list(value, params, lookup))

    return Event(
        uid=uid,
        summary=summary,
        dtstart=dtstart,
        rrules=rules,
        rdates=rdates,
        exdates=exdates,
        nominal_duration=nominal,
        exact_duration=exact,
        tzid=tzid,
    )


def _attach_override(events: list[Event], component: dict, lookup) -> None:
    """Bind a RECURRENCE-ID component to the first master with the same UID."""

    uid_prop = _first(component, "UID")
    uid = unescape_text(uid_prop[2]) if uid_prop else None
    if uid is None:
        return
    master = next((event for event in events if event.uid == uid), None)
    if master is None:
        return
    master.overrides.append(_build_override(component, lookup))


def _build_override(component: dict, lookup) -> RecurrenceOverride:
    """Read SUMMARY, DTEND, and STATUS from one exception VEVENT."""

    _rid_name, rid_params, rid_value = _require(component, "RECURRENCE-ID")
    recurrence_id = parse_date_or_datetime(rid_value, rid_params, lookup)
    summary_prop = _first(component, "SUMMARY")
    summary = unescape_text(summary_prop[2]) if summary_prop else None
    status_prop = _first(component, "STATUS")
    cancelled = status_prop is not None and status_prop[2].strip().upper() == "CANCELLED"

    start_prop = _first(component, "DTSTART")
    start = parse_date_or_datetime(start_prop[2], start_prop[1], lookup) if start_prop else None
    end_prop = _first(component, "DTEND")
    duration_prop = _first(component, "DURATION")
    dtend = None
    if end_prop is not None:
        dtend = parse_date_or_datetime(end_prop[2], end_prop[1], lookup)
        if start is not None:
            # Reject a DATE paired with a DATE-TIME, matching a normal VEVENT.
            absolute_duration(start, dtend)
    elif duration_prop is not None:
        anchor = start if start is not None else recurrence_id
        dtend = parse_duration(duration_prop[2]).apply(anchor)
    return RecurrenceOverride(
        recurrence_id=recurrence_id,
        summary=summary,
        dtend=dtend,
        cancelled=cancelled,
    )


def _parse_rdates(value: str, params: dict[str, str], lookup) -> list[RDate]:
    value_type = params.get("VALUE", "").upper()
    found: list[RDate] = []
    bare_params = {key: val for key, val in params.items() if key != "VALUE"}
    for piece in _comma_split(value):
        if value_type == "PERIOD" or ("/" in piece and value_type != "DATE"):
            start_text, end_text = piece.split("/", 1)
            start = parse_date_or_datetime(start_text, bare_params, lookup)
            end_text = end_text.strip()
            if _looks_like_duration(end_text):
                end = parse_duration(end_text).apply(start)
            else:
                end = parse_date_or_datetime(end_text, bare_params, lookup)
            found.append(RDate(start, end))
        else:
            found.append(RDate(parse_date_or_datetime(piece, params, lookup), None))
    return found


def _looks_like_duration(value: str) -> bool:
    token = value.strip().upper()
    if token.startswith("+") or token.startswith("-"):
        token = token[1:]
    return token.startswith("P")


def _split_datetime_list(value: str, params: dict[str, str], lookup) -> list:
    return [parse_date_or_datetime(piece, params, lookup) for piece in _comma_split(value)]


def _comma_split(value: str) -> list[str]:
    return [piece.strip() for piece in value.split(",") if piece.strip()]


def _parse_until(value: str):
    return parse_date_or_datetime(value, None, None)


def _tz_lookup(embedded: dict):
    def lookup(tzid: str):
        if tzid in embedded:
            return embedded[tzid]
        try:
            return ZoneInfo(tzid)
        except (ZoneInfoNotFoundError, ValueError, ModuleNotFoundError) as exc:
            raise UnknownTimezoneError(
                f"Unknown timezone {tzid!r}: no VTIMEZONE component defines it, "
                "and it is not a zoneinfo key. Include a VTIMEZONE block or use "
                "an IANA timezone name available to the standard library."
            ) from exc

    return lookup


def _all(component: dict, name: str) -> list[tuple]:
    return [prop for prop in component["props"] if prop[0] == name]


def _first(component: dict, name: str):
    found = _all(component, name)
    return found[-1] if found else None


def _require(component: dict, name: str):
    found = _first(component, name)
    if found is None:
        raise ICalError(f"{component['name']} is missing {name}")
    return found


def _value(prop: tuple) -> str:
    return prop[2]


def _text(prop: tuple) -> str:
    return unescape_text(prop[2]).strip()
