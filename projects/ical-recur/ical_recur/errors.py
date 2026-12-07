"""Errors raised while parsing or expanding iCalendar data."""


class ICalError(ValueError):
    """A calendar, property value, or recurrence rule is invalid or unsupported."""


class UnknownTimezoneError(ICalError):
    """A TZID has no VTIMEZONE block and is not a stdlib zoneinfo key."""
