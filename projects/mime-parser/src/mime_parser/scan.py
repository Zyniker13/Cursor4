"""Small scanners for RFC 5322 comments and RFC 2045 tokens."""

from __future__ import annotations

TSPECIALS = set('()<>@,;:\\"/[]?=')


def skip_ws_comments(value: str, index: int) -> int:
    """Skip whitespace and nested parenthetical comments."""
    length = len(value)
    while index < length:
        char = value[index]
        if char in " \t\r\n":
            index += 1
            continue
        if char == "(":
            index = skip_comment(value, index)
            continue
        break
    return index


def skip_comment(value: str, index: int) -> int:
    """Skip a comment starting at ``(``. Unbalanced comments consume the rest."""
    length = len(value)
    depth = 1
    index += 1
    while index < length and depth:
        char = value[index]
        if char == "\\" and index + 1 < length:
            index += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        index += 1
    return index


def read_token(value: str, index: int) -> tuple[str, int]:
    """Read an RFC 2045 token. ``*`` is allowed so RFC 2231 names stay intact."""
    length = len(value)
    start = index
    while index < length:
        char = value[index]
        if char in TSPECIALS or char.isspace():
            break
        index += 1
    return value[start:index], index


def read_quoted(value: str, index: int) -> tuple[str, int]:
    """Read a quoted-string starting at the opening quote. Backslashes unescape."""
    length = len(value)
    index += 1
    chars: list[str] = []
    while index < length:
        char = value[index]
        if char == "\\" and index + 1 < length:
            chars.append(value[index + 1])
            index += 2
            continue
        if char == '"':
            return "".join(chars), index + 1
        chars.append(char)
        index += 1
    return "".join(chars), index
