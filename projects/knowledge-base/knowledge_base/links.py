"""Resolve wikilink targets to notes in a vault.

Normalization
    The target is the text before an optional ``|alias``. Trim it, drop a
    ``#anchor`` and anything after it, remove one trailing ``.md`` (compared
    with :meth:`str.casefold`), turn backslashes into slashes, and drop empty
    and ``.`` segments. A ``..`` segment does not resolve.

Match order
    1. Case-sensitive path. A note's vault-relative path without ``.md``
       equals the target.
    2. Folder-qualified case-insensitive path. When the target contains ``/``,
       a case-insensitive path match wins before stem matching. ``[[docs/readme]]``
       selects ``docs/Readme.md`` even when a root ``readme.md`` also exists.
    3. Case-sensitive stem. The filename stem equals the target's last segment.
    4. Case-insensitive path, when the target contains no ``/``.
    5. Case-insensitive stem, compared with :meth:`str.casefold`.

Ties
    Prefer a note whose path equals the target or ends with ``/`` plus the
    target (case-sensitive, then case-insensitive). Then prefer the same
    directory as ``source``. Otherwise use the smallest path in Unicode
    code-point order.

``source`` is the linking note's vault-relative path. Lookups that are not
made from a note pass ``source=None`` and skip the same-directory rule.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Protocol, Sequence


class NoteRef(Protocol):
    """Any note that exposes a vault-relative path and a filename stem."""

    path: str
    stem: str


def normalize_target(target: str) -> tuple[str, str]:
    """Return ``(path_key, stem)`` for a wikilink target.

    Both strings are empty when the target cannot name a note.
    """

    text = target.strip().replace("\\", "/")
    hash_at = text.find("#")
    if hash_at != -1:
        text = text[:hash_at].strip()
    if text.casefold().endswith(".md"):
        text = text[:-3].strip()

    parts: list[str] = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return "", ""
        parts.append(part)
    if not parts:
        return "", ""
    return "/".join(parts), parts[-1]


def note_path_key(path: str) -> str:
    """Vault-relative path with a trailing ``.md`` removed."""

    pure = PurePosixPath(path)
    if pure.suffix.casefold() == ".md":
        pure = pure.with_suffix("")
    text = pure.as_posix()
    return "" if text == "." else text


def parent_dir(path: str) -> str:
    """Parent of a vault-relative path, or ``""`` at the vault root."""

    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def resolve_target(
    target: str,
    notes: Sequence[NoteRef],
    source: str | None = None,
) -> str | None:
    """Return the vault-relative path of the note ``target`` names, or ``None``."""

    path_key, stem = normalize_target(target)
    if not stem:
        return None

    pool = list(notes)
    exact = [note for note in pool if note_path_key(note.path) == path_key]
    if exact:
        return _choose(exact, path_key, source).path

    if "/" in path_key:
        folded_paths = _path_matches(pool, path_key)
        if folded_paths:
            return _choose(folded_paths, path_key, source).path

    sensitive = [note for note in pool if note.stem == stem]
    if sensitive:
        return _choose(sensitive, path_key, source).path

    if "/" not in path_key:
        folded_paths = _path_matches(pool, path_key)
        if folded_paths:
            return _choose(folded_paths, path_key, source).path

    folded_stem = stem.casefold()
    insensitive = [note for note in pool if note.stem.casefold() == folded_stem]
    if insensitive:
        return _choose(insensitive, path_key, source).path
    return None


def _path_matches(notes: Sequence[NoteRef], path_key: str) -> list[NoteRef]:
    folded = path_key.casefold()
    return [note for note in notes if note_path_key(note.path).casefold() == folded]


def _choose(candidates: Sequence[NoteRef], path_key: str, source: str | None) -> NoteRef:
    chosen = list(candidates)
    if len(chosen) == 1:
        return chosen[0]

    preferred = [note for note in chosen if _path_prefers(note, path_key)]
    if preferred:
        chosen = preferred
        if len(chosen) == 1:
            return chosen[0]

    if source is not None:
        source_dir = parent_dir(source)
        same_dir = [note for note in chosen if parent_dir(note.path) == source_dir]
        if same_dir:
            chosen = same_dir
            if len(chosen) == 1:
                return chosen[0]

    return min(chosen, key=lambda note: note.path)


def _path_prefers(note: NoteRef, path_key: str) -> bool:
    key = note_path_key(note.path)
    if key == path_key or key.endswith("/" + path_key):
        return True
    folded_key = key.casefold()
    folded_target = path_key.casefold()
    return folded_key == folded_target or folded_key.endswith("/" + folded_target)
