"""The parsed message tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from mime_parser.addresses import Group, Mailbox, flatten_mailboxes, parse_address_list
from mime_parser.errors import PartError
from mime_parser.headers import Headers


@dataclass
class Message:
    """One RFC 5322 entity, either a leaf or a multipart / message container.

    ``headers`` preserves field order and is case-insensitive.
    ``content_type`` is ``type/subtype`` in lowercase.
    ``charset`` is the lowercased charset parameter, or ``us-ascii`` for a
    ``text/*`` entity that omitted it, otherwise ``None``.
    ``body`` is the Content-Transfer-Encoding-decoded payload for a leaf.
    It is ``None`` for a multipart that split successfully, and also ``None``
    when transfer decoding failed (see ``error``). For ``message/rfc822`` it
    is the decoded embedded message.
    ``parts`` holds child entities. Multipart children are every body part.
    ``message/rfc822`` contributes one child, and only for a single level.
    ``preamble`` and ``epilogue`` are the raw bytes kept from a multipart.
    They are ``None`` when the entity is not a split multipart. An empty
    preamble or epilogue is ``b""``.
    """

    headers: Headers
    content_type: str
    charset: str | None
    body: bytes | None
    parts: list[Message] = field(default_factory=list)
    preamble: bytes | None = None
    epilogue: bytes | None = None
    error: PartError | None = None
    content_type_params: dict[str, str] = field(default_factory=dict)
    disposition: str | None = None
    disposition_params: dict[str, str] = field(default_factory=dict)
    filename: str | None = None
    transfer_encoding: str = "7bit"

    @property
    def is_multipart(self) -> bool:
        return self.content_type.startswith("multipart/")

    def addresses(self, header: str) -> list[Mailbox | Group]:
        """Parse ``header`` (typically From, To, or Cc) without flattening groups.

        The unfolded raw field is parsed so an encoded-word is still one atom.
        A comma produced by decoding that atom does not split the list.
        """
        items: list[Mailbox | Group] = []
        for value in self.headers.raw_all(header):
            items.extend(parse_address_list(value))
        return items

    def mailboxes(self, header: str) -> list[Mailbox]:
        """Mailboxes from ``header``. Group display names are omitted."""
        return flatten_mailboxes(self.addresses(header))

    def walk(self) -> Iterator[Message]:
        """Yield this entity and every nested entity, parent before children."""
        yield self
        for part in self.parts:
            yield from part.walk()

    def __repr__(self) -> str:
        return (
            f"Message(content_type={self.content_type!r}, "
            f"parts={len(self.parts)}, error={self.error!r})"
        )
