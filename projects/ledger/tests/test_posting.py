"""Posting rules: balance, known accounts, one currency, durability."""

from datetime import date

import pytest

from ledger.accounts import add_account, get_account, list_accounts
from ledger.db import book_currency, connect, init_db
from ledger.errors import LedgerError
from ledger.posting import post_transaction
from ledger.reports import balance_sheet, trial_balance
from tests.conftest import journal, snapshot


def test_unbalanced_post_writes_nothing(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Groceries", "expense")
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="unbalanced"):
        post_transaction(
            conn,
            date(2026, 1, 2),
            "Bad",
            [("Checking", -1250), ("Groceries", 1000)],
        )

    assert snapshot(conn) == before
    post_transaction(
        conn,
        date(2026, 1, 2),
        "Market",
        [("Checking", -1250), ("Groceries", 1250)],
    )
    assert journal(conn) == [
        ("2026-01-02", "Market", "Checking", -1250),
        ("2026-01-02", "Market", "Groceries", 1250),
    ]


def test_unbalanced_post_keeps_existing_rows(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Opening Equity", "equity")
    add_account(conn, "Groceries", "expense")
    post_transaction(
        conn,
        date(2026, 1, 1),
        "Open",
        [("Checking", 100), ("Opening Equity", -100)],
    )
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="unbalanced"):
        post_transaction(
            conn,
            date(2026, 1, 2),
            "Bad",
            [("Checking", -1250), ("Groceries", 1000)],
        )

    assert snapshot(conn) == before
    (report,) = trial_balance(conn)
    assert report.total_debit_minor == report.total_credit_minor == 100


def test_unknown_account_writes_nothing(conn):
    add_account(conn, "Checking", "asset")
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="unknown account"):
        post_transaction(
            conn,
            date(2026, 1, 2),
            "Bad",
            [("Checking", 100), ("Missing", -100)],
        )

    assert snapshot(conn) == before


def test_mixed_currency_post_writes_nothing_and_same_currency_is_allowed(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Equity", "equity")
    post_transaction(conn, date(2026, 1, 1), "Open USD", [("Checking", 100), ("Equity", -100)])
    add_account(conn, "Cash", "asset", currency="EUR")
    add_account(conn, "Equity EUR", "equity", currency="EUR")
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="mixed-currency"):
        post_transaction(
            conn,
            date(2026, 1, 2),
            "Illegal mix",
            [("Checking", 10), ("Cash", -10)],
        )

    assert snapshot(conn) == before
    post_transaction(conn, date(2026, 1, 2), "Open EUR", [("Cash", 50), ("Equity EUR", -50)])

    sections = {section.currency: section for section in trial_balance(conn)}
    assert set(sections) == {"EUR", "USD"}
    assert sections["USD"].total_debit_minor == sections["USD"].total_credit_minor == 100
    assert sections["EUR"].total_debit_minor == sections["EUR"].total_credit_minor == 50
    for sheet in balance_sheet(conn):
        assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor


def test_rejects_non_integer_amounts(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Equity", "equity")
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="integer"):
        post_transaction(
            conn,
            date(2026, 1, 1),
            "Float",
            [("Checking", 1.0), ("Equity", -1.0)],
        )
    with pytest.raises(LedgerError, match="integer"):
        post_transaction(
            conn,
            date(2026, 1, 1),
            "Bool",
            [("Checking", True), ("Equity", -1)],
        )

    assert snapshot(conn) == before


def test_rejects_too_few_postings_and_zero_amounts(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Equity", "equity")

    with pytest.raises(LedgerError, match="at least two"):
        post_transaction(conn, date(2026, 1, 1), "One", [("Checking", 100)])
    with pytest.raises(LedgerError, match="zero"):
        post_transaction(
            conn,
            date(2026, 1, 1),
            "Zero",
            [("Checking", 0), ("Equity", 0)],
        )
    assert journal(conn) == []


def test_duplicate_account_is_rejected(conn):
    add_account(conn, "Checking", "asset")
    with pytest.raises(LedgerError, match="already exists"):
        add_account(conn, "Checking", "asset")
    assert [account.name for account in list_accounts(conn)] == ["Checking"]


def test_accounts_and_postings_are_durable(book_path):
    connection = connect(book_path)
    add_account(connection, "Checking", "asset")
    add_account(connection, "Opening Equity", "equity")
    post_transaction(
        connection,
        date(2026, 1, 1),
        "Open",
        [("Checking", 5000), ("Opening Equity", -5000)],
    )
    connection.close()

    reopened = connect(book_path)
    try:
        assert get_account(reopened, "Checking").type == "asset"
        (report,) = trial_balance(reopened)
        assert report.total_debit_minor == report.total_credit_minor == 5000
        assert journal(reopened) == [
            ("2026-01-01", "Open", "Checking", 5000),
            ("2026-01-01", "Open", "Opening Equity", -5000),
        ]
    finally:
        reopened.close()


def test_init_refuses_to_overwrite_a_book(tmp_path):
    path = tmp_path / "books.sqlite"
    assert init_db(path, "eur") == "EUR"
    connection = connect(path)
    add_account(connection, "Checking", "asset")
    connection.close()

    with pytest.raises(LedgerError, match="already a ledger book"):
        init_db(path)

    connection = connect(path)
    try:
        assert book_currency(connection) == "EUR"
        assert get_account(connection, "Checking") is not None
    finally:
        connection.close()


def test_invalid_currency_and_account_type(conn):
    with pytest.raises(LedgerError, match="3-letter"):
        add_account(conn, "Cash", "asset", currency="US")
    with pytest.raises(LedgerError, match="account type"):
        add_account(conn, "Weird", "revenue")
    assert list_accounts(conn) == []
