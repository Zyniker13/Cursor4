"""Percent-encoding and decoding from the WHATWG URL Standard."""

from __future__ import annotations

# Byte values whose isomorphic code point belongs in each percent-encode set.
# Every set includes the C0 controls and every non-ASCII byte.

def _with_non_ascii(codepoints: set[int]) -> set[int]:
    return set(codepoints) | set(range(0x7F, 0x100))


C0_PERCENT_ENCODE_SET = _with_non_ascii(set(range(0x00, 0x20)))
FRAGMENT_PERCENT_ENCODE_SET = _with_non_ascii(
    set(range(0x00, 0x20)) | {0x20, 0x22, 0x3C, 0x3E, 0x60}
)
QUERY_PERCENT_ENCODE_SET = _with_non_ascii(
    set(range(0x00, 0x20)) | {0x20, 0x22, 0x23, 0x3C, 0x3E}
)
SPECIAL_QUERY_PERCENT_ENCODE_SET = QUERY_PERCENT_ENCODE_SET | {0x27}
PATH_PERCENT_ENCODE_SET = QUERY_PERCENT_ENCODE_SET | {0x3F, 0x5E, 0x60, 0x7B, 0x7D}
USERINFO_PERCENT_ENCODE_SET = PATH_PERCENT_ENCODE_SET | {
    0x2F,
    0x3A,
    0x3B,
    0x3D,
    0x40,
    0x5B,
    0x5C,
    0x5D,
    0x7C,
}

# application/x-www-form-urlencoded: everything except ASCII alphanumeric, "*", "-", ".", "_".
_FORM_KEEP = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789*-._")
FORM_PERCENT_ENCODE_SET = set(range(256)) - _FORM_KEEP


def percent_encode_byte(byte: int) -> str:
    return f"%{byte:02X}"


def percent_decode_bytes(data: bytes) -> bytes:
    """Percent-decode a byte sequence (WHATWG percent-decode)."""
    out = bytearray()
    i = 0
    length = len(data)
    while i < length:
        byte = data[i]
        if (
            byte == 0x25
            and i + 2 < length
            and _is_hex_byte(data[i + 1])
            and _is_hex_byte(data[i + 2])
        ):
            out.append(int(data[i + 1 : i + 3], 16))
            i += 3
        else:
            out.append(byte)
            i += 1
    return bytes(out)


def percent_decode(value: str) -> bytes:
    """String percent-decode: UTF-8 encode, then percent-decode the bytes."""
    return percent_decode_bytes(value.encode("utf-8"))


def utf8_percent_encode(value: str, percent_encode_set: set[int]) -> str:
    """UTF-8 percent-encode a scalar-value string using percent_encode_set."""
    parts: list[str] = []
    for char in value:
        encoded = char.encode("utf-8")
        for byte in encoded:
            if byte in percent_encode_set:
                parts.append(percent_encode_byte(byte))
            else:
                parts.append(chr(byte))
    return "".join(parts)


def percent_encode_after_utf8(value: str, percent_encode_set: set[int], *, space_as_plus: bool = False) -> str:
    """Percent-encode after encoding with UTF-8.

    space_as_plus is true only for the application/x-www-form-urlencoded set.
    """
    parts: list[str] = []
    data = value.encode("utf-8")
    for byte in data:
        if space_as_plus and byte == 0x20:
            parts.append("+")
            continue
        if byte in percent_encode_set:
            parts.append(percent_encode_byte(byte))
        else:
            parts.append(chr(byte))
    return "".join(parts)


def urlencoded_parse(value: str) -> list[tuple[str, str]]:
    """Parse an application/x-www-form-urlencoded string into name/value pairs."""
    sequences = value.encode("utf-8").split(b"&")
    output: list[tuple[str, str]] = []
    for sequence in sequences:
        if sequence == b"":
            continue
        if b"=" in sequence:
            name, val = sequence.split(b"=", 1)
        else:
            name, val = sequence, b""
        name = name.replace(b"+", b" ")
        val = val.replace(b"+", b" ")
        name_text = percent_decode_bytes(name).decode("utf-8", errors="replace")
        value_text = percent_decode_bytes(val).decode("utf-8", errors="replace")
        output.append((name_text, value_text))
    return output


def urlencoded_serialize(pairs: list[tuple[str, str]]) -> str:
    """Serialize name/value pairs as application/x-www-form-urlencoded."""
    parts: list[str] = []
    for name, value in pairs:
        encoded_name = percent_encode_after_utf8(name, FORM_PERCENT_ENCODE_SET, space_as_plus=True)
        encoded_value = percent_encode_after_utf8(value, FORM_PERCENT_ENCODE_SET, space_as_plus=True)
        parts.append(f"{encoded_name}={encoded_value}")
    return "&".join(parts)


def _is_hex_byte(byte: int) -> bool:
    return (
        0x30 <= byte <= 0x39
        or 0x41 <= byte <= 0x46
        or 0x61 <= byte <= 0x66
    )
