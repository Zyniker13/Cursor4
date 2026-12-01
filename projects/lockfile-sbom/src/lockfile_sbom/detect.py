"""Decide which parser a lockfile path should use.

Filename wins over content. ``requirements.txt`` (and the usual
``requirements-*.txt`` / ``*-requirements.txt`` names) is never guessed from
an unrelated filename, because a ``name==version`` line is easy to trip over
by accident. npm, Cargo, and go.sum can also be recognized from their contents
when the filename is nonstandard.
"""

from __future__ import annotations

import json
import re

from lockfile_sbom.errors import UnsupportedLockfile

_REQUIREMENTS_NAME = re.compile(
    r"^(requirements([-_.][\w.-]+)?|[\w.-]+[-_]requirements)\.txt$"
)
_CARGO_PACKAGE = re.compile(r"(?m)^\[\[package\]\]\s*$")
_CARGO_NAME = re.compile(r"""(?m)^name\s*=\s*["']""")
_GO_SUM_LINE = re.compile(
    r"^\S+ \S+ [Hh][0-9]+:[A-Za-z0-9+/=_-]+\s*$"
)

# Ecosystems the contract explicitly defers. The CLI exits non-zero on these
# names instead of producing an empty or guessed document.
_DEFERRED = {
    "pnpm-lock.yaml": "pnpm-lock.yaml is deferred and is not parsed",
    "pnpm-lock.yml": "pnpm-lock.yaml is deferred and is not parsed",
    "poetry.lock": "poetry.lock is deferred and is not parsed",
    "uv.lock": "uv.lock is deferred and is not parsed",
    "pom.xml": "Maven POM files are deferred and are not parsed",
    "build.gradle": "Gradle build files are deferred and are not parsed",
    "build.gradle.kts": "Gradle build files are deferred and are not parsed",
}

_FORMAT_ALIASES = {
    "npm": "npm",
    "cargo": "cargo",
    "gosum": "gosum",
    "go.sum": "gosum",
    "requirements": "requirements",
    "requirements.txt": "requirements",
}


def normalize_format(name: str) -> str:
    """Map a ``--format`` value onto a parser key."""

    key = _FORMAT_ALIASES.get(name.strip().lower())
    if key is None:
        supported = "npm, cargo, go.sum, requirements"
        raise UnsupportedLockfile(f"unknown format {name!r}; expected {supported}")
    return key


def is_requirements_filename(filename: str) -> bool:
    return _REQUIREMENTS_NAME.match(filename.lower()) is not None


def detect(filename: str, text: str) -> str:
    """Return ``npm``, ``cargo``, ``gosum``, or ``requirements``."""

    lowered = filename.lower()
    if lowered in {"package-lock.json", "npm-shrinkwrap.json"}:
        return "npm"
    if lowered == "cargo.lock":
        return "cargo"
    if lowered == "go.sum":
        return "gosum"
    if is_requirements_filename(filename):
        return "requirements"
    deferred = _DEFERRED.get(lowered)
    if deferred is not None:
        raise UnsupportedLockfile(f"{filename}: {deferred}")

    sniffed = _sniff(text)
    if sniffed is not None:
        return sniffed
    raise UnsupportedLockfile(
        f"{filename}: not a supported lockfile "
        "(expected package-lock.json, Cargo.lock, go.sum, or requirements.txt)"
    )


def _sniff(text: str) -> str | None:
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("{") and _looks_like_npm(text):
        return "npm"
    if _CARGO_PACKAGE.search(text) and _CARGO_NAME.search(text):
        return "cargo"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and all(_GO_SUM_LINE.match(line) for line in lines):
        return "gosum"
    return None


def _looks_like_npm(text: str) -> bool:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict) and "lockfileVersion" in data
