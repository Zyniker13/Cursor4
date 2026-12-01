"""CSV import turns each row into a balanced two-posting transaction."""

from __future__ import annotations

from pathlib import Path

import pytest

from ledger.accounts import add_account
from ledger.errors import LedgerError
from ledger.importer import import_csv
from ledger.reports import balance_sheet, trial_balance
from tests.conftest import journal

FIXTURES = Path(__file__).parent / "fixtures"


def _open_import_accounts(conn) -> None:
    add_account(conn, "Checking", "asset")
    add_account(conn, "Groceries", "expense")
    add_account(conn, "Salary", "income")
    add_account(conn, "Rent", "expense")


def _by_description(entries):
    grouped: dict[str, dict] = {}
    for posted, description, name, amount in entries:
        item = grouped.setdefault(description, {"date": posted, "postings": {}})
        assert item["date"] == posted
        item["postings"][name] = amount
    return grouped


def test_csv_import_creates_balanced_entries(conn):
    _open_import_accounts(conn)
    count = import_csv(conn, FIXTURES / "txns.csv", "Checking", FIXTURES / "map.json")
    assert count == 5

    grouped = _by_description(journal(conn))
    assert grouped == {
        "Grocery store": {
            "date": "2026-01-02",
            "postings": {"Groceries": 1250, "Checking": -1250},
        },
        "Bottle return": {
            "date": "2026-01-03",
            "postings": {"Groceries": -1250, "Checking": 1250},
        },
        "Paycheck": {
            "date": "2026-01-15",
            "postings": {"Salary": -250_000, "Checking": 250_000},
        },
        "Rent": {
            "date": "2026-02-01",
            "postings": {"Rent": 80_000, "Checking": -80_000},
        },
        "Cafe, downtown": {
            "date": "2026-02-02",
            "postings": {"Groceries": 425, "Checking": -425},
        },
    }
    for item in grouped.values():
        assert len(item["postings"]) == 2
        assert sum(item["postings"].values()) == 0

    (report,) = trial_balance(conn)
    assert report.total_debit_minor == report.total_credit_minor == 250_000
    (sheet,) = balance_sheet(conn)
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor
    assert sheet.total_assets_minor == 169_575
    assert sheet.current_earnings_minor == 169_575


def test_csv_import_failure_writes_nothing(conn, tmp_path):
    _open_import_accounts(conn)
    csv_path = tmp_path / "bad.csv"
    csv_path.write_text(
        "date,description,amount,account\n"
        "2026-01-02,First,10.00,Groceries\n"
        "2026-01-03,Second,5.00,NotAnAccount\n",
        encoding="utf-8",
    )

    with pytest.raises(LedgerError, match="unknown account"):
        import_csv(conn, csv_path, "Checking")

    assert journal(conn) == []


def test_csv_rejects_extra_precision_and_writes_nothing(conn, tmp_path):
    _open_import_accounts(conn)
    csv_path = tmp_path / "precise.csv"
    csv_path.write_text(
        "date,description,amount,account\n"
        "2026-01-02,Too precise,10.001,Groceries\n"
        "2026-01-03,Ok,5.00,Groceries\n",
        encoding="utf-8",
    )

    with pytest.raises(LedgerError, match="decimal places"):
        import_csv(conn, csv_path, "Checking")

    assert journal(conn) == []


def test_csv_header_is_case_insensitive(conn, tmp_path):
    _open_import_accounts(conn)
    csv_path = tmp_path / "headers.csv"
    csv_path.write_text(
        "Date,Description,Amount,Account\n"
        "2026-04-01,Snack,1.5,Groceries\n",
        encoding="utf-8",
    )
    assert import_csv(conn, csv_path, "Checking") == 1
    grouped = _by_description(journal(conn))
    assert grouped["Snack"]["postings"] == {"Groceries": 150, "Checking": -150}


def test_map_must_be_a_json_object(conn, tmp_path):
    _open_import_accounts(conn)
    csv_path = tmp_path / "one.csv"
    csv_path.write_text(
        "date,description,amount,account\n"
        "2026-01-02,Market,1.00,Groceries\n",
        encoding="utf-8",
    )
    map_path = tmp_path / "map.json"
    map_path.write_text("[]\n", encoding="utf-8")

    with pytest.raises(LedgerError, match="JSON object"):
        import_csv(conn, csv_path, "Checking", map_path)

    assert journal(conn) == []


def test_zero_csv_amount_writes_nothing(conn, tmp_path):
    _open_import_accounts(conn)
    csv_path = tmp_path / "zero.csv"
    csv_path.write_text(
        "date,description,amount,account\n"
        "2026-01-02,Zero,0.00,Groceries\n",
        encoding="utf-8",
    )
    with pytest.raises(LedgerError, match="zero"):
        import_csv(conn, csv_path, "Checking")
    assert journal(conn) == []
