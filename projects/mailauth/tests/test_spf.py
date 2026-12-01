"""Offline SPF checks (RFC 7208) against an injected DNS fixture."""

from __future__ import annotations

from mailauth.spf import spf_evaluate


def check(
    records,
    ip: str = "203.0.113.5",
    identity: str = "sender@example.com",
    helo: str = "mail.example.com",
    dns: dict | None = None,
    domain: str = "example.com",
):
    data = {domain: records if isinstance(records, list) else [records]}
    if dns:
        data.update(dns)
    return spf_evaluate(ip, identity, helo, data)


def test_ip4_pass() -> None:
    result = check("v=spf1 ip4:203.0.113.5 -all")
    assert result.result == "pass"
    assert result.decided_by == "ip4:203.0.113.5 matched -> pass"
    assert result.lookups == 0
    assert result.mechanism == "ip4:203.0.113.5"


def test_ip4_cidr_and_qualifier_case() -> None:
    result = check("v=spf1 IP4:203.0.113.0/24 -all")
    assert result.result == "pass"
    assert result.decided_by == "IP4:203.0.113.0/24 matched -> pass"


def test_fail_all() -> None:
    result = check("v=spf1 -all")
    assert result.result == "fail"
    assert result.decided_by == "-all matched -> fail"


def test_softfail_all() -> None:
    result = check("v=spf1 ~all")
    assert result.result == "softfail"
    assert result.decided_by == "~all matched -> softfail"


def test_neutral_qualifier_and_default() -> None:
    neutral = check("v=spf1 ?all")
    assert neutral.result == "neutral"
    assert neutral.decided_by == "?all matched -> neutral"
    default = check("v=spf1 ip4:198.51.100.1")
    assert default.result == "neutral"
    assert default.decided_by == "no mechanism matched -> neutral"


def test_negative_ip4_decides_before_all() -> None:
    result = check("v=spf1 -ip4:203.0.113.5 +all")
    assert result.result == "fail"
    assert result.decided_by == "-ip4:203.0.113.5 matched -> fail"
    soft = check("v=spf1 ~ip4:203.0.113.5 -all")
    assert soft.result == "softfail"
    assert soft.decided_by == "~ip4:203.0.113.5 matched -> softfail"


def test_ip6_pass_and_fail() -> None:
    passed = check("v=spf1 ip6:2001:db8::/32 -all", ip="2001:db8::1")
    assert passed.result == "pass"
    assert passed.decided_by == "ip6:2001:db8::/32 matched -> pass"
    exact = check("v=spf1 ip6:2001:db8::1 -all", ip="2001:db8::1")
    assert exact.result == "pass"
    failed = check("v=spf1 ip6:2001:db8::/32 -all", ip="2001:db9::1")
    assert failed.result == "fail"
    assert failed.decided_by == "-all matched -> fail"


def test_ipv4_mapped_ipv6_is_evaluated_as_ipv4() -> None:
    result = check("v=spf1 ip4:203.0.113.5 -all", ip="::ffff:203.0.113.5")
    assert result.result == "pass"
    assert result.ip == "203.0.113.5"
    assert any("IPv4-mapped" in step for step in result.steps)


def test_include_pass_and_non_pass_does_not_match() -> None:
    passed = check(
        "v=spf1 include:_spf.example.com -all",
        dns={"_spf.example.com": ["v=spf1 ip4:203.0.113.5 -all"]},
    )
    assert passed.result == "pass"
    assert passed.decided_by == "include:_spf.example.com matched -> pass"
    assert passed.lookups == 1
    assert any("recursive pass" in step for step in passed.steps)

    failed_then_ip4 = check(
        "v=spf1 include:_spf.example.com ip4:203.0.113.5 -all",
        dns={"_spf.example.com": ["v=spf1 -all"]},
    )
    assert failed_then_ip4.result == "pass"
    assert failed_then_ip4.decided_by == "ip4:203.0.113.5 matched -> pass"
    assert any("recursive fail" in step for step in failed_then_ip4.steps)

    soft = check(
        "v=spf1 include:_spf.example.com -all",
        dns={"_spf.example.com": ["v=spf1 ~all"]},
    )
    assert soft.result == "fail"
    assert soft.decided_by == "-all matched -> fail"


def test_include_without_spf_record_is_permerror() -> None:
    result = check("v=spf1 include:missing.example -all")
    assert result.result == "permerror"
    assert "no SPF record" in result.decided_by
    assert "missing.example" in result.decided_by


def test_include_qualifier_applies_to_recursive_pass() -> None:
    result = check(
        "v=spf1 -include:_spf.example.com +all",
        dns={"_spf.example.com": ["v=spf1 +all"]},
    )
    assert result.result == "fail"
    assert result.decided_by == "-include:_spf.example.com matched -> fail"


def test_redirect_pass_and_missing_target() -> None:
    passed = check(
        "v=spf1 redirect=_spf.example.com",
        dns={"_spf.example.com": ["v=spf1 ip4:203.0.113.5 -all"]},
    )
    assert passed.result == "pass"
    assert passed.decided_by == (
        "redirect=_spf.example.com -> ip4:203.0.113.5 matched -> pass"
    )
    assert passed.lookups == 1

    missing = check("v=spf1 redirect=missing.example")
    assert missing.result == "permerror"
    assert "no SPF record" in missing.decided_by


def test_redirect_is_not_used_when_a_mechanism_matches() -> None:
    result = check("v=spf1 ip4:203.0.113.5 redirect=missing.example")
    assert result.result == "pass"
    assert result.lookups == 0
    assert "missing.example" not in result.decided_by


def test_redirect_loop_hits_lookup_limit() -> None:
    dns = {"example.com": ["v=spf1 redirect=r0.example"]}
    for index in range(12):
        dns[f"r{index}.example"] = [f"v=spf1 redirect=r{index + 1}.example"]
    result = spf_evaluate("203.0.113.5", "sender@example.com", "mail.example.com", dns)
    assert result.result == "permerror"
    assert "DNS lookup limit of 10" in result.decided_by


def test_lookup_limit_allows_ten_then_matches_ip4() -> None:
    dns = {}
    terms = []
    for index in range(10):
        name = f"d{index}.example"
        dns[name] = [{"type": "A", "value": "198.51.100.1"}]
        terms.append(f"a:{name}")
    record = "v=spf1 " + " ".join(terms) + " ip4:203.0.113.5 -all"
    result = check(record, dns=dns)
    assert result.result == "pass"
    assert result.lookups == 10
    assert result.void_lookups == 0
    assert result.decided_by == "ip4:203.0.113.5 matched -> pass"


def test_lookup_limit_permerror_on_eleventh_term() -> None:
    dns = {}
    terms = []
    for index in range(11):
        name = f"d{index}.example"
        dns[name] = [{"type": "A", "value": "198.51.100.1"}]
        terms.append(f"a:{name}")
    result = check("v=spf1 " + " ".join(terms) + " -all", dns=dns)
    assert result.result == "permerror"
    assert "DNS lookup limit of 10" in result.decided_by
    assert result.lookups == 11


def test_include_shares_the_lookup_budget() -> None:
    inner = " ".join(f"a:d{index}.example" for index in range(10))
    dns = {"s.example": [f"v=spf1 {inner} -all"]}
    for index in range(10):
        dns[f"d{index}.example"] = [{"type": "A", "value": "198.51.100.1"}]
    result = check("v=spf1 include:s.example -all", dns=dns)
    assert result.result == "permerror"
    assert "DNS lookup limit of 10" in result.decided_by


def test_void_lookup_limit_and_two_voids_still_fail() -> None:
    exceeded = check("v=spf1 exists:a.example exists:b.example exists:c.example -all")
    assert exceeded.result == "permerror"
    assert "void lookup limit of 2" in exceeded.decided_by

    failed = check("v=spf1 exists:a.example exists:b.example -all")
    assert failed.result == "fail"
    assert failed.decided_by == "-all matched -> fail"
    assert failed.void_lookups == 2
    assert failed.lookups == 2


def test_exists_pass_and_macro_name() -> None:
    plain = check(
        "v=spf1 exists:present.example -all",
        dns={"present.example": [{"type": "A", "value": "192.0.2.1"}]},
    )
    assert plain.result == "pass"
    assert plain.lookups == 1
    assert plain.void_lookups == 0

    macro = check(
        "v=spf1 exists:%{ir}.%{v}._spf.%{d} -all",
        ip="192.0.2.3",
        identity="strong-bad@example.com",
        dns={"3.2.0.192.in-addr._spf.example.com": [{"type": "A", "value": "192.0.2.1"}]},
    )
    assert macro.result == "pass"
    assert macro.decided_by.startswith("exists:%{ir}.%{v}._spf.%{d}")


def test_a_and_mx_mechanisms() -> None:
    passed = check(
        [
            "v=spf1 a -all",
            {"type": "A", "value": "203.0.113.5"},
        ]
    )
    assert passed.result == "pass"
    assert passed.lookups == 1

    prefix = check(
        ["v=spf1 a/24 -all", {"type": "A", "value": "203.0.113.10"}],
    )
    assert prefix.result == "pass"
    exact = check(
        ["v=spf1 a -all", {"type": "A", "value": "203.0.113.10"}],
    )
    assert exact.result == "fail"

    mx = check(
        [
            "v=spf1 mx -all",
            {"type": "MX", "preference": 10, "exchange": "mail.example.com"},
        ],
        dns={"mail.example.com": [{"type": "A", "value": "203.0.113.5"}]},
    )
    assert mx.result == "pass"
    assert mx.lookups == 1

    empty_host = check(
        [
            "v=spf1 mx -all",
            {"type": "MX", "value": "10 mail.example.com"},
        ]
    )
    assert empty_host.result == "fail"
    assert empty_host.lookups == 1
    assert empty_host.void_lookups == 1


def test_aaaa_for_a_mechanism() -> None:
    result = check(
        ["v=spf1 a -all", {"type": "AAAA", "value": "2001:db8::5"}],
        ip="2001:db8::5",
    )
    assert result.result == "pass"
    assert result.lookups == 1


def test_too_many_mx_hostnames_is_permerror() -> None:
    records = ["v=spf1 mx -all"]
    records.extend(
        {"type": "MX", "preference": index, "exchange": f"m{index}.example.com"}
        for index in range(11)
    )
    result = check(records)
    assert result.result == "permerror"
    assert "more than 10 MX" in result.decided_by


def test_ptr_is_unsupported_and_does_not_query() -> None:
    result = check("v=spf1 ptr -all")
    assert result.result == "fail"
    assert result.decided_by == "-all matched -> fail"
    assert result.lookups == 0
    assert any("unsupported" in step for step in result.steps)


def test_exp_text_on_fail_does_not_count_as_a_lookup() -> None:
    result = check(
        "v=spf1 -all exp=_exp.example.com",
        dns={"_exp.example.com": ["Blocked %{i} for %{o}"]},
    )
    assert result.result == "fail"
    assert result.domain_explanation == "Blocked 203.0.113.5 for example.com"
    assert "Blocked 203.0.113.5 for example.com" in result.explanation
    assert result.lookups == 0


def test_exp_text_may_use_c_macro() -> None:
    result = check(
        "v=spf1 -all exp=_exp.example.com",
        dns={"_exp.example.com": ["See %{c}"]},
    )
    assert result.domain_explanation == "See 203.0.113.5"


def test_multiple_spf_records_and_non_spf_txt() -> None:
    multiple = check(["v=spf1 ip4:203.0.113.5 -all", "v=spf1 -all"])
    assert multiple.result == "permerror"
    assert "multiple SPF records" in multiple.decided_by

    ignored = check(["google-site-verification=abc", "v=spf1 ip4:203.0.113.5 -all"])
    assert ignored.result == "pass"


def test_spf_version_is_case_sensitive() -> None:
    result = check("V=SPF1 ip4:203.0.113.5 -all")
    assert result.result == "none"
    assert "no SPF record" in result.decided_by


def test_no_record_and_single_label_domain() -> None:
    missing = check("v=spf1 -all", domain="example.com", identity="sender@other.example")
    # The record above is published at example.com, not at the identity domain.
    assert missing.result == "none"
    bare = spf_evaluate("127.0.0.1", "user@localhost", "localhost", {})
    assert bare.result == "none"
    assert "non-multi-label" in bare.decided_by


def test_null_mail_from_uses_helo() -> None:
    dns = {"mail.example.com": ["v=spf1 ip4:203.0.113.5 -all"]}
    result = spf_evaluate("203.0.113.5", "", "mail.example.com", dns)
    assert result.result == "pass"
    assert result.helo_check is True
    assert result.sender == "postmaster@mail.example.com"
    assert result.domain == "mail.example.com"
    bracketed = spf_evaluate("203.0.113.5", "<>", "mail.example.com.", dns)
    assert bracketed.result == "pass"
    assert bracketed.helo_check is True
    missing_helo = spf_evaluate("203.0.113.5", None, None, {})
    assert missing_helo.result == "permerror"
    assert "HELO" in missing_helo.decided_by


def test_temperror_invalid_ip_and_syntax() -> None:
    temp = check([{"type": "TEMPERROR"}])
    assert temp.result == "temperror"
    assert "temporary" in temp.decided_by.lower()

    bad_ip = spf_evaluate("not-an-ip", "sender@example.com", "mail.example.com", {})
    assert bad_ip.result == "permerror"
    assert "invalid IP" in bad_ip.decided_by

    unknown = check("v=spf1 foo -all")
    assert unknown.result == "permerror"
    assert "unknown mechanism" in unknown.decided_by

    duplicate = check("v=spf1 redirect=a.example redirect=b.example")
    assert duplicate.result == "permerror"
    assert "more than once" in duplicate.decided_by

    macro = check("v=spf1 exists:%{c}.example.com -all")
    assert macro.result == "permerror"
    assert "only allowed in exp" in macro.decided_by


def test_unknown_modifier_is_ignored_and_txt_chunks_join() -> None:
    ignored = check("v=spf1 moo=bar -all")
    assert ignored.result == "fail"
    assert ignored.decided_by == "-all matched -> fail"
    joined = check([{"type": "TXT", "value": ["v=spf1 ", "ip4:203.0.113.5 -all"]}])
    assert joined.result == "pass"
    shorthand = spf_evaluate(
        "203.0.113.5",
        "sender@example.com",
        "mail.example.com",
        {"example.com": {"txt": ["v=spf1 a -all"], "a": ["203.0.113.5"]}},
    )
    assert shorthand.result == "pass"


def test_empty_record_is_neutral() -> None:
    result = check("v=spf1")
    assert result.result == "neutral"
    assert result.decided_by == "no mechanism matched -> neutral"
