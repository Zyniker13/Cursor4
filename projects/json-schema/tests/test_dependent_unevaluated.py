"""dependentSchemas and annotation-based unevaluatedProperties."""

from jsonschema2020 import validate


def test_dependent_schemas_apply_only_when_the_property_is_present():
    schema = {
        "dependentSchemas": {
            "bar": {
                "properties": {
                    "foo": {"type": "integer"},
                    "bar": {"type": "integer"},
                }
            }
        }
    }
    assert validate({"foo": 1, "bar": 2}, schema).ok
    assert validate({"foo": "quux"}, schema).ok
    assert not validate({"foo": "quux", "bar": 2}, schema).ok
    assert not validate({"foo": 2, "bar": "quux"}, schema).ok
    assert validate(["bar"], schema).ok
    assert validate("foobar", schema).ok
    assert validate(12, schema).ok


def test_dependent_schemas_boolean_and_escaped_names():
    booleans = {"dependentSchemas": {"foo": True, "bar": False}}
    assert validate({"foo": 1}, booleans).ok
    assert not validate({"bar": 2}, booleans).ok
    assert not validate({"foo": 1, "bar": 2}, booleans).ok
    assert validate({}, booleans).ok

    escaped = {
        "dependentSchemas": {
            "foo\tbar": {"minProperties": 4},
            "foo'bar": {"required": ['foo"bar']},
        }
    }
    assert validate({"foo\tbar": 1, "a": 2, "b": 3, "c": 4}, escaped).ok
    assert not validate({"foo\tbar": 1, "a": 2}, escaped).ok
    missing = validate({"foo'bar": 1}, escaped)
    assert not missing.ok
    assert any(
        error.keyword == "required" and "/dependentSchemas/foo'bar" in error.schema_path
        for error in missing.errors
    )


def test_dependent_schemas_do_not_declare_properties_for_additional_properties():
    schema = {
        "properties": {"foo2": {}},
        "dependentSchemas": {
            "foo": {},
            "foo2": {"properties": {"bar": {}}},
        },
        "additionalProperties": False,
    }
    assert not validate({"foo": ""}, schema).ok
    assert not validate({"bar": ""}, schema).ok
    assert not validate({"foo2": "", "bar": ""}, schema).ok
    assert validate({"foo2": ""}, schema).ok


def test_unevaluated_properties_with_properties_patterns_and_additional():
    properties = {
        "properties": {"foo": {"type": "string"}},
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo"}, properties).ok
    extra = validate({"foo": "foo", "bar": "bar"}, properties)
    assert not extra.ok
    assert extra.errors[0].keyword == "unevaluatedProperties"
    assert extra.errors[0].instance_path == "/bar"
    assert extra.errors[0].schema_path == "/unevaluatedProperties"

    patterns = {
        "patternProperties": {"^foo": {"type": "string"}},
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "foox": "x"}, patterns).ok
    assert not validate({"foo": "foo", "bar": "bar"}, patterns).ok
    assert not validate({"foo": 1}, patterns).ok

    covered = {
        "properties": {"foo": {"type": "string"}},
        "additionalProperties": True,
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "bar": "bar"}, covered).ok

    typed = {
        "properties": {"foo": {"type": "string"}},
        "additionalProperties": {"type": "string"},
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "bar": "bar"}, typed).ok
    assert not validate({"foo": "foo", "bar": 1}, typed).ok

    schema_value = validate({"a/b": "no"}, {"unevaluatedProperties": {"minLength": 3}})
    assert not schema_value.ok
    assert schema_value.errors[0].keyword == "minLength"
    assert schema_value.errors[0].instance_path == "/a~1b"
    assert schema_value.errors[0].schema_path == "/unevaluatedProperties/minLength"
    assert validate({"a/b": None}, {"unevaluatedProperties": {"type": "null"}}).ok
    assert validate([1], {"unevaluatedProperties": False}).ok


def test_unevaluated_properties_annotations_from_applicators():
    nested = {
        "properties": {"foo": {"type": "string"}},
        "allOf": [{"properties": {"bar": {"type": "string"}}}],
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "bar": "bar"}, nested).ok
    assert not validate({"foo": "foo", "bar": "bar", "baz": "baz"}, nested).ok

    nested_patterns = {
        "properties": {"foo": {"type": "string"}},
        "allOf": [{"patternProperties": {"^bar": {"type": "string"}}}],
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "bar": "bar"}, nested_patterns).ok
    assert not validate({"foo": "foo", "baz": "baz"}, nested_patterns).ok

    nested_additional = {
        "properties": {"foo": {"type": "string"}},
        "allOf": [{"additionalProperties": True}],
        "unevaluatedProperties": False,
    }
    assert validate({"foo": "foo", "bar": "bar"}, nested_additional).ok

    # A name evaluated on a nested instance is not evaluated on the parent.
    location = {
        "properties": {"foo": {"properties": {"bar": {"type": "string"}}}},
        "unevaluatedProperties": False,
    }
    assert validate({"foo": {"bar": "foo"}}, location).ok
    assert not validate({"foo": {"bar": "foo"}, "bar": "bar"}, location).ok

    cousins = {
        "allOf": [
            {"properties": {"foo": True}},
            {"unevaluatedProperties": False},
        ]
    }
    assert not validate({"foo": 1}, cousins).ok

    ref_scope = {
        "$defs": {"A": {"unevaluatedProperties": False}},
        "properties": {"prop1": {"type": "string"}},
        "$ref": "#/$defs/A",
    }
    assert not validate({"prop1": "match"}, ref_scope).ok

    inside_not = {
        "not": {
            "anyOf": [True, {"properties": {"foo": True}}],
            "unevaluatedProperties": False,
        }
    }
    assert validate({"bar": 1}, inside_not).ok
    assert not validate({"foo": 1}, inside_not).ok


def test_dependent_schemas_publish_annotations_to_unevaluated_properties():
    schema = {
        "properties": {"foo2": {}},
        "dependentSchemas": {
            "foo": {},
            "foo2": {"properties": {"bar": {}}},
        },
        "unevaluatedProperties": False,
    }
    assert not validate({"foo": ""}, schema).ok
    assert not validate({"bar": ""}, schema).ok
    assert validate({"foo2": "", "bar": ""}, schema).ok
