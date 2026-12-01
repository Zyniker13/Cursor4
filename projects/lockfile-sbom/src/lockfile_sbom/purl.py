"""Package URL builders for the ecosystems this tool emits.

Encoding follows the purl spec: each path segment is percent-encoded, ``@`` in
an npm scope becomes ``%40``, and ``+`` in a version becomes ``%2B``.
"""

from __future__ import annotations

import re
from urllib.parse import quote

_PYPI_SEPARATORS = re.compile(r"[-_.]+")


def encode_segment(value: str) -> str:
    """Percent-encode one purl segment. Slashes are encoded."""

    return quote(value, safe="")


def normalize_pypi_name(name: str) -> str:
    """PEP 503 name: lowercase, and collapse runs of ``-``, ``_``, and ``.`` to ``-``."""

    return _PYPI_SEPARATORS.sub("-", name).lower()


def _qualifiers(qualifiers: dict[str, str] | None) -> str:
    if not qualifiers:
        return ""
    parts = [
        f"{encode_segment(key)}={encode_segment(qualifiers[key])}"
        for key in sorted(qualifiers)
    ]
    return "?" + "&".join(parts)


def npm_purl(name: str, version: str | None = None) -> str:
    """``pkg:npm/lodash@4.17.21`` or ``pkg:npm/%40scope/name@version``."""

    if name.startswith("@") and "/" in name[1:]:
        scope, package = name.split("/", 1)
        path = f"{encode_segment(scope)}/{encode_segment(package)}"
    else:
        path = encode_segment(name)
    purl = f"pkg:npm/{path}"
    if version:
        purl += "@" + encode_segment(version)
    return purl


def cargo_purl(
    name: str, version: str, qualifiers: dict[str, str] | None = None
) -> str:
    """``pkg:cargo/name@version``. Qualifiers are only added to disambiguate sources."""

    return f"pkg:cargo/{encode_segment(name)}@{encode_segment(version)}" + _qualifiers(
        qualifiers
    )


def golang_purl(module: str, version: str) -> str:
    """``pkg:golang/github.com/foo/bar@v1.2.3``. The module path keeps its case."""

    path = "/".join(encode_segment(part) for part in module.split("/"))
    return f"pkg:golang/{path}@{encode_segment(version)}"


def pypi_purl(name: str, version: str) -> str:
    """``pkg:pypi/<pep503-name>@version``."""

    normalized = normalize_pypi_name(name)
    return f"pkg:pypi/{encode_segment(normalized)}@{encode_segment(version)}"
