"""python -m mime_parser prints a JSON summary."""

from __future__ import annotations

import json
import subprocess
import sys

from mime_parser import parse, summarize
from mime_parser.cli import main


def test_summary_reports_sizes_and_utf8_preview_only():
    text = parse(b"Subject: Caf\xc3\xa9\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nCaf\xc3\xa9\r\n")
    summary = summarize(text)
    assert summary["headers"][0] == {"name": "Subject", "value": "Caf\u00e9"}
    assert summary["content_type"] == "text/plain"
    assert summary["body"]["size"] == len("Caf\u00e9\r\n".encode("utf-8"))
    assert summary["body"]["preview"] == "Caf\u00e9\r\n"
    assert summary["parts"] == []
    assert summary["error"] is None

    binary = parse(
        b"Content-Type: application/octet-stream\r\n"
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"//79"
    )
    described = summarize(binary)["body"]
    assert described["size"] == 3
    assert described["preview"] is None
    assert binary.body == b"\xff\xfe\xfd"

    huge = parse(b"Content-Type: text/plain; charset=utf-8\r\n\r\n" + (b"a" * 300))
    huge_body = summarize(huge)["body"]
    assert huge_body["size"] == 300
    assert huge_body["preview"] == "a" * 240
    assert huge_body["truncated"] is True


def test_module_prints_part_tree_and_does_not_crash_on_a_bad_part(tmp_path):
    path = tmp_path / "message.eml"
    path.write_bytes(
        b"Subject: Tree\r\n"
        b"Content-Type: multipart/mixed; boundary=outer\r\n"
        b"\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"sibling\r\n"
        b"--outer\r\n"
        b"Content-Type: multipart/mixed; boundary=missing\r\n"
        b"\r\n"
        b"no delimiter here\r\n"
        b"--outer\r\n"
        b"Content-Type: application/octet-stream\r\n"
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"//79\r\n"
        b"--outer--\r\n"
    )
    completed = subprocess.run(
        [sys.executable, "-m", "mime_parser", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    summary = json.loads(completed.stdout)
    assert summary["content_type"] == "multipart/mixed"
    assert summary["headers"][0]["name"] == "Subject"
    assert [part["content_type"] for part in summary["parts"]] == [
        "text/plain",
        "multipart/mixed",
        "application/octet-stream",
    ]
    assert summary["parts"][0]["body"] == {"size": len(b"sibling"), "preview": "sibling"}
    assert summary["parts"][0]["error"] is None
    assert summary["parts"][1]["error"]["code"] == "boundary_not_found"
    assert summary["parts"][2]["body"]["size"] == 3
    assert summary["parts"][2]["body"]["preview"] is None


def test_module_exit_codes(tmp_path, capsys):
    missing = main(["no-such-file.eml"])
    assert missing == 2

    usage = main([])
    assert usage == 2

    unframed = tmp_path / "bad.eml"
    unframed.write_bytes(b"not a message")
    assert main([str(unframed)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "unframed"
