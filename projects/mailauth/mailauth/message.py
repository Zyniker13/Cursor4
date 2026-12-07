"""Minimal RFC 5322 parser for authentication checks.

Messages are normalized to CRLF before parsing so Unix fixtures and
network-normal messages share one canonical form. DKIM simple
canonicalization then uses those exact header bytes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


def normalize_newlines(data: bytes) -> bytes:
    """Convert CR, LF, and CRLF runs into CRLF without doubling."""

    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")


@dataclass
class Header:
    """One header field, including its original folded bytes."""

    name: bytes
    value: bytes
    raw: bytes

    @property
    def name_key(self) -> bytes:
        return self.name.strip(b" \t").lower()

    def unfolded_text(self) -> str:
        """Header value with folding CRLFs removed, decoded as UTF-8."""

        unfolded = self.value.replace(b"\r\n", b"").replace(b"\n", b"").replace(b"\r", b"")
        return unfolded.decode("utf-8", errors="replace")


@dataclass
class ParsedMessage:
    headers: list[Header]
    body: bytes

    def headers_named(self, name: str) -> list[Header]:
        key = name.strip().lower().encode("ascii")
        return [header for header in self.headers if header.name_key == key]


def parse_message(data: bytes | str) -> ParsedMessage:
    """Split an RFC 5322 message into headers and body."""

    if isinstance(data, str):
        raw = data.encode("utf-8")
    else:
        raw = data
    normalized = normalize_newlines(raw)
    separator = normalized.find(b"\r\n\r\n")
    if separator == -1:
        header_block = normalized
        body = b""
        if header_block and not header_block.endswith(b"\r\n"):
            header_block += b"\r\n"
    else:
        # The separator consumes the CRLF that terminated the last header.
        header_block = normalized[: separator + 2]
        body = normalized[separator + 4 :]
    return ParsedMessage(headers=_parse_headers(header_block), body=body)


def _parse_headers(header_block: bytes) -> list[Header]:
    if not header_block:
        return []
    text = header_block[:-2] if header_block.endswith(b"\r\n") else header_block
    if text == b"":
        return []
    lines = text.split(b"\r\n")
    grouped: list[list[bytes]] = []
    for line in lines:
        if line[:1] in (b" ", b"\t") and grouped:
            grouped[-1].append(line)
        else:
            grouped.append([line])
    headers: list[Header] = []
    for chunk in grouped:
        if len(chunk) == 1 and chunk[0] == b"":
            continue
        raw = b"\r\n".join(chunk) + b"\r\n"
        first = chunk[0]
        colon = first.find(b":")
        if colon == -1:
            headers.append(Header(name=first, value=b"", raw=raw))
            continue
        name = first[:colon]
        value = b"\r\n".join([first[colon + 1 :], *chunk[1:]])
        headers.append(Header(name=name, value=value, raw=raw))
    return headers


def _remove_comments(value: str) -> str:
    """Remove RFC 5322 comments that are not inside quoted strings."""

    out: list[str] = []
    depth = 0
    in_quote = False
    index = 0
    while index < len(value):
        char = value[index]
        if in_quote:
            out.append(char)
            if char == "\\" and index + 1 < len(value):
                out.append(value[index + 1])
                index += 2
                continue
            if char == '"':
                in_quote = False
            index += 1
            continue
        if char == '"':
            in_quote = True
            out.append(char)
            index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")" and depth:
            depth -= 1
            index += 1
            continue
        if depth == 0:
            out.append(char)
        index += 1
    return "".join(out)


_BARE_ADDR = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+")


def extract_mailboxes(header_value: str) -> list[str]:
    """Return addr-specs from a From or similar header value.

    Angle addresses win over bare addresses so a quoted display name that
    contains a comma or an ``@`` is not treated as a mailbox. Encoded-words
    (RFC 2047) inside an addr-spec are not decoded.
    """

    text = _remove_comments(header_value)
    angled = [item.strip() for item in re.findall(r"<([^<>]+)>", text) if item.strip()]
    if angled:
        return angled
    unquoted = re.sub(r'"(?:\\.|[^"\\])*"', " ", text)
    return _BARE_ADDR.findall(unquoted)


def mailbox_domain(addr: str) -> str:
    """Return the domain of one addr-spec, lowercased, without a trailing dot."""

    text = addr.strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    if "@" not in text:
        raise ValueError(f"no domain in mailbox {addr!r}")
    domain = text.rsplit("@", 1)[1].strip().rstrip(".").lower()
    if not domain or domain.startswith("[") or " " in domain:
        raise ValueError(f"mailbox domain is not a DNS name: {domain!r}")
    return domain
