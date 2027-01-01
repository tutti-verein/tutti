# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of the books for the offline sync of the app (#692).

What the app keeps offline gets the next number of ``accounts.accounting_change_seq`` when it is
added or changed. The lines and the receipts of an entry are delivered with it, so a change of them
renumbers the entry, likewise the lines of a proposal, and the budget and the opening balances of a
fiscal year (#1064). A receipt is delivered with whether it still waits for an entry, so it gets a
number as well when something starts or stops using it (``DOCUMENT_USERS``, #1461). Raising the
counter locks the row of the account until the commit, so changes commit in number order.

What the sync delivers (``SYNC_KINDS``, #706) leaves an ``AccountingSyncDeletion`` with a number of
its own when it is deleted. Where the database empties a reference to a deleted object by itself
(``EMPTIED``), the objects that named it are renumbered before; ``center_events.py`` does that for
deleted groups. Rows must be written through the session; bulk ``update()`` and ``delete()``
statements fire no events. Importing this module registers them.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import Connection, event, insert, inspect, select, update

from tutti.change_seq import has_changes
from tutti.models import (
    Account,
    AccountingBankImport,
    AccountingBooks,
    AccountingBudgetLine,
    AccountingCostCenter,
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceiptItem,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingProposal,
    AccountingProposalLine,
    AccountingSyncDeletion,
)
from tutti.models.base import utc_now

# Kinds of objects the offline sync delivers (#706), in the order of a full sync: what others name
# comes before them. Donors and donations stay online, they hold the addresses of private people
FISCAL_YEAR = "fiscal_year"
LEDGER_GROUP = "ledger_group"
LEDGER_ACCOUNT = "ledger_account"
MONEY_ACCOUNT = "money_account"
COST_CENTER = "cost_center"
DOCUMENT = "document"
ENTRY = "entry"
PROPOSAL = "proposal"
EXPENSE = "expense"
SYNC_KINDS: dict[str, type] = {
    FISCAL_YEAR: AccountingFiscalYear,
    LEDGER_GROUP: AccountingLedgerGroup,
    LEDGER_ACCOUNT: AccountingLedgerAccount,
    MONEY_ACCOUNT: AccountingMoneyAccount,
    COST_CENTER: AccountingCostCenter,
    DOCUMENT: AccountingDocument,
    ENTRY: AccountingEntry,
    PROPOSAL: AccountingProposal,
    EXPENSE: AccountingExpenseClaim,
}
KIND_OF = {table: kind for kind, table in SYNC_KINDS.items()}
# Classes with a number of their own
NUMBERED = (
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    AccountingCostCenter,
    AccountingDocument,
    AccountingEntry,
    AccountingProposal,
    AccountingExpenseClaim,
    AccountingDonor,
    AccountingDonation,
)
# Classes that are delivered with another object, and the column that names it
PARTS = {
    AccountingOpeningBalance: (AccountingFiscalYear, "fiscal_year_id"),
    AccountingBudgetLine: (AccountingFiscalYear, "fiscal_year_id"),
    AccountingEntryLine: (AccountingEntry, "entry_id"),
    AccountingEntryDocument: (AccountingEntry, "entry_id"),
    AccountingProposalLine: (AccountingProposal, "proposal_id"),
    AccountingDonationReceiptItem: (AccountingDonation, "donation_id"),
}
# References the database empties with the deleted object (``ON DELETE SET NULL``)
EMPTIED = {
    AccountingLedgerGroup: (AccountingLedgerAccount, "ledger_group_id"),
    AccountingMoneyAccount: (AccountingProposal, "money_account_id"),
    AccountingEntry: (AccountingProposal, "entry_id"),
}
# Classes whose ``document_id`` names a receipt that then waits for no entry any more
DOCUMENT_USERS = (
    AccountingEntryDocument,
    AccountingBankImport,
    AccountingProposal,
    AccountingDonation,
)


def next_change(connection: Connection, books_id: uuid.UUID) -> int | None:
    """Hands out the next change number for some books and locks the row of their account.

    All books of an account share its counter: a number is never given twice, and that one of them
    skips the numbers of the others does no harm to the sync.

    :param connection: Connection of the flush.
    :param books_id: The books.
    :return: The number, ``None`` when the account is gone.
    """
    return connection.execute(
        update(Account)
        .where(
            Account.id
            == select(AccountingBooks.account_id)
            .where(AccountingBooks.id == books_id)
            .scalar_subquery()
        )
        .values(accounting_change_seq=Account.accounting_change_seq + 1)
        .returning(Account.accounting_change_seq)
    ).scalar()


def _mark(connection: Connection, model: type, row_id: uuid.UUID, books_id: uuid.UUID) -> None:
    """Gives a row the next change number; a row that is gone is skipped.

    :param connection: Connection of the flush.
    :param model: Class of the row.
    :param row_id: Its id.
    :param books_id: Its books.
    """
    seq = next_change(connection, books_id)
    connection.execute(update(model).where(model.id == row_id).values(change_seq=seq))


def _mark_documents(connection: Connection, books_id: uuid.UUID, ids: Iterable) -> None:
    """Numbers receipts whose use changed; the receipt itself did not, so its time stays.

    :param connection: Connection of the flush.
    :param books_id: Their books.
    :param ids: Their ids, ``None`` among them is skipped.
    """
    document = AccountingDocument
    for document_id in sorted({each for each in ids if each is not None}):
        seq = next_change(connection, books_id)
        connection.execute(
            update(document)
            .where(document.id == document_id)
            .values(change_seq=seq, updated_at=document.updated_at)
        )


def _document_used(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the receipt something new or changed names, and the one it named before.

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: One of ``DOCUMENT_USERS``.
    """
    history = inspect(target).attrs.document_id.history
    if history.has_changes():
        _mark_documents(connection, target.books_id, [*history.added, *history.deleted])


def _document_released(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the receipt a deleted object named.

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: One of ``DOCUMENT_USERS``.
    """
    _mark_documents(connection, target.books_id, [target.document_id])


def _entry_going(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the receipts of an entry before the database drops its links with it.

    :param mapper: Mapper of the entry.
    :param connection: Connection of the flush.
    :param target: The entry.
    """
    link = AccountingEntryDocument
    ids = connection.scalars(select(link.document_id).where(link.entry_id == target.id))
    _mark_documents(connection, target.books_id, ids.all())


def _inserting(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a new object; before the insert, so its row is written only once (#1017).

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: The object.
    """
    target.change_seq = next_change(connection, target.books_id) or 0


def _updated(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a changed object, not one only touched through a relationship.

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: The object.
    """
    if has_changes(target):
        _mark(connection, type(target), target.id, target.books_id)


def _part_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the object a row is delivered with.

    :param mapper: Mapper of the row's class.
    :param connection: Connection of the flush.
    :param target: The new, changed or deleted row.
    """
    model, column = PARTS[type(target)]
    _mark(connection, model, getattr(target, column), target.books_id)


def mark_naming(connection: Connection, model: type, column: str, value: uuid.UUID | None) -> None:
    """Numbers the rows that name an object about to be deleted.

    :param connection: Connection of the flush.
    :param model: Class of the rows.
    :param column: Column that names the object.
    :param value: Id of the object.
    """
    rows = connection.execute(
        select(model.id, model.books_id).where(getattr(model, column) == value).order_by(model.id)
    ).all()
    for row_id, books_id in rows:
        _mark(connection, model, row_id, books_id)


def _emptying(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers what names an object before it goes.

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: The object.
    """
    mark_naming(connection, *EMPTIED[type(target)], target.id)


def _deleted(mapper, connection, target) -> None:  # noqa: ANN001
    """Leaves a record of a deleted object, so the apps drop it as well.

    :param mapper: Mapper of its class.
    :param connection: Connection of the flush.
    :param target: The object.
    """
    seq = next_change(connection, target.books_id)
    if seq is None:
        return
    connection.execute(
        insert(AccountingSyncDeletion).values(
            id=uuid.uuid4(),
            books_id=target.books_id,
            kind=KIND_OF[type(target)],
            object_id=target.id,
            owner_id=target.user_id if isinstance(target, AccountingExpenseClaim) else None,
            change_seq=seq,
            deleted_at=utc_now(),
        )
    )


for _model in NUMBERED:
    event.listen(_model, "before_insert", _inserting)
    event.listen(_model, "after_update", _updated)
for _model in PARTS:
    for _moment in ("after_insert", "after_update", "after_delete"):
        event.listen(_model, _moment, _part_changed)
for _model in SYNC_KINDS.values():
    event.listen(_model, "after_delete", _deleted)
for _model in EMPTIED:
    event.listen(_model, "before_delete", _emptying)
for _model in DOCUMENT_USERS:
    event.listen(_model, "after_insert", _document_used)
    event.listen(_model, "after_update", _document_used)
    event.listen(_model, "after_delete", _document_released)
event.listen(AccountingEntry, "before_delete", _entry_going)
