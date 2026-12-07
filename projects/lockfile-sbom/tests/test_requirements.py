"""Pinned requirements.txt lines, warnings, and deferred requirement forms."""

from __future__ import annotations

import hashlib
from pathlib import Path

from lockfile_sbom.generate import generate
from lockfile_sbom.parsers.requirements import parse_requirements
from tests.conftest import SERIAL, assert_header, by_purl


def test_pinned_lines_normalize_names_and_skip_the_rest(fixtures: Path) -> None:
    result = generate(fixtures / "pip" / "requirements.txt", serial_number=SERIAL)
    document = result.document
    assert result.warnings == [
        "requirements.txt:8: unpinned requirement ignored: numpy>=1.26",
        "requirements.txt:9: unpinned requirement ignored: pytest",
        "requirements.txt:10: editable requirement skipped (deferred): -e ./localpkg",
        "requirements.txt:11: VCS requirement skipped (deferred): "
        "git+https://example.test/demo.git@v1.0.0#egg=demo",
        "requirements.txt:12: option ignored: --index-url https://pypi.example.test/simple",
        "requirements.txt:13: unrecognized line ignored: !!!not-a-req",
    ]
    assert_header(document)
    assert "dependencies" not in document
    assert document["metadata"]["component"] == {
        "type": "application",
        "bom-ref": "application",
        "name": "application",
    }
    components = by_purl(document)
    assert list(components) == [
        "pkg:pypi/colorama@0.4.6",
        "pkg:pypi/flask@3.0.2",
        "pkg:pypi/foo-bar@1.2.3",
        "pkg:pypi/pkg-with-hash@1.0.0",
        "pkg:pypi/requests@2.31.0",
    ]
    assert components["pkg:pypi/flask@3.0.2"]["name"] == "flask"
    assert components["pkg:pypi/foo-bar@1.2.3"]["name"] == "foo-bar"
    assert components["pkg:pypi/requests@2.31.0"]["version"] == "2.31.0"
    hashed = components["pkg:pypi/pkg-with-hash@1.0.0"]
    assert hashed["hashes"] == [
        {"alg": "SHA-256", "content": hashlib.sha256(b"pkg-with-hash").hexdigest()}
    ]
    assert "hashes" not in components["pkg:pypi/requests@2.31.0"]
    assert all(
        "numpy" not in component["name"] and "pytest" not in component["name"]
        for component in components.values()
    )


def test_comments_markers_continuations_and_duplicate_pins() -> None:
    digest = hashlib.sha256(b"cont").hexdigest()
    text = "\n".join(
        [
            "# only a comment",
            "",
            "zope.interface==6.1",
            "bar===1.2.3",
            "baz==1.*",
            "foo==1.0.0",
            "foo==2.0.0",
            "cont==1.0.0 \\",
            f"    --hash=sha256:{digest}",
            "follow==1.0.0",
            f"--hash=sha256:{digest}",
            "demo @ git+https://example.test/demo.git@v1.0.0",
            "Flask==3.0.2 ; python_version >= '3.8'",
        ]
    )
    inventory = parse_requirements(text, filename="requirements-dev.txt")
    purls = {component.purl: component for component in inventory.components}
    assert set(purls) == {
        "pkg:pypi/zope-interface@6.1",
        "pkg:pypi/bar@1.2.3",
        "pkg:pypi/foo@1.0.0",
        "pkg:pypi/foo@2.0.0",
        "pkg:pypi/cont@1.0.0",
        "pkg:pypi/follow@1.0.0",
        "pkg:pypi/flask@3.0.2",
    }
    assert purls["pkg:pypi/cont@1.0.0"].hashes[0].content == digest
    assert purls["pkg:pypi/follow@1.0.0"].hashes[0].content == digest
    text_warnings = "\n".join(inventory.warnings)
    assert "baz==1.*" in text_warnings
    assert "unpinned" in text_warnings
    assert "foo is also pinned" in text_warnings
    assert "VCS requirement skipped" in text_warnings
    assert inventory.edges is None


def test_empty_requirements_are_valid() -> None:
    inventory = parse_requirements("# nothing pinned\n\n", filename="requirements.txt")
    assert inventory.warnings == []
    assert inventory.components == []
    assert inventory.edges is None
    assert inventory.root.bom_ref == "application"
