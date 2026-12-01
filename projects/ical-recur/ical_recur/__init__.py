"""Expand iCalendar VEVENT recurrences (RFC 5545 subset).

Public entry points are :func:`parse` and :func:`expand`. The command-line
interface is ``python -m ical_recur``.
"""

from ical_recur.errors import ICalError, UnknownTimezoneError
from ical_recur.expand import expand
from ical_recur.models import Calendar, Event, Occurrence, RDate, RecurrenceOverride
from ical_recur.parser import parse

__all__ = [
    "Calendar",
    "Event",
    "ICalError",
    "Occurrence",
    "RDate",
    "RecurrenceOverride",
    "UnknownTimezoneError",
    "expand",
    "parse",
]
__version__ = "0.1.0"
