"""VTIMEZONE observances as a ``datetime.tzinfo``.

The offset at a moment is the TZOFFSETTO of the STANDARD or DAYLIGHT
observance with the latest onset at or before that moment (RFC 5545
§3.6.5). Onset instants come from the observance DTSTART, RRULE, and
RDATE. Each onset's UTC time is the floating local time interpreted with
TZOFFSETFROM.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo

from ical_recur.rrule import RecurRule, iter_rule_starts


@dataclass(frozen=True)
class Observance:
    """One STANDARD or DAYLIGHT sub-component."""

    kind: str
    dtstart: datetime
    offset_from: timedelta
    offset_to: timedelta
    rrules: tuple[RecurRule, ...]
    rdates: tuple[datetime, ...]
    tzname: str | None = None


@dataclass(frozen=True)
class _Transition:
    utc: datetime
    offset_from: timedelta
    offset_to: timedelta
    kind: str
    local_onset: datetime
    tzname: str | None


class VTimeZone(tzinfo):
    """A tzinfo built from one embedded VTIMEZONE component."""

    def __init__(self, key: str, observances: list[Observance]):
        self.key = key
        self._observances = list(observances)
        standards = [obs.offset_to for obs in observances if obs.kind == "STANDARD"]
        if standards:
            self._standard = standards[-1]
        elif observances:
            self._standard = observances[0].offset_to
        else:
            self._standard = timedelta(0)
        self._lo: int | None = None
        self._hi: int | None = None
        self._transitions: list[_Transition] = []
        self._utc_keys: list[datetime] = []
        self._initial = timedelta(0)

    def __repr__(self) -> str:
        return f"VTimeZone({self.key!r})"

    def tzname(self, dt: datetime | None) -> str:
        if dt is None:
            return self.key
        self._prepare(dt.year)
        utc, _off = self._resolve_utc(dt.replace(tzinfo=None), getattr(dt, "fold", 0))
        if utc is None:
            return self.key
        trans = self._transition_at(utc)
        if trans is not None and trans.tzname:
            return trans.tzname
        return self.key

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        if dt is None:
            return None
        _utc, offset = self._resolve_utc(dt.replace(tzinfo=None), getattr(dt, "fold", 0))
        return offset

    def dst(self, dt: datetime | None) -> timedelta | None:
        offset = self.utcoffset(dt)
        if offset is None:
            return None
        return offset - self._standard

    def fromutc(self, dt: datetime) -> datetime:
        if not isinstance(dt, datetime):
            raise TypeError("fromutc() requires a datetime")
        if dt.tzinfo is not self:
            raise ValueError("fromutc() requires dt.tzinfo is this VTimeZone")
        utc = dt.replace(tzinfo=timezone.utc)
        self._prepare(utc.year)
        offset = self._offset_at_utc(utc)
        local = dt.replace(tzinfo=None) + offset
        fold = 0
        matches = self._matches(local)
        if len(matches) >= 2 and matches[-1][0] == utc:
            fold = 1
        return local.replace(tzinfo=self, fold=fold)

    def _prepare(self, year: int) -> None:
        lo = max(1, year - 1)
        hi = min(9998, year + 1)
        if self._lo is not None and self._lo <= lo and self._hi >= hi:
            return
        if self._lo is not None:
            lo = min(self._lo, lo)
            hi = max(self._hi, hi)
        transitions = _build_transitions(self._observances, lo, hi)
        self._transitions = transitions
        self._utc_keys = [item.utc for item in transitions]
        self._initial = transitions[0].offset_from if transitions else self._fallback_initial()
        self._lo = lo
        self._hi = hi

    def _fallback_initial(self) -> timedelta:
        if not self._observances:
            return timedelta(0)
        earliest = min(self._observances, key=lambda obs: obs.dtstart)
        return earliest.offset_from

    def _offset_at_utc(self, utc: datetime) -> timedelta:
        if self._lo is None or utc.year < self._lo or utc.year > self._hi:
            self._prepare(utc.year)
        index = bisect.bisect_right(self._utc_keys, utc) - 1
        if index < 0:
            return self._initial
        return self._transitions[index].offset_to

    def _transition_at(self, utc: datetime) -> _Transition | None:
        index = bisect.bisect_right(self._utc_keys, utc) - 1
        if index < 0:
            return None
        return self._transitions[index]

    def _matches(self, naive: datetime, _depth: int = 0) -> list[tuple[datetime, timedelta]]:
        """Valid (utc, offset) readings of a wall time, earliest UTC first."""

        self._prepare(min(naive.year, 9998))
        offsets: list[timedelta] = []
        for offset in (
            self._initial,
            *(item.offset_from for item in self._transitions),
            *(item.offset_to for item in self._transitions),
        ):
            if offset not in offsets:
                offsets.append(offset)
        found: list[tuple[datetime, timedelta]] = []
        for offset in offsets:
            utc = (naive - offset).replace(tzinfo=timezone.utc)
            # A match may sit in an adjacent year; widen the cache once and retry.
            if _depth < 2 and (self._lo is None or utc.year < self._lo or utc.year > self._hi):
                self._prepare(min(utc.year, 9998))
                return self._matches(naive, _depth + 1)
            if self._offset_at_utc(utc) == offset:
                found.append((utc, offset))
        found.sort(key=lambda item: item[0])
        return found

    def _resolve_utc(self, naive: datetime, fold: int) -> tuple[datetime | None, timedelta]:
        matches = self._matches(naive)
        if matches:
            chosen = matches[-1] if fold and len(matches) > 1 else matches[0]
            return chosen
        return None, self._offset_before_gap(naive)

    def _offset_before_gap(self, naive: datetime) -> timedelta:
        """Offset before a spring-forward gap (RFC 5545 §3.3.5)."""

        self._prepare(naive.year)
        for trans in self._transitions:
            delta = trans.offset_to - trans.offset_from
            if delta <= timedelta(0):
                continue
            if trans.local_onset <= naive < trans.local_onset + delta:
                return trans.offset_from
        return self._initial


def _build_transitions(observances: list[Observance], year_lo: int, year_hi: int) -> list[_Transition]:
    window_start = datetime(year_lo, 1, 1)
    window_end = datetime(year_hi + 1, 1, 1)
    found: list[_Transition] = []
    for obs in observances:
        onsets: list[datetime] = []
        anchor = _latest_onset(obs, window_start)
        if anchor is not None:
            onsets.append(anchor)
        if window_start <= obs.dtstart < window_end:
            onsets.append(obs.dtstart)
        for extra in obs.rdates:
            if window_start <= extra < window_end or (anchor is None and extra <= window_start):
                onsets.append(extra)
        for rule in obs.rrules:
            onsets.extend(
                iter_rule_starts(
                    obs.dtstart,
                    rule,
                    skip_before=window_start,
                    stop_before=window_end,
                    until_offset=obs.offset_from,
                )
            )
        seen: set[datetime] = set()
        for onset in onsets:
            if onset in seen or onset >= window_end:
                continue
            seen.add(onset)
            utc = (onset - obs.offset_from).replace(tzinfo=timezone.utc)
            found.append(
                _Transition(
                    utc=utc,
                    offset_from=obs.offset_from,
                    offset_to=obs.offset_to,
                    kind=obs.kind,
                    local_onset=onset,
                    tzname=obs.tzname,
                )
            )
    found.sort(key=lambda item: item.utc)
    # If two observances share an onset instant, the later one in this list
    # wins inside bisect_right. Stable sort keeps file order for equal UTC.
    return found


def _latest_onset(obs: Observance, moment: datetime) -> datetime | None:
    """Latest onset of ``obs`` at or before ``moment``."""

    latest: datetime | None = obs.dtstart if obs.dtstart <= moment else None
    limit = moment + timedelta(seconds=1)
    for rule in obs.rrules:
        for onset in iter_rule_starts(obs.dtstart, rule, stop_before=limit, until_offset=obs.offset_from):
            if onset <= moment:
                latest = onset
    for extra in obs.rdates:
        if extra <= moment and (latest is None or extra > latest):
            latest = extra
    return latest
