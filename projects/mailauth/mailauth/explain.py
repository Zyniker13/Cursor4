"""Combine SPF, DKIM, and DMARC into one explanation."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from mailauth.dkim import DkimResult, dkim_verify
from mailauth.dmarc import DmarcResult, dmarc_evaluate
from mailauth.dns import ensure_lookup
from mailauth.spf import SpfResult, spf_evaluate


@dataclass
class Explanation:
    """SPF, DKIM, and DMARC results for one message and DNS fixture."""

    spf: SpfResult
    dkim: list[DkimResult]
    dmarc: DmarcResult
    summary: str

    def to_dict(self) -> dict:
        return asdict(self)

    def __str__(self) -> str:
        return format_explanation(self)


def explain(
    message: bytes | str,
    lookup,
    ip: str,
    identity: str | None,
    helo: str | None = None,
) -> Explanation:
    """Evaluate SPF, DKIM, and DMARC and return one explanation.

    ``lookup`` is a DNS fixture dict (see :class:`mailauth.dns.DnsFixture`)
    or an object with ``txt``, ``a``, ``aaaa``, and ``mx`` methods. No
    network queries are made. ``identity`` is the MAIL FROM address; pass
    an empty string to check HELO instead.
    """

    resolver = ensure_lookup(lookup)
    if isinstance(message, str):
        raw = message.encode("utf-8")
    else:
        raw = bytes(message)
    spf = spf_evaluate(ip, identity, helo, resolver)
    dkim = dkim_verify(raw, resolver)
    dmarc = dmarc_evaluate(raw, spf, dkim, resolver)
    dkim_text = ",".join(item.result for item in dkim) if dkim else "none"
    summary = (
        f"DMARC {dmarc.result} disposition={dmarc.disposition}; "
        f"SPF {spf.result}; DKIM {dkim_text}"
    )
    return Explanation(spf=spf, dkim=dkim, dmarc=dmarc, summary=summary)


def format_explanation(explanation: Explanation) -> str:
    """Render an explanation, including the clause that decided each result."""

    lines: list[str] = []
    spf = explanation.spf
    lines.append(f"SPF: {spf.result}")
    lines.append(f"  decided by: {spf.decided_by}")
    lines.append(f"  identity: {spf.identity}")
    lines.append(f"  sender: {spf.sender}")
    lines.append(f"  domain: {spf.domain}")
    lines.append(f"  ip: {spf.ip}")
    if spf.helo:
        lines.append(f"  helo: {spf.helo}")
    if spf.helo_check:
        lines.append("  checked: HELO (null MAIL FROM)")
    if spf.record:
        lines.append(f"  record: {spf.record}")
    if spf.mechanism:
        lines.append(f"  mechanism: {spf.mechanism}")
    lines.append(f"  lookups: {spf.lookups} (void {spf.void_lookups})")
    if spf.domain_explanation:
        lines.append(f"  domain explanation: {spf.domain_explanation}")
    lines.append(f"  explanation: {spf.explanation}")
    lines.append("  steps:")
    for step in spf.steps:
        lines.append(f"    - {step}")
    lines.append("")
    if not explanation.dkim:
        lines.append("DKIM: none")
        lines.append("  decided by: no DKIM-Signature header field")
    else:
        lines.append(f"DKIM: {len(explanation.dkim)} signature(s)")
        for index, sig in enumerate(explanation.dkim, start=1):
            lines.append(f"  [{index}] {sig.result}")
            lines.append(f"      decided by: {sig.decided_by}")
            if sig.domain:
                lines.append(f"      domain: {sig.domain}")
            if sig.selector:
                lines.append(f"      selector: {sig.selector}")
            if sig.algorithm:
                lines.append(f"      algorithm: {sig.algorithm}")
            if sig.canonicalization:
                lines.append(f"      canonicalization: {sig.canonicalization}")
            if sig.identity:
                lines.append(f"      identity: {sig.identity}")
            if sig.body_length is not None:
                lines.append(f"      body length: {sig.body_length}")
            if sig.testing_mode:
                lines.append("      testing mode: yes")
            lines.append(f"      explanation: {sig.explanation}")
            lines.append("      steps:")
            for step in sig.steps:
                lines.append(f"        - {step}")
    lines.append("")
    dmarc = explanation.dmarc
    lines.append(f"DMARC: {dmarc.result}")
    lines.append(f"  decided by: {dmarc.decided_by}")
    lines.append(f"  disposition: {dmarc.disposition}")
    if dmarc.from_domain:
        lines.append(f"  from: {dmarc.from_domain}")
    if dmarc.organizational_domain:
        lines.append(f"  organizational domain: {dmarc.organizational_domain}")
    if dmarc.record_domain:
        lines.append(f"  record at: _dmarc.{dmarc.record_domain}")
    if dmarc.record:
        lines.append(f"  record: {dmarc.record}")
    if dmarc.policy is not None:
        lines.append(f"  effective policy: {dmarc.policy_source}={dmarc.policy}")
    if dmarc.published_policy is not None:
        lines.append(f"  p: {dmarc.published_policy}")
    if dmarc.subdomain_policy is not None:
        lines.append(f"  sp: {dmarc.subdomain_policy}")
    if dmarc.adkim is not None:
        lines.append(f"  adkim: {dmarc.adkim}")
    if dmarc.aspf is not None:
        lines.append(f"  aspf: {dmarc.aspf}")
    if dmarc.pct is not None:
        lines.append(f"  pct: {dmarc.pct}")
    lines.append(f"  spf aligned: {'yes' if dmarc.spf_aligned else 'no'}")
    lines.append(f"  dkim aligned: {'yes' if dmarc.dkim_aligned else 'no'}")
    lines.append(f"  explanation: {dmarc.explanation}")
    lines.append("  steps:")
    for step in dmarc.steps:
        lines.append(f"    - {step}")
    lines.append("")
    lines.append(f"Summary: {explanation.summary}")
    return "\n".join(lines) + "\n"
