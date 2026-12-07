"""OFX 1.x and QFX statements become balanced postings.

TRNAMT is converted to integer cents and posted to the offset account.
Positive debits that account. The balancing account receives the opposite
amount. FITID is stored, so a second import skips those transactions.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from ledger.accounts import add_account
from ledger.db import connect
from ledger.errors import LedgerError
from ledger.ofx import OfxImportResult, import_ofx
from ledger.posting import post_transaction
from ledger.reports import balance_sheet, trial_balance
from tests.conftest import journal, snapshot

FIXTURES = Path(__file__).parent / "fixtures"


def _open_bank(conn) -> None:
    add_account(conn, "Checking", "asset")
    add_account(conn, "Suspense", "expense")


def _by_description(entries):
    grouped: dict[str, dict] = {}
    for posted, description, name, amount in entries:
        item = grouped.setdefault(description, {"date": posted, "postings": {}})
        assert item["date"] == posted
        item["postings"][name] = amount
    return grouped


def _ofx(transactions: str, currency: str = "USD") -> str:
    return (
        "OFXHEADER:100\n"
        "DATA:OFXSGML\n"
        "VERSION:102\n"
        "SECURITY:NONE\n"
        "ENCODING:USASCII\n"
        "CHARSET:1252\n"
        "COMPRESSION:NONE\n"
        "OLDFILEUID:NONE\n"
        "NEWFILEUID:NONE\n"
        "\n"
        "<OFX>\n"
        "<BANKMSGSRSV1>\n"
        "<STMTTRNRS>\n"
        "<STMTRS>\n"
        f"<CURDEF>{currency}\n"
        "<BANKTRANLIST>\n"
        f"{transactions}\n"
        "</BANKTRANLIST>\n"
        "</STMTRS>\n"
        "</STMTTRNRS>\n"
        "</BANKMSGSRSV1>\n"
        "</OFX>\n"
    )


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _fitids(conn) -> list[str]:
    rows = conn.execute("SELECT fitid FROM ofx_imports ORDER BY fitid").fetchall()
    return [str(row["fitid"]) for row in rows]


def test_ofx_imports_bank_debit_credit_and_card(conn):
    _open_bank(conn)
    result = import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")
    assert result == OfxImportResult(3, 0)

    # 20260102120000.000[-5:EST] stays on 2026-01-02. The zone is not applied.
    # Payroll's MEMO is ignored because NAME is present. The card row has MEMO only.
    grouped = _by_description(journal(conn))
    assert grouped == {
        "Market": {
            "date": "2026-01-02",
            "postings": {"Checking": -1250, "Suspense": 1250},
        },
        "Payroll": {
            "date": "2026-01-15",
            "postings": {"Checking": 150_000, "Suspense": -150_000},
        },
        "Corner cafe": {
            "date": "2026-02-03",
            "postings": {"Checking": -4000, "Suspense": 4000},
        },
    }
    for item in grouped.values():
        assert sum(item["postings"].values()) == 0
        assert all(isinstance(amount, int) and not isinstance(amount, bool) for amount in item["postings"].values())

    links = conn.execute(
        """
        SELECT o.fitid AS fitid, t.description AS description
        FROM ofx_imports AS o
        JOIN transactions AS t ON t.id = o.transaction_id
        ORDER BY o.fitid
        """
    ).fetchall()
    assert [(row["fitid"], row["description"]) for row in links] == [
        ("bank-credit-1", "Payroll"),
        ("bank-debit-1", "Market"),
        ("card-charge-1", "Corner cafe"),
    ]
    (report,) = trial_balance(conn)
    assert report.total_debit_minor == report.total_credit_minor
    (sheet,) = balance_sheet(conn)
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor


def test_ofx_second_import_skips_existing_fitids(conn):
    _open_bank(conn)
    import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")
    before = snapshot(conn)

    again = import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")

    assert again == OfxImportResult(0, 3)
    assert snapshot(conn) == before
    assert _fitids(conn) == ["bank-credit-1", "bank-debit-1", "card-charge-1"]


def test_ofx_imports_only_new_fitids(conn, tmp_path):
    _open_bank(conn)
    import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")
    path = _write(
        tmp_path,
        "more.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102120000[-5:EST]\n"
            "<TRNAMT>-12.50\n"
            "<FITID>bank-debit-1\n"
            "<NAME>Market again\n"
            "</STMTTRN>\n"
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260301\n"
            "<TRNAMT>-2.00\n"
            "<FITID>bank-new-1\n"
            "<NAME>New item\n"
            "</STMTTRN>"
        ),
    )

    result = import_ofx(conn, path, "Checking", "Suspense")

    assert result == OfxImportResult(1, 1)
    grouped = _by_description(journal(conn))
    assert "Market again" not in grouped
    assert grouped["Market"]["postings"] == {"Checking": -1250, "Suspense": 1250}
    assert grouped["New item"] == {
        "date": "2026-03-01",
        "postings": {"Checking": -200, "Suspense": 200},
    }
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 4


def test_invalid_new_transaction_keeps_existing_fitids(conn, tmp_path):
    _open_bank(conn)
    import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")
    before = snapshot(conn)
    path = _write(
        tmp_path,
        "bad-more.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102\n"
            "<TRNAMT>-12.50\n"
            "<FITID>bank-debit-1\n"
            "<NAME>Market\n"
            "</STMTTRN>\n"
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260302\n"
            "<TRNAMT>-1.001\n"
            "<FITID>bank-new-2\n"
            "<NAME>Too precise\n"
            "</STMTTRN>"
        ),
    )

    with pytest.raises(LedgerError, match="decimal places"):
        import_ofx(conn, path, "Checking", "Suspense")

    assert snapshot(conn) == before
    assert "bank-new-2" not in _fitids(conn)


def test_qfx_fixture_uses_the_same_parser(conn, tmp_path):
    add_account(conn, "Credit Card", "liability")
    add_account(conn, "Groceries", "expense")
    result = import_ofx(conn, FIXTURES / "statement.qfx", "Credit Card", "Groceries")
    assert result == OfxImportResult(1, 0)
    grouped = _by_description(journal(conn))
    assert grouped == {
        "Corner market": {
            "date": "2026-02-11",
            "postings": {"Credit Card": -1840, "Groceries": 1840},
        }
    }
    assert sum(grouped["Corner market"]["postings"].values()) == 0
    (sheet,) = balance_sheet(conn)
    assert sheet.total_assets_minor == sheet.total_liabilities_minor + sheet.total_equity_minor

    copy = tmp_path / "same.ofx"
    copy.write_bytes((FIXTURES / "statement.qfx").read_bytes())
    again = import_ofx(conn, copy, "Credit Card", "Groceries")
    assert again == OfxImportResult(0, 1)
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
    assert _fitids(conn) == ["qfx-card-1"]


def test_positive_trnamt_debits_the_offset_account(conn, tmp_path):
    add_account(conn, "Credit Card", "liability")
    add_account(conn, "Groceries", "expense")
    path = _write(
        tmp_path,
        "positive.ofx",
        _ofx(
            "<CCSTMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260201\n"
            "<TRNAMT>10.00\n"
            "<FITID>card-positive\n"
            "<NAME>Spec charge\n"
            "</CCSTMTTRN>"
        ),
    )

    import_ofx(conn, path, "Credit Card", "Groceries")

    grouped = _by_description(journal(conn))
    assert grouped["Spec charge"]["postings"] == {"Credit Card": 1000, "Groceries": -1000}
    assert sum(grouped["Spec charge"]["postings"].values()) == 0


def test_closed_tags_entities_and_blank_name(conn, tmp_path):
    _open_bank(conn)
    closed = _write(
        tmp_path,
        "closed.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT</TRNTYPE>\n"
            "<DTPOSTED>20260304</DTPOSTED>\n"
            "<TRNAMT>-3.25</TRNAMT>\n"
            "<FITID>closed-1</FITID>\n"
            "<NAME>Cafe &amp; Co</NAME>\n"
            "</STMTTRN>"
        ),
    )
    memo = _write(
        tmp_path,
        "memo.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>CREDIT\n"
            "<DTPOSTED>20260305\n"
            "<TRNAMT>1.5\n"
            "<FITID>memo-1\n"
            "<NAME>   \n"
            "<MEMO>From memo\n"
            "</STMTTRN>"
        ),
    )

    import_ofx(conn, closed, "Checking", "Suspense")
    import_ofx(conn, memo, "Checking", "Suspense")

    grouped = _by_description(journal(conn))
    assert grouped["Cafe & Co"] == {
        "date": "2026-03-04",
        "postings": {"Checking": -325, "Suspense": 325},
    }
    assert grouped["From memo"] == {
        "date": "2026-03-05",
        "postings": {"Checking": 150, "Suspense": -150},
    }


def test_cp1252_description(conn, tmp_path):
    _open_bank(conn)
    text = _ofx(
        "<STMTTRN>\n"
        "<TRNTYPE>DEBIT\n"
        "<DTPOSTED>20260306\n"
        "<TRNAMT>-1.00\n"
        "<FITID>latin-1\n"
        "<NAME>Cafe\n"
        "</STMTTRN>"
    ).replace("<NAME>Cafe\n", "<NAME>Caf\u00e9\n")
    path = tmp_path / "latin.ofx"
    path.write_bytes(text.encode("cp1252"))

    import_ofx(conn, path, "Checking", "Suspense")

    assert _by_description(journal(conn))["Café"]["postings"]["Checking"] == -100


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("this is not a statement\n", "not an OFX"),
        ("<OFX><STMTTRN><TRNAMT>-1.00\n", "unclosed"),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260102\n"
                "<TRNAMT>0.00\n"
                "<FITID>zero-1\n"
                "<NAME>Zero\n"
                "</STMTTRN>"
            ),
            "zero",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260102\n"
                "<TRNAMT>-1.001\n"
                "<FITID>precise-1\n"
                "<NAME>Precise\n"
                "</STMTTRN>"
            ),
            "decimal places",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260102\n"
                "<TRNAMT>-1.00\n"
                "<NAME>No id\n"
                "</STMTTRN>"
            ),
            "missing FITID",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260102\n"
                "<TRNAMT>-1.00\n"
                "<FITID>noname\n"
                "</STMTTRN>"
            ),
            "missing NAME or MEMO",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>2026-01-02\n"
                "<TRNAMT>-1.00\n"
                "<FITID>iso-date\n"
                "<NAME>ISO\n"
                "</STMTTRN>"
            ),
            "invalid DTPOSTED",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260230\n"
                "<TRNAMT>-1.00\n"
                "<FITID>bad-day\n"
                "<NAME>February\n"
                "</STMTTRN>"
            ),
            "invalid DTPOSTED",
        ),
        (
            _ofx(
                "<STMTTRN>\n"
                "<TRNTYPE>DEBIT\n"
                "<DTPOSTED>20260102\n"
                "<TRNAMT>-1.00\n"
                "<FITID>dup\n"
                "<NAME>First\n"
                "</STMTTRN>\n"
                "<STMTTRN>\n"
                "<TRNTYPE>CREDIT\n"
                "<DTPOSTED>20260103\n"
                "<TRNAMT>2.00\n"
                "<FITID>dup\n"
                "<NAME>Second\n"
                "</STMTTRN>"
            ),
            "duplicate FITID",
        ),
    ],
)
def test_bad_ofx_writes_nothing(conn, tmp_path, text, match):
    _open_bank(conn)
    before = snapshot(conn)
    path = _write(tmp_path, "bad.ofx", text)

    with pytest.raises(LedgerError, match=match):
        import_ofx(conn, path, "Checking", "Suspense")

    assert snapshot(conn) == before


def test_unknown_account_and_same_offset_write_nothing(conn, tmp_path):
    _open_bank(conn)
    before = snapshot(conn)
    path = _write(
        tmp_path,
        "one.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102\n"
            "<TRNAMT>-1.00\n"
            "<FITID>one\n"
            "<NAME>One\n"
            "</STMTTRN>"
        ),
    )

    with pytest.raises(LedgerError, match="unknown account"):
        import_ofx(conn, path, "Checking", "Missing")
    with pytest.raises(LedgerError, match="unknown offset account"):
        import_ofx(conn, path, "Missing", "Suspense")
    with pytest.raises(LedgerError, match="same as the offset"):
        import_ofx(conn, path, "Checking", "Checking")

    assert snapshot(conn) == before


def test_currency_mismatch_writes_nothing(conn, tmp_path):
    add_account(conn, "Checking", "asset")
    add_account(conn, "Suspense", "expense", currency="EUR")
    before = snapshot(conn)
    path = _write(
        tmp_path,
        "usd.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102\n"
            "<TRNAMT>-1.00\n"
            "<FITID>usd-1\n"
            "<NAME>Dollar\n"
            "</STMTTRN>"
        ),
    )
    eur = _write(
        tmp_path,
        "eur.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102\n"
            "<TRNAMT>-1.00\n"
            "<FITID>eur-1\n"
            "<NAME>Euro\n"
            "</STMTTRN>",
            currency="EUR",
        ),
    )

    with pytest.raises(LedgerError, match="EUR"):
        import_ofx(conn, path, "Checking", "Suspense")
    add_account(conn, "Suspense USD", "expense")
    with pytest.raises(LedgerError, match="EUR"):
        import_ofx(conn, eur, "Checking", "Suspense USD")

    assert journal(conn) == []
    assert conn.execute(
        "SELECT 1 FROM ofx_imports WHERE fitid IN ('usd-1', 'eur-1')"
    ).fetchone() is None
    assert snapshot(conn)[1] == before[1]


def test_missing_file_writes_nothing(conn, tmp_path):
    _open_bank(conn)
    before = snapshot(conn)
    with pytest.raises(LedgerError, match="not found"):
        import_ofx(conn, tmp_path / "missing.ofx", "Checking", "Suspense")
    assert snapshot(conn) == before


def test_unbalanced_post_is_still_rejected(conn):
    _open_bank(conn)
    import_ofx(conn, FIXTURES / "statement.ofx", "Checking", "Suspense")
    before = snapshot(conn)

    with pytest.raises(LedgerError, match="unbalanced"):
        post_transaction(
            conn,
            date(2026, 3, 1),
            "Bad",
            [("Checking", -1250), ("Suspense", 1000)],
        )

    assert snapshot(conn) == before
    for item in _by_description(journal(conn)).values():
        assert sum(item["postings"].values()) == 0


def test_schema_stays_version_one_and_recreates_a_missing_fitid_table(conn, tmp_path):
    version = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()["value"]
    assert version == "1"
    conn.execute("DROP TABLE ofx_imports")
    path = _write(
        tmp_path,
        "one.ofx",
        _ofx(
            "<STMTTRN>\n"
            "<TRNTYPE>DEBIT\n"
            "<DTPOSTED>20260102\n"
            "<TRNAMT>-1.00\n"
            "<FITID>rebuilt\n"
            "<NAME>Rebuilt\n"
            "</STMTTRN>"
        ),
    )
    _open_bank(conn)
    before_fail = snapshot(conn)
    with pytest.raises(LedgerError, match="unknown account"):
        import_ofx(conn, path, "Checking", "Missing")
    assert snapshot(conn) == before_fail
    assert conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ofx_imports'"
    ).fetchone() is None

    import_ofx(conn, path, "Checking", "Suspense")
    assert _fitids(conn) == ["rebuilt"]


def test_cli_import_ofx_and_qfx(tmp_path):
    def run(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [sys.executable, "-m", "ledger", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            raise AssertionError(
                f"command {args} failed with {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        return result

    help_text = run(["--help"])
    assert "import-ofx" in help_text.stdout
    run(["init", "books.sqlite"])
    for account_type, name in (
        ("asset", "Checking"),
        ("expense", "Suspense"),
        ("liability", "Credit Card"),
        ("expense", "Groceries"),
    ):
        run(["account", "add", "--type", account_type, name])

    imported = run(
        [
            "import-ofx",
            str(FIXTURES / "statement.ofx"),
            "--offset",
            "Checking",
            "--account",
            "Suspense",
        ]
    )
    assert imported.stdout.strip() == "imported 3 transactions"
    skipped = run(
        [
            "import-ofx",
            str(FIXTURES / "statement.ofx"),
            "--offset",
            "Checking",
            "--account",
            "Suspense",
        ]
    )
    assert skipped.stdout.strip() == "imported 0 transactions, skipped 3 already imported"

    qfx = run(
        [
            "import-ofx",
            str(FIXTURES / "statement.qfx"),
            "--offset",
            "Credit Card",
            "--account",
            "Groceries",
        ]
    )
    assert qfx.stdout.strip() == "imported 1 transaction"
    qfx_again = run(
        [
            "import-ofx",
            str(FIXTURES / "statement.qfx"),
            "--offset",
            "Credit Card",
            "--account",
            "Groceries",
        ]
    )
    assert qfx_again.stdout.strip() == "imported 0 transactions, skipped 1 already imported"

    rejected = run(
        [
            "import-ofx",
            str(FIXTURES / "statement.ofx"),
            "--offset",
            "Checking",
            "--account",
            "Missing",
        ],
        check=False,
    )
    assert rejected.returncode == 1
    assert "unknown account" in rejected.stderr

    connection = connect(tmp_path / "books.sqlite")
    try:
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 4
        total = connection.execute("SELECT COALESCE(SUM(amount), 0) FROM postings").fetchone()[0]
        assert total == 0
        fitids = {
            row[0]
            for row in connection.execute("SELECT fitid FROM ofx_imports")
        }
        assert fitids == {"bank-credit-1", "bank-debit-1", "card-charge-1", "qfx-card-1"}
    finally:
        connection.close()


def test_cli_help_still_lists_import():
    result = subprocess.run(
        [sys.executable, "-m", "ledger", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "import-ofx" in result.stdout
    assert "import" in result.stdout
