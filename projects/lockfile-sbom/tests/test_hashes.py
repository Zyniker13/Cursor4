"""Direct coverage of the CycloneDX hash mapping."""

from __future__ import annotations

import base64
import hashlib

from lockfile_sbom.hashes import parse_go_hash, parse_hex_digest, parse_sri


def test_npm_sri_decodes_to_lowercase_hex() -> None:
    payload = b"lockfile-sbom hash fixture"
    digest = hashlib.sha512(payload).digest()
    integrity = "sha512-" + base64.b64encode(digest).decode()
    warnings: list[str] = []
    found = parse_sri(integrity, subject="pkg", warnings=warnings)
    assert warnings == []
    assert len(found) == 1
    assert found[0].alg == "SHA-512"
    assert found[0].content == digest.hex()
    assert len(found[0].content) == 128


def test_npm_sri_keeps_several_algorithms_and_skips_unknown() -> None:
    payload = b"multi"
    sha512 = hashlib.sha512(payload).digest()
    sha1 = hashlib.sha1(payload).digest()
    integrity = (
        "sha999-aaaa "
        f"sha512-{base64.b64encode(sha512).decode()} "
        f"sha1-{base64.b64encode(sha1).decode()}"
    )
    warnings: list[str] = []
    found = parse_sri(integrity, subject="pkg", warnings=warnings)
    assert [item.alg for item in found] == ["SHA-512", "SHA-1"]
    assert found[0].content == sha512.hex()
    assert found[1].content == sha1.hex()
    assert any("sha999" in warning for warning in warnings)


def test_cargo_checksum_is_lowercased_sha256() -> None:
    digest = hashlib.sha256(b"crate").hexdigest()
    warnings: list[str] = []
    found = parse_hex_digest(
        digest.upper(), algorithm="sha256", subject="crate", warnings=warnings
    )
    assert warnings == []
    assert found is not None
    assert found.alg == "SHA-256"
    assert found.content == digest


def test_short_hex_is_omitted() -> None:
    warnings: list[str] = []
    found = parse_hex_digest("abcd", algorithm="sha256", subject="crate", warnings=warnings)
    assert found is None
    assert warnings


def test_go_h1_is_sha256_and_other_prefixes_are_not_mapped() -> None:
    raw = hashlib.sha256(b"module").digest()
    warnings: list[str] = []
    found = parse_go_hash("1", base64.b64encode(raw).decode(), subject="mod", warnings=warnings)
    assert warnings == []
    assert found is not None
    assert found.alg == "SHA-256"
    assert found.content == raw.hex()

    skipped = parse_go_hash("2", "aaaa", subject="mod", warnings=warnings)
    assert skipped is None
    assert any("h2" in warning for warning in warnings)


def test_go_h1_wrong_length_is_omitted() -> None:
    warnings: list[str] = []
    found = parse_go_hash("1", "aaaa", subject="mod", warnings=warnings)
    assert found is None
    assert any("32 bytes" in warning for warning in warnings)
