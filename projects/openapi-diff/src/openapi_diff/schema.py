"""Flatten schemas enough to compare types, enums, required, and properties.

``allOf`` is merged: properties and ``required`` are combined, and ``type`` /
``enum`` intersect. ``oneOf``, ``anyOf``, and ``not`` are not interpreted.
``number`` accepts integers when deciding whether a type change is narrower.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from openapi_diff.refs import deref_node, is_marker

TYPE_ORDER = ("string", "number", "integer", "boolean", "array", "object", "null")


@dataclass
class FlatSchema:
    skipped: bool = False
    types: set[str] | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    required: set[str] = field(default_factory=set)
    enum: list[Any] | None = None
    items: Any = None
    description: str | None = None
    stack: tuple[str, ...] = ()
    object_like: bool = False
    array_like: bool = False

    def known_types(self) -> set[str] | None:
        """Types that are explicit, or inferred from object/array keywords.

        ``None`` means the schema does not say. That is not treated as "any".
        """
        if self.types is not None:
            return set(self.types)
        if self.object_like or self.properties or self.required:
            return {"object"}
        if self.array_like or self.items is not None:
            return {"array"}
        return None


def declared_types(node: dict[str, Any]) -> set[str] | None:
    """Return the schema's ``type`` set, folding in OpenAPI 3.0 ``nullable``."""
    raw = node.get("type")
    types: set[str] | None = None
    if isinstance(raw, str):
        types = {raw}
    elif isinstance(raw, list):
        types = {item for item in raw if isinstance(item, str)}
    if not types:
        return None
    result = set(types)
    if node.get("nullable") is True:
        result.add("null")
    elif node.get("nullable") is False:
        result.discard("null")
    return result


def expand_types(types: set[str]) -> set[str]:
    """Expand ``number`` so it also counts as allowing ``integer``."""
    expanded = set(types)
    if "number" in expanded:
        expanded.add("integer")
    return expanded


def contract_types(allowed: set[str]) -> set[str]:
    """Convert an expanded type set back to OpenAPI type names."""
    result: set[str] = set()
    rest = set(allowed)
    if "number" in rest:
        result.add("number")
        rest.discard("number")
        rest.discard("integer")
    elif "integer" in rest:
        result.add("integer")
        rest.discard("integer")
    for name in ("string", "boolean", "array", "object", "null"):
        if name in rest:
            result.add(name)
            rest.discard(name)
    result.update(rest)
    return result


def combine_types(sets: list[set[str]]) -> set[str] | None:
    """Intersect ``allOf`` type declarations."""
    if not sets:
        return None
    allowed: set[str] | None = None
    for item in sets:
        expanded = expand_types(item)
        allowed = expanded if allowed is None else allowed & expanded
    if allowed is None:
        return None
    return contract_types(allowed)


def types_narrowed(old: set[str] | None, new: set[str] | None) -> bool:
    """True when a previously allowed type is no longer allowed.

    Missing type information on either side is not a change. ``integer`` to
    ``number`` is widening. ``string`` to ``integer``, ``number`` to
    ``integer``, and dropping a member of a type array (including ``null``)
    are narrowing.
    """
    if old is None or new is None:
        return False
    return bool(expand_types(old) - expand_types(new))


def display_types(types: set[str] | None) -> str:
    if not types:
        return "unspecified"
    shown = [name for name in TYPE_ORDER if name in types]
    extras = sorted(types.difference(TYPE_ORDER))
    return ", ".join([*shown, *extras])


def flatten_schema(schema: Any, root: Any, stack: tuple[str, ...] = ()) -> FlatSchema:
    """Resolve the top of ``schema`` and merge ``allOf`` facets.

    Returns a skipped schema for remote, circular, and dangling local refs.
    """
    if not isinstance(schema, dict):
        return FlatSchema(stack=stack)

    resolved, seen = deref_node(schema, root, stack)
    if not isinstance(resolved, dict):
        return FlatSchema(stack=seen)
    if is_marker(resolved):
        return FlatSchema(skipped=True, stack=seen)

    description = resolved.get("description")
    if not isinstance(description, str):
        description = None

    properties: dict[str, Any] = {}
    required: set[str] = set()
    type_sets: list[set[str]] = []
    enum_lists: list[list[Any]] = []
    items: Any = None
    object_like = False
    array_like = False

    def absorb(node: dict[str, Any]) -> None:
        nonlocal items, object_like, array_like
        props = node.get("properties")
        if isinstance(props, dict):
            object_like = True
            for name, sub in props.items():
                if not isinstance(name, str):
                    continue
                if name in properties:
                    properties[name] = {"allOf": [properties[name], sub]}
                else:
                    properties[name] = sub
        req = node.get("required")
        if isinstance(req, list):
            object_like = True
            for name in req:
                if isinstance(name, str):
                    required.add(name)
        if "additionalProperties" in node:
            object_like = True
        declared = declared_types(node)
        if declared is not None:
            type_sets.append(declared)
        if isinstance(node.get("enum"), list):
            enum_lists.append(list(node["enum"]))
        if "items" in node:
            array_like = True
            item_schema = node.get("items")
            if items is None:
                items = item_schema
            else:
                items = {"allOf": [items, item_schema]}

    def walk(node: Any, walk_stack: tuple[str, ...], depth: int) -> tuple[str, ...]:
        """Merge ``node`` and return the ref stack, including refs used to do so."""
        if depth > 64:
            return walk_stack
        current, current_stack = deref_node(node, root, walk_stack)
        if not isinstance(current, dict) or is_marker(current):
            return current_stack
        branches = current.get("allOf")
        if isinstance(branches, list):
            own = {key: value for key, value in current.items() if key != "allOf"}
            if own:
                absorb(own)
            stack_now = current_stack
            for branch in branches:
                stack_now = walk(branch, stack_now, depth + 1)
            return stack_now
        absorb(current)
        return current_stack

    # Refs followed while merging allOf must stay on the stack. Otherwise a
    # property that points back at a schema inlined via allOf is expanded again.
    seen = walk(resolved, seen, 0)

    enum: list[Any] | None
    if not enum_lists:
        enum = None
    else:
        enum = list(enum_lists[0])
        for other in enum_lists[1:]:
            enum = [value for value in enum if value in other]

    return FlatSchema(
        skipped=False,
        types=combine_types(type_sets),
        properties=properties,
        required=required,
        enum=enum,
        items=items,
        description=description,
        stack=seen,
        object_like=object_like,
        array_like=array_like,
    )
