"""Balanced transactions.

A transaction has a date, a description, and at least two postings. Each
posting amount is an integer number of minor units. Positive means debit.
The amounts in one transaction sum to zero, and every account in that
transaction uses the same currency.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from ledger.accounts import Account, validate_name
from ledger.db import require_book, transaction
from ledger.errors import LedgerError
from ledger.money import ensure_sql_int


def post_transaction(
    connection: sqlite3.Connection,
    when: date,
    description: str,
    postings: list[tuple[str, int]] | tuple[tuple[str, int], ...],
    *,
    commit: bool = True,
) -> int:
    """Store one balanced transaction and return its id.

    When ``commit`` is false, the caller must already have a transaction open
    and is responsible for committing or rolling it back. A validation error
    raises :class:`ledger.errors.LedgerError` before any rows for this
    transaction are inserted.
    """
    cleaned_date = _validate_date(when)
    cleaned_description = _validate_description(description)
    cleaned_postings = _normalize_postings(postings)
    _validate_shape(cleaned_postings)
    if not commit and not connection.in_transaction:
        raise RuntimeError("commit=False requires an open transaction")
    if commit:
        with transaction(connection):
            return _insert(connection, cleaned_date, cleaned_description, cleaned_postings)
    return _insert(connection, cleaned_date, cleaned_description, cleaned_postings)


def _validate_date(when: object) -> date:
    # ``datetime`` is a subclass of ``date``; reject it so a time cannot sneak in.
    if type(when) is not date:
        raise LedgerError("date must be a datetime.date (YYYY-MM-DD)")
    return when


def _validate_description(description: object) -> str:
    if not isinstance(description, str):
        raise LedgerError("description must be a string")
    cleaned = description.strip()
    if not cleaned:
        raise LedgerError("description is empty")
    return cleaned


def _normalize_postings(postings: object) -> list[tuple[str, int]]:
    if isinstance(postings, (str, bytes)) or not isinstance(postings, (list, tuple)):
        raise LedgerError("postings must be a list of account/amount pairs")
    cleaned: list[tuple[str, int]] = []
    for index, item in enumerate(postings, start=1):
        if isinstance(item, (str, bytes)) or not isinstance(item, (list, tuple)) or len(item) != 2:
            raise LedgerError(f"posting {index} must be an account name and an amount")
        name = validate_name(item[0])
        amount = item[1]
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise LedgerError(
                f"amount for {name!r} must be an integer number of minor units (cents)"
            )
        ensure_sql_int(amount, name)
        if amount == 0:
            raise LedgerError(f"amount for {name!r} is zero")
        cleaned.append((name, amount))
    return cleaned


def _validate_shape(postings: list[tuple[str, int]]) -> None:
    if len(postings) < 2:
        raise LedgerError("a transaction needs at least two postings")
    total = sum(amount for _, amount in postings)
    if total != 0:
        raise LedgerError(f"unbalanced transaction: postings sum to {total} minor units, not 0")


def _insert(
    connection: sqlite3.Connection,
    when: date,
    description: str,
    postings: list[tuple[str, int]],
) -> int:
    require_book(connection)
    accounts = _load_accounts(connection, [name for name, _ in postings])
    currencies = {accounts[name].currency for name, _ in postings}
    if len(currencies) != 1:
        detail = ", ".join(
            f"{name} ({accounts[name].currency})" for name, _ in _unique_names(postings)
        )
        raise LedgerError(f"mixed-currency postings are not allowed: {detail}")
    cursor = connection.execute(
        "INSERT INTO transactions (date, description) VALUES (?, ?)",
        (when.isoformat(), description),
    )
    transaction_id = int(cursor.lastrowid)
    for name, amount in postings:
        connection.execute(
            """
            INSERT INTO postings (transaction_id, account_id, amount)
            VALUES (?, ?, ?)
            """,
            (transaction_id, accounts[name].id, amount),
        )
    row = connection.execute(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total
        FROM postings
        WHERE transaction_id = ?
        """,
        (transaction_id,),
    ).fetchone()
    total = row["total"]
    if isinstance(total, float) or int(row["n"]) < 2 or int(total) != 0:
        raise LedgerError("transaction failed to balance and was not stored")
    return transaction_id


def _load_accounts(connection: sqlite3.Connection, names: list[str]) -> dict[str, Account]:
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        if name not in seen:
            unique.append(name)
            seen.add(name)
    placeholders = ", ".join("?" for _ in unique)
    rows = connection.execute(
        f"""
        SELECT id, name, type, currency
        FROM accounts
        WHERE name IN ({placeholders})
        """,
        unique,
    ).fetchall()
    found = {
        str(row["name"]): Account(
            int(row["id"]), str(row["name"]), str(row["type"]), str(row["currency"])
        )
        for row in rows
    }
    missing = [name for name in unique if name not in found]
    if missing:
        listed = ", ".join(repr(name) for name in missing)
        noun = "account" if len(missing) == 1 else "accounts"
        raise LedgerError(f"unknown {noun} {listed}")
    return found


def _unique_names(postings: list[tuple[str, int]]) -> list[tuple[str, int]]:
    seen: set[str] = set()
    unique: list[tuple[str, int]] = []
    for name, amount in postings:
        if name in seen:
            continue
        seen.add(name)
        unique.append((name, amount))
    return unique
