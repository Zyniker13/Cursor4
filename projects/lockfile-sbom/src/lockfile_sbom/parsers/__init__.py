"""Lockfile parsers keyed by :func:`lockfile_sbom.detect.detect`."""

from lockfile_sbom.parsers.cargo import parse_cargo
from lockfile_sbom.parsers.gosum import parse_gosum
from lockfile_sbom.parsers.npm import parse_npm
from lockfile_sbom.parsers.requirements import parse_requirements

PARSERS = {
    "npm": parse_npm,
    "cargo": parse_cargo,
    "gosum": parse_gosum,
    "requirements": parse_requirements,
}

__all__ = [
    "PARSERS",
    "parse_cargo",
    "parse_gosum",
    "parse_npm",
    "parse_requirements",
]
