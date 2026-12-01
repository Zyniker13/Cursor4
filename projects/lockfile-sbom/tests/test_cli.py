"""CLI detection, exit codes, and the written document."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError, UnsupportedLockfile
from lockfile_sbom.generate import generate
from tests.conftest import FIXTURES, SERIAL_RE, run_cli


def test_help_and_missing_arguments() -> None:
    help_run = run_cli("--help")
    assert help_run.returncode == 0
    assert "CycloneDX" in help_run.stdout

    missing = run_cli()
    assert missing.returncode == 2
    assert "lockfile path is required" in missing.stderr


def test_writes_sbom_and_stdout(tmp_path: Path) -> None:
    destination = tmp_path / "sbom.json"
    source = FIXTURES / "npm-v3" / "package-lock.json"
    completed = run_cli(str(source), "-o", str(destination))
    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""
    text = destination.read_text(encoding="utf-8")
    assert text.endswith("\n")
    document = json.loads(text)
    assert document["bomFormat"] == "CycloneDX"
    assert document["specVersion"] == "1.6"
    assert document["version"] == 1
    assert SERIAL_RE.match(document["serialNumber"])
    assert document["metadata"]["component"]["name"] == "demo-app"
    assert any(component["purl"] == "pkg:npm/leftpad@1.2.0" for component in document["components"])

    stdout_run = run_cli(str(source))
    assert stdout_run.returncode == 0
    assert json.loads(stdout_run.stdout)["bomFormat"] == "CycloneDX"


def test_unknown_file_and_deferred_ecosystems_exit_nonzero(tmp_path: Path) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_text("hello\n", encoding="utf-8")
    unknown = run_cli(str(notes), "-o", str(tmp_path / "out.json"))
    assert unknown.returncode == 1
    assert "not a supported lockfile" in unknown.stderr
    assert not (tmp_path / "out.json").exists()

    pins = tmp_path / "pins.txt"
    pins.write_text("requests==2.0.0\n", encoding="utf-8")
    guessed = run_cli(str(pins), "-o", str(tmp_path / "pins.json"))
    assert guessed.returncode == 1

    deferred = run_cli(str(FIXTURES / "pnpm-lock.yaml"), "-o", str(tmp_path / "pnpm.json"))
    assert deferred.returncode == 1
    assert "deferred" in deferred.stderr

    for name in ("poetry.lock", "uv.lock", "pom.xml", "build.gradle", "build.gradle.kts"):
        path = tmp_path / name
        path.write_text("deferred\n", encoding="utf-8")
        result = run_cli(str(path), "-o", str(tmp_path / "ignored.json"))
        assert result.returncode == 1
        assert "deferred" in result.stderr


def test_invalid_inputs_exit_nonzero(tmp_path: Path) -> None:
    missing = run_cli(str(tmp_path / "missing" / "package-lock.json"), "-o", str(tmp_path / "a.json"))
    assert missing.returncode == 1
    assert "no such file" in missing.stderr

    old = run_cli(str(FIXTURES / "npm-v1" / "package-lock.json"), "-o", str(tmp_path / "old.json"))
    assert old.returncode == 1
    assert "only v2 and v3" in old.stderr

    broken = tmp_path / "package-lock.json"
    broken.write_text("{", encoding="utf-8")
    invalid = run_cli(str(broken), "-o", str(tmp_path / "bad.json"))
    assert invalid.returncode == 1
    assert "invalid JSON" in invalid.stderr

    gosum = tmp_path / "go.sum"
    gosum.write_text("not a sum file\n", encoding="utf-8")
    bad_go = run_cli(str(gosum), "-o", str(tmp_path / "go.json"))
    assert bad_go.returncode == 1
    assert "not a go.sum record" in bad_go.stderr

    cargo = tmp_path / "Cargo.lock"
    cargo.write_text("version = 3\n", encoding="utf-8")
    bad_cargo = run_cli(str(cargo), "-o", str(tmp_path / "cargo.json"))
    assert bad_cargo.returncode == 1
    assert "no [[package]] entries" in bad_cargo.stderr

    nested = tmp_path / "missing-dir" / "sbom.json"
    no_dir = run_cli(str(FIXTURES / "go" / "go.sum"), "-o", str(nested))
    assert no_dir.returncode == 2
    assert "output directory" in no_dir.stderr


def test_requirements_warnings_on_stderr_do_not_fail(tmp_path: Path) -> None:
    destination = tmp_path / "sbom.json"
    completed = run_cli(
        str(FIXTURES / "pip" / "requirements.txt"),
        "-o",
        str(destination),
    )
    assert completed.returncode == 0
    assert "warning: requirements.txt:8: unpinned requirement ignored: numpy>=1.26" in completed.stderr
    assert "warning: requirements.txt:10: editable requirement skipped (deferred)" in completed.stderr
    document = json.loads(destination.read_text(encoding="utf-8"))
    assert "dependencies" not in document
    assert any(component["purl"] == "pkg:pypi/flask@3.0.2" for component in document["components"])


def test_format_override_and_content_sniffing(tmp_path: Path) -> None:
    pins = tmp_path / "pins.txt"
    pins.write_text("Flask==3.0.2\n", encoding="utf-8")
    with pytest.raises(LockfileError, match="not a supported lockfile"):
        generate(pins)
    overridden = generate(pins, lockfile_format="requirements", serial_number="urn:uuid:12345678-1234-4234-8234-123456789abc")
    assert overridden.document["components"][0]["purl"] == "pkg:pypi/flask@3.0.2"

    cli_override = run_cli(str(pins), "--format", "requirements")
    assert cli_override.returncode == 0
    assert json.loads(cli_override.stdout)["components"][0]["name"] == "flask"

    sniffed = tmp_path / "deps.lock.json"
    sniffed.write_text(
        (FIXTURES / "npm-v3" / "package-lock.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert generate(sniffed).document["metadata"]["component"]["name"] == "demo-app"

    cargo = tmp_path / "locked.toml"
    cargo.write_text(
        (FIXTURES / "cargo" / "Cargo.lock").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert generate(cargo).document["metadata"]["component"]["name"] == "demo-app"

    shrinkwrap = tmp_path / "npm-shrinkwrap.json"
    shrinkwrap.write_text(
        (FIXTURES / "npm-v2" / "package-lock.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    assert generate(shrinkwrap).document["metadata"]["component"]["name"] == "demo-v2"

    dev_reqs = tmp_path / "requirements-dev.txt"
    dev_reqs.write_text("colorama==0.4.6\n", encoding="utf-8")
    assert generate(dev_reqs).document["components"][0]["purl"] == "pkg:pypi/colorama@0.4.6"

    alt_reqs = tmp_path / "dev-requirements.txt"
    alt_reqs.write_text("colorama==0.4.6\n", encoding="utf-8")
    assert generate(alt_reqs).document["components"][0]["name"] == "colorama"


def test_uppercase_serial_is_rejected(fixtures: Path) -> None:
    with pytest.raises(LockfileError, match="serialNumber"):
        generate(
            fixtures / "go" / "go.sum",
            serial_number="urn:uuid:12345678-1234-4234-8234-123456789ABC",
        )


def test_deferred_names_raise_before_parsing(tmp_path: Path) -> None:
    poetry = tmp_path / "poetry.lock"
    poetry.write_text("[metadata]\n", encoding="utf-8")
    with pytest.raises(UnsupportedLockfile, match="deferred"):
        generate(poetry)
