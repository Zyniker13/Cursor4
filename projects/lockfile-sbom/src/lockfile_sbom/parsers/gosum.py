"""Go ``go.sum`` parser.

Each record is ``<module> <version> h1:<base64>`` or the same with
``/go.mod`` appended to the version. The plain version line hashes the module
(Go's Hash1, which is a SHA-256). The ``/go.mod`` line hashes only the go.mod
file, so it is not emitted as a component hash. When a module version appears
only as a ``/go.mod`` line, the component is still emitted and a warning is
recorded.

``go.sum`` does not record import edges, so the inventory has no dependency
graph. The root component is generic because the module path of the main
module lives in ``go.mod``, not in ``go.sum``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from lockfile_sbom.errors import LockfileError
from lockfile_sbom.hashes import parse_go_hash
from lockfile_sbom.model import Component, HashDigest, Inventory, finalize, generic_application
from lockfile_sbom.purl import golang_purl

_LINE = re.compile(
    r"^(?P<module>\S+) (?P<version>\S+) [Hh](?P<algver>[0-9]+):(?P<b64>[A-Za-z0-9+/=_-]+)\s*$"
)
_GOMOD = "/go.mod"


@dataclass
class _Module:
    module: str
    version: str
    digest: HashDigest | None = None
    saw_content_hash: bool = False
    gomod_line: int | None = None


def parse_gosum(text: str, *, filename: str = "go.sum") -> Inventory:
    warnings: list[str] = []
    modules: dict[tuple[str, str], _Module] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = _LINE.match(line)
        if match is None:
            raise LockfileError(f"{filename}:{lineno}: not a go.sum record")
        module = match["module"]
        version = match["version"]
        gomod = version.endswith(_GOMOD)
        if gomod:
            version = version[: -len(_GOMOD)]
        if not module or not version:
            raise LockfileError(f"{filename}:{lineno}: not a go.sum record")
        record = modules.get((module, version))
        if record is None:
            record = _Module(module, version)
            modules[(module, version)] = record
        subject = f"{filename}:{lineno}: {module}@{version}"
        if gomod:
            record.gomod_line = lineno
            continue
        digest = parse_go_hash(
            match["algver"], match["b64"], subject=subject, warnings=warnings
        )
        if record.saw_content_hash and record.digest is not None and digest is not None:
            if record.digest != digest:
                warnings.append(f"{subject}: conflicting h1 hash; keeping the first")
        elif record.digest is None:
            record.digest = digest
        record.saw_content_hash = True

    components: list[Component] = []
    for record in modules.values():
        if not record.saw_content_hash:
            line = record.gomod_line or 0
            warnings.append(
                f"{filename}:{line}: module {record.module}@{record.version} "
                "has only a go.mod hash; module content hash omitted"
            )
        purl = golang_purl(record.module, record.version)
        hashes = [record.digest] if record.digest is not None else []
        components.append(
            Component(
                type="library",
                name=record.module,
                version=record.version,
                purl=purl,
                bom_ref=purl,
                hashes=hashes,
            )
        )
    root = generic_application()
    return Inventory(
        root=root,
        components=finalize(root, components, warnings),
        edges=None,
        warnings=warnings,
    )
