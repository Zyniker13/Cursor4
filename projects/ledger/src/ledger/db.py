"""SQLite connection, schema, and transactions.

Amounts in ``postings.amount`` are signed integers in minor units (cents).
Positive means debit. Every transaction's postings sum to zero.
``ofx_imports`` records FITIDs that statement import has already stored.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ledger.errors import LedgerError
from ledger.money import normalize_currency

SCHEMA_VERSION = "1"

# FITIDs from OFX/QFX import. Schema version stays 1 so books opened before
# this table existed still open; import creates the table when it is missing.
_OFX_IMPORTS_COLUMNS = """
    fitid TEXT PRIMARY KEY CHECK (length(fitid) > 0),
    transaction_id INTEGER NOT NULL REFERENCES transactions (id)
"""

_SCHEMA = (
    """
    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        type TEXT NOT NULL CHECK (
            type IN ('asset', 'liability', 'equity', 'income', 'expense')
        ),
        currency TEXT NOT NULL CHECK (currency GLOB '[A-Z][A-Z][A-Z]')
    )
    """,
    """
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY,
        date TEXT NOT NULL CHECK (
            date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        description TEXT NOT NULL CHECK (length(description) > 0)
    )
    """,
    """
    CREATE TABLE postings (
        id INTEGER PRIMARY KEY,
        transaction_id INTEGER NOT NULL REFERENCES transactions (id),
        account_id INTEGER NOT NULL REFERENCES accounts (id),
        amount INTEGER NOT NULL CHECK (amount != 0)
    )
    """,
    "CREATE INDEX idx_postings_transaction ON postings (transaction_id)",
    "CREATE INDEX idx_postings_account ON postings (account_id)",
    "CREATE INDEX idx_transactions_date ON transactions (date)",
    f"CREATE TABLE ofx_imports ({_OFX_IMPORTS_COLUMNS})",
)


def open_book(path: str | Path) -> sqlite3.Connection:
    """Open an existing ledger, or raise :class:`ledger.errors.LedgerError`."""
    location = Path(path)
    if not location.exists():
        raise LedgerError(
            f"database {location} does not exist; run `python -m ledger init {location}`"
        )
    if location.is_dir():
        raise LedgerError(f"database {location} is a directory")
    try:
        connection = connect(location)
    except sqlite3.OperationalError as exc:
        raise LedgerError(f"cannot open database {location}: {exc}") from exc
    try:
        require_book(connection)
    except Exception:
        connection.close()
        raise
    return connection


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a ledger database in autocommit mode with foreign keys on.

    Callers that change data use :func:`transaction`. Autocommit mode keeps
    ``BEGIN`` under our control so a rejected post can roll back cleanly.
    """
    connection = sqlite3.connect(Path(path), isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def init_db(path: str | Path, currency: str = "USD") -> str:
    """Create a new empty book and return its currency code.

    Refuses to modify a database that is already initialized or that already
    contains other tables.
    """
    location = Path(path)
    code = normalize_currency(currency)
    if location.parent and not location.parent.exists():
        location.parent.mkdir(parents=True, exist_ok=True)
    try:
        connection = connect(location)
    except sqlite3.OperationalError as exc:
        raise LedgerError(f"cannot open database {location}: {exc}") from exc
    try:
        tables = _user_tables(connection)
        if "meta" in tables:
            raise LedgerError(f"{location} is already a ledger book")
        if tables:
            raise LedgerError(f"{location} already exists and is not an empty database")
        with transaction(connection):
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            connection.execute(
                "INSERT INTO meta (key, value) VALUES ('currency', ?)",
                (code,),
            )
    finally:
        connection.close()
    return code


def require_book(connection: sqlite3.Connection) -> None:
    """Raise if ``connection`` is not an initialized ledger of this version."""
    try:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
    except sqlite3.OperationalError as exc:
        raise LedgerError(
            "database is not a ledger book; run `python -m ledger init`"
        ) from exc
    if row is None:
        raise LedgerError("database is not a ledger book; run `python -m ledger init`")
    if row["value"] != SCHEMA_VERSION:
        raise LedgerError(
            f"unsupported ledger schema version {row['value']}; "
            f"this tool supports version {SCHEMA_VERSION}"
        )


def ensure_ofx_imports(connection: sqlite3.Connection) -> None:
    """Create ``ofx_imports`` when a version-1 book does not have it yet."""
    require_book(connection)
    connection.execute(f"CREATE TABLE IF NOT EXISTS ofx_imports ({_OFX_IMPORTS_COLUMNS})")


def book_currency(connection: sqlite3.Connection) -> str:
    """Return the currency stored when the book was created."""
    require_book(connection)
    row = connection.execute(
        "SELECT value FROM meta WHERE key = 'currency'"
    ).fetchone()
    if row is None:
        raise LedgerError("ledger book is missing its currency")
    return str(row["value"])


@contextmanager
def transaction(connection: sqlite3.Connection):
    """Commit the block, or roll it back if the block raises."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        try:
            connection.rollback()
        except sqlite3.Error:
            pass
        raise


def _user_tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        """
        SELECT name FROM sqlite_master
        WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
        """
    ).fetchall()
    return {str(row["name"]) for row in rows}
