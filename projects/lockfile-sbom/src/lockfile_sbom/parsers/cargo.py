"""Cargo.lock parser.

Reads the ``[[package]]`` tables used by lockfile versions 2, 3, and 4 via the
stdlib TOML parser. A package with no ``source`` is a path or workspace member.
Checksums come from the package's ``checksum`` field (v3 and later) or, when
that is absent, from the v2 ``[metadata]`` table.

Dependency strings have one of three shapes, all of which Cargo emits:

* ``name``
* ``name version``
* ``name version (source)``

The root component is the only local package when there is exactly one, or the
only local package that nothing else depends on. A virtual workspace with
several such packages uses the generic application component instead.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.hashes import parse_hex_digest
from lockfile_sbom.model import Component, HashDigest, Inventory, finalize, generic_application
from lockfile_sbom.purl import cargo_purl

_METADATA_CHECKSUM = re.compile(
    r"^checksum (?P<name>\S+) (?P<version>\S+) \((?P<source>.*)\)$"
)


@dataclass
class _Package:
    index: int
    name: str
    version: str
    source: str | None
    hashes: list[HashDigest] = field(default_factory=list)
    dep_specs: list[str] = field(default_factory=list)
    purl: str = ""


def parse_cargo(text: str, *, filename: str = "Cargo.lock") -> Inventory:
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
    metadata_checksums = _metadata_checksums(data.get("metadata"))
    packages: list[_Package] = []
    for index, raw in enumerate(raw_packages):
        if not isinstance(raw, dict):
            raise LockfileError(f"{filename}: package {index} is not a table")
        packages.append(_read_package(index, raw, metadata_checksums, filename, warnings))
    _assign_purls(packages, filename, warnings)

    incoming = [0] * len(packages)
    resolved: list[list[_Package]] = []
    for package in packages:
        targets = _resolve_deps(package, packages, filename, warnings)
        resolved.append(targets)
        for target in targets:
            incoming[target.index] += 1

    root_package = _choose_root(packages, incoming)
    edges: dict[str, set[str]] = {}
    for package, targets in zip(packages, resolved, strict=True):
        edges.setdefault(package.purl, set()).update(target.purl for target in targets)

    if root_package is None:
        root = generic_application()
        component_packages = packages
        edges.setdefault(root.bom_ref, set()).update(
            package.purl for package in _generic_targets(packages, incoming)
        )
    else:
        root = _as_component(root_package, type_name="application")
        component_packages = [
            package for package in packages if package.index != root_package.index
        ]

    components = [_as_component(package, type_name="library") for package in component_packages]
    components = finalize(root, components, warnings)
    return Inventory(root=root, components=components, edges=edges, warnings=warnings)


def _read_package(
    index: int,
    raw: dict,
    metadata_checksums: dict[tuple[str, str, str], str],
    filename: str,
    warnings: list[str],
) -> _Package:
    name = raw.get("name")
    version = raw.get("version")
    if not isinstance(name, str) or not name:
        raise LockfileError(f"{filename}: package {index} is missing name")
    if not isinstance(version, str) or not version:
        raise LockfileError(f"{filename}: package {name!r} is missing version")
    source = raw.get("source")
    if source is not None and not isinstance(source, str):
        raise LockfileError(f"{filename}: package {name} source is not a string")
    source = source or None

    dep_specs: list[str] = []
    raw_deps = raw.get("dependencies", [])
    if raw_deps is None:
        raw_deps = []
    if not isinstance(raw_deps, list) or not all(isinstance(item, str) for item in raw_deps):
        raise LockfileError(f"{filename}: package {name} dependencies must be an array of strings")
    dep_specs.extend(raw_deps)

    checksum = raw.get("checksum")
    if checksum is None and source is not None:
        checksum = metadata_checksums.get((name, version, source))
    hashes: list[HashDigest] = []
    if isinstance(checksum, str) and checksum.strip():
        digest = parse_hex_digest(
            checksum,
            algorithm="sha256",
            subject=f"{filename}: {name}@{version}",
            warnings=warnings,
        )
        if digest is not None:
            hashes.append(digest)
    elif checksum is not None:
        warnings.append(f"{filename}: {name}@{version} checksum is not a string; hash omitted")

    return _Package(
        index=index,
        name=name,
        version=version,
        source=source,
        hashes=hashes,
        dep_specs=dep_specs,
    )


def _metadata_checksums(metadata: object) -> dict[tuple[str, str, str], str]:
    found: dict[tuple[str, str, str], str] = {}
    if not isinstance(metadata, dict):
        return found
    for key, value in metadata.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        match = _METADATA_CHECKSUM.match(key)
        if match is None:
            continue
        found[(match["name"], match["version"], match["source"])] = value
    return found


def _assign_purls(packages: list[_Package], filename: str, warnings: list[str]) -> None:
    groups: dict[tuple[str, str], list[_Package]] = {}
    for package in packages:
        groups.setdefault((package.name, package.version), []).append(package)
    used: dict[str, _Package] = {}
    for (name, version), group in groups.items():
        qualify = len(group) > 1
        for package in group:
            qualifiers = None
            if qualify:
                qualifiers = {
                    "source": package.source if package.source else f"local-{package.index}"
                }
            purl = cargo_purl(name, version, qualifiers)
            if purl in used:
                warnings.append(f"{filename}: duplicate package identity {purl}; disambiguating")
                joiner = "&" if "?" in purl else "?"
                purl = f"{purl}{joiner}duplicate={package.index}"
            used[purl] = package
            package.purl = purl


def _parse_dep_spec(spec: str) -> tuple[str, str | None, str | None]:
    text = spec.strip()
    source = None
    if text.endswith(")") and " (" in text:
        head, source = text.rsplit(" (", 1)
        source = source[:-1]
    else:
        head = text
    parts = head.split(" ")
    if len(parts) == 1 and parts[0]:
        return parts[0], None, source
    if len(parts) == 2 and parts[0] and parts[1]:
        return parts[0], parts[1], source
    raise LockfileError(f"unrecognized Cargo dependency entry {spec!r}")


def _resolve_deps(
    package: _Package,
    packages: list[_Package],
    filename: str,
    warnings: list[str],
) -> list[_Package]:
    targets: list[_Package] = []
    seen: set[str] = set()
    for spec in package.dep_specs:
        try:
            name, version, source = _parse_dep_spec(spec)
        except LockfileError:
            warnings.append(
                f"{filename}: {package.name} {package.version} has unrecognized dependency {spec!r}"
            )
            continue
        match = _lookup(packages, name, version, source)
        if match is None:
            warnings.append(
                f"{filename}: {package.name} {package.version} depends on {spec!r}, "
                "which does not match a single package"
            )
            continue
        if match.purl == package.purl or match.purl in seen:
            continue
        seen.add(match.purl)
        targets.append(match)
    return targets


def _lookup(
    packages: list[_Package],
    name: str,
    version: str | None,
    source: str | None,
) -> _Package | None:
    if version and source:
        exact = [
            package
            for package in packages
            if package.name == name and package.version == version and package.source == source
        ]
        if len(exact) == 1:
            return exact[0]
    if version:
        by_version = [
            package
            for package in packages
            if package.name == name and package.version == version
        ]
        if source:
            sourced = [package for package in by_version if package.source == source]
            if len(sourced) == 1:
                return sourced[0]
        if len(by_version) == 1:
            return by_version[0]
        return None
    by_name = [package for package in packages if package.name == name]
    if len(by_name) == 1:
        return by_name[0]
    return None


def _choose_root(packages: list[_Package], incoming: list[int]) -> _Package | None:
    local = [package for package in packages if not package.source]
    if len(local) == 1:
        return local[0]
    local_roots = [package for package in local if incoming[package.index] == 0]
    if len(local_roots) == 1:
        return local_roots[0]
    return None


def _generic_targets(packages: list[_Package], incoming: list[int]) -> list[_Package]:
    local = [package for package in packages if not package.source]
    pool = local or packages
    roots = [package for package in pool if incoming[package.index] == 0]
    return roots or list(pool)


def _as_component(package: _Package, *, type_name: str) -> Component:
    return Component(
        type=type_name,
        name=package.name,
        version=package.version,
        purl=package.purl,
        bom_ref=package.purl,
        hashes=list(package.hashes),
    )
