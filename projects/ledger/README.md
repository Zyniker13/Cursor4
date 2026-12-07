# Ledger

A small double-entry book of record stored in SQLite.

This is a from-scratch ledger. It does not use a bookkeeping framework, and it is not Ledger CLI, hledger, or Beancount. Amounts are integer cents. The command line, CSV import, OFX/QFX import, and three reports below are the v1 contract.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run the tool with `python -m ledger`. The database defaults to `books.sqlite` in the current directory. Set `LEDGER_DB` or pass `--db PATH` to use another file. `init` takes the new file as its own argument.

## Amounts and signs

- Stored amounts are **integer minor units** (cents). `1250` is 12.50 in major units. Binary floating point is not used.
- **Positive means debit.** A credit is a negative amount.
- v1 always uses two decimal places, even though each account has a currency code. The code is a label. It does not change the scale, and amounts are not converted between currencies.
- A transaction needs a date, a description, and **at least two postings**. The postings must sum to **0**. Unbalanced transactions and unknown accounts are rejected and nothing is written.
- Every account in one transaction must use the same currency. Each currency is reported separately. There is no exchange gain or loss.

Account types are `asset`, `liability`, `equity`, `income`, and `expense`. Assets and expenses are debit-normal. Liabilities, equity, and income are credit-normal.

| Event | Debit | Credit |
| --- | --- | --- |
| Open a bank account | Checking | Opening Equity |
| Paycheck deposited to the bank | Checking | Salary |
| Groceries paid from the bank | Groceries | Checking |
| Rent put on a credit card | Rent | Credit Card |

v1 does not edit or delete rows. Correct a mistake with a reversing transaction.

## Worked example

```bash
mkdir -p demo && cd demo
python -m ledger init books.sqlite
python -m ledger account add --type asset Checking
python -m ledger account add --type liability "Credit Card"
python -m ledger account add --type equity "Opening Equity"
python -m ledger account add --type income Salary
python -m ledger account add --type expense Groceries
python -m ledger account add --type expense Rent

# 1500.00 opening deposit. Amounts below are cents.
python -m ledger post --date 2026-01-01 --description "Opening balance" \
  Checking 150000 "Opening Equity" -150000

# 12.50 at the market: credit the bank, debit groceries.
python -m ledger post --date 2026-01-02 --description "Market" \
  Checking -1250 Groceries 1250

# 3000.00 paycheck.
python -m ledger post --date 2026-01-15 --description "Payroll" \
  Checking 300000 Salary -300000

# 900.00 rent on the card.
python -m ledger post --date 2026-02-01 --description "February rent" \
  Rent 90000 "Credit Card" -90000

python -m ledger report trial-balance
python -m ledger report balance-sheet
python -m ledger report income --from 2026-01-01 --to 2026-12-31
```

Quote account names that contain spaces. The shell, not the ledger, splits the words.

Reports print major units. The trial balance for this book:

```
Trial balance (USD)

Account         Type         Debit   Credit
Checking        asset      4487.50
Credit Card     liability            900.00
Opening Equity  equity              1500.00
Salary          income              3000.00
Groceries       expense      12.50
Rent            expense     900.00
--------------  ---------  -------  -------
Total                      5400.00  5400.00
```

Debits equal credits: 5400.00 = 5400.00.

```
Balance sheet (USD)

Assets
  Checking          4487.50
Total assets        4487.50

Liabilities
  Credit Card        900.00
Total liabilities    900.00

Equity
  Opening Equity    1500.00
  Current earnings  2087.50
Total equity        3587.50

Assets = Liabilities + Equity
4487.50 = 900.00 + 3587.50
Total equity includes current earnings.
```

Assets equal liabilities plus equity. Equity here is the opening balance plus **current earnings**. v1 does not close income and expense into an equity account, so earnings stay visible on the balance sheet. They are cumulative: every income and expense posting in the book, not only the current year. Use the income statement for a date range.

```
Income statement (USD)
2026-01-01 to 2026-12-31

Income
  Salary        3000.00
Total income    3000.00

Expenses
  Groceries       12.50
  Rent           900.00
Total expenses   912.50

Net income      2087.50
```

Net income is 3000.00 - 912.50 = 2087.50, which is the current-earnings line on the balance sheet for this book.

## CSV import

Each row is **one leg** against a configurable offset account, usually a bank asset. The importer writes a balanced two-posting transaction: the named account receives the row amount, and the offset account receives the opposite amount. This format cannot express a three-line split. Use `post` for that.

Columns:

| Column | Meaning |
| --- | --- |
| `date` | `YYYY-MM-DD` |
| `description` | Memo stored on the transaction. Quote it if it contains a comma. |
| `amount` | Signed decimal in **major units**, up to two decimal places. Positive means debit on the named account. `-12.50` is a credit of 12.50 (1250 minor units). No currency symbol and no thousands separator. |
| `account` | Source account name. A JSON map may rewrite it. Further columns listed in the header are ignored. |

Headers are required and matched case-insensitively. A row such as `2026-01-02,Grocery store,12.50,Groceries` with `--offset Checking` posts:

| Account | Minor units | Meaning |
| --- | --- | --- |
| Groceries | 1250 | debit |
| Checking | -1250 | credit |

A paycheck row `2026-01-15,Paycheck,-2500.00,Salary` credits Salary and debits Checking.

The map file is a JSON object of source names to ledger account names. Names that are not in the map are used as written. The offset account is already a ledger name and is not rewritten.

Still in `demo/`:

```bash
cat > txns.csv << 'EOF'
date,description,amount,account
2026-03-03,Corner market,18.40,GROC
2026-03-15,March paycheck,-3000.00,SAL
EOF

cat > map.json << 'EOF'
{
  "GROC": "Groceries",
  "SAL": "Salary"
}
EOF

python -m ledger import txns.csv --offset Checking --map map.json
```

That prints `imported 2 transactions`. The grocery row debits Groceries 18.40 and credits Checking 18.40. The paycheck row credits Salary 3000.00 and debits Checking 3000.00. The trial balance is then:

```
Trial balance (USD)

Account         Type         Debit   Credit
Checking        asset      7469.10
Credit Card     liability            900.00
Opening Equity  equity              1500.00
Salary          income              6000.00
Groceries       expense      30.90
Rent            expense     900.00
--------------  ---------  -------  -------
Total                      8400.00  8400.00
```

Income for the same year is salary 6000.00, expenses 930.90, net income 5069.10. Debits still equal credits, and the balance sheet equation still holds with current earnings of 5069.10.

**Re-running an import is not idempotent.** The file is not hashed and rows have no import id. Importing the same CSV again posts the same transactions again. Do that only when you mean to duplicate them.

A bad row rejects the whole file. Nothing from that run is kept. Zero amounts, more than two decimal places, unknown accounts, and a currency that does not match the offset account are all rejected.

## OFX and QFX import

`import-ofx` reads an OFX 1.x bank or credit-card statement. The body is SGML: a data tag such as `<TRNAMT>-18.40` is often left unclosed, and an aggregate such as `<STMTTRN>` is closed. A header may sit in front of `<OFX>`. A `.qfx` file is that same SGML payload with a different extension, and this command reads it with the same parser. The tool does not fetch a statement over the network.

Each `STMTTRN` (bank) and each `CCSTMTTRN` (credit card) becomes one balanced transaction against two accounts you name:

| Field | How it is posted |
| --- | --- |
| `TRNAMT` | Signed decimal in major units, stored as integer cents. `-18.40` is `-1840`. More than two decimal places is rejected and is not rounded. Binary floating point is not used. |
| sign | Positive `TRNAMT` debits `--offset`. Negative `TRNAMT` credits `--offset`. `TRNTYPE` does not change the sign. |
| `--account` | Receives the opposite amount, so the two postings sum to 0. |
| `DTPOSTED` | Transaction date. `YYYYMMDD` or `YYYYMMDDHHMMSS`, with optional fractional seconds and a `[offset:tz]` suffix. The date is the first eight digits. The time and zone do not move that day. `20260102120000.000[-5:EST]` is 2026-01-02. |
| `NAME` | Description. `MEMO` is used when `NAME` is blank. |
| `FITID` | Stored on the book. Required. Importing a FITID that is already stored skips that transaction. |

`--offset` is the statement account in the books, the bank asset or the card liability. Every transaction in one file uses that account and the one `--account` you pass. A statement that needs several categories is several imports, or use `post` for a split.

A bank withdrawal is a negative `TRNAMT`, so the bank account is credited and the balancing account is debited. A deposit is a positive `TRNAMT`, so the bank account is debited. A credit-card purchase exported as a negative `TRNAMT` credits the card, which increases the liability, and debits the balancing account. The sign in the file is kept: a purchase exported as a positive `TRNAMT` debits `--offset` instead.

`CURDEF`, when the file includes it, must match the currency of both accounts. A mismatch is rejected. There is no currency conversion. A zero amount, a missing `FITID`, an unknown account, an unbalanced result, and a repeated `FITID` inside one file are rejected. A rejected file writes nothing.

`FITID` is remembered for the whole book. Importing the same file again skips those FITIDs instead of posting them again. A file that mixes new and known FITIDs posts only the new ones. If a new transaction in that file is invalid, the run writes nothing and the FITIDs already stored stay as they were. Skipping does not change the earlier transaction. CSV import does not store an id, so re-running a CSV still duplicates rows.

Still in `demo/`:

```bash
python -m ledger account add --type expense Suspense

cat > market.ofx << 'EOF'
OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<BANKMSGSRSV1>
<STMTTRNRS>
<STMTRS>
<CURDEF>USD
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260303
<TRNAMT>-18.40
<FITID>ofx-market-1
<NAME>Corner market
</STMTTRN>
</BANKTRANLIST>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
EOF

python -m ledger import-ofx market.ofx --offset Checking --account Suspense
```

That prints `imported 1 transaction`.

| Account | Minor units | Meaning |
| --- | --- | --- |
| Checking | -1840 | credit |
| Suspense | 1840 | debit |

Running the same command again prints `imported 0 transactions, skipped 1 already imported`. The journal does not gain a row.

A card purchase uses the same command. `TRNAMT` of `-40.00` with `--offset "Credit Card" --account Groceries` credits Credit Card 4000 cents and debits Groceries 4000 cents. A `.qfx` path is passed the same way:

```bash
python -m ledger import-ofx statement.qfx --offset "Credit Card" --account Groceries
```

## Reports

- `report trial-balance` lists every account. A debit-positive balance is in the debit column; a credit balance is in the credit column. The two totals match.
- `report balance-sheet` is the whole book, one section per currency: assets = liabilities + equity accounts + current earnings.
- `report income --from YYYY-MM-DD --to YYYY-MM-DD` is income and expense for that inclusive range. Dates outside the range stay out. The balance sheet is not limited to that range.

## Command reference

```text
python -m ledger init books.sqlite [--currency USD]
python -m ledger account add --type asset [--currency USD] Checking
python -m ledger post --date 2026-01-02 --description "..." Checking -1250 Groceries 1250
python -m ledger import txns.csv --offset Checking [--map map.json]
python -m ledger import-ofx file.ofx --offset Checking --account Suspense
python -m ledger import-ofx file.qfx --offset "Credit Card" --account Groceries
python -m ledger report trial-balance
python -m ledger report balance-sheet
python -m ledger report income --from 2026-01-01 --to 2026-12-31
```

`post` amounts are integer minor units. Repeat account/amount pairs for a split. `import` and `import-ofx` amounts are major-unit decimals, stored as cents.

## Storage

The book is one SQLite file. Opening an account and posting a transaction each commit before the command returns.

`accounts` holds `name`, `type`, and `currency`. `transactions` holds `date` and `description`. `postings` holds a signed `amount` in minor units, positive for debit, and references both the transaction and the account. A posting of zero is rejected. The application refuses to save a transaction whose postings do not sum to zero.

`ofx_imports` holds each imported `FITID` and the transaction it created. The schema version stays 1. A book created before that table existed still opens. The first OFX import that writes a transaction creates the table. Importing a stored FITID again does not insert another row.

## Deferred

- Currency conversion, foreign-exchange gains, and mixed-currency postings (a posting that mixes currencies is rejected; each currency that is already on the books is reported on its own)
- Currencies whose minor unit is not 1/100 of the major unit
- Invoices and accounts-receivable workflows
- Tax forms

## Tests

```bash
.venv/bin/pytest
```

## License

MIT. See [LICENSE](LICENSE).
