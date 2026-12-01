"""poetry.lock package names and versions, without a dependency graph."""

from __future__ import annotations

from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.generate import generate
from tests.conftest import SERIAL, assert_header, by_purl, run_cli


def test_packages_are_normalized_and_have_no_edges(fixtures: Path) -> None:
    result = generate(fixtures / "poetry" / "poetry.lock", serial_number=SERIAL)
    document = result.document
    assert result.warnings == []
    assert_header(document)
    assert document["serialNumber"] == SERIAL
    assert "dependencies" not in document
    root = document["metadata"]["component"]
    assert root == {"type": "application", "bom-ref": "application", "name": "application"}

    components = by_purl(document)
    assert list(components) == [
        "pkg:pypi/flask@3.0.2",
        "pkg:pypi/werkzeug@3.0.1",
    ]
    assert components["pkg:pypi/flask@3.0.2"]["name"] == "flask"
    assert components["pkg:pypi/flask@3.0.2"]["version"] == "3.0.2"
    assert "hashes" not in components["pkg:pypi/flask@3.0.2"]
    assert components["pkg:pypi/werkzeug@3.0.1"]["name"] == "werkzeug"


def test_second_version_warns_and_duplicate_purl_is_kept_once(tmp_path: Path) -> None:
    lock = tmp_path / "poetry.lock"
    lock.write_text(
        "\n".join(
            [
                "[[package]]",
                'name = "Beautiful_Soup"',
                'version = "4.12.0"',
                "[[package]]",
                'name = "beautiful.soup"',
                'version = "4.12.0"',
                "[[package]]",
                'name = "beautiful-soup"',
                'version = "4.12.3"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = generate(lock, serial_number=SERIAL)
    assert result.warnings == [
        "poetry.lock: duplicate package pkg:pypi/beautiful-soup@4.12.0; keeping the first",
        "poetry.lock: beautiful-soup is also pinned at 4.12.0; recording 4.12.3 as well",
    ]
    components = by_purl(result.document)
    assert list(components) == [
        "pkg:pypi/beautiful-soup@4.12.0",
        "pkg:pypi/beautiful-soup@4.12.3",
    ]
    assert "dependencies" not in result.document


def test_sniff_beats_cargo_and_format_override(tmp_path: Path, fixtures: Path) -> None:
    text = (fixtures / "poetry" / "poetry.lock").read_text(encoding="utf-8")
    sniffed = tmp_path / "locked.toml"
    sniffed.write_text(text, encoding="utf-8")
    document = generate(sniffed).document
    assert document["components"][0]["purl"].startswith("pkg:pypi/")

    renamed = tmp_path / "notes.txt"
    renamed.write_text(text, encoding="utf-8")
    overridden = generate(renamed, lockfile_format="poetry")
    assert overridden.document["components"][0]["name"] == "flask"


def test_invalid_lockfile_errors(tmp_path: Path) -> None:
    empty = tmp_path / "poetry.lock"
    empty.write_text("[metadata]\nlock-version = '2.0'\n", encoding="utf-8")
    with pytest.raises(LockfileError, match="no \\[\\[package\\]\\] entries"):
        generate(empty)

    broken = tmp_path / "poetry.lock"
    broken.write_text("[\n", encoding="utf-8")
    with pytest.raises(LockfileError, match="invalid TOML"):
        generate(broken)

    nameless = tmp_path / "poetry.lock"
    nameless.write_text('[[package]]\nversion = "1.0.0"\n', encoding="utf-8")
    with pytest.raises(LockfileError, match="missing name"):
        generate(nameless)


def test_cli_writes_sbom(fixtures: Path) -> None:
    completed = run_cli(str(fixtures / "poetry" / "poetry.lock"))
    assert completed.returncode == 0
    assert completed.stderr == ""
    assert "pkg:pypi/flask@3.0.2" in completed.stdout
    assert '"dependencies"' not in completed.stdout
