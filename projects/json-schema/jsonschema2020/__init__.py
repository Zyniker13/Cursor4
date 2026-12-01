"""JSON Schema draft 2020-12 validator. Runtime dependencies: the standard library."""

from jsonschema2020.validator import (
    NOT_ENFORCED_KEYWORDS,
    SUPPORTED_KEYWORDS,
    Error,
    Result,
    validate,
)

__all__ = [
    "Error",
    "NOT_ENFORCED_KEYWORDS",
    "Result",
    "SUPPORTED_KEYWORDS",
    "validate",
]

__version__ = "1.0.0"
