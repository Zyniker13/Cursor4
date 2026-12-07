"""Basic URL parser, serializer, and setters from the WHATWG URL Standard.

The parser is the standard's state machine. It does not call urllib or any
other URL library.
"""

from __future__ import annotations

from whatwg_url.host import (
    IPv4Address,
    IPv6Address,
    parse_host,
    serialize_host,
)
from whatwg_url.percent import (
    C0_PERCENT_ENCODE_SET,
    FRAGMENT_PERCENT_ENCODE_SET,
    PATH_PERCENT_ENCODE_SET,
    QUERY_PERCENT_ENCODE_SET,
    SPECIAL_QUERY_PERCENT_ENCODE_SET,
    USERINFO_PERCENT_ENCODE_SET,
    urlencoded_parse,
    urlencoded_serialize,
    utf8_percent_encode,
)

SPECIAL_SCHEMES = frozenset({"ftp", "file", "http", "https", "ws", "wss"})
DEFAULT_PORTS = {
    "ftp": 21,
    "http": 80,
    "https": 443,
    "ws": 80,
    "wss": 443,
}

_SCHEME_START = "scheme-start"
_SCHEME = "scheme"
_NO_SCHEME = "no-scheme"
_SPECIAL_RELATIVE_OR_AUTHORITY = "special-relative-or-authority"
_PATH_OR_AUTHORITY = "path-or-authority"
_RELATIVE = "relative"
_RELATIVE_SLASH = "relative-slash"
_SPECIAL_AUTHORITY_SLASHES = "special-authority-slashes"
_SPECIAL_AUTHORITY_IGNORE_SLASHES = "special-authority-ignore-slashes"
_AUTHORITY = "authority"
_HOST = "host"
_PORT = "port"
_FILE = "file"
_FILE_SLASH = "file-slash"
_FILE_HOST = "file-host"
_PATH_START = "path-start"
_PATH = "path"
_OPAQUE_PATH = "opaque-path"
_QUERY = "query"
_FRAGMENT = "fragment"
# Hostname uses the host state machine, but a ":" is a failure instead of a port.
_HOSTNAME = "hostname"

_EOF = None


class URLParseError(ValueError):
    """The WHATWG URL parser returned failure for this input."""


class _ParseFailure(Exception):
    """Internal signal that the state machine must return failure."""


class URLRecord:
    """In-memory URL record. Strings are ASCII except an opaque path, which may contain U+0020."""

    __slots__ = (
        "scheme",
        "username",
        "password",
        "host",
        "port",
        "path",
        "query",
        "fragment",
    )

    def __init__(self) -> None:
        self.scheme = ""
        self.username = ""
        self.password = ""
        self.host: str | IPv4Address | IPv6Address | None = None
        self.port: int | None = None
        self.path: list[str] | str = []
        self.query: str | None = None
        self.fragment: str | None = None

    @property
    def is_special(self) -> bool:
        return self.scheme in SPECIAL_SCHEMES

    @property
    def has_opaque_path(self) -> bool:
        return isinstance(self.path, str)


def _is_ascii_alpha(char: str) -> bool:
    return ("A" <= char <= "Z") or ("a" <= char <= "z")


def _one_of(char: str | None, chars: str) -> bool:
    """True when char is a code point contained in chars. EOF is never contained."""
    return char is not None and char in chars


def _is_ascii_alnum(char: str) -> bool:
    return _is_ascii_alpha(char) or ("0" <= char <= "9")


def _is_windows_drive_letter(text: str) -> bool:
    return (
        len(text) == 2
        and _is_ascii_alpha(text[0])
        and text[1] in ":|"
    )


def _is_normalized_windows_drive_letter(text: str) -> bool:
    return len(text) == 2 and _is_ascii_alpha(text[0]) and text[1] == ":"


def _starts_with_windows_drive_letter(text: str) -> bool:
    if not _is_windows_drive_letter(text[:2] if len(text) >= 2 else text):
        return False
    return len(text) == 2 or text[2] in "/\\?#"


def _is_single_dot(segment: str) -> bool:
    return segment == "." or segment.lower() == "%2e"


def _is_double_dot(segment: str) -> bool:
    if segment == "..":
        return True
    lowered = segment.lower()
    return lowered in {".%2e", "%2e.", "%2e%2e"}


def _shorten_path(url: URLRecord) -> None:
    path = url.path
    assert isinstance(path, list)
    if (
        url.scheme == "file"
        and len(path) == 1
        and _is_normalized_windows_drive_letter(path[0])
    ):
        return
    if path:
        path.pop()


def _default_port(scheme: str) -> int | None:
    return DEFAULT_PORTS.get(scheme)


def _includes_credentials(url: URLRecord) -> bool:
    return url.username != "" or url.password != ""


def _cannot_have_username_password_port(url: URLRecord) -> bool:
    """True when the URL Standard forbids a username, password, or port."""
    return url.host is None or url.host == "" or url.scheme == "file"


def _to_usvstring(value: str) -> str:
    """Web IDL USVString conversion: lone surrogates become U+FFFD."""
    if not any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        return value
    return "".join("\ufffd" if 0xD800 <= ord(char) <= 0xDFFF else char for char in value)


def _trim_c0_or_space(value: str) -> str:
    start = 0
    end = len(value)
    while start < end and ord(value[start]) <= 0x20:
        start += 1
    while end > start and ord(value[end - 1]) <= 0x20:
        end -= 1
    if start == 0 and end == len(value):
        return value
    return value[start:end]


def _remove_ascii_tab_or_newline(value: str) -> str:
    if "\t" not in value and "\n" not in value and "\r" not in value:
        return value
    return "".join(char for char in value if char not in "\t\n\r")


def _clone_path(path: list[str] | str) -> list[str] | str:
    if isinstance(path, list):
        return list(path)
    return path


class _Parser:
    def __init__(
        self,
        text: str,
        base: URLRecord | None,
        url: URLRecord | None = None,
        state_override: str | None = None,
    ) -> None:
        self.input = text
        self.base = base
        self.url = URLRecord() if url is None else url
        self.state_override = state_override
        if state_override == _HOSTNAME:
            self.state = _HOST
        elif state_override is not None:
            self.state = state_override
        else:
            self.state = _SCHEME_START
        self.buffer = ""
        self.at_sign_seen = False
        self.inside_brackets = False
        self.password_token_seen = False
        self.pointer = 0
        self.stopped = False

    def _stop(self) -> None:
        """End a state-override parse without failure."""
        self.stopped = True

    def _char_at(self, index: int) -> str | None:
        if 0 <= index < len(self.input):
            return self.input[index]
        return _EOF

    @property
    def remaining(self) -> str:
        return self.input[self.pointer + 1 :]

    def _substring_from_pointer(self) -> str:
        if self.pointer < 0:
            return self.input
        return self.input[self.pointer :]

    def _reconsume(self) -> None:
        self.pointer -= 1

    def run(self) -> URLRecord:
        limit = len(self.input) * 12 + 64
        steps = 0
        while True:
            steps += 1
            if steps > limit:
                raise _ParseFailure
            char = self._char_at(self.pointer)
            self._dispatch(char)
            if self.stopped or self.pointer >= len(self.input):
                break
            self.pointer += 1
        return self.url

    def _dispatch(self, char: str | None) -> None:
        state = self.state
        if state == _SCHEME_START:
            self._scheme_start(char)
        elif state == _SCHEME:
            self._scheme(char)
        elif state == _NO_SCHEME:
            self._no_scheme(char)
        elif state == _SPECIAL_RELATIVE_OR_AUTHORITY:
            self._special_relative_or_authority(char)
        elif state == _PATH_OR_AUTHORITY:
            self._path_or_authority(char)
        elif state == _RELATIVE:
            self._relative(char)
        elif state == _RELATIVE_SLASH:
            self._relative_slash(char)
        elif state == _SPECIAL_AUTHORITY_SLASHES:
            self._special_authority_slashes(char)
        elif state == _SPECIAL_AUTHORITY_IGNORE_SLASHES:
            self._special_authority_ignore_slashes(char)
        elif state == _AUTHORITY:
            self._authority(char)
        elif state == _HOST:
            self._host(char)
        elif state == _PORT:
            self._port(char)
        elif state == _FILE:
            self._file(char)
        elif state == _FILE_SLASH:
            self._file_slash(char)
        elif state == _FILE_HOST:
            self._file_host(char)
        elif state == _PATH_START:
            self._path_start(char)
        elif state == _PATH:
            self._path(char)
        elif state == _OPAQUE_PATH:
            self._opaque_path(char)
        elif state == _QUERY:
            self._query(char)
        elif state == _FRAGMENT:
            self._fragment(char)
        else:
            raise _ParseFailure

    def _scheme_start(self, char: str | None) -> None:
        if char is not None and _is_ascii_alpha(char):
            self.buffer += char.lower()
            self.state = _SCHEME
            return
        if self.state_override is None:
            self.state = _NO_SCHEME
            self._reconsume()
            return
        raise _ParseFailure

    def _scheme(self, char: str | None) -> None:
        if char is not None and (_is_ascii_alnum(char) or _one_of(char, "+-.")):
            self.buffer += char.lower()
            return
        if char == ":":
            if self.state_override is not None:
                # A state override may only switch between schemes of the same
                # specialness, and may not move a credentialed or ported URL to file.
                if self.url.is_special and self.buffer not in SPECIAL_SCHEMES:
                    self._stop()
                    return
                if not self.url.is_special and self.buffer in SPECIAL_SCHEMES:
                    self._stop()
                    return
                if (
                    _includes_credentials(self.url) or self.url.port is not None
                ) and self.buffer == "file":
                    self._stop()
                    return
                if self.url.scheme == "file" and self.url.host == "":
                    self._stop()
                    return
            self.url.scheme = self.buffer
            if self.state_override is not None:
                default = _default_port(self.url.scheme)
                if self.url.port is not None and self.url.port == default:
                    self.url.port = None
                self._stop()
                return
            self.buffer = ""
            if self.url.scheme == "file":
                self.state = _FILE
                return
            if (
                self.url.is_special
                and self.base is not None
                and self.base.scheme == self.url.scheme
            ):
                self.state = _SPECIAL_RELATIVE_OR_AUTHORITY
                return
            if self.url.is_special:
                self.state = _SPECIAL_AUTHORITY_SLASHES
                return
            if self.remaining.startswith("/"):
                self.state = _PATH_OR_AUTHORITY
                self.pointer += 1
                return
            self.url.path = ""
            self.state = _OPAQUE_PATH
            return
        if self.state_override is None:
            self.buffer = ""
            self.state = _NO_SCHEME
            self.pointer = -1
            return
        raise _ParseFailure

    def _no_scheme(self, char: str | None) -> None:
        base = self.base
        if base is None or (base.has_opaque_path and char != "#"):
            raise _ParseFailure
        if base.has_opaque_path and char == "#":
            self.url.scheme = base.scheme
            self.url.path = base.path
            self.url.query = base.query
            self.url.fragment = ""
            self.state = _FRAGMENT
            return
        if base.scheme != "file":
            self.state = _RELATIVE
            self._reconsume()
            return
        self.state = _FILE
        self._reconsume()

    def _special_relative_or_authority(self, char: str | None) -> None:
        if char == "/" and self.remaining.startswith("/"):
            self.state = _SPECIAL_AUTHORITY_IGNORE_SLASHES
            self.pointer += 1
            return
        self.state = _RELATIVE
        self._reconsume()

    def _path_or_authority(self, char: str | None) -> None:
        if char == "/":
            self.state = _AUTHORITY
            return
        self.state = _PATH
        self._reconsume()

    def _relative(self, char: str | None) -> None:
        base = self.base
        assert base is not None
        self.url.scheme = base.scheme
        if char == "/":
            self.state = _RELATIVE_SLASH
            return
        if self.url.is_special and char == "\\":
            self.state = _RELATIVE_SLASH
            return
        self.url.username = base.username
        self.url.password = base.password
        self.url.host = base.host
        self.url.port = base.port
        self.url.path = _clone_path(base.path)
        self.url.query = base.query
        if char == "?":
            self.url.query = ""
            self.state = _QUERY
            return
        if char == "#":
            self.url.fragment = ""
            self.state = _FRAGMENT
            return
        if char is not _EOF:
            self.url.query = None
            _shorten_path(self.url)
            self.state = _PATH
            self._reconsume()

    def _relative_slash(self, char: str | None) -> None:
        base = self.base
        assert base is not None
        if self.url.is_special and _one_of(char, "/\\"):
            self.state = _SPECIAL_AUTHORITY_IGNORE_SLASHES
            return
        if char == "/":
            self.state = _AUTHORITY
            return
        self.url.username = base.username
        self.url.password = base.password
        self.url.host = base.host
        self.url.port = base.port
        self.state = _PATH
        self._reconsume()

    def _special_authority_slashes(self, char: str | None) -> None:
        if char == "/" and self.remaining.startswith("/"):
            self.state = _SPECIAL_AUTHORITY_IGNORE_SLASHES
            self.pointer += 1
            return
        self.state = _SPECIAL_AUTHORITY_IGNORE_SLASHES
        self._reconsume()

    def _special_authority_ignore_slashes(self, char: str | None) -> None:
        if not _one_of(char, "/\\"):
            self.state = _AUTHORITY
            self._reconsume()

    def _authority(self, char: str | None) -> None:
        if char == "@":
            if self.at_sign_seen:
                self.buffer = "%40" + self.buffer
            self.at_sign_seen = True
            for code_point in self.buffer:
                if code_point == ":" and not self.password_token_seen:
                    self.password_token_seen = True
                    continue
                encoded = utf8_percent_encode(code_point, USERINFO_PERCENT_ENCODE_SET)
                if self.password_token_seen:
                    self.url.password += encoded
                else:
                    self.url.username += encoded
            self.buffer = ""
            return
        if char is _EOF or _one_of(char, "/?#") or (self.url.is_special and char == "\\"):
            if self.at_sign_seen and self.buffer == "":
                raise _ParseFailure
            self.pointer -= len(self.buffer) + 1
            self.buffer = ""
            self.state = _HOST
            return
        assert char is not None
        self.buffer += char

    def _host(self, char: str | None) -> None:
        if self.state_override is not None and self.url.scheme == "file":
            self._reconsume()
            self.state = _FILE_HOST
            return
        if char == ":" and not self.inside_brackets:
            if self.buffer == "":
                raise _ParseFailure
            if self.state_override == _HOSTNAME:
                raise _ParseFailure
            host = parse_host(self.buffer, is_opaque=not self.url.is_special)
            if host is None:
                raise _ParseFailure
            self.url.host = host
            self.buffer = ""
            self.state = _PORT
            return
        if char is _EOF or _one_of(char, "/?#") or (self.url.is_special and char == "\\"):
            self._reconsume()
            if self.url.is_special and self.buffer == "":
                raise _ParseFailure
            if (
                self.state_override is not None
                and self.buffer == ""
                and (_includes_credentials(self.url) or self.url.port is not None)
            ):
                raise _ParseFailure
            host = parse_host(self.buffer, is_opaque=not self.url.is_special)
            if host is None:
                raise _ParseFailure
            self.url.host = host
            self.buffer = ""
            self.state = _PATH_START
            if self.state_override is not None:
                self._stop()
            return
        assert char is not None
        if char == "[":
            self.inside_brackets = True
        elif char == "]":
            self.inside_brackets = False
        self.buffer += char

    def _port(self, char: str | None) -> None:
        if char is not None and "0" <= char <= "9":
            self.buffer += char
            return
        if (
            char is _EOF
            or _one_of(char, "/?#")
            or (self.url.is_special and char == "\\")
            or self.state_override is not None
        ):
            if self.buffer != "":
                port = int(self.buffer, 10)
                if port > 65535:
                    raise _ParseFailure
                default = _default_port(self.url.scheme)
                self.url.port = None if port == default else port
                self.buffer = ""
                if self.state_override is not None:
                    self._stop()
                    return
            if self.state_override is not None:
                raise _ParseFailure
            self.state = _PATH_START
            self._reconsume()
            return
        raise _ParseFailure

    def _file(self, char: str | None) -> None:
        url = self.url
        url.scheme = "file"
        url.host = ""
        if _one_of(char, "/\\"):
            self.state = _FILE_SLASH
            return
        base = self.base
        if base is not None and base.scheme == "file":
            url.host = base.host
            url.path = _clone_path(base.path)
            url.query = base.query
            if char == "?":
                url.query = ""
                self.state = _QUERY
                return
            if char == "#":
                url.fragment = ""
                self.state = _FRAGMENT
                return
            if char is not _EOF:
                url.query = None
                if not _starts_with_windows_drive_letter(self._substring_from_pointer()):
                    _shorten_path(url)
                else:
                    url.path = []
                self.state = _PATH
                self._reconsume()
            return
        self.state = _PATH
        self._reconsume()

    def _file_slash(self, char: str | None) -> None:
        if _one_of(char, "/\\"):
            self.state = _FILE_HOST
            return
        base = self.base
        if base is not None and base.scheme == "file":
            self.url.host = base.host
            base_path = base.path
            rest = self._substring_from_pointer()
            if (
                not _starts_with_windows_drive_letter(rest)
                and isinstance(base_path, list)
                and base_path
                and _is_normalized_windows_drive_letter(base_path[0])
            ):
                assert isinstance(self.url.path, list)
                self.url.path.append(base_path[0])
        self.state = _PATH
        self._reconsume()

    def _file_host(self, char: str | None) -> None:
        if char is _EOF or _one_of(char, "/\\?#"):
            self._reconsume()
            if self.state_override is None and _is_windows_drive_letter(self.buffer):
                self.state = _PATH
                return
            if self.buffer == "":
                self.url.host = ""
                if self.state_override is not None:
                    self._stop()
                    return
                self.state = _PATH_START
                return
            host = parse_host(self.buffer, is_opaque=not self.url.is_special)
            if host is None:
                raise _ParseFailure
            if host == "localhost":
                host = ""
            self.url.host = host
            if self.state_override is not None:
                self._stop()
                return
            self.buffer = ""
            self.state = _PATH_START
            return
        assert char is not None
        self.buffer += char

    def _path_start(self, char: str | None) -> None:
        url = self.url
        if url.is_special:
            self.state = _PATH
            if not _one_of(char, "/\\"):
                self._reconsume()
            return
        if self.state_override is None and char == "?":
            url.query = ""
            self.state = _QUERY
            return
        if self.state_override is None and char == "#":
            url.fragment = ""
            self.state = _FRAGMENT
            return
        if char is not _EOF:
            self.state = _PATH
            if char != "/":
                self._reconsume()
            return
        if self.state_override is not None and url.host is None:
            assert isinstance(url.path, list)
            url.path.append("")

    def _path(self, char: str | None) -> None:
        url = self.url
        is_separator = (
            char is _EOF
            or char == "/"
            or (url.is_special and char == "\\")
            or (self.state_override is None and _one_of(char, "?#"))
        )
        if is_separator:
            if _is_double_dot(self.buffer):
                _shorten_path(url)
                if char != "/" and not (url.is_special and char == "\\"):
                    assert isinstance(url.path, list)
                    url.path.append("")
            elif _is_single_dot(self.buffer):
                if char != "/" and not (url.is_special and char == "\\"):
                    assert isinstance(url.path, list)
                    url.path.append("")
            else:
                if (
                    url.scheme == "file"
                    and isinstance(url.path, list)
                    and not url.path
                    and _is_windows_drive_letter(self.buffer)
                ):
                    self.buffer = self.buffer[0] + ":"
                assert isinstance(url.path, list)
                url.path.append(self.buffer)
            self.buffer = ""
            if char == "?":
                url.query = ""
                self.state = _QUERY
            elif char == "#":
                url.fragment = ""
                self.state = _FRAGMENT
            return
        assert char is not None
        self.buffer += utf8_percent_encode(char, PATH_PERCENT_ENCODE_SET)

    def _opaque_path(self, char: str | None) -> None:
        url = self.url
        assert isinstance(url.path, str)
        if char == "?":
            url.query = ""
            self.state = _QUERY
            return
        if char == "#":
            url.fragment = ""
            self.state = _FRAGMENT
            return
        if char == " ":
            if self.remaining.startswith("?") or self.remaining.startswith("#"):
                url.path += "%20"
            else:
                url.path += " "
            return
        if char is not _EOF:
            url.path += utf8_percent_encode(char, C0_PERCENT_ENCODE_SET)

    def _query(self, char: str | None) -> None:
        if char is _EOF or (self.state_override is None and char == "#"):
            encode_set = (
                SPECIAL_QUERY_PERCENT_ENCODE_SET
                if self.url.is_special
                else QUERY_PERCENT_ENCODE_SET
            )
            assert self.url.query is not None
            self.url.query += utf8_percent_encode(self.buffer, encode_set)
            self.buffer = ""
            if char == "#":
                self.url.fragment = ""
                self.state = _FRAGMENT
            return
        assert char is not None
        self.buffer += char

    def _fragment(self, char: str | None) -> None:
        if char is _EOF:
            return
        assert self.url.fragment is not None
        self.url.fragment += utf8_percent_encode(char, FRAGMENT_PERCENT_ENCODE_SET)


def basic_url_parse(
    text: str,
    base: URLRecord | None = None,
    *,
    url: URLRecord | None = None,
    state_override: str | None = None,
) -> URLRecord | None:
    """Run the basic URL parser. None means failure.

    ``url`` and ``state_override`` are the setter entry point. The passed record
    is updated in place, and a failure can leave it partially updated.
    """
    text = _to_usvstring(text)
    if url is None:
        text = _trim_c0_or_space(text)
    text = _remove_ascii_tab_or_newline(text)
    if url is None:
        url = URLRecord()
    parser = _Parser(text, base, url, state_override)
    try:
        return parser.run()
    except _ParseFailure:
        return None


def serialize_path(url: URLRecord) -> str:
    path = url.path
    if isinstance(path, str):
        return path
    return "".join("/" + segment for segment in path)


def serialize_url(url: URLRecord, *, exclude_fragment: bool = False) -> str:
    output = url.scheme + ":"
    if url.host is not None:
        output += "//"
        if url.username or url.password:
            output += url.username
            if url.password:
                output += ":" + url.password
            output += "@"
        output += serialize_host(url.host)
        if url.port is not None:
            output += ":" + str(url.port)
    if (
        url.host is None
        and not url.has_opaque_path
        and isinstance(url.path, list)
        and len(url.path) > 1
        and url.path[0] == ""
    ):
        output += "/."
    output += serialize_path(url)
    if url.query is not None:
        output += "?" + url.query
    if not exclude_fragment and url.fragment is not None:
        output += "#" + url.fragment
    return output


def _serialize_origin(url: URLRecord) -> str:
    scheme = url.scheme
    if scheme == "blob":
        path_url = basic_url_parse(serialize_path(url), None)
        if path_url is None:
            return "null"
        if path_url.scheme in {"http", "https"}:
            return _tuple_origin(path_url)
        return "null"
    if scheme in {"ftp", "http", "https", "ws", "wss"}:
        return _tuple_origin(url)
    return "null"


def _tuple_origin(url: URLRecord) -> str:
    result = url.scheme + "://" + serialize_host(url.host)
    if url.port is not None:
        result += ":" + str(url.port)
    return result


def _search_params_string(url: URLRecord) -> str:
    query = url.query if url.query is not None else ""
    return urlencoded_serialize(urlencoded_parse(query))


def _require_str(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    return value


class URL:
    """Parsed URL. Attributes match the WHATWG URL API getters and setters."""

    __slots__ = ("_record",)

    def __init__(self, record: URLRecord) -> None:
        self._record = record

    @property
    def href(self) -> str:
        return serialize_url(self._record)

    @href.setter
    def href(self, value: str) -> None:
        value = _require_str(value, "href")
        parsed = basic_url_parse(value)
        if parsed is None:
            raise URLParseError("URL failed to parse")
        self._record = parsed

    @property
    def protocol(self) -> str:
        return self._record.scheme + ":"

    @protocol.setter
    def protocol(self, value: str) -> None:
        value = _require_str(value, "protocol")
        basic_url_parse(value + ":", url=self._record, state_override=_SCHEME_START)

    @property
    def username(self) -> str:
        return self._record.username

    @username.setter
    def username(self, value: str) -> None:
        value = _require_str(value, "username")
        if _cannot_have_username_password_port(self._record):
            return
        self._record.username = utf8_percent_encode(
            _to_usvstring(value), USERINFO_PERCENT_ENCODE_SET
        )

    @property
    def password(self) -> str:
        return self._record.password

    @password.setter
    def password(self, value: str) -> None:
        value = _require_str(value, "password")
        if _cannot_have_username_password_port(self._record):
            return
        self._record.password = utf8_percent_encode(
            _to_usvstring(value), USERINFO_PERCENT_ENCODE_SET
        )

    @property
    def host(self) -> str:
        record = self._record
        if record.host is None:
            return ""
        serialized = serialize_host(record.host)
        if record.port is None:
            return serialized
        return serialized + ":" + str(record.port)

    @host.setter
    def host(self, value: str) -> None:
        value = _require_str(value, "host")
        if self._record.has_opaque_path:
            return
        basic_url_parse(value, url=self._record, state_override=_HOST)

    @property
    def hostname(self) -> str:
        if self._record.host is None:
            return ""
        return serialize_host(self._record.host)

    @hostname.setter
    def hostname(self, value: str) -> None:
        value = _require_str(value, "hostname")
        if self._record.has_opaque_path:
            return
        basic_url_parse(value, url=self._record, state_override=_HOSTNAME)

    @property
    def port(self) -> str:
        if self._record.port is None:
            return ""
        return str(self._record.port)

    @port.setter
    def port(self, value: str) -> None:
        value = _require_str(value, "port")
        record = self._record
        if _cannot_have_username_password_port(record):
            return
        if value == "":
            record.port = None
            return
        basic_url_parse(value, url=record, state_override=_PORT)

    @property
    def pathname(self) -> str:
        return serialize_path(self._record)

    @pathname.setter
    def pathname(self, value: str) -> None:
        value = _require_str(value, "pathname")
        record = self._record
        if record.has_opaque_path:
            return
        record.path = []
        basic_url_parse(value, url=record, state_override=_PATH_START)

    @property
    def search(self) -> str:
        query = self._record.query
        if query is None or query == "":
            return ""
        return "?" + query

    @search.setter
    def search(self, value: str) -> None:
        value = _require_str(value, "search")
        record = self._record
        if value == "":
            record.query = None
            return
        if value.startswith("?"):
            value = value[1:]
        record.query = ""
        basic_url_parse(value, url=record, state_override=_QUERY)

    @property
    def hash(self) -> str:
        fragment = self._record.fragment
        if fragment is None or fragment == "":
            return ""
        return "#" + fragment

    @hash.setter
    def hash(self, value: str) -> None:
        value = _require_str(value, "hash")
        record = self._record
        if value == "":
            record.fragment = None
            return
        if value.startswith("#"):
            value = value[1:]
        record.fragment = ""
        basic_url_parse(value, url=record, state_override=_FRAGMENT)

    @property
    def origin(self) -> str:
        return _serialize_origin(self._record)

    @property
    def search_params(self) -> str:
        """``URLSearchParams.toString()`` for this URL's query."""
        return _search_params_string(self._record)

    def to_dict(self) -> dict[str, str]:
        return {
            "href": self.href,
            "origin": self.origin,
            "protocol": self.protocol,
            "username": self.username,
            "password": self.password,
            "host": self.host,
            "hostname": self.hostname,
            "port": self.port,
            "pathname": self.pathname,
            "search": self.search,
            "hash": self.hash,
        }

    def __str__(self) -> str:
        return self.href

    def __repr__(self) -> str:
        return f"URL({self.href!r})"


def parse(input: str, base: str | None = None) -> URL:
    """Parse a URL string, resolving it against base when base is given.

    Raises URLParseError when the standard says parsing must fail, including
    when base itself cannot be parsed.
    """
    if not isinstance(input, str):
        raise TypeError("input must be a str")
    parsed_base: URLRecord | None = None
    if base is not None:
        if not isinstance(base, str):
            raise TypeError("base must be a str or None")
        parsed_base = basic_url_parse(base, None)
        if parsed_base is None:
            raise URLParseError("base URL failed to parse")
    record = basic_url_parse(input, parsed_base)
    if record is None:
        raise URLParseError("URL failed to parse")
    return URL(record)
