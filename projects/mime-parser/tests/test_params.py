"""Content-Type / Content-Disposition parameters, including RFC 2231."""

from __future__ import annotations

from mime_parser import parse


def test_quoted_parameter_and_escaped_quote():
    message = parse(
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"Content-Disposition: attachment; filename=\"a;b.txt\"; "
        b"voice=\"a\\\"b\"\r\n"
        b"\r\n"
        b"x"
    )
    assert message.filename == "a;b.txt"
    assert message.disposition_params["voice"] == 'a"b'
    assert message.disposition == "attachment"


def test_rfc2231_extended_parameter_and_continuations():
    message = parse(
        b"Content-Type: application/x-stuff; "
        b"title*0*=us-ascii'en'This%20is%20even%20more%20; "
        b"title*1*=%2A%2A%2Afun%2A%2A%2A%20; "
        b"title*2=\"isn't it!\"\r\n"
        b"Content-Disposition: attachment; filename=\"plain.txt\"; "
        b"filename*=utf-8''Na%C3%AFve.txt\r\n"
        b"\r\n"
    )
    assert message.content_type == "application/x-stuff"
    assert message.content_type_params["title"] == "This is even more ***fun*** isn't it!"
    assert "title*0" not in message.content_type_params
    assert message.filename == "Na\u00efve.txt"


def test_rfc2231_split_filename_and_plain_continuations():
    message = parse(
        b"Content-Type: message/external-body; access-type=URL;\r\n"
        b" URL*0=\"ftp://\";\r\n"
        b" URL*1=\"cs.utk.edu/pub/moore/bulk-mailer/bulk-mailer.tar\"\r\n"
        b"Content-Disposition: attachment;\r\n"
        b" filename*0=\"hello \";\r\n"
        b" filename*1=\"world.txt\"\r\n"
        b"\r\n"
    )
    assert (
        message.content_type_params["url"]
        == "ftp://cs.utk.edu/pub/moore/bulk-mailer/bulk-mailer.tar"
    )
    assert message.filename == "hello world.txt"


def test_rfc2231_encoded_continuation_and_iso8859_octet():
    message = parse(
        b"Content-Disposition: attachment;\r\n"
        b" filename*0*=utf-8''hello%20;\r\n"
        b" filename*1*=world.txt\r\n"
        b"Content-Type: application/octet-stream; name*=iso-8859-1''caf%E9.txt\r\n"
        b"\r\n"
    )
    assert message.filename == "hello world.txt"
    assert message.content_type_params["name"] == "caf\u00e9.txt"


def test_folded_quoted_boundary_with_a_space():
    message = parse(
        b"Content-Type: multipart/mixed;\r\n"
        b" boundary=\"bound 1\"\r\n"
        b"\r\n"
        b"--bound 1\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"spaced\r\n"
        b"--bound 1--\r\n"
    )
    assert message.error is None
    assert message.parts[0].body == b"spaced"
    assert message.epilogue == b""


def test_content_type_name_is_the_filename_fallback():
    message = parse(
        b"Content-Type: application/octet-stream; name=\"note.txt\"\r\n"
        b"\r\n"
        b"abc"
    )
    assert message.filename == "note.txt"
    assert message.disposition is None
