"""Wikilink resolution: case-sensitive stem first, then the documented fallback."""

from __future__ import annotations

from dataclasses import dataclass

from knowledge_base.links import resolve_target


@dataclass(frozen=True, slots=True)
class Note:
    path: str
    stem: str


NOTES = [
    Note("Note.md", "Note"),
    Note("note.md", "note"),
    Note("readme.md", "readme"),
    Note("docs/Readme.md", "Readme"),
    Note("a/Page.md", "Page"),
    Note("b/Page.md", "Page"),
    Note("journal/Gamma.md", "Gamma"),
]


def test_case_sensitive_stem_and_path_win_before_fallback() -> None:
    assert resolve_target("Note", NOTES) == "Note.md"
    assert resolve_target("note", NOTES) == "note.md"
    assert resolve_target("readme", NOTES) == "readme.md"
    assert resolve_target("Readme", NOTES) == "docs/Readme.md"
    assert resolve_target("journal/Gamma", NOTES) == "journal/Gamma.md"
    assert resolve_target("b/Page", NOTES) == "b/Page.md"


def test_casefold_fallback_and_folder_qualified_path() -> None:
    assert resolve_target("NOTE", NOTES) == "Note.md"
    assert resolve_target("Journal/gamma", NOTES) == "journal/Gamma.md"
    assert resolve_target("docs/readme", NOTES) == "docs/Readme.md"
    assert resolve_target("gamma", NOTES) == "journal/Gamma.md"
    assert resolve_target("README.MD", NOTES) == "readme.md"


def test_same_directory_beats_lexicographic_order() -> None:
    assert resolve_target("Page", NOTES, source="b/Other.md") == "b/Page.md"
    assert resolve_target("Page", NOTES, source="a/Other.md") == "a/Page.md"
    assert resolve_target("Page", NOTES, source="c/Other.md") == "a/Page.md"
    assert resolve_target("Page", NOTES, source=None) == "a/Page.md"


def test_anchor_suffix_and_backslash_are_normalized() -> None:
    assert resolve_target("Page.md#section", NOTES, source="a/Other.md") == "a/Page.md"
    assert resolve_target("journal\\Gamma", NOTES) == "journal/Gamma.md"


def test_missing_and_parent_segments_do_not_resolve() -> None:
    assert resolve_target("Missing Page", NOTES) is None
    assert resolve_target("../Secret", NOTES) is None
    assert resolve_target("   ", NOTES) is None
