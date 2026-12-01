"""Hand-checked RRULE expansion.

Dates below are taken from RFC 5545 §3.8.5.3 or counted on a calendar.
Nothing in this file asks another recurrence library for the expected set.
"""

from datetime import date, datetime, timedelta, timezone

from ical_recur import expand, parse

UTC = timezone.utc


def _calendar(body: str) -> str:
    return (
        "BEGIN:VCALENDAR\n"
        "VERSION:2.0\n"
        "PRODID:-//ical-recur//test//EN\n"
        "BEGIN:VEVENT\n"
        f"{body}"
        "END:VEVENT\n"
        "END:VCALENDAR\n"
    )


def _starts(body: str, start, end):
    event = parse(_calendar(body)).events[0]
    return expand(event, start, end)


def _utc(year, month, day, hour=9, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def test_daily_interval_2_with_count():
    # RFC 5545: every other day. COUNT stops at the fifth match.
    # 1997-09-02, 04, 06, 08, 10.
    found = _starts(
        "UID:daily-2\n"
        "SUMMARY:Every other day\n"
        "DTSTART:19970902T090000Z\n"
        "DTEND:19970902T100000Z\n"
        "RRULE:FREQ=DAILY;INTERVAL=2;COUNT=5\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in found] == [
        _utc(1997, 9, 2),
        _utc(1997, 9, 4),
        _utc(1997, 9, 6),
        _utc(1997, 9, 8),
        _utc(1997, 9, 10),
    ]
    assert found[0].dtend == _utc(1997, 9, 2, 10)
    assert found[0].summary == "Every other day"
    assert found[0].uid == "daily-2"


def test_weekly_byday_inside_a_half_open_window():
    # 1997-09-01 is a Monday. BYDAY=MO,WE,FR.
    # Window [1997-09-04, 1997-09-12) keeps Wed 5, Mon 8, Wed 10
    # and drops Mon 1, Wed 3, Fri 5's predecessor, and Fri 12 (end is exclusive
    # at 1997-09-12T00:00:00Z, before 09:00).
    found = _starts(
        "DTSTART:19970901T090000Z\n"
        "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR\n",
        _utc(1997, 9, 4, 0),
        _utc(1997, 9, 12, 0),
    )
    assert [item.dtstart for item in found] == [
        _utc(1997, 9, 5),
        _utc(1997, 9, 8),
        _utc(1997, 9, 10),
    ]


def test_monthly_bymonthday_and_first_monday():
    by_monthday = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=MONTHLY;COUNT=6;BYMONTHDAY=2,15\n",
        date(1997, 9, 1),
        date(1998, 2, 1),
    )
    # RFC 5545 monthly on the 2nd and 15th, first six:
    # Sep 2, Sep 15, Oct 2, Oct 15, Nov 2, Nov 15.
    assert [item.dtstart for item in by_monthday] == [
        _utc(1997, 9, 2),
        _utc(1997, 9, 15),
        _utc(1997, 10, 2),
        _utc(1997, 10, 15),
        _utc(1997, 11, 2),
        _utc(1997, 11, 15),
    ]

    # 1997-09-01 Monday, so the first Monday is that day.
    # Oct 1 1997 is Wednesday → first Monday Oct 6.
    # Nov 1 1997 is Saturday → Nov 3.
    # Dec 1 1997 is Monday.
    # Jan 1 1998 is Thursday → Jan 5.
    first_monday = _starts(
        "DTSTART:19970901T090000Z\n"
        "RRULE:FREQ=MONTHLY;COUNT=5;BYDAY=1MO\n",
        date(1997, 9, 1),
        date(1998, 2, 1),
    )
    assert [item.dtstart for item in first_monday] == [
        _utc(1997, 9, 1),
        _utc(1997, 10, 6),
        _utc(1997, 11, 3),
        _utc(1997, 12, 1),
        _utc(1998, 1, 5),
    ]


def test_yearly_bymonth_from_dtstart_day():
    # RFC 5545: yearly in June and July, day taken from DTSTART.
    found = _starts(
        "DTSTART:19970610T090000Z\n"
        "RRULE:FREQ=YEARLY;COUNT=4;BYMONTH=6,7\n",
        date(1997, 1, 1),
        date(1999, 1, 1),
    )
    assert [item.dtstart for item in found] == [
        _utc(1997, 6, 10),
        _utc(1997, 7, 10),
        _utc(1998, 6, 10),
        _utc(1998, 7, 10),
    ]


def test_exdate_removes_one_instance_without_refilling_count():
    # COUNT asks for five daily starts: Sep 2, 3, 4, 5, 6.
    # EXDATE drops Sep 4 after the rule is limited, so Sep 7 is not pulled in.
    found = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=DAILY;COUNT=5\n"
        "EXDATE:19970904T090000Z\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in found] == [
        _utc(1997, 9, 2),
        _utc(1997, 9, 3),
        _utc(1997, 9, 5),
        _utc(1997, 9, 6),
    ]


def test_rdate_adds_one_instance_and_does_not_duplicate():
    found = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=DAILY;COUNT=3\n"
        "RDATE:19970902T090000Z,19970910T090000Z\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in found] == [
        _utc(1997, 9, 2),
        _utc(1997, 9, 3),
        _utc(1997, 9, 4),
        _utc(1997, 9, 10),
    ]


def test_until_is_inclusive_for_zulu_floating_date_and_zoned():
    zulu = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=DAILY;UNTIL=19970905T090000Z\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in zulu] == [
        _utc(1997, 9, 2),
        _utc(1997, 9, 3),
        _utc(1997, 9, 4),
        _utc(1997, 9, 5),
    ]

    floating = _starts(
        "DTSTART:19970902T090000\n"
        "RRULE:FREQ=DAILY;UNTIL=19970904T090000\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in floating] == [
        datetime(1997, 9, 2, 9, 0),
        datetime(1997, 9, 3, 9, 0),
        datetime(1997, 9, 4, 9, 0),
    ]
    assert all(item.dtstart.tzinfo is None for item in floating)

    allday = _starts(
        "DTSTART;VALUE=DATE:19970902\n"
        "RRULE:FREQ=DAILY;UNTIL=19970904\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart for item in allday] == [
        date(1997, 9, 2),
        date(1997, 9, 3),
        date(1997, 9, 4),
    ]

    # September 1997 is EDT (UTC-4). 09:00 local == 13:00Z, so an UNTIL of
    # 19970904T130000Z includes Sep 4 and excludes Sep 5.
    zoned = _starts(
        "DTSTART;TZID=America/New_York:19970902T090000\n"
        "RRULE:FREQ=DAILY;UNTIL=19970904T130000Z\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart.replace(tzinfo=None) for item in zoned] == [
        datetime(1997, 9, 2, 9, 0),
        datetime(1997, 9, 3, 9, 0),
        datetime(1997, 9, 4, 9, 0),
    ]
    assert all(item.dtstart.utcoffset() == timedelta(hours=-4) for item in zoned)


def test_all_day_value_date_stays_a_date():
    found = _starts(
        "UID:all-day\n"
        "SUMMARY:Holiday\n"
        "DTSTART;VALUE=DATE:20260101\n"
        "DTEND;VALUE=DATE:20260102\n"
        "RRULE:FREQ=DAILY;COUNT=3\n",
        date(2026, 1, 1),
        date(2026, 2, 1),
    )
    assert [type(item.dtstart) is date for item in found] == [True, True, True]
    assert [item.dtstart for item in found] == [
        date(2026, 1, 1),
        date(2026, 1, 2),
        date(2026, 1, 3),
    ]
    assert [item.dtend for item in found] == [
        date(2026, 1, 2),
        date(2026, 1, 3),
        date(2026, 1, 4),
    ]
    # Half-open: Jan 4 is the end, so a later window drops Jan 1 and Jan 4.
    clipped = _starts(
        "DTSTART;VALUE=DATE:20260101\n"
        "RRULE:FREQ=DAILY;COUNT=10\n",
        date(2026, 1, 2),
        date(2026, 1, 4),
    )
    assert [item.dtstart for item in clipped] == [date(2026, 1, 2), date(2026, 1, 3)]


def test_floating_and_zulu_time():
    floating = _starts(
        "DTSTART:20260101T090000\n"
        "RRULE:FREQ=DAILY;COUNT=2\n",
        date(2026, 1, 1),
        date(2026, 1, 5),
    )
    assert [item.dtstart for item in floating] == [
        datetime(2026, 1, 1, 9, 0),
        datetime(2026, 1, 2, 9, 0),
    ]
    assert floating[0].dtstart.tzinfo is None
    assert floating[0].dtend == floating[0].dtstart

    zulu = _starts(
        "DTSTART:20260101T090000Z\n"
        "RRULE:FREQ=DAILY;COUNT=2\n",
        date(2026, 1, 1),
        date(2026, 1, 5),
    )
    assert [item.dtstart for item in zulu] == [
        _utc(2026, 1, 1),
        _utc(2026, 1, 2),
    ]
    assert zulu[0].dtstart.tzinfo is UTC


def test_window_without_count_is_bounded_and_half_open():
    found = _starts(
        "DTSTART:20200101T000000Z\n"
        "RRULE:FREQ=DAILY\n",
        _utc(2026, 1, 10, 0),
        _utc(2026, 1, 13, 0),
    )
    assert [item.dtstart for item in found] == [
        _utc(2026, 1, 10, 0),
        _utc(2026, 1, 11, 0),
        _utc(2026, 1, 12, 0),
    ]


def test_wkst_changes_which_days_fall_in_an_interval_week():
    # RFC 5545. 1997-08-05 is Tuesday.
    # WKST=MO weeks: Aug 5, Aug 10, Aug 19, Aug 24.
    # WKST=SU weeks: Aug 5, Aug 17, Aug 19, Aug 31.
    monday = _starts(
        "DTSTART:19970805T090000Z\n"
        "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=MO\n",
        date(1997, 8, 1),
        date(1997, 9, 15),
    )
    sunday = _starts(
        "DTSTART:19970805T090000Z\n"
        "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU\n",
        date(1997, 8, 1),
        date(1997, 9, 15),
    )
    assert [item.dtstart.date() for item in monday] == [
        date(1997, 8, 5),
        date(1997, 8, 10),
        date(1997, 8, 19),
        date(1997, 8, 24),
    ]
    assert [item.dtstart.date() for item in sunday] == [
        date(1997, 8, 5),
        date(1997, 8, 17),
        date(1997, 8, 19),
        date(1997, 8, 31),
    ]


def test_bysetpos_third_weekday_of_month():
    # RFC 5545. September 1997 Tue/Wed/Thu begin Sep 2, 3, 4 → 3rd is Sep 4.
    # October: Oct 1, Oct 2, Oct 7. November: Nov 4, 5, 6.
    found = _starts(
        "DTSTART:19970904T090000Z\n"
        "RRULE:FREQ=MONTHLY;COUNT=3;BYDAY=TU,WE,TH;BYSETPOS=3\n",
        date(1997, 9, 1),
        date(1997, 12, 1),
    )
    assert [item.dtstart.date() for item in found] == [
        date(1997, 9, 4),
        date(1997, 10, 7),
        date(1997, 11, 6),
    ]


def test_invalid_monthday_is_skipped_and_not_counted():
    # RFC 5545: February 30 is ignored. COUNT=5 still yields five real days:
    # Jan 15, Jan 30, Feb 15, Mar 15, Mar 30 of 2007.
    found = _starts(
        "DTSTART:20070115T090000Z\n"
        "RRULE:FREQ=MONTHLY;BYMONTHDAY=15,30;COUNT=5\n",
        date(2007, 1, 1),
        date(2007, 5, 1),
    )
    assert [item.dtstart.date() for item in found] == [
        date(2007, 1, 15),
        date(2007, 1, 30),
        date(2007, 2, 15),
        date(2007, 3, 15),
        date(2007, 3, 30),
    ]


def test_yearly_feb29_skips_non_leap_years():
    found = _starts(
        "DTSTART:20160229T090000Z\n"
        "RRULE:FREQ=YEARLY;COUNT=3\n",
        date(2016, 1, 1),
        date(2025, 1, 1),
    )
    assert [item.dtstart.date() for item in found] == [
        date(2016, 2, 29),
        date(2020, 2, 29),
        date(2024, 2, 29),
    ]


def test_byyearday_and_byweekno():
    # Day 1 and day 100. 1997 is not a leap year: day 100 is April 10
    # (31+28+31=90, so April 10). 2000 is a leap year: day 100 is April 9.
    yearday = _starts(
        "DTSTART:19970101T090000Z\n"
        "RRULE:FREQ=YEARLY;INTERVAL=3;COUNT=4;BYYEARDAY=1,100\n",
        date(1997, 1, 1),
        date(2001, 1, 1),
    )
    assert [item.dtstart.date() for item in yearday] == [
        date(1997, 1, 1),
        date(1997, 4, 10),
        date(2000, 1, 1),
        date(2000, 4, 9),
    ]

    # ISO week 20 (WKST defaults to Monday).
    # 1997-05-12, 1998-05-11, 1999-05-17 are the Mondays of week 20.
    # 1997-01-01 is Wednesday, so week 1 starts Monday 1996-12-30.
    # 19 weeks later is 1997-05-12. 1999-01-01 is Friday; week 1 starts
    # Monday 1999-01-04 (the Dec 28 1998 week has only three days in 1999),
    # and 19 weeks later is 1999-05-17.
    week = _starts(
        "DTSTART:19970512T090000Z\n"
        "RRULE:FREQ=YEARLY;COUNT=3;BYWEEKNO=20;BYDAY=MO\n",
        date(1997, 1, 1),
        date(2000, 1, 1),
    )
    assert [item.dtstart.date() for item in week] == [
        date(1997, 5, 12),
        date(1998, 5, 11),
        date(1999, 5, 17),
    ]


def test_negative_monthday_and_hour_minute_second_parts():
    # -3 is the third-to-last day. Sep 1997 has 30 days → 28.
    # Oct has 31 → 29. Nov has 30 → 28. Dec has 31 → 29.
    monthday = _starts(
        "DTSTART:19970928T090000Z\n"
        "RRULE:FREQ=MONTHLY;COUNT=4;BYMONTHDAY=-3\n",
        date(1997, 9, 1),
        date(1998, 1, 15),
    )
    assert [item.dtstart.date() for item in monthday] == [
        date(1997, 9, 28),
        date(1997, 10, 29),
        date(1997, 11, 28),
        date(1997, 12, 29),
    ]

    # UNTIL is inclusive: 15:00Z matches, 18:00Z does not.
    hourly = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=HOURLY;INTERVAL=3;UNTIL=19970902T150000Z\n",
        date(1997, 9, 2),
        date(1997, 9, 3),
    )
    assert [item.dtstart for item in hourly] == [
        _utc(1997, 9, 2, 9),
        _utc(1997, 9, 2, 12),
        _utc(1997, 9, 2, 15),
    ]

    minutely = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=MINUTELY;INTERVAL=15;COUNT=4\n",
        date(1997, 9, 2),
        date(1997, 9, 3),
    )
    assert [item.dtstart.time() for item in minutely] == [
        datetime(1997, 9, 2, 9, 0).time(),
        datetime(1997, 9, 2, 9, 15).time(),
        datetime(1997, 9, 2, 9, 30).time(),
        datetime(1997, 9, 2, 9, 45).time(),
    ]

    secondly = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=SECONDLY;INTERVAL=30;COUNT=3\n",
        _utc(1997, 9, 2, 9, 0),
        _utc(1997, 9, 2, 9, 2),
    )
    assert [item.dtstart for item in secondly] == [
        _utc(1997, 9, 2, 9, 0, 0),
        _utc(1997, 9, 2, 9, 0, 30),
        _utc(1997, 9, 2, 9, 1, 0),
    ]

    grid = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=DAILY;COUNT=4;BYHOUR=9,10;BYMINUTE=0,30\n",
        date(1997, 9, 2),
        date(1997, 9, 4),
    )
    assert [item.dtstart for item in grid] == [
        _utc(1997, 9, 2, 9, 0),
        _utc(1997, 9, 2, 9, 30),
        _utc(1997, 9, 2, 10, 0),
        _utc(1997, 9, 2, 10, 30),
    ]


def test_unsynchronized_dtstart_is_not_forced_into_the_set():
    # 1997-09-02 is Tuesday. The rule asks for Mondays only.
    # The first generated Monday is Sep 8. Sep 2 is not inserted.
    found = _starts(
        "DTSTART:19970902T090000Z\n"
        "RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=2\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert [item.dtstart.date() for item in found] == [date(1997, 9, 8), date(1997, 9, 15)]


def test_rdate_period_supplies_its_own_end():
    found = _starts(
        "DTSTART:19970902T090000Z\n"
        "DURATION:PT1H\n"
        "RDATE;VALUE=PERIOD:19970910T090000Z/19970910T120000Z\n",
        date(1997, 9, 1),
        date(1997, 9, 30),
    )
    assert len(found) == 2
    master = found[0]
    extra = found[1]
    assert master.dtstart == _utc(1997, 9, 2)
    assert master.dtend == _utc(1997, 9, 2, 10)
    assert extra.dtstart == _utc(1997, 9, 10)
    assert extra.dtend == _utc(1997, 9, 10, 12)
