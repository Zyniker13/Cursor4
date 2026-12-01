"""Content-addressed encrypted directory snapshots."""

from snapshot_store.errors import IntegrityError, SnapshotError
from snapshot_store.repo import Repository

__version__ = "1.0.0"

__all__ = [
    "IntegrityError",
    "Repository",
    "SnapshotError",
    "__version__",
]
