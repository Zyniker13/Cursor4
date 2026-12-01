"""Read a lockfile path and return a CycloneDX document plus warnings."""

from __future__ import annotations

from pathlib import Path

from lockfile_sbom.cyclonedx import to_cyclonedx
from lockfile_sbom.detect import detect, normalize_format
from lockfile_sbom.errors import LockfileError
from lockfile_sbom.model import SbomResult
from lockfile_sbom.parsers import PARSERS


def generate(
    path: str | Path,
    *,
    serial_number: str | None = None,
    lockfile_format: str | None = None,
) -> SbomResult:
    """Parse ``path`` and build a CycloneDX 1.6 document.

    ``lockfile_format`` overrides filename and content detection. Accepted
    values are ``npm``, ``pnpm``, ``cargo``, ``go.sum``, ``poetry``, and
    ``requirements``. Warnings are non-fatal notes (unpinned requirements,
    hashes that could not be mapped, dependencies the lockfile names but does
    not install).
    """

    lock_path = Path(path)
    if not lock_path.exists():
        raise LockfileError(f"no such file: {lock_path}")
    if not lock_path.is_file():
        raise LockfileError(f"not a file: {lock_path}")
    try:
        text = lock_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LockfileError(f"{lock_path.name}: file is not valid UTF-8") from exc

    if lockfile_format is None:
        kind = detect(lock_path.name, text)
    else:
        kind = normalize_format(lockfile_format)
    inventory = PARSERS[kind](text, filename=lock_path.name)
    document = to_cyclonedx(inventory, serial_number=serial_number)
    return SbomResult(document=document, warnings=list(inventory.warnings))
