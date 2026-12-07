"""One fixture pair per rule, including a description-only change."""

from __future__ import annotations

from pathlib import Path

from openapi_diff import diff_paths, exit_code_for
from openapi_diff.diff import BREAKING_RULES, NON_BREAKING_RULES

from helpers import assert_shape, finding

FIXTURES = Path(__file__).parent / "fixtures"
README = Path(__file__).resolve().parents[1] / "README.md"

EXPECTED = {
    "path-removed": [
        finding("path-removed", "/pets", "path removed", True),
    ],
    "path-added": [
        finding("path-added", "/health", "path added", False),
    ],
    "operation-removed": [
        finding("operation-removed", "DELETE /pets", "operation removed", True),
    ],
    "operation-added": [
        finding("operation-added", "POST /pets", "operation added", False),
    ],
    "callback-removed": [
        finding("callback-removed", "POST /pets callback.onPet", "callback removed: onPet", True),
    ],
    "parameter-required-added": [
        finding(
            "parameter-required-added",
            "GET /pets header.X-Request-Id",
            "required parameter added: header X-Request-Id",
            True,
        ),
        finding(
            "parameter-required-added",
            "GET /pets query.limit",
            "parameter became required: query limit",
            True,
        ),
    ],
    "parameter-style-changed": [
        finding(
            "parameter-style-changed",
            "GET /pets query.ids",
            "explode changed from true to false",
            True,
        ),
        finding(
            "parameter-style-changed",
            "GET /pets query.ids",
            "style changed from form to spaceDelimited",
            True,
        ),
    ],
    "response-removed": [
        finding("response-removed", "GET /pets 404", "response removed: 404", True),
    ],
    "request-property-required-added": [
        finding(
            "request-property-required-added",
            "POST /pets request application/json name",
            "property became required: name",
            True,
        ),
    ],
    "request-content-type-removed": [
        finding(
            "request-content-type-removed",
            "POST /pets request application/xml",
            "request content type removed: application/xml",
            True,
        ),
    ],
    "response-property-removed": [
        finding(
            "response-property-removed",
            "GET /pets 200 id",
            "property removed: id",
            True,
        ),
    ],
    "response-property-added": [
        finding(
            "response-property-added",
            "GET /pets 200 breed",
            "property added: breed",
            False,
        ),
    ],
    "type-narrowed": [
        finding(
            "type-narrowed",
            "GET /pets 200 id",
            "type changed from string to integer",
            True,
        ),
    ],
    "enum-value-removed": [
        finding(
            "enum-value-removed",
            "POST /pets request application/json status",
            'enum values removed: "archived"',
            True,
        ),
    ],
    "security-requirement-added": [
        finding(
            "security-requirement-added",
            "GET /pets",
            "security requirement added (was none, now api_key)",
            True,
        ),
    ],
    "description-changed": [
        finding("description-changed", "GET /pets", "description changed", False),
    ],
}


def test_fixture_directory_covers_every_rule() -> None:
    names = {path.name for path in FIXTURES.iterdir() if path.is_dir()}
    assert names == set(EXPECTED)
    assert BREAKING_RULES | NON_BREAKING_RULES == set(EXPECTED)


def test_rule_fixtures() -> None:
    for rule, expected in EXPECTED.items():
        findings = diff_paths(FIXTURES / rule / "old.yaml", FIXTURES / rule / "new.yaml")
        assert findings == expected, rule
        assert_shape(findings)
        assert all(item["rule"] == rule for item in findings)
        assert all(item["breaking"] is (rule in BREAKING_RULES) for item in findings)


def test_description_only_is_not_breaking() -> None:
    findings = diff_paths(
        FIXTURES / "description-changed" / "old.yaml",
        FIXTURES / "description-changed" / "new.yaml",
    )
    assert findings
    assert exit_code_for(findings) == 0
    assert all(item["breaking"] is False for item in findings)


def test_breaking_fixture_exit_code() -> None:
    findings = diff_paths(
        FIXTURES / "path-removed" / "old.yaml",
        FIXTURES / "path-removed" / "new.yaml",
    )
    assert exit_code_for(findings) == 1


def test_non_breaking_addition_exit_code() -> None:
    findings = diff_paths(
        FIXTURES / "response-property-added" / "old.yaml",
        FIXTURES / "response-property-added" / "new.yaml",
    )
    assert exit_code_for(findings) == 0


def test_request_fixture_depends_on_local_schema_ref() -> None:
    """The required name lives only on the referenced component schema."""
    findings = diff_paths(
        FIXTURES / "request-property-required-added" / "old.yaml",
        FIXTURES / "request-property-required-added" / "new.yaml",
    )
    assert findings[0]["rule"] == "request-property-required-added"
    assert "name" in findings[0]["detail"]


def test_readme_lists_every_rule_and_deferred_topic() -> None:
    text = README.read_text(encoding="utf-8")
    for rule in EXPECTED:
        assert f"`{rule}`" in text
    lowered = text.lower()
    for phrase in (
        "style",
        "explode",
        "discriminator",
        "callback",
        "webhook",
        "header",
        "application/json",
        "circular",
        "remote",
    ):
        assert phrase in lowered
