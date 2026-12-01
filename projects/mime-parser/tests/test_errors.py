"""Framing failures stay on the part that failed."""

from __future__ import annotations

import pytest

from mime_parser import MimeParseError, parse
from mime_parser.parser import MAX_DEPTH


def test_unframed_input_raises():
    with pytest.raises(MimeParseError) as empty:
        parse(b"")
    assert empty.value.code == "unframed"

    with pytest.raises(MimeParseError):
        parse(b"this is not a message")

    with pytest.raises(MimeParseError):
        parse(b"just some words\r\nwithout a colon\r\n")

    with pytest.raises(TypeError):
        parse("Subject: hi\r\n\r\n")  # type: ignore[arg-type]


def test_missing_boundary_is_a_part_error():
    message = parse(b"Content-Type: multipart/mixed\r\n\r\nhello\r\n")
    assert message.error is not None
    assert message.error.code == "missing_boundary"
    assert message.parts == []
    assert message.body == b"hello\r\n"
    assert message.content_type == "multipart/mixed"


def test_missing_close_delimiter_keeps_parts():
    message = parse(
        b"Content-Type: multipart/mixed; boundary=b\r\n"
        b"\r\n"
        b"--b\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"one\r\n"
        b"--b\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"two"
    )
    assert message.error is not None
    assert message.error.code == "missing_close_delimiter"
    assert [part.body for part in message.parts] == [b"one", b"two"]
    assert message.epilogue is None
    assert message.preamble == b""


def test_invalid_base64_and_unframed_part_do_not_drop_siblings():
    message = parse(
        b"Content-Type: multipart/mixed; boundary=outer\r\n"
        b"\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"kept\r\n"
        b"--outer\r\n"
        b"Content-Type: application/octet-stream\r\n"
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"A\r\n"
        b"--outer\r\n"
        b"this part is not framed at all\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"also kept\r\n"
        b"--outer--\r\n"
    )
    assert message.error is None
    assert message.parts[0].body == b"kept"
    assert message.parts[0].error is None
    assert message.parts[1].error is not None
    assert message.parts[1].error.code == "invalid_base64"
    assert message.parts[1].body is None
    assert message.parts[2].error is not None
    assert message.parts[2].error.code == "unframed"
    assert message.parts[3].body == b"also kept"
    assert message.parts[3].error is None


def test_invalid_content_type_does_not_raise():
    message = parse(b"Content-Type: nope\r\n\r\nxyz\r\n")
    assert message.error is not None
    assert message.error.code == "invalid_content_type"
    assert message.content_type == "application/octet-stream"
    assert message.body == b"xyz\r\n"


def test_unknown_transfer_encoding_keeps_raw_body():
    message = parse(
        b"Content-Transfer-Encoding: x-unknown\r\n"
        b"\r\n"
        b"raw-bytes"
    )
    assert message.error is not None
    assert message.error.code == "unknown_transfer_encoding"
    assert message.body == b"raw-bytes"


def test_depth_limit_is_a_part_error_and_keeps_the_sibling():
    def nest(depth: int) -> bytes:
        if depth == 0:
            return b"Content-Type: text/plain\r\n\r\nx\r\n"
        boundary = f"d{depth}".encode("ascii")
        return (
            b"Content-Type: multipart/mixed; boundary=" + boundary + b"\r\n"
            b"\r\n"
            b"--" + boundary + b"\r\n" + nest(depth - 1) + b"\r\n--" + boundary + b"--\r\n"
        )

    deep = nest(MAX_DEPTH + 8)
    raw = (
        b"Content-Type: multipart/mixed; boundary=outer\r\n"
        b"\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"sibling\r\n"
        b"--outer\r\n" + deep + b"\r\n--outer--\r\n"
    )
    message = parse(raw)
    assert message.error is None
    assert message.parts[0].body == b"sibling"
    assert message.parts[0].error is None
    codes = [part.error.code for part in message.walk() if part.error is not None]
    assert "max_depth" in codes
