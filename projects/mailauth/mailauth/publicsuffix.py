"""Vendored public-suffix snapshot for DMARC organizational domains.

The snapshot is not the live Public Suffix List. It lists ``com``, ``org``,
``net``, ``co.uk``, and ``com.au``, and the default ``*`` rule. Wildcard and
exception rules are rejected at load time so a later edit cannot be read as
an exact label. Nothing here queries the network.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_SNAPSHOT = Path(__file__).with_name("public_suffixes.dat")


def _labels(domain: str) -> tuple[str, ...]:
    text = domain.strip().lower().rstrip(".")
    return tuple(label for label in text.split(".") if label)


@lru_cache(maxsize=1)
def _exact_rules() -> frozenset[tuple[str, ...]]:
    text = _SNAPSHOT.read_text(encoding="utf-8")
    exact: set[tuple[str, ...]] = set()
    has_default = False
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip().lower()
        if not line or line.startswith("//"):
            continue
        if line == "*":
            has_default = True
            continue
        if line.startswith("!") or "*" in line:
            raise ValueError(
                f"{_SNAPSHOT.name}:{line_no}: wildcard and exception rules are not in this snapshot"
            )
        parts = line.split(".")
        if any(not part for part in parts):
            raise ValueError(f"{_SNAPSHOT.name}:{line_no}: empty label in {line!r}")
        exact.add(tuple(parts))
    if not has_default:
        raise ValueError(f"{_SNAPSHOT.name}: the default '*' rule is required")
    return frozenset(exact)


def _suffix_length(labels: tuple[str, ...]) -> int:
    """Return how many right-hand labels are the public suffix.

    The default ``*`` rule matches one label. An exact rule matches only when
    it is longer, which is how ``co.uk`` wins over ``*``.
    """

    best = 1
    for rule in _exact_rules():
        length = len(rule)
        if length <= best or length > len(labels):
            continue
        if labels[-length:] == rule:
            best = length
    return best


def public_suffix(domain: str) -> str:
    """Return the public suffix of ``domain`` from the vendored snapshot."""

    labels = _labels(domain)
    if not labels:
        return ""
    return ".".join(labels[-_suffix_length(labels) :])


def registrable_domain(domain: str) -> str | None:
    """Return the public suffix plus one label, or None when there is no label to add.

    ``mail.example.co.uk`` yields ``example.co.uk``. ``co.uk`` itself yields
    None because the name is already a public suffix.
    """

    labels = _labels(domain)
    if not labels:
        return None
    length = _suffix_length(labels)
    if len(labels) <= length:
        return None
    return ".".join(labels[-(length + 1) :])
