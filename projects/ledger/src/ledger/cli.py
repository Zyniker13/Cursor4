"""Command-line interface for the ledger."""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date

from ledger.accounts import ACCOUNT_TYPES, add_account, normalize_type
from ledger.db import init_db, open_book
from ledger.errors import LedgerError
from ledger.importer import import_csv
from ledger.ofx import import_ofx
from ledger.posting import post_transaction
from ledger.reports import (
    balance_sheet,
    format_balance_sheet,
    format_income_statement,
    format_trial_balance,
    income_statement,
    trial_balance,
)

_NEGATIVE_AMOUNT = re.compile(r"^-\d+(?:\.\d+)?$")
_VALUED_OPTIONS = {"--db", "--date", "--description", "--currency", "--type", "--offset", "--map", "--from", "--to"}


def main(argv: list[str] | None = None) -> int:
    """Run the ledger CLI. Returns a process status code."""
    if argv is None:
        argv = sys.argv[1:]
    parser = _build_parser()
    try:
        args = parser.parse_args(_shield_negative_amounts(list(argv)))
        _dispatch(args)
    except LedgerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def console_main() -> None:
    """Setuptools entry point."""
    sys.exit(main())


def _dispatch(args: argparse.Namespace) -> None:
    if args.command == "init":
        currency = init_db(args.database, args.currency)
        print(f"initialized {args.database} ({currency})")
        return
    connection = open_book(args.db)
    try:
        if args.command == "account":
            account = add_account(connection, args.name, args.account_type, args.currency)
            print(f"added {account.type} account {account.name} ({account.currency})")
        elif args.command == "post":
            transaction_id = post_transaction(
                connection,
                _parse_cli_date(args.date),
                args.description,
                _parse_posting_args(args.postings),
            )
            print(f"posted transaction {transaction_id}")
        elif args.command == "import":
            count = import_csv(connection, args.csv_path, args.offset, args.map_path)
            noun = "transaction" if count == 1 else "transactions"
            print(f"imported {count} {noun}")
        elif args.command == "import-ofx":
            result = import_ofx(connection, args.ofx_path, args.offset, args.balancing_account)
            print(_format_ofx_result(result.imported, result.skipped))
        elif args.command == "report":
            _report(connection, args)
        else:
            raise LedgerError(f"unknown command {args.command}")
    finally:
        connection.close()


def _format_ofx_result(imported: int, skipped: int) -> str:
    noun = "transaction" if imported == 1 else "transactions"
    message = f"imported {imported} {noun}"
    if skipped:
        message += f", skipped {skipped} already imported"
    return message


def _report(connection, args: argparse.Namespace) -> None:
    if args.report_name == "trial-balance":
        _emit(trial_balance(connection), format_trial_balance)
    elif args.report_name == "balance-sheet":
        _emit(balance_sheet(connection), format_balance_sheet)
    elif args.report_name == "income":
        _emit(
            income_statement(connection, _parse_cli_date(args.date_from), _parse_cli_date(args.date_to)),
            format_income_statement,
        )
    else:
        raise LedgerError(f"unknown report {args.report_name}")


def _emit(sections, formatter) -> None:
    print("\n\n".join(formatter(section).rstrip("\n") for section in sections))


def _parse_cli_date(value: str) -> date:
    text = value.strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise LedgerError(f"invalid date {value!r}; use YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise LedgerError(f"invalid date {value!r}; use YYYY-MM-DD")
    return parsed


def _parse_posting_args(tokens: list[str]) -> list[tuple[str, int]]:
    cleaned = [_unshield(token) for token in tokens]
    if len(cleaned) < 2 or len(cleaned) % 2 != 0:
        raise LedgerError(
            "postings must be account/amount pairs, at least two "
            "(for example: Checking -1250 Groceries 1250)"
        )
    pairs: list[tuple[str, int]] = []
    for index in range(0, len(cleaned), 2):
        account = cleaned[index].strip()
        amount_text = cleaned[index + 1].strip()
        if not re.fullmatch(r"[+-]?\d+", amount_text):
            raise LedgerError(
                f"amount {amount_text!r} is not an integer number of minor units (cents)"
            )
        pairs.append((account, int(amount_text)))
    return pairs


def _unshield(token: str) -> str:
    if token.startswith(" ") and _NEGATIVE_AMOUNT.fullmatch(token[1:]):
        return token[1:]
    return token


def _shield_negative_amounts(argv: list[str]) -> list[str]:
    """Keep negative amounts from being parsed as flags.

    ``post --date 2026-01-02 --description Market Checking -1250 Groceries 1250``
    must treat ``-1250`` as an amount. argparse already allows tokens that look
    like negative numbers unless an option itself looks like one; prefixing a
    space makes the spec command stable either way.
    """
    command_at = _command_index(argv)
    if command_at is None or argv[command_at] != "post":
        return argv
    shielded = list(argv[: command_at + 1])
    index = command_at + 1
    while index < len(argv):
        token = argv[index]
        if token in _VALUED_OPTIONS:
            shielded.append(token)
            if index + 1 < len(argv):
                shielded.append(argv[index + 1])
            index += 2
            continue
        if _NEGATIVE_AMOUNT.fullmatch(token):
            shielded.append(" " + token)
        else:
            shielded.append(token)
        index += 1
    return shielded


def _command_index(argv: list[str]) -> int | None:
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--db":
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return index
    return None


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--db",
        default=os.environ.get("LEDGER_DB", "books.sqlite"),
        help="SQLite book to open (default: books.sqlite, or $LEDGER_DB)",
    )
    parser = argparse.ArgumentParser(
        prog="ledger",
        description="Double-entry book of record stored in SQLite.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
        epilog=(
            "examples:\n"
            "  python -m ledger init books.sqlite\n"
            "  python -m ledger account add --type asset Checking\n"
            "  python -m ledger post --date 2026-01-02 --description Market "
            "Checking -1250 Groceries 1250\n"
            "  python -m ledger import txns.csv --offset Checking --map map.json\n"
            "  python -m ledger import-ofx file.ofx --offset Checking --account Suspense\n"
            "  python -m ledger report trial-balance\n"
            "  python -m ledger report balance-sheet\n"
            "  python -m ledger report income --from 2026-01-01 --to 2026-12-31\n"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="create a new book", parents=[common])
    init_parser.add_argument("database", help="SQLite file to create")
    init_parser.add_argument("--currency", default="USD", help="book currency code (default: USD)")

    account_parser = sub.add_parser("account", help="manage accounts", parents=[common])
    account_sub = account_parser.add_subparsers(dest="account_command", required=True)
    add_parser = account_sub.add_parser("add", help="open an account", parents=[common])
    add_parser.add_argument(
        "--type",
        required=True,
        dest="account_type",
        type=_account_type,
        help="account type: " + ", ".join(ACCOUNT_TYPES),
    )
    add_parser.add_argument(
        "--currency",
        default=None,
        help="currency code (default: the book currency)",
    )
    add_parser.add_argument("name", help="unique account name")

    post_parser = sub.add_parser(
        "post",
        help="record a balanced transaction",
        parents=[common],
        description=(
            "Amounts are integer minor units (cents). Positive means debit. "
            "Pass two or more account/amount pairs. Quote account names that contain spaces."
        ),
    )
    post_parser.add_argument("--date", required=True, help="transaction date (YYYY-MM-DD)")
    post_parser.add_argument("--description", required=True, help="transaction description")
    post_parser.add_argument(
        "postings",
        nargs="+",
        help="account and minor-unit amount, repeated (Checking -1250 Groceries 1250)",
    )

    import_parser = sub.add_parser(
        "import",
        help="import CSV rows as balanced transactions",
        parents=[common],
        description=(
            "Each CSV row becomes one balanced transaction against --offset. "
            "Re-running an import posts the rows again."
        ),
    )
    import_parser.add_argument("csv_path", help="CSV file with date, description, amount, account")
    import_parser.add_argument(
        "--offset",
        required=True,
        help="balancing account, often a bank asset such as Checking",
    )
    import_parser.add_argument(
        "--map",
        dest="map_path",
        default=None,
        help="JSON object mapping source account names to ledger account names",
    )

    ofx_parser = sub.add_parser(
        "import-ofx",
        help="import an OFX 1.x or QFX statement",
        parents=[common],
        description=(
            "Each STMTTRN or CCSTMTTRN becomes a balanced transaction. "
            "TRNAMT is converted to minor units and posted to --offset "
            "(positive debits it). --account receives the opposite amount. "
            "FITIDs already stored are skipped, so importing a file twice does "
            "not duplicate them. .ofx and .qfx are the same SGML format."
        ),
    )
    ofx_parser.add_argument("ofx_path", help="OFX 1.x or QFX statement file")
    ofx_parser.add_argument(
        "--offset",
        required=True,
        help="statement account; TRNAMT is posted here in minor units (positive debits it)",
    )
    ofx_parser.add_argument(
        "--account",
        required=True,
        dest="balancing_account",
        help="balancing account; posted for the opposite of TRNAMT",
    )

    report_parser = sub.add_parser("report", help="print a report", parents=[common])
    report_sub = report_parser.add_subparsers(dest="report_name", required=True)
    report_sub.add_parser("trial-balance", help="debits and credits by account", parents=[common])
    report_sub.add_parser(
        "balance-sheet",
        help="assets, liabilities, and equity including current earnings",
        parents=[common],
    )
    income_parser = report_sub.add_parser(
        "income",
        help="income and expenses for an inclusive date range",
        parents=[common],
    )
    income_parser.add_argument("--from", dest="date_from", required=True, help="first date, inclusive")
    income_parser.add_argument("--to", dest="date_to", required=True, help="last date, inclusive")
    return parser


def _account_type(value: str) -> str:
    try:
        return normalize_type(value)
    except LedgerError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


__all__ = ["console_main", "main"]
