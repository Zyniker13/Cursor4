"""Write a vault index to a directory of static HTML files.

Each note becomes one HTML file. A root ``index.html`` lists the notes. A note
already named ``index.md`` is written to ``index-note.html`` so it does not
replace that catalog. Wikilinks point at the relative HTML paths. The
stylesheet is inlined, so a single page stays readable without other assets
and without JavaScript.
"""

from __future__ import annotations

import html
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from knowledge_base.errors import KnowledgeBaseError
from knowledge_base.links import parent_dir, resolve_target
from knowledge_base.markdown import WikiLink, render_document
from knowledge_base.store import Note, load_notes, resolve_vault

CATALOG_NAME = "index.html"
ROOT_INDEX_NOTE = "index-note.html"

STYLESHEET = """
:root { color-scheme: light dark; }
body {
  margin: 0 auto;
  padding: 2.5rem 1.25rem 4rem;
  max-width: 40rem;
  font-family: "Iowan Old Style", Palatino, Georgia, "Times New Roman", serif;
  font-size: 1.05rem;
  line-height: 1.6;
  color: #1f2933;
  background: #fbfaf8;
}
h1, h2, h3, h4, h5, h6 {
  font-family: "Segoe UI", Helvetica, Arial, sans-serif;
  line-height: 1.25;
  margin: 1.6em 0 0.45em;
}
h1 { font-size: 1.9rem; margin-top: 0; }
p, ul { margin: 0.75em 0; }
ul { padding-left: 1.3rem; }
a { color: #1d4e89; }
a:hover { text-decoration: none; }
.nav {
  font-family: "Segoe UI", Helvetica, Arial, sans-serif;
  font-size: 0.92rem;
  margin: 0 0 1.5rem;
}
code {
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
  font-size: 0.9em;
  background: #f0ebe3;
  padding: 0.1em 0.35em;
  border-radius: 0.25rem;
}
pre {
  background: #f0ebe3;
  padding: 0.9rem 1rem;
  overflow: auto;
  border-radius: 0.4rem;
}
pre code { background: transparent; padding: 0; }
.unresolved {
  border-bottom: 1px dashed #b45309;
  color: #9a3412;
}
.path { color: #6b7280; font-size: 0.85em; }
@media (prefers-color-scheme: dark) {
  body { background: #1c1917; color: #f5f5f4; }
  a { color: #93c5fd; }
  code, pre { background: #292524; }
  .path { color: #a8a29e; }
  .unresolved { color: #fdba74; }
}
""".strip()


def export_vault(vault: str | Path, dest: str | Path) -> int:
    """Export the indexed vault to ``dest``. Return the number of notes written.

    The destination directory is created when it is missing. Existing generated
    files are overwritten. Other files in ``dest`` are left in place, so a
    removed note can leave a stale HTML file behind.
    """

    root = resolve_vault(vault)
    notes = load_notes(root)
    destination = Path(dest).expanduser().resolve()
    if destination.exists() and not destination.is_dir():
        raise KnowledgeBaseError(f"Export destination is not a directory: {destination}")
    destination.mkdir(parents=True, exist_ok=True)

    for note in notes:
        body = _render_note(note, notes)
        page = _wrap_page(note.title, body, home_href(note.path))
        output = _output_file(destination, html_output_path(note.path))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(page, encoding="utf-8")

    catalog = _wrap_page("Vault index", _catalog_body(notes), home_href=None)
    _output_file(destination, CATALOG_NAME).write_text(catalog, encoding="utf-8")
    return len(notes)


def html_output_path(md_path: str) -> str:
    """Return the export-relative HTML path for a note."""

    relative = PurePosixPath(md_path).with_suffix(".html").as_posix()
    if relative == CATALOG_NAME:
        return ROOT_INDEX_NOTE
    return relative


def relative_href(source_md: str, target_md: str) -> str:
    """Return a percent-encoded relative href from one note's HTML to another's."""

    source_html = html_output_path(source_md)
    target_html = html_output_path(target_md)
    relative = posix_relpath(target_html, parent_dir(source_html))
    return encode_rel_url(relative)


def home_href(source_md: str) -> str:
    """Return a relative href from a note's HTML file back to the catalog."""

    source_html = html_output_path(source_md)
    return encode_rel_url(posix_relpath(CATALOG_NAME, parent_dir(source_html)))


def catalog_href(md_path: str) -> str:
    """Return an href from the catalog at the export root to a note."""

    return encode_rel_url(html_output_path(md_path))


def posix_relpath(target: str, start_dir: str) -> str:
    """Return a POSIX relative path from ``start_dir`` to ``target``."""

    target_parts = [part for part in PurePosixPath(target).parts if part not in ("", ".")]
    if start_dir:
        start_parts = [part for part in PurePosixPath(start_dir).parts if part not in ("", ".")]
    else:
        start_parts = []
    common = 0
    while (
        common < len(target_parts)
        and common < len(start_parts)
        and target_parts[common] == start_parts[common]
    ):
        common += 1
    relative = [".."] * (len(start_parts) - common) + target_parts[common:]
    return "/".join(relative) if relative else "."


def encode_rel_url(relative: str) -> str:
    """Percent-encode a relative URL without touching ``.`` or ``..`` segments."""

    pieces: list[str] = []
    for part in relative.split("/"):
        if part in ("", ".", ".."):
            pieces.append(part)
        else:
            pieces.append(quote(part, safe=""))
    return "/".join(pieces)


def _render_note(note: Note, notes: list[Note]) -> str:
    def render_link(node: WikiLink) -> str:
        label = html.escape(node.display or node.target or "[[ ]]")
        resolved = resolve_target(node.target, notes, source=note.path)
        if resolved is None:
            return f'<span class="unresolved">{label}</span>'
        href = html.escape(relative_href(note.path, resolved), quote=True)
        return f'<a href="{href}">{label}</a>'

    body, _title = render_document(note.body, render_link, fallback_title=note.stem)
    return body


def _catalog_body(notes: list[Note]) -> str:
    if not notes:
        items = ""
    else:
        rows = []
        for note in notes:
            href = html.escape(catalog_href(note.path), quote=True)
            rows.append(
                "<li>"
                f'<a href="{href}">{html.escape(note.title)}</a> '
                f'<span class="path">{html.escape(note.path)}</span>'
                "</li>"
            )
        items = "\n".join(rows)
    return f"<h1>Vault index</h1>\n<ul>\n{items}\n</ul>"


def _wrap_page(title: str, body_html: str, home_href: str | None) -> str:
    nav = ""
    if home_href:
        escaped = html.escape(home_href, quote=True)
        nav = f'<p class="nav"><a href="{escaped}">Index</a></p>\n'
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n"
        "<style>\n"
        f"{STYLESHEET}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"{nav}<article>\n"
        f"{body_html}\n"
        "</article>\n"
        "</body>\n"
        "</html>\n"
    )


def _output_file(root: Path, relative: str) -> Path:
    base = root.resolve()
    candidate = base.joinpath(*PurePosixPath(relative).parts)
    resolved = candidate.resolve()
    if resolved != base and base not in resolved.parents:
        raise KnowledgeBaseError(f"Refusing to write outside the export directory: {relative}")
    return candidate
