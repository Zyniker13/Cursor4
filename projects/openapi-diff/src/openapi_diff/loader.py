"""Load an OpenAPI document from JSON or YAML."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml


class SpecError(Exception):
    """The document could not be parsed or is not OpenAPI 3.x."""


def load_spec(path: str | Path) -> dict[str, Any]:
    """Read ``path`` and return the document mapping.

    ``.json`` is parsed as JSON. ``.yaml`` and ``.yml`` are parsed as YAML.
    Any other suffix is tried as JSON first, then YAML.
    """
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError:
        raise

    suffix = file_path.suffix.lower()
    try:
        if suffix == ".json":
            document = json.loads(text)
        elif suffix in {".yaml", ".yml"}:
            document = yaml.safe_load(text)
        else:
            try:
                document = json.loads(text)
            except json.JSONDecodeError:
                document = yaml.safe_load(text)
    except json.JSONDecodeError as exc:
        raise SpecError(f"failed to parse {file_path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise SpecError(f"failed to parse {file_path}: {exc}") from exc

    return _validate_document(document, str(file_path))


def _validate_document(document: Any, label: str) -> dict[str, Any]:
    if document is None:
        raise SpecError(f"{label}: document is empty")
    if not isinstance(document, dict):
        raise SpecError(f"{label}: document must be a mapping")
    version = document.get("openapi")
    if isinstance(version, str):
        version_text = version
    elif isinstance(version, (int, float)):
        version_text = str(version)
    else:
        version_text = ""
    if not version_text.startswith("3."):
        raise SpecError(f"{label}: expected OpenAPI 3.x, got {version!r}")
    return document
