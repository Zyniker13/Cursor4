"""SPF evaluation (RFC 7208) against an injected DNS resolver.

The check implements the ``all``, ``include``, ``a``, ``mx``, ``ip4``,
``ip6``, ``exists``, and ``redirect`` terms, with qualifiers ``+ - ~ ?``.
``ptr`` is recognized and reported as unsupported; it does not match and
does not query DNS. ``%{p}`` expands to ``unknown`` for the same reason.

DNS lookup limit (RFC 7208 section 4.6.4): at most 10 terms that cause DNS
queries (``include``, ``a``, ``mx``, ``exists``, ``redirect``) are evaluated
for the whole check, including terms inside ``include`` and ``redirect``.
The opening TXT lookup is not one of those terms. One ``mx`` term counts as
one lookup; more than 10 MX hostnames is a permerror. Address queries made
for those hosts are not extra terms. More than two void lookups (a mechanism
query that returns no records) is a permerror. ``exp`` does not count.
"""

from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import asdict, dataclass, field

from mailauth.dns import ensure_lookup, normalize_name
from mailauth.errors import PermError, TempError

_LOOKUP_LIMIT = 10
_VOID_LIMIT = 2
_MX_LIMIT = 10
_RECURSION_LIMIT = 20

_QUALIFIER_RESULT = {"+": "pass", "-": "fail", "~": "softfail", "?": "neutral"}
_MECHANISMS = {"all", "include", "a", "mx", "ptr", "ip4", "ip6", "exists"}
_MACRO_LETTERS = set("slodipvh")
_EXP_ONLY_LETTERS = set("crt")
_DELIMITERS = set(".-+,/_=")
_LABEL = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?")


@dataclass
class SpfResult:
    """Outcome of one SPF check, with the clause that decided it."""

    result: str
    decided_by: str
    explanation: str
    ip: str
    identity: str
    sender: str
    domain: str
    helo: str | None
    helo_check: bool
    record: str | None = None
    mechanism: str | None = None
    domain_explanation: str | None = None
    lookups: int = 0
    void_lookups: int = 0
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MacroContext:
    """Values available to RFC 7208 macro expansion."""

    sender: str
    local: str
    sender_domain: str
    domain: str
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address
    helo: str
    receiver: str = "unknown"
    timestamp: int = 0


@dataclass
class _Mechanism:
    qualifier: str
    name: str
    argument: str
    original: str
    network: ipaddress._BaseNetwork | None = None
    domain_spec: str | None = None
    ip4_prefix: int | None = None
    ip6_prefix: int | None = None


@dataclass
class _Parsed:
    mechanisms: list[_Mechanism]
    redirect: str | None = None
    redirect_original: str | None = None
    exp: str | None = None


@dataclass
class _Outcome:
    result: str
    decided_by: str
    record: str | None = None
    mechanism: str | None = None
    exp_text: str | None = None


class _Budget:
    def __init__(self, steps: list[str]):
        self.steps = steps
        self.lookups = 0
        self.voids = 0

    def charge(self, depth: int, what: str) -> None:
        self.lookups += 1
        self.steps.append(f"{'  ' * depth}DNS lookup {self.lookups}/{_LOOKUP_LIMIT}: {what}")
        if self.lookups > _LOOKUP_LIMIT:
            raise PermError(f"DNS lookup limit of {_LOOKUP_LIMIT} exceeded at {what}")

    def note_query(self, depth: int, what: str, found: bool) -> None:
        indent = "  " * depth
        if found:
            self.steps.append(f"{indent}{what}: records found")
            return
        self.voids += 1
        self.steps.append(f"{indent}void lookup {self.voids}/{_VOID_LIMIT}: {what}")
        if self.voids > _VOID_LIMIT:
            raise PermError(f"void lookup limit of {_VOID_LIMIT} exceeded at {what}")


@dataclass
class _Ctx:
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address
    sender: str
    local: str
    sender_domain: str
    helo: str
    lookup: object
    budget: _Budget
    receiver: str = "unknown"
    timestamp: int = 0

    def macros(self, domain: str) -> MacroContext:
        return MacroContext(
            sender=self.sender,
            local=self.local,
            sender_domain=self.sender_domain,
            domain=domain,
            ip=self.ip,
            helo=self.helo,
            receiver=self.receiver,
            timestamp=self.timestamp,
        )

    def note(self, depth: int, message: str) -> None:
        self.budget.steps.append(f"{'  ' * depth}{message}")


def spf_evaluate(ip: str, identity: str | None, helo: str | None, lookup) -> SpfResult:
    """Evaluate SPF for ``ip`` and the MAIL FROM ``identity``.

    ``identity`` is the RFC 5321 MAIL FROM address. An empty identity
    (``None``, ``""``, or ``"<>"``) checks the HELO domain instead, with
    sender ``postmaster@helo``. ``lookup`` is a DNS fixture dict or an
    object with ``txt``, ``a``, ``aaaa``, and ``mx`` methods.

    The returned :class:`SpfResult` uses the RFC 7208 result names
    ``pass``, ``fail``, ``softfail``, ``neutral``, ``none``, ``permerror``,
    and ``temperror``. ``decided_by`` names the mechanism, modifier, or
    limit that produced the result.
    """

    steps: list[str] = []
    budget = _Budget(steps)
    raw_identity = "" if identity is None else str(identity)
    raw_helo = None if helo is None else str(helo)
    sender = raw_identity
    domain = ""
    helo_check = False
    ip_text = str(ip)
    try:
        resolver = ensure_lookup(lookup)
        addr = _parse_ip(ip, steps)
        ip_text = str(addr)
        sender, domain, helo_used, helo_check = _parse_identity(identity, helo)
        local, _, sender_domain = sender.partition("@")
        ctx = _Ctx(
            ip=addr,
            sender=sender,
            local=local,
            sender_domain=sender_domain,
            helo=helo_used,
            lookup=resolver,
            budget=budget,
            timestamp=int(time.time()),
        )
        if helo_check:
            ctx.note(0, f"null MAIL FROM; checking HELO identity {domain}")
        outcome = _check_host(domain, ctx, depth=0, count_void=False, apply_exp=True)
        explanation = _explain(outcome.result, ip_text, sender, outcome.decided_by, outcome.exp_text)
        return SpfResult(
            result=outcome.result,
            decided_by=outcome.decided_by,
            explanation=explanation,
            ip=ip_text,
            identity=raw_identity,
            sender=sender,
            domain=domain,
            helo=raw_helo,
            helo_check=helo_check,
            record=outcome.record,
            mechanism=outcome.mechanism,
            domain_explanation=outcome.exp_text,
            lookups=budget.lookups,
            void_lookups=budget.voids,
            steps=steps,
        )
    except PermError as exc:
        message = str(exc)
        return SpfResult(
            result="permerror",
            decided_by=message,
            explanation=f"SPF permanent error for {sender or raw_identity or domain}: {message}.",
            ip=ip_text,
            identity=raw_identity,
            sender=sender,
            domain=domain,
            helo=raw_helo,
            helo_check=helo_check,
            lookups=budget.lookups,
            void_lookups=budget.voids,
            steps=steps,
        )
    except TempError as exc:
        message = str(exc)
        return SpfResult(
            result="temperror",
            decided_by=message,
            explanation=f"SPF temporary error for {sender or raw_identity or domain}: {message}.",
            ip=ip_text,
            identity=raw_identity,
            sender=sender,
            domain=domain,
            helo=raw_helo,
            helo_check=helo_check,
            lookups=budget.lookups,
            void_lookups=budget.voids,
            steps=steps,
        )


def expand_macros(text: str, ctx: MacroContext, *, allow_exp_only: bool = False) -> str:
    """Expand an SPF macro-string (RFC 7208 section 7)."""

    return _expand(text, ctx, allow_exp_only=allow_exp_only)


def _explain(result: str, ip: str, sender: str, decided_by: str, exp_text: str | None) -> str:
    subject = sender or "the identity"
    if result == "pass":
        text = f"{ip} is authorized to send as {subject}: {decided_by}."
    elif result == "fail":
        text = f"{ip} is not authorized to send as {subject}: {decided_by}."
        if exp_text:
            text += f" Domain explanation: {exp_text}"
    elif result == "softfail":
        text = f"{ip} is probably not authorized to send as {subject}: {decided_by}."
    elif result == "neutral":
        text = f"SPF is neutral for {subject} at {ip}: {decided_by}."
    elif result == "none":
        text = f"No SPF policy for {subject}: {decided_by}."
    else:
        text = f"SPF {result} for {subject}: {decided_by}."
    return text


def _parse_ip(ip: str, steps: list[str]) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        addr = ip
    else:
        try:
            addr = ipaddress.ip_address(str(ip).strip())
        except ValueError as exc:
            raise PermError(f"invalid IP address: {ip}") from exc
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        mapped = addr.ipv4_mapped
        steps.append(f"{addr} is an IPv4-mapped IPv6 address; evaluating as {mapped}")
        return mapped
    return addr


def _parse_identity(identity: str | None, helo: str | None) -> tuple[str, str, str, bool]:
    """Return ``(sender, domain, helo, helo_check)``."""

    helo_text = "" if helo is None else str(helo).strip().rstrip(".")
    raw = "" if identity is None else str(identity).strip()
    if raw in {"", "<>"}:
        if not helo_text:
            raise PermError("null MAIL FROM and no HELO identity")
        domain = normalize_name(helo_text)
        return f"postmaster@{domain}", domain, helo_text, True
    if raw.startswith("<") and raw.endswith(">"):
        raw = raw[1:-1].strip()
    if "@" not in raw:
        domain = normalize_name(raw)
        return f"postmaster@{domain}", domain, helo_text, False
    local, domain_raw = raw.rsplit("@", 1)
    domain = normalize_name(domain_raw)
    if local == "":
        local = "postmaster"
    return f"{local}@{domain}", domain, helo_text, False


def _valid_multilabel(name: str) -> bool:
    if not name or len(name) > 253:
        return False
    try:
        name.encode("ascii")
    except UnicodeEncodeError:
        return False
    labels = name.split(".")
    if len(labels) < 2:
        return False
    return all(_LABEL.fullmatch(label) is not None for label in labels)


def _truncate_domain(name: str) -> str:
    if len(name) <= 253:
        return name
    labels = name.split(".")
    while labels and len(".".join(labels)) > 253:
        labels.pop(0)
    return ".".join(labels)


def _check_host(domain: str, ctx: _Ctx, depth: int, *, count_void: bool, apply_exp: bool) -> _Outcome:
    if depth > _RECURSION_LIMIT:
        raise PermError("SPF recursion limit exceeded")
    normalized = normalize_name(domain)
    if not _valid_multilabel(normalized):
        ctx.note(depth, f"{normalized or domain}: malformed or not multi-label -> none")
        return _Outcome("none", "malformed or non-multi-label domain -> none")
    try:
        txts = ctx.lookup.txt(normalized)  # type: ignore[attr-defined]
    except TempError:
        raise
    except Exception as exc:
        raise TempError(f"DNS TXT lookup failed for {normalized}: {exc}") from exc
    spf_records = [text for text in txts if _is_spf_record(text)]
    if count_void:
        ctx.budget.note_query(depth, f"TXT {normalized}", found=bool(txts))
    ctx.note(
        depth,
        f"TXT {normalized}: {len(txts)} record(s), {len(spf_records)} SPF record(s)",
    )
    if len(spf_records) > 1:
        raise PermError(f"multiple SPF records for {normalized}")
    if not spf_records:
        return _Outcome("none", f"no SPF record at {normalized} -> none")
    record = _normalize_record(spf_records[0])
    ctx.note(depth, f"SPF record for {normalized}: {record}")
    return _eval_record(record, normalized, ctx, depth, apply_exp=apply_exp)


def _is_spf_record(text: str) -> bool:
    normalized = _normalize_record(text)
    return normalized == "v=spf1" or normalized.startswith("v=spf1 ")


def _normalize_record(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _eval_record(record: str, domain: str, ctx: _Ctx, depth: int, *, apply_exp: bool) -> _Outcome:
    parsed = _parse_record(record)
    has_all = any(item.name == "all" for item in parsed.mechanisms)
    for mechanism in parsed.mechanisms:
        if _mechanism_matches(mechanism, domain, ctx, depth):
            result = _QUALIFIER_RESULT[mechanism.qualifier]
            decided = f"{mechanism.original} matched -> {result}"
            ctx.note(depth, decided)
            exp_text = None
            if result == "fail" and parsed.exp and apply_exp:
                exp_text = _fetch_exp(parsed.exp, domain, ctx, depth)
            return _Outcome(result, decided, record, mechanism.original, exp_text)
    if parsed.redirect and not has_all:
        return _follow_redirect(parsed.redirect, parsed.redirect_original or "", domain, ctx, depth, apply_exp)
    if has_all:
        # ``all`` always matches, so this branch is only defensive.
        decided = "all matched -> pass"
        return _Outcome("pass", decided, record, "all")
    decided = "no mechanism matched -> neutral"
    ctx.note(depth, decided)
    return _Outcome("neutral", decided, record, None)


def _follow_redirect(
    spec: str,
    original: str,
    current: str,
    ctx: _Ctx,
    depth: int,
    apply_exp: bool,
) -> _Outcome:
    target = _expand_domain(spec, ctx.macros(current))
    what = original or f"redirect={target}"
    ctx.note(depth, f"no mechanism matched; following {what} -> {target}")
    ctx.budget.charge(depth, what)
    if not _valid_multilabel(target):
        raise PermError(f"redirect target {target} is malformed")
    outcome = _check_host(target, ctx, depth + 1, count_void=True, apply_exp=apply_exp)
    if outcome.result == "none":
        raise PermError(f"redirect domain {target} has no SPF record")
    decided = f"{what} -> {outcome.decided_by}"
    return _Outcome(outcome.result, decided, outcome.record, what, outcome.exp_text)


def _mechanism_matches(mechanism: _Mechanism, domain: str, ctx: _Ctx, depth: int) -> bool:
    name = mechanism.name
    if name == "all":
        return True
    if name == "ptr":
        ctx.note(depth, f"{mechanism.original}: unsupported (ptr is not evaluated) -> no match")
        return False
    if name == "ip4":
        return _ip_network_matches(mechanism, 4, ctx, depth)
    if name == "ip6":
        return _ip_network_matches(mechanism, 6, ctx, depth)
    if name == "a":
        return _a_matches(mechanism, domain, ctx, depth)
    if name == "mx":
        return _mx_matches(mechanism, domain, ctx, depth)
    if name == "exists":
        return _exists_matches(mechanism, domain, ctx, depth)
    if name == "include":
        return _include_matches(mechanism, domain, ctx, depth)
    raise PermError(f"unknown mechanism {name}")


def _ip_network_matches(mechanism: _Mechanism, version: int, ctx: _Ctx, depth: int) -> bool:
    network = mechanism.network
    assert network is not None
    if ctx.ip.version != version:
        ctx.note(depth, f"{mechanism.original}: {ctx.ip} is not IPv{version} -> no match")
        return False
    if ctx.ip in network:
        ctx.note(depth, f"{mechanism.original}: {ctx.ip} in {network} -> match")
        return True
    ctx.note(depth, f"{mechanism.original}: {ctx.ip} not in {network} -> no match")
    return False


def _a_matches(mechanism: _Mechanism, domain: str, ctx: _Ctx, depth: int) -> bool:
    target = _target_name(mechanism.domain_spec, domain, ctx)
    ctx.budget.charge(depth, mechanism.original)
    prefix = mechanism.ip4_prefix if ctx.ip.version == 4 else mechanism.ip6_prefix
    if prefix is None:
        prefix = 32 if ctx.ip.version == 4 else 128
    if ctx.ip.version == 4:
        addresses = ctx.lookup.a(target)  # type: ignore[attr-defined]
        family = "A"
    else:
        addresses = ctx.lookup.aaaa(target)  # type: ignore[attr-defined]
        family = "AAAA"
    ctx.budget.note_query(depth, f"{family} {target}", found=bool(addresses))
    ctx.note(depth, f"{mechanism.original}: {family} {target} -> {addresses or 'none'} /{prefix}")
    return _addresses_match(ctx.ip, addresses, prefix)


def _mx_matches(mechanism: _Mechanism, domain: str, ctx: _Ctx, depth: int) -> bool:
    target = _target_name(mechanism.domain_spec, domain, ctx)
    ctx.budget.charge(depth, mechanism.original)
    exchanges = ctx.lookup.mx(target)  # type: ignore[attr-defined]
    ctx.budget.note_query(depth, f"MX {target}", found=bool(exchanges))
    if len(exchanges) > _MX_LIMIT:
        raise PermError(f"mx mechanism returned more than {_MX_LIMIT} MX records for {target}")
    prefix = mechanism.ip4_prefix if ctx.ip.version == 4 else mechanism.ip6_prefix
    if prefix is None:
        prefix = 32 if ctx.ip.version == 4 else 128
    family = "A" if ctx.ip.version == 4 else "AAAA"
    ctx.note(depth, f"{mechanism.original}: MX {target} -> {exchanges or 'none'}")
    for _preference, host in sorted(exchanges, key=lambda item: (item[0], item[1])):
        host_name = normalize_name(host)
        if ctx.ip.version == 4:
            addresses = ctx.lookup.a(host_name)  # type: ignore[attr-defined]
        else:
            addresses = ctx.lookup.aaaa(host_name)  # type: ignore[attr-defined]
        ctx.budget.note_query(depth, f"{family} {host_name}", found=bool(addresses))
        ctx.note(depth, f"{mechanism.original}: {family} {host_name} -> {addresses or 'none'}")
        if _addresses_match(ctx.ip, addresses, prefix):
            return True
    return False


def _exists_matches(mechanism: _Mechanism, domain: str, ctx: _Ctx, depth: int) -> bool:
    assert mechanism.domain_spec is not None
    target = _expand_domain(mechanism.domain_spec, ctx.macros(domain))
    ctx.budget.charge(depth, f"{mechanism.original} -> {target}")
    addresses = ctx.lookup.a(target)  # type: ignore[attr-defined]
    ctx.budget.note_query(depth, f"A {target}", found=bool(addresses))
    matched = bool(addresses)
    ctx.note(
        depth,
        f"{mechanism.original}: A {target} -> {addresses or 'none'} -> {'match' if matched else 'no match'}",
    )
    return matched


def _include_matches(mechanism: _Mechanism, domain: str, ctx: _Ctx, depth: int) -> bool:
    assert mechanism.domain_spec is not None
    target = _expand_domain(mechanism.domain_spec, ctx.macros(domain))
    ctx.budget.charge(depth, f"{mechanism.original} -> {target}")
    if not _valid_multilabel(target):
        raise PermError(f"include target {target} is malformed")
    ctx.note(depth, f"{mechanism.original}: recursive check of {target}")
    outcome = _check_host(target, ctx, depth + 1, count_void=True, apply_exp=False)
    if outcome.result == "pass":
        ctx.note(depth, f"{mechanism.original}: recursive pass -> match")
        return True
    if outcome.result == "none":
        raise PermError(f"included domain {target} has no SPF record")
    if outcome.result in {"fail", "softfail", "neutral"}:
        ctx.note(depth, f"{mechanism.original}: recursive {outcome.result} -> no match")
        return False
    raise PermError(f"include {target} returned {outcome.result}")


def _target_name(spec: str | None, domain: str, ctx: _Ctx) -> str:
    if spec is None or spec == "":
        target = domain
    else:
        target = _expand_domain(spec, ctx.macros(domain))
    if not _valid_multilabel(target):
        raise PermError(f"invalid target name {target!r}")
    return target


def _expand_domain(spec: str, ctx: MacroContext) -> str:
    expanded = expand_macros(spec, ctx, allow_exp_only=False) if spec else ctx.domain
    expanded = expanded.strip()
    if expanded.endswith("."):
        expanded = expanded[:-1]
    expanded = _truncate_domain(expanded.lower())
    if not _valid_multilabel(expanded):
        raise PermError(f"invalid domain after macro expansion: {expanded!r}")
    return expanded


def _addresses_match(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    addresses: list[str],
    prefix: int,
) -> bool:
    for item in addresses:
        try:
            addr = ipaddress.ip_address(item)
        except ValueError:
            continue
        if addr.version != ip.version:
            continue
        network = ipaddress.ip_network(f"{addr}/{prefix}", strict=False)
        if ip in network:
            return True
    return False


def _fetch_exp(spec: str, domain: str, ctx: _Ctx, depth: int) -> str | None:
    """Best-effort explanation lookup. Failures leave the SPF result unchanged."""

    try:
        target = _expand_domain(spec, ctx.macros(domain))
        txts = ctx.lookup.txt(target)  # type: ignore[attr-defined]
    except (PermError, TempError, OSError, UnicodeError, ValueError):
        return None
    if len(txts) != 1:
        return None
    try:
        expanded = expand_macros(txts[0], ctx.macros(domain), allow_exp_only=True)
    except PermError:
        return None
    if any(ord(char) > 127 for char in expanded):
        return None
    if len(expanded) > 450:
        expanded = expanded[:450]
    ctx.note(depth, f"exp={target}: {expanded}")
    return expanded


def _parse_record(record: str) -> _Parsed:
    text = _normalize_record(record)
    if text != "v=spf1" and not text.startswith("v=spf1 "):
        raise PermError(f"invalid SPF record: {record!r}")
    body = text[6:].strip()
    tokens = [token for token in body.split(" ") if token] if body else []
    parsed = _Parsed(mechanisms=[])
    seen_modifiers: set[str] = set()
    for token in tokens:
        explicit = token[0] in "+-~?"
        qualifier = token[0] if explicit else "+"
        body_token = token[1:] if explicit else token
        if not body_token:
            raise PermError(f"invalid SPF term {token!r}")
        if _is_modifier(body_token):
            if explicit:
                raise PermError(f"modifier cannot have a qualifier: {token}")
            name, value = _split_modifier(body_token)
            if name in {"redirect", "exp"}:
                if name in seen_modifiers:
                    raise PermError(f"{name}= appears more than once")
                seen_modifiers.add(name)
                if not value:
                    raise PermError(f"{name} has an empty domain-spec")
                _validate_macros(value, allow_exp_only=False)
                if name == "redirect":
                    parsed.redirect = value
                    parsed.redirect_original = token
                else:
                    parsed.exp = value
            else:
                if value:
                    _validate_macros(value, allow_exp_only=False)
            continue
        mechanism = _parse_mechanism(qualifier, body_token, token)
        parsed.mechanisms.append(mechanism)
    return parsed


def _is_modifier(body: str) -> bool:
    eq = _first_unbraced(body, "=")
    if eq is None:
        return False
    colon = _first_unbraced(body, ":")
    slash = _first_unbraced(body, "/")
    earlier = [index for index in (colon, slash) if index is not None]
    return not earlier or eq < min(earlier)


def _split_modifier(body: str) -> tuple[str, str]:
    eq = _first_unbraced(body, "=")
    assert eq is not None
    name = body[:eq]
    value = body[eq + 1 :]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_./-]*", name):
        raise PermError(f"invalid modifier name {name!r}")
    return name.lower(), value


def _parse_mechanism(qualifier: str, body: str, original: str) -> _Mechanism:
    match = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*)(.*)", body)
    if not match:
        raise PermError(f"invalid SPF term {original!r}")
    name = match.group(1).lower()
    argument = match.group(2)
    if name not in _MECHANISMS:
        raise PermError(f"unknown mechanism {name}")
    mechanism = _Mechanism(qualifier=qualifier, name=name, argument=argument, original=original)
    if name == "all":
        if argument:
            raise PermError(f"all does not take an argument: {original}")
        return mechanism
    if name == "ptr":
        spec = _optional_domain_spec(argument, original)
        if spec:
            _validate_macros(spec, allow_exp_only=False)
        mechanism.domain_spec = spec
        return mechanism
    if name in {"include", "exists"}:
        if not argument.startswith(":") or argument == ":":
            raise PermError(f"{name} requires a domain-spec: {original}")
        if _first_unbraced(argument[1:], "/") is not None:
            raise PermError(f"{name} does not take a CIDR length: {original}")
        spec = argument[1:]
        _validate_macros(spec, allow_exp_only=False)
        mechanism.domain_spec = spec
        return mechanism
    if name in {"ip4", "ip6"}:
        mechanism.network = _parse_ip_mechanism(name, argument, original)
        return mechanism
    # a and mx
    spec, ip4_prefix, ip6_prefix = _split_domain_and_cidr(argument, original)
    if spec:
        _validate_macros(spec, allow_exp_only=False)
    _check_prefix(ip4_prefix, 32, original)
    _check_prefix(ip6_prefix, 128, original)
    mechanism.domain_spec = spec
    mechanism.ip4_prefix = ip4_prefix
    mechanism.ip6_prefix = ip6_prefix
    return mechanism


def _optional_domain_spec(argument: str, original: str) -> str | None:
    if not argument:
        return None
    if not argument.startswith(":"):
        raise PermError(f"invalid domain-spec in {original}")
    return argument[1:]


def _split_domain_and_cidr(argument: str, original: str) -> tuple[str | None, int | None, int | None]:
    if not argument:
        return None, None, None
    if argument.startswith(":"):
        rest = argument[1:]
    elif argument.startswith("/"):
        rest = argument
    else:
        raise PermError(f"invalid mechanism argument in {original}")
    cidr_at = _first_unbraced(rest, "/")
    if cidr_at is None:
        return (rest or None), None, None
    domain = rest[:cidr_at]
    cidr = rest[cidr_at:]
    match = re.fullmatch(r"(?:/(\d+))?//(\d+)|/(\d+)", cidr)
    if not match:
        raise PermError(f"invalid CIDR length in {original}")
    if match.group(3) is not None:
        ip4: str | None = match.group(3)
        ip6: str | None = None
    else:
        ip4 = match.group(1)
        ip6 = match.group(2)
    return (domain or None), _prefix_value(ip4, original), _prefix_value(ip6, original)


def _prefix_value(text: str | None, original: str) -> int | None:
    if text is None:
        return None
    if not text.isdigit() or (len(text) > 1 and text.startswith("0")):
        raise PermError(f"invalid CIDR length in {original}")
    return int(text)


def _check_prefix(prefix: int | None, limit: int, original: str) -> None:
    if prefix is None:
        return
    if prefix < 0 or prefix > limit:
        raise PermError(f"CIDR length {prefix} is outside 0-{limit} in {original}")


def _parse_ip_mechanism(name: str, argument: str, original: str) -> ipaddress._BaseNetwork:
    if not argument.startswith(":") or argument == ":":
        raise PermError(f"{name} requires an address: {original}")
    spec = argument[1:]
    if name == "ip4":
        addr_text, prefix = _split_prefix(spec, 32, original)
        addr = _parse_strict_ipv4(addr_text)
        if prefix < 0 or prefix > 32:
            raise PermError(f"ip4 prefix {prefix} is outside 0-32")
        return ipaddress.ip_network(f"{addr}/{prefix}", strict=False)
    addr_text, prefix = _split_prefix(spec, 128, original)
    try:
        addr6 = ipaddress.IPv6Address(addr_text)
    except ValueError as exc:
        raise PermError(f"invalid ip6 address {addr_text}") from exc
    if prefix < 0 or prefix > 128:
        raise PermError(f"ip6 prefix {prefix} is outside 0-128")
    return ipaddress.ip_network(f"{addr6}/{prefix}", strict=False)


def _split_prefix(spec: str, default: int, original: str) -> tuple[str, int]:
    slash = spec.rfind("/")
    if slash == -1:
        return spec, default
    addr = spec[:slash]
    prefix_text = spec[slash + 1 :]
    if not prefix_text.isdigit() or (len(prefix_text) > 1 and prefix_text.startswith("0")):
        raise PermError(f"invalid CIDR length in {original}")
    return addr, int(prefix_text)


def _parse_strict_ipv4(addr: str) -> ipaddress.IPv4Address:
    parts = addr.split(".")
    if len(parts) != 4:
        raise PermError(f"invalid ip4 address {addr}")
    numbers: list[str] = []
    for part in parts:
        if not part.isdigit() or (len(part) > 1 and part.startswith("0")) or int(part) > 255:
            raise PermError(f"invalid ip4 address {addr}")
        numbers.append(str(int(part)))
    return ipaddress.IPv4Address(".".join(numbers))


def _first_unbraced(text: str, char: str) -> int | None:
    depth = 0
    index = 0
    while index < len(text):
        if text.startswith("%{", index):
            depth += 1
            index += 2
            continue
        if text[index] == "}" and depth:
            depth -= 1
            index += 1
            continue
        if text[index] == char and depth == 0:
            return index
        index += 1
    return None


def _validate_macros(text: str, *, allow_exp_only: bool) -> None:
    _expand(text, ctx=None, allow_exp_only=allow_exp_only)


def _expand(text: str, ctx: MacroContext | None, *, allow_exp_only: bool) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] != "%":
            out.append(text[index])
            index += 1
            continue
        if index + 1 >= len(text):
            raise PermError("truncated macro at end of string")
        nxt = text[index + 1]
        if nxt == "%":
            out.append("%")
            index += 2
            continue
        if nxt == "_":
            out.append(" ")
            index += 2
            continue
        if nxt == "-":
            out.append("%20")
            index += 2
            continue
        if nxt != "{":
            raise PermError(f"invalid macro %{nxt}")
        end = text.find("}", index + 2)
        if end < 0:
            raise PermError("unclosed macro")
        out.append(_expand_one(text[index + 2 : end], ctx, allow_exp_only=allow_exp_only))
        index = end + 1
    return "".join(out)


def _expand_one(body: str, ctx: MacroContext | None, *, allow_exp_only: bool) -> str:
    match = re.fullmatch(r"([A-Za-z])(\d*)(r?)(.*)", body)
    if not match:
        raise PermError(f"invalid macro %{{{body}}}")
    letter, digits, reverse, delimiters = match.groups()
    if any(char not in _DELIMITERS for char in delimiters):
        raise PermError(f"invalid macro delimiter in %{{{body}}}")
    if digits and int(digits) == 0:
        raise PermError("macro digit transformer must be nonzero")
    lower = letter.lower()
    allowed = set(_MACRO_LETTERS)
    if allow_exp_only:
        allowed |= _EXP_ONLY_LETTERS
    if lower not in allowed:
        if lower in _EXP_ONLY_LETTERS and not allow_exp_only:
            raise PermError(f"macro %{{{letter}}} is only allowed in exp text")
        raise PermError(f"unknown macro letter {letter}")
    if ctx is None:
        return ""
    value = _macro_value(lower, ctx)
    parts = _split_macro(value, delimiters or ".")
    if reverse:
        parts.reverse()
    if digits:
        parts = parts[-int(digits) :]
    transformed = ".".join(parts)
    if letter.isupper():
        transformed = _url_escape(transformed)
    return transformed


def _split_macro(value: str, delimiters: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    for char in value:
        if char in delimiters:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _macro_value(letter: str, ctx: MacroContext) -> str:
    if letter == "s":
        return ctx.sender
    if letter == "l":
        return ctx.local
    if letter == "o":
        return ctx.sender_domain
    if letter == "d":
        return ctx.domain
    if letter == "i":
        return _macro_ip_i(ctx.ip)
    if letter == "p":
        # PTR validation is not implemented; RFC 7208 uses "unknown" then.
        return "unknown"
    if letter == "v":
        return "in-addr" if ctx.ip.version == 4 else "ip6"
    if letter == "h":
        return ctx.helo or "unknown"
    if letter == "c":
        return str(ctx.ip)
    if letter == "r":
        return ctx.receiver or "unknown"
    if letter == "t":
        return str(ctx.timestamp)
    raise PermError(f"unknown macro letter {letter}")


def _macro_ip_i(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    exploded = ip.exploded.replace(":", "")
    return ".".join(exploded)


def _url_escape(text: str) -> str:
    out: list[str] = []
    for char in text:
        if char.isascii() and (char.isalnum() or char in "-._~"):
            out.append(char)
        else:
            for byte in char.encode("utf-8"):
                out.append(f"%{byte:02X}")
    return "".join(out)
