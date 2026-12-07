"""The command-line contract."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from ledger.db import connect
from ledger.reports import balance_sheet, trial_balance

FIXTURES = Path(__file__).parent / "fixtures"


def _run(cwd: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "ledger", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"command {args} failed with {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def test_help_lists_the_contract_commands():
    result = _run(Path.cwd(), ["--help"])
    assert result.returncode == 0
    for command in ("init", "account add", "post", "import", "trial-balance", "balance-sheet", "income"):
        assert command in result.stdout


def test_cli_contract_posts_and_reports(tmp_path):
    _run(tmp_path, ["init", "books.sqlite"])
    _run(tmp_path, ["account", "add", "--type", "asset", "Checking"])
    _run(tmp_path, ["account", "add", "--type", "liability", "Credit Card"])
    _run(tmp_path, ["account", "add", "--type", "equity", "Opening Equity"])
    _run(tmp_path, ["account", "add", "--type", "income", "Salary"])
    _run(tmp_path, ["account", "add", "--type", "expense", "Groceries"])
    _run(tmp_path, ["account", "add", "--type", "expense", "Rent"])
    posted = _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-01-02",
            "--description",
            "Market",
            "Checking",
            "-1250",
            "Groceries",
            "1250",
        ],
    )
    assert "posted transaction" in posted.stdout
    _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-01-01",
            "--description",
            "Opening balance",
            "Checking",
            "150000",
            "Opening Equity",
            "-150000",
        ],
    )
    _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-01-15",
            "--description",
            "Payroll",
            "Checking",
            "300000",
            "Salary",
            "-300000",
        ],
    )
    _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-02-01",
            "--description",
            "February rent",
            "Rent",
            "90000",
            "Credit Card",
            "-90000",
        ],
    )

    trial = _run(tmp_path, ["report", "trial-balance"])
    sheet = _run(tmp_path, ["report", "balance-sheet"])
    income = _run(
        tmp_path,
        ["report", "income", "--from", "2026-01-01", "--to", "2026-12-31"],
    )
    assert "Trial balance (USD)" in trial.stdout
    assert trial.stdout.count("5400.00") == 2
    assert "Balance sheet (USD)" in sheet.stdout
    assert "Current earnings" in sheet.stdout
    assert "4487.50 = 900.00 + 3587.50" in sheet.stdout
    assert "Income statement (USD)" in income.stdout
    assert "2026-01-01 to 2026-12-31" in income.stdout
    assert "2087.50" in income.stdout

    connection = connect(tmp_path / "books.sqlite")
    try:
        amounts = [
            int(row[0])
            for row in connection.execute("SELECT amount FROM postings ORDER BY id")
        ]
        assert -1250 in amounts
        assert 1250 in amounts
        assert sum(amounts) == 0
        (report,) = trial_balance(connection)
        assert report.total_debit_minor == report.total_credit_minor == 540_000
        (balance,) = balance_sheet(connection)
        assert balance.total_assets_minor == balance.total_liabilities_minor + balance.total_equity_minor
    finally:
        connection.close()


def test_cli_unbalanced_post_is_rejected(tmp_path):
    _run(tmp_path, ["init", "books.sqlite"])
    _run(tmp_path, ["account", "add", "--type", "asset", "Checking"])
    _run(tmp_path, ["account", "add", "--type", "expense", "Groceries"])
    _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-01-01",
            "--description",
            "Open",
            "Checking",
            "500",
            "Groceries",
            "-500",
        ],
    )
    rejected = _run(
        tmp_path,
        [
            "post",
            "--date",
            "2026-01-02",
            "--description",
            "Bad",
            "Checking",
            "-1250",
            "Groceries",
            "1000",
        ],
        check=False,
    )
    assert rejected.returncode == 1
    assert "unbalanced" in rejected.stderr

    connection = connect(tmp_path / "books.sqlite")
    try:
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 2
        assert connection.execute("SELECT COALESCE(SUM(amount), 0) FROM postings").fetchone()[0] == 0
    finally:
        connection.close()


def test_cli_import(tmp_path):
    _run(tmp_path, ["init", "books.sqlite"])
    for account_type, name in (
        ("asset", "Checking"),
        ("expense", "Groceries"),
        ("income", "Salary"),
        ("expense", "Rent"),
    ):
        _run(tmp_path, ["account", "add", "--type", account_type, name])
    imported = _run(
        tmp_path,
        [
            "import",
            str(FIXTURES / "txns.csv"),
            "--offset",
            "Checking",
            "--map",
            str(FIXTURES / "map.json"),
        ],
    )
    assert imported.stdout.strip() == "imported 5 transactions"

    connection = connect(tmp_path / "books.sqlite")
    try:
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 5
        total = connection.execute("SELECT COALESCE(SUM(amount), 0) FROM postings").fetchone()[0]
        assert total == 0
        descriptions = {
            row[0]
            for row in connection.execute("SELECT description FROM transactions")
        }
        assert "Bottle return" in descriptions
        assert "Cafe, downtown" in descriptions
    finally:
        connection.close()


def test_cli_uses_ledger_db_env(tmp_path):
    database = tmp_path / "custom.sqlite"
    env = {**os.environ, "LEDGER_DB": str(database)}
    init = subprocess.run(
        [sys.executable, "-m", "ledger", "init", str(database)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stderr
    added = subprocess.run(
        [sys.executable, "-m", "ledger", "account", "add", "--type", "asset", "Checking"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert added.returncode == 0, added.stderr
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT name FROM accounts").fetchone()[0] == "Checking"
    finally:
        connection.close()
