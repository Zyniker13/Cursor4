"""Cargo.lock packages, checksums, and dependency edges."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.generate import generate
from lockfile_sbom.parsers.cargo import parse_cargo
from tests.conftest import SERIAL, assert_closed_graph, assert_header, by_purl

PAYLOADS = {
    "pkg:cargo/alpha@1.0.0": b"alpha",
    "pkg:cargo/beta@2.0.0": b"beta",
    "pkg:cargo/common@1.0.0": b"common-1",
    "pkg:cargo/common@2.0.0": b"common-2",
    "pkg:cargo/gamma@0.3.1": b"gamma",
}


def test_shared_gamma_is_one_component_and_common_versions_stay_distinct(
    fixtures: Path,
) -> None:
    result = generate(fixtures / "cargo" / "Cargo.lock", serial_number=SERIAL)
    document = result.document
    assert result.warnings == []
    assert_header(document)
    assert document["serialNumber"] == SERIAL
    root = document["metadata"]["component"]
    assert root["name"] == "demo-app"
    assert root["version"] == "0.1.0"
    assert root["purl"] == "pkg:cargo/demo-app@0.1.0"
    assert root["type"] == "application"
    assert "hashes" not in root
    assert all(component["name"] != "demo-app" for component in document["components"])

    components = by_purl(document)
    assert list(components) == [
        "pkg:cargo/alpha@1.0.0",
        "pkg:cargo/beta@2.0.0",
        "pkg:cargo/common@1.0.0",
        "pkg:cargo/common@2.0.0",
        "pkg:cargo/gamma@0.3.1",
    ]
    assert [component["name"] for component in components.values()].count("gamma") == 1
    assert [component["name"] for component in components.values()].count("common") == 2
    for purl, payload in PAYLOADS.items():
        hashes = components[purl]["hashes"]
        assert hashes == [
            {"alg": "SHA-256", "content": hashlib.sha256(payload).hexdigest()}
        ]
        assert len(hashes[0]["content"]) == 64

    graph = assert_closed_graph(document)
    assert graph[root["purl"]] == [
        "pkg:cargo/alpha@1.0.0",
        "pkg:cargo/beta@2.0.0",
        "pkg:cargo/common@1.0.0",
    ]
    assert graph["pkg:cargo/alpha@1.0.0"] == [
        "pkg:cargo/common@1.0.0",
        "pkg:cargo/gamma@0.3.1",
    ]
    assert graph["pkg:cargo/beta@2.0.0"] == [
        "pkg:cargo/common@2.0.0",
        "pkg:cargo/gamma@0.3.1",
    ]
    assert graph["pkg:cargo/gamma@0.3.1"] == []
    assert graph["pkg:cargo/common@1.0.0"] == []
    assert graph["pkg:cargo/common@2.0.0"] == []


def test_v2_metadata_checksum_and_uppercase_hex() -> None:
    digest = hashlib.sha256(b"libc-v2").hexdigest()
    text = f"""
version = 2

[[package]]
name = "demo"
version = "0.1.0"
dependencies = [
  "libc 0.2.0 (registry+https://github.com/rust-lang/crates.io-index)",
]

[[package]]
name = "libc"
version = "0.2.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[metadata]
"checksum libc 0.2.0 (registry+https://github.com/rust-lang/crates.io-index)" = "{digest.upper()}"
"""
    inventory = parse_cargo(text)
    assert inventory.warnings == []
    assert inventory.root.name == "demo"
    assert len(inventory.components) == 1
    libc = inventory.components[0]
    assert libc.purl == "pkg:cargo/libc@0.2.0"
    assert libc.hashes[0].alg == "SHA-256"
    assert libc.hashes[0].content == digest
    assert inventory.edges is not None
    assert inventory.edges[inventory.root.bom_ref] == {"pkg:cargo/libc@0.2.0"}


def test_ambiguous_dependency_warns_instead_of_guessing() -> None:
    text = """
version = 3

[[package]]
name = "app"
version = "0.1.0"
dependencies = ["dup"]

[[package]]
name = "dup"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "1111111111111111111111111111111111111111111111111111111111111111"

[[package]]
name = "dup"
version = "2.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "2222222222222222222222222222222222222222222222222222222222222222"
"""
    inventory = parse_cargo(text)
    assert any("does not match a single package" in warning for warning in inventory.warnings)
    assert inventory.root.purl == "pkg:cargo/app@0.1.0"
    assert {component.version for component in inventory.components} == {"1.0.0", "2.0.0"}
    assert inventory.edges is not None
    assert inventory.edges[inventory.root.bom_ref] == set()


def test_same_name_and_version_from_two_sources_stay_distinct() -> None:
    text = """
version = 3

[[package]]
name = "app"
version = "0.1.0"
dependencies = [
  "twin 1.0.0 (registry+https://example.test/a)",
  "twin 1.0.0 (registry+https://example.test/b)",
]

[[package]]
name = "twin"
version = "1.0.0"
source = "registry+https://example.test/a"

[[package]]
name = "twin"
version = "1.0.0"
source = "registry+https://example.test/b"
"""
    inventory = parse_cargo(text)
    assert inventory.warnings == []
    purls = [component.purl for component in inventory.components]
    assert len(purls) == 2
    assert len(set(purls)) == 2
    assert inventory.edges is not None
    assert inventory.edges[inventory.root.bom_ref] == set(purls)


def test_virtual_workspace_uses_a_generic_root() -> None:
    text = """
version = 3

[[package]]
name = "bin"
version = "0.1.0"
dependencies = ["lib"]

[[package]]
name = "lib"
version = "0.1.0"

[[package]]
name = "other-bin"
version = "0.1.0"
"""
    inventory = parse_cargo(text)
    assert inventory.root.name == "application"
    assert inventory.root.purl is None
    names = {component.name for component in inventory.components}
    assert names == {"bin", "lib", "other-bin"}
    assert inventory.edges is not None
    assert inventory.edges["application"] == {
        "pkg:cargo/bin@0.1.0",
        "pkg:cargo/other-bin@0.1.0",
    }
    assert inventory.edges["pkg:cargo/bin@0.1.0"] == {"pkg:cargo/lib@0.1.0"}


def test_invalid_checksum_is_a_warning() -> None:
    text = """
version = 3

[[package]]
name = "app"
version = "0.1.0"
dependencies = ["alpha"]

[[package]]
name = "alpha"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "abcd"
"""
    inventory = parse_cargo(text)
    assert any("not 64 hex" in warning for warning in inventory.warnings)
    assert inventory.components[0].name == "alpha"
    assert inventory.components[0].hashes == []


def test_empty_or_invalid_toml_is_rejected() -> None:
    with pytest.raises(LockfileError, match="no \\[\\[package\\]\\] entries"):
        parse_cargo("version = 3\n")
    with pytest.raises(LockfileError, match="invalid TOML"):
        parse_cargo("[[package]\nname = \n")
