"""RFC 7208 section 7.4 macro examples."""

from __future__ import annotations

import ipaddress

import pytest

from mailauth.spf import MacroContext, expand_macros

_IPV4 = ipaddress.ip_address("192.0.2.3")
_CTX = MacroContext(
    sender="strong-bad@email.example.com",
    local="strong-bad",
    sender_domain="email.example.com",
    domain="email.example.com",
    ip=_IPV4,
    helo="mx.example.org",
    receiver="example.net",
    timestamp=1000000000,
)


@pytest.mark.parametrize(
    ("macro", "expected"),
    [
        ("%{s}", "strong-bad@email.example.com"),
        ("%{o}", "email.example.com"),
        ("%{d}", "email.example.com"),
        ("%{d4}", "email.example.com"),
        ("%{d3}", "email.example.com"),
        ("%{d2}", "example.com"),
        ("%{d1}", "com"),
        ("%{dr}", "com.example.email"),
        ("%{d2r}", "example.email"),
        ("%{l}", "strong-bad"),
        ("%{l-}", "strong.bad"),
        ("%{lr}", "strong-bad"),
        ("%{lr-}", "bad.strong"),
        ("%{l1r-}", "strong"),
        ("%{ir}.%{v}._spf.%{d2}", "3.2.0.192.in-addr._spf.example.com"),
        ("%{lr-}.lp._spf.%{d2}", "bad.strong.lp._spf.example.com"),
        (
            "%{lr-}.lp.%{ir}.%{v}._spf.%{d2}",
            "bad.strong.lp.3.2.0.192.in-addr._spf.example.com",
        ),
        (
            "%{ir}.%{v}.%{l1r-}.lp._spf.%{d2}",
            "3.2.0.192.in-addr.strong.lp._spf.example.com",
        ),
        (
            "%{d2}.trusted-domains.example.net",
            "example.com.trusted-domains.example.net",
        ),
        ("%{S}", "strong-bad%40email.example.com"),
        ("%%", "%"),
        ("%_", " "),
        ("%-", "%20"),
    ],
)
def test_rfc_macro_table(macro: str, expected: str) -> None:
    assert expand_macros(macro, _CTX) == expected


def test_ipv6_reverse_macro() -> None:
    ctx = MacroContext(
        sender="strong-bad@email.example.com",
        local="strong-bad",
        sender_domain="email.example.com",
        domain="email.example.com",
        ip=ipaddress.ip_address("2001:db8::cb01"),
        helo="mx.example.org",
    )
    assert expand_macros("%{ir}.%{v}._spf.%{d2}", ctx) == (
        "1.0.b.c.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.8.b.d.0.1.0.0.2"
        ".ip6._spf.example.com"
    )


def test_exp_only_macros_rejected_in_domain_spec() -> None:
    with pytest.raises(Exception, match="only allowed in exp"):
        expand_macros("%{c}", _CTX, allow_exp_only=False)


def test_exp_text_allows_c_r_t() -> None:
    assert expand_macros("%{c}", _CTX, allow_exp_only=True) == "192.0.2.3"
    assert expand_macros("%{r}", _CTX, allow_exp_only=True) == "example.net"
    assert expand_macros("%{t}", _CTX, allow_exp_only=True) == "1000000000"


def test_ptr_macro_is_unknown() -> None:
    assert expand_macros("%{p}", _CTX) == "unknown"


def test_zero_digit_transformer_is_permerror() -> None:
    with pytest.raises(Exception, match="nonzero"):
        expand_macros("%{d0}", _CTX)
