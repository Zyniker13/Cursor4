"""npm package-lock.json v2 and v3."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from lockfile_sbom.errors import LockfileError, UnsupportedLockfile
from lockfile_sbom.generate import generate
from lockfile_sbom.parsers.npm import node_modules_candidates, parse_npm
from tests.conftest import SERIAL, assert_closed_graph, assert_header, by_purl

LEFTPAD_120 = b"lockfile-sbom fixture leftpad 1.2.0"
LEFTPAD_001 = b"lockfile-sbom fixture leftpad 0.0.1"
UTILS = b"lockfile-sbom fixture utils 2.0.0"
WIDGET = b"lockfile-sbom fixture widget 3.0.0"
KIT = b"lockfile-sbom fixture @demo/kit 0.1.0"
LIB = b"lockfile-sbom fixture lib 1.0.0"
HELPER = b"lockfile-sbom fixture helper 1.0.0"


def _sha512(payload: bytes) -> str:
    return hashlib.sha512(payload).hexdigest()


def test_node_modules_walk_matches_node_lookup() -> None:
    assert node_modules_candidates("", "leftpad") == ["node_modules/leftpad"]
    assert node_modules_candidates("node_modules/utils", "leftpad") == [
        "node_modules/utils/node_modules/leftpad",
        "node_modules/leftpad",
    ]
    assert node_modules_candidates("node_modules/widget", "@demo/kit") == [
        "node_modules/widget/node_modules/@demo/kit",
        "node_modules/@demo/kit",
    ]
    assert node_modules_candidates("node_modules/widget/node_modules/leftpad", "extra") == [
        "node_modules/widget/node_modules/leftpad/node_modules/extra",
        "node_modules/widget/node_modules/extra",
        "node_modules/extra",
    ]


def test_v3_shared_transitive_is_one_component(fixtures: Path) -> None:
    result = generate(fixtures / "npm-v3" / "package-lock.json", serial_number=SERIAL)
    document = result.document
    assert result.warnings == []
    assert_header(document)
    assert document["serialNumber"] == SERIAL
    assert set(document) == {
        "bomFormat",
        "specVersion",
        "serialNumber",
        "version",
        "metadata",
        "components",
        "dependencies",
    }
    root = document["metadata"]["component"]
    assert root["name"] == "demo-app"
    assert root["version"] == "1.0.0"
    assert root["purl"] == "pkg:npm/demo-app@1.0.0"
    assert "hashes" not in root

    components = by_purl(document)
    assert list(components) == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/leftpad@0.0.1",
        "pkg:npm/leftpad@1.2.0",
        "pkg:npm/marker@1.0.0",
        "pkg:npm/utils@2.0.0",
        "pkg:npm/widget@3.0.0",
    ]
    assert [component["name"] for component in components.values()].count("leftpad") == 2

    kit = components["pkg:npm/%40demo/kit@0.1.0"]
    assert kit["name"] == "@demo/kit"
    assert kit["version"] == "0.1.0"
    assert kit["hashes"] == [
        {"alg": "SHA-512", "content": _sha512(KIT)},
        {"alg": "SHA-1", "content": hashlib.sha1(KIT).hexdigest()},
    ]
    assert components["pkg:npm/leftpad@1.2.0"]["hashes"] == [
        {"alg": "SHA-512", "content": _sha512(LEFTPAD_120)}
    ]
    assert components["pkg:npm/leftpad@0.0.1"]["hashes"] == [
        {"alg": "SHA-512", "content": _sha512(LEFTPAD_001)}
    ]
    assert components["pkg:npm/utils@2.0.0"]["hashes"] == [
        {"alg": "SHA-512", "content": _sha512(UTILS)}
    ]
    assert components["pkg:npm/widget@3.0.0"]["hashes"] == [
        {"alg": "SHA-512", "content": _sha512(WIDGET)}
    ]
    assert "hashes" not in components["pkg:npm/marker@1.0.0"]

    graph = assert_closed_graph(document)
    assert graph[root["purl"]] == [
        "pkg:npm/%40demo/kit@0.1.0",
        "pkg:npm/leftpad@1.2.0",
        "pkg:npm/marker@1.0.0",
        "pkg:npm/utils@2.0.0",
    ]
    assert graph["pkg:npm/utils@2.0.0"] == [
        "pkg:npm/leftpad@1.2.0",
        "pkg:npm/widget@3.0.0",
    ]
    assert graph["pkg:npm/widget@3.0.0"] == ["pkg:npm/leftpad@0.0.1"]
    assert graph["pkg:npm/leftpad@1.2.0"] == []
    assert graph["pkg:npm/leftpad@0.0.1"] == []
    assert graph["pkg:npm/%40demo/kit@0.1.0"] == []
    assert graph["pkg:npm/marker@1.0.0"] == []


def test_v2_uses_packages_map_not_legacy_dependencies(fixtures: Path) -> None:
    result = generate(fixtures / "npm-v2" / "package-lock.json", serial_number=SERIAL)
    document = result.document
    assert result.warnings == []
    assert_header(document)
    root = document["metadata"]["component"]
    assert root["name"] == "demo-v2"
    assert root["version"] == "0.2.0"
    assert root["purl"] == "pkg:npm/demo-v2@0.2.0"
    components = by_purl(document)
    assert list(components) == ["pkg:npm/helper@1.0.0", "pkg:npm/lib@1.0.0"]
    assert components["pkg:npm/lib@1.0.0"]["hashes"][0]["content"] == _sha512(LIB)
    assert components["pkg:npm/helper@1.0.0"]["hashes"][0]["content"] == _sha512(HELPER)
    assert "not-really" not in json.dumps(document)
    graph = assert_closed_graph(document)
    assert graph[root["purl"]] == ["pkg:npm/helper@1.0.0", "pkg:npm/lib@1.0.0"]
    assert graph["pkg:npm/helper@1.0.0"] == ["pkg:npm/lib@1.0.0"]
    assert graph["pkg:npm/lib@1.0.0"] == []


def test_lockfile_version_1_is_rejected(fixtures: Path) -> None:
    with pytest.raises(UnsupportedLockfile, match="only v2 and v3"):
        generate(fixtures / "npm-v1" / "package-lock.json")


def test_invalid_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "package-lock.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(LockfileError, match="invalid JSON"):
        generate(path)


def test_json_array_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "package-lock.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(LockfileError, match="JSON object"):
        generate(path)


def test_workspace_link_resolves_to_the_real_package() -> None:
    text = json.dumps(
        {
            "name": "ws",
            "version": "1.0.0",
            "lockfileVersion": 3,
            "packages": {
                "": {
                    "name": "ws",
                    "version": "1.0.0",
                    "dependencies": {"@demo/kit": "1.0.0"},
                },
                "node_modules/@demo/kit": {"resolved": "packages/kit", "link": True},
                "packages/kit": {"name": "@demo/kit", "version": "1.0.0"},
            },
        }
    )
    inventory = parse_npm(text)
    assert inventory.warnings == []
    assert len(inventory.components) == 1
    assert inventory.components[0].purl == "pkg:npm/%40demo/kit@1.0.0"
    assert inventory.edges is not None
    assert inventory.edges[inventory.root.bom_ref] == {"pkg:npm/%40demo/kit@1.0.0"}


def test_missing_required_dependency_warns_and_optional_peers_do_not() -> None:
    text = json.dumps(
        {
            "name": "app",
            "version": "1.0.0",
            "lockfileVersion": 3,
            "packages": {
                "": {
                    "name": "app",
                    "version": "1.0.0",
                    "dependencies": {"missing": "^1.0.0"},
                    "optionalDependencies": {"maybe": "1.0.0", "present": "1.0.0"},
                    "peerDependencies": {"react": "^18.0.0", "eslint": "^8.0.0"},
                    "peerDependenciesMeta": {"react": {"optional": True}},
                },
                "node_modules/present": {"version": "1.0.0"},
            },
        }
    )
    inventory = parse_npm(text)
    text_warnings = "\n".join(inventory.warnings)
    assert "missing" in text_warnings
    assert "eslint" in text_warnings
    assert "maybe" not in text_warnings
    assert "react" not in text_warnings
    assert inventory.edges is not None
    assert inventory.edges[inventory.root.bom_ref] == {"pkg:npm/present@1.0.0"}
