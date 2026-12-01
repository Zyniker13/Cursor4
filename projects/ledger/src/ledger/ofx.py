"""OFX 1.x and QFX statement import.

OFX 1.x is SGML. Data tags such as ``<TRNAMT>-12.50`` are often left
unclosed; aggregates such as ``<STMTTRN>`` are closed. A ``.qfx`` file is
the same payload with a different extension and is read by this parser.
Nothing is fetched over the network, and amounts are not converted between
currencies.

Each ``STMTTRN`` or ``CCSTMTTRN`` becomes one balanced transaction. ``TRNAMT``
is converted from major units to integer minor units and posted to the offset
account. Positive debits that account. The balancing account receives the
opposite amount, so the postings sum to 0. ``TRNTYPE`` is not used.

``DTPOSTED`` is the transaction date. ``NAME``, or ``MEMO`` when ``NAME`` is
blank, is the description. ``FITID`` is stored in ``ofx_imports``. A later
import skips a FITID that is already stored, so the same file does not post
twice. CSV import does not work this way.
"""

from __future__ import annotations

import html
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ledger.accounts import get_account, validate_name
from ledger.db import ensure_ofx_imports, require_book, transaction
from ledger.errors import LedgerError
from ledger.money import ensure_sql_int, normalize_currency, parse_major
from ledger.posting import post_transaction

# Containers in an OFX 1.x bank or credit-card statement. Anything in this
# set is parsed as an aggregate even when it is empty.
_AGGREGATES = frozenset(
    {
        "OFX",
        "SIGNONMSGSRQV1",
        "SIGNONMSGSRSV1",
        "SONRQ",
        "SONRS",
        "STATUS",
        "FI",
        "BANKMSGSRQV1",
        "BANKMSGSRSV1",
        "CREDITCARDMSGSRQV1",
        "CREDITCARDMSGSRSV1",
        "STMTTRNRQ",
        "STMTTRNRS",
        "CCSTMTTRNRQ",
        "CCSTMTTRNRS",
        "STMTRQ",
        "STMTRS",
        "CCSTMTRQ",
        "CCSTMTRS",
        "BANKACCTFROM",
        "CCACCTFROM",
        "BANKACCTTO",
        "CCACCTTO",
        "INCTRAN",
        "BANKTRANLIST",
        "STMTTRN",
        "CCSTMTTRN",
        "LEDGERBAL",
        "AVAILBAL",
        "BALLIST",
    }
)

# Leaf fields. An empty one stays a leaf so the next tag is not swallowed.
_DATA_TAGS = frozenset(
    {
        "TRNTYPE",
        "DTPOSTED",
        "DTUSER",
        "DTAVAIL",
        "DTSTART",
        "DTEND",
        "DTASOF",
        "DTSERVER",
        "DTCLIENT",
        "TRNAMT",
        "FITID",
        "CORRECTFITID",
        "CORRECTACTION",
        "NAME",
        "PAYEE",
        "MEMO",
        "CHECKNUM",
        "CHKNUM",
        "REFNUM",
        "SIC",
        "PAYEEID",
        "SRVRTID",
        "CURDEF",
        "CURRENCY",
        "ORIGCURRENCY",
        "BANKID",
        "ACCTID",
        "ACCTTYPE",
        "BRANCHID",
        "ACCTKEY",
        "BALAMT",
        "CODE",
        "SEVERITY",
        "MESSAGE",
        "LANGUAGE",
        "ORG",
        "FID",
        "USERID",
        "USERPASS",
        "APPID",
        "APPVER",
        "TRNUID",
        "CLTCOOKIE",
        "SESSCOOKIE",
    }
)

_TXN_TAGS = frozenset({"STMTTRN", "CCSTMTTRN"})
_TAG = re.compile(r"<\s*(/)?\s*([A-Za-z][A-Za-z0-9.]*)\s*>")
_DTPOSTED = re.compile(
    r"^(\d{4})(\d{2})(\d{2})"
    r"(?:(\d{2})(\d{2})(\d{2})(?:\.\d+)?)?"
    r"(?:\[([-+]?\d+(?:\.\d+)?):([^\]]+)\])?$"
)
_FITID_CHUNK = 400


@dataclass(frozen=True)
class OfxImportResult:
    """Transactions written, and FITIDs skipped because they were already stored."""

    imported: int
    skipped: int


@dataclass
class _Token:
    kind: str
    name: str = ""
    text: str = ""


@dataclass
class _Element:
    name: str
    value: str | None = None
    children: list[_Element] = field(default_factory=list)


@dataclass(frozen=True)
class _OfxTxn:
    index: int
    fitid: str
    when: date
    description: str
    amount_minor: int
    currency: str | None


def import_ofx(
    connection: sqlite3.Connection,
    ofx_path: str | Path,
    offset_account: str,
    balancing_account: str,
) -> OfxImportResult:
    """Import ``STMTTRN`` and ``CCSTMTTRN`` rows as balanced transactions.

    ``offset_account`` receives ``TRNAMT`` in minor units (positive debits it).
    ``balancing_account`` receives the opposite amount. FITIDs already stored
    on this book are skipped. A failure before the commit writes nothing.
    """
    require_book(connection)
    transactions = _parse_statement(_read_statement(Path(ofx_path)))
    _reject_duplicate_fitids(transactions)
    offset_name = validate_name(offset_account)
    balancing_name = validate_name(balancing_account)
    if offset_name == balancing_name:
        raise LedgerError(f"account {balancing_name!r} is the same as the offset account")
    offset = get_account(connection, offset_name)
    if offset is None:
        raise LedgerError(f"unknown offset account {offset_name!r}")
    balancing = get_account(connection, balancing_name)
    if balancing is None:
        raise LedgerError(f"unknown account {balancing_name!r}")
    if balancing.currency != offset.currency:
        raise LedgerError(
            f"account {balancing.name!r} is {balancing.currency} "
            f"but offset {offset.name!r} is {offset.currency}"
        )
    for txn in transactions:
        if txn.currency is not None and txn.currency != offset.currency:
            raise LedgerError(
                f"transaction {txn.index} ({txn.fitid}): OFX currency {txn.currency} "
                f"does not match offset account {offset.name!r} ({offset.currency})"
            )

    existing = _existing_fitids(connection, [txn.fitid for txn in transactions])
    new = [txn for txn in transactions if txn.fitid not in existing]
    skipped = len(transactions) - len(new)
    if not new:
        return OfxImportResult(0, skipped)

    with transaction(connection):
        ensure_ofx_imports(connection)
        for txn in new:
            _post_one(connection, offset.name, balancing.name, txn)
    return OfxImportResult(len(new), skipped)


def _post_one(
    connection: sqlite3.Connection,
    offset_name: str,
    balancing_name: str,
    txn: _OfxTxn,
) -> None:
    postings = [
        (offset_name, txn.amount_minor),
        (balancing_name, -txn.amount_minor),
    ]
    total = sum(amount for _, amount in postings)
    if total != 0:
        raise LedgerError(
            f"transaction {txn.index} ({txn.fitid}): "
            f"unbalanced transaction: postings sum to {total} minor units, not 0"
        )
    transaction_id = post_transaction(
        connection,
        txn.when,
        txn.description,
        postings,
        commit=False,
    )
    try:
        connection.execute(
            "INSERT INTO ofx_imports (fitid, transaction_id) VALUES (?, ?)",
            (txn.fitid, transaction_id),
        )
    except sqlite3.IntegrityError as exc:
        raise LedgerError(
            f"transaction {txn.index} ({txn.fitid}): FITID was already imported"
        ) from exc


def _existing_fitids(connection: sqlite3.Connection, fitids: list[str]) -> set[str]:
    if not fitids:
        return set()
    row = connection.execute(
        """
        SELECT 1 FROM sqlite_master
        WHERE type = 'table' AND name = 'ofx_imports'
        """
    ).fetchone()
    if row is None:
        return set()
    found: set[str] = set()
    for start in range(0, len(fitids), _FITID_CHUNK):
        chunk = fitids[start : start + _FITID_CHUNK]
        placeholders = ", ".join("?" for _ in chunk)
        rows = connection.execute(
            f"SELECT fitid FROM ofx_imports WHERE fitid IN ({placeholders})",
            chunk,
        ).fetchall()
        found.update(str(item["fitid"]) for item in rows)
    return found


def _reject_duplicate_fitids(transactions: list[_OfxTxn]) -> None:
    first: dict[str, int] = {}
    for txn in transactions:
        previous = first.get(txn.fitid)
        if previous is not None:
            raise LedgerError(
                f"transaction {txn.index}: duplicate FITID {txn.fitid!r} "
                f"(also used by transaction {previous})"
            )
        first[txn.fitid] = txn.index


def _read_statement(path: Path) -> str:
    if not path.is_file():
        raise LedgerError(f"OFX file not found: {path}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise LedgerError(f"cannot read OFX file {path}: {exc}") from exc
    return _decode_statement(raw, path)


def _decode_statement(raw: bytes, path: Path) -> str:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise LedgerError(f"OFX file is not valid UTF-16: {path}") from exc
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _parse_statement(text: str) -> list[_OfxTxn]:
    root = _parse_tree(text)
    if len(root.children) != 1 or root.children[0].name != "OFX":
        raise LedgerError("file is not an OFX 1.x statement")
    return _collect_transactions(root.children[0])


def _collect_transactions(element: _Element) -> list[_OfxTxn]:
    found: list[_OfxTxn] = []

    def walk(node: _Element, currency: str | None) -> None:
        current = currency
        for child in node.children:
            if child.name == "CURDEF" and child.value:
                current = child.value
                continue
            if child.name in _TXN_TAGS:
                found.append(_parse_transaction(child, len(found) + 1, current))
                continue
            if child.value is None:
                walk(child, current)

    walk(element, None)
    return found


def _parse_transaction(element: _Element, index: int, currency: str | None) -> _OfxTxn:
    fields: dict[str, str] = {}
    for child in element.children:
        if child.value is None:
            continue
        if child.name in fields:
            raise LedgerError(f"transaction {index}: duplicate {child.name}")
        fields[child.name] = child.value
    label = f"transaction {index}"
    fitid = fields.get("FITID", "").strip()
    if not fitid:
        raise LedgerError(f"{label}: missing FITID")
    if any(character in fitid for character in "\n\r\t"):
        raise LedgerError(f"{label}: FITID cannot contain newlines or tabs")
    label = f"transaction {index} ({fitid})"
    posted = fields.get("DTPOSTED", "").strip()
    if not posted:
        raise LedgerError(f"{label}: missing DTPOSTED")
    try:
        when = _parse_dtposted(posted)
    except LedgerError as exc:
        raise LedgerError(f"{label}: {exc}") from exc
    raw_amount = fields.get("TRNAMT", "").strip()
    if raw_amount == "":
        raise LedgerError(f"{label}: missing TRNAMT")
    try:
        minor = parse_major(raw_amount)
    except LedgerError as exc:
        raise LedgerError(f"{label}: {exc}") from exc
    if minor == 0:
        raise LedgerError(f"{label}: amount is zero")
    try:
        ensure_sql_int(minor, "TRNAMT")
        ensure_sql_int(-minor, "TRNAMT")
    except LedgerError as exc:
        raise LedgerError(f"{label}: {exc}") from exc
    description = fields.get("NAME", "").strip() or fields.get("MEMO", "").strip()
    if not description:
        raise LedgerError(f"{label}: missing NAME or MEMO")
    code: str | None = None
    if currency and currency.strip():
        try:
            code = normalize_currency(currency)
        except LedgerError as exc:
            raise LedgerError(f"{label}: {exc}") from exc
    return _OfxTxn(index, fitid, when, description, minor, code)


def _parse_dtposted(value: str) -> date:
    """Return the calendar date in ``DTPOSTED``.

    The time and the ``[offset:tz]`` suffix are accepted and not applied.
    ``20260102120000.000[-5:EST]`` is 2026-01-02.
    """
    text = value.strip()
    match = _DTPOSTED.fullmatch(text)
    if match is None:
        raise LedgerError(f"invalid DTPOSTED {value!r}; use YYYYMMDD or YYYYMMDDHHMMSS")
    year, month, day = (int(match.group(part)) for part in range(1, 4))
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise LedgerError(f"invalid DTPOSTED {value!r}") from exc


def _parse_tree(text: str) -> _Element:
    tokens = _tokenize(text)
    root = _Element("ROOT")
    stack = [root]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.kind == "text":
            raise LedgerError("unexpected text in OFX statement")
        if token.kind == "close":
            if len(stack) == 1 or stack[-1].name != token.name:
                raise LedgerError(f"unexpected closing tag {token.name}")
            stack.pop()
            index += 1
            continue
        name = token.name
        index += 1
        if _opens_aggregate(name, tokens, index):
            if index < len(tokens) and tokens[index].kind == "close" and tokens[index].name == name:
                stack[-1].children.append(_Element(name))
                index += 1
                continue
            element = _Element(name)
            stack[-1].children.append(element)
            stack.append(element)
            continue
        value = ""
        if index < len(tokens) and tokens[index].kind == "text":
            value = tokens[index].text
            index += 1
        # A data tag's end tag is optional. A parent's end tag stays on the stack.
        if index < len(tokens) and tokens[index].kind == "close" and tokens[index].name == name:
            index += 1
        stack[-1].children.append(_Element(name, value))
    if len(stack) != 1:
        unclosed = ", ".join(element.name for element in stack[1:])
        raise LedgerError(f"unclosed OFX tag: {unclosed}")
    return root


def _opens_aggregate(name: str, tokens: list[_Token], index: int) -> bool:
    if name in _DATA_TAGS:
        return False
    if name in _AGGREGATES:
        return True
    if index >= len(tokens):
        return True
    nxt = tokens[index]
    return nxt.kind == "open"


def _tokenize(text: str) -> list[_Token]:
    start = re.search(r"<\s*OFX\s*>", text, flags=re.IGNORECASE)
    if start is None:
        raise LedgerError("file is not an OFX 1.x statement")
    body = text[start.start() :]
    tokens: list[_Token] = []
    index = 0
    length = len(body)
    while index < length:
        if body[index] != "<":
            end = body.find("<", index)
            if end < 0:
                end = length
            chunk = body[index:end]
            if chunk.strip():
                tokens.append(_Token("text", text=html.unescape(chunk).strip()))
            index = end
            continue
        if body.startswith("<?", index) or body.startswith("<!", index):
            end = body.find(">", index)
            if end < 0:
                raise LedgerError("unclosed OFX markup")
            index = end + 1
            continue
        tag = _TAG.match(body, index)
        if tag is None:
            excerpt = body[index : index + 24].splitlines()[0]
            raise LedgerError(f"unrecognized OFX tag near {excerpt!r}")
        slash, name = tag.group(1), tag.group(2).upper()
        tokens.append(_Token("close" if slash else "open", name=name))
        index = tag.end()
    return tokens


__all__ = ["OfxImportResult", "import_ofx"]
