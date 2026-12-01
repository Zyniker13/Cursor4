"""Errors raised while reading a lockfile."""

from __future__ import annotations


class LockfileError(Exception):
    """The path is not a supported lockfile, or its contents are invalid."""


class UnsupportedLockfile(LockfileError):
    """A known ecosystem or revision that this version does not parse."""
