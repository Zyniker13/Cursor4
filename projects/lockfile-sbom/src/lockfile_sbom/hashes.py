"""Map lockfile digests onto CycloneDX 1.6 hashes.

CycloneDX ``hash-content`` is hexadecimal and must be 32, 40, 64, 96, or 128
characters. npm integrity strings and go.sum ``h1`` values are base64, so they
are decoded and re-encoded as lowercase hex. Cargo checksums and pip
``--hash`` values are already hex and are lowercased.

Unmapped algorithms and digests of the wrong length are omitted. Callers pass
a ``warnings`` list that receives a human-readable reason.
"""

from __future__ import annotations

import base64
import binascii

from lockfile_sbom.model import HashDigest

# Hex length required by the CycloneDX 1.6 hash-content pattern.
_HEX_LENGTH = {
    "MD5": 32,
    "SHA-1": 40,
    "SHA-256": 64,
    "SHA-384": 96,
    "SHA-512": 128,
}

# Subresource Integrity names used by npm ``integrity``.
_SRI_ALGORITHMS = {
    "sha1": "SHA-1",
    "sha256": "SHA-256",
    "sha384": "SHA-384",
    "sha512": "SHA-512",
}

# Hex digest names used by pip ``--hash`` and accepted for Cargo checksums.
_HEX_ALGORITHMS = {
    "md5": "MD5",
    "sha1": "SHA-1",
    "sha256": "SHA-256",
    "sha384": "SHA-384",
    "sha512": "SHA-512",
}


def _b64decode(data: str) -> bytes | None:
    stripped = data.strip()
    padded = stripped + "=" * (-len(stripped) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        pass
    try:
        return base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError):
        return None


def from_bytes(alg: str, raw: bytes) -> HashDigest | None:
    """Build a hash when ``raw`` is exactly the digest length for ``alg``."""

    expected = _HEX_LENGTH.get(alg)
    if expected is None or len(raw) * 2 != expected:
        return None
    return HashDigest(alg, raw.hex())


def parse_sri(integrity: str, *, subject: str, warnings: list[str]) -> list[HashDigest]:
    """Parse an npm integrity string. Several space-separated tokens are allowed."""

    found: list[HashDigest] = []
    seen: set[str] = set()
    for token in integrity.split():
        algorithm, separator, payload = token.partition("-")
        if not separator or not payload:
            warnings.append(f"{subject}: integrity token {token!r} is not algorithm-base64")
            continue
        cyclonedx_alg = _SRI_ALGORITHMS.get(algorithm.lower())
        if cyclonedx_alg is None:
            warnings.append(
                f"{subject}: integrity algorithm {algorithm!r} is not mapped; hash omitted"
            )
            continue
        raw = _b64decode(payload)
        if raw is None:
            warnings.append(
                f"{subject}: integrity {algorithm} digest is not valid base64; hash omitted"
            )
            continue
        digest = from_bytes(cyclonedx_alg, raw)
        if digest is None:
            warnings.append(
                f"{subject}: integrity {algorithm} digest length does not match "
                f"{cyclonedx_alg}; hash omitted"
            )
            continue
        if digest.alg in seen:
            continue
        seen.add(digest.alg)
        found.append(digest)
    return found


def parse_hex_digest(
    value: str, *, algorithm: str, subject: str, warnings: list[str]
) -> HashDigest | None:
    """Parse a hexadecimal digest such as a Cargo checksum or a pip ``--hash``."""

    cyclonedx_alg = _HEX_ALGORITHMS.get(algorithm.lower())
    if cyclonedx_alg is None:
        warnings.append(
            f"{subject}: hash algorithm {algorithm!r} is not mapped; hash omitted"
        )
        return None
    content = value.strip().lower()
    expected = _HEX_LENGTH[cyclonedx_alg]
    if len(content) != expected or any(char not in "0123456789abcdef" for char in content):
        warnings.append(
            f"{subject}: {algorithm} hash is not {expected} hex characters; hash omitted"
        )
        return None
    return HashDigest(cyclonedx_alg, content)


def parse_go_hash(
    algorithm_version: str, payload: str, *, subject: str, warnings: list[str]
) -> HashDigest | None:
    """Parse a go.sum hash.

    Go prefixes the digest with ``h1:``. ``h1`` means SHA-256. The payload is
    standard base64 of that 32-byte digest (Go's Hash1 over the module). Later
    prefixes such as ``h2`` are not mapped.
    """

    if algorithm_version != "1":
        warnings.append(
            f"{subject}: go.sum hash algorithm h{algorithm_version} is not mapped; hash omitted"
        )
        return None
    raw = _b64decode(payload)
    if raw is None:
        warnings.append(f"{subject}: go.sum h1 digest is not valid base64; hash omitted")
        return None
    digest = from_bytes("SHA-256", raw)
    if digest is None:
        warnings.append(f"{subject}: go.sum h1 digest is not 32 bytes; hash omitted")
        return None
    return digest
