"""Resolve local JSON References inside one OpenAPI document.

Only fragments that start with ``#`` are followed (``#/components/schemas/Pet``
and other JSON Pointers). Remote refs such as ``https://...`` or
``other.yaml#/components/schemas/Pet`` are returned as markers and are not
fetched. A ref chain that repeats a fragment is returned as a circular marker
so callers stop instead of looping.
"""

from __future__ import annotations

from typing import Any

CIRCULAR = "x-openapi-diff-circular-ref"
REMOTE = "x-openapi-diff-remote-ref"
UNRESOLVED = "x-openapi-diff-unresolved-ref"
MARKER_KEYS = (CIRCULAR, REMOTE, UNRESOLVED)


def is_marker(node: Any) -> bool:
    """True when ``node`` is an unresolved, remote, or circular ref marker."""
    return isinstance(node, dict) and any(key in node for key in MARKER_KEYS)


def decode_token(token: str) -> str:
    """Decode one JSON Pointer token (``~1`` then ``~0``)."""
    return token.replace("~1", "/").replace("~0", "~")


def resolve_pointer(document: Any, pointer: str) -> Any:
    """Resolve a JSON Pointer or ``#`` fragment against ``document``.

    Returns ``None`` when the pointer does not exist. ``#`` and an empty
    pointer both mean the document itself.
    """
    if pointer.startswith("#"):
        pointer = pointer[1:]
    if pointer == "":
        return document
    if not pointer.startswith("/"):
        return None
    current = document
    for raw in pointer.split("/")[1:]:
        token = decode_token(raw)
        if isinstance(current, dict):
            if token not in current:
                return None
            current = current[token]
        elif isinstance(current, list):
            if not token.isdigit():
                return None
            index = int(token)
            if index >= len(current):
                return None
            current = current[index]
        else:
            return None
    return current


def deref_node(node: Any, root: Any, stack: tuple[str, ...] = ()) -> tuple[Any, tuple[str, ...]]:
    """Follow local ``$ref`` links at the top of ``node``.

    Nested schemas are left in place. The returned stack lists every fragment
    followed to produce the result. Sibling keywords beside ``$ref`` override
    the target (OpenAPI 3.1 / JSON Schema). The target document is not mutated.
    """
    if not isinstance(node, dict) or not isinstance(node.get("$ref"), str):
        return node, stack

    current: Any = node
    seen = stack
    overlays: list[dict[str, Any]] = []

    while isinstance(current, dict) and isinstance(current.get("$ref"), str):
        ref = current["$ref"]
        siblings = {key: value for key, value in current.items() if key != "$ref"}
        if siblings:
            overlays.append(siblings)
        if not ref.startswith("#"):
            return {REMOTE: ref, "$ref": ref}, seen
        if ref in seen:
            return {CIRCULAR: ref}, seen
        seen = seen + (ref,)
        target = resolve_pointer(root, ref)
        if target is None:
            return {UNRESOLVED: ref}, seen
        current = target

    if not isinstance(current, dict):
        return current, seen
    if not overlays:
        return current, seen

    merged = dict(current)
    # overlays[0] is the outermost schema; apply it last so it wins.
    for siblings in reversed(overlays):
        merged.update(siblings)
    return merged, seen
