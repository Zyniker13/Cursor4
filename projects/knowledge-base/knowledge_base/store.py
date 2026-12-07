"""SQLite index for a vault of Markdown notes.

``index`` rebuilds ``.kb/index.sqlite`` inside the vault from scratch. Search,
backlinks, and unresolved links read that file. Notes under ``.kb`` are skipped.
``today`` adds the UTC daily note when that file is absent, then rebuilds the index.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable

from knowledge_base.errors import IndexNotFound, KnowledgeBaseError, PageNotFound, VaultNotFound
from knowledge_base.links import resolve_target
from knowledge_base.markdown import parse_note

INDEX_DIRNAME = ".kb"
INDEX_FILENAME = "index.sqlite"
_SNIPPET_MARK = "«"

_SCHEMA = """
CREATE TABLE pages (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    stem TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL
);

CREATE TABLE links (
    id INTEGER PRIMARY KEY,
    source_path TEXT NOT NULL,
    target TEXT NOT NULL,
    display TEXT NOT NULL,
    resolved_path TEXT
);

CREATE INDEX idx_links_resolved ON links(resolved_path);
CREATE INDEX idx_links_source ON links(source_path);

CREATE VIRTUAL TABLE pages_fts USING fts5(
    title,
    body,
    content='pages',
    content_rowid='id',
    tokenize='unicode61'
);
"""

_SEARCH_SQL = """
SELECT
    p.path AS path,
    p.title AS title,
    snippet(pages_fts, 0, '«', '»', '…', 8) AS title_snippet,
    snippet(pages_fts, 1, '«', '»', '…', 14) AS body_snippet,
    bm25(pages_fts) AS rank
FROM pages_fts
JOIN pages p ON p.id = pages_fts.rowid
WHERE pages_fts MATCH ?
"""


@dataclass(frozen=True, slots=True)
class Note:
    """One indexed Markdown note. ``path`` is vault-relative and uses ``/``."""

    path: str
    stem: str
    title: str
    body: str


@dataclass(frozen=True, slots=True)
class SearchHit:
    """A full-text hit. ``snippet`` wraps matched tokens in ``«»``."""

    path: str
    title: str
    snippet: str


@dataclass(frozen=True, slots=True)
class Backlink:
    """A wikilink that resolves to ``target_path``."""

    source_path: str
    source_title: str
    display: str
    target_path: str


@dataclass(frozen=True, slots=True)
class UnresolvedLink:
    """A wikilink whose target did not match any note."""

    source_path: str
    target: str
    display: str


@dataclass(frozen=True, slots=True)
class DailyNote:
    """The vault-root note for the current UTC day, after a reindex.

    ``path`` is vault-relative. ``created`` is true when this call wrote the
    file. ``note_count`` is the number of notes in the rebuilt index.
    """

    path: str
    created: bool
    note_count: int


def index_database_path(vault: Path) -> Path:
    """Return the SQLite index path for ``vault``: ``.kb/index.sqlite``."""

    return vault / INDEX_DIRNAME / INDEX_FILENAME


def index_vault(vault: str | Path) -> int:
    """Rebuild the vault index from every ``.md`` file. Return the note count.

    The database is replaced atomically. Run this again after notes change;
    search, backlinks, unresolved links, and export all read the index.
    """

    root = resolve_vault(vault)
    database = index_database_path(root)
    database.parent.mkdir(parents=True, exist_ok=True)
    temporary = database.with_name(database.name + ".tmp")
    _remove_database_files(temporary)

    connection = sqlite3.connect(temporary)
    try:
        _require_fts5(connection)
        connection.executescript(_SCHEMA)
        notes = _read_notes(root)
        _populate(connection, notes)
        connection.commit()
    except Exception:
        connection.close()
        _remove_database_files(temporary)
        raise
    connection.close()
    _remove_sidecars(temporary)
    _remove_sidecars(database)
    os.replace(temporary, database)
    return len(notes)


def ensure_daily_note(vault: str | Path) -> DailyNote:
    """Create the UTC daily note when it is missing, then rebuild the index.

    The note is ``YYYY-MM-DD.md`` in the vault root. Its body is a level-1
    heading of that date. An existing file is left byte for byte, so a second
    run does not add another file or another heading. The index is rebuilt
    either way, and the returned ``note_count`` is the size of that index.
    """

    root = resolve_vault(vault)
    day = datetime.now(timezone.utc).date().isoformat()
    relative = f"{day}.md"
    created = _create_new_text(root / relative, f"# {day}\n")
    note_count = index_vault(root)
    return DailyNote(path=relative, created=created, note_count=note_count)


def search(vault: str | Path, query: str) -> list[SearchHit]:
    """Search titles and bodies.

    The query language is whitespace-separated terms combined with AND.
    Each term matches a whole token. Matching is case-insensitive. An empty
    query returns no hits. See the package README for the full rules.
    """

    terms = fts_terms(query)
    if not terms:
        return []
    match = " AND ".join(_quote_fts_term(term) for term in terms)
    connection = connect_readonly(vault)
    try:
        try:
            rows = connection.execute(_SEARCH_SQL, (match,)).fetchall()
        except sqlite3.OperationalError as exc:
            raise KnowledgeBaseError(f"Search failed: {exc}") from exc
    finally:
        connection.close()
    rows = sorted(rows, key=lambda row: (row["rank"], row["path"]))
    return [
        SearchHit(
            path=row["path"],
            title=row["title"],
            snippet=_pick_snippet(row["title_snippet"], row["body_snippet"]),
        )
        for row in rows
    ]


def backlinks(vault: str | Path, page: str) -> list[Backlink]:
    """Return incoming wikilinks for the note named by ``page``.

    ``page`` is a stem or a vault-relative path, resolved with the same rules
    as a wikilink and with no source note. Ties use the smallest path.
    """

    notes = load_notes(vault)
    resolved = resolve_target(page, notes, source=None)
    if resolved is None:
        raise PageNotFound(f"No note matches {page!r}.")
    connection = connect_readonly(vault)
    try:
        rows = connection.execute(
            """
            SELECT source_path, display
            FROM links
            WHERE resolved_path = ?
            ORDER BY source_path, id
            """,
            (resolved,),
        ).fetchall()
    finally:
        connection.close()
    titles = {note.path: note.title for note in notes}
    return [
        Backlink(
            source_path=row["source_path"],
            source_title=titles.get(row["source_path"], ""),
            display=row["display"],
            target_path=resolved,
        )
        for row in rows
    ]


def unresolved(vault: str | Path) -> list[UnresolvedLink]:
    """Return wikilinks that did not resolve, in source-path order."""

    connection = connect_readonly(vault)
    try:
        rows = connection.execute(
            """
            SELECT source_path, target, display
            FROM links
            WHERE resolved_path IS NULL
            ORDER BY source_path, id
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        UnresolvedLink(
            source_path=row["source_path"],
            target=row["target"],
            display=row["display"],
        )
        for row in rows
    ]


def load_notes(vault: str | Path) -> list[Note]:
    """Load every indexed note, ordered by vault-relative path."""

    connection = connect_readonly(vault)
    try:
        rows = connection.execute(
            "SELECT path, stem, title, body FROM pages ORDER BY path"
        ).fetchall()
    finally:
        connection.close()
    return [
        Note(path=row["path"], stem=row["stem"], title=row["title"], body=row["body"])
        for row in rows
    ]


def resolve_vault(vault: str | Path) -> Path:
    """Resolve ``vault`` to an absolute directory or raise ``VaultNotFound``."""

    path = Path(vault).expanduser().resolve()
    if not path.is_dir():
        raise VaultNotFound(f"Vault is not a directory: {path}")
    return path


def connect_readonly(vault: str | Path) -> sqlite3.Connection:
    """Open the vault index read-only. Raise ``IndexNotFound`` when it is absent."""

    root = resolve_vault(vault)
    database = index_database_path(root)
    if not database.is_file():
        raise IndexNotFound(
            f"No index at {database}. Run: python -m knowledge_base index {root}"
        )
    uri = database.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def fts_terms(query: str) -> list[str]:
    """Split a user query into terms.

    Surrounding single or double quotes on a single whitespace-delimited
    token are removed. ``AND``, ``OR``, and ``NOT`` are not operators.
    """

    terms: list[str] = []
    for raw in query.split():
        term = raw.strip().replace("\x00", "")
        if len(term) >= 2 and term[0] == term[-1] and term[0] in "\"'":
            term = term[1:-1].strip()
        if term:
            terms.append(term)
    return terms


def _quote_fts_term(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _populate(connection: sqlite3.Connection, notes: Iterable[Note]) -> None:
    stored = list(notes)
    connection.executemany(
        "INSERT INTO pages(path, stem, title, body) VALUES (?, ?, ?, ?)",
        ((note.path, note.stem, note.title, note.body) for note in stored),
    )
    link_rows: list[tuple[str, str, str, str | None]] = []
    for note in stored:
        _title, links = parse_note(note.body, note.stem)
        for target, display in links:
            resolved = resolve_target(target, stored, source=note.path)
            link_rows.append((note.path, target, display, resolved))
    connection.executemany(
        """
        INSERT INTO links(source_path, target, display, resolved_path)
        VALUES (?, ?, ?, ?)
        """,
        link_rows,
    )
    connection.execute("INSERT INTO pages_fts(pages_fts) VALUES('rebuild')")


def _read_notes(vault: Path) -> list[Note]:
    notes: list[Note] = []
    for relative, path in _markdown_files(vault):
        body = path.read_text(encoding="utf-8", errors="replace")
        stem = PurePosixPath(relative).stem
        title, _links = parse_note(body, stem)
        notes.append(Note(path=relative, stem=stem, title=title, body=body))
    return notes


def _markdown_files(vault: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for path in vault.rglob("*.md"):
        if not path.is_file():
            continue
        relative = path.relative_to(vault).as_posix()
        if INDEX_DIRNAME in PurePosixPath(relative).parts:
            continue
        found.append((relative, path))
    found.sort(key=lambda item: item[0])
    return found


def _require_fts5(connection: sqlite3.Connection) -> None:
    try:
        connection.execute("CREATE VIRTUAL TABLE temp.fts5_probe USING fts5(x)")
        connection.execute("DROP TABLE temp.fts5_probe")
    except sqlite3.OperationalError as exc:
        raise KnowledgeBaseError(
            "This Python's sqlite3 module was built without FTS5."
        ) from exc


def _pick_snippet(title_snippet: str | None, body_snippet: str | None) -> str:
    title = _clean_snippet(title_snippet or "")
    body = _clean_snippet(body_snippet or "")
    if _SNIPPET_MARK in body:
        return body
    if _SNIPPET_MARK in title:
        return title
    return body or title


def _clean_snippet(text: str) -> str:
    return " ".join(text.replace("\t", " ").split())


def _remove_database_files(path: Path) -> None:
    if path.exists():
        path.unlink()
    _remove_sidecars(path)


def _remove_sidecars(path: Path) -> None:
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists():
            sidecar.unlink()


def _create_new_text(path: Path, text: str) -> bool:
    """Write ``text`` when ``path`` does not exist. Return whether it was created."""

    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return True
