"""JSON Pointer helpers (RFC 6901) for instance and schema paths."""

from __future__ import annotations

from urllib.parse import unquote


def escape_token(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def unescape_token(token: str) -> str:
    # ``~1`` must be replaced before ``~0`` so ``~01`` stays ``~1``.
    return token.replace("~1", "/").replace("~0", "~")


def pointer_join(base: str, *tokens: str) -> str:
    out = base
    for token in tokens:
        out += "/" + escape_token(token)
    return out


def tokens_to_pointer(tokens: list[str]) -> str:
    return pointer_join("", *tokens)


def pointer_tokens(fragment: str) -> list[str] | None:
    """Decode a JSON Pointer fragment, including percent-encoding.

    ``fragment`` is the raw fragment (no leading ``#``). An empty fragment is
    not a pointer; callers treat that as the whole resource. A pointer
    fragment starts with ``/`` after percent-decoding.
    """
    decoded = unquote(fragment)
    if not decoded.startswith("/"):
        return None
    return [unescape_token(part) for part in decoded.split("/")[1:]]


def array_index(token: str) -> int | None:
    """Return a canonical RFC 6901 array index, or None."""
    if token == "0":
        return 0
    if token.isdigit() and not token.startswith("0"):
        return int(token)
    return None
