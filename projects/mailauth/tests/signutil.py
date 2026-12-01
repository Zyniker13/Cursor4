"""Sign test fixtures. This is not a mail sender and is not part of the package API."""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from mailauth.dkim import build_signature_input, hash_body
from mailauth.message import parse_message


def rsa_keypair(bits: int = 2048):
    private = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    der = private.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private, base64.b64encode(der).decode("ascii")


def rsa_pkcs1_public(private) -> str:
    der = private.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.PKCS1,
    )
    return base64.b64encode(der).decode("ascii")


def ed25519_keypair():
    private = ed25519.Ed25519PrivateKey.generate()
    raw = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return private, base64.b64encode(raw).decode("ascii")


def unsigned_message(
    *,
    from_header: str = "Alice <alice@example.com>",
    subject: str = "Hello",
    body: bytes = b"Hello.\r\n",
    extra_headers: list[tuple[str, str]] | None = None,
) -> bytes:
    lines = [
        f"From: {from_header}",
        "To: Bob <bob@example.com>",
        f"Subject: {subject}",
        "Date: Tue, 01 Dec 2026 00:00:00 +0000",
    ]
    for name, value in extra_headers or []:
        lines.append(f"{name}: {value}")
    text = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
    return text + body


def _split_canon(canon: str) -> tuple[str, str]:
    parts = [part.strip().lower() for part in canon.split("/")]
    if len(parts) == 1:
        return parts[0], "simple"
    return parts[0], parts[1]


def _header_names(parsed, signed_headers: list[str] | None) -> list[str]:
    if signed_headers is not None:
        return [name.strip().lower() for name in signed_headers]
    names: list[str] = []
    seen: set[str] = set()
    keys = [header.name_key.decode("ascii", errors="ignore") for header in parsed.headers]
    if "from" in keys:
        names.append("from")
        seen.add("from")
    for key in keys:
        if key and key not in seen and key != "dkim-signature":
            names.append(key)
            seen.add(key)
    return names


def sign_message(
    message: bytes,
    *,
    private_key,
    domain: str,
    selector: str,
    canon: str = "relaxed/relaxed",
    signed_headers: list[str] | None = None,
    algorithm: str = "rsa-sha256",
    body_length: int | None = None,
) -> bytes:
    """DKIM-sign ``message`` with the same canonicalization the verifier uses."""

    parsed = parse_message(message)
    names = _header_names(parsed, signed_headers)
    header_canon, body_canon = _split_canon(canon)
    hash_name = "sha1" if algorithm.endswith("-sha1") else "sha256"
    digest = hash_body(parsed.body, body_canon, body_length, hash_name)
    fields = [
        "v=1",
        f"a={algorithm}",
        f"c={header_canon}/{body_canon}",
        f"d={domain}",
        f"s={selector}",
        "h=" + ":".join(names),
        "bh=" + base64.b64encode(digest).decode("ascii"),
    ]
    if body_length is not None:
        fields.append(f"l={body_length}")
    fields.append("b=")
    raw_empty = b"DKIM-Signature: " + "; ".join(fields).encode("ascii") + b"\r\n"
    data = build_signature_input(parsed.headers, names, raw_empty, header_canon)
    if algorithm == "ed25519-sha256":
        signature = private_key.sign(data)
    elif algorithm == "rsa-sha1":
        signature = private_key.sign(data, padding.PKCS1v15(), hashes.SHA1())
    elif algorithm == "rsa-sha256":
        signature = private_key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    else:
        raise ValueError(algorithm)
    transmitted = raw_empty[:-2] + base64.b64encode(signature) + b"\r\n"
    head = b"".join(header.raw for header in parsed.headers)
    return transmitted + head + b"\r\n" + parsed.body


def key_record(public_b64: str, key_type: str = "rsa", **tags: str) -> str:
    pieces = ["v=DKIM1", f"k={key_type}", f"p={public_b64}"]
    for name, value in tags.items():
        pieces.append(f"{name}={value}")
    return "; ".join(pieces)
