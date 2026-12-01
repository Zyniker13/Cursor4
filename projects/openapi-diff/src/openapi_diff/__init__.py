"""Diff OpenAPI 3.0 and 3.1 documents for breaking API changes."""

from openapi_diff.diff import diff_documents, diff_paths, exit_code_for
from openapi_diff.loader import SpecError, load_spec

__version__ = "1.0.0"

__all__ = [
    "SpecError",
    "diff_documents",
    "diff_paths",
    "exit_code_for",
    "load_spec",
    "__version__",
]
