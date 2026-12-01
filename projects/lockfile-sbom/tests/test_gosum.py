"""go.sum modules and h1 hashes. The file has no dependency edges."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.generate import generate
from lockfile_sbom.parsers.gosum import parse_gosum
from tests.conftest import SERIAL, assert_header, by_purl


def test_module_hash_ignores_gomod_line_and_omits_edges(fixtures: Path) -> None:
    result = generate(fixtures / "go" / "go.sum", serial_number=SERIAL)
    document = result.document
    assert result.warnings == [
        "go.sum:11: module github.com/demo/modonly@v0.1.0 has only a go.mod hash; "
        "module content hash omitted"
    ]
    assert_header(document)
    assert document["serialNumber"] == SERIAL
    assert "dependencies" not in document
    assert set(document) == {
        "bomFormat",
        "specVersion",
        "serialNumber",
        "version",
        "metadata",
        "components",
    }
    root = document["metadata"]["component"]
    assert root == {
        "type": "application",
        "bom-ref": "application",
        "name": "application",
    }

    components = by_purl(document)
    assert list(components) == [
        "pkg:golang/github.com/demo/MixedCase@v1.0.0",
        "pkg:golang/github.com/demo/alpha@v1.2.3",
        "pkg:golang/github.com/demo/beta@v0.0.0-20240101120000-abcdefabcdef",
        "pkg:golang/github.com/demo/modonly@v0.1.0",
        "pkg:golang/gopkg.in/yaml.v2@v2.4.0%2Bincompatible",
    ]
    alpha = components["pkg:golang/github.com/demo/alpha@v1.2.3"]
    assert alpha["name"] == "github.com/demo/alpha"
    assert alpha["version"] == "v1.2.3"
    assert alpha["hashes"] == [
        {"alg": "SHA-256", "content": hashlib.sha256(b"alpha-module").hexdigest()}
    ]
    assert alpha["hashes"][0]["content"] != hashlib.sha256(b"alpha-gomod").hexdigest()

    beta = components["pkg:golang/github.com/demo/beta@v0.0.0-20240101120000-abcdefabcdef"]
    assert beta["hashes"][0]["content"] == hashlib.sha256(b"beta-module").hexdigest()

    mixed = components["pkg:golang/github.com/demo/MixedCase@v1.0.0"]
    assert mixed["name"] == "github.com/demo/MixedCase"
    assert mixed["hashes"][0]["content"] == hashlib.sha256(b"mixed-module").hexdigest()

    yaml_component = components["pkg:golang/gopkg.in/yaml.v2@v2.4.0%2Bincompatible"]
    assert yaml_component["version"] == "v2.4.0+incompatible"
    assert yaml_component["hashes"][0]["content"] == hashlib.sha256(b"yaml-module").hexdigest()
    assert yaml_component["hashes"][0]["content"] != hashlib.sha256(b"yaml-gomod").hexdigest()

    modonly = components["pkg:golang/github.com/demo/modonly@v0.1.0"]
    assert modonly["version"] == "v0.1.0"
    assert "hashes" not in modonly


def test_empty_go_sum_has_no_components() -> None:
    inventory = parse_gosum("\n\n")
    assert inventory.warnings == []
    assert inventory.components == []
    assert inventory.edges is None
    assert inventory.root.name == "application"


def test_unmapped_or_short_h1_still_emits_the_module() -> None:
    inventory = parse_gosum(
        "\n".join(
            [
                "github.com/demo/h2mod v1.0.0 h2:aaaa",
                "github.com/demo/short v1.0.0 h1:aaaa",
            ]
        )
    )
    assert {component.purl for component in inventory.components} == {
        "pkg:golang/github.com/demo/h2mod@v1.0.0",
        "pkg:golang/github.com/demo/short@v1.0.0",
    }
    assert all(component.hashes == [] for component in inventory.components)
    text = "\n".join(inventory.warnings)
    assert "h2" in text
    assert "32 bytes" in text


def test_malformed_line_rejects_the_file() -> None:
    with pytest.raises(LockfileError, match="not a go.sum record"):
        parse_gosum("github.com/demo/alpha v1.2.3 h1:abcd\nthis is bad\n")
