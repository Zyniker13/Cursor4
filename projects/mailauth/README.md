# mailauth

`mailauth` explains why an email passes or fails **SPF** (RFC 7208), **DKIM** (RFC 6376), and **DMARC** (RFC 7489). You give it a raw RFC 5322 message, the SMTP client's IP, the MAIL FROM identity, and a DNS fixture. It returns the result of each check and the mechanism, signature check, or policy clause that decided it.

It is a verifier. It does not send mail, and it does not try to make an unauthorized message pass DMARC. Signature generation exists only in the test suite, so the verifier can be proven against a key it just created.

Nothing in the library queries the network. DNS answers come from the fixture you pass in.

## Install

Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

Runtime dependency: `cryptography`, used only to verify DKIM signatures. Dev dependency: `pytest`.

## Test

From this directory:

```sh
.venv/bin/pytest
```

The tests are offline. They cover SPF pass, fail, softfail, the 10-lookup permerror, `include`, `ip4`, `ip6`, and `redirect`; DKIM pass and fail (tampered body, wrong key) for relaxed and simple canonicalization; and DMARC aligned pass, strict-mode fail, and policy dispositions. The DKIM tests generate an RSA key, sign a fixture with the library's own canonicalization, and verify it. Separate tests check the RFC body and header canonicalization examples directly, so a shared signer/verifier bug in those rules still fails. DMARC organizational-domain tests use the vendored public-suffix snapshot: `mail.example.co.uk` aligns with `example.co.uk`, and `other.co.uk` does not.

## Command line

```sh
python -m mailauth message.eml dns.json --ip 203.0.113.5 --identity sender@example.com
```

`--identity <>` is a null MAIL FROM; SPF then checks `--helo`. `--json` prints the same explanation as JSON. The process exits 0 when it produced an explanation, including when DMARC fails. It exits non-zero when the arguments or the input files cannot be read.

`dns.json` maps a DNS name to a list of records. A string is one TXT record:

```json
{
  "example.com": ["v=spf1 ip4:203.0.113.5 -all"],
  "_dmarc.example.com": ["v=DMARC1; p=reject; aspf=r; adkim=r"],
  "test._domainkey.example.com": ["v=DKIM1; k=rsa; p=BASE64"]
}
```

Structured records supply the other types SPF consults:

```json
{
  "example.com": [
    "v=spf1 a mx -all",
    {"type": "A", "value": "203.0.113.5"},
    {"type": "AAAA", "value": "2001:db8::5"},
    {"type": "MX", "preference": 10, "exchange": "mail.example.com"}
  ]
}
```

A TXT value may be a list of character-strings; they are concatenated. `{"type": "TEMPERROR"}` makes every query for that name a temporary error. A missing name is an empty answer. Names are matched case-insensitively, and one trailing dot is ignored. The same shape works as a Python dict.

## Python API

```python
from mailauth import explain, spf_evaluate, dkim_verify, dmarc_evaluate

report = explain(message_bytes, dns, ip="203.0.113.5", identity="sender@example.com")
print(report.summary)
print(report)  # includes the "decided by" clause for SPF, each DKIM signature, and DMARC

spf = spf_evaluate(ip, identity, helo, dns)
signatures = dkim_verify(message_bytes, dns)
dmarc = dmarc_evaluate(message_bytes, spf, signatures, dns)
```

`lookup` may be that dict or any object with `txt(name)`, `a(name)`, `aaaa(name)`, and `mx(name)` methods. `txt` returns a list of strings, `a` and `aaaa` return address strings, and `mx` returns `(preference, exchange)` pairs.

Results use the usual names: SPF `pass`, `fail`, `softfail`, `neutral`, `none`, `permerror`, `temperror`; DKIM `pass`, `fail` (PERMFAIL), `temperror`; DMARC `pass`, `fail`, `none`, `permerror`, `temperror`. DMARC `disposition` is `none`, `quarantine`, or `reject`. A passing DMARC evaluation has disposition `none` even when the published policy is `reject`. Alignment failure uses the published policy. `pct` is reported and is not sampled: `pct=0` uses the next-weaker disposition (`reject` then `quarantine` then `none`), and any other `pct` below 100 reports the policy that would apply to a message inside the sample.

## What is evaluated

**SPF.** Mechanisms `all`, `include`, `a`, `mx`, `ip4`, `ip6`, `exists`, and the `redirect` modifier. Qualifiers `+ - ~ ?`. `include` matches only a recursive pass; fail, softfail, and neutral do not match; `none`, permerror, and temperror from the included domain become permerror or temperror. With no matching mechanism and no redirect, the result is `neutral`. No SPF record is `none`. More than one SPF record is `permerror`. `v=spf1` is case-sensitive.

The DNS lookup limit is 10 mechanisms or modifiers that cause a query (`include`, `a`, `mx`, `exists`, `redirect`), shared across `include` and `redirect`. The opening TXT lookup is not one of those 10. One `mx` term is one lookup; more than 10 MX hostnames is a permerror, and the address queries for those hosts are not extra terms. More than two void lookups (a mechanism query that returns no records) is a permerror. `exp` does not count toward the limit. `ptr` is recognized, reported as unsupported, and does not match or query. `%{p}` expands to `unknown`.

A null MAIL FROM (`None`, `""`, or `<>`) checks the HELO domain with sender `postmaster@helo`. An IPv4-mapped IPv6 address is evaluated as IPv4. Macros follow RFC 7208 section 7: the optional digit keeps that many right-hand parts after the optional reversal.

**DKIM.** `DKIM-Signature` is parsed and checked with `simple` and `relaxed` header and body canonicalization. `rsa-sha256`, `rsa-sha1`, and `ed25519-sha256` are verified with `cryptography`. Ed25519 is PureEdDSA over the header material; the body hash is still SHA-256. The signature header is hashed with its `b=` value and the whitespace around that value removed, and without a trailing CRLF. Header names in `h=` are taken from the bottom of the header block upward. A listed name with no remaining instance contributes the empty string, which is how oversigning works. `From` must be in `h=`. `l=` limits how much of the canonical body is hashed. A key with an empty `p=` is revoked. `t=y` is reported and does not change the cryptographic result.

**DMARC.** The record's `v`, `p`, `sp`, `adkim`, `aspf`, and `pct` tags are read. Policy is discovered at `_dmarc.<From domain>` and, only when that name has no DMARC record, at `_dmarc.<organizational domain>`. A record on the exact From domain uses `p=`. The organizational-domain record uses `sp=` for a subdomain when `sp=` is present, and `p=` otherwise. Several DMARC records at the chosen name mean no policy (`none`), not a permerror. SPF alignment uses the domain of a **passing** SPF result (the HELO domain when MAIL FROM was null). DKIM alignment uses `d=` of each **passing** signature. Strict (`s`) requires the same domain. Relaxed (`r`, the default) requires the same organizational domain.

The organizational domain is the registrable domain from the vendored snapshot in `mailauth/public_suffixes.dat`: the matching public suffix plus the one label to its left. `mail.example.com` and `example.com` are both `example.com`. `mail.example.co.uk` is `example.co.uk`, and `mail.example.com.au` is `example.com.au`. A name that is itself a public suffix is unchanged (`com`, `co.uk`). The snapshot lists `com`, `org`, `net`, `co.uk`, and `com.au`, plus the default `*` rule, so an unlisted suffix such as `example.invalid` still uses one label.

## Deferred

- Public suffixes outside the vendored snapshot. Only `com`, `org`, `net`, `co.uk`, and `com.au` are listed; every other suffix uses the default single-label rule.
- The SPF `ptr` mechanism and the `%{p}` macro. `ptr` is reported as unsupported and does not match. `%{p}` is `unknown`.
- Live DNS, CNAME chasing, and DNSSEC.
- Internationalized domain names, SMTPUTF8, and RFC 2047 decoding inside an addr-spec.
- DMARC `pct` sampling. The percentage is reported; a random subset is not chosen.
- ARC, BIMI, and rewriting `Authentication-Results`.

## License

MIT. See [LICENSE](LICENSE).
