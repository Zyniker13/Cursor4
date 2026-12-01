"""Minor-unit conversion."""

import pytest

from ledger.errors import LedgerError
from ledger.money import format_major, parse_major


@pytest.mark.parametrize(
    ("text", "minor"),
    [
        ("12.50", 1250),
        ("-12.50", -1250),
        ("+12.50", 1250),
        ("12.5", 1250),
        ("12", 1200),
        ("0.01", 1),
        ("-0.01", -1),
        ("1.230", 123),
        ("0", 0),
        ("0.00", 0),
    ],
)
def test_parse_major_units(text, minor):
    assert parse_major(text) == minor


@pytest.mark.parametrize("text", ["1.234", "12.501", "0.001", "", "abc", "1,000.00", "NaN", "Infinity"])
def test_parse_major_rejects_inexact_or_invalid(text):
    with pytest.raises(LedgerError):
        parse_major(text)


def test_format_major_units():
    assert format_major(0) == "0.00"
    assert format_major(1250) == "12.50"
    assert format_major(-1250) == "-12.50"
    assert format_major(10) == "0.10"
    assert format_major(-10) == "-0.10"
    assert format_major(448750) == "4487.50"
    assert format_major(208750) == "2087.50"
