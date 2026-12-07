"""pnpm-lock.yaml v6 and v9: names, versions, integrity, and edges."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError, UnsupportedLockfile
from lockfile_sbom.generate import generate
from tests.conftest import SERIAL, assert_closed_graph, assert_header, by_purl, run_cli

PAYLOADS = {
    "pkg:npm/is-odd@3.0.1": b"pnpm-is-odd",
    "pkg:npm/%40demo/kit@0.1.0": b"pnpm-kit",
    "pkg:npm/left-pad@1.2.0": b"pnpm-left-pad",
    "pkg:npm/is-number@7.0.0": b"pnpm-is-number",
    "pkg:npm/react@18.2.0": b"pnpm-react",
    "pkg:npm/aliased@9.9.9": b"pnpm-aliased",
}


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def test_v9_importers_snapshots_and_integrity(fixtures: Path) -> None:
    result = generate(fixtures / "pnpm-lock.yaml", serial_number=SERIAL)
    document = result.document
    assert result.warnings == []
    assert_header(document)
    assert document["serialNumber"] == SERIAL
    root = document["metadata"]["component"]
    assert root == {"type": "application", "bom-ref": "application", "name": "application"}

    components = by_purl(document)
    assert list(components) == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/is-number@7.0.0",
        "pkg:npm/is-odd@3.0.1",
        "pkg:npm/left-pad@1.2.0",
    ]
    for purl, payload in PAYLOADS.items():
        if purl not in components:
            continue
        assert components[purl]["hashes"] == [{"alg": "SHA-256", "content": _sha256(payload)}]
        assert components[purl]["version"]
        assert components[purl]["name"]

    assert components["pkg:npm/%40demo/kit@0.1.0"]["name"] == "@demo/kit"
    graph = assert_closed_graph(document)
    assert graph["application"] == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/is-number@7.0.0",
        "pkg:npm/is-odd@3.0.1",
        "pkg:npm/left-pad@1.2.0",
    ]
    assert graph["pkg:npm/%40demo/kit@0.1.0"] == ["pkg:npm/is-odd@3.0.1"]
    assert graph["pkg:npm/is-odd@3.0.1"] == ["pkg:npm/is-number@7.0.0"]
    assert graph["pkg:npm/is-number@7.0.0"] == []
    assert graph["pkg:npm/left-pad@1.2.0"] == []


def test_v6_peer_variants_collapse_and_alias_edges(fixtures: Path) -> None:
    result = generate(fixtures / "pnpm-v6" / "pnpm-lock.yaml", serial_number=SERIAL)
    document = result.document
    assert result.warnings == [
        "pnpm-lock.yaml: @demo/kit@0.1.0 depends on missing-dep@1.0.0, "
        "which is not in the packages map"
    ]
    components = by_purl(document)
    assert list(components) == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/aliased@9.9.9",
        "pkg:npm/is-number@7.0.0",
        "pkg:npm/is-odd@3.0.1",
        "pkg:npm/left-pad@1.2.0",
        "pkg:npm/react@18.2.0",
    ]
    assert components["pkg:npm/%40demo/kit@0.1.0"]["hashes"] == [
        {"alg": "SHA-256", "content": _sha256(b"pnpm-kit")}
    ]
    graph = assert_closed_graph(document)
    assert graph["application"] == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/left-pad@1.2.0",
    ]
    assert graph["pkg:npm/%40demo/kit@0.1.0"] == [
        "pkg:npm/is-odd@3.0.1",
        "pkg:npm/react@18.2.0",
    ]
    assert graph["pkg:npm/is-odd@3.0.1"] == ["pkg:npm/is-number@7.0.0"]
    assert graph["pkg:npm/aliased@9.9.9"] == ["pkg:npm/left-pad@1.2.0"]
    assert graph["pkg:npm/left-pad@1.2.0"] == []


def test_version_text_is_preserved_and_major_9_float_is_accepted(tmp_path: Path) -> None:
    lock = tmp_path / "pnpm-lock.yaml"
    lock.write_text(
        "\n".join(
            [
                "lockfileVersion: 9.0",
                "importers:",
                "  .:",
                "    dependencies:",
                "      left-pad:",
                "        specifier: 1.0",
                "        version: 1.0",
                "      ten:",
                "        specifier: 1.10",
                "        version: 1.10",
                "packages:",
                "  left-pad@1.0:",
                "    resolution: {integrity: sha256-EjBi9nkP4edASG2dv09Bt5AgAi6LveByePgW+HuEq/w=}",
                "  ten@1.10: {}",
                "snapshots:",
                "  left-pad@1.0: {}",
                "  ten@1.10: {}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = generate(lock, serial_number=SERIAL)
    assert result.warnings == []
    components = by_purl(result.document)
    assert components["pkg:npm/left-pad@1.0"]["version"] == "1.0"
    assert components["pkg:npm/ten@1.10"]["version"] == "1.10"
    graph = assert_closed_graph(result.document)
    assert graph["application"] == ["pkg:npm/left-pad@1.0", "pkg:npm/ten@1.10"]


def test_yml_filename_content_sniff_and_format_override(tmp_path: Path, fixtures: Path) -> None:
    text = (fixtures / "pnpm-lock.yaml").read_text(encoding="utf-8")
    yml = tmp_path / "pnpm-lock.yml"
    yml.write_text(text, encoding="utf-8")
    assert generate(yml).document["components"]

    sniffed = tmp_path / "deps.yaml"
    sniffed.write_text(text, encoding="utf-8")
    assert generate(sniffed).document["metadata"]["component"]["name"] == "application"

    renamed = tmp_path / "notes.txt"
    renamed.write_text(text, encoding="utf-8")
    overridden = generate(renamed, lockfile_format="pnpm")
    assert any(item["purl"] == "pkg:npm/is-odd@3.0.1" for item in overridden.document["components"])


def test_unsupported_version_invalid_yaml_and_missing_version(tmp_path: Path) -> None:
    old = tmp_path / "pnpm-lock.yaml"
    old.write_text("lockfileVersion: '5.4'\npackages: {}\n", encoding="utf-8")
    with pytest.raises(UnsupportedLockfile, match="only 6 and 9"):
        generate(old)

    broken = tmp_path / "pnpm-lock.yml"
    broken.write_text("lockfileVersion: [\n", encoding="utf-8")
    with pytest.raises(LockfileError, match="invalid YAML"):
        generate(broken)

    missing = tmp_path / "deps.yaml"
    missing.write_text("packages: {}\n", encoding="utf-8")
    with pytest.raises(LockfileError, match="missing lockfileVersion"):
        generate(missing, lockfile_format="pnpm")


def test_snapshot_without_package_warns_and_cli_writes_sbom(tmp_path: Path, fixtures: Path) -> None:
    lock = tmp_path / "pnpm-lock.yaml"
    lock.write_text(
        "\n".join(
            [
                "lockfileVersion: '9.0'",
                "packages:",
                "  left-pad@1.2.0:",
                "    resolution: {integrity: sha256-EjBi9nkP4edASG2dv09Bt5AgAi6LveByePgW+HuEq/w=}",
                "snapshots:",
                "  ghost@0.0.1:",
                "    dependencies:",
                "      left-pad: 1.2.0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = generate(lock)
    assert result.warnings == [
        "pnpm-lock.yaml: snapshot ghost@0.0.1 has no packages entry; dependencies skipped"
    ]
    assert [item["purl"] for item in result.document["components"]] == ["pkg:npm/left-pad@1.2.0"]

    completed = run_cli(str(fixtures / "pnpm-lock.yaml"))
    assert completed.returncode == 0
    assert "pkg:npm/is-odd@3.0.1" in completed.stdout
    assert completed.stderr == ""
