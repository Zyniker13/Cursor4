"""Command line: explain SPF, DKIM, and DMARC for one message."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mailauth.dns import load_dns
from mailauth.explain import explain, format_explanation


def main(argv: list[str] | None = None) -> int:
    """Print an explanation for a message, a DNS fixture, and an envelope.

    Evaluation always uses the supplied DNS fixture. The process exits 0
    when an explanation was produced, including when DMARC fails. It exits
    non-zero when the arguments or input files cannot be read.
    """

    parser = argparse.ArgumentParser(
        prog="mailauth",
        description="Explain SPF, DKIM, and DMARC results for a message and a DNS fixture.",
    )
    parser.add_argument("message", help="Path to an RFC 5322 message")
    parser.add_argument("dns", help="Path to a JSON DNS fixture (name -> TXT or structured records)")
    parser.add_argument("--ip", required=True, help="IP address of the SMTP client")
    parser.add_argument(
        "--identity",
        required=True,
        help="MAIL FROM identity (email or domain). Use <> for a null reverse-path.",
    )
    parser.add_argument("--helo", default=None, help="HELO/EHLO hostname, used when MAIL FROM is null")
    parser.add_argument("--json", action="store_true", help="Print the explanation as JSON")
    args = parser.parse_args(argv)
    try:
        message = Path(args.message).read_bytes()
        lookup = load_dns(args.dns)
    except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
        print(f"mailauth: {exc}", file=sys.stderr)
        return 1
    identity = args.identity
    if identity == "<>":
        identity = ""
    result = explain(message, lookup, args.ip, identity, args.helo)
    if args.json:
        json.dump(result.to_dict(), sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_explanation(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
