"""message/rfc822 is expanded one level."""

from __future__ import annotations

from mime_parser import parse


def test_rfc822_part_is_parsed_once():
    embedded = (
        b"Subject: Inner\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Inside\r\n"
    )
    message = parse(b"Content-Type: message/rfc822\r\n\r\n" + embedded)

    assert message.content_type == "message/rfc822"
    assert message.body == embedded
    assert len(message.parts) == 1
    assert message.parts[0].headers["Subject"] == "Inner"
    assert message.parts[0].content_type == "text/plain"
    assert message.parts[0].body == b"Inside\r\n"
    assert message.parts[0].parts == []


def test_nested_rfc822_is_not_expanded():
    inner = (
        b"Content-Type: message/rfc822\r\n"
        b"\r\n"
        b"Subject: Deep\r\n"
        b"\r\n"
        b"Deep body\r\n"
    )
    middle = (
        b"Subject: Mid\r\n"
        b"Content-Type: message/rfc822\r\n"
        b"\r\n" + inner
    )
    message = parse(b"Content-Type: message/rfc822\r\n\r\n" + middle)
    child = message.parts[0]

    assert child.headers["Subject"] == "Mid"
    assert child.content_type == "message/rfc822"
    assert child.parts == []
    assert child.body == inner


def test_multipart_inside_an_attached_message_is_parsed():
    attached = (
        b"Subject: Attached\r\n"
        b"Content-Type: multipart/alternative; boundary=alt\r\n"
        b"\r\n"
        b"--alt\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"plain\r\n"
        b"--alt\r\n"
        b"Content-Type: text/html\r\n"
        b"\r\n"
        b"<b>html</b>\r\n"
        b"--alt--\r\n"
    )
    message = parse(b"Content-Type: message/rfc822\r\n\r\n" + attached)
    alternative = message.parts[0]

    assert alternative.headers["Subject"] == "Attached"
    assert alternative.content_type == "multipart/alternative"
    assert [part.body for part in alternative.parts] == [b"plain", b"<b>html</b>"]
