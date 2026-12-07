"""Address lists, groups, and encoded display names."""

from __future__ import annotations

from mime_parser import Group, Mailbox, parse, parse_address_list


def test_group_is_preserved_and_mailboxes_flatten_it():
    raw = (
        b"To: Friends: Alice <alice@example.com>, Bob <bob@example.org>;,"
        b" Carol <carol@example.com>\r\n"
        b"Cc: Undisclosed recipients:;\r\n"
        b"\r\n"
    )
    message = parse(raw)
    structured = message.addresses("To")

    assert structured[0] == Group(
        "Friends",
        (
            Mailbox("Alice", "alice@example.com"),
            Mailbox("Bob", "bob@example.org"),
        ),
    )
    assert structured[1] == Mailbox("Carol", "carol@example.com")
    assert message.mailboxes("To") == [
        Mailbox("Alice", "alice@example.com"),
        Mailbox("Bob", "bob@example.org"),
        Mailbox("Carol", "carol@example.com"),
    ]
    assert message.addresses("Cc") == [Group("Undisclosed recipients", ())]
    assert message.mailboxes("Cc") == []


def test_encoded_word_comma_does_not_split_the_mailbox():
    raw = (
        b"To: =?utf-8?Q?Smith=2C_Alice?= <alice@example.com>, Bob <bob@example.org>\r\n"
        b"\r\n"
    )
    message = parse(raw)
    assert message.mailboxes("To") == [
        Mailbox("Smith, Alice", "alice@example.com"),
        Mailbox("Bob", "bob@example.org"),
    ]


def test_quoted_display_name_keeps_comma_and_skips_encoded_word_syntax():
    items = parse_address_list(
        '"Smith, Alice" <alice@example.com>, "=?utf-8?Q?A?=" <a@example.com>'
    )
    assert items == [
        Mailbox("Smith, Alice", "alice@example.com"),
        Mailbox("=?utf-8?Q?A?=", "a@example.com"),
    ]
    mixed = parse_address_list('"=?utf-8?Q?A?=" Smith <a@example.com>')
    assert mixed == [Mailbox("=?utf-8?Q?A?= Smith", "a@example.com")]


def test_comments_routes_domain_literals_and_quoted_local_part():
    assert parse_address_list("Alice (nice) <alice@example.com>") == [
        Mailbox("Alice", "alice@example.com")
    ]
    assert parse_address_list("root <root@[127.0.0.1]>") == [
        Mailbox("root", "root@[127.0.0.1]")
    ]
    assert parse_address_list("<@relay.example.com:alice@example.com>") == [
        Mailbox(None, "alice@example.com")
    ]
    assert parse_address_list('"strange name"@example.com') == [
        Mailbox(None, '"strange name"@example.com')
    ]
    assert parse_address_list("Alice    Smith <alice@example.com>") == [
        Mailbox("Alice Smith", "alice@example.com")
    ]


def test_adjacent_encoded_words_in_a_display_name():
    items = parse_address_list(
        "=?utf-8?Q?Alice?= =?utf-8?Q?_Smith?= <alice@example.com>"
    )
    assert items == [Mailbox("Alice Smith", "alice@example.com")]
