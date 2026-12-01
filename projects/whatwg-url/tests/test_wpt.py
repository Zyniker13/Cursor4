"""Offline web-platform-tests for the URL parser, setters, origin, and domain-to-ASCII."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from whatwg_url import URLParseError, parse
from whatwg_url.host import domain_to_ascii

WPT = Path(__file__).parent / "wpt"
_URL_FIELDS = (
    "href",
    "protocol",
    "username",
    "password",
    "host",
    "hostname",
    "port",
    "pathname",
    "search",
    "hash",
)


def _load(name: str) -> list:
    return json.loads((WPT / name).read_text(encoding="utf-8"))


def _url_cases(name: str) -> list[dict]:
    return [item for item in _load(name) if isinstance(item, dict)]


URLTESTDATA = _url_cases("urltestdata.json")
JAVASCRIPT_ONLY = _url_cases("urltestdata-javascript-only.json")
TOASCII = [item for item in _load("toascii.json") if isinstance(item, dict)]
_SETTER_NAMES = (
    "protocol",
    "username",
    "password",
    "host",
    "hostname",
    "port",
    "pathname",
    "search",
    "hash",
    "href",
)
_SETTERS = _load("setters_tests.json")
SETTER_CASES = [
    (name, case)
    for name in _SETTER_NAMES
    for case in _SETTERS[name]
]


def _case_id(case: dict) -> str:
    base = case.get("base")
    base_text = "" if base is None else f" base={base}"
    text = f"{case.get('input', '')}{base_text}"
    return text.encode("unicode_escape").decode("ascii")[:180]


@pytest.mark.parametrize("case", URLTESTDATA, ids=_case_id)
def test_urltestdata(case: dict) -> None:
    _assert_url_case(case)


@pytest.mark.parametrize("case", JAVASCRIPT_ONLY, ids=_case_id)
def test_urltestdata_javascript_only(case: dict) -> None:
    _assert_url_case(case)


def _assert_url_case(case: dict) -> None:
    raw_input = case["input"]
    base = case.get("base")
    if case.get("failure"):
        with pytest.raises(URLParseError):
            parse(raw_input, base)
        return
    try:
        url = parse(raw_input, base)
    except URLParseError as exc:
        pytest.fail(f"unexpected failure for {raw_input!r} base {base!r}: {exc}")
    for field in _URL_FIELDS:
        assert getattr(url, field) == case[field], field
    if "origin" in case:
        assert url.origin == case["origin"]
    if "searchParams" in case:
        assert url.search_params == case["searchParams"]


@pytest.mark.parametrize("case", TOASCII, ids=lambda case: repr(case["input"])[:120])
def test_toascii(case: dict) -> None:
    result = domain_to_ascii(case["input"], be_strict=False)
    assert result == case["output"]


def _setter_id(item: tuple[str, dict]) -> str:
    name, case = item
    text = f"{name} {case.get('href', '')} = {case.get('new_value', '')}"
    return text.encode("unicode_escape").decode("ascii")[:180]


@pytest.mark.parametrize("item", SETTER_CASES, ids=_setter_id)
def test_setters(item: tuple[str, dict]) -> None:
    name, case = item
    try:
        url = parse(case["href"])
    except URLParseError as exc:
        pytest.fail(f"setter base failed to parse {case['href']!r}: {exc}")
    setattr(url, name, case["new_value"])
    for field, expected in case["expected"].items():
        assert getattr(url, field) == expected, field


def test_fixture_counts_are_stable() -> None:
    """Guard against silently dropping vendored cases."""
    assert len(URLTESTDATA) == 915
    assert sum(1 for case in URLTESTDATA if case.get("failure")) == 275
    assert len(JAVASCRIPT_ONLY) == 3
    assert len(TOASCII) == 87
    assert len(SETTER_CASES) == 284
