"""Mailbox lists for address headers.

Groups are returned as ``Group`` objects. ``flatten_mailboxes`` drops the
group display name and keeps the mailboxes. Comments are discarded.
Display-name atoms are separated by a single space. Encoded-words are decoded
only when they appear as atoms, not inside a quoted string. An obsolete
source route (``<@host:user@domain>``) is stripped down to the addr-spec.
Addresses are not checked for deliverability.
"""

from __future__ import annotations

from dataclasses import dataclass

from mime_parser.headers import decode_encoded_words
from mime_parser.scan import skip_comment


@dataclass(frozen=True)
class Mailbox:
    """One mailbox. ``display_name`` is ``None`` when the field has only an addr-spec."""

    display_name: str | None
    address: str


@dataclass(frozen=True)
class Group:
    """An RFC 5322 group. Nested groups are flattened into this list."""

    display_name: str
    mailboxes: tuple[Mailbox, ...]


class _Scanner:
    def __init__(self, text: str) -> None:
        self.text = text
        self.length = len(text)
        self.index = 0

    def peek(self) -> str:
        if self.index >= self.length:
            return ""
        return self.text[self.index]

    def skip_cfws(self) -> None:
        while self.index < self.length:
            char = self.text[self.index]
            if char in " \t\r\n":
                self.index += 1
                continue
            if char == "(":
                self.index = skip_comment(self.text, self.index)
                continue
            break

    def read_quoted(self) -> str:
        self.index += 1
        chars: list[str] = []
        while self.index < self.length:
            char = self.text[self.index]
            if char == "\\" and self.index + 1 < self.length:
                chars.append(self.text[self.index + 1])
                self.index += 2
                continue
            if char == '"':
                self.index += 1
                break
            chars.append(char)
            self.index += 1
        return "".join(chars)

    def read_atom(self) -> str:
        specials = set('()<>[]:;@\\,."')
        start = self.index
        while self.index < self.length:
            char = self.text[self.index]
            if char in specials or char.isspace():
                break
            self.index += 1
        return self.text[start : self.index]

    def read_domain_literal(self) -> str:
        start = self.index
        self.index += 1
        while self.index < self.length and self.text[self.index] != "]":
            if self.text[self.index] == "\\" and self.index + 1 < self.length:
                self.index += 2
                continue
            self.index += 1
        if self.index < self.length and self.text[self.index] == "]":
            self.index += 1
        return self.text[start : self.index]


def parse_address_list(value: str) -> list[Mailbox | Group]:
    """Parse an address-list into mailboxes and groups."""
    scanner = _Scanner(value)
    items: list[Mailbox | Group] = []
    while scanner.index < scanner.length:
        start = scanner.index
        scanner.skip_cfws()
        if scanner.index >= scanner.length:
            break
        if scanner.peek() == ",":
            scanner.index += 1
            continue
        if scanner.peek() == ";":
            scanner.index += 1
            continue
        item = _parse_address(scanner)
        if item is not None:
            items.append(item)
        if scanner.index <= start:
            scanner.index = start + 1
    return items


def flatten_mailboxes(items: list[Mailbox | Group]) -> list[Mailbox]:
    """Return every mailbox. Group display names are not copied onto them."""
    mailboxes: list[Mailbox] = []
    for item in items:
        if isinstance(item, Group):
            mailboxes.extend(item.mailboxes)
        else:
            mailboxes.append(item)
    return mailboxes


def _parse_address(scanner: _Scanner) -> Mailbox | Group | None:
    scanner.skip_cfws()
    if scanner.index >= scanner.length or scanner.peek() in ",;":
        return None
    origin = scanner.index
    saw_at = False
    while scanner.index < scanner.length:
        scanner.skip_cfws()
        char = scanner.peek()
        if char in ("", ",", ";"):
            break
        if char == "<":
            phrase_end = scanner.index
            address = _read_angle(scanner)
            name = _clean_phrase(scanner.text[origin:phrase_end])
            return Mailbox(name, address)
        if char == ":" and not saw_at:
            name = _clean_phrase(scanner.text[origin : scanner.index]) or ""
            scanner.index += 1
            return Group(name, tuple(_parse_group_list(scanner)))
        if char == '"':
            scanner.read_quoted()
            continue
        if char == "@":
            saw_at = True
            scanner.index += 1
            continue
        if char == "[":
            scanner.read_domain_literal()
            continue
        if char in ">]":
            scanner.index += 1
            continue
        if not scanner.read_atom():
            scanner.index += 1
    if saw_at:
        address = _clean_addr(scanner.text[origin : scanner.index])
        if address:
            return Mailbox(None, address)
    return None


def _parse_group_list(scanner: _Scanner) -> list[Mailbox]:
    mailboxes: list[Mailbox] = []
    while scanner.index < scanner.length:
        start = scanner.index
        scanner.skip_cfws()
        if scanner.peek() in ("", ";"):
            if scanner.peek() == ";":
                scanner.index += 1
            break
        if scanner.peek() == ",":
            scanner.index += 1
            continue
        item = _parse_address(scanner)
        if isinstance(item, Mailbox):
            mailboxes.append(item)
        elif isinstance(item, Group):
            mailboxes.extend(item.mailboxes)
        if scanner.index <= start:
            scanner.index = start + 1
    return mailboxes


def _read_angle(scanner: _Scanner) -> str:
    scanner.index += 1
    start = scanner.index
    while scanner.index < scanner.length and scanner.peek() != ">":
        char = scanner.peek()
        if char == '"':
            scanner.read_quoted()
            continue
        if char == "(":
            scanner.index = skip_comment(scanner.text, scanner.index)
            continue
        scanner.index += 1
    inner = scanner.text[start : scanner.index]
    if scanner.peek() == ">":
        scanner.index += 1
    return _clean_addr(inner)


def _clean_addr(raw: str) -> str:
    """Drop comments and unquoted whitespace. Strip one obsolete source route."""
    chars: list[str] = []
    index = 0
    length = len(raw)
    in_quotes = False
    while index < length:
        char = raw[index]
        if in_quotes:
            chars.append(char)
            if char == "\\" and index + 1 < length:
                chars.append(raw[index + 1])
                index += 2
                continue
            if char == '"':
                in_quotes = False
            index += 1
            continue
        if char == '"':
            in_quotes = True
            chars.append(char)
            index += 1
            continue
        if char == "(":
            index = skip_comment(raw, index)
            continue
        if char.isspace():
            index += 1
            continue
        chars.append(char)
        index += 1
    text = "".join(chars).strip()
    if text.startswith("@"):
        colon = text.find(":")
        if colon != -1:
            text = text[colon + 1 :]
    return text


def _clean_phrase(raw: str) -> str | None:
    """Build a display name.

    Comments are removed and whitespace between atoms collapses to one space.
    RFC 2047 encoded-words are decoded only in atoms, then adjacent encoded-words
    join. Text that was inside a quoted string is kept literally.
    """
    tokens = _phrase_tokens(raw)
    pieces: list[str] = []
    atoms: list[str] = []

    def flush_atoms() -> None:
        if not atoms:
            return
        decoded = decode_encoded_words(" ".join(atoms)).strip()
        atoms.clear()
        if decoded:
            pieces.append(decoded)

    for kind, text in tokens:
        if kind == "atom":
            atoms.append(text)
        else:
            flush_atoms()
            pieces.append(text)
    flush_atoms()
    display = " ".join(pieces).strip()
    return display or None


def _phrase_tokens(raw: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    index = 0
    length = len(raw)
    while index < length:
        char = raw[index]
        if char.isspace():
            index += 1
            continue
        if char == "(":
            index = skip_comment(raw, index)
            continue
        if char == '"':
            index += 1
            quoted: list[str] = []
            while index < length:
                quoted_char = raw[index]
                if quoted_char == "\\" and index + 1 < length:
                    quoted.append(raw[index + 1])
                    index += 2
                    continue
                if quoted_char == '"':
                    index += 1
                    break
                quoted.append(quoted_char)
                index += 1
            tokens.append(("quoted", "".join(quoted)))
            continue
        start = index
        while index < length and not raw[index].isspace() and raw[index] not in '()"':
            index += 1
        if index > start:
            tokens.append(("atom", raw[start:index]))
    return tokens
