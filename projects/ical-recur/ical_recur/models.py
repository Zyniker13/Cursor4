"""Public data objects returned by parse() and expand()."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import tzinfo

    from ical_recur.rrule import RecurRule
    from ical_recur.values import NominalDuration


@dataclass
class RDate:
    """One RDATE value.

    ``end`` is set when the value is a PERIOD. A PERIOD end replaces the
    event duration for that single instance (RFC 5545 §3.8.5.3).
    """

    start: date | datetime
    end: date | datetime | None = None


@dataclass
class RecurrenceOverride:
    """A ``VEVENT`` with ``RECURRENCE-ID`` that replaces one instance.

    ``recurrence_id`` is the start of the instance being replaced. ``dtend``
    is the override's ``DTEND``, or its ``DURATION`` applied to its
    ``DTSTART``. When ``dtend`` is ``None``, :func:`expand` keeps the series
    end. ``cancelled`` is set for ``STATUS:CANCELLED`` and drops the instance.
    """

    recurrence_id: date | datetime
    summary: str | None = None
    dtend: date | datetime | None = None
    cancelled: bool = False


@dataclass
class Event:
    """One VEVENT.

    ``dtstart`` is a ``datetime.date`` for VALUE=DATE, a naive ``datetime``
    for floating local time, or an aware ``datetime`` for UTC (``Z``) and
    TZID values. Recurrence is evaluated in that value's wall time.
    ``overrides`` are same-UID components whose ``RECURRENCE-ID`` names one
    generated start. They are not separate events.
    """

    uid: str | None
    summary: str | None
    dtstart: date | datetime
    rrules: list[RecurRule] = field(default_factory=list)
    rdates: list[RDate] = field(default_factory=list)
    exdates: list[date | datetime] = field(default_factory=list)
    nominal_duration: NominalDuration | None = None
    exact_duration: timedelta = timedelta(0)
    tzid: str | None = None
    overrides: list[RecurrenceOverride] = field(default_factory=list)


@dataclass
class Calendar:
    """A parsed VCALENDAR."""

    events: list[Event] = field(default_factory=list)
    timezones: dict[str, tzinfo] = field(default_factory=dict)


@dataclass(frozen=True)
class Occurrence:
    """One expanded instance of an event inside the requested window."""

    dtstart: date | datetime
    dtend: date | datetime
    summary: str | None
    uid: str | None
