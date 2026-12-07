"""Pinned ``requirements.txt`` lines.

A line is a component when it pins one version with ``==`` or PEP 440 ``===``
and the version does not contain a wildcard. The component name and purl use
the PEP 503 normalized project name. Extras are ignored. Environment markers
are not evaluated; the pin is still recorded.

Unpinned lines, pip options, and unrecognized lines are ignored and reported
as warnings. Editable installs, VCS URLs, and direct references are deferred:
they are skipped with a warning and do not fail the file.

This format has no dependency graph, so ``dependencies`` is omitted.
"""

from __future__ import annotations

import re

from lockfile_sbom.hashes import parse_hex_digest
from lockfile_sbom.model import Component, HashDigest, Inventory, finalize, generic_application
from lockfile_sbom.purl import normalize_pypi_name, pypi_purl

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_REQUIREMENT = re.compile(
    rf"""^
    (?P<name>{_NAME})
    (?:\[[^\]]*\])?
    \s*
    (?:
        (?P<op>===|==|~=|!=|>=|<=|>|<)
        \s*
        (?P<version>[^\s;]+)
    )?
    \s*
    (?P<rest>.*)
    $
    """,
    re.VERBOSE,
)
_HASH_TOKEN = re.compile(
    r"--hash=(?P<alg>[A-Za-z0-9_+-]+):(?P<digest>[A-Fa-f0-9]+)"
)
_EDITABLE = re.compile(r"^(-e|--editable)(\s+|=|$)")
_DIRECT = re.compile(rf"^{_NAME}(?:\[[^\]]*\])?\s+@\s+\S")
_VCS_PREFIXES = ("git+", "hg+", "svn+", "bzr+", "git://", "hg://", "svn://", "bzr://")
_URL_PREFIXES = ("http://", "https://", "file:", "ftp://")


def parse_requirements(text: str, *, filename: str = "requirements.txt") -> Inventory:
    warnings: list[str] = []
    by_purl: dict[str, Component] = {}
    order: list[str] = []
    versions_by_name: dict[str, set[str]] = {}
    last_pinned: Component | None = None

    for lineno, line in _logical_lines(text):
        if not line:
            continue
        loc = f"{filename}:{lineno}"
        if _EDITABLE.match(line):
            warnings.append(f"{loc}: editable requirement skipped (deferred): {line}")
            last_pinned = None
            continue
        if line.startswith("-"):
            if last_pinned is not None and _hash_only(line):
                _attach_hashes(last_pinned, line, loc, warnings)
                continue
            warnings.append(f"{loc}: option ignored: {line}")
            last_pinned = None
            continue
        if _is_vcs(line):
            warnings.append(f"{loc}: VCS requirement skipped (deferred): {line}")
            last_pinned = None
            continue
        if _is_url_or_archive(line):
            warnings.append(f"{loc}: direct reference skipped (deferred): {line}")
            last_pinned = None
            continue
        body = _split_marker(line)
        if _DIRECT.match(body):
            target = body.split("@", 1)[1].strip()
            kind = "VCS" if _is_vcs(target) else "direct reference"
            warnings.append(f"{loc}: {kind} requirement skipped (deferred): {line}")
            last_pinned = None
            continue
        match = _REQUIREMENT.match(body)
        if match is None:
            warnings.append(f"{loc}: unrecognized line ignored: {line}")
            last_pinned = None
            continue
        name = match["name"]
        operator = match["op"]
        version = match["version"]
        rest = match["rest"] or ""
        if operator not in {"==", "==="} or not version or "*" in version:
            warnings.append(f"{loc}: unpinned requirement ignored: {line}")
            last_pinned = None
            continue

        normalized = normalize_pypi_name(name)
        purl = pypi_purl(name, version)
        prior_versions = versions_by_name.setdefault(normalized, set())
        if prior_versions and version not in prior_versions:
            already = ", ".join(sorted(prior_versions))
            warnings.append(
                f"{loc}: {normalized} is also pinned at {already}; recording {version} as well"
            )
        prior_versions.add(version)
        hashes = _hashes_from_rest(rest, loc, warnings)
        existing = by_purl.get(purl)
        if existing is None:
            component = Component(
                type="library",
                name=normalized,
                version=version,
                purl=purl,
                bom_ref=purl,
                hashes=hashes,
            )
            by_purl[purl] = component
            order.append(purl)
            last_pinned = component
        else:
            _merge_new_hashes(existing, hashes, warnings)
            last_pinned = existing

    components = [by_purl[purl] for purl in order]
    root = generic_application()
    return Inventory(
        root=root,
        components=finalize(root, components, warnings),
        edges=None,
        warnings=warnings,
    )


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Join ``\\`` continuations after stripping `` #`` comments. Yields (lineno, text)."""

    logical: list[tuple[int, str]] = []
    buffer: list[str] | None = None
    start = 1
    for lineno, raw in enumerate(text.splitlines(), 1):
        piece = _strip_comment(raw).strip()
        if piece.endswith("\\"):
            fragment = piece[:-1].strip()
            if buffer is None:
                buffer = [fragment]
                start = lineno
            else:
                buffer.append(fragment)
            continue
        if buffer is not None:
            buffer.append(piece)
            logical.append((start, " ".join(part for part in buffer if part).strip()))
            buffer = None
        else:
            logical.append((lineno, piece))
    if buffer is not None:
        logical.append((start, " ".join(part for part in buffer if part).strip()))
    return logical


def _strip_comment(line: str) -> str:
    """Drop a ``#`` comment that starts a line or follows whitespace.

    ``#`` inside a URL fragment (``...#egg=name``) has no preceding whitespace
    and is preserved. Quotes suppress the comment marker.
    """

    in_single = False
    in_double = False
    for index, char in enumerate(line):
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1].isspace():
                return line[:index]
    return line


def _split_marker(line: str) -> str:
    in_single = False
    in_double = False
    for index, char in enumerate(line):
        if char == "'" and not in_double:
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
        elif char == ";" and not in_single and not in_double:
            return line[:index].strip()
    return line.strip()


def _is_vcs(line: str) -> bool:
    lowered = line.lower()
    return lowered.startswith(_VCS_PREFIXES)


def _is_url_or_archive(line: str) -> bool:
    lowered = line.lower()
    if lowered.startswith(_URL_PREFIXES) or lowered.startswith(("./", "/")):
        return True
    return lowered.endswith((".whl", ".tar.gz", ".zip", ".tgz"))


def _hash_only(line: str) -> bool:
    if "--hash=" not in line:
        return False
    return _HASH_TOKEN.sub(" ", line).strip() == ""


def _hashes_from_rest(rest: str, loc: str, warnings: list[str]) -> list[HashDigest]:
    if not rest.strip():
        return []
    found: list[HashDigest] = []
    seen: set[str] = set()
    for match in _HASH_TOKEN.finditer(rest):
        digest = parse_hex_digest(
            match["digest"],
            algorithm=match["alg"],
            subject=loc,
            warnings=warnings,
        )
        if digest is not None and digest.alg not in seen:
            seen.add(digest.alg)
            found.append(digest)
    leftover = _HASH_TOKEN.sub(" ", rest)
    leftover = " ".join(leftover.split())
    if leftover:
        warnings.append(f"{loc}: ignoring trailing tokens {leftover!r}")
    return found


def _attach_hashes(component: Component, line: str, loc: str, warnings: list[str]) -> None:
    _merge_new_hashes(component, _hashes_from_rest(line, loc, warnings), warnings)


def _merge_new_hashes(
    component: Component, hashes: list[HashDigest], warnings: list[str]
) -> None:
    have = {digest.alg: digest.content for digest in component.hashes}
    for digest in hashes:
        current = have.get(digest.alg)
        if current is None:
            component.hashes.append(digest)
            have[digest.alg] = digest.content
        elif current != digest.content:
            warnings.append(
                f"{component.bom_ref}: conflicting {digest.alg} hash; keeping the first"
            )
