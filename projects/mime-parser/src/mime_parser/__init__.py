"""Parse RFC 5322 and MIME messages into a typed tree."""

from mime_parser.addresses import Group, Mailbox, parse_address_list
from mime_parser.errors import MimeParseError, PartError
from mime_parser.headers import Headers, decode_encoded_words
from mime_parser.message import Message
from mime_parser.parser import parse
from mime_parser.summary import summarize

__version__ = "1.0.0"

__all__ = [
    "Group",
    "Headers",
    "Mailbox",
    "Message",
    "MimeParseError",
    "PartError",
    "decode_encoded_words",
    "parse",
    "parse_address_list",
    "summarize",
]
