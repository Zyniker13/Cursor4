"""Parsing: unfolding, escapes, value types, and timezone lookup."""

from datetime import date, datetime, timedelta, timezone

import pytest

from ical_recur import ICalError, UnknownTimezoneError, parse


def _wrap(body: str) -> str:
    return (
        "BEGIN:VCALENDAR\n"
        "VERSION:2.0\n"
        "PRODID:-//ical-recur//test//EN\n"
        f"{body}"
        "END:VCALENDAR\n"
    )


def test_unfold_crlf_and_text_escapes():
    text = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:fold@example.com\r\n"
        "SUMMARY:Hello \r\n"
        " World\\, next\\nline\r\n"
        "RRULE:FREQ=DAILY;COUNT=2;\r\n"
        " INTERVAL=1\r\n"
        "DTSTART:20260101T090000Z\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    event = parse(text).events[0]
    assert event.summary == "Hello World, next\nline"
    assert event.uid == "fold@example.com"
    assert event.dtstart == datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    assert len(event.rrules) == 1
    assert event.rrules[0].freq == "DAILY"
    assert event.rrules[0].count == 2
    assert event.rrules[0].interval == 1


def test_quoted_tzid_parameter():
    text = _wrap(
        "BEGIN:VEVENT\n"
        'DTSTART;TZID="America/New_York":20260115T090000\n'
        "END:VEVENT\n"
    )
    event = parse(text).events[0]
    assert event.tzid == "America/New_York"
    assert event.dtstart.utcoffset() == timedelta(hours=-5)


def test_unknown_tzid_names_the_missing_zone():
    text = _wrap(
        "BEGIN:VEVENT\n"
        "DTSTART;TZID=Not/ARealZone:20260101T000000\n"
        "END:VEVENT\n"
    )
    with pytest.raises(UnknownTimezoneError, match=r"Not/ARealZone") as caught:
        parse(text)
    message = str(caught.value)
    assert "VTIMEZONE" in message
    assert "zoneinfo" in message


def test_mismatched_end_is_an_error():
    text = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20260101T000000Z\nEND:VCALENDAR\n"
    with pytest.raises(ICalError, match="Mismatched END"):
        parse(text)


def test_duration_property_is_nominal():
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:dur\n"
        "DTSTART:20260101T090000Z\n"
        "DURATION:PT1H30M\n"
        "END:VEVENT\n"
    )
    event = parse(text).events[0]
    assert event.nominal_duration is not None
    assert event.nominal_duration.hours == 1
    assert event.nominal_duration.minutes == 30
    assert event.nominal_duration.apply(event.dtstart) == datetime(2026, 1, 1, 10, 30, tzinfo=timezone.utc)


def test_recurrence_id_component_is_not_a_second_event():
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:series\n"
        "DTSTART;VALUE=DATE:20260101\n"
        "RRULE:FREQ=DAILY;COUNT=2\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:series\n"
        "RECURRENCE-ID;VALUE=DATE:20260102\n"
        "DTSTART;VALUE=DATE:20260102\n"
        "SUMMARY:moved\n"
        "END:VEVENT\n"
    )
    calendar = parse(text)
    assert len(calendar.events) == 1
    assert calendar.events[0].summary is None
    assert calendar.events[0].dtstart == date(2026, 1, 1)
