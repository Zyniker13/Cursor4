"""CSV import.

Each data row is one leg of a new transaction. The other leg is the offset
account (often a bank asset), posted for the opposite amount, so the
transaction balances. Amounts in the file are signed decimals in major units.
Positive means debit on the named account, matching the rest of the ledger.

Running the same file again posts the rows again. v1 does not store an import
id or file hash, so import is not idempotent.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ledger.accounts import Account, list_accounts, validate_name
from ledger.db import require_book, transaction
from ledger.errors import LedgerError
from ledger.money import parse_major
from ledger.posting import post_transaction

_REQUIRED_COLUMNS = ("date", "description", "amount", "account")


@dataclass(frozen=True)
class _Leg:
    line_no: int
    when: date
    description: str
    account: str
    source_account: str
    amount_minor: int


def import_csv(
    connection: sqlite3.Connection,
    csv_path: str | Path,
    offset_account: str,
    map_path: str | Path | None = None,
) -> int:
    """Import CSV rows as balanced two-posting transactions.

    Returns the number of transactions written. A failure leaves the database
    unchanged. Importing a file twice writes the transactions twice.
    """
    require_book(connection)
    mapping = load_account_map(map_path) if map_path is not None else {}
    legs = _read_legs(Path(csv_path), mapping)
    offset_name = validate_name(offset_account)
    accounts = {account.name: account for account in list_accounts(connection)}
    offset = accounts.get(offset_name)
    if offset is None:
        raise LedgerError(f"unknown offset account {offset_name!r}")
    for leg in legs:
        _check_leg(leg, accounts, offset)
    if not legs:
        return 0
    with transaction(connection):
        for leg in legs:
            post_transaction(
                connection,
                leg.when,
                leg.description,
                [(leg.account, leg.amount_minor), (offset.name, -leg.amount_minor)],
                commit=False,
            )
    return len(legs)


def load_account_map(path: str | Path) -> dict[str, str]:
    """Load a JSON object mapping source account names to ledger account names."""
    location = Path(path)
    if not location.is_file():
        raise LedgerError(f"map file not found: {location}")
    try:
        payload = json.loads(location.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise LedgerError(f"map file is not UTF-8: {location}") from exc
    except json.JSONDecodeError as exc:
        raise LedgerError(f"map file is not valid JSON: {location} ({exc.msg})") from exc
    if not isinstance(payload, dict):
        raise LedgerError(
            "map file must be a JSON object of source names to ledger account names"
        )
    mapping: dict[str, str] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise LedgerError("map file keys and values must be strings")
        source = key.strip()
        target = value.strip()
        if not source or not target:
            raise LedgerError("map file keys and values must be non-empty strings")
        mapping[source] = target
    return mapping


def _check_leg(leg: _Leg, accounts: dict[str, Account], offset: Account) -> None:
    if leg.account == offset.name:
        raise LedgerError(
            f"row {leg.line_no}: account {leg.account!r} is the same as the offset account"
        )
    account = accounts.get(leg.account)
    if account is None:
        hint = ""
        if leg.account != leg.source_account:
            hint = f" (mapped from {leg.source_account!r})"
        raise LedgerError(f"row {leg.line_no}: unknown account {leg.account!r}{hint}")
    if account.currency != offset.currency:
        raise LedgerError(
            f"row {leg.line_no}: account {account.name!r} is {account.currency} "
            f"but offset {offset.name!r} is {offset.currency}"
        )


def _read_legs(path: Path, mapping: dict[str, str]) -> list[_Leg]:
    if not path.is_file():
        raise LedgerError(f"CSV file not found: {path}")
    try:
        handle = path.open(encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise LedgerError(f"cannot read CSV file {path}: {exc}") from exc
    with handle:
        reader = csv.reader(handle)
        try:
            header_row = next(reader)
        except StopIteration:
            raise LedgerError("CSV file is empty") from None
        except UnicodeDecodeError as exc:
            raise LedgerError(f"CSV file is not UTF-8: {path}") from exc
        indexes = _header_indexes(header_row)
        legs: list[_Leg] = []
        try:
            for line_no, raw in enumerate(reader, start=2):
                if not any(cell.strip() for cell in raw):
                    continue
                if len(raw) != len(header_row):
                    raise LedgerError(
                        f"row {line_no}: expected {len(header_row)} columns, found {len(raw)}"
                    )
                legs.append(_parse_row(line_no, raw, indexes, mapping))
        except UnicodeDecodeError as exc:
            raise LedgerError(f"CSV file is not UTF-8: {path}") from exc
    return legs


def _header_indexes(header_row: list[str]) -> dict[str, int]:
    header = [cell.strip().lower() for cell in header_row]
    if any(name == "" for name in header):
        raise LedgerError("CSV header has an empty column name")
    if len(header) != len(set(header)):
        raise LedgerError("CSV header has duplicate column names")
    missing = [name for name in _REQUIRED_COLUMNS if name not in header]
    if missing:
        raise LedgerError("CSV is missing columns: " + ", ".join(missing))
    return {name: header.index(name) for name in _REQUIRED_COLUMNS}


def _parse_row(
    line_no: int,
    raw: list[str],
    indexes: dict[str, int],
    mapping: dict[str, str],
) -> _Leg:
    try:
        when = _parse_iso_date(raw[indexes["date"]])
    except LedgerError as exc:
        raise LedgerError(f"row {line_no}: {exc}") from exc
    description = raw[indexes["description"]].strip()
    if not description:
        raise LedgerError(f"row {line_no}: description is empty")
    try:
        amount = parse_major(raw[indexes["amount"]])
    except LedgerError as exc:
        raise LedgerError(f"row {line_no}: {exc}") from exc
    if amount == 0:
        raise LedgerError(f"row {line_no}: amount is zero")
    source = raw[indexes["account"]].strip()
    if not source:
        raise LedgerError(f"row {line_no}: account is empty")
    try:
        ledger_name = validate_name(mapping.get(source, source))
    except LedgerError as exc:
        raise LedgerError(f"row {line_no}: {exc}") from exc
    return _Leg(line_no, when, description, ledger_name, source, amount)


def _parse_iso_date(value: str) -> date:
    text = value.strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise LedgerError(f"invalid date {value!r}; use YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise LedgerError(f"invalid date {value!r}; use YYYY-MM-DD")
    return parsed
