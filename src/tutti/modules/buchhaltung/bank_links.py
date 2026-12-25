# SPDX-License-Identifier: AGPL-3.0-or-later
"""The links between transactions of the bank and entries, on the level of the rows (#696).

Transactions and entries that were assigned together are linked each with each, so an assignment
is always dissolved as a whole: with one part gone the sums would not fit any more. ``entries.py``
needs this when an entry is deleted, reversed or changed; who assigns what is decided in
``bank_matching.py``. Nothing here writes a history, the callers do.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from tutti.models import (
    AccountingBankLink,
    AccountingBankTransaction,
    AccountingEntry,
    BankTransactionStatus,
)


def is_linked(db: Session, entry_id: uuid.UUID) -> bool:
    """Tells whether an entry is assigned to a transaction.

    :param db: Database session with the books locked.
    :param entry_id: Id of the entry.
    :return: Whether there is a link.
    """
    return bool(db.scalar(select(exists().where(AccountingBankLink.entry_id == entry_id))))


def dissolve(db: Session, transaction: AccountingBankTransaction) -> list[AccountingEntry]:
    """Dissolves the assignment a transaction belongs to; all its transactions are open again.

    :param db: Database session with the books locked.
    :param transaction: One transaction of the assignment.
    :return: The entries it had, empty when there was none.
    """
    link, row = AccountingBankLink, AccountingBankTransaction
    entry_ids = set(db.scalars(select(link.entry_id).where(link.transaction_id == transaction.id)))
    # The other side of a transfer is an assignment of its own, on the other money account
    together = db.scalars(
        select(row).where(
            row.money_account_id == transaction.money_account_id,
            exists().where(link.transaction_id == row.id, link.entry_id.in_(entry_ids)),
        )
    ).all()
    ids = [each.id for each in together]
    for each in db.scalars(select(link).where(link.transaction_id.in_(ids))):
        db.delete(each)
    for each in together:
        each.status = BankTransactionStatus.OPEN
    db.flush()
    return list(
        db.scalars(
            select(AccountingEntry)
            .where(AccountingEntry.id.in_(entry_ids))
            .order_by(AccountingEntry.booked_on, AccountingEntry.id)
        )
    )


def dissolve_entry(db: Session, entry_id: uuid.UUID) -> Sequence[AccountingEntry]:
    """Dissolves every assignment of an entry that does not count any more.

    :param db: Database session with the books locked.
    :param entry_id: Id of the entry.
    :return: All entries that were assigned with it, itself included.
    """
    link, row = AccountingBankLink, AccountingBankTransaction
    freed: dict[uuid.UUID, AccountingEntry] = {}
    while transaction := db.scalar(
        select(row).join(link, link.transaction_id == row.id).where(link.entry_id == entry_id)
    ):
        freed |= {entry.id: entry for entry in dissolve(db, transaction)}
    return list(freed.values())
