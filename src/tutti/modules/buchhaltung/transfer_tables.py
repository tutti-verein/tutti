# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which tables and columns of the books travel in the account export, and where files lie (#706).

Export and import read the columns from the models instead of naming them, so a column somebody adds
later travels along. Left out is only what means nothing elsewhere or is written anew: the account,
the change numbers of the offline sync, the keys in the file store and the result of the last check.
"""

from typing import Any

from sqlalchemy import Column

from tutti.models import (
    AccountingAudit,
    AccountingBooks,
    AccountingDocument,
    AccountingDonationReceipt,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    AccountingPayoutDetails,
    AccountingSyncDeletion,
)

# Raised when an older Tutti could misread the file; new columns alone need no new version
BOOKS_VERSION = 1
BOOKS_FILE = "buchhaltung.json"
# Column in the file for the IBAN in clear text, ``iban_token`` in the database
IBAN = "iban"

NOT_EXPORTED = frozenset(
    {
        "account_id",
        "books_id",
        "change_seq",
        "storage_key",
        "source_storage_key",
        "signature_key",
        "integrity_checked_at",
        "integrity_findings",
        "file_error_at",
    }
)
# Models with a file, and the folder it is exported to (the one of the table export)
FOLDERS: dict[type, str] = {
    AccountingExpenseClaim: "expenses",
    AccountingDocument: "documents",
    AccountingDonationReceipt: "donation-receipts",
    AccountingAudit: "audits",
}
SIGNATURE = "signature"


def models() -> tuple[type, ...]:
    """Lists the tables of the books, those that others refer to first.

    :return: The models. What an app has to forget means nothing on another installation. The bank
        data somebody keeps for the next claim and drafts belong to a member, who stays behind.
        The main books come with every account, their content goes into those of the new one.
    """
    # Here, because it imports the export of the account, which imports the module registry
    from tutti.groups.account_deletion import ACCOUNTING_MODELS

    left_out = (
        AccountingBooks,
        AccountingSyncDeletion,
        AccountingPayoutDetails,
        AccountingExpenseDraft,
    )
    return tuple(model for model in reversed(ACCOUNTING_MODELS) if model not in left_out)


def columns(model: type) -> dict[str, Column[Any]]:
    """Lists the columns of a table that travel.

    :param model: The model.
    :return: Column by its name in the file.
    """
    table = model.__table__  # type: ignore[attr-defined]
    return {
        IBAN if column.name == "iban_token" else column.name: column
        for column in table.columns
        if column.name not in NOT_EXPORTED
    }
