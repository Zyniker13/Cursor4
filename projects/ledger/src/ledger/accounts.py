"""Chart of accounts."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ledger.db import book_currency, require_book, transaction
from ledger.errors import LedgerError
from ledger.money import normalize_currency

ACCOUNT_TYPES = ("asset", "liability", "equity", "income", "expense")
DEBIT_NORMAL = frozenset({"asset", "expense"})
CREDIT_NORMAL = frozenset({"liability", "equity", "income"})


@dataclass(frozen=True)
class Account:
    id: int
    name: str
    type: str
    currency: str


def add_account(
    connection: sqlite3.Connection,
    name: str,
    account_type: str,
    currency: str | None = None,
) -> Account:
    """Open an account and commit it.

    ``currency`` defaults to the book's currency. A different code is allowed;
    postings may not mix currencies, and each currency is reported on its own.
    """
    require_book(connection)
    stored_name = validate_name(name)
    stored_type = normalize_type(account_type)
    stored_currency = book_currency(connection) if currency is None else normalize_currency(currency)
    if get_account(connection, stored_name) is not None:
        raise LedgerError(f"account {stored_name!r} already exists")
    with transaction(connection):
        try:
            connection.execute(
                "INSERT INTO accounts (name, type, currency) VALUES (?, ?, ?)",
                (stored_name, stored_type, stored_currency),
            )
        except sqlite3.IntegrityError as exc:
            raise LedgerError(f"account {stored_name!r} already exists") from exc
    created = get_account(connection, stored_name)
    if created is None:
        raise LedgerError(f"account {stored_name!r} was not stored")
    return created


def get_account(connection: sqlite3.Connection, name: str) -> Account | None:
    """Return one account by exact name, or ``None``."""
    require_book(connection)
    row = connection.execute(
        "SELECT id, name, type, currency FROM accounts WHERE name = ?",
        (name,),
    ).fetchone()
    if row is None:
        return None
    return _account_from_row(row)


def list_accounts(connection: sqlite3.Connection) -> list[Account]:
    """Return every account, ordered by name."""
    require_book(connection)
    rows = connection.execute(
        "SELECT id, name, type, currency FROM accounts ORDER BY name"
    ).fetchall()
    return [_account_from_row(row) for row in rows]


def validate_name(name: str) -> str:
    """Strip an account name and reject empty or tabular names."""
    if not isinstance(name, str):
        raise LedgerError("account name must be a string")
    cleaned = name.strip()
    if not cleaned:
        raise LedgerError("account name is empty")
    if any(character in cleaned for character in "\n\r\t"):
        raise LedgerError(f"account name {name!r} cannot contain newlines or tabs")
    return cleaned


def normalize_type(account_type: str) -> str:
    """Return a canonical account type."""
    if not isinstance(account_type, str):
        raise LedgerError("account type must be a string")
    cleaned = account_type.strip().lower()
    if cleaned not in ACCOUNT_TYPES:
        allowed = ", ".join(ACCOUNT_TYPES)
        raise LedgerError(f"account type must be one of: {allowed}")
    return cleaned


def normal_amount(account_type: str, signed_minor: int) -> int:
    """Express a debit-positive balance in normal-balance-positive units.

    Assets and expenses are debit-normal, so the stored sum is already the
    presented amount. Liabilities, equity, and income are credit-normal, so a
    stored credit (negative) is presented as a positive balance.
    """
    if account_type in DEBIT_NORMAL:
        return signed_minor
    if account_type in CREDIT_NORMAL:
        return -signed_minor
    raise LedgerError(f"unknown account type {account_type!r}")


def _account_from_row(row: sqlite3.Row) -> Account:
    return Account(int(row["id"]), str(row["name"]), str(row["type"]), str(row["currency"]))
