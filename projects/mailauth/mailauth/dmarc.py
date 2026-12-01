"""DMARC evaluation (RFC 7489) from SPF and DKIM results.

The organizational domain is the registrable domain from the vendored
public-suffix snapshot: the matching public suffix plus one label.
``mail.example.com`` yields ``example.com``, and ``mail.example.co.uk``
yields ``example.co.uk``. A name that is itself a public suffix is
unchanged. Suffixes that are not in the snapshot use the default
single-label rule.

Policy discovery checks ``_dmarc.<from-domain>`` and, only when that name
has no DMARC record, ``_dmarc.<organizational-domain>``. A record found at
the exact From domain uses ``p=``. The organizational-domain record uses
``sp=`` for a subdomain and ``p=`` when ``sp=`` is absent. ``pct`` is
reported. Random sampling is not performed: the disposition is the policy
applied to a message inside the sample, and ``pct=0`` uses the next-weaker
disposition (reject -> quarantine -> none).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from mailauth.dkim import DkimResult
from mailauth.dns import ensure_lookup, normalize_name
from mailauth.errors import TempError
from mailauth.message import extract_mailboxes, mailbox_domain, parse_message
from mailauth.publicsuffix import registrable_domain
from mailauth.spf import SpfResult

_POLICIES = {"none", "quarantine", "reject"}
_WEAKER = {"reject": "quarantine", "quarantine": "none", "none": "none"}
_DMARC_VERSION = re.compile(r"(?i:v)\s*=\s*DMARC1(?:\s*;|\s*$)")


@dataclass
class DmarcResult:
    """DMARC alignment and the disposition requested by policy."""

    result: str
    disposition: str
    decided_by: str
    explanation: str
    from_domain: str | None = None
    organizational_domain: str | None = None
    record_domain: str | None = None
    record: str | None = None
    policy: str | None = None
    policy_source: str | None = None
    published_policy: str | None = None
    subdomain_policy: str | None = None
    pct: int | None = None
    adkim: str | None = None
    aspf: str | None = None
    spf_aligned: bool = False
    dkim_aligned: bool = False
    aligned_dkim_domains: list[str] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def organizational_domain(domain: str) -> str:
    """Return the DMARC organizational domain for ``domain``.

    The public suffix comes from the vendored snapshot. The organizational
    domain is that suffix plus the label immediately to its left.
    ``a.b.example.com`` and ``example.com`` both yield ``example.com``.
    ``mail.example.co.uk`` yields ``example.co.uk``. A name that is itself a
    public suffix is returned unchanged: ``com`` and ``co.uk`` stay as they are.
    """

    registered = registrable_domain(domain)
    if registered is not None:
        return registered
    name = domain.strip().lower().rstrip(".")
    return ".".join(label for label in name.split(".") if label)


def dmarc_evaluate(
    message: bytes | str,
    spf_result: SpfResult,
    dkim_results: list[DkimResult],
    lookup,
) -> DmarcResult:
    """Apply DMARC to one message using SPF and DKIM results already computed.

    Alignment uses the MAIL FROM domain on a passing SPF result (the HELO
    domain when MAIL FROM was null) and the ``d=`` domain of each passing
    DKIM signature. DMARC passes when either identifier aligns. ``adkim``
    and ``aspf`` select strict (``s``) or relaxed (``r``, the default).
    """

    steps: list[str] = []
    try:
        return _evaluate(message, spf_result, dkim_results, ensure_lookup(lookup), steps)
    except TempError as exc:
        return DmarcResult(
            result="temperror",
            disposition="none",
            decided_by=str(exc),
            explanation=f"DMARC temporary error: {exc}.",
            steps=steps,
        )


def _evaluate(message, spf_result: SpfResult, dkim_results: list[DkimResult], lookup, steps: list[str]) -> DmarcResult:
    from_domain, from_error = _from_domain(message, steps)
    if from_error:
        return DmarcResult(
            result="permerror",
            disposition="none",
            decided_by=from_error,
            explanation=f"DMARC cannot be evaluated: {from_error}.",
            from_domain=from_domain,
            steps=steps,
        )
    assert from_domain is not None
    org = organizational_domain(from_domain)
    steps.append(
        f"organizational domain of {from_domain} is {org} "
        "(registrable domain from the vendored public suffix snapshot)"
    )
    record, record_domain, discovery_error = _discover_policy(lookup, from_domain, org, steps)
    if discovery_error == "temperror":
        raise TempError(steps[-1] if steps else "temporary DNS failure during DMARC lookup")
    if record is None:
        decided = discovery_error or f"no DMARC record for {from_domain}"
        return DmarcResult(
            result="none",
            disposition="none",
            decided_by=decided,
            explanation=f"No DMARC policy applies to {from_domain}: {decided}.",
            from_domain=from_domain,
            organizational_domain=org,
            steps=steps,
        )
    parsed = _parse_record(record, steps)
    if parsed is None:
        decided = f"DMARC record at {record_domain} has no usable policy"
        return DmarcResult(
            result="none",
            disposition="none",
            decided_by=decided,
            explanation=decided + ".",
            from_domain=from_domain,
            organizational_domain=org,
            record_domain=record_domain,
            record=record,
            steps=steps,
        )
    tags, policy_p, policy_sp, adkim, aspf, pct = parsed
    if record_domain == from_domain:
        policy = policy_p
        source = "p"
    else:
        policy = policy_sp or policy_p
        source = "sp" if policy_sp else "p"
    steps.append(
        f"record at _dmarc.{record_domain} p={policy_p} sp={policy_sp or '(inherit p)'} "
        f"adkim={adkim} aspf={aspf} pct={pct}; effective {source}={policy}"
    )
    spf_aligned = False
    if spf_result.result == "pass" and spf_result.domain:
        spf_aligned = _aligned(spf_result.domain, from_domain, aspf)
        helo_note = " (HELO identity; MAIL FROM was null)" if spf_result.helo_check else ""
        steps.append(
            f"SPF pass for {spf_result.domain}{helo_note} vs From {from_domain} "
            f"aspf={aspf} -> {'aligned' if spf_aligned else 'not aligned'}"
        )
    else:
        steps.append(f"SPF result {spf_result.result} does not authenticate an aligned identifier")
    aligned_domains: list[str] = []
    for index, dkim in enumerate(dkim_results, start=1):
        if dkim.result == "pass" and dkim.domain and _aligned(dkim.domain, from_domain, adkim):
            aligned_domains.append(dkim.domain)
            steps.append(
                f"DKIM[{index}] pass d={dkim.domain} vs From {from_domain} "
                f"adkim={adkim} -> aligned"
            )
        else:
            steps.append(
                f"DKIM[{index}] {dkim.result} d={dkim.domain or '-'} -> not aligned"
            )
    dkim_aligned = bool(aligned_domains)
    base = _base_result(from_domain, org, record_domain, record, tags, policy_p, policy_sp, adkim, aspf, pct)
    base.spf_aligned = spf_aligned
    base.dkim_aligned = dkim_aligned
    base.aligned_dkim_domains = aligned_domains
    base.steps = steps
    if spf_aligned or dkim_aligned:
        reasons = []
        if spf_aligned:
            reasons.append(f"SPF aligned ({_mode_name(aspf)}): {spf_result.domain} and {from_domain}")
        if dkim_aligned:
            joined = ", ".join(aligned_domains)
            reasons.append(f"DKIM aligned ({_mode_name(adkim)}): d={joined} and {from_domain}")
        decided = "; ".join(reasons)
        base.result = "pass"
        base.disposition = "none"
        base.decided_by = decided
        base.explanation = (
            f"DMARC pass for {from_domain}: {decided}. "
            f"Published {source}={policy} is not applied."
        )
        steps.append(f"DMARC pass; disposition none ({source}={policy} not applied)")
        return base
    disposition, pct_note = _disposition_for_failure(policy, pct)
    decided = (
        f"alignment failed (aspf={aspf}, adkim={adkim}); "
        f"policy {source}={policy} requests disposition {disposition}"
    )
    if pct_note:
        decided = f"{decided}; {pct_note}"
    base.result = "fail"
    base.disposition = disposition
    base.policy = policy
    base.policy_source = source
    base.decided_by = decided
    base.explanation = f"DMARC fail for {from_domain}: {decided}."
    steps.append(f"DMARC fail; disposition {disposition}")
    return base


def _base_result(
    from_domain: str,
    org: str,
    record_domain: str | None,
    record: str,
    tags: dict[str, str],
    policy_p: str,
    policy_sp: str | None,
    adkim: str,
    aspf: str,
    pct: int,
) -> DmarcResult:
    source = "p"
    policy = policy_p
    if record_domain != from_domain:
        source = "sp" if policy_sp else "p"
        policy = policy_sp or policy_p
    return DmarcResult(
        result="fail",
        disposition="none",
        decided_by="",
        explanation="",
        from_domain=from_domain,
        organizational_domain=org,
        record_domain=record_domain,
        record=record,
        policy=policy,
        policy_source=source,
        published_policy=policy_p,
        subdomain_policy=policy_sp,
        pct=pct,
        adkim=adkim,
        aspf=aspf,
        tags=tags,
    )


def _from_domain(message: bytes | str, steps: list[str]) -> tuple[str | None, str | None]:
    try:
        parsed = parse_message(message)
    except Exception as exc:
        return None, f"message could not be parsed ({exc})"
    headers = parsed.headers_named("From")
    if len(headers) != 1:
        steps.append(f"found {len(headers)} From header fields")
        return None, "message does not have exactly one From header field"
    value = headers[0].unfolded_text()
    try:
        mailboxes = extract_mailboxes(value)
    except Exception as exc:
        return None, f"From header could not be parsed ({exc})"
    steps.append(f"From mailboxes: {mailboxes or 'none'}")
    if len(mailboxes) != 1:
        return None, "From does not contain exactly one mailbox"
    try:
        domain = mailbox_domain(mailboxes[0])
    except ValueError as exc:
        return None, str(exc)
    if not domain:
        return None, "From domain is empty"
    steps.append(f"RFC5322.From domain: {domain}")
    return domain, None


def _discover_policy(lookup, from_domain: str, org: str, steps: list[str]):
    record, status = _dmarc_at(lookup, from_domain, steps)
    if status == "temperror":
        return None, None, "temperror"
    if status == "multiple":
        return None, from_domain, f"multiple DMARC records at _dmarc.{from_domain}; no policy applied"
    if status == "one":
        return record, from_domain, None
    if from_domain != org:
        steps.append(f"no DMARC record at _dmarc.{from_domain}; trying organizational domain {org}")
        record, status = _dmarc_at(lookup, org, steps)
        if status == "temperror":
            return None, None, "temperror"
        if status == "multiple":
            return None, org, f"multiple DMARC records at _dmarc.{org}; no policy applied"
        if status == "one":
            return record, org, None
    return None, None, f"no DMARC record for {from_domain}"


def _dmarc_at(lookup, domain: str, steps: list[str]) -> tuple[str | None, str]:
    name = f"_dmarc.{normalize_name(domain)}"
    try:
        txts = lookup.txt(name)
    except TempError as exc:
        steps.append(f"TXT {name}: temporary failure ({exc})")
        return None, "temperror"
    records = [text.strip() for text in txts if _is_dmarc_record(text)]
    steps.append(f"TXT {name}: {len(txts)} record(s), {len(records)} DMARC record(s)")
    if len(records) > 1:
        return None, "multiple"
    if len(records) == 1:
        steps.append(f"DMARC record: {records[0]}")
        return records[0], "one"
    return None, "none"


def _is_dmarc_record(text: str) -> bool:
    return _DMARC_VERSION.match(text.strip()) is not None


def _parse_record(record: str, steps: list[str]):
    tags: dict[str, str] = {}
    for part in record.split(";"):
        piece = part.strip()
        if not piece:
            continue
        if "=" not in piece:
            steps.append(f"ignoring malformed DMARC tag {piece!r}")
            continue
        name, value = piece.split("=", 1)
        name = name.strip().lower()
        value = value.strip()
        if name not in tags:
            tags[name] = value
    if tags.get("v") != "DMARC1":
        # The version regex accepted surrounding whitespace; normalize.
        version = tags.get("v", "")
        if version.upper() != "DMARC1":
            return None
    policy_p = tags.get("p", "").lower()
    policy_sp = tags.get("sp")
    if policy_sp is not None:
        policy_sp = policy_sp.lower()
    rua = tags.get("rua", "")
    if policy_p not in _POLICIES or (policy_sp is not None and policy_sp not in _POLICIES):
        if rua.strip():
            steps.append("DMARC p= or sp= is invalid; rua= is present so p=none is used")
            policy_p = "none"
            policy_sp = None
        else:
            steps.append("DMARC record has no valid p= tag and no rua= URI")
            return None
    adkim = tags.get("adkim", "r").lower()
    aspf = tags.get("aspf", "r").lower()
    if adkim not in {"r", "s"}:
        steps.append(f"invalid adkim={tags.get('adkim')}; using relaxed")
        adkim = "r"
    if aspf not in {"r", "s"}:
        steps.append(f"invalid aspf={tags.get('aspf')}; using relaxed")
        aspf = "r"
    pct = _parse_pct(tags.get("pct"), steps)
    return tags, policy_p, policy_sp, adkim, aspf, pct


def _parse_pct(value: str | None, steps: list[str]) -> int:
    if value is None or value == "":
        return 100
    try:
        pct = int(value)
    except ValueError:
        steps.append(f"invalid pct={value}; using 100")
        return 100
    if pct < 0 or pct > 100:
        steps.append(f"pct={pct} is outside 0-100; using 100")
        return 100
    return pct


def _aligned(authenticated: str, from_domain: str, mode: str) -> bool:
    auth = authenticated.lower().rstrip(".")
    author = from_domain.lower().rstrip(".")
    if not auth or not author:
        return False
    if mode == "s":
        return auth == author
    return organizational_domain(auth) == organizational_domain(author)


def _mode_name(mode: str) -> str:
    return "strict" if mode == "s" else "relaxed"


def _disposition_for_failure(policy: str, pct: int) -> tuple[str, str]:
    if pct <= 0:
        weaker = _WEAKER[policy]
        return weaker, "pct=0 selects no messages, so the next-weaker disposition is used"
    if pct < 100:
        weaker = _WEAKER[policy]
        return (
            policy,
            f"pct={pct} would apply {policy} to that share of mail and {weaker} to the rest; "
            "sampling is not performed, so the reported disposition is the selected-message policy",
        )
    return policy, ""
