"""Errors raised by snapshot-store."""


class SnapshotError(Exception):
    """A repository or command failed in a way the operator can act on."""


class IntegrityError(SnapshotError):
    """Ciphertext, a plaintext hash, or a manifest did not verify."""
