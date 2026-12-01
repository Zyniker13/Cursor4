"""Direct checks for origin, percent-encoding, and relative resolution."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from whatwg_url import URLParseError, parse
from whatwg_url.percent import SPECIAL_QUERY_PERCENT_ENCODE_SET, utf8_percent_encode

WPT = Path(__file__).parent / "wpt"


def test_relative_resolution_replaces_the_last_segment() -> None:
    url = parse("bar", "http://example.com/foo/baz")
    assert url.href == "http://example.com/foo/bar"
    assert url.pathname == "/foo/bar"
    assert url.origin == "http://example.com"


def test_relative_dotdot_and_query_and_fragment() -> None:
    assert parse("../x", "http://example.com/a/b/c").href == "http://example.com/a/x"
    assert parse("?q=1", "https://example.com/a/b").href == "https://example.com/a/b?q=1"
    assert parse("#h", "https://example.com/a?q=1").href == "https://example.com/a?q=1#h"
    assert parse("#h", "https://example.com/a?q=1").search == "?q=1"
    assert parse("#h", "https://example.com/a?q=1").hash == "#h"


def test_scheme_relative_and_absolute() -> None:
    assert parse("//example.org/a", "https://example.com/b").href == "https://example.org/a"
    assert parse("https://other.test/x", "http://example.com/a").href == "https://other.test/x"


def test_origin_drops_default_port_and_keeps_explicit_port() -> None:
    assert parse("https://example.com:443/a").origin == "https://example.com"
    assert parse("http://example.com:8080/a").origin == "http://example.com:8080"
    assert parse("ws://example.com:80/").origin == "ws://example.com"
    assert parse("wss://example.com:8443/").origin == "wss://example.com:8443"


def test_blob_and_opaque_origins() -> None:
    assert parse("blob:https://example.com:443/uuid").origin == "https://example.com"
    assert parse("blob:http://example.org:88/uuid").origin == "http://example.org:88"
    assert parse("blob:about:blank").origin == "null"
    assert parse("data:text/plain,hi").origin == "null"
    assert parse("mailto:user@example.com").origin == "null"
    assert parse("file:///tmp/a").origin == "null"


def test_ipv4_and_ipv6_origin_and_serialization() -> None:
    assert parse("http://192.168.257").href == "http://192.168.1.1/"
    assert parse("http://192.168.257").origin == "http://192.168.1.1"
    assert parse("https://[2001:db8::1]/a").hostname == "[2001:db8::1]"
    assert parse("https://[2001:db8::1]/a").origin == "https://[2001:db8::1]"
    assert parse("http://127.0.0.1:8080").host == "127.0.0.1:8080"


def test_percent_encoding_sets() -> None:
    assert parse("http://example.com/a b").pathname == "/a%20b"
    assert parse("http://example.com/a?b c").search == "?b%20c"
    assert parse("http://example.com/a?x'y").search == "?x%27y"
    assert parse("sc://host/a?x'y").search == "?x'y"
    assert parse("http://example.com/a#<>`").hash == "#%3C%3E%60"
    credentials = parse("http://user name:pass|word@example.com")
    assert credentials.username == "user%20name"
    assert credentials.password == "pass%7Cword"
    assert parse("http://user@name:pass@example.com").username == "user%40name"
    snowman = parse("http://example.com/☃")
    assert snowman.pathname == "/%E2%98%83"
    assert snowman.href == "http://example.com/%E2%98%83"


def test_percent_encoding_fixture_utf8() -> None:
    data = json.loads((WPT / "percent-encoding.json").read_text(encoding="utf-8"))
    checked = 0
    for item in data:
        if not isinstance(item, dict):
            continue
        expected = item["output"].get("utf-8")
        if expected is None:
            continue
        assert utf8_percent_encode(item["input"], SPECIAL_QUERY_PERCENT_ENCODE_SET) == expected
        checked += 1
    assert checked >= 5


def test_invalid_input_raises() -> None:
    with pytest.raises(URLParseError):
        parse("http://[")
    with pytest.raises(URLParseError):
        parse("/relative")
    with pytest.raises(URLParseError):
        parse("https://example.com:70000")
    with pytest.raises(URLParseError):
        parse("ok", "not a base")


def test_empty_query_and_fragment_serialization() -> None:
    url = parse("?", "http://example.org/foo/bar")
    assert url.href == "http://example.org/foo/bar?"
    assert url.search == ""
    hashed = parse("#", "http://example.org/foo/bar")
    assert hashed.href == "http://example.org/foo/bar#"
    assert hashed.hash == ""


def test_cli_prints_json_parts() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "whatwg_url", "/x", "http://example.com/a/b"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["href"] == "http://example.com/x"
    assert payload["origin"] == "http://example.com"
    assert payload["pathname"] == "/x"
    assert set(payload) == {
        "href",
        "origin",
        "protocol",
        "username",
        "password",
        "host",
        "hostname",
        "port",
        "pathname",
        "search",
        "hash",
    }


def test_cli_failure_exits_nonzero() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "whatwg_url", "http://["],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 1
    assert "URLParseError" in completed.stderr
