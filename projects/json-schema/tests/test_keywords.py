"""Direct coverage of every keyword the public contract requires."""

from pathlib import Path

from jsonschema2020 import NOT_ENFORCED_KEYWORDS, SUPPORTED_KEYWORDS, validate

ROOT = Path(__file__).resolve().parents[1]


def _check(schema, instance, valid, *, registry=None, formats=False):
    result = validate(instance, schema, registry=registry, formats=formats)
    assert result.ok is valid
    assert isinstance(result.errors, list)
    if valid:
        assert result.errors == []
    else:
        assert result.errors
        for error in result.errors:
            assert isinstance(error.keyword, str) and error.keyword
            assert isinstance(error.instance_path, str)
            assert isinstance(error.schema_path, str)
            assert isinstance(error.message, str) and error.message


def test_boolean_schemas_and_unknown_keywords():
    _check(True, {"any": [1, None, False]}, True)
    _check(False, 0, False)
    result = validate(0, False)
    assert result.errors[0].keyword == "false"
    _check({"type": "object", "notAKeyword": {"type": "integer"}}, {"a": "x"}, True)
    for keyword in NOT_ENFORCED_KEYWORDS:
        schema = {keyword: False, "type": "object"}
        if keyword == "dependentSchemas":
            schema = {"dependentSchemas": {"a": {"type": "string"}}}
            _check(schema, {"a": 1}, True)
        elif keyword in {"$dynamicRef", "$dynamicAnchor"}:
            _check({"$dynamicRef": "#/$defs/s", "$defs": {"s": {"type": "string"}}}, 1, True)
        elif keyword.startswith("content"):
            _check({keyword: "application/json"}, "{:", True)
        else:
            _check({keyword: False}, {"extra": 1}, True)


def test_core_types_enum_const():
    _check({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "string"}, "a", True)
    _check({"type": "string"}, 1, False)
    _check({"type": ["string", "null"]}, None, True)
    _check({"type": ["string", "null"]}, 1, False)
    _check({"type": "integer"}, 1, True)
    _check({"type": "integer"}, 1.0, True)
    _check({"type": "integer"}, 1.1, False)
    _check({"type": "integer"}, True, False)
    _check({"type": "number"}, 1.5, True)
    _check({"type": "number"}, True, False)
    _check({"type": "boolean"}, False, True)
    _check({"type": "array"}, [], True)
    _check({"type": "object"}, {}, True)
    _check({"type": "null"}, None, True)
    _check({"enum": [1, "a", {"b": True}]}, {"b": True}, True)
    _check({"enum": [1, "a"]}, "b", False)
    _check({"enum": [1]}, 1.0, True)
    _check({"enum": [1]}, True, False)
    _check({"const": {"a": 1, "b": 2}}, {"b": 2, "a": 1}, True)
    _check({"const": "a"}, "b", False)


def test_object_keywords():
    schema = {
        "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
        "required": ["a"],
        "additionalProperties": False,
    }
    _check(schema, {"a": "x", "b": 1}, True)
    _check(schema, {"b": 1}, False)
    _check(schema, {"a": "x", "c": 1}, False)
    _check(
        {"additionalProperties": {"type": "boolean"}},
        {"ok": True, "no": 1},
        False,
    )
    _check(
        {"patternProperties": {"^f": {"type": "integer"}, "^b": {"type": "string"}}},
        {"foo": 1, "bar": "x"},
        True,
    )
    _check({"patternProperties": {"^f": {"type": "integer"}}}, {"foo": "x"}, False)
    _check({"minProperties": 1, "maxProperties": 2}, {"a": 1}, True)
    _check({"minProperties": 2}, {"a": 1}, False)
    _check({"maxProperties": 1}, {"a": 1, "b": 2}, False)
    _check({"propertyNames": {"minLength": 2, "pattern": "^[a-z]+$"}}, {"ab": 1}, True)
    _check({"propertyNames": {"minLength": 2}}, {"a": 1}, False)
    _check(
        {"dependentRequired": {"credit_card": ["billing_address"]}},
        {"name": "Ada"},
        True,
    )
    _check(
        {"dependentRequired": {"credit_card": ["billing_address"]}},
        {"credit_card": "4111"},
        False,
    )
    result = validate({"a/b": 1}, {"required": ["a/b"], "properties": {"a/b": {"type": "string"}}})
    assert result.ok is False
    assert result.errors[0].instance_path == "/a~1b"


def test_array_keywords():
    _check({"prefixItems": [{"type": "integer"}, {"type": "string"}]}, [1, "a", True], True)
    _check({"prefixItems": [{"type": "integer"}, {"type": "string"}]}, ["a", 1], False)
    _check({"prefixItems": [{}, {}], "items": False}, [1, 2], True)
    _check({"prefixItems": [{}, {}], "items": False}, [1, 2, 3], False)
    _check({"items": {"type": "integer"}}, [1, 2], True)
    _check({"items": {"type": "integer"}}, [1, "a"], False)
    _check({"contains": {"const": 1}, "minContains": 2, "maxContains": 3}, [1, 2, 1], True)
    _check({"contains": {"const": 1}}, [2, 3], False)
    _check({"contains": {"const": 1}, "minContains": 0}, [2], True)
    _check({"contains": {"const": 1}, "maxContains": 1}, [1, 1], False)
    _check({"minContains": 3}, [], True)
    _check({"minItems": 1, "maxItems": 2}, [1], True)
    _check({"minItems": 2}, [1], False)
    _check({"maxItems": 1}, [1, 2], False)
    _check({"uniqueItems": True}, [1, 1.0], False)
    _check({"uniqueItems": True}, [1, True], True)
    _check({"uniqueItems": True}, [{"a": 1, "b": 2}, {"b": 2, "a": 1}], False)
    _check({"uniqueItems": False}, [1, 1], True)


def test_string_and_number_keywords():
    _check({"minLength": 1, "maxLength": 3}, "ab", True)
    _check({"minLength": 2}, "a", False)
    _check({"maxLength": 1}, "ab", False)
    _check({"minLength": 1}, "é", True)
    _check({"pattern": "^a+$"}, "aaa", True)
    _check({"pattern": "a+"}, "xxaayy", True)
    _check({"pattern": "^a+$"}, "ab", False)
    _check({"pattern": "^a+$"}, 1, True)
    _check({"minimum": 1.1, "maximum": 3}, 1.1, True)
    _check({"minimum": 1.1}, 0.6, False)
    _check({"maximum": 3}, 3.5, False)
    _check({"exclusiveMinimum": 1.1}, 1.2, True)
    _check({"exclusiveMinimum": 1.1}, 1.1, False)
    _check({"exclusiveMaximum": 3}, 2.9, True)
    _check({"exclusiveMaximum": 3}, 3, False)
    _check({"multipleOf": 1.5}, 4.5, True)
    _check({"multipleOf": 0.0001}, 0.00751, False)
    _check({"multipleOf": 1.5}, "nope", True)


def test_combinators_and_conditionals():
    _check({"allOf": [{"type": "integer"}, {"minimum": 2}]}, 3, True)
    _check({"allOf": [{"type": "integer"}, {"minimum": 2}]}, 1, False)
    _check({"anyOf": [{"type": "string"}, {"minimum": 5}]}, 6, True)
    _check({"anyOf": [{"type": "string"}, {"minimum": 5}]}, 1, False)
    _check({"oneOf": [{"type": "integer"}, {"minimum": 2}]}, 1, True)
    _check({"oneOf": [{"type": "integer"}, {"minimum": 2}]}, 3, False)
    _check({"oneOf": [{"type": "integer"}, {"minimum": 2}]}, 1.5, False)
    _check({"not": {"type": "string"}}, 1, True)
    _check({"not": {"type": "string"}}, "a", False)
    _check({"if": {"exclusiveMaximum": 0}, "then": {"minimum": -10}}, -1, True)
    _check({"if": {"exclusiveMaximum": 0}, "then": {"minimum": -10}}, -100, False)
    _check({"if": {"exclusiveMaximum": 0}, "then": {"minimum": -10}}, 3, True)
    _check({"if": {"const": 1}, "else": {"type": "string"}}, "a", True)
    _check({"if": {"const": 1}, "else": {"type": "string"}}, 2, False)
    _check({"then": {"const": 0}}, 1, True)
    _check({"if": False, "else": True}, "anything", True)


def test_ref_siblings_anchor_and_defs():
    schema = {
        "$id": "https://example.com/root.json",
        "$defs": {"reffed": {"type": "array"}},
        "properties": {"foo": {"$ref": "#/$defs/reffed", "maxItems": 2}},
    }
    _check(schema, {"foo": []}, True)
    _check(schema, {"foo": [1, 2, 3]}, False)
    _check(schema, {"foo": "x"}, False)
    anchored = {
        "$defs": {"A": {"$anchor": "foo", "type": "integer"}},
        "$ref": "#foo",
    }
    _check(anchored, 1, True)
    _check(anchored, "a", False)


def test_registry_and_cycle():
    registry = {
        "https://example.com/person.json": {
            "$id": "https://example.com/person.json",
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        }
    }
    schema = {"$ref": "https://example.com/person.json"}
    _check(schema, {"name": "Ada"}, True, registry=registry)
    _check(schema, {}, False, registry=registry)
    nested = {
        "$id": "https://example.com/root",
        "$defs": {
            "nested": {
                "$id": "https://example.com/nested",
                "$defs": {"foo": {"type": "string"}},
            }
        },
        "$ref": "https://example.com/nested#/$defs/foo",
    }
    _check(nested, "a", True)
    landed = {
        "$id": "https://example.com/root",
        "$defs": {
            "nested": {"$id": "https://example.com/nested", "type": "string"},
        },
        "$ref": "#/$defs/nested",
    }
    _check(landed, "a", True)
    landed_bad = validate(1, landed)
    assert landed_bad.ok is False
    assert landed_bad.errors[0].schema_path == "/type"
    crossing = {
        "$id": "https://example.com/root",
        "$defs": {
            "nested": {
                "$id": "https://example.com/nested",
                "$defs": {"foo": {"type": "string"}},
            }
        },
        "$ref": "#/$defs/nested/$defs/foo",
    }
    result = validate("a", crossing)
    assert result.ok is False
    assert result.errors[0].keyword == "$ref"

    recursive = {
        "type": "object",
        "properties": {"child": {"$ref": "#"}},
        "additionalProperties": False,
    }
    _check(recursive, {"child": {"child": {}}}, True)
    _check(recursive, {"child": {"extra": 1}}, False)
    cycle = validate(1, {"$ref": "#"})
    assert cycle.ok is False
    assert any(error.keyword == "$ref" and "cyclic" in error.message for error in cycle.errors)


def test_formats_switch():
    schema = {"format": "email"}
    _check(schema, "not-an-email", True, formats=False)
    _check(schema, "not-an-email", False, formats=True)
    _check(schema, "ada@example.com", True, formats=True)
    _check({"format": "date"}, "2020-02-29", True, formats=True)
    _check({"format": "date"}, "2021-02-29", False, formats=True)
    _check({"format": "date-time"}, "2020-02-29T00:00:00Z", True, formats=True)
    _check({"format": "uuid"}, "not-a-uuid", True, formats=True)
    _check({"format": "email"}, 12, True, formats=True)


def test_readme_documents_contract():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for keyword in SUPPORTED_KEYWORDS:
        assert f"`{keyword}`" in text, keyword
    for keyword in NOT_ENFORCED_KEYWORDS:
        assert f"`{keyword}`" in text, keyword
    assert "\\p{" in text or r"\p{" in text
    assert "urn:jsonschema2020:root" in text
    assert "256" in text
