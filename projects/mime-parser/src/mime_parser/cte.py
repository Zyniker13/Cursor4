"""Content-Transfer-Encoding decoders.

7bit, 8bit, and binary are returned unchanged (7bit is not checked for
high bytes). Base64 ignores ASCII whitespace and repairs missing padding.
Quoted-printable is decoded with ``quopri``, which removes soft line breaks.
An unknown encoding leaves the bytes unchanged and reports an error.
Multipart bodies are not passed through this module; RFC 2046 requires their
transfer encoding to be 7bit, 8bit, or binary, and the boundary scan uses the
raw body.
"""

from __future__ import annotations

import base64
import binascii
import quopri

from mime_parser.errors import PartError
from mime_parser.scan import read_token, skip_ws_comments

_PASSTHROUGH = {"7bit", "8bit", "binary"}
_BASE64_ALPHABET = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")


def normalize_cte(value: str | None) -> str:
    if value is None or value.strip() == "":
        return "7bit"
    index = skip_ws_comments(value, 0)
    token, _index = read_token(value, index)
    if not token:
        return "7bit"
    return token.lower()


def decode_transfer(data: bytes, encoding: str) -> tuple[bytes | None, PartError | None]:
    """Return decoded bytes, or ``(None, error)`` when decoding fails.

    On failure the caller keeps the original payload separately if it still
    needs the undecoded bytes.
    """
    if encoding in _PASSTHROUGH:
        return data, None
    if encoding == "base64":
        return _decode_base64(data)
    if encoding == "quoted-printable":
        return _decode_quoted_printable(data)
    return data, PartError(
        "unknown_transfer_encoding",
        f"unsupported Content-Transfer-Encoding {encoding!r}",
    )


def _decode_base64(data: bytes) -> tuple[bytes | None, PartError | None]:
    cleaned = bytes(byte for byte in data if byte not in b" \t\r\n\f\v")
    if not cleaned:
        return b"", None
    if any(byte not in _BASE64_ALPHABET for byte in cleaned):
        return None, PartError(
            "invalid_base64",
            "Content-Transfer-Encoding base64 payload cannot be decoded",
        )
    pad = (-len(cleaned)) % 4
    if pad == 3:
        return None, PartError(
            "invalid_base64",
            "Content-Transfer-Encoding base64 payload cannot be decoded",
        )
    try:
        return base64.b64decode(cleaned + (b"=" * pad), validate=False), None
    except (binascii.Error, ValueError):
        return None, PartError(
            "invalid_base64",
            "Content-Transfer-Encoding base64 payload cannot be decoded",
        )


def _decode_quoted_printable(data: bytes) -> tuple[bytes | None, PartError | None]:
    try:
        return quopri.decodestring(data), None
    except Exception:
        return None, PartError(
            "invalid_quoted_printable",
            "Content-Transfer-Encoding quoted-printable payload cannot be decoded",
        )
