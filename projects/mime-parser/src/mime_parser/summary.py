"""JSON summary of a parsed message.

Bodies are not dumped in full. Each byte string is reported as its length and,
when it is valid UTF-8, a preview of at most ``PREVIEW_CHARS`` characters.
Binary that is not valid UTF-8 has ``preview`` set to null.
"""

from __future__ import annotations

from typing import Any

from mime_parser.message import Message

PREVIEW_CHARS = 240


def summarize(message: Message) -> dict[str, Any]:
    """Return a JSON-ready description of ``message`` and its part tree."""
    return _entity(message)


def _entity(message: Message) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "content_type": message.content_type,
        "charset": message.charset,
        "transfer_encoding": message.transfer_encoding,
        "disposition": message.disposition,
        "filename": message.filename,
        "headers": [{"name": name, "value": value} for name, value in message.headers.all_items()],
        "preamble": _describe(message.preamble),
        "epilogue": _describe(message.epilogue),
        "body": _describe(message.body),
        "parts": [_entity(part) for part in message.parts],
        "error": None if message.error is None else message.error.to_dict(),
    }
    return summary


def _describe(data: bytes | None) -> dict[str, Any] | None:
    if data is None:
        return None
    info: dict[str, Any] = {"size": len(data)}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        info["preview"] = None
        return info
    if len(text) > PREVIEW_CHARS:
        info["preview"] = text[:PREVIEW_CHARS]
        info["truncated"] = True
    else:
        info["preview"] = text
    return info
