"""CLI and combined explanation for a hand-written message and DNS fixture."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from mailauth.__main__ import main
from mailauth.explain import explain

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = ROOT / "tests" / "fixtures" / "pass.eml"
DNS = ROOT / "tests" / "fixtures" / "pass.dns.json"


def test_module_cli_prints_the_deciding_clause() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mailauth",
            str(MESSAGE),
            str(DNS),
            "--ip",
            "203.0.113.5",
            "--identity",
            "alice@example.com",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "SPF: pass" in proc.stdout
    assert "decided by: ip4:203.0.113.5 matched -> pass" in proc.stdout
    assert "DKIM: none" in proc.stdout
    assert "decided by: no DKIM-Signature header field" in proc.stdout
    assert "DMARC: pass" in proc.stdout
    assert "disposition: none" in proc.stdout
    assert "SPF aligned (relaxed): example.com and example.com" in proc.stdout
    assert "Summary: DMARC pass disposition=none; SPF pass; DKIM none" in proc.stdout


def test_cli_json_and_null_identity() -> None:
    assert main(
        [str(MESSAGE), str(DNS), "--ip", "203.0.113.5", "--identity", "alice@example.com", "--json"]
    ) == 0
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mailauth",
            str(MESSAGE),
            str(DNS),
            "--ip",
            "203.0.113.5",
            "--identity",
            "alice@example.com",
            "--json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["spf"]["result"] == "pass"
    assert payload["dmarc"]["result"] == "pass"
    assert payload["dmarc"]["disposition"] == "none"
    assert payload["dkim"] == []


def test_missing_file_is_a_usage_error() -> None:
    code = main(
        ["missing.eml", str(DNS), "--ip", "203.0.113.5", "--identity", "alice@example.com"]
    )
    assert code == 1


def test_explain_matches_the_fixture() -> None:
    report = explain(
        MESSAGE.read_bytes(),
        json.loads(DNS.read_text(encoding="utf-8")),
        "203.0.113.5",
        "alice@example.com",
    )
    assert report.spf.result == "pass"
    assert report.dmarc.result == "pass"
    assert "decided by" in str(report)
