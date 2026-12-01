"""``python -m mime_parser message.eml`` writes a JSON summary to stdout."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from mime_parser.errors import MimeParseError
from mime_parser.parser import parse
from mime_parser.summary import summarize


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1 and args[0] in {"-h", "--help"}:
        sys.stderr.write("usage: python -m mime_parser <message.eml>\n")
        return 0
    if len(args) != 1:
        sys.stderr.write("usage: python -m mime_parser <message.eml>\n")
        return 2
    path = Path(args[0])
    try:
        raw = path.read_bytes()
    except OSError as exc:
        sys.stderr.write(f"{path}: {exc}\n")
        return 2
    try:
        message = parse(raw)
    except MimeParseError as exc:
        json.dump(
            {"error": {"code": exc.code, "message": str(exc)}},
            sys.stdout,
            indent=2,
        )
        sys.stdout.write("\n")
        return 1
    json.dump(summarize(message), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0
