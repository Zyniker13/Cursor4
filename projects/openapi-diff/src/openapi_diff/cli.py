"""Command-line entry point for openapi-diff."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence

from openapi_diff.diff import diff_paths, exit_code_for
from openapi_diff.loader import SpecError


def main(argv: Sequence[str] | None = None) -> int:
    """Print a JSON array of findings.

    Exit ``1`` when any finding is breaking, ``0`` when none are, and ``2``
    on usage or parse errors. Findings are still printed when the exit code
    is ``1``.
    """
    args = list(sys.argv if argv is None else argv)
    if len(args) != 3:
        sys.stderr.write("usage: python -m openapi_diff OLD NEW\n")
        return 2
    try:
        findings = diff_paths(args[1], args[2])
    except SpecError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    except OSError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    sys.stdout.write(json.dumps(findings, indent=2, ensure_ascii=False) + "\n")
    return exit_code_for(findings)
