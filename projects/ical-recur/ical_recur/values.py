"""DATE, DATE-TIME, UTC-OFFSET, DURATION, and TEXT values from RFC 5545."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from ical_recur.errors import ICalError

_DATETIME_RE = re.compile(
    r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$",
    re.IGNORECASE,
)
_OFFSET_RE = re.compile(r"^([+-])(\d{2})(\d{2})(\d{2})?$")
_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)$"
)


def is_date_value(value: date | datetime) -> bool:
    """True for a calendar date that is not a datetime."""

    return isinstance(value, date) and not isinstance(value, datetime)


def unescape_text(value: str) -> str:
    """Undo TEXT escaping (\\\\, \\,, \\;, \\n, \\N)."""

    out: list[str] = []
    i = 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt == "\\":
                out.append("\\")
            elif nxt == ";":
                out.append(";")
            elif nxt == ",":
                out.append(",")
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def parse_date_or_datetime(
    value: str,
    params: dict[str, str] | None = None,
    tz_lookup=None,
    *,
    default_type: str = "DATE-TIME",
) -> date | datetime:
    """Parse an iCalendar DATE or DATE-TIME value.

    ``Z`` yields an aware UTC datetime. A TZID parameter is resolved with
    ``tz_lookup``. Anything else is floating (naive) local time. Leap second
    60 is stored as 59 because ``datetime`` cannot represent it.
    """

    params = {key.upper(): val for key, val in (params or {}).items()}
    raw = value.strip()
    match = _DATETIME_RE.fullmatch(raw)
    if match is None:
        raise ICalError(f"Invalid DATE or DATE-TIME value: {value!r}")

    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    has_time = match.group(4) is not None
    value_type = params.get("VALUE", default_type).upper()

    if value_type == "DATE" or not has_time:
        if has_time and value_type == "DATE":
            raise ICalError(f"VALUE=DATE cannot carry a time: {value!r}")
        if not has_time and value_type == "DATE-TIME" and params.get("VALUE", "").upper() == "DATE-TIME":
            raise ICalError(f"Expected a DATE-TIME value: {value!r}")
        try:
            return date(year, month, day)
        except ValueError as exc:
            raise ICalError(f"Invalid date: {value!r}") from exc

    hour = int(match.group(4))
    minute = int(match.group(5))
    second = int(match.group(6) or 0)
    if second == 60:
        # RFC 5545 allows second 60 for a positive leap second and says
        # implementations that lack leap seconds should treat it as 59.
        second = 59
    zulu = (match.group(7) or "").upper() == "Z"
    try:
        naive = datetime(year, month, day, hour, minute, second)
    except ValueError as exc:
        raise ICalError(f"Invalid date-time: {value!r}") from exc

    if zulu:
        if params.get("TZID"):
            raise ICalError("TZID must not be combined with a UTC (Z) date-time")
        return naive.replace(tzinfo=timezone.utc)

    tzid = params.get("TZID")
    if tzid:
        if tz_lookup is None:
            raise ICalError(f"No timezone is available for TZID {tzid!r}")
        return naive.replace(tzinfo=tz_lookup(tzid))
    return naive


def parse_offset(value: str) -> timedelta:
    """Parse a UTC-OFFSET such as ``-0500`` or ``+0100``."""

    raw = value.strip()
    match = _OFFSET_RE.fullmatch(raw)
    if match is None:
        raise ICalError(f"Invalid UTC offset: {value!r}")
    if raw in ("-0000", "-000000"):
        raise ICalError("UTC offset -0000 is not allowed")
    sign = 1 if match.group(1) == "+" else -1
    hours = int(match.group(2))
    minutes = int(match.group(3))
    seconds = int(match.group(4) or 0)
    if hours > 14 or minutes > 59 or seconds > 59:
        raise ICalError(f"Invalid UTC offset: {value!r}")
    return timedelta(hours=sign * hours, minutes=sign * minutes, seconds=sign * seconds)


@dataclass(frozen=True)
class NominalDuration:
    """An iCalendar DURATION.

    Weeks and days are nominal calendar units. Hours, minutes, and seconds
    are exact. The sign applies to the whole value.
    """

    sign: int
    weeks: int = 0
    days: int = 0
    hours: int = 0
    minutes: int = 0
    seconds: int = 0

    def apply(self, start: date | datetime) -> date | datetime:
        """Add this nominal duration, keeping wall-clock days intact."""

        day_delta = self.sign * (self.weeks * 7 + self.days)
        time_delta = timedelta(
            hours=self.sign * self.hours,
            minutes=self.sign * self.minutes,
            seconds=self.sign * self.seconds,
        )
        if isinstance(start, datetime):
            wall = start.replace(tzinfo=None) + timedelta(days=day_delta) + time_delta
            if start.tzinfo is not None:
                return wall.replace(tzinfo=start.tzinfo, fold=start.fold)
            return wall
        landed = start + timedelta(days=day_delta)
        if self.hours or self.minutes or self.seconds:
            return datetime.combine(landed, time.min) + time_delta
        return landed


def parse_duration(value: str) -> NominalDuration:
    """Parse a DURATION such as ``PT1H30M``, ``P1D``, or ``P2W``."""

    raw = value.strip()
    match = _DURATION_RE.fullmatch(raw)
    if match is None:
        raise ICalError(f"Invalid DURATION: {value!r}")
    sign = -1 if match.group(1) == "-" else 1
    weeks = int(match.group(2) or 0)
    days = int(match.group(3) or 0)
    hours = int(match.group(4) or 0)
    minutes = int(match.group(5) or 0)
    seconds = int(match.group(6) or 0)
    if not re.search(r"\d", raw):
        raise ICalError(f"Invalid DURATION: {value!r}")
    return NominalDuration(sign, weeks, days, hours, minutes, seconds)
