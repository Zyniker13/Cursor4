"""Shared fixtures and CycloneDX assertions."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
SERIAL = "urn:uuid:12345678-1234-4234-8234-123456789abc"
SERIAL_RE = re.compile(
    r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


def assert_header(document: dict) -> None:
    assert document["bomFormat"] == "CycloneDX"
    assert document["specVersion"] == "1.6"
    assert document["version"] == 1
    assert isinstance(document["version"], int)
    assert SERIAL_RE.match(document["serialNumber"])
    assert set(document["metadata"]) == {"component"}
    root = document["metadata"]["component"]
    assert root["type"] == "application"
    assert root["bom-ref"]
    assert root["name"]


def edges_of(document: dict) -> dict[str, list[str]]:
    assert "dependencies" in document
    refs = [item["ref"] for item in document["dependencies"]]
    assert refs == sorted(refs)
    assert len(refs) == len(set(refs))
    return {item["ref"]: item["dependsOn"] for item in document["dependencies"]}


def assert_closed_graph(document: dict) -> dict[str, list[str]]:
    """Every component is in the graph, and every edge points at a known ref."""

    graph = edges_of(document)
    root_ref = document["metadata"]["component"]["bom-ref"]
    component_refs = {component["bom-ref"] for component in document["components"]}
    assert root_ref in graph
    assert component_refs <= set(graph)
    assert root_ref not in component_refs
    for ref, depends_on in graph.items():
        assert depends_on == sorted(depends_on)
        assert len(depends_on) == len(set(depends_on))
        for dependency in depends_on:
            assert dependency in graph
            assert dependency != ref
    return graph


def by_purl(document: dict) -> dict[str, dict]:
    purls = [component["purl"] for component in document["components"]]
    assert purls == sorted(purls)
    assert len(purls) == len(set(purls))
    found = {}
    for component in document["components"]:
        assert component["bom-ref"] == component["purl"]
        assert component["type"] == "library"
        assert component["name"]
        assert component["version"]
        found[component["purl"]] = component
    return found


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "lockfile_sbom", *args],
        check=False,
        capture_output=True,
        text=True,
    )
