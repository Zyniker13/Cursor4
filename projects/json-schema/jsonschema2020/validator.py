"""Draft 2020-12 validation.

Unknown keywords are ignored. ``unevaluatedItems``, ``$dynamicRef``,
``$dynamicAnchor``, and the ``content*`` keywords are not enforced.
``$schema`` is accepted and is not fetched.

``dependentSchemas`` applies each subschema to the whole instance when that
property is present. ``unevaluatedProperties`` uses annotations: property
names evaluated by ``properties``, ``patternProperties``,
``additionalProperties``, and ``unevaluatedProperties`` in this schema, plus
the same annotations published by in-place applicators (``$ref``, ``allOf``,
``anyOf``, ``oneOf``, ``if`` / ``then`` / ``else``, ``dependentSchemas``).
A failing subschema publishes nothing. Annotations stay inside one schema
evaluation, so sibling branches and ``not`` do not share them, and a ``$ref``
target does not see keywords beside the reference.

``$ref`` siblings apply. A reference that returns to the same schema object at
the same instance location is reported as a cyclic ``$ref`` error. Evaluation
also stops at ``MAX_EVAL_DEPTH`` so a cycle the stack check misses cannot
recurse without bound.

JSON Pointers are resolved inside one schema resource. A pointer that would
descend into a nested resource (an embedded schema with its own ``$id``) does
not resolve; use that resource's canonical URI instead.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import Any
from urllib.parse import unquote

from jsonschema2020.formats import format_matches
from jsonschema2020.pointer import array_index, pointer_join, pointer_tokens, tokens_to_pointer
from jsonschema2020.uri import fragment_of, resolve_uri, without_fragment

ROOT_BASE = "urn:jsonschema2020:root"
MAX_EVAL_DEPTH = 256

SUPPORTED_KEYWORDS: tuple[str, ...] = (
    "$id",
    "$schema",
    "$ref",
    "$defs",
    "$anchor",
    "type",
    "enum",
    "const",
    "properties",
    "required",
    "additionalProperties",
    "patternProperties",
    "minProperties",
    "maxProperties",
    "propertyNames",
    "dependentRequired",
    "dependentSchemas",
    "unevaluatedProperties",
    "prefixItems",
    "items",
    "contains",
    "minContains",
    "maxContains",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
    "format",
)

NOT_ENFORCED_KEYWORDS: tuple[str, ...] = (
    "unevaluatedItems",
    "$dynamicRef",
    "$dynamicAnchor",
    "contentMediaType",
    "contentEncoding",
    "contentSchema",
)

_OBJECT_OF_SCHEMAS = ("properties", "patternProperties", "$defs", "dependentSchemas")
_SINGLE_SCHEMA = (
    "additionalProperties",
    "unevaluatedProperties",
    "contains",
    "additionalItems",
    "propertyNames",
    "not",
    "if",
    "then",
    "else",
    "contentSchema",
    "unevaluatedItems",
)
_ARRAY_OF_SCHEMAS = ("prefixItems", "allOf", "anyOf", "oneOf")


@dataclass(frozen=True)
class Error:
    keyword: str
    instance_path: str
    schema_path: str
    message: str


@dataclass(frozen=True)
class Result:
    ok: bool
    errors: list[Error]


def validate(
    instance: Any,
    schema: Any,
    *,
    registry: Mapping[str, Any] | None = None,
    formats: bool = False,
) -> Result:
    """Validate ``instance`` against a draft 2020-12 ``schema``.

    ``registry`` maps absolute schema URIs to schemas referenced by ``$ref``
    but not embedded in ``schema``. ``formats`` defaults to false, matching
    draft 2020-12 where ``format`` is an annotation. When true, ``date``,
    ``date-time``, and ``email`` are asserted; other format names stay
    annotations.
    """
    if registry is not None:
        if not isinstance(registry, Mapping):
            raise TypeError("registry must be a mapping of schema URI to schema")
        for key in registry:
            if not isinstance(key, str):
                raise TypeError("registry keys must be URI strings")
    catalog = _Catalog(schema, registry, formats=formats)
    errors, _evaluated = catalog.evaluate(schema, instance)
    return Result(ok=not errors, errors=errors)


def _is_schema(value: Any) -> bool:
    return isinstance(value, (dict, bool))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value) and value.is_integer()
    return False


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if _is_integer(value):
        return "integer"
    if _is_number(value):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _type_matches(value: Any, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "number":
        return _is_number(value)
    if name == "integer":
        return _is_integer(value)
    return False


def _as_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        value = int(value)
    if value < 0:
        return None
    return int(value)


def _describe(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return repr(value)


def json_equal(left: Any, right: Any) -> bool:
    """JSON equality: ``1`` equals ``1.0``, and ``true`` does not equal ``1``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if left is None or right is None:
        return left is None and right is None
    if _is_number(left) and _is_number(right):
        return left == right
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(json_equal(left[key], right[key]) for key in left)
    return False


def _is_multiple_of(instance: Any, multiple: Any) -> bool:
    try:
        left = Fraction(instance) if isinstance(instance, int) else Fraction(str(instance))
        right = Fraction(multiple) if isinstance(multiple, int) else Fraction(str(multiple))
        if right == 0:
            return False
        return (left / right).denominator == 1
    except (ValueError, ZeroDivisionError, OverflowError, ArithmeticError):
        return False


class _Catalog:
    def __init__(self, root: Any, registry: Mapping[str, Any] | None, *, formats: bool) -> None:
        self.formats = formats
        self.resources: dict[str, Any] = {}
        self.anchors: dict[tuple[str, str], Any] = {}
        self.base_of: dict[int, str] = {}
        self.pointer_of: dict[int, str] = {}
        self.resource_root_ids: set[int] = set()
        self._regex: dict[str, re.Pattern[str] | re.error] = {}
        if registry:
            for uri, schema in registry.items():
                self.add_document(schema, uri)
        self.add_document(root, ROOT_BASE)

    def add_document(self, schema: Any, retrieval_uri: str) -> None:
        retrieval_uri = without_fragment(retrieval_uri)
        if not retrieval_uri:
            return
        self.resources[retrieval_uri] = schema
        if isinstance(schema, dict):
            self.resource_root_ids.add(id(schema))
            self._index(schema, retrieval_uri, retrieval_uri, "")

    def _index(self, schema: Any, parent_base: str, resource_uri: str, pointer: str) -> None:
        if not isinstance(schema, dict):
            return
        base = parent_base
        res_uri = resource_uri
        ptr = pointer
        id_value = schema.get("$id")
        if isinstance(id_value, str):
            canonical = without_fragment(resolve_uri(parent_base, id_value))
            if canonical:
                base = canonical
                res_uri = canonical
                ptr = ""
                self.resources[canonical] = schema
                self.resource_root_ids.add(id(schema))
        self.base_of[id(schema)] = base
        self.pointer_of[id(schema)] = ptr
        anchor = schema.get("$anchor")
        if isinstance(anchor, str):
            self.anchors[(res_uri, anchor)] = schema
        self._walk(schema, base, res_uri, ptr)

    def _index_child(self, sub: Any, base: str, resource_uri: str, pointer: str) -> None:
        if isinstance(sub, dict):
            self._index(sub, base, resource_uri, pointer)

    def _walk(self, schema: dict[str, Any], base: str, resource_uri: str, pointer: str) -> None:
        for keyword in _OBJECT_OF_SCHEMAS:
            value = schema.get(keyword)
            if isinstance(value, dict):
                for name, sub in value.items():
                    self._index_child(sub, base, resource_uri, pointer_join(pointer, keyword, str(name)))
        for keyword in _SINGLE_SCHEMA:
            value = schema.get(keyword)
            if _is_schema(value):
                self._index_child(value, base, resource_uri, pointer_join(pointer, keyword))
        items = schema.get("items")
        if isinstance(items, list):
            for index, sub in enumerate(items):
                self._index_child(sub, base, resource_uri, pointer_join(pointer, "items", str(index)))
        elif _is_schema(items):
            self._index_child(items, base, resource_uri, pointer_join(pointer, "items"))
        for keyword in _ARRAY_OF_SCHEMAS:
            value = schema.get(keyword)
            if isinstance(value, list):
                for index, sub in enumerate(value):
                    self._index_child(
                        sub, base, resource_uri, pointer_join(pointer, keyword, str(index))
                    )

    def compile_pattern(self, pattern: str) -> re.Pattern[str] | re.error:
        cached = self._regex.get(pattern)
        if cached is not None:
            return cached
        try:
            compiled: re.Pattern[str] | re.error = re.compile(pattern)
        except re.error as exc:
            compiled = exc
        self._regex[pattern] = compiled
        return compiled

    def resolve_ref(self, base: str, ref: str) -> tuple[Any, str] | None:
        absolute = resolve_uri(base, ref)
        uri = without_fragment(absolute)
        fragment = fragment_of(absolute)
        resource = self.resources.get(uri)
        if resource is None:
            return None
        if fragment == "":
            path = self.pointer_of.get(id(resource), "") if isinstance(resource, dict) else ""
            return resource, path
        decoded = unquote(fragment)
        if decoded.startswith("/"):
            tokens = pointer_tokens(fragment)
            if tokens is None:
                return None
            found = self.lookup_pointer(resource, tokens)
            if found is None:
                return None
            if isinstance(found, dict) and id(found) in self.pointer_of:
                path = self.pointer_of[id(found)]
            else:
                path = tokens_to_pointer(tokens)
            return found, path
        target = self.anchors.get((uri, decoded))
        if target is None:
            return None
        path = self.pointer_of.get(id(target), "") if isinstance(target, dict) else ""
        return target, path

    def lookup_pointer(self, resource: Any, tokens: list[str]) -> Any | None:
        current = resource
        for index, token in enumerate(tokens):
            if isinstance(current, dict):
                if token not in current:
                    return None
                nxt = current[token]
            elif isinstance(current, list):
                item_index = array_index(token)
                if item_index is None or item_index >= len(current):
                    return None
                nxt = current[item_index]
            else:
                return None
            more = index < len(tokens) - 1
            if (
                more
                and isinstance(nxt, dict)
                and id(nxt) in self.resource_root_ids
                and nxt is not resource
            ):
                return None
            current = nxt
        return current

    def evaluate(
        self,
        schema: Any,
        instance: Any,
        instance_pointer: str = "",
        schema_path_hint: str = "",
        stack: set[tuple[int, str]] | None = None,
        depth: int = 0,
    ) -> tuple[list[Error], set[str]]:
        """Validate one schema object.

        The second value is the set of instance property names this schema
        evaluated. It is empty when validation fails: a failing schema
        publishes no annotations. Names belong to this instance location
        only; child objects keep their own sets.
        """
        if stack is None:
            stack = set()
        if depth > MAX_EVAL_DEPTH:
            return (
                [
                    Error(
                        "evaluation",
                        instance_pointer,
                        schema_path_hint,
                        f"evaluation depth limit ({MAX_EVAL_DEPTH}) exceeded",
                    )
                ],
                set(),
            )
        if schema is True:
            return [], set()
        if schema is False:
            return (
                [
                    Error(
                        "false",
                        instance_pointer,
                        schema_path_hint,
                        "boolean schema false rejects every instance",
                    )
                ],
                set(),
            )
        if not isinstance(schema, dict):
            return (
                [
                    Error(
                        "schema",
                        instance_pointer,
                        schema_path_hint,
                        "schema must be a boolean or an object",
                    )
                ],
                set(),
            )
        key = (id(schema), instance_pointer)
        if key in stack:
            return (
                [
                    Error(
                        "$ref",
                        instance_pointer,
                        self.pointer_of.get(id(schema), schema_path_hint),
                        "cyclic $ref: this schema is already being evaluated at the same instance location",
                    )
                ],
                set(),
            )
        stack.add(key)
        try:
            errors, evaluated = self._apply(schema, instance, instance_pointer, stack, depth)
        finally:
            stack.discard(key)
        if errors:
            return errors, set()
        return errors, evaluated

    def _apply(
        self,
        schema: dict[str, Any],
        instance: Any,
        instance_pointer: str,
        stack: set[tuple[int, str]],
        depth: int,
    ) -> tuple[list[Error], set[str]]:
        errors: list[Error] = []
        # Property names evaluated at this instance location. Applicators
        # below merge names published by subschemas that succeed.
        evaluated: set[str] = set()
        schema_pointer = self.pointer_of.get(id(schema), "")
        base = self.base_of.get(id(schema), ROOT_BASE)

        def at(*tokens: str) -> str:
            return pointer_join(schema_pointer, *tokens)

        def descend(subschema: Any, value: Any, inst_path: str, hint: str) -> list[Error]:
            sub_errors, _child_names = self.evaluate(
                subschema, value, inst_path, hint, stack, depth + 1
            )
            return sub_errors

        def absorb(subschema: Any, hint: str) -> list[Error]:
            """Apply an in-place applicator and keep annotations if it succeeds."""
            sub_errors, sub_evaluated = self.evaluate(
                subschema, instance, instance_pointer, hint, stack, depth + 1
            )
            if not sub_errors:
                evaluated.update(sub_evaluated)
            return sub_errors

        if "$ref" in schema:
            ref = schema["$ref"]
            ref_path = at("$ref")
            if not isinstance(ref, str):
                errors.append(Error("$ref", instance_pointer, ref_path, "$ref must be a URI string"))
            else:
                resolved = self.resolve_ref(base, ref)
                if resolved is None:
                    absolute = resolve_uri(base, ref)
                    errors.append(
                        Error(
                            "$ref",
                            instance_pointer,
                            ref_path,
                            f"unresolved $ref {ref!r} ({absolute})",
                        )
                    )
                else:
                    target, target_path = resolved
                    errors.extend(absorb(target, target_path))

        if "type" in schema:
            expected = schema["type"]
            names = [expected] if isinstance(expected, str) else expected if isinstance(expected, list) else None
            if names is not None and not any(
                isinstance(name, str) and _type_matches(instance, name) for name in names
            ):
                shown = ", ".join(name for name in names if isinstance(name, str)) or "an unknown type"
                errors.append(
                    Error(
                        "type",
                        instance_pointer,
                        at("type"),
                        f"expected {shown} but found {_json_type_name(instance)}",
                    )
                )

        if "enum" in schema and isinstance(schema["enum"], list):
            if not any(json_equal(instance, candidate) for candidate in schema["enum"]):
                errors.append(
                    Error(
                        "enum",
                        instance_pointer,
                        at("enum"),
                        f"value {_describe(instance)} is not in the enum",
                    )
                )

        if "const" in schema and not json_equal(instance, schema["const"]):
            errors.append(
                Error(
                    "const",
                    instance_pointer,
                    at("const"),
                    f"value {_describe(instance)} is not the required constant {_describe(schema['const'])}",
                )
            )

        if _is_number(instance):
            if "minimum" in schema and _is_number(schema["minimum"]) and instance < schema["minimum"]:
                errors.append(
                    Error(
                        "minimum",
                        instance_pointer,
                        at("minimum"),
                        f"{_describe(instance)} is less than {_describe(schema['minimum'])}",
                    )
                )
            if "maximum" in schema and _is_number(schema["maximum"]) and instance > schema["maximum"]:
                errors.append(
                    Error(
                        "maximum",
                        instance_pointer,
                        at("maximum"),
                        f"{_describe(instance)} is greater than {_describe(schema['maximum'])}",
                    )
                )
            if (
                "exclusiveMinimum" in schema
                and _is_number(schema["exclusiveMinimum"])
                and instance <= schema["exclusiveMinimum"]
            ):
                errors.append(
                    Error(
                        "exclusiveMinimum",
                        instance_pointer,
                        at("exclusiveMinimum"),
                        f"{_describe(instance)} is not greater than {_describe(schema['exclusiveMinimum'])}",
                    )
                )
            if (
                "exclusiveMaximum" in schema
                and _is_number(schema["exclusiveMaximum"])
                and instance >= schema["exclusiveMaximum"]
            ):
                errors.append(
                    Error(
                        "exclusiveMaximum",
                        instance_pointer,
                        at("exclusiveMaximum"),
                        f"{_describe(instance)} is not less than {_describe(schema['exclusiveMaximum'])}",
                    )
                )
            if "multipleOf" in schema and _is_number(schema["multipleOf"]):
                if not _is_multiple_of(instance, schema["multipleOf"]):
                    errors.append(
                        Error(
                            "multipleOf",
                            instance_pointer,
                            at("multipleOf"),
                            f"{_describe(instance)} is not a multiple of {_describe(schema['multipleOf'])}",
                        )
                    )

        if isinstance(instance, str):
            if "minLength" in schema:
                minimum = _as_non_negative_int(schema["minLength"])
                if minimum is not None and len(instance) < minimum:
                    errors.append(
                        Error(
                            "minLength",
                            instance_pointer,
                            at("minLength"),
                            f"string length {len(instance)} is less than {minimum}",
                        )
                    )
            if "maxLength" in schema:
                maximum = _as_non_negative_int(schema["maxLength"])
                if maximum is not None and len(instance) > maximum:
                    errors.append(
                        Error(
                            "maxLength",
                            instance_pointer,
                            at("maxLength"),
                            f"string length {len(instance)} is greater than {maximum}",
                        )
                    )
            if "pattern" in schema and isinstance(schema["pattern"], str):
                compiled = self.compile_pattern(schema["pattern"])
                if isinstance(compiled, re.error):
                    errors.append(
                        Error(
                            "pattern",
                            instance_pointer,
                            at("pattern"),
                            f"pattern is not supported by Python's re: {compiled}",
                        )
                    )
                elif compiled.search(instance) is None:
                    errors.append(
                        Error(
                            "pattern",
                            instance_pointer,
                            at("pattern"),
                            f"string does not match pattern {_describe(schema['pattern'])}",
                        )
                    )

        if isinstance(instance, list):
            prefix = schema.get("prefixItems")
            prefix_len = len(prefix) if isinstance(prefix, list) else 0
            if isinstance(prefix, list):
                for index, subschema in enumerate(prefix):
                    if index >= len(instance):
                        break
                    errors.extend(
                        descend(
                            subschema,
                            instance[index],
                            pointer_join(instance_pointer, str(index)),
                            at("prefixItems", str(index)),
                        )
                    )
            if "items" in schema and _is_schema(schema["items"]):
                for index in range(prefix_len, len(instance)):
                    errors.extend(
                        descend(
                            schema["items"],
                            instance[index],
                            pointer_join(instance_pointer, str(index)),
                            at("items"),
                        )
                    )
            if "minItems" in schema:
                minimum = _as_non_negative_int(schema["minItems"])
                if minimum is not None and len(instance) < minimum:
                    errors.append(
                        Error(
                            "minItems",
                            instance_pointer,
                            at("minItems"),
                            f"array length {len(instance)} is less than {minimum}",
                        )
                    )
            if "maxItems" in schema:
                maximum = _as_non_negative_int(schema["maxItems"])
                if maximum is not None and len(instance) > maximum:
                    errors.append(
                        Error(
                            "maxItems",
                            instance_pointer,
                            at("maxItems"),
                            f"array length {len(instance)} is greater than {maximum}",
                        )
                    )
            if schema.get("uniqueItems") is True:
                duplicate = False
                for left in range(len(instance)):
                    for right in range(left + 1, len(instance)):
                        if json_equal(instance[left], instance[right]):
                            duplicate = True
                            break
                    if duplicate:
                        break
                if duplicate:
                    errors.append(
                        Error(
                            "uniqueItems",
                            instance_pointer,
                            at("uniqueItems"),
                            "array items are not unique",
                        )
                    )
            if "contains" in schema and _is_schema(schema["contains"]):
                matched = 0
                for index, item in enumerate(instance):
                    item_errors = descend(
                        schema["contains"],
                        item,
                        pointer_join(instance_pointer, str(index)),
                        at("contains"),
                    )
                    if not item_errors:
                        matched += 1
                if "minContains" in schema:
                    minimum = _as_non_negative_int(schema["minContains"])
                    if minimum is None:
                        minimum = 1
                else:
                    minimum = 1
                if matched < minimum:
                    keyword = "minContains" if "minContains" in schema else "contains"
                    errors.append(
                        Error(
                            keyword,
                            instance_pointer,
                            at(keyword),
                            f"{matched} array items matched contains; at least {minimum} required",
                        )
                    )
                if "maxContains" in schema:
                    maximum = _as_non_negative_int(schema["maxContains"])
                    if maximum is not None and matched > maximum:
                        errors.append(
                            Error(
                                "maxContains",
                                instance_pointer,
                                at("maxContains"),
                                f"{matched} array items matched contains; at most {maximum} allowed",
                            )
                        )

        if isinstance(instance, dict):
            properties = schema.get("properties")
            if not isinstance(properties, dict):
                properties = {}
            pattern_properties = schema.get("patternProperties")
            if not isinstance(pattern_properties, dict):
                pattern_properties = {}
            matched_patterns: set[str] = set()
            for pattern, subschema in pattern_properties.items():
                if not isinstance(pattern, str):
                    continue
                compiled = self.compile_pattern(pattern)
                if isinstance(compiled, re.error):
                    errors.append(
                        Error(
                            "patternProperties",
                            instance_pointer,
                            at("patternProperties", pattern),
                            f"pattern is not supported by Python's re: {compiled}",
                        )
                    )
                    continue
                for name, value in instance.items():
                    if isinstance(name, str) and compiled.search(name):
                        matched_patterns.add(name)
                        evaluated.add(name)
                        errors.extend(
                            descend(
                                subschema,
                                value,
                                pointer_join(instance_pointer, name),
                                at("patternProperties", pattern),
                            )
                        )
            for name, subschema in properties.items():
                if name in instance:
                    if isinstance(name, str):
                        evaluated.add(name)
                    errors.extend(
                        descend(
                            subschema,
                            instance[name],
                            pointer_join(instance_pointer, str(name)),
                            at("properties", str(name)),
                        )
                    )
            if "additionalProperties" in schema and _is_schema(schema["additionalProperties"]):
                additional = schema["additionalProperties"]
                for name, value in instance.items():
                    if not isinstance(name, str):
                        continue
                    if name in properties or name in matched_patterns:
                        continue
                    evaluated.add(name)
                    if additional is False:
                        errors.append(
                            Error(
                                "additionalProperties",
                                pointer_join(instance_pointer, name),
                                at("additionalProperties"),
                                f"additional property {name!r} is not allowed",
                            )
                        )
                    elif additional is not True and _is_schema(additional):
                        errors.extend(
                            descend(
                                additional,
                                value,
                                pointer_join(instance_pointer, name),
                                at("additionalProperties"),
                            )
                        )
            if "required" in schema and isinstance(schema["required"], list):
                for name in schema["required"]:
                    if isinstance(name, str) and name not in instance:
                        errors.append(
                            Error(
                                "required",
                                instance_pointer,
                                at("required"),
                                f"missing required property {name!r}",
                            )
                        )
            dependent = schema.get("dependentRequired")
            if isinstance(dependent, dict):
                for name, required_names in dependent.items():
                    if name not in instance or not isinstance(required_names, list):
                        continue
                    for required_name in required_names:
                        if isinstance(required_name, str) and required_name not in instance:
                            errors.append(
                                Error(
                                    "dependentRequired",
                                    instance_pointer,
                                    at("dependentRequired"),
                                    f"property {name!r} requires {required_name!r}",
                                )
                            )
            if "propertyNames" in schema and _is_schema(schema["propertyNames"]):
                for name in instance:
                    if not isinstance(name, str):
                        continue
                    errors.extend(
                        descend(
                            schema["propertyNames"],
                            name,
                            pointer_join(instance_pointer, name),
                            at("propertyNames"),
                        )
                    )
            if "minProperties" in schema:
                minimum = _as_non_negative_int(schema["minProperties"])
                if minimum is not None and len(instance) < minimum:
                    errors.append(
                        Error(
                            "minProperties",
                            instance_pointer,
                            at("minProperties"),
                            f"object has {len(instance)} properties; at least {minimum} required",
                        )
                    )
            if "maxProperties" in schema:
                maximum = _as_non_negative_int(schema["maxProperties"])
                if maximum is not None and len(instance) > maximum:
                    errors.append(
                        Error(
                            "maxProperties",
                            instance_pointer,
                            at("maxProperties"),
                            f"object has {len(instance)} properties; at most {maximum} allowed",
                        )
                    )

        if self.formats and isinstance(instance, str) and isinstance(schema.get("format"), str):
            outcome = format_matches(schema["format"], instance)
            if outcome is False:
                errors.append(
                    Error(
                        "format",
                        instance_pointer,
                        at("format"),
                        f"string is not a valid {schema['format']}",
                    )
                )

        if "allOf" in schema and isinstance(schema["allOf"], list):
            collected: list[Error] = []
            for index, subschema in enumerate(schema["allOf"]):
                collected.extend(absorb(subschema, at("allOf", str(index))))
            if collected:
                errors.append(
                    Error("allOf", instance_pointer, at("allOf"), "not all subschemas matched")
                )
                errors.extend(collected)

        if "anyOf" in schema and isinstance(schema["anyOf"], list):
            collected = []
            matched = False
            # Every branch is evaluated. Annotations come from every branch
            # that succeeds, not only the first, so two matches can cover
            # different property names.
            for index, subschema in enumerate(schema["anyOf"]):
                sub_errors = absorb(subschema, at("anyOf", str(index)))
                if not sub_errors:
                    matched = True
                else:
                    collected.extend(sub_errors)
            if not matched:
                errors.append(
                    Error("anyOf", instance_pointer, at("anyOf"), "no subschema matched")
                )
                errors.extend(collected)

        if "oneOf" in schema and isinstance(schema["oneOf"], list):
            matched = 0
            collected = []
            matched_names: set[str] = set()
            for index, subschema in enumerate(schema["oneOf"]):
                sub_errors, sub_evaluated = self.evaluate(
                    subschema,
                    instance,
                    instance_pointer,
                    at("oneOf", str(index)),
                    stack,
                    depth + 1,
                )
                if not sub_errors:
                    matched += 1
                    matched_names = sub_evaluated
                else:
                    collected.extend(sub_errors)
            if matched != 1:
                errors.append(
                    Error(
                        "oneOf",
                        instance_pointer,
                        at("oneOf"),
                        f"expected exactly one matching subschema, found {matched}",
                    )
                )
                if matched == 0:
                    errors.extend(collected)
            else:
                evaluated.update(matched_names)

        if "not" in schema:
            # ``not`` inverts the result and does not publish annotations.
            # The subschema still collects annotations for its own keywords.
            sub_errors = descend(schema["not"], instance, instance_pointer, at("not"))
            if not sub_errors:
                errors.append(
                    Error(
                        "not",
                        instance_pointer,
                        at("not"),
                        "instance matched the schema that not rejects",
                    )
                )

        if "if" in schema:
            if_errors = absorb(schema["if"], at("if"))
            if not if_errors:
                if "then" in schema:
                    errors.extend(absorb(schema["then"], at("then")))
            elif "else" in schema:
                errors.extend(absorb(schema["else"], at("else")))

        if isinstance(instance, dict):
            dependent_schemas = schema.get("dependentSchemas")
            if isinstance(dependent_schemas, dict):
                for name, subschema in dependent_schemas.items():
                    if name not in instance:
                        continue
                    errors.extend(absorb(subschema, at("dependentSchemas", str(name))))
            if "unevaluatedProperties" in schema and _is_schema(schema["unevaluatedProperties"]):
                unevaluated = schema["unevaluatedProperties"]
                for name, value in instance.items():
                    if not isinstance(name, str) or name in evaluated:
                        continue
                    evaluated.add(name)
                    if unevaluated is False:
                        errors.append(
                            Error(
                                "unevaluatedProperties",
                                pointer_join(instance_pointer, name),
                                at("unevaluatedProperties"),
                                f"unevaluated property {name!r} is not allowed",
                            )
                        )
                    elif unevaluated is not True:
                        errors.extend(
                            descend(
                                unevaluated,
                                value,
                                pointer_join(instance_pointer, name),
                                at("unevaluatedProperties"),
                            )
                        )

        return errors, evaluated
