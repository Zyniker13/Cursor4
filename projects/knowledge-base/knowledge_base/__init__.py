"""Index a directory of Markdown notes and publish it as static HTML.

The index is a SQLite database at ``.kb/index.sqlite`` inside the vault.
Search uses FTS5. Wikilinks resolve to notes by filename stem, and the
exporter rewrites those links to relative HTML files.
"""

from __future__ import annotations

from knowledge_base.errors import IndexNotFound, KnowledgeBaseError, PageNotFound, VaultNotFound
from knowledge_base.export import export_vault
from knowledge_base.store import (
    Backlink,
    SearchHit,
    UnresolvedLink,
    backlinks,
    index_vault,
    search,
    unresolved,
)

__version__ = "0.1.0"

__all__ = [
    "Backlink",
    "IndexNotFound",
    "KnowledgeBaseError",
    "PageNotFound",
    "SearchHit",
    "UnresolvedLink",
    "VaultNotFound",
    "backlinks",
    "export_vault",
    "index_vault",
    "search",
    "unresolved",
    "__version__",
]
