"""Parse one RFC 5322 / MIME message into a ``Message`` tree.

Nesting of multipart entities is capped at ``MAX_DEPTH``. ``message/rfc822``
is expanded only one level: the embedded message is parsed, including its own
multiparts, but a further ``message/rfc822`` inside it stays a leaf whose
``body`` is the decoded bytes. A bad part sets ``Message.error`` and does not
discard sibling parts. Input that is not a framed message at the top level
raises ``MimeParseError``.
"""

from __future__ import annotations

from mime_parser.cte import decode_transfer, normalize_cte
from mime_parser.errors import MimeParseError, PartError
from mime_parser.headers import (
    Headers,
    looks_like_header_block,
    parse_header_block,
    split_header_body,
)
from mime_parser.message import Message
from mime_parser.multipart import split_multipart
from mime_parser.params import parse_disposition, parse_media_type

MAX_DEPTH = 32
MAX_PARTS = 10_000
RFC822_LEVELS = 1


def parse(raw: bytes) -> Message:
    """Parse ``raw`` into a message tree.

    ``raw`` must be ``bytes`` (or ``bytearray`` / ``memoryview``). A ``str``
    raises ``TypeError``.
    """
    if isinstance(raw, memoryview):
        data = raw.tobytes()
    elif isinstance(raw, bytearray):
        data = bytes(raw)
    elif isinstance(raw, bytes):
        data = raw
    else:
        raise TypeError(f"parse() expected bytes, got {type(raw).__name__}")
    return _parse_entity(data, depth=0, rfc822_remaining=RFC822_LEVELS, top=True)


def _parse_entity(raw: bytes, *, depth: int, rfc822_remaining: int, top: bool) -> Message:
    if depth > MAX_DEPTH:
        return _bare(
            raw,
            PartError("max_depth", f"MIME structure exceeds {MAX_DEPTH} nested entities"),
        )

    if not top and raw.strip(b" \t\r\n") == b"":
        return _leaf(
            headers=Headers([]),
            content_type="text/plain",
            charset="us-ascii",
            body=b"",
            params={},
            transfer_encoding="7bit",
        )

    split = split_header_body(raw)
    if split is None:
        if looks_like_header_block(raw):
            header_bytes, body = raw, b""
        else:
            message = "input is empty" if raw == b"" else "input is not a framed RFC 5322 message"
            if top:
                raise MimeParseError(message)
            return _bare(raw, PartError("unframed", message))
    else:
        header_bytes, body = split

    fields, header_error = parse_header_block(header_bytes)
    if top and not fields and header_bytes.strip(b" \t\r\n") != b"":
        raise MimeParseError("input is not a framed RFC 5322 message")
    if not top and not fields and header_bytes.strip(b" \t\r\n") != b"" and header_error:
        # No usable header field. Keep the original part bytes on the error node.
        return _bare(raw, header_error)

    headers = Headers(fields)
    media, type_error = parse_media_type(_optional_raw(headers, "Content-Type"))
    disposition, disposition_params, disposition_error = parse_disposition(
        _optional_raw(headers, "Content-Disposition")
    )
    transfer_encoding = normalize_cte(_optional_raw(headers, "Content-Transfer-Encoding"))
    error = header_error or type_error or disposition_error
    charset = _charset_for(media.type, media.params)
    filename = disposition_params.get("filename") or media.params.get("name")

    if media.type == "multipart":
        return _parse_multipart(
            headers=headers,
            media_type=media.value,
            media_params=media.params,
            charset=charset,
            body=body,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error,
            depth=depth,
            rfc822_remaining=rfc822_remaining,
        )

    decoded, decode_error = decode_transfer(body, transfer_encoding)
    if (
        media.type == "message"
        and media.subtype == "rfc822"
        and decoded is not None
        and decode_error is None
    ):
        return _parse_rfc822(
            headers=headers,
            decoded=decoded,
            charset=charset,
            params=media.params,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error,
            depth=depth,
            rfc822_remaining=rfc822_remaining,
        )

    return _leaf(
        headers=headers,
        content_type=media.value,
        charset=charset,
        body=decoded,
        params=media.params,
        disposition=disposition,
        disposition_params=disposition_params,
        filename=filename,
        transfer_encoding=transfer_encoding,
        error=error or decode_error,
    )


def _parse_multipart(
    *,
    headers: Headers,
    media_type: str,
    media_params: dict[str, str],
    charset: str | None,
    body: bytes,
    disposition: str | None,
    disposition_params: dict[str, str],
    filename: str | None,
    transfer_encoding: str,
    error: PartError | None,
    depth: int,
    rfc822_remaining: int,
) -> Message:
    boundary = media_params.get("boundary")
    if boundary is None or boundary == "":
        return _container(
            headers=headers,
            content_type=media_type,
            charset=charset,
            body=body,
            parts=[],
            preamble=None,
            epilogue=None,
            params=media_params,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error
            or PartError("missing_boundary", "multipart Content-Type has no boundary parameter"),
        )

    split = split_multipart(body, boundary)
    if split.error is not None and not split.parts:
        return _container(
            headers=headers,
            content_type=media_type,
            charset=charset,
            body=body,
            parts=[],
            preamble=None,
            epilogue=None,
            params=media_params,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error or split.error,
        )

    parts: list[Message] = []
    part_error = error or split.error
    for index, chunk in enumerate(split.parts):
        if index >= MAX_PARTS:
            part_error = part_error or PartError(
                "too_many_parts",
                f"multipart entity exceeds {MAX_PARTS} parts",
            )
            break
        parts.append(
            _parse_entity(
                chunk,
                depth=depth + 1,
                rfc822_remaining=rfc822_remaining,
                top=False,
            )
        )
    return _container(
        headers=headers,
        content_type=media_type,
        charset=charset,
        body=None,
        parts=parts,
        preamble=split.preamble,
        epilogue=split.epilogue,
        params=media_params,
        disposition=disposition,
        disposition_params=disposition_params,
        filename=filename,
        transfer_encoding=transfer_encoding,
        error=part_error,
    )


def _parse_rfc822(
    *,
    headers: Headers,
    decoded: bytes,
    charset: str | None,
    params: dict[str, str],
    disposition: str | None,
    disposition_params: dict[str, str],
    filename: str | None,
    transfer_encoding: str,
    error: PartError | None,
    depth: int,
    rfc822_remaining: int,
) -> Message:
    if rfc822_remaining <= 0:
        return _leaf(
            headers=headers,
            content_type="message/rfc822",
            charset=charset,
            body=decoded,
            params=params,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error,
        )
    try:
        child = _parse_entity(
            decoded,
            depth=depth + 1,
            rfc822_remaining=rfc822_remaining - 1,
            top=False,
        )
    except MimeParseError as exc:
        return _leaf(
            headers=headers,
            content_type="message/rfc822",
            charset=charset,
            body=decoded,
            params=params,
            disposition=disposition,
            disposition_params=disposition_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            error=error or PartError("invalid_rfc822", str(exc)),
        )
    return _container(
        headers=headers,
        content_type="message/rfc822",
        charset=charset,
        body=decoded,
        parts=[child],
        preamble=None,
        epilogue=None,
        params=params,
        disposition=disposition,
        disposition_params=disposition_params,
        filename=filename,
        transfer_encoding=transfer_encoding,
        error=error,
    )


def _charset_for(media_type: str, params: dict[str, str]) -> str | None:
    charset = params.get("charset")
    if charset:
        return charset.lower()
    if media_type == "text":
        return "us-ascii"
    return None


def _optional_raw(headers: Headers, name: str) -> str | None:
    if name not in headers:
        return None
    return headers.raw(name)


def _leaf(
    *,
    headers: Headers,
    content_type: str,
    charset: str | None,
    body: bytes | None,
    params: dict[str, str],
    transfer_encoding: str,
    disposition: str | None = None,
    disposition_params: dict[str, str] | None = None,
    filename: str | None = None,
    error: PartError | None = None,
) -> Message:
    return Message(
        headers=headers,
        content_type=content_type,
        charset=charset,
        body=body,
        parts=[],
        preamble=None,
        epilogue=None,
        error=error,
        content_type_params=dict(params),
        disposition=disposition,
        disposition_params=dict(disposition_params or {}),
        filename=filename,
        transfer_encoding=transfer_encoding,
    )


def _container(
    *,
    headers: Headers,
    content_type: str,
    charset: str | None,
    body: bytes | None,
    parts: list[Message],
    preamble: bytes | None,
    epilogue: bytes | None,
    params: dict[str, str],
    disposition: str | None,
    disposition_params: dict[str, str],
    filename: str | None,
    transfer_encoding: str,
    error: PartError | None,
) -> Message:
    return Message(
        headers=headers,
        content_type=content_type,
        charset=charset,
        body=body,
        parts=parts,
        preamble=preamble,
        epilogue=epilogue,
        error=error,
        content_type_params=dict(params),
        disposition=disposition,
        disposition_params=dict(disposition_params),
        filename=filename,
        transfer_encoding=transfer_encoding,
    )


def _bare(raw: bytes, error: PartError) -> Message:
    return Message(
        headers=Headers([]),
        content_type="application/octet-stream",
        charset=None,
        body=raw,
        parts=[],
        preamble=None,
        epilogue=None,
        error=error,
        content_type_params={},
        disposition=None,
        disposition_params={},
        filename=None,
        transfer_encoding="7bit",
    )
