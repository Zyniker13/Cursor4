"""Practical ``date``, ``date-time``, and ``email`` checks.

``date`` and ``date-time`` follow RFC 3339 full-date and date-time. Leap
seconds are accepted only when the corresponding UTC time is 23:59:60.
``email`` checks an ASCII RFC 5321 mailbox: a dot-atom or quoted-string local
part, and a domain or IPv4/IPv6 address literal. It does not accept RFC 5322
comments, folding whitespace, or internationalized (IDN) addresses.
"""

from __future__ import annotations

import ipaddress
import re

_DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_DATE_TIME_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]+))?"
    r"(?:[Zz]|([+-])([0-9]{2}):([0-9]{2}))$"
)
_MONTH_DAYS = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_ATEXT = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    "!#$%&'*+-/=?^_`{|}~"
)
_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def is_date(value: str) -> bool:
    match = _DATE_RE.fullmatch(value)
    if match is None:
        return False
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3))
    if not 1 <= month <= 12:
        return False
    limit = 29 if month == 2 and _leap(year) else _MONTH_DAYS[month]
    return 1 <= day <= limit


def is_date_time(value: str) -> bool:
    match = _DATE_TIME_RE.fullmatch(value)
    if match is None:
        return False
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3))
    hour = int(match.group(4))
    minute = int(match.group(5))
    second = int(match.group(6))
    sign = match.group(8)
    off_hour = int(match.group(9)) if match.group(9) is not None else 0
    off_minute = int(match.group(10)) if match.group(10) is not None else 0
    if not is_date(f"{year:04d}-{month:02d}-{day:02d}"):
        return False
    if hour > 23 or minute > 59 or second > 60:
        return False
    if sign is not None and (off_hour > 23 or off_minute > 59):
        return False
    if second < 60:
        return True
    offset = 0
    if sign == "+":
        offset = off_hour * 60 + off_minute
    elif sign == "-":
        offset = -(off_hour * 60 + off_minute)
    utc_minutes = (hour * 60 + minute - offset) % (24 * 60)
    return utc_minutes == 23 * 60 + 59


def _quoted_local(value: str) -> tuple[str, str] | None:
    """Parse a quoted local-part and return ``(local, domain)``."""
    index = 1
    length = len(value)
    while index < length:
        char = value[index]
        if char == "\\":
            if index + 1 >= length:
                return None
            escaped = value[index + 1]
            if not 32 <= ord(escaped) <= 126:
                return None
            index += 2
            continue
        if char == '"':
            if index + 1 >= length or value[index + 1] != "@":
                return None
            local = value[: index + 1]
            if len(local) > 64:
                return None
            return local, value[index + 2 :]
        code = ord(char)
        if code == 32 or code == 33 or 35 <= code <= 91 or 93 <= code <= 126:
            index += 1
            continue
        return None
    return None


def _dot_atom(local: str) -> bool:
    if not local or len(local) > 64:
        return False
    parts = local.split(".")
    if any(part == "" for part in parts):
        return False
    return all(part and all(char in _ATEXT for char in part) for part in parts)


def _ipv4(text: str) -> bool:
    pieces = text.split(".")
    if len(pieces) != 4:
        return False
    for piece in pieces:
        if not piece.isdigit() or not 1 <= len(piece) <= 3:
            return False
        if int(piece) > 255:
            return False
    return True


def _address_literal(inner: str) -> bool:
    if inner.lower().startswith("ipv6:"):
        try:
            ipaddress.IPv6Address(inner[5:])
        except ValueError:
            return False
        return True
    return _ipv4(inner)


def _domain(domain: str) -> bool:
    if not domain or len(domain) > 255 or not domain.isascii():
        return False
    if domain.startswith("["):
        if not domain.endswith("]") or len(domain) < 2:
            return False
        return _address_literal(domain[1:-1])
    labels = domain.split(".")
    if any(label == "" for label in labels):
        return False
    return all(_LABEL_RE.fullmatch(label) is not None for label in labels)


def is_email(value: str) -> bool:
    if not isinstance(value, str) or not value.isascii() or not value:
        return False
    if value.startswith('"'):
        parsed = _quoted_local(value)
        if parsed is None:
            return False
        _local, domain = parsed
        return _domain(domain)
    if value.count("@") != 1:
        return False
    local, domain = value.split("@", 1)
    return _dot_atom(local) and _domain(domain)


def format_matches(name: str, value: str) -> bool | None:
    """Return True/False for a known format, or None if ``name`` is unknown."""
    if name == "date":
        return is_date(value)
    if name == "date-time":
        return is_date_time(value)
    if name == "email":
        return is_email(value)
    return None
