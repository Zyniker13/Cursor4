# knowledge-base

A small Python library and CLI for a folder of Markdown notes. It indexes every `.md` file, resolves wikilinks, searches titles and bodies with SQLite FTS5, lists backlinks and unresolved links, and exports a static HTML copy of the vault.

The v1 contract is files, search, backlinks, unresolved links, and static export.

Python 3.11 or newer. The runtime uses the standard library only. SQLite must include FTS5, which the usual CPython builds do. The development dependency is pytest.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## Vault and index

A vault is a directory of `.md` files, including files in subfolders. `index` rebuilds the database from scratch and writes it to:

```text
<vault>/.kb/index.sqlite
```

That path is part of the contract. Search, backlinks, unresolved links, and export read this file. They do not rescan the vault, so run `index` again after notes change. Markdown files inside `.kb` are not indexed. Files are read as UTF-8, and invalid bytes are replaced.

`index` replaces the database atomically. It stores each note's vault-relative path (with `/` separators), filename stem, title, and original Markdown body, plus every wikilink found outside code.

The title is the plain text of the first ATX heading (`#` through `######`) outside a code fence. When a note has no ATX heading, the title is the filename stem. YAML front matter is ordinary text; it is not parsed.

## Commands

```bash
python -m knowledge_base index VAULT
python -m knowledge_base today VAULT
python -m knowledge_base search VAULT "query"
python -m knowledge_base backlinks VAULT Page
python -m knowledge_base unresolved VAULT
python -m knowledge_base export VAULT DEST
```

`index` prints how many notes were written and the database path.

`today` writes `YYYY-MM-DD.md` in the vault root when that file is absent. The filename and the level-1 heading are the current UTC date, for example `# 2026-12-01`. The command then rebuilds the index, so search finds the new note. When the file is already present, its bytes stay as they are, including the heading, and the index is rebuilt again.

`search` prints one tab-separated line per hit: path, title, and snippet. Matched tokens in the snippet are wrapped in `«»`. When nothing matches, it prints `No matches.`

`backlinks` resolves `Page` the same way a wikilink does, with no source note, so a tie uses the smallest path. Pass a folder-qualified name such as `b/Page` to pick one note when several share a stem. The first line is the resolved note path. Each following line is `source-path`, a tab, and the alias or link text. `No backlinks.` means the note exists and nothing links to it. An unknown page exits with status 1.

`unresolved` prints `source-path`, target, and display text, separated by tabs. The target is the text before `|`. The display text is the alias when there is one, otherwise the target. `No unresolved wikilinks.` means every stored link resolved.

`export` writes HTML into `DEST`, creating the directory when needed. It overwrites generated pages and leaves unrelated files in `DEST` alone, so a deleted note can leave a stale HTML file. Export into an empty directory when that matters.

Exit status 2 means the vault directory or the index is missing. Exit status 1 means the page was not found, the export destination is not a directory, or search failed.

## Wikilinks

These forms are recognized outside inline code and fenced code:

```text
[[Page]]
[[Page|alias]]
[[folder/Page]]
```

`[[folder/Page]]` still matches by stem. The folder selects which note wins when several notes share that stem. An optional `#anchor` is ignored for matching and is not turned into a heading link. A trailing `.md` is ignored. Backslashes are treated as slashes. `..` does not resolve. `![[Page]]` and `![alt](file.png)` are left as text; image embedding is deferred.

Resolution order:

1. **Case-sensitive path.** The vault-relative path without `.md` equals the target.
2. **Folder-qualified case-insensitive path.** When the target contains `/`, a case-insensitive path match wins before stem matching. `[[docs/readme]]` selects `docs/Readme.md` even if `readme.md` also exists at the vault root.
3. **Case-sensitive stem.** The filename stem equals the last segment of the target.
4. **Case-insensitive path,** when the target contains no `/`.
5. **Case-insensitive stem,** using Unicode casefold.

When several notes remain, prefer a path that equals the target or ends with `/` plus the target, then a note in the same directory as the linking note, then the smallest path in Unicode code-point order. A link that matches nothing is unresolved. It is reported and rendered; it does not stop the index or the export.

Examples:

- `[[Note]]` selects `Note.md` when both `Note.md` and `note.md` exist. `[[note]]` selects `note.md`. `[[NOTE]]` falls through to the case-insensitive match and then the smallest path, which is `Note.md`.
- From `b/Other.md`, `[[Page]]` selects `b/Page.md` when `a/Page.md` also exists. From a note in neither folder, the smallest path (`a/Page.md`) wins. `[[b/Page]]` selects `b/Page.md`.

## Search

A query is one term, or several terms separated by whitespace. Every term is required (AND). A term matches a whole FTS5 `unicode61` token. Matching is case-insensitive, and it is not a prefix search: `widget` does not match `widgets`. Punctuation, including hyphens, separates tokens, so `no-heading` is the tokens `no` and `heading`.

`AND`, `OR`, and `NOT` are not operators. The query `widgets OR anchors` requires the three tokens `widgets`, `or`, and `anchors`. Write `widgets anchors` to require those two tokens. Quotes around a single term are removed; the query language has no phrase syntax. An empty query returns no hits.

Search covers the note title and the original Markdown body.

## Markdown

The exporter and the link collector understand:

- ATX headings `#` through `######`
- Paragraphs separated by blank lines
- Fenced code blocks opened by a line of ```
- Unordered lists whose markers are `-`, `*`, or `+` followed by whitespace
- Inline code in single backticks
- Emphasis with `*em*` or `_em_`, and strong emphasis with `**strong**` or `__strong__`
- Ordinary links `[text](url)`
- Wikilinks, as above

`snake_case` stays text; an underscore between letters is not emphasis. Anything else, including raw HTML, blockquotes, and images, is escaped and shown as text. The exporter never interprets source HTML as markup.

## HTML export

Each note becomes an HTML file at the same relative path, with `.md` replaced by `.html`. The catalog is `index.html` at the destination root. A vault-root note named `index.md` is written to `index-note.html` so it does not replace the catalog.

Wikilinks become relative `href`s between those files. Spaces in filenames are percent-encoded. Unresolved wikilinks become `<span class="unresolved">` with the alias or link text. Each page inlines a stylesheet (a readable measure, serif body text, distinct code blocks, and a dark-mode alternative) and links back to the catalog. No JavaScript is required, and a page stays legible if it is opened on its own.

## Python API

```python
from knowledge_base import backlinks, export_vault, index_vault, search, unresolved

index_vault("vault")
for hit in search("vault", "widgets anchors"):
    print(hit.path, hit.title, hit.snippet)
for link in backlinks("vault", "Beta"):
    print(link.source_path, link.display)
for link in unresolved("vault"):
    print(link.source_path, link.target)
export_vault("vault", "site")
```

`index_vault` returns the number of notes. `export_vault` returns the same count and does not count the catalog.

## Tests

```bash
.venv/bin/pytest
```

## Deferred

These are intentionally out of v1:

- Sync with another copy of the vault
- A graph view
- Plugins
- Image embedding
- Renaming a file and rewriting links that point at it

## License

MIT. See [LICENSE](LICENSE).
