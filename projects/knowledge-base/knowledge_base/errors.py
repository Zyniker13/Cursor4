"""Errors raised by vault indexing, search, and export."""

from __future__ import annotations


class KnowledgeBaseError(Exception):
    """Base error for vault, index, and export operations."""


class VaultNotFound(KnowledgeBaseError):
    """The vault path is not a directory."""


class IndexNotFound(KnowledgeBaseError):
    """The vault has no ``.kb/index.sqlite`` yet."""


class PageNotFound(KnowledgeBaseError):
    """A backlink query did not match any indexed note."""
