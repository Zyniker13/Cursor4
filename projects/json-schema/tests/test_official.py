"""Draft 2020-12 cases from the JSON Schema Test Suite.

Vendored from https://github.com/json-schema-org/JSON-Schema-Test-Suite
commit e2a68a15cd490750fd6b95e604e4054d7d978d1f. Only keywords this package
implements are included. Cases for other drafts are not executed. Cases that
need behavior this package documents as unsupported are skipped and counted.
"""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema2020 import validate

VENDOR = Path(__file__).resolve().parent / "vendor"
VERSION = 2020
# ``unevaluatedItems`` and dynamic references are not enforced. ``dependentSchemas``
# and ``unevaluatedProperties`` are. ``additionalProperties`` still does not treat
# properties named only by ``dependentSchemas`` as declared.
DEFERRED_IN_SCHEMA = {
    "unevaluatedItems",
    "$dynamicRef",
    "$dynamicAnchor",
}
DEFERRED_IN_EXTERNAL = {
    "unevaluatedItems",
    "$dynamicRef",
}


def _parse_constraint(constraint: str) -> tuple[str, int]:
    constraint = constraint.strip()
    if constraint.startswith("<="):
        return "<=", int(constraint[2:])
    if constraint.startswith("="):
        return "=", int(constraint[1:])
    return ">=", int(constraint)


def compatible(spec: str | None, version: int = VERSION) -> bool:
    """JSON Schema Test Suite compatibility matcher for one dialect."""
    if not spec:
        return True
    valid = True
    for part in spec.split(","):
        operator, number = _parse_constraint(part)
        if operator == ">=":
            valid = version >= number
        elif operator == "<=":
            valid = version <= number
        else:
            valid = version == number
        if version <= number:
            break
    return valid


def _contains_keyword(node, names: set[str]) -> bool:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in names or _contains_keyword(value, names):
                return True
        return False
    if isinstance(node, list):
        return any(_contains_keyword(item, names) for item in node)
    return False


def _validation_vocab_disabled(node) -> bool:
    found = False

    def walk(value) -> None:
        nonlocal found
        if found:
            return
        if isinstance(value, dict):
            vocabulary = value.get("$vocabulary")
            if isinstance(vocabulary, dict):
                enabled = any(
                    isinstance(uri, str) and uri.endswith("/vocab/validation") and flag is True
                    for uri, flag in vocabulary.items()
                )
                if not enabled:
                    found = True
                    return
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(node)
    return found


def _unicode_property(node) -> bool:
    if isinstance(node, str):
        return "\\p{" in node or "\\P{" in node
    if isinstance(node, dict):
        return any(_unicode_property(key) or _unicode_property(value) for key, value in node.items())
    if isinstance(node, list):
        return any(_unicode_property(item) for item in node)
    return False


def _skip_reason(case: dict) -> str | None:
    schema = case.get("schema")
    external = case.get("externalSchemas")
    if _contains_keyword(schema, DEFERRED_IN_SCHEMA) or _contains_keyword(external, DEFERRED_IN_EXTERNAL):
        return "deferred keyword is not enforced"
    blob = {"schema": schema, "externalSchemas": external}
    if _validation_vocab_disabled(blob):
        return "metaschema omits the validation vocabulary"
    if _unicode_property(schema):
        return "unicode property escape is outside Python re"
    return None


def _load_cases():
    applicable = []
    skipped = []
    for path in sorted(VENDOR.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for case in document["tests"]:
            if not compatible(case.get("compatibility")):
                continue
            reason = _skip_reason(case)
            formats = "format-assertion" in case.get("tags", [])
            registry = case.get("externalSchemas")
            for test in case["tests"]:
                record = {
                    "file": path.name,
                    "case": case["description"],
                    "test": test["description"],
                    "schema": case["schema"],
                    "data": test["data"],
                    "valid": test["valid"],
                    "registry": registry,
                    "formats": formats,
                    "reason": reason,
                }
                if reason:
                    skipped.append(record)
                else:
                    applicable.append(record)
    return applicable, skipped


APPLICABLE, SKIPPED = _load_cases()


def test_compatibility_matcher_examples():
    assert compatible(None)
    assert compatible("2020")
    assert compatible("=2020")
    assert compatible("2019")
    assert compatible("7")
    assert compatible("<=3,7")
    assert not compatible("<=2019")
    assert not compatible("6,<=2019")
    assert not compatible("=2019")
    assert not compatible("9999")
    assert compatible("=3,7,<=2020")


def test_official_draft_2020_12_suite():
    failures = []
    for case in APPLICABLE:
        result = validate(
            case["data"],
            case["schema"],
            registry=case["registry"],
            formats=case["formats"],
        )
        if result.ok is not case["valid"]:
            detail = "; ".join(
                f"{error.keyword}@{error.instance_path or '/'} {error.message}"
                for error in result.errors[:6]
            )
            failures.append(
                f"{case['file']}: {case['case']} / {case['test']}: "
                f"expected valid={case['valid']} got {result.ok} ({detail})"
            )
            if len(failures) >= 25:
                break
    assert not failures, "\n".join(failures)
    assert len(APPLICABLE) > 400


def test_official_skips_are_the_documented_gaps():
    reasons = {case["reason"] for case in SKIPPED}
    assert reasons <= {
        "deferred keyword is not enforced",
        "metaschema omits the validation vocabulary",
        "unicode property escape is outside Python re",
    }
    descriptions = {(case["file"], case["case"]) for case in SKIPPED}
    applied = {(case["file"], case["case"]) for case in APPLICABLE}
    assert ("ref.json", "ref creates new scope when adjacent to keywords") in applied
    assert ("not.json", "collect annotations inside a 'not', even if collection is disabled") in applied
    assert ("pattern.json", "pattern with Unicode property escape") in descriptions
    assert any(case["file"] == "vocabulary.json" for case in SKIPPED)
    assert any(
        case["file"] == "unevaluatedProperties.json" and "$dynamicRef" in case["case"]
        for case in SKIPPED
    )
    assert SKIPPED


def test_skipped_cases_do_not_silently_change_meaning():
    """The skipped vocabulary, dynamic-reference, and property-escape cases are real gaps."""
    assert len(SKIPPED) >= 5
    # format-assertion cases are executed with formats=True, not skipped.
    assert any(case["formats"] for case in APPLICABLE)
