"""In-memory DNS fixture used by SPF, DKIM, and DMARC.

Records are supplied by the caller. Nothing in this package queries the
network. A missing name is an empty answer, which SPF counts as a void
lookup when the query comes from a mechanism.

Fixture shape (JSON object or Python dict)::

    {
      "example.com": [
        "v=spf1 ip4:203.0.113.5 -all",
        {"type": "A", "value": "203.0.113.5"},
        {"type": "AAAA", "value": "2001:db8::5"},
        {"type": "MX", "preference": 10, "exchange": "mail.example.com"}
      ],
      "_dmarc.example.com": ["v=DMARC1; p=reject"],
      "sel._domainkey.example.com": ["v=DKIM1; k=rsa; p=BASE64"]
    }

A bare string is one TXT record. A TXT value may also be a list of
character-strings; they are concatenated with no separator, matching DNS.
``{"type": "TEMPERROR"}`` makes every query for that name raise
:class:`mailauth.errors.DnsTempError`.

Names are matched case-insensitively and a single trailing dot is ignored.
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mailauth.errors import DnsTempError


def normalize_name(name: str) -> str:
    """Lowercase a DNS name and drop one trailing root dot."""

    text = str(name).strip().lower()
    if text.endswith("."):
        text = text[:-1]
    return text


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _txt_rdata(value: Any) -> str:
    if isinstance(value, list):
        return "".join(_as_text(part) for part in value)
    return _as_text(value)


def _parse_mx(item: Mapping[str, Any]) -> tuple[int, str]:
    if "exchange" in item or "preference" in item:
        if "exchange" not in item or "preference" not in item:
            raise ValueError(f"MX record needs preference and exchange: {item!r}")
        preference = int(item["preference"])
        exchange = normalize_name(_as_text(item["exchange"]))
    else:
        raw = _as_text(item.get("value", "")).strip()
        pref_text, _, host = raw.partition(" ")
        if not host:
            raise ValueError(f"MX value must be 'preference exchange': {raw!r}")
        preference = int(pref_text)
        exchange = normalize_name(host)
    if preference < 0 or preference > 65535:
        raise ValueError(f"MX preference out of range: {preference}")
    if not exchange:
        raise ValueError("MX exchange is empty")
    return preference, exchange


def _parse_ip(value: Any, version: int) -> str:
    try:
        addr = ipaddress.ip_address(_as_text(value).strip())
    except ValueError as exc:
        raise ValueError(f"invalid IP address {value!r}") from exc
    if addr.version != version:
        kind = "A" if version == 4 else "AAAA"
        raise ValueError(f"{kind} record {value!r} is IPv{addr.version}")
    return str(addr)


class DnsFixture:
    """Resolver backed by a dict of DNS records."""

    def __init__(self, records: Mapping[str, Any]):
        self._txt: dict[str, list[str]] = {}
        self._a: dict[str, list[str]] = {}
        self._aaaa: dict[str, list[str]] = {}
        self._mx: dict[str, list[tuple[int, str]]] = {}
        self._temp: set[str] = set()
        self.load(records)

    def load(self, records: Mapping[str, Any]) -> None:
        if not isinstance(records, Mapping):
            raise TypeError("DNS fixture must be a mapping of name -> records")
        for name, value in records.items():
            self._add(normalize_name(str(name)), value)

    def _add(self, name: str, value: Any) -> None:
        items = self._coerce_rrset(value)
        for item in items:
            if isinstance(item, str):
                self._txt.setdefault(name, []).append(item)
                continue
            if not isinstance(item, Mapping):
                raise ValueError(f"unsupported DNS record for {name}: {item!r}")
            kind = str(item.get("type", "TXT")).upper()
            if kind == "TEMPERROR":
                self._temp.add(name)
            elif kind == "TXT":
                self._txt.setdefault(name, []).append(_txt_rdata(item.get("value", "")))
            elif kind == "A":
                self._a.setdefault(name, []).append(_parse_ip(item.get("value", ""), 4))
            elif kind == "AAAA":
                self._aaaa.setdefault(name, []).append(_parse_ip(item.get("value", ""), 6))
            elif kind == "MX":
                self._mx.setdefault(name, []).append(_parse_mx(item))
            else:
                raise ValueError(f"unsupported DNS record type {kind} for {name}")

    @staticmethod
    def _coerce_rrset(value: Any) -> list[Any]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return value
        if isinstance(value, Mapping):
            # {"txt": [...], "a": [...], "aaaa": [...], "mx": [...]}
            items: list[Any] = []
            if value.get("temperror") or value.get("TEMPERROR"):
                items.append({"type": "TEMPERROR"})
            for text in value.get("txt", []) or []:
                items.append(text)
            for addr in value.get("a", []) or []:
                items.append({"type": "A", "value": addr})
            for addr in value.get("aaaa", []) or []:
                items.append({"type": "AAAA", "value": addr})
            for mx in value.get("mx", []) or []:
                if isinstance(mx, str):
                    items.append({"type": "MX", "value": mx})
                else:
                    shaped = dict(mx)
                    shaped["type"] = "MX"
                    items.append(shaped)
            return items
        raise ValueError(f"DNS records must be a string, list, or dict, not {value!r}")

    def _check_temp(self, name: str) -> str:
        normalized = normalize_name(name)
        if normalized in self._temp:
            raise DnsTempError(f"temporary DNS failure for {normalized}")
        return normalized

    def txt(self, name: str) -> list[str]:
        normalized = self._check_temp(name)
        return list(self._txt.get(normalized, []))

    def a(self, name: str) -> list[str]:
        normalized = self._check_temp(name)
        return list(self._a.get(normalized, []))

    def aaaa(self, name: str) -> list[str]:
        normalized = self._check_temp(name)
        return list(self._aaaa.get(normalized, []))

    def mx(self, name: str) -> list[tuple[int, str]]:
        normalized = self._check_temp(name)
        return list(self._mx.get(normalized, []))


def load_dns(source: Mapping[str, Any] | str | Path | DnsFixture) -> DnsFixture:
    """Return a :class:`DnsFixture` from a dict, a fixture, or a JSON path."""

    if isinstance(source, DnsFixture):
        return source
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("DNS fixture JSON must be an object")
        return DnsFixture(data)
    return DnsFixture(source)


def ensure_lookup(lookup: Any) -> Any:
    """Accept a fixture dict or any object with txt/a/aaaa/mx methods."""

    if isinstance(lookup, DnsFixture):
        return lookup
    if isinstance(lookup, Mapping):
        return DnsFixture(lookup)
    required = ("txt", "a", "aaaa", "mx")
    if all(hasattr(lookup, name) for name in required):
        return lookup
    raise TypeError(
        "lookup must be a DNS fixture dict or an object with txt, a, aaaa, and mx methods"
    )
