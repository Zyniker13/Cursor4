"""User-correctable ledger failures."""


class LedgerError(Exception):
    """A problem with the books that the caller can correct.

    Posting, CSV import, and OFX import raise this before committing, so a
    rejected command leaves the database as it was. The command-line interface
    prints the message and exits with status 1.
    """
