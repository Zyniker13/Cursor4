"""npm ``package-lock.json`` versions 2 and 3.

Both revisions carry a ``packages`` map. Version 2 also has a legacy
``dependencies`` tree; that tree is ignored so a single resolver covers both
files. Package identity is the npm name plus version (the purl). The same
version reached through two paths, including an alias path, is one component.
A nested ``node_modules`` copy with a different version stays a second component.

Dependency names are resolved the way Node looks them up: from the requiring
package's directory, walk toward the root and take the first
``node_modules/<name>`` entry. ``link: true`` entries point at another packages
key via ``resolved`` and are not themselves components.
"""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass, field

from lockfile_sbom.errors import LockfileError, UnsupportedLockfile
from lockfile_sbom.hashes import parse_sri
from lockfile_sbom.model import Component, HashDigest, Inventory, finalize, generic_application
from lockfile_sbom.purl import npm_purl

_DEP_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)


@dataclass
class _Package:
    path: str
    name: str
    version: str | None
    hashes: list[HashDigest]
    dependencies: list[tuple[str, object]] = field(default_factory=list)
    optional: set[str] = field(default_factory=set)
    bom_ref: str = ""
    purl: str | None = None

    @property
    def label(self) -> str:
        if self.name and self.version:
            return f"{self.name}@{self.version}"
        return self.name or self.path or "<root>"


def node_modules_candidates(from_path: str, dep_name: str) -> list[str]:
    """``node_modules`` keys Node would search for ``dep_name``, nearest first."""

    bases: list[str] = []
    current = from_path
    while True:
        bases.append(current)
        if current == "":
            break
        marker = "/node_modules/"
        index = current.rfind(marker)
        current = "" if index == -1 else current[:index]
    found: list[str] = []
    for base in bases:
        if base:
            found.append(f"{base}/node_modules/{dep_name}")
        else:
            found.append(f"node_modules/{dep_name}")
    return found


def parse_npm(text: str, *, filename: str = "package-lock.json") -> Inventory:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LockfileError(
            f"{filename}: invalid JSON ({exc.msg} at line {exc.lineno})"
        ) from exc
    if not isinstance(data, dict):
        raise LockfileError(f"{filename}: expected a JSON object")

    version = _lockfile_version(data.get("lockfileVersion"))
    if version not in (2, 3):
        shown = data.get("lockfileVersion")
        raise UnsupportedLockfile(
            f"{filename}: npm lockfileVersion {shown!r} is not supported (only v2 and v3)"
        )
    raw_packages = data.get("packages")
    if not isinstance(raw_packages, dict):
        raise LockfileError(
            f"{filename}: lockfileVersion {version} is missing the packages map"
        )

    warnings: list[str] = []
    packages = _normalize_packages(raw_packages, filename, warnings)
    if "" not in packages and not isinstance(data.get("name"), str):
        warnings.append(f'{filename}: packages map has no "" root entry')
    links = _link_index(packages, filename, warnings)
    records = _real_packages(packages, data, filename, warnings)
    root_record = records.pop("", None)
    root = _root_component(root_record, data)
    if root_record is None:
        root_record = _Package(path="", name=root.name, version=root.version, hashes=[])

    edges: dict[str, set[str]] = {}
    _collect_edges(root_record, root.bom_ref, records, links, edges, filename, warnings)

    components: list[Component] = []
    for record in records.values():
        if not record.version or not record.purl or not record.bom_ref:
            continue
        components.append(
            Component(
                type="library",
                name=record.name,
                version=record.version,
                purl=record.purl,
                bom_ref=record.bom_ref,
                hashes=list(record.hashes),
            )
        )
        _collect_edges(record, record.bom_ref, records, links, edges, filename, warnings)

    components = finalize(root, components, warnings)
    return Inventory(root=root, components=components, edges=edges, warnings=warnings)


def _lockfile_version(value: object) -> int | None:
    # bool is a subclass of int; reject it so ``true`` is not version 1.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _normalize_packages(
    packages: dict, filename: str, warnings: list[str]
) -> dict[str, dict]:
    normalized: dict[str, dict] = {}
    for path, entry in packages.items():
        if not isinstance(path, str):
            continue
        key = path.replace("\\", "/").strip()
        if key in normalized:
            warnings.append(f"{filename}: duplicate packages entry {key!r}; keeping the first")
            continue
        if not isinstance(entry, dict):
            warnings.append(f"{filename}: packages[{key!r}] is not an object; skipped")
            continue
        normalized[key] = entry
    return normalized


def _link_index(
    packages: dict[str, dict], filename: str, warnings: list[str]
) -> dict[str, str]:
    links: dict[str, str] = {}
    for path, entry in packages.items():
        if path == "" or entry.get("link") is not True:
            continue
        if isinstance(entry.get("version"), str) and entry.get("version"):
            continue
        resolved = entry.get("resolved")
        if not isinstance(resolved, str) or _is_url(resolved):
            warnings.append(f"{filename}: link {path} has no resolvable target; skipped")
            continue
        links[path] = posixpath.normpath(resolved)
    return links


def _real_packages(
    packages: dict[str, dict], data: dict, filename: str, warnings: list[str]
) -> dict[str, _Package]:
    link_paths = {
        path
        for path, entry in packages.items()
        if path != ""
        and entry.get("link") is True
        and not (isinstance(entry.get("version"), str) and entry.get("version"))
    }
    records: dict[str, _Package] = {}
    for path, entry in packages.items():
        if path in link_paths:
            continue
        record = _package_from_entry(path, entry, data, filename, warnings)
        if record is not None:
            records[path] = record
    return records


def _package_from_entry(
    path: str,
    entry: dict,
    data: dict,
    filename: str,
    warnings: list[str],
) -> _Package | None:
    name = _entry_name(path, entry)
    version = entry.get("version")
    if path == "":
        if not isinstance(name, str) or not name:
            name = data.get("name") if isinstance(data.get("name"), str) else None
        if not isinstance(version, str) or not version:
            top_version = data.get("version")
            version = top_version if isinstance(top_version, str) and top_version else None
    else:
        version = version if isinstance(version, str) and version else None

    if path != "" and (not name or not isinstance(version, str) or not version):
        warnings.append(f"{filename}: skipping {path}: no package name and version")
        return None

    name = name if isinstance(name, str) and name else ""
    version = version if isinstance(version, str) and version else None
    subject = f"{filename}: {name}@{version}" if name and version else f"{filename}: {path or '<root>'}"
    hashes: list[HashDigest] = []
    integrity = entry.get("integrity")
    if isinstance(integrity, str) and integrity.strip():
        hashes = parse_sri(integrity, subject=subject, warnings=warnings)

    dependencies, optional = _dependency_lists(entry, filename, path or "<root>", warnings)
    purl = npm_purl(name, version) if name and version else (npm_purl(name) if name else None)
    return _Package(
        path=path,
        name=name,
        version=version,
        hashes=hashes,
        dependencies=dependencies,
        optional=optional,
        purl=purl,
        bom_ref=purl or "",
    )


def _entry_name(path: str, entry: dict) -> str | None:
    declared = entry.get("name")
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    if path == "":
        return None
    if "node_modules/" not in f"{path}/" and not path.startswith("node_modules/"):
        return None
    tail = path.split("node_modules/")[-1]
    parts = [part for part in tail.split("/") if part]
    if not parts:
        return None
    if parts[0].startswith("@") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0]


def _dependency_lists(
    entry: dict, filename: str, label: str, warnings: list[str]
) -> tuple[list[tuple[str, object]], set[str]]:
    names: list[tuple[str, object]] = []
    seen: set[str] = set()
    optional: set[str] = set()
    for field_name in _DEP_FIELDS:
        raw = entry.get(field_name)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            warnings.append(f"{filename}: {label} field {field_name} is not an object; ignored")
            continue
        for dep_name, spec in raw.items():
            if not isinstance(dep_name, str) or not dep_name:
                continue
            if dep_name not in seen:
                names.append((dep_name, spec))
                seen.add(dep_name)
            if field_name == "optionalDependencies":
                optional.add(dep_name)
    bundled = entry.get("bundledDependencies", entry.get("bundleDependencies"))
    if isinstance(bundled, list):
        for dep_name in bundled:
            if isinstance(dep_name, str) and dep_name and dep_name not in seen:
                names.append((dep_name, None))
                seen.add(dep_name)
    meta = entry.get("peerDependenciesMeta")
    if isinstance(meta, dict):
        for dep_name, info in meta.items():
            if isinstance(dep_name, str) and isinstance(info, dict) and info.get("optional") is True:
                optional.add(dep_name)
    return names, optional


def _root_component(record: _Package | None, data: dict) -> Component:
    hashes = list(record.hashes) if record is not None else []
    name = record.name if record is not None and record.name else None
    version = record.version if record is not None else None
    if not name:
        top_name = data.get("name")
        top_version = data.get("version")
        if isinstance(top_name, str) and top_name:
            name = top_name
            if version is None and isinstance(top_version, str) and top_version:
                version = top_version
    if not name:
        root = generic_application()
        root.hashes = hashes
        return root
    purl = npm_purl(name, version) if version else npm_purl(name)
    return Component(
        type="application",
        name=name,
        version=version,
        purl=purl,
        bom_ref=purl,
        hashes=hashes,
    )


def _collect_edges(
    record: _Package,
    ref: str,
    records: dict[str, _Package],
    links: dict[str, str],
    edges: dict[str, set[str]],
    filename: str,
    warnings: list[str],
) -> None:
    bucket = edges.setdefault(ref, set())
    for dep_name, spec in record.dependencies:
        resolved = _resolve(record.path, dep_name, records, links)
        if resolved is None or not resolved.bom_ref:
            if dep_name not in record.optional:
                rendered = spec if isinstance(spec, str) else ""
                suffix = f" ({rendered})" if rendered else ""
                warnings.append(
                    f"{filename}: {record.label} depends on {dep_name}{suffix}, "
                    "which is not in the packages map"
                )
            continue
        if resolved.bom_ref != ref:
            bucket.add(resolved.bom_ref)


def _resolve(
    from_path: str,
    dep_name: str,
    records: dict[str, _Package],
    links: dict[str, str],
) -> _Package | None:
    for candidate in node_modules_candidates(from_path, dep_name):
        target = _follow_link(candidate, links)
        record = records.get(target)
        if record is not None and record.bom_ref:
            return record
    return None


def _follow_link(path: str, links: dict[str, str]) -> str:
    seen: set[str] = set()
    current = path
    while current in links and current not in seen:
        seen.add(current)
        current = links[current]
    return current


def _is_url(value: str) -> bool:
    return value.startswith(("http://", "https://"))
