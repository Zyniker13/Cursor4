"""Trial balance, balance sheet, and income statement."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from ledger.accounts import add_account
from ledger.errors import LedgerError
from ledger.posting import post_transaction
from ledger.reports import (
    BalanceSheet,
    IncomeStatement,
    TrialBalanceLine,
    balance_sheet,
    format_balance_sheet,
    format_income_statement,
    format_trial_balance,
    income_statement,
    trial_balance,
)

FIXTURE = Path(__file__).parent / "fixtures" / "income.json"


def _post_readme_scenario(conn) -> None:
    add_account(conn, "Checking", "asset")
    add_account(conn, "Credit Card", "liability")
    add_account(conn, "Opening Equity", "equity")
    add_account(conn, "Salary", "income")
    add_account(conn, "Groceries", "expense")
    add_account(conn, "Rent", "expense")
    post_transaction(
        conn,
        date(2026, 1, 1),
        "Opening balance",
        [("Checking", 150_000), ("Opening Equity", -150_000)],
    )
    post_transaction(
        conn,
        date(2026, 1, 2),
        "Market",
        [("Checking", -1250), ("Groceries", 1250)],
    )
    post_transaction(
        conn,
        date(2026, 1, 15),
        "Payroll",
        [("Checking", 300_000), ("Salary", -300_000)],
    )
    post_transaction(
        conn,
        date(2026, 2, 1),
        "February rent",
        [("Rent", 90_000), ("Credit Card", -90_000)],
    )


def test_trial_balance_debits_equal_credits(conn):
    _post_readme_scenario(conn)
    (report,) = trial_balance(conn)

    assert report.lines == (
        TrialBalanceLine("Checking", "asset", 448_750, 0),
        TrialBalanceLine("Credit Card", "liability", 0, 90_000),
        TrialBalanceLine("Opening Equity", "equity", 0, 150_000),
        TrialBalanceLine("Salary", "income", 0, 300_000),
        TrialBalanceLine("Groceries", "expense", 1250, 0),
        TrialBalanceLine("Rent", "expense", 90_000, 0),
    )
    assert report.total_debit_minor == report.total_credit_minor == 540_000
    text = format_trial_balance(report)
    assert text.count("5400.00") == 2


def test_balance_sheet_equation(conn):
    _post_readme_scenario(conn)
    (sheet,) = balance_sheet(conn)

    assert [(line.name, line.amount_minor) for line in sheet.assets] == [("Checking", 448_750)]
    assert [(line.name, line.amount_minor) for line in sheet.liabilities] == [("Credit Card", 90_000)]
    assert [(line.name, line.amount_minor) for line in sheet.equity] == [("Opening Equity", 150_000)]
    assert sheet.current_earnings_minor == 208_750
    assert sheet.total_assets_minor == 448_750
    assert sheet.total_liabilities_minor == 90_000
    assert sheet.total_equity_minor == 358_750
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor

    text = format_balance_sheet(sheet)
    assert "Current earnings" in text
    assert "4487.50 = 900.00 + 3587.50" in text
    assert "Total equity includes current earnings." in text


def test_income_statement_for_the_readme_scenario(conn):
    _post_readme_scenario(conn)
    (statement,) = income_statement(conn, date(2026, 1, 1), date(2026, 12, 31))

    assert [(line.name, line.amount_minor) for line in statement.income] == [("Salary", 300_000)]
    assert [(line.name, line.amount_minor) for line in statement.expenses] == [
        ("Groceries", 1250),
        ("Rent", 90_000),
    ]
    assert statement.total_income_minor == 300_000
    assert statement.total_expenses_minor == 91_250
    assert statement.net_income_minor == 208_750
    assert "2087.50" in format_income_statement(statement)

    (january,) = income_statement(conn, date(2026, 1, 1), date(2026, 1, 31))
    assert [(line.name, line.amount_minor) for line in january.expenses] == [("Groceries", 1250)]
    assert january.net_income_minor == 298_750


def test_balance_sheet_holds_with_a_loss_and_a_split(conn):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Equity", "equity")
    add_account(conn, "Groceries", "expense")
    add_account(conn, "Supplies", "expense")
    post_transaction(conn, date(2026, 1, 1), "Open", [("Checking", 10_000), ("Equity", -10_000)])
    post_transaction(
        conn,
        date(2026, 1, 2),
        "Split shop",
        [("Checking", -5000), ("Groceries", 3000), ("Supplies", 2000)],
    )

    (report,) = trial_balance(conn)
    assert report.total_debit_minor == report.total_credit_minor == 10_000

    (sheet,) = balance_sheet(conn)
    assert sheet.total_assets_minor == 5000
    assert sheet.total_liabilities_minor == 0
    assert sheet.current_earnings_minor == -5000
    assert sheet.total_equity_minor == 5000
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor
    assert "-50.00" in format_balance_sheet(sheet)


def test_income_statement_matches_fixture(conn):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    types = {account["name"]: account["type"] for account in fixture["accounts"]}
    for account in fixture["accounts"]:
        add_account(conn, account["name"], account["type"])
    for txn in fixture["transactions"]:
        post_transaction(
            conn,
            date.fromisoformat(txn["date"]),
            txn["description"],
            [(name, amount) for name, amount in txn["postings"]],
        )

    (statement,) = income_statement(
        conn,
        date.fromisoformat(fixture["from"]),
        date.fromisoformat(fixture["to"]),
    )
    expected = fixture["expected"]
    assert expected["net_income"] == 124_796
    assert [(line.name, line.amount_minor) for line in statement.income] == [
        tuple(item) for item in expected["income"]
    ]
    assert [(line.name, line.amount_minor) for line in statement.expenses] == [
        tuple(item) for item in expected["expenses"]
    ]
    assert statement.total_income_minor == expected["total_income"] == 250_325
    assert statement.total_expenses_minor == expected["total_expenses"] == 125_529
    assert statement.net_income_minor == expected["net_income"] == 124_796

    signed = {"income": 0, "expense": 0}
    for txn in fixture["transactions"]:
        if fixture["from"] <= txn["date"] <= fixture["to"]:
            for name, amount in txn["postings"]:
                kind = types[name]
                if kind in signed:
                    signed[kind] += amount
    assert statement.total_income_minor == -signed["income"]
    assert statement.total_expenses_minor == signed["expense"]
    assert statement.net_income_minor == -signed["income"] - signed["expense"]

    (sheet,) = balance_sheet(conn)
    # Cumulative earnings include 2025 consulting (5000) and the 2027 paycheck (250000).
    assert sheet.current_earnings_minor == 379_796
    assert sheet.total_assets_minor == 479_796
    assert [(line.name, line.amount_minor) for line in sheet.equity] == [("Opening Equity", 100_000)]
    assert sheet.total_liabilities_minor == 0
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor

    (report,) = trial_balance(conn)
    assert report.total_debit_minor == report.total_credit_minor == 605_325


def test_empty_book_balances(conn):
    (report,) = trial_balance(conn)
    assert report.currency == "USD"
    assert report.lines == ()
    assert report.total_debit_minor == report.total_credit_minor == 0
    (sheet,) = balance_sheet(conn)
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor == 0
    (statement,) = income_statement(conn, date(2026, 1, 1), date(2026, 12, 31))
    assert statement.net_income_minor == 0
    assert isinstance(statement, IncomeStatement)
    assert isinstance(sheet, BalanceSheet)


def test_inverted_income_range_is_rejected(conn):
    with pytest.raises(LedgerError, match="after"):
        income_statement(conn, date(2026, 12, 31), date(2026, 1, 1))
