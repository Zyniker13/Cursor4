"""Errors shared by the SPF, DKIM, and DMARC evaluators."""

from __future__ import annotations


class PermError(Exception):
    """Permanent evaluation error (SPF permerror, DKIM PERMFAIL)."""


class TempError(Exception):
    """Temporary evaluation error, usually a DNS failure."""


class DnsTempError(TempError):
    """The injected resolver signals a temporary DNS failure."""
