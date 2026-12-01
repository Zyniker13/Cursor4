"""Vault index, search, backlinks, unresolved links, export, and the CLI."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from knowledge_base import (
    Backlink,
    IndexNotFound,
    PageNotFound,
    UnresolvedLink,
    VaultNotFound,
    backlinks,
    export_vault,
    index_vault,
    search,
    unresolved,
)

ALPHA = """\
# Alpha Note

This note mentions widgets and links to [[Beta|the beta page]].

Folder form: [[journal/Gamma]].

An unresolved link: [[Missing Page]].

<script>alert(1)</script>

- widgets checklist
- inline `a < b`

A [normal link](https://example.com).

*soft* and **strong**

```
[[NotALink]]
```
"""

BETA = """\
# Beta

Widgets are discussed here alongside anchors.

See [[Alpha]] for the other side.
"""

GAMMA = """\
# Gamma

A shared target: [[Beta]].
"""


def write_sample(root: Path) -> Path:
    vault = root / "vault"
    (vault / "journal").mkdir(parents=True)
    (vault / "Alpha.md").write_text(ALPHA, encoding="utf-8")
    (vault / "Beta.md").write_text(BETA, encoding="utf-8")
    (vault / "journal" / "Gamma.md").write_text(GAMMA, encoding="utf-8")
    return vault


def test_search_backlinks_unresolved_and_export(tmp_path: Path) -> None:
    vault = write_sample(tmp_path)
    assert index_vault(vault) == 3
    database = vault / ".kb" / "index.sqlite"
    assert database.is_file()
    with sqlite3.connect(database) as connection:
        schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'pages_fts'"
        ).fetchone()
    assert schema is not None
    assert "fts5" in schema[0].lower()

    hits = search(vault, "widgets")
    assert sorted((hit.path, hit.title) for hit in hits) == [
        ("Alpha.md", "Alpha Note"),
        ("Beta.md", "Beta"),
    ]
    assert all("widgets" in hit.snippet.casefold() for hit in hits)
    assert "«" in hits[0].snippet

    both = search(vault, "widgets anchors")
    assert [hit.path for hit in both] == ["Beta.md"]
    assert search(vault, "WIDGETS")[0].path in {"Alpha.md", "Beta.md"}
    assert search(vault, "widget") == []
    assert search(vault, "widgets OR anchors") == []
    assert search(vault, "   ") == []

    assert backlinks(vault, "Beta") == [
        Backlink("Alpha.md", "Alpha Note", "the beta page", "Beta.md"),
        Backlink("journal/Gamma.md", "Gamma", "Beta", "Beta.md"),
    ]
    assert backlinks(vault, "beta") == backlinks(vault, "Beta")
    assert backlinks(vault, "Alpha") == [
        Backlink("Beta.md", "Beta", "Alpha", "Alpha.md"),
    ]
    assert backlinks(vault, "journal/Gamma") == [
        Backlink("Alpha.md", "Alpha Note", "journal/Gamma", "journal/Gamma.md"),
    ]
    with pytest.raises(PageNotFound):
        backlinks(vault, "Missing Page")

    assert unresolved(vault) == [
        UnresolvedLink("Alpha.md", "Missing Page", "Missing Page"),
    ]

    dest = tmp_path / "site"
    assert export_vault(vault, dest) == 3
    files = sorted(path.relative_to(dest).as_posix() for path in dest.rglob("*.html"))
    assert files == ["Alpha.html", "Beta.html", "index.html", "journal/Gamma.html"]

    alpha = (dest / "Alpha.html").read_text(encoding="utf-8")
    beta = (dest / "Beta.html").read_text(encoding="utf-8")
    gamma = (dest / "journal" / "Gamma.html").read_text(encoding="utf-8")
    catalog = (dest / "index.html").read_text(encoding="utf-8")

    assert 'href="Beta.html"' in alpha
    assert 'href="journal/Gamma.html"' in alpha
    assert 'href="Alpha.html"' in beta
    assert 'href="../Beta.html"' in gamma
    assert (dest / "Beta.html").is_file()
    assert str(dest) not in alpha

    assert "<script" not in alpha.lower()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in alpha
    assert "<em>soft</em>" in alpha
    assert "<strong>strong</strong>" in alpha
    assert 'href="https://example.com"' in alpha
    assert "<code>a &lt; b</code>" in alpha
    assert "<pre><code>[[NotALink]]</code></pre>" in alpha
    assert '<span class="unresolved">Missing Page</span>' in alpha
    assert "<title>Alpha Note</title>" in alpha
    assert "<h1>Alpha Note</h1>" in alpha
    assert "<style>" in alpha
    assert "max-width" in alpha
    assert 'rel="stylesheet"' not in alpha
    assert 'href="index.html"' in alpha
    assert 'href="../index.html"' in gamma

    assert catalog.find('href="Alpha.html"') < catalog.find('href="Beta.html"')
    assert catalog.find('href="Beta.html"') < catalog.find('href="journal/Gamma.html"')
    assert "Alpha Note" in catalog
    assert "<style>" in catalog
    assert "<script" not in catalog.lower()


def test_title_falls_back_to_stem_and_uses_the_first_heading(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "plain.md").write_text("just words about quartz\n", encoding="utf-8")
    (vault / "Topic.md").write_text("intro\n\n## Real Title\n\n# Later\n", encoding="utf-8")
    index_vault(vault)

    quartz = search(vault, "quartz")
    assert [hit.title for hit in quartz] == ["plain"]
    titled = search(vault, "Real")
    assert [hit.title for hit in titled] == ["Real Title"]

    dest = tmp_path / "site"
    export_vault(vault, dest)
    plain = (dest / "plain.html").read_text(encoding="utf-8")
    assert "<title>plain</title>" in plain
    assert "<h1>plain</h1>" in plain
    topic = (dest / "Topic.html").read_text(encoding="utf-8")
    assert "<title>Real Title</title>" in topic
    assert "<h1>plain</h1>" not in topic


def test_commands_read_the_index_and_skip_the_kb_directory(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "Live.md").write_text("# Live\n\nwidgets\n", encoding="utf-8")
    hidden = vault / ".kb"
    hidden.mkdir()
    (hidden / "secret.md").write_text("# Secret\n\nwidgets password\n", encoding="utf-8")

    with pytest.raises(IndexNotFound):
        search(vault, "widgets")

    assert index_vault(vault) == 1
    assert [hit.path for hit in search(vault, "widgets")] == ["Live.md"]

    (vault / "Live.md").write_text("# Live\n\nreplaced\n", encoding="utf-8")
    assert [hit.path for hit in search(vault, "widgets")] == ["Live.md"]
    assert search(vault, "replaced") == []

    index_vault(vault)
    assert search(vault, "widgets") == []
    assert [hit.path for hit in search(vault, "replaced")] == ["Live.md"]


def test_same_stem_backlinks_follow_directory_and_folder_links(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    (vault / "a").mkdir(parents=True)
    (vault / "b").mkdir()
    (vault / "c").mkdir()
    (vault / "a" / "Page.md").write_text("# Page A\n", encoding="utf-8")
    (vault / "b" / "Page.md").write_text("# Page B\n", encoding="utf-8")
    (vault / "a" / "Note.md").write_text("[[Page]]\n", encoding="utf-8")
    (vault / "b" / "Note.md").write_text("[[Page]]\n", encoding="utf-8")
    (vault / "c" / "Note.md").write_text("[[Page]]\n\n[[b/Page]]\n", encoding="utf-8")
    index_vault(vault)

    assert [(row.source_path, row.display) for row in backlinks(vault, "Page")] == [
        ("a/Note.md", "Page"),
        ("c/Note.md", "Page"),
    ]
    assert [(row.source_path, row.display) for row in backlinks(vault, "b/Page")] == [
        ("b/Note.md", "Page"),
        ("c/Note.md", "b/Page"),
    ]


def test_spaces_are_percent_encoded_and_index_note_keeps_the_catalog(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "My Note.md").write_text("# My Note\n\nSee [[Other Page]].\n", encoding="utf-8")
    (vault / "Other Page.md").write_text("# Other Page\n\nBack [[My Note]] and [[index]].\n", encoding="utf-8")
    (vault / "index.md").write_text("# Catalog Note\n\n[[My Note]]\n", encoding="utf-8")
    index_vault(vault)
    dest = tmp_path / "site"
    export_vault(vault, dest)

    mine = (dest / "My Note.html").read_text(encoding="utf-8")
    other = (dest / "Other Page.html").read_text(encoding="utf-8")
    catalog = (dest / "index.html").read_text(encoding="utf-8")
    renamed = (dest / "index-note.html").read_text(encoding="utf-8")
    assert 'href="Other%20Page.html"' in mine
    assert 'href="My%20Note.html"' in other
    assert 'href="index-note.html"' in other
    assert "Catalog Note" in renamed
    assert 'href="My%20Note.html"' in renamed
    assert 'href="index-note.html"' in catalog
    assert "<h1>Vault index</h1>" in catalog


def test_empty_vault_and_missing_paths(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert index_vault(empty) == 0
    assert search(empty, "anything") == []
    assert unresolved(empty) == []
    with pytest.raises(PageNotFound):
        backlinks(empty, "Nope")
    dest = tmp_path / "out"
    assert export_vault(empty, dest) == 0
    catalog = (dest / "index.html").read_text(encoding="utf-8")
    assert "<ul>" in catalog
    assert "<li>" not in catalog

    with pytest.raises(VaultNotFound):
        index_vault(tmp_path / "missing")
    with pytest.raises(VaultNotFound):
        export_vault(tmp_path / "missing", dest)


def test_cli_lists_hits_backlinks_and_unresolved(tmp_path: Path) -> None:
    vault = write_sample(tmp_path)
    dest = tmp_path / "site"

    indexed = _run("index", str(vault))
    assert indexed.returncode == 0
    assert "3 notes" in indexed.stdout
    assert str(vault / ".kb" / "index.sqlite") in indexed.stdout

    found = _run("search", str(vault), "widgets anchors")
    assert found.returncode == 0
    assert found.stdout.splitlines()[0].startswith("Beta.md\tBeta\t")

    none = _run("search", str(vault), "widget")
    assert none.returncode == 0
    assert none.stdout.strip() == "No matches."

    linked = _run("backlinks", str(vault), "beta")
    assert linked.returncode == 0
    assert linked.stdout.splitlines() == [
        "Beta.md",
        "Alpha.md\tthe beta page",
        "journal/Gamma.md\tBeta",
    ]

    missing = _run("backlinks", str(vault), "Missing Page")
    assert missing.returncode == 1
    assert "No note matches" in missing.stderr

    dangling = _run("unresolved", str(vault))
    assert dangling.returncode == 0
    assert dangling.stdout.strip() == "Alpha.md\tMissing Page\tMissing Page"

    exported = _run("export", str(vault), str(dest))
    assert exported.returncode == 0
    assert (dest / "Alpha.html").is_file()
    assert "3 notes" in exported.stdout

    usage = _run()
    assert usage.returncode == 2


def test_today_creates_a_utc_daily_note_once(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    day = datetime.now(timezone.utc).date().isoformat()
    note = vault / f"{day}.md"
    expected = f"# {day}\n".encode("utf-8")

    created = _run("today", str(vault))
    assert created.returncode == 0
    assert note.is_file()
    assert note.read_bytes() == expected
    assert [(hit.path, hit.title) for hit in search(vault, day)] == [(f"{day}.md", day)]

    again = _run("today", str(vault))
    assert again.returncode == 0
    assert note.read_bytes() == expected
    assert sorted(path.relative_to(vault).as_posix() for path in vault.rglob("*.md")) == [
        f"{day}.md"
    ]

    preserved = f"# {day}\n\nKept this sentence.\n"
    note.write_text(preserved, encoding="utf-8")
    kept = _run("today", str(vault))
    assert kept.returncode == 0
    assert note.read_text(encoding="utf-8") == preserved
    assert [(hit.path, hit.title) for hit in search(vault, "Kept")] == [(f"{day}.md", day)]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "knowledge_base", *args],
        check=False,
        capture_output=True,
        text=True,
    )
