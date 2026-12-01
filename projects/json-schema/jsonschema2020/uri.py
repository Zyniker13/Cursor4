"""RFC 3986 reference resolution that keeps non-HTTP schemes intact.

``urllib.parse.urljoin`` drops fragment-only references against URNs and other
schemes that are not in its relative-resolution allow list. JSON Schema base
URIs include ``urn:``, ``tag:``, ``file:``, and arbitrary schemes, so resolution
is implemented here.
"""

from __future__ import annotations

import re

_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*")


def split_uri(uri: str) -> tuple[str, bool, str, str, str, str]:
    """Return scheme, has_authority, authority, path, query, fragment."""
    fragment = ""
    if "#" in uri:
        uri, fragment = uri.split("#", 1)
    query = ""
    if "?" in uri:
        uri, query = uri.split("?", 1)
    scheme = ""
    rest = uri
    if ":" in uri:
        possible, after = uri.split(":", 1)
        if possible and _SCHEME_RE.fullmatch(possible):
            scheme = possible
            rest = after
    has_authority = False
    authority = ""
    path = rest
    if rest.startswith("//"):
        has_authority = True
        rest = rest[2:]
        slash = rest.find("/")
        if slash == -1:
            authority = rest
            path = ""
        else:
            authority = rest[:slash]
            path = rest[slash:]
    return scheme, has_authority, authority, path, query, fragment


def recompose(
    scheme: str,
    has_authority: bool,
    authority: str,
    path: str,
    query: str,
    fragment: str,
) -> str:
    parts: list[str] = []
    if scheme:
        parts.append(scheme)
        parts.append(":")
    if has_authority:
        parts.append("//")
        parts.append(authority)
    parts.append(path)
    if query:
        parts.append("?")
        parts.append(query)
    if fragment:
        parts.append("#")
        parts.append(fragment)
    return "".join(parts)


def without_fragment(uri: str) -> str:
    scheme, has_authority, authority, path, query, _fragment = split_uri(uri)
    return recompose(scheme, has_authority, authority, path, query, "")


def fragment_of(uri: str) -> str:
    return split_uri(uri)[5]


def _remove_dot_segments(path: str) -> str:
    """RFC 3986 section 5.2.4."""
    output: list[str] = []
    remaining = path
    while remaining:
        if remaining.startswith("../"):
            remaining = remaining[3:]
        elif remaining.startswith("./"):
            remaining = remaining[2:]
        elif remaining.startswith("/./"):
            remaining = "/" + remaining[3:]
        elif remaining == "/.":
            remaining = "/"
        elif remaining.startswith("/../"):
            remaining = "/" + remaining[4:]
            if output:
                output.pop()
        elif remaining == "/..":
            remaining = "/"
            if output:
                output.pop()
        elif remaining in (".", ".."):
            remaining = ""
        else:
            if remaining.startswith("/"):
                slash = remaining.find("/", 1)
            else:
                slash = remaining.find("/")
            if slash == -1:
                segment = remaining
                remaining = ""
            else:
                segment = remaining[:slash]
                remaining = remaining[slash:]
            output.append(segment)
    return "".join(output)


def _merge(base_has_authority: bool, base_path: str, relative_path: str) -> str:
    if base_has_authority and base_path == "":
        return "/" + relative_path
    slash = base_path.rfind("/")
    if slash >= 0:
        return base_path[: slash + 1] + relative_path
    return relative_path


def resolve_uri(base: str, ref: str) -> str:
    """Resolve a URI reference against a base URI."""
    if ref == "":
        return base
    bscheme, bauth_present, bauth, bpath, bquery, _bfrag = split_uri(base or "")
    rscheme, rauth_present, rauth, rpath, rquery, rfrag = split_uri(ref)
    if rscheme:
        scheme = rscheme
        has_authority = rauth_present
        authority = rauth
        path = _remove_dot_segments(rpath)
        query = rquery
    else:
        scheme = bscheme
        if rauth_present:
            has_authority = True
            authority = rauth
            path = _remove_dot_segments(rpath)
            query = rquery
        else:
            has_authority = bauth_present
            authority = bauth
            if rpath == "":
                path = bpath
                query = rquery if rquery else bquery
            else:
                if rpath.startswith("/"):
                    path = _remove_dot_segments(rpath)
                else:
                    path = _remove_dot_segments(_merge(bauth_present, bpath, rpath))
                query = rquery
    return recompose(scheme, has_authority, authority, path, query, rfrag)
