"""Offline DKIM checks (RFC 6376), including signatures minted in the test."""

from __future__ import annotations

import base64
import hashlib

import pytest

from mailauth.dkim import (
    build_signature_input,
    canonicalize_body,
    canonicalize_header,
    delete_b_value,
    dkim_verify,
    hash_body,
    header_signing_bytes,
)
from mailauth.message import parse_message
from signutil import (
    ed25519_keypair,
    key_record,
    rsa_keypair,
    rsa_pkcs1_public,
    sign_message,
    unsigned_message,
)


@pytest.fixture(scope="module")
def rsa_material():
    return rsa_keypair()


def _dns(selector: str, domain: str, public_b64: str, key_type: str = "rsa", **tags: str) -> dict:
    return {f"{selector}._domainkey.{domain}": [key_record(public_b64, key_type, **tags)]}


def test_rfc_body_canonicalization_examples() -> None:
    body = b" C \r\nD \t E\r\n\r\n\r\n"
    assert canonicalize_body(body, "relaxed") == b" C\r\nD E\r\n"
    assert canonicalize_body(body, "simple") == b" C \r\nD \t E\r\n"


def test_empty_body_hashes_match_rfc_digests() -> None:
    relaxed = hash_body(b"", "relaxed", None, "sha256")
    simple = hash_body(b"", "simple", None, "sha256")
    assert base64.b64encode(relaxed) == b"47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="
    assert relaxed == hashlib.sha256(b"").digest()
    assert base64.b64encode(simple) == b"frcCV1k9oG9oKj3dpUqdJg1PxRT2RSN/XKdLCPjaYaY="
    assert simple == hashlib.sha256(b"\r\n").digest()
    assert canonicalize_body(b"", "relaxed") == b""
    assert canonicalize_body(b"", "simple") == b"\r\n"


def test_relaxed_header_canonicalization_example() -> None:
    parsed = parse_message(b"A: X\r\nB : Y\t\r\n\tZ  \r\n\r\n")
    assert canonicalize_header(parsed.headers[0], "relaxed") == b"a:X\r\n"
    assert canonicalize_header(parsed.headers[1], "relaxed") == b"b:Y Z\r\n"
    assert canonicalize_header(parsed.headers[1], "simple") == b"B : Y\t\r\n\tZ  \r\n"


def test_header_selection_is_bottom_up_and_oversigns_with_empty() -> None:
    parsed = parse_message(
        b"From: a@example.com\r\n"
        b"Received: one\r\n"
        b"Received: two\r\n"
        b"Received: three\r\n"
        b"\r\n"
        b"body\r\n"
    )
    signed = header_signing_bytes(parsed.headers, ["received", "received"], "simple")
    assert signed == b"Received: three\r\nReceived: two\r\n"
    oversigned = header_signing_bytes(
        parsed.headers,
        ["received", "received", "received", "received"],
        "simple",
    )
    assert oversigned == b"Received: three\r\nReceived: two\r\nReceived: one\r\n"


def test_delete_b_value_keeps_bh_and_removes_folded_signature() -> None:
    assert delete_b_value(b"DKIM-Signature: v=1; b=ABCDEF\r\n") == b"DKIM-Signature: v=1; b=\r\n"
    folded = b"DKIM-Signature: v=1; bh=abc; b=\r\n ABCDEF\r\n"
    assert delete_b_value(folded) == b"DKIM-Signature: v=1; bh=abc; b=\r\n"
    both = b"DKIM-Signature: v=1; bh=ABCDEF; b= ZZZZ\r\n"
    stripped = delete_b_value(both)
    assert b"bh=ABCDEF" in stripped
    assert stripped.endswith(b"b=\r\n")
    assert b"ZZZZ" not in stripped
    empty = b"DKIM-Signature: v=1; b=\r\n"
    assert delete_b_value(empty) == empty
    no_b = b"DKIM-Signature: v=1; bh=ABCDEF; d=example.com\r\n"
    assert delete_b_value(no_b) == no_b


def test_signature_input_drops_the_trailing_crlf() -> None:
    parsed = parse_message(b"From: a@example.com\r\n\r\n")
    signature = b"DKIM-Signature: v=1; h=from; b=abc\r\n"
    data = build_signature_input(parsed.headers, ["from"], signature, "simple")
    assert data == b"From: a@example.com\r\ndkim-signature: v=1; h=from; b=".replace(
        b"dkim-signature:", b"DKIM-Signature:"
    )
    assert data == b"From: a@example.com\r\nDKIM-Signature: v=1; h=from; b="
    assert not data.endswith(b"\r\n")


@pytest.mark.parametrize("canon", ["relaxed/relaxed", "simple/simple"])
def test_generated_signature_verifies(rsa_material, canon: str) -> None:
    private, public = rsa_material
    raw = unsigned_message()
    signed = sign_message(
        raw,
        private_key=private,
        domain="example.com",
        selector="test",
        canon=canon,
    )
    results = dkim_verify(signed, _dns("test", "example.com", public))
    assert len(results) == 1
    assert results[0].result == "pass"
    assert results[0].decided_by == "rsa-sha256 signature verified for s=test d=example.com"
    assert results[0].canonicalization == canon
    assert results[0].covers_from is True


def test_tampered_body_fails_on_body_hash(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        canon="relaxed/relaxed",
    )
    tampered = signed.replace(b"\r\n\r\nHello.", b"\r\n\r\nJello.", 1)
    result = dkim_verify(tampered, _dns("test", "example.com", public))[0]
    assert result.result == "fail"
    assert result.decided_by == "body hash mismatch"


def test_wrong_key_fails_verification(rsa_material) -> None:
    private, _public = rsa_material
    _other, other_public = rsa_keypair()
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
    )
    result = dkim_verify(signed, _dns("test", "example.com", other_public))[0]
    assert result.result == "fail"
    assert result.decided_by == "signature did not verify"


@pytest.mark.parametrize(
    ("canon", "passes"),
    [("relaxed/relaxed", True), ("simple/simple", False)],
)
def test_whitespace_tamper_depends_on_canonicalization(rsa_material, canon: str, passes: bool) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        canon=canon,
    )
    head, sep, body = signed.partition(b"\r\n\r\n")
    body_changed = head + sep + body.replace(b"Hello.\r\n", b"Hello.   \r\n", 1)
    header_changed = signed.replace(b"Subject: Hello\r\n", b"SUBJECT:   Hello \r\n", 1)
    dns = _dns("test", "example.com", public)
    body_result = dkim_verify(body_changed, dns)[0]
    header_result = dkim_verify(header_changed, dns)[0]
    if passes:
        assert body_result.result == "pass"
        assert header_result.result == "pass"
    else:
        assert body_result.result == "fail"
        assert body_result.decided_by == "body hash mismatch"
        assert header_result.result == "fail"
        assert header_result.decided_by == "signature did not verify"


def test_relaxed_signature_survives_folding(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        canon="relaxed/relaxed",
    )
    folded = signed.replace(b"DKIM-Signature: ", b"DKIM-Signature:\r\n ", 1)
    assert b"\r\n " in folded
    result = dkim_verify(folded, _dns("test", "example.com", public))[0]
    assert result.result == "pass"


def test_simple_signature_does_not_survive_folding(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        canon="simple/simple",
    )
    folded = signed.replace(b"DKIM-Signature: ", b"DKIM-Signature:\r\n ", 1)
    result = dkim_verify(folded, _dns("test", "example.com", public))[0]
    assert result.result == "fail"
    assert result.decided_by == "signature did not verify"


def test_body_length_limit_ignores_a_suffix(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(body=b"Hello.\r\n"),
        private_key=private,
        domain="example.com",
        selector="test",
        canon="simple/simple",
        body_length=5,
    )
    dns = _dns("test", "example.com", public)
    extended = dkim_verify(signed + b"EXTRA\r\n", dns)[0]
    assert extended.result == "pass"
    assert extended.body_length == 5
    changed = signed.replace(b"\r\n\r\nHello.", b"\r\n\r\nJello.", 1)
    assert dkim_verify(changed, dns)[0].decided_by == "body hash mismatch"


def test_from_must_be_signed(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        signed_headers=["subject", "date"],
    )
    result = dkim_verify(signed, _dns("test", "example.com", public))[0]
    assert result.result == "fail"
    assert result.decided_by == "From field not signed"


def test_unsigned_header_can_change(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        signed_headers=["from", "subject"],
        canon="relaxed/relaxed",
    )
    changed = signed.replace(b"To: Bob <bob@example.com>", b"To: Eve <eve@example.com>", 1)
    result = dkim_verify(changed, _dns("test", "example.com", public))[0]
    assert result.result == "pass"


def test_no_signature_revoked_key_and_missing_key(rsa_material) -> None:
    assert dkim_verify(unsigned_message(), {}) == []
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
    )
    missing = dkim_verify(signed, {})[0]
    assert missing.result == "fail"
    assert missing.decided_by == "no key for signature"
    revoked = dkim_verify(signed, _dns("test", "example.com", ""))[0]
    assert revoked.result == "fail"
    assert revoked.decided_by == "key revoked"
    assert dkim_verify(signed, _dns("test", "example.com", public))[0].result == "pass"


def test_pkcs1_rsa_public_key(rsa_material) -> None:
    private, _spki = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="pkcs",
    )
    result = dkim_verify(signed, _dns("pkcs", "example.com", rsa_pkcs1_public(private)))[0]
    assert result.result == "pass"


def test_ed25519_signature() -> None:
    private, public = ed25519_keypair()
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="ed",
        algorithm="ed25519-sha256",
    )
    result = dkim_verify(signed, _dns("ed", "example.com", public, "ed25519"))[0]
    assert result.result == "pass"
    assert result.decided_by == "ed25519-sha256 signature verified for s=ed d=example.com"


def test_rsa_sha1_signature(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
        algorithm="rsa-sha1",
        canon="simple/simple",
    )
    result = dkim_verify(signed, _dns("test", "example.com", public))[0]
    assert result.result == "pass"
    assert result.algorithm == "rsa-sha1"


def test_testing_flag_still_reports_the_cryptographic_result(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(),
        private_key=private,
        domain="example.com",
        selector="test",
    )
    result = dkim_verify(signed, _dns("test", "example.com", public, t="y"))[0]
    assert result.result == "pass"
    assert result.testing_mode is True


def test_two_signatures_are_independent(rsa_material) -> None:
    first_key, first_public = rsa_material
    second_key, second_public = rsa_keypair()
    once = sign_message(
        unsigned_message(),
        private_key=first_key,
        domain="example.com",
        selector="one",
    )
    twice = sign_message(
        once,
        private_key=second_key,
        domain="example.com",
        selector="two",
    )
    dns = {}
    dns.update(_dns("one", "example.com", first_public))
    dns.update(_dns("two", "example.com", second_public))
    results = dkim_verify(twice, dns)
    assert [item.result for item in results] == ["pass", "pass"]
    assert [item.selector for item in results] == ["two", "one"]
