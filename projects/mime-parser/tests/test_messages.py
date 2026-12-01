"""Hand-written messages and the structures parse() must produce."""

from __future__ import annotations

import pytest

from mime_parser import Mailbox, parse

def test_simple_text_plain():
    raw = (
        b"From: alice@example.com\r\n"
        b"To: bob@example.com\r\n"
        b"Subject: Hi\r\n"
        b"MIME-Version: 1.0\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Hello, Bob.\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.content_type == "text/plain"
    assert message.charset == "utf-8"
    assert message.body == b"Hello, Bob.\r\n"
    assert message.parts == []
    assert message.preamble is None
    assert message.epilogue is None
    assert list(message.headers) == [
        "From",
        "To",
        "Subject",
        "MIME-Version",
        "Content-Type",
    ]
    assert message.headers["from"] == "alice@example.com"
    assert message.headers["TO"] == "bob@example.com"
    assert message.headers["Subject"] == "Hi"
    assert message.headers["MIME-Version"] == "1.0"
    assert message.mailboxes("From") == [Mailbox(None, "alice@example.com")]


def test_folded_header_and_encoded_word():
    raw = (
        b"From: =?UTF-8?B?Sm9zw6k=?=\r\n"
        b" <jose@example.com>\r\n"
        b"Subject: =?UTF-8?Q?Hello?=\r\n"
        b" =?UTF-8?Q?_World?= =?UTF-8?Q?!?=\r\n"
        b"X-Folded: hello\r\n"
        b" world\r\n"
        b"X-Tab: hello\r\n"
        b"\tworld\r\n"
        b"X-Note: =?iso-8859-1?Q?Caf=E9?= =?iso-8859-1?Q?_au_lait?=\r\n"
        b"X-Phrase: Say =?utf-8?Q?hello?= there\r\n"
        b"X-Lang: =?US-ASCII*EN?Q?Keith_Moore?=\r\n"
        b"X-Pad: =?utf-8?B?YQ==?=\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Hi\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.headers["Subject"] == "Hello World!"
    assert message.headers.raw("Subject") == (
        "=?UTF-8?Q?Hello?= =?UTF-8?Q?_World?= =?UTF-8?Q?!?="
    )
    assert message.headers["X-Folded"] == "hello world"
    assert message.headers["X-Tab"] == "hello\tworld"
    assert message.headers["X-Note"] == "Caf\u00e9 au lait"
    assert message.headers["X-Phrase"] == "Say hello there"
    assert message.headers["X-Lang"] == "Keith Moore"
    assert message.headers["X-Pad"] == "a"
    assert message.headers["From"] == "Jos\u00e9 <jose@example.com>"
    assert message.mailboxes("From") == [Mailbox("Jos\u00e9", "jose@example.com")]
    assert message.body == b"Hi\r\n"


def test_address_list_with_two_mailboxes():
    raw = (
        b"From: Alice Agent <alice@example.com>\r\n"
        b"To: Alice Smith <alice@example.com>, Bob <bob@example.org>\r\n"
        b'Cc: "Carol Jones" <carol@example.com>, dave@example.net\r\n'
        b"Subject: Addresses\r\n"
        b"Content-Type: text/plain; charset=us-ascii\r\n"
        b"\r\n"
        b"Hi\r\n"
    )
    message = parse(raw)

    assert message.mailboxes("To") == [
        Mailbox("Alice Smith", "alice@example.com"),
        Mailbox("Bob", "bob@example.org"),
    ]
    assert message.mailboxes("Cc") == [
        Mailbox("Carol Jones", "carol@example.com"),
        Mailbox(None, "dave@example.net"),
    ]
    assert message.mailboxes("From") == [
        Mailbox("Alice Agent", "alice@example.com"),
    ]
    assert message.body == b"Hi\r\n"


def test_quoted_printable_soft_line_breaks():
    raw = (
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"Content-Transfer-Encoding: Quoted-Printable\r\n"
        b"\r\n"
        b"Caf=C3=A9 is a word that we wrap=\r\n"
        b" across a line.\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.transfer_encoding == "quoted-printable"
    assert message.charset == "utf-8"
    assert message.body == "Caf\u00e9 is a word that we wrap across a line.\r\n".encode("utf-8")


def test_base64_body():
    raw = (
        b"Content-Type: text/plain; charset=us-ascii\r\n"
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"SGVs\r\n"
        b"bG8sIHdv\r\n"
        b"cmxkIQ==\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.body == b"Hello, world!"
    assert message.charset == "us-ascii"


@pytest.mark.parametrize("encoding", ["7bit", "8bit", "binary"])
def test_identity_transfer_encodings_keep_bytes(encoding: str):
    payload = "h\u00e9llo".encode("utf-8")
    raw = (
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"Content-Transfer-Encoding: " + encoding.encode("ascii") + b"\r\n"
        b"\r\n" + payload
    )
    message = parse(raw)
    assert message.error is None
    assert message.body == payload
    assert message.transfer_encoding == encoding


def test_multipart_mixed_text_and_attachment():
    # The CRLF that introduces a boundary line is part of the delimiter, so
    # "Hello text" has no trailing CRLF. Preamble and epilogue are kept.
    raw = (
        b"From: alice@example.com\r\n"
        b"To: bob@example.com\r\n"
        b"Subject: Files\r\n"
        b"MIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="bound123"\r\n'
        b"\r\n"
        b"Preamble text\r\n"
        b"--bound123\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Hello text\r\n"
        b"--bound123\r\n"
        b"Content-Type: application/octet-stream\r\n"
        b'Content-Disposition: attachment; filename="note.txt"\r\n'
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"aGVsbG8=\r\n"
        b"--bound123--\r\n"
        b"epilogue\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.content_type == "multipart/mixed"
    assert message.body is None
    assert message.preamble == b"Preamble text"
    assert message.epilogue == b"epilogue\r\n"
    assert message.content_type_params["boundary"] == "bound123"
    assert len(message.parts) == 2

    text, attachment = message.parts
    assert text.content_type == "text/plain"
    assert text.charset == "utf-8"
    assert text.body == b"Hello text"
    assert text.error is None

    assert attachment.content_type == "application/octet-stream"
    assert attachment.charset is None
    assert attachment.disposition == "attachment"
    assert attachment.filename == "note.txt"
    assert attachment.body == b"hello"
    assert attachment.error is None


def test_multipart_alternative_nested_inside_mixed():
    raw = (
        b"MIME-Version: 1.0\r\n"
        b"From: Alice <alice@example.com>\r\n"
        b"To: Bob <bob@example.com>\r\n"
        b"Subject: Nested\r\n"
        b"Content-Type: multipart/mixed; boundary=outer\r\n"
        b"\r\n"
        b"--outer\r\n"
        b"Content-Type: multipart/alternative; boundary=inner\r\n"
        b"\r\n"
        b"--inner\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Plain text\r\n"
        b"--inner\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"\r\n"
        b"<p>Html</p>\r\n"
        b"--inner--\r\n"
        b"--outer\r\n"
        b"Content-Type: application/octet-stream\r\n"
        b'Content-Disposition: attachment; filename="note.txt"\r\n'
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"bm90ZQ==\r\n"
        b"--outer--\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert message.content_type == "multipart/mixed"
    assert message.preamble == b""
    assert message.epilogue == b""
    assert len(message.parts) == 2

    alternative = message.parts[0]
    assert alternative.content_type == "multipart/alternative"
    assert alternative.error is None
    assert alternative.body is None
    assert len(alternative.parts) == 2
    assert alternative.parts[0].content_type == "text/plain"
    assert alternative.parts[0].body == b"Plain text"
    assert alternative.parts[1].content_type == "text/html"
    assert alternative.parts[1].body == b"<p>Html</p>"

    attachment = message.parts[1]
    assert attachment.filename == "note.txt"
    assert attachment.body == b"note"
    assert attachment.error is None


def test_bad_inner_boundary_keeps_sibling_parts():
    raw = (
        b"From: a@example.com\r\n"
        b"To: b@example.com\r\n"
        b"Subject: broken inner\r\n"
        b"Content-Type: multipart/mixed; boundary=outer\r\n"
        b"\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Good sibling\r\n"
        b"--outer\r\n"
        b"Content-Type: multipart/alternative; boundary=missing-bound\r\n"
        b"\r\n"
        b"This part has no delimiter lines at all.\r\n"
        b"--outer\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Other sibling\r\n"
        b"--outer--\r\n"
    )
    message = parse(raw)

    assert message.error is None
    assert len(message.parts) == 3
    assert message.parts[0].error is None
    assert message.parts[0].body == b"Good sibling"
    assert message.parts[1].content_type == "multipart/alternative"
    assert message.parts[1].parts == []
    assert message.parts[1].error is not None
    assert message.parts[1].error.code == "boundary_not_found"
    assert message.parts[1].body == b"This part has no delimiter lines at all."
    assert message.parts[2].error is None
    assert message.parts[2].body == b"Other sibling"


def test_multipart_related_and_boundary_not_in_the_middle_of_a_line():
    raw = (
        b'Content-Type: multipart/related; boundary=rel; type="text/html"\r\n'
        b"\r\n"
        b"--rel\r\n"
        b"Content-Type: text/html; charset=utf-8\r\n"
        b"\r\n"
        b"see --rel inside the line\r\n"
        b"--rel\r\n"
        b"Content-Type: image/png\r\n"
        b"Content-ID: <img1>\r\n"
        b"Content-Transfer-Encoding: base64\r\n"
        b"\r\n"
        b"AQID\r\n"
        b"--rel--\r\n"
    )
    message = parse(raw)

    assert message.content_type == "multipart/related"
    assert message.content_type_params["type"] == "text/html"
    assert message.error is None
    assert len(message.parts) == 2
    assert message.parts[0].body == b"see --rel inside the line"
    assert message.parts[1].headers["Content-ID"] == "<img1>"
    assert message.parts[1].body == b"\x01\x02\x03"


def test_lf_only_message_and_multipart():
    text = parse(b"Subject: Hi\n\nHello\n")
    assert text.headers["Subject"] == "Hi"
    assert text.body == b"Hello\n"

    mixed = parse(
        b"Content-Type: multipart/mixed; boundary=b\n"
        b"\n"
        b"--b\n"
        b"Content-Type: text/plain\n"
        b"\n"
        b"Hi\n"
        b"--b--\n"
    )
    assert mixed.error is None
    assert mixed.parts[0].body == b"Hi"
    assert mixed.epilogue == b""


def test_implicit_text_part_has_no_headers():
    # The blank line after the boundary is an empty header area, so the part
    # is text/plain; us-ascii. The CRLF before the next boundary is not body.
    raw = (
        b"Content-Type: multipart/mixed; boundary=b\r\n"
        b"\r\n"
        b"--b\r\n"
        b"\r\n"
        b"This is implicitly typed plain US-ASCII text.\r\n"
        b"--b\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"explicit\r\n"
        b"--b--\r\n"
    )
    message = parse(raw)
    assert message.error is None
    assert message.parts[0].error is None
    assert message.parts[0].content_type == "text/plain"
    assert message.parts[0].charset == "us-ascii"
    assert message.parts[0].headers.all_items() == []
    assert message.parts[0].body == b"This is implicitly typed plain US-ASCII text."
    assert message.parts[1].body == b"explicit"

    bare = parse(b"\r\nHello\r\n")
    assert bare.content_type == "text/plain"
    assert bare.charset == "us-ascii"
    assert bare.headers.all_items() == []
    assert bare.body == b"Hello\r\n"


def test_default_content_type_and_header_only_message():
    message = parse(b"Subject: Hi\r\n\r\nbody\r\n")
    assert message.content_type == "text/plain"
    assert message.charset == "us-ascii"
    assert message.body == b"body\r\n"

    headers_only = parse(b"Subject: Hi")
    assert headers_only.headers["Subject"] == "Hi"
    assert headers_only.body == b""
    assert headers_only.error is None


def test_duplicate_headers_keep_order():
    message = parse(
        b"Received: one\r\n"
        b"Received: two\r\n"
        b"Subject: s\r\n"
        b"\r\n"
    )
    assert list(message.headers) == ["Received", "Subject"]
    assert message.headers["received"] == "one"
    assert message.headers.get_all("Received") == ["one", "two"]
    assert message.headers.all_items() == [
        ("Received", "one"),
        ("Received", "two"),
        ("Subject", "s"),
    ]


def test_content_type_case_and_comments():
    message = parse(
        b"Content-Type: Text/HTML (rich); charset=\"UTF-8\"\r\n"
        b"\r\n"
        b"<p>x</p>"
    )
    assert message.content_type == "text/html"
    assert message.charset == "utf-8"
    assert message.content_type_params["charset"] == "UTF-8"
    assert message.body == b"<p>x</p>"
