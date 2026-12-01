"""Host, IPv4, IPv6, and domain parsing from the WHATWG URL Standard.

IDNA uses Unicode ToASCII (UTS #46) via the ``idna`` package's mapping table,
with punycode applied here. This is not a wrapper around another URL parser.
"""

from __future__ import annotations

import unicodedata

import idna
from idna.core import check_bidi as idna_check_bidi
from idna.core import valid_contextj

from whatwg_url.percent import (
    C0_PERCENT_ENCODE_SET,
    percent_decode,
    utf8_percent_encode,
)

_FORBIDDEN_HOST_CODE_POINTS = {
    0x00,
    0x09,
    0x0A,
    0x0D,
    0x20,
    0x23,
    0x2F,
    0x3A,
    0x3C,
    0x3E,
    0x3F,
    0x40,
    0x5B,
    0x5C,
    0x5D,
    0x5E,
    0x7C,
}
_FORBIDDEN_DOMAIN_CODE_POINTS = _FORBIDDEN_HOST_CODE_POINTS | set(range(0x00, 0x20)) | {0x25, 0x7F}

_HEX = "0123456789abcdefABCDEF"
_BIDI_RTL = {"R", "AL", "AN"}


class IPv4Address:
    """A 32-bit IPv4 address."""

    __slots__ = ("value",)

    def __init__(self, value: int) -> None:
        self.value = value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, IPv4Address) and self.value == other.value

    def __repr__(self) -> str:
        return f"IPv4Address({serialize_ipv4(self.value)})"


class IPv6Address:
    """An IPv6 address as eight 16-bit pieces."""

    __slots__ = ("pieces",)

    def __init__(self, pieces: tuple[int, ...]) -> None:
        self.pieces = pieces

    def __eq__(self, other: object) -> bool:
        return isinstance(other, IPv6Address) and self.pieces == other.pieces

    def __repr__(self) -> str:
        return f"IPv6Address({serialize_ipv6(self.pieces)})"


Host = str | IPv4Address | IPv6Address


def _is_forbidden_host_code_point(char: str) -> bool:
    return ord(char) in _FORBIDDEN_HOST_CODE_POINTS


def _is_forbidden_domain_code_point(char: str) -> bool:
    return ord(char) in _FORBIDDEN_DOMAIN_CODE_POINTS


def _is_combining_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def _label_status_ok(label: str, *, use_std3: bool) -> bool:
    """True when every code point is valid or deviation under UTS #46.

    Re-applying the mapping is the check suggested by UTS #46: mapped and
    ignored characters change the string, and disallowed characters error.
    """
    if label == "":
        return True
    try:
        remapped = idna.uts46_remap(label, std3_rules=use_std3, transitional=False)
    except idna.IDNAError:
        return False
    return remapped == label


def _joiners_ok(label: str) -> bool:
    for index, char in enumerate(label):
        if ord(char) not in (0x200C, 0x200D):
            continue
        try:
            if not valid_contextj(label, index):
                return False
        except (ValueError, idna.IDNAError):
            return False
    return True


def _is_bidi_domain(labels: list[str]) -> bool:
    for label in labels:
        for char in label:
            if unicodedata.bidirectional(char) in _BIDI_RTL:
                return True
    return False


def _validate_label(
    label: str,
    *,
    check_hyphens: bool,
    use_std3: bool,
    bidi_domain: bool,
) -> bool:
    if label == "":
        return True
    if "." in label:
        return False
    if check_hyphens:
        if len(label) >= 4 and label[2:4] == "--":
            return False
        if label.startswith("-") or label.endswith("-"):
            return False
    elif label.startswith("xn--"):
        return False
    if _is_combining_mark(label[0]):
        return False
    if not _label_status_ok(label, use_std3=use_std3):
        return False
    if not _joiners_ok(label):
        return False
    if bidi_domain:
        try:
            idna_check_bidi(label, check_ltr=True)
        except idna.IDNAError:
            return False
    return True


def _decode_punycode_label(label: str) -> str | None:
    """Decode an xn-- label. None means the UTS #46 convert step recorded an error."""
    if not label.isascii():
        return None
    rest = label[4:]
    if rest == "":
        return None
    try:
        decoded = rest.encode("ascii").decode("punycode")
    except UnicodeError:
        return None
    if decoded == "" or decoded.isascii():
        return None
    try:
        canonical = decoded.encode("punycode")
    except UnicodeError:
        return None
    if canonical != rest.encode("ascii"):
        return None
    return decoded


def _to_punycode_label(label: str) -> str | None:
    if label.isascii():
        return label
    try:
        encoded = label.encode("punycode").decode("ascii")
    except UnicodeError:
        return None
    return "xn--" + encoded


def to_ascii(
    domain: str,
    *,
    check_hyphens: bool,
    use_std3: bool,
    verify_dns_length: bool,
) -> str | None:
    """Unicode ToASCII with the flags the URL Standard passes through."""
    try:
        mapped = idna.uts46_remap(domain, std3_rules=use_std3, transitional=False)
    except idna.IDNAError:
        return None

    unicode_labels: list[str] = []
    for label in mapped.split("."):
        if label.startswith("xn--"):
            decoded = _decode_punycode_label(label)
            if decoded is None:
                return None
            unicode_labels.append(decoded)
        else:
            unicode_labels.append(label)

    bidi = _is_bidi_domain(unicode_labels)
    for label in unicode_labels:
        if not _validate_label(
            label,
            check_hyphens=check_hyphens,
            use_std3=use_std3,
            bidi_domain=bidi,
        ):
            return None

    ascii_labels: list[str] = []
    for label in unicode_labels:
        encoded = _to_punycode_label(label)
        if encoded is None:
            return None
        ascii_labels.append(encoded)

    if verify_dns_length and not _verify_dns_length(ascii_labels):
        return None
    return ".".join(ascii_labels)


def _verify_dns_length(labels: list[str]) -> bool:
    # The empty root label (trailing dot) is forbidden when VerifyDnsLength is set.
    if not labels or labels[-1] == "":
        return False
    domain = ".".join(labels)
    if not 1 <= len(domain) <= 253:
        return False
    return all(1 <= len(label) <= 63 for label in labels)


def domain_to_ascii(domain: str, be_strict: bool = False) -> str | None:
    """WHATWG domain parser. Returns an ASCII domain or None on failure.

    Host parsing calls this with be_strict false. ASCII inputs are lowercased
    even when strict ToASCII would fail; that is required for web compatibility.
    """
    if be_strict:
        result = to_ascii(domain, check_hyphens=True, use_std3=True, verify_dns_length=True)
    elif domain.isascii():
        result = domain.lower()
    else:
        result = to_ascii(
            domain,
            check_hyphens=False,
            use_std3=False,
            verify_dns_length=False,
        )
    if result is None or result == "":
        return None
    if any(_is_forbidden_domain_code_point(char) for char in result):
        return None
    return result


def parse_ipv4_number(text: str) -> tuple[int, bool] | None:
    """Return (value, validation_error) or None on failure."""
    if text == "":
        return None
    validation_error = False
    radix = 10
    if len(text) >= 2 and text[0] == "0" and text[1] in "xX":
        validation_error = True
        text = text[2:]
        radix = 16
    elif len(text) >= 2 and text[0] == "0":
        validation_error = True
        text = text[1:]
        radix = 8
    if text == "":
        return (0, True)
    allowed = "0123456789abcdef"[:radix]
    for char in text:
        if char.lower() not in allowed:
            return None
    return (int(text, radix), validation_error)


def ends_in_a_number(text: str) -> bool:
    parts = text.split(".")
    if parts and parts[-1] == "":
        parts.pop()
    if not parts:
        return False
    last = parts[-1]
    if last != "" and last.isascii() and last.isdigit():
        return True
    return parse_ipv4_number(last) is not None


def parse_ipv4(text: str) -> IPv4Address | None:
    parts = text.split(".")
    if parts and parts[-1] == "":
        if len(parts) > 1:
            parts.pop()
    if len(parts) > 4:
        return None
    numbers: list[int] = []
    for part in parts:
        parsed = parse_ipv4_number(part)
        if parsed is None:
            return None
        numbers.append(parsed[0])
    if any(number > 255 for number in numbers[:-1]):
        return None
    if numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    ipv4 = numbers.pop()
    for counter, number in enumerate(numbers):
        ipv4 += number * (256 ** (3 - counter))
    return IPv4Address(ipv4)


def parse_ipv6(text: str) -> IPv6Address | None:
    address = [0] * 8
    piece_index = 0
    compress: int | None = None
    pointer = 0
    size = len(text)

    def at(index: int) -> str | None:
        if 0 <= index < size:
            return text[index]
        return None

    if at(pointer) == ":":
        if at(pointer + 1) != ":":
            return None
        pointer += 2
        piece_index += 1
        compress = piece_index

    while True:
        char = at(pointer)
        if char is None:
            break
        if piece_index == 8:
            return None
        if char == ":":
            if compress is not None:
                return None
            pointer += 1
            piece_index += 1
            compress = piece_index
            continue

        value = 0
        length = 0
        while length < 4 and (current := at(pointer)) is not None and current in _HEX:
            value = value * 0x10 + int(current, 16)
            pointer += 1
            length += 1

        char = at(pointer)
        if char == ".":
            if length == 0:
                return None
            pointer -= length
            if piece_index > 6:
                return None
            numbers_seen = 0
            while at(pointer) is not None:
                ipv4_piece: int | None = None
                if numbers_seen > 0:
                    if at(pointer) == "." and numbers_seen < 4:
                        pointer += 1
                    else:
                        return None
                if not (lambda c: c is not None and "0" <= c <= "9")(at(pointer)):
                    return None
                while (digit := at(pointer)) is not None and "0" <= digit <= "9":
                    number = ord(digit) - 48
                    if ipv4_piece is None:
                        ipv4_piece = number
                    elif ipv4_piece == 0:
                        return None
                    else:
                        ipv4_piece = ipv4_piece * 10 + number
                    if ipv4_piece > 255:
                        return None
                    pointer += 1
                assert ipv4_piece is not None
                address[piece_index] = address[piece_index] * 0x100 + ipv4_piece
                numbers_seen += 1
                if numbers_seen in (2, 4):
                    piece_index += 1
            if numbers_seen != 4:
                return None
            break

        if char == ":":
            pointer += 1
            if at(pointer) is None:
                return None
        elif char is not None:
            return None

        address[piece_index] = value
        piece_index += 1

    if compress is not None:
        swaps = piece_index - compress
        piece_index = 7
        while piece_index != 0 and swaps > 0:
            other = compress + swaps - 1
            address[piece_index], address[other] = address[other], address[piece_index]
            piece_index -= 1
            swaps -= 1
    elif piece_index != 8:
        return None
    return IPv6Address(tuple(address))


def parse_opaque_host(text: str) -> str | None:
    if any(_is_forbidden_host_code_point(char) for char in text):
        return None
    return utf8_percent_encode(text, C0_PERCENT_ENCODE_SET)


def parse_host(text: str, *, is_opaque: bool) -> Host | None:
    """Host parser. None means failure.

    An empty string return value is the empty host, which is success.
    """
    if text.startswith("["):
        if not text.endswith("]"):
            return None
        return parse_ipv6(text[1:-1])
    if is_opaque:
        return parse_opaque_host(text)
    if text == "":
        return None
    decoded = percent_decode(text).decode("utf-8", errors="replace")
    ascii_domain = domain_to_ascii(decoded, be_strict=False)
    if ascii_domain is None:
        return None
    if ends_in_a_number(ascii_domain):
        return parse_ipv4(ascii_domain)
    return ascii_domain


def serialize_ipv4(address: int) -> str:
    output: list[str] = []
    value = address
    for index in range(1, 5):
        output.append(str(value % 256))
        if index != 4:
            output.append(".")
        value //= 256
    output.reverse()
    return "".join(output)


def find_ipv6_compress_piece(pieces: tuple[int, ...] | list[int]) -> int | None:
    longest_index: int | None = None
    longest_size = 1
    found_index: int | None = None
    found_size = 0
    for index, piece in enumerate(pieces):
        if piece != 0:
            if found_size > longest_size:
                longest_index = found_index
                longest_size = found_size
            found_index = None
            found_size = 0
        else:
            if found_index is None:
                found_index = index
            found_size += 1
    if found_size > longest_size:
        return found_index
    return longest_index


def serialize_ipv6(pieces: tuple[int, ...] | list[int]) -> str:
    compress = find_ipv6_compress_piece(pieces)
    output: list[str] = []
    ignore0 = False
    for index, piece in enumerate(pieces):
        if ignore0 and piece == 0:
            continue
        if ignore0:
            ignore0 = False
        if compress == index:
            output.append("::" if index == 0 else ":")
            ignore0 = True
            continue
        output.append(format(piece, "x"))
        if index != 7:
            output.append(":")
    return "".join(output)


def serialize_host(host: Host | None) -> str:
    if host is None:
        return ""
    if isinstance(host, IPv4Address):
        return serialize_ipv4(host.value)
    if isinstance(host, IPv6Address):
        return "[" + serialize_ipv6(host.pieces) + "]"
    return host
