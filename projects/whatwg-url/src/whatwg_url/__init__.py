"""Parse, serialize, and update URLs using the WHATWG URL Standard."""

from whatwg_url.parser import URL, URLParseError, parse

__all__ = ["URL", "URLParseError", "parse"]
__version__ = "1.0.0"
