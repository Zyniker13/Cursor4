"""DKIM verification (RFC 6376) against an injected DNS resolver.

Supported algorithms are ``rsa-sha256``, ``rsa-sha1``, and ``ed25519-sha256``
(RFC 8463). Ed25519 signs the header material directly; SHA-256 is the body
hash, matching PureEdDSA. Header and body canonicalization implement both
``simple`` and ``relaxed``.

The DKIM-Signature field is hashed with its ``b=`` value, including the
whitespace around that value, deleted, and without a trailing CRLF
(RFC 6376 section 3.7). A listed header that is not in the message contributes
the empty string so oversigning works. ``From`` must appear in ``h=``.
"""

from __future__ import annotations

import base64
import hashlib
import re
import time
from dataclasses import asdict, dataclass, field

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers

from mailauth.dns import ensure_lookup, normalize_name
from mailauth.errors import TempError
from mailauth.message import Header, ParsedMessage, normalize_newlines, parse_message

_B_VALUE = re.compile(
    br"(^|;)([ \t]*(?:\r\n[ \t]+)*[Bb][ \t]*(?:\r\n[ \t]+)*=)"
    br"(?:(?:[ \t]|\r\n[ \t]+)*[A-Za-z0-9+/=]+)*[ \t]*"
)
_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_WS_TAGS_SIG = {"b", "bh"}
_WS_TAGS_KEY = {"p"}


class DkimFail(Exception):
    """Permanent failure of one DKIM signature."""

    def __init__(self, decided_by: str, explanation: str | None = None):
        super().__init__(explanation or decided_by)
        self.decided_by = decided_by
        self.explanation = explanation or decided_by


@dataclass
class DkimResult:
    """Outcome of one DKIM-Signature header."""

    result: str
    decided_by: str
    explanation: str
    domain: str | None = None
    selector: str | None = None
    algorithm: str | None = None
    canonicalization: str | None = None
    identity: str | None = None
    body_length: int | None = None
    testing_mode: bool = False
    covers_from: bool = False
    steps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def dkim_verify(message: bytes | str, lookup) -> list[DkimResult]:
    """Verify every DKIM-Signature on ``message``.

    Returns an empty list when the message has no DKIM-Signature field.
    Each signature is independent: one failure does not hide another pass.
    Results are ``pass``, ``fail`` (RFC 6376 PERMFAIL), or ``temperror``.
    """

    resolver = ensure_lookup(lookup)
    if isinstance(message, str):
        raw = message.encode("utf-8")
    else:
        raw = bytes(message)
    try:
        parsed = parse_message(raw)
    except Exception as exc:  # malformed input should still be reported
        return [
            DkimResult(
                result="fail",
                decided_by="message could not be parsed",
                explanation=f"message could not be parsed: {exc}",
                steps=[str(exc)],
            )
        ]
    signatures = parsed.headers_named("DKIM-Signature")
    return [_verify_one(parsed, header, resolver) for header in signatures]


def canonicalize_body(body: bytes, method: str) -> bytes:
    """Canonicalize a message body with ``simple`` or ``relaxed``."""

    data = normalize_newlines(body)
    if method == "simple":
        return _body_simple(data)
    if method == "relaxed":
        return _body_relaxed(data)
    raise ValueError(f"unknown body canonicalization {method}")


def hash_body(body: bytes, method: str, length: int | None, algorithm: str) -> bytes:
    """Hash the canonical body, truncated to ``length`` when ``l=`` is set."""

    canonical = canonicalize_body(body, method)
    if length is not None:
        canonical = canonical[:length]
    if algorithm == "sha256":
        return hashlib.sha256(canonical).digest()
    if algorithm == "sha1":
        return hashlib.sha1(canonical).digest()
    raise ValueError(f"unknown hash algorithm {algorithm}")


def canonicalize_header(header: Header, method: str) -> bytes:
    """Canonicalize one header field, including its trailing CRLF."""

    if method == "simple":
        raw = header.raw
        return raw if raw.endswith(b"\r\n") else raw + b"\r\n"
    if method == "relaxed":
        name = header.name.strip(b" \t").lower()
        unfolded = header.value.replace(b"\r\n", b"").replace(b"\n", b"").replace(b"\r", b"")
        collapsed = re.sub(br"[ \t]+", b" ", unfolded).strip(b" \t")
        return name + b":" + collapsed + b"\r\n"
    raise ValueError(f"unknown header canonicalization {method}")


def header_signing_bytes(
    headers: list[Header],
    names: list[str],
    method: str,
    *,
    skip: Header | None = None,
) -> bytes:
    """Canonical bytes of the headers named by ``h=``.

    Instances are taken from the bottom of the header block upward. A name
    with no remaining instance contributes the empty string (oversigning).
    """

    pools: dict[bytes, list[Header]] = {}
    for header in headers:
        if skip is not None and header is skip:
            continue
        pools.setdefault(header.name_key, []).append(header)
    chunks: list[bytes] = []
    for name in names:
        key = name.strip().lower().encode("ascii", errors="strict")
        pool = pools.get(key, [])
        if pool:
            chunks.append(canonicalize_header(pool.pop(), method))
        else:
            chunks.append(b"")
    return b"".join(chunks)


def delete_b_value(raw_header: bytes) -> bytes:
    """Delete the ``b=`` tag value and its surrounding whitespace.

    The ``b=`` tag itself remains, so simple and relaxed canonicalization
    still see the tag. ``bh=`` is left untouched. The header's terminating
    CRLF is preserved.
    """

    if raw_header.endswith(b"\r\n"):
        core, ending = raw_header[:-2], b"\r\n"
    else:
        core, ending = raw_header, b""
    colon = core.find(b":")
    if colon < 0:
        return raw_header
    name, value = core[: colon + 1], core[colon + 1 :]
    updated, count = _B_VALUE.subn(lambda match: match.group(1) + match.group(2), value, count=1)
    if count != 1:
        return raw_header
    return name + updated + ending


def build_signature_input(
    headers: list[Header],
    signed_names: list[str],
    signature_raw: bytes,
    header_canon: str,
    *,
    skip: Header | None = None,
) -> bytes:
    """Build the octet string that RSA or Ed25519 signs.

    The signature header is canonicalized after ``b=`` is emptied and is
    appended without a trailing CRLF.
    """

    selected = header_signing_bytes(headers, signed_names, header_canon, skip=skip)
    emptied = delete_b_value(signature_raw)
    signature_headers = _headers_from_raw(emptied)
    signature = canonicalize_header(signature_headers[0], header_canon)
    if signature.endswith(b"\r\n"):
        signature = signature[:-2]
    return selected + signature


def _headers_from_raw(raw: bytes) -> list[Header]:
    block = raw if raw.endswith(b"\r\n") else raw + b"\r\n"
    return parse_message(block + b"\r\n").headers


def _body_simple(body: bytes) -> bytes:
    if body == b"":
        return b"\r\n"
    if not body.endswith(b"\r\n"):
        body += b"\r\n"
    while body.endswith(b"\r\n\r\n"):
        body = body[:-2]
    return body


def _body_relaxed(body: bytes) -> bytes:
    # An empty body canonicalizes to the empty octet string, not CRLF.
    # RFC 6376 section 3.4.4 gives the SHA-256 of that null input.
    if body == b"":
        return b""
    if not body.endswith(b"\r\n"):
        body += b"\r\n"
    lines = body.split(b"\r\n")
    if lines and lines[-1] == b"":
        lines.pop()
    canonical = [re.sub(br"[ \t]+", b" ", line.rstrip(b" \t")) for line in lines]
    while canonical and canonical[-1] == b"":
        canonical.pop()
    if not canonical:
        return b""
    return b"\r\n".join(canonical) + b"\r\n"


def _verify_one(message: ParsedMessage, signature: Header, lookup) -> DkimResult:
    steps: list[str] = []
    info: dict[str, object] = {}
    try:
        return _verify_inner(message, signature, lookup, steps, info)
    except DkimFail as exc:
        return _failure("fail", exc.decided_by, exc.explanation, steps, info)
    except TempError as exc:
        return _failure("temperror", str(exc), str(exc), steps, info)
    except Exception as exc:
        return _failure(
            "fail",
            "signature verification error",
            f"{type(exc).__name__}: {exc}",
            steps,
            info,
        )


def _failure(result: str, decided_by: str, explanation: str, steps: list[str], info: dict) -> DkimResult:
    return DkimResult(
        result=result,
        decided_by=decided_by,
        explanation=explanation,
        domain=info.get("domain"),  # type: ignore[arg-type]
        selector=info.get("selector"),  # type: ignore[arg-type]
        algorithm=info.get("algorithm"),  # type: ignore[arg-type]
        canonicalization=info.get("canonicalization"),  # type: ignore[arg-type]
        identity=info.get("identity"),  # type: ignore[arg-type]
        body_length=info.get("body_length"),  # type: ignore[arg-type]
        testing_mode=bool(info.get("testing_mode", False)),
        covers_from=bool(info.get("covers_from", False)),
        steps=steps,
    )


def _verify_inner(message: ParsedMessage, signature: Header, lookup, steps: list[str], info: dict) -> DkimResult:
    try:
        value_text = signature.value.replace(b"\r\n", b"").replace(b"\n", b"").decode("ascii")
    except UnicodeDecodeError as exc:
        raise DkimFail("signature is not ASCII") from exc
    tags = _parse_tags(value_text, ws_tags=_WS_TAGS_SIG)
    missing = [name for name in ("v", "a", "b", "bh", "d", "h", "s") if name not in tags]
    if missing:
        raise DkimFail("signature missing required tag", f"missing {', '.join(missing)}")
    if tags["v"] != "1":
        raise DkimFail("incompatible version", f"v={tags['v']} is not 1")
    algorithm = tags["a"].strip().lower()
    hash_name = _hash_name(algorithm)
    domain = normalize_name(tags["d"])
    selector = normalize_name(tags["s"])
    if not domain or not selector:
        raise DkimFail("invalid domain or selector")
    info["domain"] = domain
    info["selector"] = selector
    info["algorithm"] = algorithm
    header_canon, body_canon = _parse_canon(tags.get("c", "simple/simple"))
    info["canonicalization"] = f"{header_canon}/{body_canon}"
    names = _parse_h(tags["h"])
    covers_from = any(name.lower() == "from" for name in names)
    info["covers_from"] = covers_from
    if not covers_from:
        raise DkimFail("From field not signed")
    identity, identity_domain = _parse_identity(tags.get("i"), domain)
    info["identity"] = identity
    query = tags.get("q", "dns/txt")
    methods = [part.strip().lower() for part in query.split(":") if part.strip()]
    if "dns/txt" not in methods:
        raise DkimFail("unsupported query method", f"q={query}")
    body_length = _parse_length(tags.get("l"))
    info["body_length"] = body_length
    _check_times(tags.get("t"), tags.get("x"))
    steps.append(
        f"DKIM-Signature a={algorithm} c={header_canon}/{body_canon} d={domain} s={selector} h={':'.join(names)}"
    )
    if body_length is not None:
        steps.append(f"l={body_length}; only the first {body_length} canonical body octets are signed")
    canonical_body = canonicalize_body(message.body, body_canon)
    hashed_len = len(canonical_body) if body_length is None else min(body_length, len(canonical_body))
    steps.append(f"canonical {body_canon} body is {len(canonical_body)} octets; hashing {hashed_len}")
    actual_bh = hash_body(message.body, body_canon, body_length, hash_name)
    try:
        expected_bh = _b64decode(tags["bh"])
    except Exception as exc:
        raise DkimFail("body hash is not valid base64") from exc
    if actual_bh != expected_bh:
        steps.append("bh= does not match the canonical body")
        raise DkimFail(
            "body hash mismatch",
            f"bh= does not match the {body_canon} {hash_name} body hash",
        )
    steps.append("bh= matches the canonical body")
    signed = build_signature_input(message.headers, names, signature.raw, header_canon, skip=signature)
    steps.append(f"signed header material is {len(signed)} octets")
    try:
        signature_bytes = _b64decode(tags["b"])
    except Exception as exc:
        raise DkimFail("signature is not valid base64") from exc
    query_name = f"{selector}._domainkey.{domain}"
    steps.append(f"public key query {query_name}")
    try:
        txts = lookup.txt(query_name)
    except TempError as exc:
        raise TempError(f"temporary DNS failure for {query_name}: {exc}") from exc
    key_tags, testing = _select_key(txts, algorithm, hash_name, identity_domain, domain)
    info["testing_mode"] = testing
    if testing:
        steps.append("key flag t=y (testing); cryptographic result is still reported")
    public_key = _load_public_key(key_tags["p"], _key_type(algorithm))
    try:
        _verify_crypto(public_key, algorithm, signature_bytes, signed)
    except InvalidSignature as exc:
        steps.append(f"{algorithm} signature did not verify with {query_name}")
        raise DkimFail(
            "signature did not verify",
            f"{algorithm} signature did not verify with {query_name}",
        ) from exc
    except UnsupportedAlgorithm as exc:
        raise DkimFail(f"unsupported algorithm {algorithm}") from exc
    decided = f"{algorithm} signature verified for s={selector} d={domain}"
    steps.append(decided)
    explanation = (
        f"{algorithm} signature verified with {query_name} "
        f"({header_canon}/{body_canon} canonicalization)."
    )
    if body_length is not None:
        explanation += f" Body length limit l={body_length} leaves the rest of the body unsigned."
    return DkimResult(
        result="pass",
        decided_by=decided,
        explanation=explanation,
        domain=domain,
        selector=selector,
        algorithm=algorithm,
        canonicalization=f"{header_canon}/{body_canon}",
        identity=identity,
        body_length=body_length,
        testing_mode=testing,
        covers_from=True,
        steps=steps,
    )


def _parse_tags(value: str, *, ws_tags: set[str]) -> dict[str, str]:
    tags: dict[str, str] = {}
    for part in value.split(";"):
        piece = part.strip()
        if not piece:
            continue
        if "=" not in piece:
            raise DkimFail("invalid tag list", f"tag {piece!r} has no '='")
        name, raw_value = piece.split("=", 1)
        name = name.strip().lower()
        if not _TAG_NAME.fullmatch(name):
            raise DkimFail("invalid tag name", f"invalid tag name {name!r}")
        if name in tags:
            raise DkimFail(f"duplicate tag {name}")
        text = raw_value.strip()
        if name in ws_tags:
            text = re.sub(r"\s+", "", text)
        tags[name] = text
    return tags


def _hash_name(algorithm: str) -> str:
    if algorithm == "rsa-sha256":
        return "sha256"
    if algorithm == "rsa-sha1":
        return "sha1"
    if algorithm == "ed25519-sha256":
        return "sha256"
    raise DkimFail(f"unsupported algorithm {algorithm}")


def _key_type(algorithm: str) -> str:
    if algorithm.startswith("rsa-"):
        return "rsa"
    if algorithm.startswith("ed25519-"):
        return "ed25519"
    raise DkimFail(f"unsupported algorithm {algorithm}")


def _parse_canon(value: str) -> tuple[str, str]:
    text = value.strip().lower()
    parts = [part.strip() for part in text.split("/")] if text else ["simple"]
    if len(parts) == 1:
        header, body = parts[0], "simple"
    elif len(parts) == 2:
        header, body = parts
    else:
        raise DkimFail("invalid canonicalization", f"c={value}")
    if header not in {"simple", "relaxed"} or body not in {"simple", "relaxed"}:
        raise DkimFail("unsupported canonicalization", f"c={value}")
    return header, body


def _parse_h(value: str) -> list[str]:
    names = [part.strip() for part in value.split(":")]
    if not names or any(not name for name in names):
        raise DkimFail("invalid h= tag")
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9-]+", name):
            raise DkimFail("invalid h= tag", f"invalid signed header {name!r}")
    return names


def _parse_identity(identity: str | None, domain: str) -> tuple[str, str]:
    if identity is None or identity == "":
        return f"@{domain}", domain
    text = identity.strip()
    if text.startswith("@"):
        ident_domain = normalize_name(text[1:])
    elif "@" in text:
        ident_domain = normalize_name(text.rsplit("@", 1)[1])
    else:
        raise DkimFail("invalid i= tag")
    if not ident_domain or not _is_parent_or_equal(ident_domain, domain):
        raise DkimFail(
            "domain mismatch",
            f"i= domain {ident_domain} is not {domain} or a subdomain of it",
        )
    return text, ident_domain


def _is_parent_or_equal(child: str, parent: str) -> bool:
    child = child.lower().rstrip(".")
    parent = parent.lower().rstrip(".")
    return child == parent or child.endswith("." + parent)


def _parse_length(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.isdigit():
        raise DkimFail("invalid body length", f"l={value}")
    return int(value)


def _check_times(timestamp: str | None, expires: str | None) -> None:
    now = time.time()
    signed_at: int | None = None
    if timestamp is not None:
        if not timestamp.isdigit():
            raise DkimFail("invalid timestamp")
        signed_at = int(timestamp)
        if signed_at > now:
            raise DkimFail("signature timestamp is in the future")
    if expires is not None:
        if not expires.isdigit():
            raise DkimFail("invalid expiration")
        expiry = int(expires)
        if signed_at is not None and signed_at > expiry:
            raise DkimFail("signature timestamp is later than expiration")
        if now > expiry:
            raise DkimFail("signature expired")


def _select_key(
    txts: list[str],
    algorithm: str,
    hash_name: str,
    identity_domain: str,
    domain: str,
) -> tuple[dict[str, str], bool]:
    candidates: list[dict[str, str]] = []
    for text in txts:
        try:
            tags = _parse_tags(text, ws_tags=_WS_TAGS_KEY)
        except DkimFail:
            continue
        if "v" in tags and tags["v"] != "DKIM1":
            continue
        if "p" in tags or tags.get("v") == "DKIM1":
            candidates.append(tags)
    if not candidates:
        if not txts:
            raise DkimFail("no key for signature")
        raise DkimFail("key syntax error", "TXT records at the selector are not DKIM keys")
    if len(candidates) > 1:
        raise DkimFail("multiple key records")
    tags = candidates[0]
    if "p" not in tags:
        raise DkimFail("key syntax error", "DKIM key record has no p= tag")
    if tags["p"] == "":
        raise DkimFail("key revoked", "p= is empty; this key has been revoked")
    key_type = tags.get("k", "rsa").strip().lower()
    if key_type != _key_type(algorithm):
        raise DkimFail(
            "inappropriate key algorithm",
            f"signature algorithm {algorithm} does not match key type k={key_type}",
        )
    if "h" in tags:
        allowed = {part.strip().lower() for part in tags["h"].split(":") if part.strip()}
        if hash_name not in allowed:
            raise DkimFail(
                "inappropriate hash algorithm",
                f"key accepts {tags['h']}, not {hash_name}",
            )
    if "s" in tags:
        services = {part.strip().lower() for part in tags["s"].split(":") if part.strip()}
        if "*" not in services and "email" not in services:
            raise DkimFail("key not valid for email", f"key service type s={tags['s']}")
    flags = {part.strip().lower() for part in tags.get("t", "").split(":") if part.strip()}
    if "s" in flags and identity_domain.lower() != domain.lower():
        raise DkimFail(
            "strict key flag t=s rejects subdomain i=",
            f"t=s requires i= domain {identity_domain} to equal d={domain}",
        )
    return tags, "y" in flags


def _load_public_key(p_b64: str, key_type: str):
    try:
        raw = _b64decode(p_b64)
    except Exception as exc:
        raise DkimFail("key syntax error", "p= is not valid base64") from exc
    if key_type == "ed25519":
        if len(raw) == 32:
            return ed25519.Ed25519PublicKey.from_public_bytes(raw)
        try:
            key = serialization.load_der_public_key(raw)
        except Exception as exc:
            raise DkimFail("key syntax error", "ed25519 p= is not a raw key or SPKI") from exc
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise DkimFail("inappropriate key algorithm", "p= is not an ed25519 key")
        return key
    try:
        key = serialization.load_der_public_key(raw)
    except Exception:
        try:
            key = _load_pkcs1_rsa_public_key(raw)
        except Exception as exc:
            raise DkimFail("key syntax error", "p= is not an RSA public key") from exc
    if not isinstance(key, rsa.RSAPublicKey):
        raise DkimFail("inappropriate key algorithm", "p= is not an RSA public key")
    return key


def _load_pkcs1_rsa_public_key(der: bytes):
    """Load a PKCS#1 RSAPublicKey, which some DKIM publishers still use."""

    if not der or der[0] != 0x30:
        raise ValueError("PKCS#1 key is not a SEQUENCE")
    seq_len, index = _read_asn1_length(der, 1)
    if index + seq_len > len(der):
        raise ValueError("truncated PKCS#1 key")

    def read_int(position: int) -> tuple[int, int]:
        if der[position] != 0x02:
            raise ValueError("expected INTEGER")
        length, position = _read_asn1_length(der, position + 1)
        blob = der[position : position + length]
        if not blob:
            raise ValueError("empty INTEGER")
        return int.from_bytes(blob, "big"), position + length

    modulus, index = read_int(index)
    exponent, _index = read_int(index)
    return RSAPublicNumbers(exponent, modulus).public_key()


def _read_asn1_length(data: bytes, index: int) -> tuple[int, int]:
    if index >= len(data):
        raise ValueError("truncated ASN.1")
    length = data[index]
    index += 1
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or index + count > len(data):
            raise ValueError("bad ASN.1 length")
        length = int.from_bytes(data[index : index + count], "big")
        index += count
    return length, index


def _verify_crypto(key, algorithm: str, signature: bytes, data: bytes) -> None:
    if algorithm == "rsa-sha256":
        key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        return
    if algorithm == "rsa-sha1":
        key.verify(signature, data, padding.PKCS1v15(), hashes.SHA1())
        return
    if algorithm == "ed25519-sha256":
        key.verify(signature, data)
        return
    raise DkimFail(f"unsupported algorithm {algorithm}")


def _b64decode(text: str) -> bytes:
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return b""
    pad = "=" * ((-len(compact)) % 4)
    return base64.b64decode(compact + pad, validate=False)
