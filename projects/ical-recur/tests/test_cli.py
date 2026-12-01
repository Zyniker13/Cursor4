"""CLI prints one ISO start per line."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cli_prints_iso_starts_for_every_event(tmp_path: Path):
    ics = tmp_path / "cal.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\n"
        "VERSION:2.0\n"
        "BEGIN:VEVENT\n"
        "UID:later\n"
        "SUMMARY:Later\n"
        "DTSTART:20260103T150000Z\n"
        "RRULE:FREQ=DAILY;COUNT=1\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:all-day\n"
        "DTSTART;VALUE=DATE:20260102\n"
        "END:VEVENT\n"
        "BEGIN:VEVENT\n"
        "UID:float\n"
        "DTSTART:20260101T090000\n"
        "RRULE:FREQ=DAILY;COUNT=1\n"
        "END:VEVENT\n"
        "END:VCALENDAR\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ical_recur",
            str(ics),
            "--start",
            "2026-01-01",
            "--end",
            "2026-04-01",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "2026-01-01T09:00:00",
        "2026-01-02",
        "2026-01-03T15:00:00+00:00",
    ]


def test_cli_reports_unknown_timezone(tmp_path: Path):
    ics = tmp_path / "bad.ics"
    ics.write_text(
        "BEGIN:VCALENDAR\n"
        "BEGIN:VEVENT\n"
        "DTSTART;TZID=Not/ARealZone:20260101T000000\n"
        "END:VEVENT\n"
        "END:VCALENDAR\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "ical_recur", str(ics), "--start", "2026-01-01", "--end", "2026-02-01"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "Not/ARealZone" in result.stderr
