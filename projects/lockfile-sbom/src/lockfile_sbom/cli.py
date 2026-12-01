"""Command line entry point.

``python -m lockfile_sbom path/to/lockfile -o sbom.json`` writes CycloneDX
JSON and exits non-zero when the file is not a supported lockfile. Warnings
are printed to stderr and do not change the exit code.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from lockfile_sbom._version import __version__
from lockfile_sbom.cyclonedx import dump_json
from lockfile_sbom.errors import LockfileError
from lockfile_sbom.generate import generate


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lockfile_sbom",
        description=(
            "Read an npm package-lock.json (v2 or v3), pnpm-lock.yaml (v6 or v9), "
            "Cargo.lock, go.sum, poetry.lock, or pinned requirements.txt and "
            "write a CycloneDX 1.6 JSON SBOM."
        ),
    )
    parser.add_argument("lockfile", nargs="?", help="Path to the lockfile")
    parser.add_argument(
        "-o",
        "--output",
        help="Where to write the SBOM. Defaults to stdout. Use - for stdout.",
    )
    parser.add_argument(
        "--format",
        choices=("npm", "pnpm", "cargo", "go.sum", "poetry", "requirements"),
        help="Lockfile format. Default: detect from the filename, then the contents.",
    )
    parser.add_argument("--version", action="version", version=f"lockfile-sbom {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None or code == 0:
            return 0
        return code if isinstance(code, int) else 2

    if not args.lockfile:
        parser.print_usage(sys.stderr)
        print("error: a lockfile path is required", file=sys.stderr)
        return 2

    try:
        result = generate(args.lockfile, lockfile_format=args.format)
    except LockfileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for warning in result.warnings:
        print(f"warning: {warning}", file=sys.stderr)

    payload = dump_json(result.document)
    if args.output and args.output != "-":
        destination = Path(args.output)
        parent = destination.parent
        if str(parent) not in {"", "."} and not parent.exists():
            print(f"error: output directory does not exist: {parent}", file=sys.stderr)
            return 2
        try:
            destination.write_text(payload, encoding="utf-8")
        except OSError as exc:
            print(f"error: could not write {destination}: {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
