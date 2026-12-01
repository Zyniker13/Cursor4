"""RFC 2046 multipart boundary splitting.

The CRLF (or LF) that precedes a boundary delimiter belongs to the delimiter,
not to the previous body. A boundary line is ``--`` + boundary, optional
linear whitespace, and a line ending. The closing delimiter appends ``--``
before that whitespace. Both preamble and epilogue are preserved. A missing
closing delimiter still returns the parts that were found, plus an error.
"""

from __future__ import annotations

from dataclasses import dataclass

from mime_parser.errors import PartError


@dataclass(frozen=True)
class MultipartSplit:
    preamble: bytes
    parts: list[bytes]
    epilogue: bytes | None
    error: PartError | None


@dataclass(frozen=True)
class _Delimiter:
    start: int
    end: int
    is_close: bool


def split_multipart(body: bytes, boundary: str) -> MultipartSplit:
    try:
        marker = b"--" + boundary.encode("us-ascii")
    except UnicodeEncodeError:
        return MultipartSplit(
            b"",
            [],
            None,
            PartError("invalid_boundary", "multipart boundary is not US-ASCII"),
        )
    if marker == b"--":
        return MultipartSplit(
            b"",
            [],
            None,
            PartError("missing_boundary", "multipart boundary is empty"),
        )

    found = _find_delimiters(body, marker)
    if not found:
        return MultipartSplit(
            b"",
            [],
            None,
            PartError("boundary_not_found", f"boundary {boundary!r} was not found"),
        )

    first = found[0]
    preamble = body[: _end_before_delimiter(body, first.start)]
    if first.is_close:
        return MultipartSplit(preamble, [], body[first.end :], None)

    parts: list[bytes] = []
    for previous, nxt in zip(found, found[1:]):
        if previous.is_close:
            break
        parts.append(body[previous.end : _end_before_delimiter(body, nxt.start)])
        if nxt.is_close:
            return MultipartSplit(preamble, parts, body[nxt.end :], None)

    last = found[-1]
    if not last.is_close:
        parts.append(body[last.end :])
        return MultipartSplit(
            preamble,
            parts,
            None,
            PartError(
                "missing_close_delimiter",
                f"boundary {boundary!r} has no closing delimiter",
            ),
        )
    return MultipartSplit(preamble, parts, body[last.end :], None)


def _find_delimiters(body: bytes, marker: bytes) -> list[_Delimiter]:
    found: list[_Delimiter] = []
    cursor = 0
    length = len(body)
    while cursor < length:
        at = body.find(marker, cursor)
        if at < 0:
            break
        if not _at_line_start(body, at):
            cursor = at + 1
            continue
        end = at + len(marker)
        is_close = False
        if body.startswith(b"--", end):
            is_close = True
            end += 2
        while end < length and body[end] in b" \t":
            end += 1
        if end >= length:
            found.append(_Delimiter(at, end, is_close))
            break
        if body[end] == 0x0A:
            found.append(_Delimiter(at, end + 1, is_close))
            cursor = end + 1
            continue
        if body[end] == 0x0D and end + 1 < length and body[end + 1] == 0x0A:
            found.append(_Delimiter(at, end + 2, is_close))
            cursor = end + 2
            continue
        cursor = at + 1
    return found


def _at_line_start(body: bytes, index: int) -> bool:
    return index == 0 or body[index - 1] == 0x0A


def _end_before_delimiter(body: bytes, index: int) -> int:
    if index >= 2 and body[index - 2 : index] == b"\r\n":
        return index - 2
    if index >= 1 and body[index - 1] == 0x0A:
        return index - 1
    return index
