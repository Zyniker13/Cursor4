"""Offline DMARC checks (RFC 7489) using SPF results and test-signed DKIM."""

from __future__ import annotations

import pytest

from mailauth.dkim import dkim_verify
from mailauth.dmarc import dmarc_evaluate, organizational_domain
from mailauth.explain import explain
from mailauth.spf import spf_evaluate
from signutil import key_record, rsa_keypair, sign_message, unsigned_message


@pytest.fixture(scope="module")
def rsa_material():
    return rsa_keypair()


def test_organizational_domain_uses_the_public_suffix_snapshot() -> None:
    assert organizational_domain("example.com") == "example.com"
    assert organizational_domain("mail.example.com") == "example.com"
    assert organizational_domain("a.b.example.com") == "example.com"
    assert organizational_domain("Example.COM.") == "example.com"
    assert organizational_domain("com") == "com"
    assert organizational_domain("example.org") == "example.org"
    assert organizational_domain("mail.example.net") == "example.net"
    assert organizational_domain("co.uk") == "co.uk"
    assert organizational_domain("example.co.uk") == "example.co.uk"
    assert organizational_domain("mail.example.co.uk") == "example.co.uk"
    assert organizational_domain("a.b.example.co.uk") == "example.co.uk"
    assert organizational_domain("com.au") == "com.au"
    assert organizational_domain("example.com.au") == "example.com.au"
    assert organizational_domain("mail.example.com.au") == "example.com.au"
    # Suffixes outside the snapshot keep the default single-label rule.
    assert organizational_domain("example.invalid") == "example.invalid"
    assert organizational_domain("mail.example.invalid") == "example.invalid"
    assert organizational_domain("foo.github.io") == "github.io"


def test_relaxed_spf_alignment_passes_even_when_policy_is_reject() -> None:
    dns = {
        "mail.example.com": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; aspf=r"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.5", "bounce@mail.example.com", "mx.example.com", dns)
    assert spf.result == "pass"
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "pass"
    assert dmarc.disposition == "none"
    assert dmarc.spf_aligned is True
    assert dmarc.dkim_aligned is False
    assert dmarc.decided_by == "SPF aligned (relaxed): mail.example.com and example.com"
    assert "p=reject is not applied" in dmarc.explanation


def test_strict_spf_alignment_fails_and_requests_reject() -> None:
    dns = {
        "mail.example.com": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; aspf=s; adkim=s"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.5", "bounce@mail.example.com", "mx.example.com", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "fail"
    assert dmarc.spf_aligned is False
    assert dmarc.disposition == "reject"
    assert dmarc.policy_source == "p"
    assert "aspf=s" in dmarc.decided_by
    assert "disposition reject" in dmarc.decided_by


def test_softfail_does_not_align() -> None:
    dns = {
        "example.com": ["v=spf1 ~all"],
        "_dmarc.example.com": ["v=DMARC1; p=quarantine"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.5", "alice@example.com", "mx.example.com", dns)
    assert spf.result == "softfail"
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "fail"
    assert dmarc.spf_aligned is False
    assert dmarc.disposition == "quarantine"


@pytest.mark.parametrize(
    ("policy", "disposition"),
    [("none", "none"), ("quarantine", "quarantine"), ("reject", "reject")],
)
def test_unaligned_dispositions(policy: str, disposition: str) -> None:
    dns = {
        "example.com": ["v=spf1 -all"],
        "_dmarc.example.com": [f"v=DMARC1; p={policy}"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.9", "alice@example.com", "mx.example.com", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "fail"
    assert dmarc.disposition == disposition
    assert dmarc.policy == policy


def test_pct_zero_uses_the_next_weaker_disposition() -> None:
    dns = {
        "example.com": ["v=spf1 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; pct=0"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.9", "alice@example.com", "mx.example.com", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "fail"
    assert dmarc.disposition == "quarantine"
    assert "pct=0" in dmarc.decided_by


def test_partial_pct_reports_the_selected_message_policy() -> None:
    dns = {
        "example.com": ["v=spf1 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; pct=50"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.9", "alice@example.com", "mx.example.com", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.disposition == "reject"
    assert dmarc.pct == 50
    assert "pct=50" in dmarc.decided_by
    assert "sampling is not performed" in dmarc.decided_by


def test_subdomain_policy_applies_only_on_organizational_fallback() -> None:
    message = b"From: Alice <alice@mail.example.com>\r\n\r\nHi\r\n"
    fallback = {
        "example.com": ["v=spf1 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; sp=quarantine"],
    }
    spf = spf_evaluate("203.0.113.9", "alice@mail.example.com", "mx.example.com", fallback)
    dmarc = dmarc_evaluate(message, spf, [], fallback)
    assert dmarc.result == "fail"
    assert dmarc.record_domain == "example.com"
    assert dmarc.policy_source == "sp"
    assert dmarc.disposition == "quarantine"
    assert dmarc.subdomain_policy == "quarantine"

    own = {
        "mail.example.com": ["v=spf1 -all"],
        "_dmarc.mail.example.com": ["v=DMARC1; p=none; sp=reject"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; sp=reject"],
    }
    spf_own = spf_evaluate("203.0.113.9", "alice@mail.example.com", "mx.example.com", own)
    own_result = dmarc_evaluate(message, spf_own, [], own)
    assert own_result.record_domain == "mail.example.com"
    assert own_result.policy_source == "p"
    assert own_result.policy == "none"
    assert own_result.disposition == "none"


def test_no_record_and_multiple_records() -> None:
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    dns = {"example.com": ["v=spf1 -all"]}
    spf = spf_evaluate("203.0.113.9", "alice@example.com", "mx.example.com", dns)
    missing = dmarc_evaluate(message, spf, [], dns)
    assert missing.result == "none"
    assert missing.disposition == "none"
    assert "no DMARC record" in missing.decided_by

    multiple = {
        "example.com": ["v=spf1 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject", "v=DMARC1; p=none"],
    }
    spf_multi = spf_evaluate("203.0.113.9", "alice@example.com", "mx.example.com", multiple)
    result = dmarc_evaluate(message, spf_multi, [], multiple)
    assert result.result == "none"
    assert "multiple DMARC records" in result.decided_by


def test_quoted_from_and_comment() -> None:
    dns = {
        "example.com": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=none"],
    }
    message = b'From: "Doe, Jane" (team) <jane@example.com>\r\n\r\nHi\r\n'
    spf = spf_evaluate("203.0.113.5", "jane@example.com", "mx.example.com", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.from_domain == "example.com"
    assert dmarc.result == "pass"


def test_malformed_from_is_permerror() -> None:
    message = b"From: alice@example.com\r\nFrom: bob@example.com\r\n\r\nHi\r\n"
    dns = {"_dmarc.example.com": ["v=DMARC1; p=reject"]}
    spf = spf_evaluate("203.0.113.5", "alice@example.com", "mx.example.com", {})
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "permerror"
    assert dmarc.disposition == "none"
    assert "From" in dmarc.decided_by


def test_null_mail_from_helo_can_align() -> None:
    dns = {
        "example.com": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; aspf=s"],
    }
    message = b"From: Alice <alice@example.com>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.5", "<>", "example.com", dns)
    assert spf.helo_check is True
    assert spf.result == "pass"
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.result == "pass"
    assert dmarc.spf_aligned is True
    assert "HELO" in " ".join(dmarc.steps)


def test_dkim_alignment_pass_and_strict_fail(rsa_material) -> None:
    private, public = rsa_material
    signed = sign_message(
        unsigned_message(from_header="Alice <alice@news.example.com>"),
        private_key=private,
        domain="example.com",
        selector="test",
    )
    key = {"test._domainkey.example.com": [key_record(public)]}
    spf_dns = {"evil.test": ["v=spf1 -all"], **key}
    spf = spf_evaluate("203.0.113.9", "attacker@evil.test", "mail.evil.test", spf_dns)
    assert spf.result == "fail"
    signatures = dkim_verify(signed, key)
    assert signatures[0].result == "pass"

    relaxed = {
        **key,
        "_dmarc.news.example.com": ["v=DMARC1; p=reject; adkim=r; aspf=s"],
    }
    passed = dmarc_evaluate(signed, spf, signatures, relaxed)
    assert passed.result == "pass"
    assert passed.dkim_aligned is True
    assert passed.spf_aligned is False
    assert passed.disposition == "none"
    assert passed.decided_by == "DKIM aligned (relaxed): d=example.com and news.example.com"

    strict = {
        **key,
        "_dmarc.news.example.com": ["v=DMARC1; p=quarantine; adkim=s; aspf=s"],
    }
    failed = dmarc_evaluate(signed, spf, signatures, strict)
    assert failed.result == "fail"
    assert failed.dkim_aligned is False
    assert failed.disposition == "quarantine"
    assert "adkim=s" in failed.decided_by


def test_explain_combines_aligned_spf(rsa_material) -> None:
    private, public = rsa_material
    raw = unsigned_message()
    signed = sign_message(
        raw,
        private_key=private,
        domain="example.com",
        selector="test",
        canon="relaxed/relaxed",
    )
    dns = {
        "example.com": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.com": ["v=DMARC1; p=reject; aspf=r; adkim=s"],
        "test._domainkey.example.com": [key_record(public)],
    }
    report = explain(signed, dns, "203.0.113.5", "alice@example.com", helo="mx.example.com")
    assert report.spf.result == "pass"
    assert report.dkim[0].result == "pass"
    assert report.dmarc.result == "pass"
    assert report.dmarc.disposition == "none"
    assert report.dmarc.spf_aligned and report.dmarc.dkim_aligned
    text = str(report)
    assert "decided by:" in text
    assert "ip4:203.0.113.5 matched -> pass" in text
    assert "rsa-sha256 signature verified" in text
    assert report.summary == "DMARC pass disposition=none; SPF pass; DKIM pass"


def test_relaxed_alignment_respects_multi_label_public_suffix() -> None:
    message = b"From: Alice <alice@example.co.uk>\r\n\r\nHi\r\n"
    same_org = {
        "mail.example.co.uk": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.co.uk": ["v=DMARC1; p=reject; aspf=r"],
    }
    spf = spf_evaluate("203.0.113.5", "bounce@mail.example.co.uk", "mx.example.co.uk", same_org)
    assert spf.result == "pass"
    aligned = dmarc_evaluate(message, spf, [], same_org)
    assert aligned.organizational_domain == "example.co.uk"
    assert aligned.spf_aligned is True
    assert aligned.result == "pass"
    assert aligned.disposition == "none"
    assert aligned.record_domain == "example.co.uk"
    assert aligned.decided_by == "SPF aligned (relaxed): mail.example.co.uk and example.co.uk"

    # A two-label cut would call both of these co.uk and align them.
    foreign = {
        "other.co.uk": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.co.uk": ["v=DMARC1; p=reject; aspf=r"],
    }
    spf_foreign = spf_evaluate("203.0.113.5", "bounce@other.co.uk", "mx.other.co.uk", foreign)
    assert spf_foreign.result == "pass"
    rejected = dmarc_evaluate(message, spf_foreign, [], foreign)
    assert rejected.organizational_domain == "example.co.uk"
    assert rejected.spf_aligned is False
    assert rejected.result == "fail"
    assert rejected.disposition == "reject"


def test_strict_alignment_still_requires_the_exact_domain() -> None:
    dns = {
        "mail.example.co.uk": ["v=spf1 ip4:203.0.113.5 -all"],
        "_dmarc.example.co.uk": ["v=DMARC1; p=quarantine; aspf=s"],
    }
    message = b"From: Alice <alice@example.co.uk>\r\n\r\nHi\r\n"
    spf = spf_evaluate("203.0.113.5", "bounce@mail.example.co.uk", "mx.example.co.uk", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.organizational_domain == "example.co.uk"
    assert dmarc.spf_aligned is False
    assert dmarc.result == "fail"
    assert dmarc.disposition == "quarantine"
    assert dmarc.policy_source == "p"


def test_com_au_policy_fallback_uses_the_registrable_domain() -> None:
    message = b"From: Alice <alice@mail.example.com.au>\r\n\r\nHi\r\n"
    dns = {
        "mail.example.com.au": ["v=spf1 -all"],
        "_dmarc.example.com.au": ["v=DMARC1; p=reject; sp=quarantine"],
        # The public suffix itself is not the organizational domain.
        "_dmarc.com.au": ["v=DMARC1; p=none"],
    }
    spf = spf_evaluate("203.0.113.9", "alice@mail.example.com.au", "mx.example.com.au", dns)
    dmarc = dmarc_evaluate(message, spf, [], dns)
    assert dmarc.organizational_domain == "example.com.au"
    assert dmarc.record_domain == "example.com.au"
    assert dmarc.policy_source == "sp"
    assert dmarc.policy == "quarantine"
    assert dmarc.disposition == "quarantine"
    assert dmarc.result == "fail"
