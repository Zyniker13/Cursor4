"""Command line: ``python -m jsonschema2020 schema.json instance.json``."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from jsonschema2020.validator import Error, validate


class _UsageError(Exception):
    pass


def _load_json(path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise _UsageError(f"file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise _UsageError(f"invalid JSON in {path}: {exc.msg}") from exc
    except OSError as exc:
        raise _UsageError(f"cannot read {path}: {exc.strerror or exc}") from exc


def _format_errors(errors: list[Error]) -> str:
    lines = []
    for error in errors:
        where = error.instance_path or "(root)"
        schema_at = error.schema_path or "/"
        lines.append(f"{where}: {error.keyword}: {error.message} [{schema_at}]")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jsonschema2020",
        description="Validate a JSON instance against a draft 2020-12 JSON Schema.",
    )
    parser.add_argument("schema", help="path to the schema JSON file")
    parser.add_argument("instance", help="path to the instance JSON file")
    parser.add_argument(
        "--json",
        action="store_true",
        help="write {ok, errors} as JSON to stdout",
    )
    parser.add_argument(
        "--formats",
        action="store_true",
        help="assert the date, date-time, and email formats",
    )
    parser.add_argument(
        "--registry",
        help="JSON object mapping schema URI to schema, for $ref outside the main file",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2

    try:
        schema = _load_json(args.schema)
        instance = _load_json(args.instance)
        registry = _load_json(args.registry) if args.registry else None
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if registry is not None and not isinstance(registry, dict):
        print("error: registry must be a JSON object", file=sys.stderr)
        return 2

    try:
        result = validate(instance, schema, registry=registry, formats=args.formats)
    except TypeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = {
            "ok": result.ok,
            "errors": [asdict(error) for error in result.errors],
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    if not result.ok:
        print(_format_errors(result.errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
