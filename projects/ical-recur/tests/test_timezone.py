"""VTIMEZONE offsets and zoneinfo fallback.

The custom zone below is fully described in the fixture: daylight starts on
the second Sunday of March at 02:00 (UTC-5 → UTC-4) and standard time returns
on the first Sunday of November at 02:00 (UTC-4 → UTC-5). In 2026 those
Sundays are March 8 and November 1.
"""

from datetime import date, timedelta, timezone

from ical_recur import expand, parse

ZONE = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//ical-recur//test//EN
BEGIN:VTIMEZONE
TZID:Example/DST
BEGIN:STANDARD
DTSTART:20261101T020000
TZOFFSETFROM:-0400
TZOFFSETTO:-0500
TZNAME:STD
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:20260308T020000
TZOFFSETFROM:-0500
TZOFFSETTO:-0400
TZNAME:DST
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:dst@example.com
SUMMARY:Weekly standup
DTSTART;TZID=Example/DST:20260301T090000
DTEND;TZID=Example/DST:20260301T100000
RRULE:FREQ=WEEKLY;COUNT=2
END:VEVENT
END:VCALENDAR
"""


def test_vtimezone_dst_changes_later_occurrence_offset():
    # March 1 2026 is before the March 8 spring-forward, so 09:00 is UTC-5.
    # March 8 09:00 is after the 02:00 transition, so 09:00 is UTC-4.
    event = parse(ZONE).events[0]
    found = expand(event, date(2026, 3, 1), date(2026, 4, 1))
    assert [item.dtstart.isoformat() for item in found] == [
        "2026-03-01T09:00:00-05:00",
        "2026-03-08T09:00:00-04:00",
    ]
    assert [item.dtend.isoformat() for item in found] == [
        "2026-03-01T10:00:00-05:00",
        "2026-03-08T10:00:00-04:00",
    ]
    assert found[0].summary == "Weekly standup"
    assert found[0].uid == "dst@example.com"
    assert found[0].dtstart.utcoffset() == timedelta(hours=-5)
    assert found[1].dtstart.utcoffset() == timedelta(hours=-4)


def test_vtimezone_monthly_series_crosses_fall_back():
    text = ZONE.replace(
        "DTSTART;TZID=Example/DST:20260301T090000\n"
        "DTEND;TZID=Example/DST:20260301T100000\n"
        "RRULE:FREQ=WEEKLY;COUNT=2\n",
        "DTSTART;TZID=Example/DST:20260315T090000\n"
        "DTEND;TZID=Example/DST:20260315T100000\n"
        "RRULE:FREQ=MONTHLY;COUNT=9\n",
    )
    # Nine months from March is November. March 15 is after March 8, so
    # daylight (UTC-4). November 15 is after November 1, so standard (UTC-5).
    found = expand(parse(text).events[0], date(2026, 3, 1), date(2026, 12, 1))
    assert found[0].dtstart.isoformat() == "2026-03-15T09:00:00-04:00"
    assert found[-1].dtstart.isoformat() == "2026-11-15T09:00:00-05:00"
    assert len(found) == 9


def test_gap_time_is_omitted_and_not_counted():
    text = ZONE.replace(
        "DTSTART;TZID=Example/DST:20260301T090000\n"
        "DTEND;TZID=Example/DST:20260301T100000\n"
        "RRULE:FREQ=WEEKLY;COUNT=2\n",
        "DTSTART;TZID=Example/DST:20260307T023000\n"
        "DTEND;TZID=Example/DST:20260307T033000\n"
        "RRULE:FREQ=DAILY;COUNT=3\n",
    )
    # March 8 02:30 does not exist (clocks jump from 02:00 to 03:00).
    # COUNT=3 therefore yields March 7, 9, and 10, not March 8.
    found = expand(parse(text).events[0], date(2026, 3, 1), date(2026, 3, 20))
    assert [item.dtstart.isoformat() for item in found] == [
        "2026-03-07T02:30:00-05:00",
        "2026-03-09T02:30:00-04:00",
        "2026-03-10T02:30:00-04:00",
    ]


def test_fall_back_uses_the_first_occurrence():
    text = ZONE.replace(
        "DTSTART;TZID=Example/DST:20260301T090000\n"
        "DTEND;TZID=Example/DST:20260301T100000\n"
        "RRULE:FREQ=WEEKLY;COUNT=2\n",
        "DTSTART;TZID=Example/DST:20261031T013000\n"
        "DTEND;TZID=Example/DST:20261031T023000\n"
        "RRULE:FREQ=DAILY;COUNT=3\n",
    )
    # November 1 01:30 happens twice. RFC 5545 picks the first, still UTC-4.
    # November 2 01:30 is unambiguously UTC-5. The ambiguous hour is one instance.
    found = expand(parse(text).events[0], date(2026, 10, 1), date(2026, 11, 5))
    assert [item.dtstart.isoformat() for item in found] == [
        "2026-10-31T01:30:00-04:00",
        "2026-11-01T01:30:00-04:00",
        "2026-11-02T01:30:00-05:00",
    ]


def test_nominal_day_keeps_wall_time_across_the_transition():
    text = ZONE.replace(
        "DTSTART;TZID=Example/DST:20260301T090000\n"
        "DTEND;TZID=Example/DST:20260301T100000\n"
        "RRULE:FREQ=WEEKLY;COUNT=2\n",
        "DTSTART;TZID=Example/DST:20260307T090000\n"
        "DURATION:P1D\n"
        "RRULE:FREQ=DAILY;COUNT=2\n",
    )
    found = expand(parse(text).events[0], date(2026, 3, 1), date(2026, 3, 12))
    # A nominal day stays at 09:00. The March 7 instance ends at March 8 09:00,
    # which is 23 absolute hours because the spring-forward deletes an hour.
    assert found[0].dtstart.isoformat() == "2026-03-07T09:00:00-05:00"
    assert found[0].dtend.isoformat() == "2026-03-08T09:00:00-04:00"
    # Same tzinfo ignores offsets on subtraction, so compare the UTC instants.
    # 09:00 UTC-5 to the next 09:00 UTC-4 is 23 hours.
    assert found[0].dtend.astimezone(timezone.utc) - found[0].dtstart.astimezone(timezone.utc) == timedelta(hours=23)
    assert found[1].dtstart.isoformat() == "2026-03-08T09:00:00-04:00"
    assert found[1].dtend.astimezone(timezone.utc) - found[1].dtstart.astimezone(timezone.utc) == timedelta(hours=24)


def test_embedded_vtimezone_wins_over_zoneinfo_of_the_same_name():
    text = """\
BEGIN:VCALENDAR
BEGIN:VTIMEZONE
TZID:America/New_York
BEGIN:STANDARD
DTSTART:20260101T000000
TZOFFSETFROM:-0700
TZOFFSETTO:-0700
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260115T090000
RRULE:FREQ=DAILY;COUNT=1
END:VEVENT
END:VCALENDAR
"""
    # The real America/New_York zone is UTC-5 in January. The embedded
    # definition says UTC-7, and that definition is the one that applies.
    found = expand(parse(text).events[0], date(2026, 1, 1), date(2026, 2, 1))
    assert found[0].dtstart.isoformat() == "2026-01-15T09:00:00-07:00"


def test_zoneinfo_used_when_no_vtimezone_is_embedded():
    text = """\
BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260115T090000
RRULE:FREQ=DAILY;COUNT=1
END:VEVENT
END:VCALENDAR
"""
    found = expand(parse(text).events[0], date(2026, 1, 1), date(2026, 2, 1))
    assert found[0].dtstart.utcoffset() == timedelta(hours=-5)
    assert found[0].dtstart.isoformat() == "2026-01-15T09:00:00-05:00"
