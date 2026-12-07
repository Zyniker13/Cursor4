# mime-parser

`mime-parser` reads an RFC 5322 / MIME message and returns a typed tree.
The implementation is Python 3.11+ and uses only the standard library.
Transfer decoding uses `base64` and `quopri`.

```python
from mime_parser import parse

message = parse(open("message.eml", "rb").read())
message.headers["Subject"]
message.content_type
message.body
message.parts
```

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

## API

`parse(raw: bytes) -> Message`

`raw` may also be `bytearray` or `memoryview`. A `str` raises `TypeError`.

`Message` fields:

| Field | Meaning |
| --- | --- |
| `headers` | Order-preserving, case-insensitive mapping of decoded header fields |
| `content_type` | Lowercase `type/subtype`. Missing `Content-Type` becomes `text/plain` |
| `charset` | Lowercased charset parameter. `text/*` without one is `us-ascii`; other types are `None` unless a charset was set |
| `body` | Transfer-decoded bytes for a leaf. `None` when a multipart split succeeded, or when base64 decoding failed |
| `parts` | Child entities. Empty for a leaf |
| `preamble` | Raw bytes before the first boundary. `None` if this entity is not a split multipart. Empty preamble is `b""` |
| `epilogue` | Raw bytes after the closing boundary, or `None` when there is no closing delimiter |
| `error` | `PartError(code, message)` or `None` |
| `content_type_params` | Assembled `Content-Type` parameters |
| `disposition` | Lowercase disposition token, or `None` |
| `disposition_params` | Assembled `Content-Disposition` parameters |
| `filename` | `filename` parameter, otherwise the `name` parameter |
| `transfer_encoding` | Lowercase CTE token, default `7bit` |

`headers[name]` is the first decoded value. `headers.get_all(name)` returns every decoded value, duplicates included, in wire order. `headers.raw(name)` is the unfolded value before RFC 2047 decoding. Iteration yields each name once, spelled the way it first appeared.

`message.addresses("To")` returns `Mailbox` and `Group` objects. `message.mailboxes("To")` is the same list with groups flattened. Address parsing uses the raw unfolded field, so an encoded-word stays one atom.

`message.walk()` yields the entity and then its descendants.

`summarize(message)` is the JSON-ready dict printed by the command line tool.

A framed message always returns. `MimeParseError` is raised only when the top-level bytes are empty or have no header section at all.

## Command line

```bash
python -m mime_parser message.eml
```

The program prints a JSON summary: header fields in order, content type, the part tree, and for every byte string a `size` plus a UTF-8 `preview`. A preview longer than 240 characters is truncated. Bytes that are not valid UTF-8 set `preview` to `null` and do not include a raw dump. Exit status is `0` when the top-level message was framed (a bad inner part is reported in that part's `error`), `1` when the input is not framed, and `2` when the arguments or the file are unusable.

## Behavior

**Unfolding.** A CRLF or LF that is immediately followed by space or tab is removed. The whitespace that started the continuation line stays. Both CRLF and LF messages are accepted.

**Encoded-words.** `=?charset?Q?...?=` and `=?charset?B?...?=` are decoded in header values. `Q` treats `_` as a space. Whitespace that sits only between two encoded-words is discarded, including across a fold. A `charset*language` tag uses the charset and ignores the language. An unknown charset leaves that encoded-word unchanged.

**Addresses.** Display names may be atoms, quoted strings, or encoded-words. Angle addresses, bare addr-specs, mailbox lists, and groups are recognized. Comments are discarded. Whitespace between display-name atoms collapses to one space. A quoted string is not scanned for encoded-words. `<@route:user@domain>` keeps `user@domain`. `mailboxes()` returns the group's mailboxes and does not attach the group display name; use `addresses()` when the group name matters. Nested groups are flattened into the parent group.

**Parameters.** `Content-Type` and `Content-Disposition` accept tokens, quoted values, and backslash escapes. RFC 2231 `charset'language'value` parameters and `name*0` / `name*0*` continuations are assembled. An extended parameter overrides a plain parameter of the same name. The charset prefix is read only from section 0. Later extended sections are percent-encoded octets, and non-extended sections are literal text. A blank charset is treated as `us-ascii`. An unknown charset is decoded as Latin-1. A gap in section numbers is still concatenated in numeric order.

**Bodies.** `7bit`, `8bit`, and `binary` are returned unchanged (`7bit` is not checked for high bytes). `base64` ignores ASCII whitespace and accepts missing padding; a non-alphabet character or a truncated quantum sets `invalid_base64` and leaves `body` as `None`. `quoted-printable` uses `quopri`, which removes soft breaks (`=` at the end of a line). An unrecognized CTE sets `unknown_transfer_encoding` and leaves the raw bytes in `body`. Multipart payloads are not transfer-decoded before the boundary scan.

**Multipart.** `multipart/mixed`, `multipart/alternative`, and `multipart/related` share one splitter. A boundary line is `--` plus the boundary value, optional trailing whitespace, and a line ending. The closing line adds `--` before that whitespace. The line break that precedes the delimiter belongs to the delimiter, not to the previous part. Preamble and epilogue are preserved. A part may omit headers; the blank line after the boundary is the separator and the part defaults to `text/plain`. A missing boundary, a boundary that never appears, or a non-ASCII boundary sets an error on that entity and does not raise. A missing close delimiter still returns every part that was opened and sets `missing_close_delimiter`. Nested multiparts are parsed until `MAX_DEPTH` (32). More than 10000 parts stops with `too_many_parts`.

**message/rfc822.** The embedded message is parsed one level, including multiparts inside it. `body` is the transfer-decoded embedded message and `parts[0]` is that parse. A `message/rfc822` inside the embedded message is not opened; its `body` is the decoded bytes and `parts` is empty.

**Part errors.** A bad inner part sets `error` on that `Message`. Sibling parts are still parsed. The outer entity is returned as long as its own framing is intact.

## Deferred

- DKIM
- S/MIME
- A policy for `message/rfc822` deeper than one level (one level is implemented)

## Tests

Fixtures are raw bytes. Expected mailboxes, bodies, and error codes are written out in the tests.

```bash
.venv/bin/pytest
```

## License

MIT. See [LICENSE](LICENSE).
