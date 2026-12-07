"""Generate CycloneDX 1.6 SBOMs from lockfiles.

Supported inputs are npm ``package-lock.json`` v2 and v3, ``pnpm-lock.yaml``
lockfileVersion 6 and 9, ``Cargo.lock``, ``go.sum``, ``poetry.lock``, and
``requirements.txt`` lines pinned with ``==``.
"""

from lockfile_sbom._version import __version__
from lockfile_sbom.generate import generate
from lockfile_sbom.model import SbomResult

__all__ = ["SbomResult", "__version__", "generate"]
