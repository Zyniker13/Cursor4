"""Expand a VEVENT into occurrences inside a half-open window."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from ical_recur.errors import ICalError
from ical_recur.models import Event, Occurrence
from ical_recur.rrule import iter_rule_starts
from ical_recur.values import is_date_value


def expand(event: Event, start: date | datetime, end: date | datetime) -> list[Occurrence]:
    """Return occurrences of ``event`` with start in ``[start, end)``.

    Bounds are dates or datetimes.

    * All-day events compare calendar dates. A datetime bound contributes its
      calendar date.
    * Floating events compare naive wall times. A date bound is local midnight.
    * Aware events compare instants. A naive datetime or a date bound is read
      as wall time in the event's timezone (so a CLI date window means local
      dates). An aware bound is converted into that timezone.

    RRULE limits (COUNT, UNTIL, BY*) are applied before EXDATE. EXDATE then
    removes matching starts and does not pull later instances in to refill
    COUNT. RDATE adds starts and, for a PERIOD, that period's end.

    Each ``event.overrides`` entry then replaces the instance whose start
    equals that override's ``RECURRENCE-ID``. ``STATUS:CANCELLED`` drops the
    instance. Otherwise the override's ``SUMMARY`` and ``DTEND`` replace the
    occurrence values, and the occurrence start stays the original instance
    start. An override does not add a start the rule did not generate.
    """

    if not isinstance(event, Event):
        raise TypeError("expand() expects an Event from parse()")
    window_start = to_wall(start, event.dtstart)
    window_end = to_wall(end, event.dtstart)
    if window_start >= window_end:
        return []

    found: dict[tuple, Occurrence] = {}

    def add(start_value: date | datetime, explicit_end: date | datetime | None) -> None:
        key = identity_key(start_value)
        if key in found and explicit_end is None:
            return
        found[key] = Occurrence(
            dtstart=start_value,
            dtend=explicit_end if explicit_end is not None else occurrence_end(event, start_value),
            summary=event.summary,
            uid=event.uid,
        )

    if event.rrules:
        for rule in event.rrules:
            for occurred in iter_rule_starts(
                event.dtstart,
                rule,
                skip_before=window_start,
                stop_before=window_end,
            ):
                add(occurred, None)
    else:
        master = _wall_of(event.dtstart)
        if window_start <= master < window_end:
            add(event.dtstart, None)

    for extra in event.rdates:
        wall = to_wall(extra.start, event.dtstart)
        if window_start <= wall < window_end:
            add(extra.start, extra.end)

    for excluded in event.exdates:
        found.pop(identity_key(excluded), None)

    for override in event.overrides:
        key = identity_key(override.recurrence_id)
        current = found.get(key)
        if current is None:
            continue
        if override.cancelled:
            found.pop(key, None)
            continue
        found[key] = Occurrence(
            dtstart=current.dtstart,
            dtend=current.dtend if override.dtend is None else override.dtend,
            summary=current.summary if override.summary is None else override.summary,
            uid=current.uid,
        )

    occurrences = [
        item
        for item in found.values()
        if window_start <= to_wall(item.dtstart, event.dtstart) < window_end
    ]
    occurrences.sort(key=sort_key)
    return occurrences


def occurrence_end(event: Event, start: date | datetime) -> date | datetime:
    """End of one instance, using a nominal DURATION or an exact DTEND span."""

    if event.nominal_duration is not None:
        return event.nominal_duration.apply(start)
    try:
        return start + event.exact_duration
    except TypeError as exc:
        raise ICalError("Cannot apply the event duration to this DTSTART") from exc


def to_wall(value: date | datetime, dtstart: date | datetime) -> date | datetime:
    """Project ``value`` into the wall-time domain of ``dtstart``."""

    if not isinstance(value, date):
        raise TypeError("Window bounds and recurrence values must be dates or datetimes")
    if is_date_value(dtstart):
        if isinstance(value, datetime):
            return value.date()
        return value
    if is_date_value(value):
        return datetime.combine(value, time.min)
    assert isinstance(value, datetime)
    if dtstart.tzinfo is not None and value.tzinfo is not None:
        return value.astimezone(dtstart.tzinfo).replace(tzinfo=None)
    if dtstart.tzinfo is None and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(tzinfo=None)


def identity_key(value: date | datetime) -> tuple:
    """Key that treats aware datetimes as the same instant across zones."""

    if isinstance(value, datetime):
        if value.tzinfo is not None:
            utc = value.astimezone(timezone.utc).replace(microsecond=0, tzinfo=None)
            return ("utc", utc)
        return ("float", value.replace(microsecond=0))
    return ("date", value)


def sort_key(occurrence: Occurrence) -> tuple:
    """Order occurrences by absolute time, then by the printed civil time.

    Aware values sort by their UTC instant. Dates sort at local midnight and
    floating values sort at their wall clock, which is what the CLI prints.
    """

    value = occurrence.dtstart
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return (value.astimezone(timezone.utc).replace(tzinfo=None), 1)
        return (value, 2)
    return (datetime.combine(value, time.min), 0)


def absolute_duration(start: date | datetime, end: date | datetime) -> timedelta:
    """Exact span used when a VEVENT has DTEND rather than DURATION."""

    if is_date_value(start) and is_date_value(end):
        return end - start
    if isinstance(start, datetime) and isinstance(end, datetime):
        if (start.tzinfo is None) != (end.tzinfo is None):
            raise ICalError("DTSTART and DTEND must both be floating or both be time-zone aware")
        if start.tzinfo is None:
            return end - start
        return _as_utc(end) - _as_utc(start)
    raise ICalError("DTSTART and DTEND must both be dates or both be datetimes")


def _as_utc(value: datetime) -> datetime:
    offset = value.utcoffset()
    if offset is None:
        raise ICalError("Cannot convert a date-time to UTC without an offset")
    return (value.replace(tzinfo=None) - offset).replace(tzinfo=timezone.utc)


def _wall_of(value: date | datetime) -> date | datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return value
