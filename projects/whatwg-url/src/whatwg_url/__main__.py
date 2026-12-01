"""Command line: python -m whatwg_url <url> [base]."""

from __future__ import annotations

import json
import sys

from whatwg_url.parser import URLParseError, parse


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (1, 2):
        print("usage: python -m whatwg_url <url> [base]", file=sys.stderr)
        return 2
    base = args[1] if len(args) == 2 else None
    try:
        url = parse(args[0], base)
    except URLParseError as exc:
        print(f"URLParseError: {exc}", file=sys.stderr)
        return 1
    json.dump(url.to_dict(), sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
