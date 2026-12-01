"""Shared fixtures for ledger tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ledger.accounts import list_accounts
from ledger.db import connect, init_db


@pytest.fixture
def book_path(tmp_path: Path) -> Path:
    path = tmp_path / "books.sqlite"
    init_db(path)
    return path


@pytest.fixture
def conn(book_path: Path):
    connection = connect(book_path)
    try:
        yield connection
    finally:
        connection.close()


def snapshot(connection: sqlite3.Connection) -> tuple[list[tuple[str, str, str]], list[tuple]]:
    """Accounts plus journal rows, for asserting a rejected command wrote nothing."""
    accounts = [(account.name, account.type, account.currency) for account in list_accounts(connection)]
    return accounts, journal(connection)


def journal(connection: sqlite3.Connection) -> list[tuple[str, str, str, int]]:
    rows = connection.execute(
        """
        SELECT t.date AS date, t.description AS description, a.name AS name, p.amount AS amount
        FROM transactions AS t
        JOIN postings AS p ON p.transaction_id = t.id
        JOIN accounts AS a ON a.id = p.account_id
        ORDER BY t.id, p.id
        """
    ).fetchall()
    return [
        (str(row["date"]), str(row["description"]), str(row["name"]), int(row["amount"]))
        for row in rows
    ]
