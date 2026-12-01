"""Parse errors.

``MimeParseError`` is raised only when the top-level input is not a framed
RFC 5322 message. A framed message that contains a bad part returns a
``Message`` whose ``error`` (or a nested part's ``error``) is a ``PartError``.
"""

from __future__ import annotations

from dataclasses import dataclass


class MimeParseError(Exception):
    """The top-level input is not a framed RFC 5322 message."""

    def __init__(self, message: str, *, code: str = "unframed") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PartError:
    """A structured problem on one entity. Parsing of siblings continues."""

    code: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}
