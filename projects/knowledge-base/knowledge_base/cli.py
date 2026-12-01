"""Command-line interface for indexing, search, backlinks, export, and daily notes."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from knowledge_base import __version__
from knowledge_base.errors import IndexNotFound, KnowledgeBaseError, PageNotFound, VaultNotFound
from knowledge_base.export import export_vault
from knowledge_base.store import backlinks, ensure_daily_note, index_vault, search, unresolved


def main(argv: list[str] | None = None) -> int:
    """Run the CLI. Return a process exit code."""

    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_stdio()
    try:
        return int(args.handler(args))
    except (VaultNotFound, IndexNotFound) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KnowledgeBaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="knowledge_base",
        description="Index a Markdown vault, search it, export static HTML, and open a daily note.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    index_parser = commands.add_parser("index", help="rebuild .kb/index.sqlite")
    index_parser.add_argument("vault", help="directory of Markdown notes")
    index_parser.set_defaults(handler=command_index)

    today_parser = commands.add_parser("today", help="create today's note and rebuild the index")
    today_parser.add_argument("vault", help="directory of Markdown notes")
    today_parser.set_defaults(handler=command_today)

    search_parser = commands.add_parser("search", help="full-text search")
    search_parser.add_argument("vault", help="directory of Markdown notes")
    search_parser.add_argument("query", help="one term, or several terms combined with AND")
    search_parser.set_defaults(handler=command_search)

    backlink_parser = commands.add_parser("backlinks", help="notes that link to a page")
    backlink_parser.add_argument("vault", help="directory of Markdown notes")
    backlink_parser.add_argument("page", help="note stem or vault-relative path")
    backlink_parser.set_defaults(handler=command_backlinks)

    unresolved_parser = commands.add_parser("unresolved", help="wikilinks that match no note")
    unresolved_parser.add_argument("vault", help="directory of Markdown notes")
    unresolved_parser.set_defaults(handler=command_unresolved)

    export_parser = commands.add_parser("export", help="write one HTML file per note")
    export_parser.add_argument("vault", help="directory of Markdown notes")
    export_parser.add_argument("dest", help="directory to receive the HTML files")
    export_parser.set_defaults(handler=command_export)
    return parser


def command_index(args: argparse.Namespace) -> int:
    count = index_vault(args.vault)
    database = Path(args.vault).expanduser().resolve() / ".kb" / "index.sqlite"
    print(f"Indexed {_notes(count)} into {database}")
    return 0


def command_today(args: argparse.Namespace) -> int:
    result = ensure_daily_note(args.vault)
    database = Path(args.vault).expanduser().resolve() / ".kb" / "index.sqlite"
    if result.created:
        print(f"Created {result.path}")
    else:
        print(f"{result.path} already exists")
    print(f"Indexed {_notes(result.note_count)} into {database}")
    return 0


def command_search(args: argparse.Namespace) -> int:
    hits = search(args.vault, args.query)
    if not hits:
        print("No matches.")
        return 0
    for hit in hits:
        print(f"{hit.path}\t{hit.title}\t{hit.snippet}")
    return 0


def command_backlinks(args: argparse.Namespace) -> int:
    rows = backlinks(args.vault, args.page)
    if not rows:
        print("No backlinks.")
        return 0
    print(rows[0].target_path)
    for row in rows:
        print(f"{row.source_path}\t{row.display}")
    return 0


def command_unresolved(args: argparse.Namespace) -> int:
    rows = unresolved(args.vault)
    if not rows:
        print("No unresolved wikilinks.")
        return 0
    for row in rows:
        print(f"{row.source_path}\t{row.target}\t{row.display}")
    return 0


def command_export(args: argparse.Namespace) -> int:
    count = export_vault(args.vault, args.dest)
    destination = Path(args.dest).expanduser().resolve()
    print(f"Exported {_notes(count)} to {destination}")
    return 0


def _notes(count: int) -> str:
    noun = "note" if count == 1 else "notes"
    return f"{count} {noun}"


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            continue
