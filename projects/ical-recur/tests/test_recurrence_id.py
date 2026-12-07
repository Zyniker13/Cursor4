"""RECURRENCE-ID overrides.

Expected dates are counted by hand. 2026-01-01 is a Thursday and 2026-03-01
is a Sunday, so the Mondays below are the weekly instances. Nothing here asks
another recurrence library for the expected set.
"""

from datetime import date, datetime, timezone

from ical_recur import expand, parse

UTC = timezone.utc


def _wrap(body: str) -> str:
    return (
        "BEGIN:VCALENDAR\n"
        "VERSION:2.0\n"
        "PRODID:-//ical-recur//test//EN\n"
        f"{body}"
        "END:VCALENDAR\n"
    )


def test_override_changes_summary_and_dtend_and_cancelled_is_omitted():
    # Weekly 09:00–10:00Z, four Mondays: Jan 5, 12, 19, and 26.
    # Jan 12 is lengthened to 11:30Z and retitled.
    # Jan 19 is STATUS:CANCELLED and must disappear.
    # Jan 13 is a Tuesday, so that RECURRENCE-ID is not a generated start
    # and must not insert a fifth occurrence.
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:standup\n"
        "SUMMARY:Standup\n"
        "DTSTART:20260105T090000Z\n"
        "DTEND:20260105T100000Z\n"
        "RRULE:FREQ=WEEKLY;COUNT=4\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:standup\n"
        "RECURRENCE-ID:20260112T090000Z\n"
        "DTSTART:20260112T090000Z\n"
        "DTEND:20260112T113000Z\n"
        "SUMMARY:Standup extended\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:standup\n"
        "RECURRENCE-ID:20260119T090000Z\n"
        "DTSTART:20260119T090000Z\n"
        "DTEND:20260119T100000Z\n"
        "STATUS:CANCELLED\n"
        "SUMMARY:Standup cancelled\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:standup\n"
        "RECURRENCE-ID:20260113T090000Z\n"
        "DTSTART:20260113T090000Z\n"
        "DTEND:20260113T100000Z\n"
        "SUMMARY:Not an instance\n"
        "END:VEVENT\n"
    )
    calendar = parse(text)
    assert len(calendar.events) == 1
    event = calendar.events[0]
    assert event.summary == "Standup"
    assert event.dtstart == datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    assert len(event.overrides) == 3

    found = expand(event, date(2026, 1, 1), date(2026, 2, 1))
    assert [(item.dtstart, item.dtend, item.summary, item.uid) for item in found] == [
        (
            datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
            datetime(2026, 1, 5, 10, 0, tzinfo=UTC),
            "Standup",
            "standup",
        ),
        (
            datetime(2026, 1, 12, 9, 0, tzinfo=UTC),
            datetime(2026, 1, 12, 11, 30, tzinfo=UTC),
            "Standup extended",
            "standup",
        ),
        (
            datetime(2026, 1, 26, 9, 0, tzinfo=UTC),
            datetime(2026, 1, 26, 10, 0, tzinfo=UTC),
            "Standup",
            "standup",
        ),
    ]


def test_all_day_override_replaces_exclusive_dtend_and_drops_cancelled_day():
    # Mondays March 2, 9, and 16. The series end is the next date.
    # March 9 runs through March 11 (DTEND 20260312 is exclusive).
    # March 16 is cancelled.
    # The exception components come before the series. Attachment is by UID,
    # not by file order.
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:offsite\n"
        "RECURRENCE-ID;VALUE=DATE:20260316\n"
        "DTSTART;VALUE=DATE:20260316\n"
        "STATUS:CANCELLED\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:offsite\n"
        "RECURRENCE-ID;VALUE=DATE:20260309\n"
        "DTSTART;VALUE=DATE:20260309\n"
        "DTEND;VALUE=DATE:20260312\n"
        "SUMMARY:Offsite (remote)\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:offsite\n"
        "SUMMARY:Offsite\n"
        "DTSTART;VALUE=DATE:20260302\n"
        "DTEND;VALUE=DATE:20260303\n"
        "RRULE:FREQ=WEEKLY;COUNT=3\n"
        "END:VEVENT\n"
    )
    event = parse(text).events[0]
    found = expand(event, date(2026, 3, 1), date(2026, 4, 1))
    assert [(item.dtstart, item.dtend, item.summary) for item in found] == [
        (date(2026, 3, 2), date(2026, 3, 3), "Offsite"),
        (date(2026, 3, 9), date(2026, 3, 12), "Offsite (remote)"),
    ]


def test_zulu_recurrence_id_matches_a_zoned_instance_and_cancel_uses_tzid():
    # January is EST (UTC-5). 09:00 in America/New_York is 14:00Z.
    # The first Monday is retitled and extended to 11:30 local.
    # The second Monday is cancelled by a TZID RECURRENCE-ID.
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:east\n"
        "SUMMARY:Review\n"
        "DTSTART;TZID=America/New_York:20260105T090000\n"
        "DTEND;TZID=America/New_York:20260105T100000\n"
        "RRULE:FREQ=WEEKLY;COUNT=2\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:east\n"
        "RECURRENCE-ID:20260105T140000Z\n"
        "DTSTART;TZID=America/New_York:20260105T090000\n"
        "DTEND;TZID=America/New_York:20260105T113000\n"
        "SUMMARY:Review extended\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:east\n"
        "RECURRENCE-ID;TZID=America/New_York:20260112T090000\n"
        "DTSTART;TZID=America/New_York:20260112T090000\n"
        "STATUS:CANCELLED\n"
        "END:VEVENT\n"
    )
    found = expand(parse(text).events[0], date(2026, 1, 1), date(2026, 2, 1))
    assert len(found) == 1
    only = found[0]
    assert only.dtstart.replace(tzinfo=None) == datetime(2026, 1, 5, 9, 0)
    assert only.dtend.replace(tzinfo=None) == datetime(2026, 1, 5, 11, 30)
    assert only.dtstart.utcoffset().total_seconds() == -5 * 3600
    assert only.dtend.utcoffset().total_seconds() == -5 * 3600
    assert only.summary == "Review extended"
    assert only.uid == "east"


def test_recurrence_id_with_a_different_uid_is_not_an_event():
    text = _wrap(
        "BEGIN:VEVENT\n"
        "UID:kept\n"
        "SUMMARY:Kept\n"
        "DTSTART:20260105T090000Z\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:other\n"
        "RECURRENCE-ID:20260105T090000Z\n"
        "DTSTART:20260105T090000Z\n"
        "SUMMARY:Orphan\n"
        "END:VEVENT\n"
    )
    calendar = parse(text)
    assert len(calendar.events) == 1
    assert calendar.events[0].uid == "kept"
    assert calendar.events[0].summary == "Kept"
    assert calendar.events[0].overrides == []
