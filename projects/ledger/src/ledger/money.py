"""Money as integer minor units.

v1 always uses two decimal places (cents). The currency code stored on an
account is a label; it does not change the scale. Binary floating point is
never used for amounts.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from ledger.errors import LedgerError

SCALE = 100
_QUANTUM = Decimal("0.01")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
SQL_INT_MIN = -2**63
SQL_INT_MAX = 2**63 - 1


def normalize_currency(value: str) -> str:
    """Return a 3-letter currency code, uppercased."""
    if not isinstance(value, str):
        raise LedgerError("currency must be a string")
    code = value.strip().upper()
    if not _CURRENCY.fullmatch(code):
        raise LedgerError(f"currency {value!r} must be a 3-letter code such as USD")
    return code


def parse_major(text: str) -> int:
    """Convert a signed major-unit decimal string to integer minor units.

    ``-12.50`` becomes ``-1250``. More than two decimal places is an error;
    the value is never rounded. Thousands separators are not accepted.
    """
    if not isinstance(text, str):
        raise LedgerError("amount must be a decimal string in major units")
    raw = text.strip()
    if raw == "" or raw in {"+", "-", ".", "+.", "-."}:
        raise LedgerError(f"invalid amount {text!r}")
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise LedgerError(f"invalid amount {text!r}") from exc
    if not amount.is_finite():
        raise LedgerError(f"invalid amount {text!r}")
    quantized = amount.quantize(_QUANTUM)
    if quantized != amount:
        raise LedgerError(
            f"amount {text!r} has more than 2 decimal places; minor units are cents"
        )
    minor = int(quantized * SCALE)
    _ensure_sql_int(minor, raw)
    return minor


def format_major(minor: int) -> str:
    """Format integer minor units as a major-unit decimal with two places."""
    if isinstance(minor, bool) or not isinstance(minor, int):
        raise TypeError("minor units must be an int")
    sign = "-" if minor < 0 else ""
    value = abs(minor)
    return f"{sign}{value // SCALE}.{value % SCALE:02d}"


def ensure_sql_int(amount: int, label: str) -> int:
    """Reject amounts SQLite cannot store as a signed 64-bit integer."""
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise LedgerError(f"amount for {label!r} must be an integer number of minor units")
    if amount < SQL_INT_MIN or amount > SQL_INT_MAX:
        raise LedgerError(f"amount for {label!r} does not fit in a 64-bit integer")
    return amount


def _ensure_sql_int(amount: int, label: str) -> None:
    if amount < SQL_INT_MIN or amount > SQL_INT_MAX:
        raise LedgerError(f"amount {label!r} does not fit in a 64-bit integer")
