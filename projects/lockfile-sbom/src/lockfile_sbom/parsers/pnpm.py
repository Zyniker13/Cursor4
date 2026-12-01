"""pnpm ``pnpm-lock.yaml`` lockfileVersion 6 and 9.

Version 6 stores package snapshots under ``packages`` with keys such as
``/name@version`` and ``/@scope/name@version(peer@version)``. Version 9 splits
metadata (``packages``, keys ``name@version``) from the dependency graph
(``snapshots``). Peer-dependency and ``patch_hash`` suffixes in parentheses
select a snapshot, but the component identity is the package name and version:
two peer variants of the same version are one component.

The lockfile does not name the root project. The root component is the generic
application, and it depends on every importer's direct dependencies. A
single-project v6 file hoists those maps to the top level; that is importer
``.``. ``link:`` and ``file:`` versions are workspace paths and are not edges.

Integrity strings use the same Subresource Integrity form as npm.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from lockfile_sbom.errors import LockfileError, UnsupportedLockfile
from lockfile_sbom.hashes import parse_sri
from lockfile_sbom.model import Component, HashDigest, Inventory, finalize, generic_application
from lockfile_sbom.purl import npm_purl

_PACKAGE_FIELDS = ("dependencies", "optionalDependencies")
_IMPORTER_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)
_LOCAL_PREFIXES = ("link:", "file:", "workspace:")
_DROP_YAML_TAGS = {
    "tag:yaml.org,2002:bool",
    "tag:yaml.org,2002:float",
    "tag:yaml.org,2002:timestamp",
}


class _LockfileLoader(yaml.SafeLoader):
    """Safe loader that keeps versions as text.

    PyYAML's float resolver turns ``1.0`` into a number and, on older
    resolvers, can collapse ``1.10``. Bool and timestamp resolvers can also
    rewrite package names. Integers are still numbers and are stringified
    later; ``true`` / ``false`` stay strings and are read with :func:`_is_true`.
    """


_LockfileLoader.yaml_implicit_resolvers = {
    character: [(tag, pattern) for tag, pattern in resolvers if tag not in _DROP_YAML_TAGS]
    for character, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


@dataclass
class _Record:
    name: str
    version: str
    purl: str
    hashes: list[HashDigest] = field(default_factory=list)
    deps: list[tuple[str, object, bool]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.name}@{self.version}"


def parse_pnpm(text: str, *, filename: str = "pnpm-lock.yaml") -> Inventory:
    data = _load(text, filename)
    major = _lockfile_major(data, filename)
    warnings: list[str] = []
    packages = _mapping(data.get("packages"), filename, "packages")
    snapshots: dict | None
    if major == 9 and "snapshots" in data:
        snapshots = _mapping(data.get("snapshots"), filename, "snapshots")
    else:
        snapshots = None

    records: dict[tuple[str, str], _Record] = {}
    for key, entry in packages.items():
        _add_package(
            records,
            key,
            entry,
            filename,
            warnings,
            take_deps=snapshots is None,
        )
    if snapshots is not None:
        for key, entry in snapshots.items():
            _add_snapshot(records, key, entry, filename, warnings)

    root = generic_application()
    edges: dict[str, set[str]] = {root.bom_ref: set()}
    for record in records.values():
        bucket = edges.setdefault(record.purl, set())
        for dep_name, spec, optional in record.deps:
            _add_edge(
                bucket,
                record.purl,
                record.label,
                dep_name,
                spec,
                optional,
                records,
                filename,
                warnings,
            )
    for importer_id, importer in _importers(data, filename, warnings).items():
        label = "importer ." if importer_id == "." else f"importer {importer_id}"
        for dep_name, spec, optional in _dependency_list(
            importer, _IMPORTER_FIELDS, filename, label, warnings
        ):
            _add_edge(
                edges[root.bom_ref],
                root.bom_ref,
                label,
                dep_name,
                spec,
                optional,
                records,
                filename,
                warnings,
            )

    components = [
        Component(
            type="library",
            name=record.name,
            version=record.version,
            purl=record.purl,
            bom_ref=record.purl,
            hashes=list(record.hashes),
        )
        for record in records.values()
    ]
    return Inventory(
        root=root,
        components=finalize(root, components, warnings),
        edges=edges,
        warnings=warnings,
    )


def _load(text: str, filename: str) -> dict:
    try:
        data = yaml.load(text, Loader=_LockfileLoader)
    except yaml.YAMLError as exc:
        raise LockfileError(f"{filename}: invalid YAML ({exc})") from exc
    if not isinstance(data, dict):
        raise LockfileError(f"{filename}: expected a YAML mapping")
    return data


def _lockfile_major(data: dict, filename: str) -> int:
    if "lockfileVersion" not in data:
        raise LockfileError(f"{filename}: missing lockfileVersion")
    shown = data.get("lockfileVersion")
    major = _major(shown)
    if major not in (6, 9):
        raise UnsupportedLockfile(
            f"{filename}: pnpm lockfileVersion {shown!r} is not supported (only 6 and 9)"
        )
    return major


def _major(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value > 0:
        return int(value)
    if isinstance(value, str):
        head = value.strip().split(".", 1)[0]
        if head.isdigit():
            return int(head)
    return None


def _mapping(value: object, filename: str, label: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise LockfileError(f"{filename}: {label} is not a mapping")
    return value


def _add_package(
    records: dict[tuple[str, str], _Record],
    key: object,
    entry: object,
    filename: str,
    warnings: list[str],
    *,
    take_deps: bool,
) -> None:
    if not isinstance(key, str):
        _warn(warnings, f"{filename}: skipping packages entry {key!r}: key is not a string")
        return
    parsed = _parse_id(key)
    if parsed is None:
        _warn(warnings, f"{filename}: skipping packages entry {key!r}: no name and version")
        return
    if not isinstance(entry, dict):
        _warn(warnings, f"{filename}: packages[{key!r}] is not a mapping; skipped")
        return
    name, version = parsed
    record = _ensure(records, name, version)
    _take_integrity(record, entry, filename, warnings)
    if take_deps:
        record.deps.extend(
            _dependency_list(entry, _PACKAGE_FIELDS, filename, record.label, warnings)
        )


def _add_snapshot(
    records: dict[tuple[str, str], _Record],
    key: object,
    entry: object,
    filename: str,
    warnings: list[str],
) -> None:
    if not isinstance(key, str):
        _warn(warnings, f"{filename}: skipping snapshot {key!r}: key is not a string")
        return
    parsed = _parse_id(key)
    if parsed is None:
        _warn(warnings, f"{filename}: skipping snapshot {key!r}: no name and version")
        return
    name, version = parsed
    record = records.get((name, version))
    if record is None:
        _warn(
            warnings,
            f"{filename}: snapshot {name}@{version} has no packages entry; dependencies skipped",
        )
        return
    if entry is None:
        entry = {}
    if not isinstance(entry, dict):
        _warn(warnings, f"{filename}: snapshot {key!r} is not a mapping; skipped")
        return
    record.deps.extend(
        _dependency_list(entry, _PACKAGE_FIELDS, filename, record.label, warnings)
    )


def _ensure(records: dict[tuple[str, str], _Record], name: str, version: str) -> _Record:
    key = (name, version)
    record = records.get(key)
    if record is None:
        record = _Record(name=name, version=version, purl=npm_purl(name, version))
        records[key] = record
    return record


def _take_integrity(record: _Record, entry: dict, filename: str, warnings: list[str]) -> None:
    resolution = entry.get("resolution")
    if resolution is None:
        return
    if not isinstance(resolution, dict):
        _warn(warnings, f"{filename}: {record.label} resolution is not a mapping; hash omitted")
        return
    integrity = resolution.get("integrity")
    if not isinstance(integrity, str) or not integrity.strip():
        return
    for digest in parse_sri(integrity, subject=f"{filename}: {record.label}", warnings=warnings):
        current = next((item for item in record.hashes if item.alg == digest.alg), None)
        if current is None:
            record.hashes.append(digest)
        elif current.content != digest.content:
            _warn(
                warnings,
                f"{filename}: {record.purl}: conflicting {digest.alg} hash; keeping the first",
            )


def _importers(data: dict, filename: str, warnings: list[str]) -> dict[str, dict]:
    raw = data.get("importers")
    if isinstance(raw, dict) and raw:
        found: dict[str, dict] = {}
        for name, entry in raw.items():
            if not isinstance(name, str):
                _warn(warnings, f"{filename}: skipping importer {name!r}: key is not a string")
                continue
            if not isinstance(entry, dict):
                _warn(warnings, f"{filename}: importer {name!r} is not a mapping; skipped")
                continue
            found[name] = entry
        return found
    if "importers" in data and raw is not None and not isinstance(raw, dict):
        raise LockfileError(f"{filename}: importers is not a mapping")
    if isinstance(raw, dict):
        # An explicit empty importers map is the whole project list.
        return {}
    hoisted: dict[str, dict] = {}
    for field_name in _IMPORTER_FIELDS:
        if field_name not in data:
            continue
        value = data.get(field_name)
        if isinstance(value, dict):
            hoisted.setdefault(".", {})[field_name] = value
        elif value is not None:
            _warn(warnings, f"{filename}: {field_name} is not a mapping; ignored")
    return hoisted


def _dependency_list(
    entry: dict,
    fields: tuple[str, ...],
    filename: str,
    label: str,
    warnings: list[str],
) -> list[tuple[str, object, bool]]:
    optional_names: set[str] = set()
    optional_map = entry.get("optionalDependencies")
    if isinstance(optional_map, dict):
        optional_names.update(name for name in optional_map if isinstance(name, str))
    meta = entry.get("peerDependenciesMeta")
    if isinstance(meta, dict):
        for name, info in meta.items():
            if isinstance(name, str) and isinstance(info, dict) and _is_true(info.get("optional")):
                optional_names.add(name)

    found: dict[str, tuple[object, bool]] = {}
    order: list[str] = []
    for field_name in fields:
        if field_name not in entry:
            continue
        raw = entry.get(field_name)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            _warn(warnings, f"{filename}: {label} field {field_name} is not a mapping; ignored")
            continue
        for name, spec in raw.items():
            if not isinstance(name, str) or not name:
                continue
            optional = field_name == "optionalDependencies" or name in optional_names
            if isinstance(spec, dict) and _is_true(spec.get("optional")):
                optional = True
            if name not in found:
                order.append(name)
                found[name] = (spec, optional)
            elif optional:
                found[name] = (found[name][0], True)
    return [(name, found[name][0], found[name][1]) for name in order]


def _add_edge(
    bucket: set[str],
    source_ref: str,
    label: str,
    dep_name: str,
    spec: object,
    optional: bool,
    records: dict[tuple[str, str], _Record],
    filename: str,
    warnings: list[str],
) -> None:
    kind, parsed = _classify(dep_name, spec)
    if kind == "local":
        return
    if kind != "id" or parsed is None:
        if not optional:
            _warn(
                warnings,
                f"{filename}: {label} depends on {dep_name}, which has no resolvable version",
            )
        return
    name, version = parsed
    target = records.get((name, version))
    if target is None:
        if not optional:
            _warn(
                warnings,
                f"{filename}: {label} depends on {name}@{version}, "
                "which is not in the packages map",
            )
        return
    if target.purl != source_ref:
        bucket.add(target.purl)


def _classify(dep_name: str, spec: object) -> tuple[str, tuple[str, str] | None]:
    raw: object = spec
    if isinstance(spec, dict):
        raw = spec.get("version")
    text = _as_text(raw)
    if text is None:
        return "missing", None
    if text.lower().startswith(_LOCAL_PREFIXES):
        return "local", None
    base = text.split("(", 1)[0].strip()
    if text.startswith("/") or "@" in base:
        parsed = _parse_id(text)
        if parsed is None:
            return "missing", None
        return "id", parsed
    if not dep_name:
        return "missing", None
    return "id", (dep_name, base)


def _parse_id(key: str) -> tuple[str, str] | None:
    """Return ``(name, version)`` from a packages or snapshots key.

    Leading ``/`` (v6), a peer-dependency suffix, and a ``patch_hash`` suffix
    are removed. The version is the text after the last ``@`` in what remains,
    so ``@scope/name@version`` keeps its scope.
    """

    text = key.strip()
    if text.startswith("/"):
        text = text[1:]
    base = text.split("(", 1)[0].strip()
    if "@" not in base:
        return None
    name, version = base.rsplit("@", 1)
    name = name.strip()
    version = version.strip()
    if not name or not version:
        return None
    return name, version


def _as_text(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value > 0:
        if value.is_integer():
            return str(int(value))
        return format(value, "f").rstrip("0").rstrip(".")
    return None


def _is_true(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "on", "y"}
    if isinstance(value, int):
        return value == 1
    return False


def _warn(warnings: list[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)
