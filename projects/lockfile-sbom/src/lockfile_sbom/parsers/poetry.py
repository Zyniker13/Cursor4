"""Poetry ``poetry.lock`` package name and version.

Each ``[[package]]`` table becomes one library component. The purl uses the
PEP 503 normalized name, matching ``requirements.txt``. Poetry records
dependency constraints rather than resolved package edges, so the inventory
has no dependency graph and the CycloneDX ``dependencies`` array is omitted.

The root project lives in ``pyproject.toml``, not in the lockfile, so the root
component is the generic application. Distribution-file hashes are not emitted:
one package usually has several files and therefore several digests.
"""

from __future__ import annotations

import tomllib

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.model import Component, Inventory, finalize, generic_application
from lockfile_sbom.purl import normalize_pypi_name, pypi_purl


def parse_poetry(text: str, *, filename: str = "poetry.lock") -> Inventory:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LockfileError(f"{filename}: invalid TOML ({exc})") from exc
    if not isinstance(data, dict):
        raise LockfileError(f"{filename}: expected a TOML table")
    raw_packages = data.get("package")
    if not isinstance(raw_packages, list) or not raw_packages:
        raise LockfileError(f"{filename}: no [[package]] entries")

    warnings: list[str] = []
    by_purl: dict[str, Component] = {}
    order: list[str] = []
    versions_by_name: dict[str, set[str]] = {}
    for index, raw in enumerate(raw_packages):
        if not isinstance(raw, dict):
            raise LockfileError(f"{filename}: package {index} is not a table")
        name = raw.get("name")
        version = raw.get("version")
        if not isinstance(name, str) or not name.strip():
            raise LockfileError(f"{filename}: package {index} is missing name")
        if not isinstance(version, str) or not version.strip():
            shown = name.strip()
            raise LockfileError(f"{filename}: package {shown!r} is missing version")
        name = name.strip()
        version = version.strip()
        normalized = normalize_pypi_name(name)
        purl = pypi_purl(name, version)
        prior = versions_by_name.setdefault(normalized, set())
        if prior and version not in prior:
            already = ", ".join(sorted(prior))
            warnings.append(
                f"{filename}: {normalized} is also pinned at {already}; recording {version} as well"
            )
        prior.add(version)
        if purl in by_purl:
            warnings.append(f"{filename}: duplicate package {purl}; keeping the first")
            continue
        by_purl[purl] = Component(
            type="library",
            name=normalized,
            version=version,
            purl=purl,
            bom_ref=purl,
        )
        order.append(purl)

    root = generic_application()
    components = finalize(root, [by_purl[purl] for purl in order], warnings)
    return Inventory(root=root, components=components, edges=None, warnings=warnings)
