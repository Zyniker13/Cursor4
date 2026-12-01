"""Command line: expand a calendar file inside a half-open window."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime
from pathlib import Path

from ical_recur.errors import ICalError
from ical_recur.expand import expand, sort_key
from ical_recur.parser import parse

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ical_recur",
        description="Expand VEVENT recurrences and print each start, one per line.",
    )
    parser.add_argument("file", help="Path to an iCalendar file")
    parser.add_argument("--start", required=True, help="Inclusive window start (YYYY-MM-DD or ISO datetime)")
    parser.add_argument("--end", required=True, help="Exclusive window end (YYYY-MM-DD or ISO datetime)")
    args = parser.parse_args(argv)
    try:
        text = Path(args.file).read_text(encoding="utf-8")
        calendar = parse(text)
        start = parse_bound(args.start)
        end = parse_bound(args.end)
        occurrences = []
        for event in calendar.events:
            occurrences.extend(expand(event, start, end))
        occurrences.sort(key=sort_key)
        for occurrence in occurrences:
            print(_format_when(occurrence.dtstart))
    except (OSError, ICalError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def parse_bound(value: str) -> date | datetime:
    """Parse a CLI window bound.

    A calendar date stays a ``date``. ``Z`` and numeric offsets become aware
    datetimes. Anything else is a floating datetime.
    """

    text = value.strip()
    if _DATE_RE.fullmatch(text):
        return date.fromisoformat(text)
    if text.endswith(("z", "Z")):
        return datetime.fromisoformat(text[:-1] + "+00:00")
    return datetime.fromisoformat(text)


def _format_when(value: date | datetime) -> str:
    return value.isoformat()


if __name__ == "__main__":
    sys.exit(main())
