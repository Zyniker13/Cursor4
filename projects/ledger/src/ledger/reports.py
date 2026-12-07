"""Trial balance, balance sheet, and income statement.

Stored amounts are debit-positive. Because every transaction sums to zero,
the trial balance debits equal the credits, and for each currency:

    assets = liabilities + equity accounts + current earnings

Current earnings are the net of income and expense. v1 does not close those
accounts into equity, so the balance sheet includes them explicitly. Earnings
on the balance sheet are cumulative. The income statement is the only report
limited to a date range. A range keeps whole transactions, since a transaction
has one date, so the books inside that range still balance.

Transactions cannot mix currencies, so each currency is its own closed set of
postings and is reported separately. No conversion is performed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from ledger.accounts import ACCOUNT_TYPES, normal_amount
from ledger.db import book_currency, require_book
from ledger.errors import LedgerError
from ledger.money import format_major


@dataclass(frozen=True)
class TrialBalanceLine:
    name: str
    account_type: str
    debit_minor: int
    credit_minor: int


@dataclass(frozen=True)
class TrialBalance:
    currency: str
    lines: tuple[TrialBalanceLine, ...]
    total_debit_minor: int
    total_credit_minor: int


@dataclass(frozen=True)
class StatementLine:
    name: str
    amount_minor: int


@dataclass(frozen=True)
class BalanceSheet:
    """Point-in-time statement for one currency.

    ``equity`` lists equity accounts only. ``total_equity_minor`` adds
    ``current_earnings_minor`` to those accounts.
    """

    currency: str
    assets: tuple[StatementLine, ...]
    liabilities: tuple[StatementLine, ...]
    equity: tuple[StatementLine, ...]
    current_earnings_minor: int
    total_assets_minor: int
    total_liabilities_minor: int
    total_equity_minor: int


@dataclass(frozen=True)
class IncomeStatement:
    currency: str
    date_from: date
    date_to: date
    income: tuple[StatementLine, ...]
    expenses: tuple[StatementLine, ...]
    total_income_minor: int
    total_expenses_minor: int
    net_income_minor: int


@dataclass
class _Total:
    name: str
    account_type: str
    currency: str
    signed_minor: int = 0


def trial_balance(connection: sqlite3.Connection) -> tuple[TrialBalance, ...]:
    """Return one trial balance per currency, sorted by currency code."""
    sections: list[TrialBalance] = []
    for currency, accounts in _grouped_balances(connection).items():
        lines: list[TrialBalanceLine] = []
        total_debit = 0
        total_credit = 0
        for account in accounts:
            signed = account.signed_minor
            if signed > 0:
                debit, credit = signed, 0
            elif signed < 0:
                debit, credit = 0, -signed
            else:
                debit, credit = 0, 0
            total_debit += debit
            total_credit += credit
            lines.append(TrialBalanceLine(account.name, account.account_type, debit, credit))
        if total_debit != total_credit:
            raise LedgerError(
                f"trial balance for {currency} does not balance "
                f"({total_debit} debits != {total_credit} credits); the database may be corrupt"
            )
        sections.append(
            TrialBalance(currency, tuple(lines), total_debit, total_credit)
        )
    return tuple(sections)


def balance_sheet(connection: sqlite3.Connection) -> tuple[BalanceSheet, ...]:
    """Return one balance sheet per currency, including current earnings."""
    sections: list[BalanceSheet] = []
    for currency, accounts in _grouped_balances(connection).items():
        asset_lines: list[StatementLine] = []
        liability_lines: list[StatementLine] = []
        equity_lines: list[StatementLine] = []
        total_assets = 0
        total_liabilities = 0
        equity_accounts = 0
        earnings = 0
        for account in accounts:
            presented = normal_amount(account.account_type, account.signed_minor)
            if account.account_type == "asset":
                total_assets += presented
                if presented != 0:
                    asset_lines.append(StatementLine(account.name, presented))
            elif account.account_type == "liability":
                total_liabilities += presented
                if presented != 0:
                    liability_lines.append(StatementLine(account.name, presented))
            elif account.account_type == "equity":
                equity_accounts += presented
                if presented != 0:
                    equity_lines.append(StatementLine(account.name, presented))
            elif account.account_type == "income":
                earnings += presented
            elif account.account_type == "expense":
                earnings -= presented
            else:
                raise LedgerError(f"unknown account type {account.account_type!r}")
        total_equity = equity_accounts + earnings
        if total_assets != total_liabilities + total_equity:
            raise LedgerError(
                f"balance sheet equation does not hold for {currency}: "
                f"assets {total_assets} != liabilities {total_liabilities} + equity {total_equity}"
            )
        sections.append(
            BalanceSheet(
                currency,
                tuple(asset_lines),
                tuple(liability_lines),
                tuple(equity_lines),
                earnings,
                total_assets,
                total_liabilities,
                total_equity,
            )
        )
    return tuple(sections)


def income_statement(
    connection: sqlite3.Connection,
    date_from: date,
    date_to: date,
) -> tuple[IncomeStatement, ...]:
    """Return income and expense for an inclusive date range, per currency."""
    start = _require_date(date_from, "from")
    end = _require_date(date_to, "to")
    if start > end:
        raise LedgerError("from date is after to date")
    sections: list[IncomeStatement] = []
    grouped = _grouped_balances(connection, date_from=start, date_to=end)
    for currency, accounts in grouped.items():
        income_lines: list[StatementLine] = []
        expense_lines: list[StatementLine] = []
        total_income = 0
        total_expenses = 0
        for account in accounts:
            if account.account_type not in {"income", "expense"}:
                continue
            presented = normal_amount(account.account_type, account.signed_minor)
            if presented == 0:
                continue
            if account.account_type == "income":
                total_income += presented
                income_lines.append(StatementLine(account.name, presented))
            else:
                total_expenses += presented
                expense_lines.append(StatementLine(account.name, presented))
        sections.append(
            IncomeStatement(
                currency,
                start,
                end,
                tuple(income_lines),
                tuple(expense_lines),
                total_income,
                total_expenses,
                total_income - total_expenses,
            )
        )
    return tuple(sections)


def format_trial_balance(report: TrialBalance) -> str:
    """Render one trial balance in major units."""
    rows = [["Account", "Type", "Debit", "Credit"]]
    for line in report.lines:
        rows.append(
            [
                line.name,
                line.account_type,
                format_major(line.debit_minor) if line.debit_minor else "",
                format_major(line.credit_minor) if line.credit_minor else "",
            ]
        )
    rows.append(
        [
            "Total",
            "",
            format_major(report.total_debit_minor),
            format_major(report.total_credit_minor),
        ]
    )
    table = _render_table(rows, ["<", "<", ">", ">"], separator_before={len(rows) - 1})
    return f"Trial balance ({report.currency})\n\n{table}"


def format_balance_sheet(report: BalanceSheet) -> str:
    """Render one balance sheet in major units."""
    items: list[tuple[str, object]] = [("text", f"Balance sheet ({report.currency})"), ("blank", None)]
    _append_section(items, "Assets", report.assets, "Total assets", report.total_assets_minor)
    items.append(("blank", None))
    _append_section(
        items,
        "Liabilities",
        report.liabilities,
        "Total liabilities",
        report.total_liabilities_minor,
    )
    items.append(("blank", None))
    equity_lines = list(report.equity) + [
        StatementLine("Current earnings", report.current_earnings_minor)
    ]
    _append_section(
        items,
        "Equity",
        equity_lines,
        "Total equity",
        report.total_equity_minor,
        empty_label=None,
    )
    items.append(("blank", None))
    items.append(("text", "Assets = Liabilities + Equity"))
    items.append(
        (
            "text",
            f"{format_major(report.total_assets_minor)} = "
            f"{format_major(report.total_liabilities_minor)} + "
            f"{format_major(report.total_equity_minor)}",
        )
    )
    items.append(("text", "Total equity includes current earnings."))
    return _render_items(items)


def format_income_statement(report: IncomeStatement) -> str:
    """Render one income statement in major units."""
    items: list[tuple[str, object]] = [
        ("text", f"Income statement ({report.currency})"),
        ("text", f"{report.date_from.isoformat()} to {report.date_to.isoformat()}"),
        ("blank", None),
    ]
    _append_section(items, "Income", report.income, "Total income", report.total_income_minor)
    items.append(("blank", None))
    _append_section(
        items, "Expenses", report.expenses, "Total expenses", report.total_expenses_minor
    )
    items.append(("blank", None))
    items.append(("pair", "Net income", report.net_income_minor))
    return _render_items(items)


def _grouped_balances(
    connection: sqlite3.Connection,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, list[_Total]]:
    require_book(connection)
    rows = connection.execute(
        """
        SELECT
            a.name AS name,
            a.type AS type,
            a.currency AS currency,
            t.date AS txn_date,
            p.amount AS amount
        FROM accounts AS a
        LEFT JOIN postings AS p ON p.account_id = a.id
        LEFT JOIN transactions AS t ON t.id = p.transaction_id
        """
    ).fetchall()
    totals: dict[str, _Total] = {}
    for row in rows:
        name = str(row["name"])
        account = totals.get(name)
        if account is None:
            account = _Total(name, str(row["type"]), str(row["currency"]))
            totals[name] = account
        if row["amount"] is None:
            continue
        posted = date.fromisoformat(str(row["txn_date"]))
        if date_from is not None and posted < date_from:
            continue
        if date_to is not None and posted > date_to:
            continue
        account.signed_minor += int(row["amount"])
    rank = {account_type: index for index, account_type in enumerate(ACCOUNT_TYPES)}
    ordered = sorted(totals.values(), key=lambda item: (rank[item.account_type], item.name))
    grouped: dict[str, list[_Total]] = {}
    for account in ordered:
        grouped.setdefault(account.currency, []).append(account)
    if not grouped:
        grouped[book_currency(connection)] = []
    return {currency: grouped[currency] for currency in sorted(grouped)}


def _require_date(value: object, label: str) -> date:
    if type(value) is not date:
        raise LedgerError(f"{label} date must be a datetime.date")
    return value


def _append_section(
    items: list[tuple[str, object]],
    title: str,
    lines: list[StatementLine] | tuple[StatementLine, ...],
    total_label: str,
    total: int,
    *,
    empty_label: str | None = "(none)",
) -> None:
    items.append(("text", title))
    if lines:
        for line in lines:
            items.append(("pair", f"  {line.name}", line.amount_minor))
    elif empty_label is not None:
        items.append(("pair", f"  {empty_label}", 0))
    items.append(("pair", total_label, total))


def _render_items(items: list[tuple[str, object]]) -> str:
    pairs = [item for item in items if item[0] == "pair"]
    label_width = max((len(str(item[1])) for item in pairs), default=0)
    amount_width = max((len(format_major(int(item[2]))) for item in pairs), default=0)
    lines: list[str] = []
    for kind, first, *rest in items:
        if kind == "blank":
            lines.append("")
        elif kind == "text":
            lines.append(str(first))
        else:
            amount = format_major(int(rest[0]))
            lines.append(f"{str(first).ljust(label_width)}  {amount.rjust(amount_width)}")
    return "\n".join(lines) + "\n"


def _render_table(
    rows: list[list[str]],
    aligns: list[str],
    *,
    separator_before: set[int] | None = None,
) -> str:
    widths = [0 for _ in rows[0]]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines: list[str] = []
    for index, row in enumerate(rows):
        if separator_before and index in separator_before:
            lines.append("  ".join("-" * width for width in widths))
        parts = [
            cell.rjust(widths[column]) if aligns[column] == ">" else cell.ljust(widths[column])
            for column, cell in enumerate(row)
        ]
        lines.append("  ".join(parts).rstrip())
    return "\n".join(lines) + "\n"
