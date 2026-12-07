"""Content-Type, Content-Disposition, and RFC 2231 parameters."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mime_parser.errors import PartError
from mime_parser.scan import read_quoted, read_token, skip_ws_comments

# filename*0* / filename* / filename*1 / filename
_SECTION = re.compile(r"^(?P<name>[^*]+)(?:\*(?P<section>\d+))?(?P<ext>\*)?$")


@dataclass(frozen=True)
class MediaType:
    """A media type and its assembled parameters. Type and subtype are lowercase."""

    type: str
    subtype: str
    params: dict[str, str]

    @property
    def value(self) -> str:
        if self.subtype:
            return f"{self.type}/{self.subtype}"
        return self.type


def parse_media_type(value: str | None) -> tuple[MediaType, PartError | None]:
    """Parse a Content-Type value.

    A missing value is ``text/plain`` with no parameters (charset is applied
    later for text types). A present but unusable value becomes
    ``application/octet-stream`` and a ``PartError``.
    """
    if value is None or value.strip() == "":
        return MediaType("text", "plain", {}), None
    index = skip_ws_comments(value, 0)
    type_token, index = read_token(value, index)
    index = skip_ws_comments(value, index)
    if index >= len(value) or value[index] != "/" or not type_token:
        return (
            MediaType("application", "octet-stream", {}),
            PartError("invalid_content_type", "Content-Type is missing a subtype"),
        )
    index += 1
    index = skip_ws_comments(value, index)
    subtype, index = read_token(value, index)
    if not subtype:
        return (
            MediaType("application", "octet-stream", {}),
            PartError("invalid_content_type", "Content-Type subtype is empty"),
        )
    params, error = _parse_parameters(value, index)
    return MediaType(type_token.lower(), subtype.lower(), params), error


def parse_disposition(
    value: str | None,
) -> tuple[str | None, dict[str, str], PartError | None]:
    """Parse Content-Disposition. The disposition token is lowercase."""
    if value is None or value.strip() == "":
        return None, {}, None
    index = skip_ws_comments(value, 0)
    token, index = read_token(value, index)
    if not token:
        return None, {}, PartError(
            "malformed_header",
            "Content-Disposition is missing a disposition type",
        )
    params, error = _parse_parameters(value, index)
    return token.lower(), params, error


def _parse_parameters(value: str, index: int) -> tuple[dict[str, str], PartError | None]:
    pairs: list[tuple[str, str]] = []
    error: PartError | None = None
    length = len(value)
    while True:
        index = skip_ws_comments(value, index)
        if index >= length:
            break
        if value[index] != ";":
            error = error or PartError(
                "malformed_header",
                "unexpected trailing content in header parameters",
            )
            break
        index += 1
        index = skip_ws_comments(value, index)
        if index >= length:
            break
        attribute, index = read_token(value, index)
        if not attribute:
            error = error or PartError("malformed_header", "parameter is missing a name")
            break
        index = skip_ws_comments(value, index)
        if index < length and value[index] == "=":
            index += 1
            index = skip_ws_comments(value, index)
            if index < length and value[index] == '"':
                param_value, index = read_quoted(value, index)
            else:
                param_value, index = read_token(value, index)
        else:
            param_value = ""
        pairs.append((attribute, param_value))
    return assemble_parameters(pairs), error


def assemble_parameters(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """Merge ordinary parameters with RFC 2231 continuations.

    Extended parameters (``name*``) and numbered sections override a plain
    parameter of the same name. Section numbers are sorted; a gap is still
    concatenated in numeric order. The charset and language prefix is read
    only from section 0 of an extended value. Later extended sections are
    percent-encoded octets. Non-extended sections are literal text.
    A blank charset falls back to US-ASCII. An unknown charset falls back to
    Latin-1 so the octets are not dropped.
    """
    plain: dict[str, str] = {}
    sections: dict[str, list[tuple[int | None, bool, str]]] = {}
    order: list[str] = []
    seen: set[str] = set()

    def remember(name: str) -> None:
        if name not in seen:
            seen.add(name)
            order.append(name)

    for attribute, param_value in pairs:
        match = _SECTION.match(attribute)
        if match is None:
            key = attribute.lower()
            remember(key)
            plain[key] = param_value
            continue
        name = match.group("name").lower()
        remember(name)
        section_text = match.group("section")
        extended = match.group("ext") is not None
        section = int(section_text) if section_text is not None else None
        if section is None and not extended:
            plain[name] = param_value
        else:
            sections.setdefault(name, []).append((section, extended, param_value))

    assembled: dict[str, str] = {}
    for name in order:
        if name in sections:
            assembled[name] = _combine_sections(sections[name])
        else:
            assembled[name] = plain[name]
    return assembled


def _combine_sections(pieces: list[tuple[int | None, bool, str]]) -> str:
    if len(pieces) == 1 and pieces[0][0] is None:
        _section, extended, param_value = pieces[0]
        if extended:
            return _decode_extended_value(param_value)
        return param_value

    numbered = [
        (0 if section is None else section, extended, param_value)
        for section, extended, param_value in pieces
    ]
    numbered.sort(key=lambda item: item[0])
    if not any(extended for _section, extended, _value in numbered):
        return "".join(param_value for _section, _extended, param_value in numbered)

    charset = "us-ascii"
    chunks: list[tuple[str, bytes | str]] = []
    for index, (section, extended, param_value) in enumerate(numbered):
        if not extended:
            chunks.append(("text", param_value))
            continue
        if index == 0 and section == 0:
            charset, _language, rest = _split_extended_prefix(param_value)
            chunks.append(("bytes", _percent_decode(rest)))
        else:
            chunks.append(("bytes", _percent_decode(param_value)))
    return _merge_chunks(charset, chunks)


def _decode_extended_value(value: str) -> str:
    charset, _language, rest = _split_extended_prefix(value)
    return _decode_charset(_percent_decode(rest), charset)


def _split_extended_prefix(value: str) -> tuple[str, str, str]:
    parts = value.split("'", 2)
    if len(parts) < 3:
        return "us-ascii", "", value
    charset, language, rest = parts
    return charset or "us-ascii", language, rest


def _merge_chunks(charset: str, chunks: list[tuple[str, bytes | str]]) -> str:
    pieces: list[str] = []
    buffer = bytearray()

    def flush() -> None:
        if buffer:
            pieces.append(_decode_charset(bytes(buffer), charset))
            buffer.clear()

    for kind, data in chunks:
        if kind == "bytes":
            buffer.extend(data)  # type: ignore[arg-type]
        else:
            flush()
            pieces.append(str(data))
    flush()
    return "".join(pieces)


def _percent_decode(value: str) -> bytes:
    out = bytearray()
    index = 0
    length = len(value)
    while index < length:
        if value[index] == "%" and index + 2 < length:
            hexpart = value[index + 1 : index + 3]
            try:
                out.append(int(hexpart, 16))
            except ValueError:
                pass
            else:
                index += 3
                continue
        code = ord(value[index])
        if code > 255:
            out.extend(value[index].encode("utf-8"))
        else:
            out.append(code)
        index += 1
    return bytes(out)


def _decode_charset(data: bytes, charset: str) -> str:
    name = charset.strip() or "us-ascii"
    try:
        return data.decode(name, errors="replace")
    except LookupError:
        return data.decode("latin-1")
