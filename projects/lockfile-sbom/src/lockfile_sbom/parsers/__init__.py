"""Lockfile parsers keyed by :func:`lockfile_sbom.detect.detect`."""

from lockfile_sbom.parsers.cargo import parse_cargo
from lockfile_sbom.parsers.gosum import parse_gosum
from lockfile_sbom.parsers.npm import parse_npm
from lockfile_sbom.parsers.pnpm import parse_pnpm
from lockfile_sbom.parsers.poetry import parse_poetry
from lockfile_sbom.parsers.requirements import parse_requirements

PARSERS = {
    "npm": parse_npm,
    "pnpm": parse_pnpm,
    "cargo": parse_cargo,
    "gosum": parse_gosum,
    "poetry": parse_poetry,
    "requirements": parse_requirements,
}

__all__ = [
    "PARSERS",
    "parse_cargo",
    "parse_gosum",
    "parse_npm",
    "parse_pnpm",
    "parse_poetry",
    "parse_requirements",
]
