"""Header blocks, unfolding, and RFC 2047 encoded-words."""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterator, Mapping

from mime_parser.errors import PartError

# RFC 5322 field-name: printable US-ASCII except ":".
_FIELD_NAME = re.compile(r"^[!-9;-~]+$")

# charset may carry an RFC 2231 language suffix (utf-8*en). The payload cannot
# contain "?" or whitespace. The payload match is non-greedy so a padding "="
# inside base64 is kept and the terminating "?=" is not swallowed.
_ENCODED_WORD = re.compile(r"=\?([^?\s]+)\?([BbQq])\?([^?\s]*?)\?=")


def decode_header_bytes(data: bytes) -> str:
    """Decode a header block. Valid UTF-8 is kept; otherwise Latin-1 preserves bytes."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def split_header_body(raw: bytes) -> tuple[bytes, bytes] | None:
    """Split on the first blank line.

    Returns ``(header_bytes, body_bytes)`` without the separating blank line,
    or ``None`` when no blank line exists. Both CRLF and LF separators are
    recognized. The earliest separator wins.

    A block that itself begins with a blank line has no header fields. That is
    how a MIME part with an empty header area is framed: the boundary line's
    CRLF is not part of the part, so the part starts with the blank line.
    """
    if raw.startswith(b"\r\n"):
        return b"", raw[2:]
    if raw.startswith(b"\n"):
        return b"", raw[1:]
    crlf = raw.find(b"\r\n\r\n")
    lf = raw.find(b"\n\n")
    if crlf < 0 and lf < 0:
        return None
    if crlf >= 0 and (lf < 0 or crlf < lf):
        return raw[:crlf], raw[crlf + 4 :]
    return raw[:lf], raw[lf + 2 :]


def looks_like_header_block(raw: bytes) -> bool:
    """True when every line is a header field or a continuation and one field exists."""
    if not raw:
        return False
    text = decode_header_bytes(raw)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    saw_field = False
    for line in lines:
        if line.endswith("\r"):
            line = line[:-1]
        if line == "":
            return False
        if line[0] in " \t":
            if not saw_field:
                return False
            continue
        name, sep, _value = line.partition(":")
        if not sep or not _FIELD_NAME.match(name):
            return False
        saw_field = True
    return saw_field


def parse_header_block(
    data: bytes,
) -> tuple[list[tuple[str, str, str]], PartError | None]:
    """Parse a header block into ``(name, unfolded_raw, decoded)`` fields.

    Unfolding removes a CRLF or LF that is followed by WSP and keeps that WSP.
    Leading WSP after the colon and trailing WSP on the finished value are
    removed. The decoded value has RFC 2047 encoded-words replaced. Callers
    that need structured syntax (addresses, Content-Type) should use the raw
    value so encoded-words are still atoms.
    """
    if data == b"":
        return [], None
    text = decode_header_bytes(data)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()

    fields: list[tuple[str, str, str]] = []
    error: PartError | None = None
    current_name: str | None = None
    current_raw: str | None = None

    def finish() -> None:
        nonlocal current_name, current_raw
        if current_name is None or current_raw is None:
            return
        raw_value = current_raw.rstrip(" \t")
        fields.append((current_name, raw_value, decode_encoded_words(raw_value)))
        current_name = None
        current_raw = None

    for line in lines:
        if line.endswith("\r"):
            line = line[:-1]
        if line == "":
            continue
        if line[0] in " \t":
            if current_raw is None:
                error = error or PartError(
                    "malformed_header",
                    "folded header line does not follow a header field",
                )
                continue
            current_raw += line
            continue
        finish()
        if ":" not in line:
            error = error or PartError(
                "malformed_header",
                "header line has no name/value separator",
            )
            continue
        name, value = line.split(":", 1)
        if not _FIELD_NAME.match(name):
            error = error or PartError(
                "malformed_header",
                f"invalid header field name {name!r}",
            )
            continue
        current_name = name
        current_raw = value.lstrip(" \t")
    finish()
    return fields, error


def decode_encoded_words(value: str) -> str:
    """Replace RFC 2047 encoded-words.

    Whitespace that sits only between two successfully decoded encoded-words
    is discarded. An encoded-word whose charset or payload cannot be decoded
    is left unchanged. A ``charset*language`` prefix keeps the charset and
    drops the language tag.
    """
    matches = list(_ENCODED_WORD.finditer(value))
    if not matches:
        return value
    pieces: list[str] = []
    last = 0
    previous_decoded = False
    for match in matches:
        gap = value[last : match.start()]
        decoded = _decode_encoded_word(match.group(1), match.group(2), match.group(3))
        only_space = gap.strip(" \t") == ""
        if previous_decoded and decoded is not None and only_space:
            pass
        else:
            pieces.append(gap)
        if decoded is None:
            pieces.append(match.group(0))
            previous_decoded = False
        else:
            pieces.append(decoded)
            previous_decoded = True
        last = match.end()
    pieces.append(value[last:])
    return "".join(pieces)


def _charset_name(charset: str) -> str:
    name = charset.strip()
    if "*" in name:
        name = name.split("*", 1)[0].strip()
    return name or "us-ascii"


def _decode_encoded_word(charset: str, encoding: str, text: str) -> str | None:
    encoding = encoding.upper()
    if encoding == "B":
        data = _decode_b(text)
        if data is None:
            return None
    elif encoding == "Q":
        data = _decode_q(text)
    else:
        return None
    try:
        return data.decode(_charset_name(charset), errors="replace")
    except LookupError:
        return None


def _decode_b(text: str) -> bytes | None:
    compact = "".join(ch for ch in text if ch not in " \t")
    if not compact:
        return b""
    pad = (-len(compact)) % 4
    # A remainder of 1 is never valid base64; adding three "=" does not fix it.
    if pad == 3:
        return None
    try:
        return base64.b64decode(compact + ("=" * pad), validate=False)
    except (binascii.Error, ValueError):
        return None


def _decode_q(text: str) -> bytes:
    out = bytearray()
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "_":
            out.append(0x20)
            index += 1
            continue
        if char == "=" and index + 2 < length:
            hexpart = text[index + 1 : index + 3]
            try:
                out.append(int(hexpart, 16))
            except ValueError:
                out.append(ord("="))
                index += 1
                continue
            index += 3
            continue
        code = ord(char)
        if code < 128:
            out.append(code)
        index += 1
    return bytes(out)


class Headers(Mapping[str, str]):
    """Order-preserving, case-insensitive header mapping.

    Iteration yields each field name once, in first-seen order, using the
    original spelling. ``headers[name]`` is the first decoded value.
    ``get_all`` returns every decoded value. ``raw`` / ``raw_all`` return the
    unfolded text before RFC 2047 decoding. Duplicate fields stay distinct in
    ``all_items``.
    """

    def __init__(self, fields: list[tuple[str, str, str]] | None = None) -> None:
        self._fields: list[tuple[str, str, str]] = list(fields or [])
        self._index: dict[str, list[int]] = {}
        for position, (name, _raw, _decoded) in enumerate(self._fields):
            self._index.setdefault(name.lower(), []).append(position)

    def __getitem__(self, name: str) -> str:
        positions = self._index.get(name.lower())
        if not positions:
            raise KeyError(name)
        return self._fields[positions[0]][2]

    def __iter__(self) -> Iterator[str]:
        seen: set[str] = set()
        for name, _raw, _decoded in self._fields:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            yield name

    def __len__(self) -> int:
        return len(self._index)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name.lower() in self._index

    def get_all(self, name: str) -> list[str]:
        positions = self._index.get(name.lower(), [])
        return [self._fields[position][2] for position in positions]

    def raw(self, name: str) -> str:
        values = self.raw_all(name)
        if not values:
            raise KeyError(name)
        return values[0]

    def raw_all(self, name: str) -> list[str]:
        positions = self._index.get(name.lower(), [])
        return [self._fields[position][1] for position in positions]

    def all_items(self) -> list[tuple[str, str]]:
        """Every field in wire order, including duplicates, as decoded values."""
        return [(name, decoded) for name, _raw, decoded in self._fields]

    def raw_items(self) -> list[tuple[str, str]]:
        return [(name, raw) for name, raw, _decoded in self._fields]

    def __repr__(self) -> str:
        body = ", ".join(f"{name}: {decoded!r}" for name, _raw, decoded in self._fields)
        return f"Headers({body})"
