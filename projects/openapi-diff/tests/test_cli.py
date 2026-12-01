"""CLI exit codes, including library-level exit behavior."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from openapi_diff import SpecError, diff_paths, exit_code_for
from openapi_diff.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def test_exit_code_for_empty_and_mixed() -> None:
    assert exit_code_for([]) == 0
    assert exit_code_for([{"rule": "path-added", "breaking": False}]) == 0
    assert exit_code_for([{"rule": "path-removed", "breaking": True}]) == 1


def test_cli_description_only_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    old = FIXTURES / "description-changed" / "old.yaml"
    new = FIXTURES / "description-changed" / "new.yaml"
    code = main(["openapi_diff", str(old), str(new)])
    captured = capsys.readouterr()
    assert code == 0
    assert exit_code_for(json.loads(captured.out)) == 0
    assert captured.err == ""


def test_cli_breaking_exits_one_and_prints_json(capsys: pytest.CaptureFixture[str]) -> None:
    old = FIXTURES / "path-removed" / "old.yaml"
    new = FIXTURES / "path-removed" / "new.yaml"
    code = main(["openapi_diff", str(old), str(new)])
    captured = capsys.readouterr()
    assert code == 1
    payload = json.loads(captured.out)
    assert payload[0]["rule"] == "path-removed"
    assert payload[0]["breaking"] is True


def test_cli_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["openapi_diff"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage" in captured.err


def test_cli_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["openapi_diff", "no-such-old.yaml", "no-such-new.yaml"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err


def test_cli_rejects_invalid_yaml(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text(":\n  - [\n", encoding="utf-8")
    code = main(["openapi_diff", str(path), str(path)])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "error:" in captured.err


def test_cli_rejects_swagger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "swagger.yaml"
    path.write_text(
        "swagger: '2.0'\ninfo:\n  title: T\n  version: '1'\npaths: {}\n",
        encoding="utf-8",
    )
    with pytest.raises(SpecError):
        diff_paths(path, path)
    code = main(["openapi_diff", str(path), str(path)])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""


def test_module_invocation_matches_library() -> None:
    old = FIXTURES / "type-narrowed" / "old.yaml"
    new = FIXTURES / "type-narrowed" / "new.yaml"
    result = subprocess.run(
        [sys.executable, "-m", "openapi_diff", str(old), str(new)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout) == diff_paths(old, new)
    assert result.stderr == ""
