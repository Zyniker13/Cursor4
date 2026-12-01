"""Offline SPF, DKIM, and DMARC verifier and explainer.

Evaluate a message and a DNS fixture. This package does not send mail and
does not produce signatures meant to satisfy a remote receiver.
"""

from mailauth.dkim import DkimResult, dkim_verify
from mailauth.dmarc import DmarcResult, dmarc_evaluate, organizational_domain
from mailauth.dns import DnsFixture, load_dns
from mailauth.explain import Explanation, explain, format_explanation
from mailauth.spf import SpfResult, spf_evaluate

__version__ = "1.0.0"

__all__ = [
    "DnsFixture",
    "DkimResult",
    "DmarcResult",
    "Explanation",
    "SpfResult",
    "dkim_verify",
    "dmarc_evaluate",
    "explain",
    "format_explanation",
    "load_dns",
    "organizational_domain",
    "spf_evaluate",
]
