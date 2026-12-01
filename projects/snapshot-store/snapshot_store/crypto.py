"""AES-256-GCM envelopes and scrypt key derivation."""

from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from snapshot_store.errors import IntegrityError, SnapshotError

NONCE_LEN = 12
TAG_LEN = 16
KEY_LEN = 32
# Interactive parameters: 16 MiB memory, one scrypt pass. Recorded in the header.
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1


def random_key() -> bytes:
    return os.urandom(KEY_LEN)


def seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """Return nonce || ciphertext || tag."""
    _require_key(key)
    nonce = os.urandom(NONCE_LEN)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return nonce + ciphertext


def unseal(key: bytes, blob: bytes, aad: bytes) -> bytes:
    _require_key(key)
    if len(blob) < NONCE_LEN + TAG_LEN:
        raise IntegrityError("ciphertext is truncated")
    nonce = blob[:NONCE_LEN]
    ciphertext = blob[NONCE_LEN:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise IntegrityError("ciphertext failed authentication") from exc


def derive_scrypt(
    password: bytes,
    salt: bytes,
    *,
    n: int = SCRYPT_N,
    r: int = SCRYPT_R,
    p: int = SCRYPT_P,
    length: int = KEY_LEN,
) -> bytes:
    if not isinstance(password, (bytes, bytearray)) or len(password) == 0:
        raise SnapshotError("passphrase is empty")
    if not isinstance(salt, (bytes, bytearray)) or not (8 <= len(salt) <= 64):
        raise SnapshotError("invalid scrypt salt")
    kdf = Scrypt(salt=bytes(salt), length=length, n=n, r=r, p=p)
    return kdf.derive(bytes(password))


def _require_key(key: bytes) -> None:
    if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_LEN:
        raise SnapshotError("store key must be 32 bytes")
