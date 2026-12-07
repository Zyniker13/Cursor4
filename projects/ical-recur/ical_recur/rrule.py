"""RRULE parsing and expansion for the RFC 5545 subset.

Generation follows the rule in RFC 5545 §3.3.10:

* FREQ and INTERVAL choose the periods that are visited.
* BYxxx parts then limit or expand that period, in the order BYMONTH,
  BYWEEKNO, BYYEARDAY, BYMONTHDAY, BYDAY, BYHOUR, BYMINUTE, BYSECOND.
* BYSETPOS selects from the set of instances inside one FREQ period.
* COUNT and UNTIL are applied after that. UNTIL is inclusive.
* Instances that fall on an invalid date (February 30) or a nonexistent
  local time are omitted and are not counted.

DTSTART is the earliest instant that may be produced and supplies every
field the rule does not mention. A DTSTART that does not itself match the
rule is not inserted; RFC 5545 leaves that unsynchronized case undefined.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

from ical_recur.errors import ICalError
from ical_recur.values import is_date_value

FREQS = ("SECONDLY", "MINUTELY", "HOURLY", "DAILY", "WEEKLY", "MONTHLY", "YEARLY")
WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_BYDAY_RE = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$", re.IGNORECASE)
# A safety stop so a bug cannot loop forever. Windows, COUNT, and UNTIL
# normally stop much sooner. Ten million periods covers a year of secondly
# recurrence and many years of daily recurrence.
_MAX_PERIODS = 10_000_000


@dataclass(frozen=True)
class RecurRule:
    """One parsed RRULE value."""

    freq: str
    interval: int = 1
    count: int | None = None
    until: date | datetime | None = None
    bysecond: tuple[int, ...] | None = None
    byminute: tuple[int, ...] | None = None
    byhour: tuple[int, ...] | None = None
    byday: tuple[tuple[int | None, int], ...] | None = None
    bymonthday: tuple[int, ...] | None = None
    byyearday: tuple[int, ...] | None = None
    byweekno: tuple[int, ...] | None = None
    bymonth: tuple[int, ...] | None = None
    bysetpos: tuple[int, ...] | None = None
    wkst: int = 0


def parse_rrule(value: str, *, parse_until) -> RecurRule:
    """Parse an RRULE value. ``parse_until`` parses UNTIL date or date-time."""

    parts: dict[str, str] = {}
    for piece in value.split(";"):
        piece = piece.strip()
        if not piece:
            continue
        if "=" not in piece:
            raise ICalError(f"Invalid RRULE part: {piece!r}")
        key, raw = piece.split("=", 1)
        key = key.strip().upper()
        if key in parts:
            raise ICalError(f"Duplicate RRULE part {key}")
        parts[key] = raw.strip()

    if "FREQ" not in parts:
        raise ICalError("RRULE is missing FREQ")
    freq = parts.pop("FREQ").upper()
    if freq not in FREQS:
        raise ICalError(f"Unsupported FREQ {freq!r}")

    interval = 1
    if "INTERVAL" in parts:
        interval = _positive_int(parts.pop("INTERVAL"), "INTERVAL")

    count = None
    until = None
    if "COUNT" in parts and "UNTIL" in parts:
        raise ICalError("RRULE cannot contain both COUNT and UNTIL")
    if "COUNT" in parts:
        count = _positive_int(parts.pop("COUNT"), "COUNT")
    if "UNTIL" in parts:
        until = parse_until(parts.pop("UNTIL"))

    bysecond = _optional_ints(parts, "BYSECOND", 0, 60, allow_zero=True)
    byminute = _optional_ints(parts, "BYMINUTE", 0, 59, allow_zero=True)
    byhour = _optional_ints(parts, "BYHOUR", 0, 23, allow_zero=True)
    bymonthday = _optional_ints(parts, "BYMONTHDAY", -31, 31, allow_zero=False)
    byyearday = _optional_ints(parts, "BYYEARDAY", -366, 366, allow_zero=False)
    byweekno = _optional_ints(parts, "BYWEEKNO", -53, 53, allow_zero=False)
    bymonth = _optional_ints(parts, "BYMONTH", 1, 12, allow_zero=False)
    bysetpos = _optional_ints(parts, "BYSETPOS", -366, 366, allow_zero=False)

    byday = None
    if "BYDAY" in parts:
        byday = _parse_byday(parts.pop("BYDAY"))
    wkst = 0
    if "WKST" in parts:
        token = parts.pop("WKST").upper()
        if token not in WEEKDAYS:
            raise ICalError(f"Invalid WKST {token!r}")
        wkst = WEEKDAYS[token]

    if parts:
        unknown = ", ".join(sorted(parts))
        raise ICalError(f"Unsupported RRULE part(s): {unknown}")

    rule = RecurRule(
        freq=freq,
        interval=interval,
        count=count,
        until=until,
        bysecond=bysecond,
        byminute=byminute,
        byhour=byhour,
        byday=byday,
        bymonthday=bymonthday,
        byyearday=byyearday,
        byweekno=byweekno,
        bymonth=bymonth,
        bysetpos=bysetpos,
        wkst=wkst,
    )
    _validate_combination(rule)
    return rule


def iter_rule_starts(
    dtstart: date | datetime,
    rule: RecurRule,
    *,
    skip_before: date | datetime | None = None,
    stop_before: date | datetime | None = None,
    until_offset: timedelta | None = None,
) -> Iterator[date | datetime]:
    """Yield recurrence starts for ``rule`` beginning at ``dtstart``.

    Starts are in the same form as ``dtstart`` (date, floating datetime, or
    aware datetime with the same tzinfo). ``skip_before`` and ``stop_before``
    are in that same wall-time domain; the window is half-open. ``COUNT``
    still counts occurrences before ``skip_before``.

    ``until_offset`` is used for VTIMEZONE onsets: UNTIL is UTC, and each
    onset's UTC instant is the floating local time minus this fixed offset
    (TZOFFSETFROM), not a looked-up zone offset.
    """

    wall_start = _wall(dtstart)
    _check_until(dtstart, rule, until_offset)
    if is_date_value(wall_start) and rule.freq in {"HOURLY", "MINUTELY", "SECONDLY"}:
        raise ICalError(f"FREQ={rule.freq} cannot be used when DTSTART is a DATE")
    if rule.count is None and rule.until is None and stop_before is None:
        raise ICalError("Refusing to expand an unbounded RRULE without a window end, COUNT, or UNTIL")

    skip_w = _align(skip_before, wall_start) if skip_before is not None else None
    stop_w = _align(stop_before, wall_start) if stop_before is not None else None
    n = 0 if rule.count is not None else _first_index(wall_start, rule, skip_w)
    produced = 0
    scanned = 0
    tzinfo = dtstart.tzinfo if isinstance(dtstart, datetime) else None

    while True:
        scanned += 1
        if scanned > _MAX_PERIODS:
            raise ICalError(
                "Recurrence expansion exceeded the safety limit. "
                "Narrow the window or set COUNT or UNTIL."
            )
        try:
            lower = _period_lower_bound(wall_start, rule, n)
        except (OverflowError, ValueError):
            return
        if _year_of(lower) > 9999:
            return
        if stop_w is not None and lower >= stop_w:
            return

        for inst in _period_instances(wall_start, rule, n):
            if inst < wall_start:
                continue
            if not _local_exists(inst, tzinfo):
                continue
            if stop_w is not None and inst >= stop_w:
                return
            if not _until_includes(inst, rule, tzinfo, until_offset):
                return
            if rule.count is not None and produced >= rule.count:
                return
            produced += 1
            if skip_w is not None and inst < skip_w:
                continue
            yield _attach(inst, dtstart)
        n += 1


def _positive_int(raw: str, name: str) -> int:
    try:
        number = int(raw)
    except ValueError as exc:
        raise ICalError(f"Invalid {name} value {raw!r}") from exc
    if number < 1:
        raise ICalError(f"{name} must be a positive integer")
    return number


def _optional_ints(parts: dict[str, str], name: str, lo: int, hi: int, *, allow_zero: bool):
    if name not in parts:
        return None
    items = []
    raw = parts.pop(name)
    if raw == "":
        raise ICalError(f"{name} is empty")
    for piece in raw.split(","):
        piece = piece.strip()
        try:
            number = int(piece)
        except ValueError as exc:
            raise ICalError(f"Invalid {name} value {piece!r}") from exc
        if number == 0 and not allow_zero:
            raise ICalError(f"{name} value 0 is not allowed")
        if number < lo or number > hi:
            raise ICalError(f"{name} value {number} is outside {lo}..{hi}")
        items.append(number)
    return tuple(items)


def _parse_byday(raw: str) -> tuple[tuple[int | None, int], ...]:
    found = []
    if raw == "":
        raise ICalError("BYDAY is empty")
    for piece in raw.split(","):
        piece = piece.strip()
        match = _BYDAY_RE.fullmatch(piece)
        if match is None:
            raise ICalError(f"Invalid BYDAY value {piece!r}")
        ordinal = int(match.group(1)) if match.group(1) else None
        if ordinal == 0:
            raise ICalError("BYDAY ordinal 0 is not allowed")
        if ordinal is not None and not -53 <= ordinal <= 53:
            raise ICalError(f"BYDAY ordinal {ordinal} is outside -53..53")
        found.append((ordinal, WEEKDAYS[match.group(2).upper()]))
    return tuple(found)


def _validate_combination(rule: RecurRule) -> None:
    if rule.byweekno is not None and rule.freq != "YEARLY":
        raise ICalError("BYWEEKNO is only valid when FREQ=YEARLY")
    if rule.byyearday is not None and rule.freq in {"DAILY", "WEEKLY", "MONTHLY"}:
        raise ICalError(f"BYYEARDAY is not valid when FREQ={rule.freq}")
    if rule.bymonthday is not None and rule.freq == "WEEKLY":
        raise ICalError("BYMONTHDAY is not valid when FREQ=WEEKLY")
    if rule.byday:
        for ordinal, _weekday in rule.byday:
            if ordinal is not None and rule.freq not in {"MONTHLY", "YEARLY"}:
                raise ICalError("A numeric BYDAY value requires FREQ=MONTHLY or FREQ=YEARLY")
            if ordinal is not None and rule.freq == "YEARLY" and rule.byweekno is not None:
                raise ICalError("A numeric BYDAY value cannot be combined with BYWEEKNO")


def _check_until(dtstart: date | datetime, rule: RecurRule, until_offset: timedelta | None) -> None:
    if rule.until is None:
        return
    start_is_date = is_date_value(dtstart)
    until_is_date = is_date_value(rule.until)
    if start_is_date != until_is_date:
        raise ICalError("UNTIL must be a DATE when DTSTART is a DATE, and a DATE-TIME otherwise")
    if start_is_date:
        return
    assert isinstance(dtstart, datetime) and isinstance(rule.until, datetime)
    start_aware = dtstart.tzinfo is not None
    until_aware = rule.until.tzinfo is not None
    if until_offset is not None:
        if not until_aware:
            raise ICalError("VTIMEZONE UNTIL must be a UTC date-time")
        return
    if start_aware and not until_aware:
        raise ICalError("UNTIL must be UTC when DTSTART is UTC or has a TZID")
    if not start_aware and until_aware:
        raise ICalError("UNTIL must be floating local time when DTSTART is floating")


def _wall(value: date | datetime) -> date | datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    return value


def _align(bound: date | datetime, wall_start: date | datetime) -> date | datetime:
    """Coerce a bound into the same naive domain as ``wall_start``."""

    if is_date_value(wall_start):
        if isinstance(bound, datetime):
            return bound.date()
        return bound
    if is_date_value(bound):
        return datetime.combine(bound, datetime.min.time())
    assert isinstance(bound, datetime)
    return bound.replace(tzinfo=None)


def _attach(wall: date | datetime, dtstart: date | datetime) -> date | datetime:
    if isinstance(wall, datetime) and isinstance(dtstart, datetime) and dtstart.tzinfo is not None:
        return wall.replace(tzinfo=dtstart.tzinfo)
    return wall


def _year_of(value: date | datetime) -> int:
    return value.year


def _first_index(wall_start: date | datetime, rule: RecurRule, skip_w: date | datetime | None) -> int:
    """First period index that can intersect ``skip_w``, aligned to DTSTART."""

    if skip_w is None or skip_w <= wall_start:
        return 0
    interval = rule.interval
    if rule.freq == "YEARLY":
        # One year early so a BYWEEKNO spill into the previous December is kept.
        return max(0, (skip_w.year - 1 - wall_start.year) // interval)
    if rule.freq == "MONTHLY":
        months = (skip_w.year - wall_start.year) * 12 + (skip_w.month - wall_start.month)
        return max(0, months // interval - 1)
    start_date = wall_start if is_date_value(wall_start) else wall_start.date()
    skip_date = skip_w if is_date_value(skip_w) else skip_w.date()
    if rule.freq == "WEEKLY":
        weeks = (skip_date - start_date).days // 7
        return max(0, weeks // interval - 1)
    if rule.freq == "DAILY":
        days = (skip_date - start_date).days
        return max(0, days // interval - 1)
    assert isinstance(wall_start, datetime) and isinstance(skip_w, datetime)
    seconds = (skip_w - wall_start).total_seconds()
    if rule.freq == "HOURLY":
        return max(0, int(seconds // 3600) // interval - 2)
    if rule.freq == "MINUTELY":
        return max(0, int(seconds // 60) // interval - 2)
    return max(0, int(seconds) // interval - 2)


def _period_lower_bound(wall_start: date | datetime, rule: RecurRule, n: int) -> date | datetime:
    """A value <= every instance produced by period ``n``."""

    interval = rule.interval
    if rule.freq == "YEARLY":
        year = wall_start.year + n * interval
        bound_year = max(1, year - 1)
        # Week 1 can start as early as December 29 of the previous year.
        day = date(bound_year, 12, 28) if year > 1 else date(1, 1, 1)
        return _stamp(day, wall_start, time_min=True)
    if rule.freq == "MONTHLY":
        index = wall_start.year * 12 + (wall_start.month - 1) + n * interval
        year, month0 = divmod(index, 12)
        if year > 9999:
            year, month0 = 9999, 11
        if year < 1:
            year, month0 = 1, 0
        return _stamp(date(year, month0 + 1, 1), wall_start, time_min=True)
    if rule.freq == "WEEKLY":
        start_date = _as_date(wall_start)
        week0 = _week_start(start_date, rule.wkst)
        day = week0 + timedelta(days=7 * interval * n)
        return _stamp(day, wall_start, time_min=True)
    if rule.freq == "DAILY":
        day = _as_date(wall_start) + timedelta(days=interval * n)
        return _stamp(day, wall_start, time_min=True)
    assert isinstance(wall_start, datetime)
    if rule.freq == "HOURLY":
        anchor = wall_start + timedelta(hours=interval * n)
        return anchor.replace(minute=0, second=0, microsecond=0)
    if rule.freq == "MINUTELY":
        anchor = wall_start + timedelta(minutes=interval * n)
        return anchor.replace(second=0, microsecond=0)
    return wall_start + timedelta(seconds=interval * n)


def _stamp(day: date, wall_start: date | datetime, *, time_min: bool) -> date | datetime:
    if is_date_value(wall_start):
        return day
    if time_min:
        return datetime(day.year, day.month, day.day)
    assert isinstance(wall_start, datetime)
    return datetime(day.year, day.month, day.day, wall_start.hour, wall_start.minute, wall_start.second)


def _as_date(value: date | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    return value


def _period_instances(wall_start: date | datetime, rule: RecurRule, n: int) -> list[date | datetime]:
    if rule.freq in {"SECONDLY", "MINUTELY", "HOURLY"}:
        assert isinstance(wall_start, datetime)
        instances = _subdaily_instances(wall_start, rule, n)
    else:
        days = _period_days(wall_start, rule, n)
        if is_date_value(wall_start):
            instances = days
        else:
            assert isinstance(wall_start, datetime)
            instances = _apply_times(days, wall_start, rule)
    unique = sorted(set(instances))
    if rule.bysetpos:
        unique = _apply_bysetpos(unique, rule.bysetpos)
    return unique


def _period_days(wall_start: date | datetime, rule: RecurRule, n: int) -> list[date]:
    start_date = _as_date(wall_start)
    if rule.freq == "YEARLY":
        return _yearly_dates(start_date.year + n * rule.interval, rule, start_date)
    if rule.freq == "MONTHLY":
        index = start_date.year * 12 + (start_date.month - 1) + n * rule.interval
        year, month0 = divmod(index, 12)
        return _monthly_dates(year, month0 + 1, rule, start_date)
    if rule.freq == "WEEKLY":
        week0 = _week_start(start_date, rule.wkst)
        start = week0 + timedelta(days=7 * rule.interval * n)
        days = [start + timedelta(days=offset) for offset in range(7)]
        if rule.byday is not None:
            wanted = {weekday for _ordinal, weekday in rule.byday}
            days = [day for day in days if day.weekday() in wanted]
        else:
            days = [day for day in days if day.weekday() == start_date.weekday()]
        if rule.bymonth is not None:
            days = [day for day in days if day.month in rule.bymonth]
        return days
    day = start_date + timedelta(days=rule.interval * n)
    if rule.bymonth is not None and day.month not in rule.bymonth:
        return []
    if rule.bymonthday is not None and not _monthday_matches(day, rule.bymonthday):
        return []
    if rule.byday is not None and not _weekday_limit(day, rule.byday):
        return []
    return [day]


def _yearly_dates(year: int, rule: RecurRule, dtstart: date) -> list[date]:
    if year < 1 or year > 9999:
        return []
    if rule.byweekno is not None:
        weekdays = {weekday for _ordinal, weekday in rule.byday} if rule.byday else None
        days: list[date] = []
        for weekno in rule.byweekno:
            for day in _dates_for_weekno(year, weekno, rule.wkst):
                if weekdays is not None and day.weekday() not in weekdays:
                    continue
                if rule.bymonth is not None and day.month not in rule.bymonth:
                    continue
                if rule.bymonthday is not None and not _monthday_matches(day, rule.bymonthday):
                    continue
                days.append(day)
        return days
    if rule.byyearday is not None:
        days = []
        for yearday in rule.byyearday:
            day = _date_from_yearday(year, yearday)
            if day is None:
                continue
            if rule.bymonth is not None and day.month not in rule.bymonth:
                continue
            if rule.bymonthday is not None and not _monthday_matches(day, rule.bymonthday):
                continue
            if rule.byday is not None and not _weekday_limit(day, rule.byday):
                continue
            days.append(day)
        return days
    if rule.bymonthday is not None:
        months = rule.bymonth if rule.bymonth is not None else (dtstart.month,)
        days = []
        for month in months:
            for day in _monthdays(year, month, rule.bymonthday):
                if rule.byday is not None and not _weekday_limit(day, rule.byday):
                    continue
                days.append(day)
        return days
    if rule.byday is not None:
        if rule.bymonth is not None:
            days = []
            for month in rule.bymonth:
                days.extend(_byday_in_month(year, month, rule.byday))
            return days
        return _byday_in_year(year, rule.byday)
    months = rule.bymonth if rule.bymonth is not None else (dtstart.month,)
    days = []
    for month in months:
        try:
            days.append(date(year, month, dtstart.day))
        except ValueError:
            continue
    return days


def _monthly_dates(year: int, month: int, rule: RecurRule, dtstart: date) -> list[date]:
    if year < 1 or year > 9999:
        return []
    if rule.bymonth is not None and month not in rule.bymonth:
        return []
    if rule.bymonthday is not None:
        days = _monthdays(year, month, rule.bymonthday)
        if rule.byday is not None:
            days = [day for day in days if _weekday_limit(day, rule.byday)]
        return days
    if rule.byday is not None:
        return _byday_in_month(year, month, rule.byday)
    try:
        return [date(year, month, dtstart.day)]
    except ValueError:
        return []


def _subdaily_instances(wall_start: datetime, rule: RecurRule, n: int) -> list[datetime]:
    if rule.freq == "HOURLY":
        anchor = wall_start + timedelta(hours=rule.interval * n)
        if not _clock_filters(anchor, rule, check_hour=True, check_minute=False):
            return []
        minutes = rule.byminute if rule.byminute is not None else (anchor.minute,)
        seconds = rule.bysecond if rule.bysecond is not None else (anchor.second,)
        return [_at(anchor, anchor.hour, minute, second) for minute in minutes for second in seconds if second != 60]
    if rule.freq == "MINUTELY":
        anchor = wall_start + timedelta(minutes=rule.interval * n)
        if not _clock_filters(anchor, rule, check_hour=True, check_minute=True):
            return []
        seconds = rule.bysecond if rule.bysecond is not None else (anchor.second,)
        return [_at(anchor, anchor.hour, anchor.minute, second) for second in seconds if second != 60]
    anchor = wall_start + timedelta(seconds=rule.interval * n)
    if not _clock_filters(anchor, rule, check_hour=True, check_minute=True, check_second=True):
        return []
    if anchor.second == 60:
        return []
    return [anchor]


def _clock_filters(
    anchor: datetime,
    rule: RecurRule,
    *,
    check_hour: bool,
    check_minute: bool,
    check_second: bool = False,
) -> bool:
    if rule.bymonth is not None and anchor.month not in rule.bymonth:
        return False
    if rule.bymonthday is not None and not _monthday_matches(anchor.date(), rule.bymonthday):
        return False
    if rule.byday is not None and not _weekday_limit(anchor.date(), rule.byday):
        return False
    if rule.byyearday is not None and not _yearday_matches(anchor.date(), rule.byyearday):
        return False
    if check_hour and rule.byhour is not None and anchor.hour not in rule.byhour:
        return False
    if check_minute and rule.byminute is not None and anchor.minute not in rule.byminute:
        return False
    if check_second and rule.bysecond is not None and anchor.second not in rule.bysecond:
        return False
    return True


def _apply_times(days: list[date], dtstart: datetime, rule: RecurRule) -> list[datetime]:
    hours = rule.byhour if rule.byhour is not None else (dtstart.hour,)
    minutes = rule.byminute if rule.byminute is not None else (dtstart.minute,)
    seconds = rule.bysecond if rule.bysecond is not None else (dtstart.second,)
    found = []
    for day in days:
        for hour in hours:
            for minute in minutes:
                for second in seconds:
                    if second == 60 or not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
                        continue
                    found.append(datetime(day.year, day.month, day.day, hour, minute, second))
    return found


def _at(anchor: datetime, hour: int, minute: int, second: int) -> datetime:
    return anchor.replace(hour=hour, minute=minute, second=second, microsecond=0)


def _apply_bysetpos(instances: list, positions: tuple[int, ...]) -> list:
    count = len(instances)
    picked = []
    for pos in positions:
        index = pos - 1 if pos > 0 else count + pos
        if 0 <= index < count:
            picked.append(instances[index])
    return sorted(set(picked))


def _week_start(day: date, wkst: int) -> date:
    delta = (day.weekday() - wkst) % 7
    return day - timedelta(days=delta)


def _week1_start(year: int, wkst: int) -> date:
    # January 4 is always inside week 1: the first week with at least four days.
    return _week_start(date(year, 1, 4), wkst)


def _weeks_in_year(year: int, wkst: int) -> int:
    start = _week1_start(year, wkst)
    last = _week_start(date(year, 12, 28), wkst)
    return ((last - start).days // 7) + 1


def _dates_for_weekno(year: int, weekno: int, wkst: int) -> list[date]:
    total = _weeks_in_year(year, wkst)
    if weekno < 0:
        weekno = total + weekno + 1
    if not 1 <= weekno <= total:
        return []
    start = _week1_start(year, wkst) + timedelta(days=7 * (weekno - 1))
    return [start + timedelta(days=offset) for offset in range(7)]


def _date_from_yearday(year: int, yearday: int) -> date | None:
    total = 366 if calendar.isleap(year) else 365
    if yearday < 0:
        yearday = total + yearday + 1
    if not 1 <= yearday <= total:
        return None
    return date(year, 1, 1) + timedelta(days=yearday - 1)


def _yearday_matches(day: date, yeardays: tuple[int, ...]) -> bool:
    number = day.timetuple().tm_yday
    total = 366 if calendar.isleap(day.year) else 365
    negative = number - total - 1
    return number in yeardays or negative in yeardays


def _monthdays(year: int, month: int, monthdays: tuple[int, ...]) -> list[date]:
    last = calendar.monthrange(year, month)[1]
    found: list[int] = []
    for monthday in monthdays:
        if monthday > 0 and monthday <= last:
            found.append(monthday)
        elif monthday < 0:
            dom = last + monthday + 1
            if 1 <= dom <= last:
                found.append(dom)
    return [date(year, month, dom) for dom in sorted(set(found))]


def _monthday_matches(day: date, monthdays: tuple[int, ...]) -> bool:
    last = calendar.monthrange(day.year, day.month)[1]
    negative = day.day - last - 1
    return day.day in monthdays or negative in monthdays


def _weekday_limit(day: date, byday: tuple[tuple[int | None, int], ...]) -> bool:
    # When BYDAY limits (BYMONTHDAY or BYYEARDAY already chose the day),
    # only the weekday is consulted. Ordinals apply to expand, not limit.
    return day.weekday() in {weekday for _ordinal, weekday in byday}


def _nth_weekday_of_month(year: int, month: int, ordinal: int, weekday: int) -> date | None:
    last_day = calendar.monthrange(year, month)[1]
    if ordinal > 0:
        first = date(year, month, 1)
        delta = (weekday - first.weekday()) % 7
        dom = 1 + delta + (ordinal - 1) * 7
        if dom > last_day:
            return None
        return date(year, month, dom)
    last = date(year, month, last_day)
    delta = (last.weekday() - weekday) % 7
    dom = last_day - delta + (ordinal + 1) * 7
    if dom < 1:
        return None
    return date(year, month, dom)


def _byday_in_month(year: int, month: int, byday: tuple[tuple[int | None, int], ...]) -> list[date]:
    found: list[date] = []
    for ordinal, weekday in byday:
        if ordinal is None:
            first = date(year, month, 1)
            delta = (weekday - first.weekday()) % 7
            day = first + timedelta(days=delta)
            while day.month == month:
                found.append(day)
                day += timedelta(days=7)
        else:
            landed = _nth_weekday_of_month(year, month, ordinal, weekday)
            if landed is not None:
                found.append(landed)
    return found


def _nth_weekday_of_year(year: int, ordinal: int, weekday: int) -> date | None:
    if ordinal > 0:
        first = date(year, 1, 1)
        delta = (weekday - first.weekday()) % 7
        landed = first + timedelta(days=delta + (ordinal - 1) * 7)
        if landed.year == year:
            return landed
        return None
    last = date(year, 12, 31)
    delta = (last.weekday() - weekday) % 7
    landed = last - timedelta(days=delta + (-ordinal - 1) * 7)
    if landed.year == year:
        return landed
    return None


def _byday_in_year(year: int, byday: tuple[tuple[int | None, int], ...]) -> list[date]:
    found: list[date] = []
    for ordinal, weekday in byday:
        if ordinal is None:
            first = date(year, 1, 1)
            delta = (weekday - first.weekday()) % 7
            day = first + timedelta(days=delta)
            while day.year == year:
                found.append(day)
                day += timedelta(days=7)
        else:
            landed = _nth_weekday_of_year(year, ordinal, weekday)
            if landed is not None:
                found.append(landed)
    return found


def _local_exists(wall: date | datetime, tzinfo) -> bool:
    """False when ``wall`` is a local time skipped by a DST spring-forward."""

    if tzinfo is None or not isinstance(wall, datetime):
        return True
    if tzinfo is timezone.utc:
        return True
    aware = wall.replace(tzinfo=tzinfo)
    try:
        back = aware.astimezone(timezone.utc).astimezone(tzinfo)
    except (OverflowError, OSError, ValueError):
        return True
    return back.replace(tzinfo=None) == wall


def _until_includes(wall: date | datetime, rule: RecurRule, tzinfo, until_offset: timedelta | None) -> bool:
    until = rule.until
    if until is None:
        return True
    if is_date_value(wall):
        assert is_date_value(until)
        return wall <= until
    assert isinstance(wall, datetime) and isinstance(until, datetime)
    if until.tzinfo is None:
        return wall <= until.replace(tzinfo=None)
    if until_offset is not None:
        inst_utc = (wall - until_offset).replace(tzinfo=timezone.utc)
    elif tzinfo is not None:
        inst_utc = wall.replace(tzinfo=tzinfo).astimezone(timezone.utc)
    else:
        inst_utc = wall.replace(tzinfo=timezone.utc)
    return inst_utc <= until.astimezone(timezone.utc)
