# ical-recur

Parse a single iCalendar object and expand `VEVENT` recurrences into concrete
occurrences. The implementation is a small RFC 5545 subset written against the
Python standard library (`datetime` and `zoneinfo`). It does not wrap
`python-dateutil`, `icalendar`, or `recurring-ical-events`.

## Install

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Python 3.11 or newer is required.

## Library

```python
from datetime import date
from ical_recur import expand, parse

calendar = parse(open("calendar.ics", encoding="utf-8").read())
for event in calendar.events:
    for occurrence in expand(event, date(2026, 1, 1), date(2026, 4, 1)):
        print(occurrence.dtstart, occurrence.dtend, occurrence.summary, occurrence.uid)
```

`parse(text) -> Calendar` reads one `VCALENDAR` (several in a stream are merged).
`expand(event, start, end) -> list[Occurrence]` returns occurrences whose start
lies in the half-open window `[start, end)`.

Each `Occurrence` has `dtstart`, `dtend`, `summary`, and `uid`.

* `VALUE=DATE` stays a `datetime.date`. With no `DTEND` or `DURATION`, the end is the next day.
* A floating `DATE-TIME` (no `Z`, no `TZID`) stays a naive `datetime`.
* `Z` is UTC. A `TZID` uses an embedded `VTIMEZONE` when the calendar has one, otherwise `zoneinfo`.
* A date window bound is local midnight for timed events, and a calendar date for all-day events.
* An aware window bound is an absolute instant.

`RRULE` limits are applied first. `COUNT` includes `DTSTART` when `DTSTART` matches the rule and does not include invalid dates or skipped local times. `EXDATE` then removes matches and does not refill `COUNT`. `RDATE` adds instances; a `PERIOD` supplies that instance's end.

A `VEVENT` with the same `UID` and a `RECURRENCE-ID` replaces the expanded instance whose start equals that `RECURRENCE-ID`. It is stored on `event.overrides` and is not a second series. `SUMMARY` and `DTEND` on the override become that occurrence's summary and end. The occurrence start stays the original instance start. `STATUS:CANCELLED` omits the occurrence. An override whose `RECURRENCE-ID` is not one of the generated starts does not add a new occurrence.

## Command line

```bash
python -m ical_recur file.ics --start 2026-01-01 --end 2026-04-01
```

One occurrence start per line, in ISO format (`datetime.isoformat()`). UTC is written as `+00:00`. `--start` is inclusive and `--end` is exclusive. Both accept `YYYY-MM-DD` or a full ISO datetime.

## RFC 5545 subset

Parsing:

* Line unfolding (CRLF or LF, plus one leading space or tab)
* `VCALENDAR`, `VEVENT`, `VTIMEZONE`, `STANDARD`, and `DAYLIGHT`
* `UID`, `SUMMARY` (TEXT escapes), `DTSTART`, `DTEND`, `DURATION`, `RRULE`, `RDATE`, `EXDATE`, `RECURRENCE-ID`, `STATUS`
* `TZID` parameters and `VALUE=DATE`
* `DATE`, floating `DATE-TIME`, and UTC `Z` values
* A basic `VTIMEZONE`: `TZOFFSETFROM` / `TZOFFSETTO` and onset dates from `DTSTART`, `RRULE`, and `RDATE`

The offset of a local time is `TZOFFSETTO` of the latest onset at or before that time. Onset UTC is the floating local time combined with `TZOFFSETFROM`. If a `TZID` has no `VTIMEZONE`, it must be a `zoneinfo` key. Otherwise parsing raises `UnknownTimezoneError`.

`RRULE` supports `FREQ` of `SECONDLY`, `MINUTELY`, `HOURLY`, `DAILY`, `WEEKLY`, `MONTHLY`, and `YEARLY`, plus `INTERVAL`, `COUNT`, `UNTIL`, `BYSECOND`, `BYMINUTE`, `BYHOUR`, `BYDAY` (including ordinals such as `1MO` and `-1FR`), `BYMONTHDAY`, `BYMONTH`, `BYYEARDAY`, `BYWEEKNO`, `BYSETPOS`, and `WKST`.

`BYxxx` parts limit or expand in the order given by RFC 5545 §3.3.10. `BYSETPOS` then picks from that FREQ period. `UNTIL` is inclusive. Invalid dates such as February 30, and local times that fall in a DST gap, are omitted and are not counted. Ambiguous fall-back times use the first occurrence (the earlier UTC instant), matching RFC 5545 §3.3.5.

Expansion always stops at the window end, `COUNT`, or `UNTIL`. A rule with none of those bounds is refused rather than generated without a limit.

## Known limits

* Gregorian dates only. `RSCALE` and other non-Gregorian scales are rejected.
* `RECURRENCE-ID` with `RANGE=THISANDFUTURE` or `RANGE=THISANDPRIOR` still changes only the single instance named by `RECURRENCE-ID`.
* A `RECURRENCE-ID` whose `UID` matches no other `VEVENT` is ignored, not expanded on its own.
* `EXDATE` is applied before overrides. An instance removed by `EXDATE` is not restored. When several overrides share one `RECURRENCE-ID`, the later component wins.
* No `VALARM`, attendees, `VTODO`, `VJOURNAL`, or `VFREEBUSY` expansion.
* `EXDATE` on a `VTIMEZONE` observance is ignored. Historical zones with many one-off exception onsets need those onsets as `RDATE`s or separate observances.
* Leap seconds are not represented. `BYSECOND=60` is skipped, and a clock second of 60 in a value is stored as 59.
* `DTSTART` that does not match its `RRULE` is not inserted. RFC 5545 leaves that unsynchronized case undefined; add an `RDATE` (or drop the conflicting `DTSTART` with `EXDATE` in producers that always emit it).
* Multiple `RRULE` properties are unioned. The RFC says that combination is undefined.
* When both `DTEND` and `DURATION` are present, `DTEND` wins. `DTEND` repeats as an exact duration; `DURATION` repeats as a nominal duration (a `P1D` stays on the same wall time across a DST change).
* Very dense rules (`SECONDLY` across a multi-year window) can hit an internal period cap.

## Tests

```bash
.venv/bin/pytest
```

Expected instants in the tests are computed by hand from RFC 5545 examples and from the offsets written in each fixture.

## License

MIT. See [LICENSE](LICENSE).
