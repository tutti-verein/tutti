# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that keep the counters in step with the rows that cause them.

A stored score file, an inventory attachment (#203, original and preview), a project document
(#449, original and preview), a receipt of the books (#692) and a running import add
to the storage counter, deleting them gives it back,
and a new import job adds its pages to the monthly counter. Hooking the rows themselves covers
every path that creates or deletes them (web, API, import assistant, account import) without
each of them having to remember. Convention: delete and insert score files, attachments and import
jobs through
the session (``db.delete(obj)``), never with a bulk ``delete()`` or ``update()`` statement, which
fires no events. Deletes done by the database (``ON DELETE CASCADE`` when a whole group goes) do
not fire either; the nightly reconciliation corrects the storage counter after those.
"""

import uuid

from sqlalchemy import Connection, event, inspect, select

from tutti.models import (
    AccountingAudit,
    AccountingDocument,
    AccountingDonationReceipt,
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    CommitteeDocument,
    CommitteeLetter,
    Group,
    ImportJob,
    InventoryAttachment,
    PlanningAttachment,
    QuotaMetric,
    ScoreFile,
    ScoreSet,
)
from tutti.quotas.usage import book_on


def _account_of_score_set(connection: Connection, score_set_id: uuid.UUID) -> tuple | None:
    """Looks up account and group of a score set with plain SQL.

    :param connection: Connection of the flush in progress.
    :param score_set_id: The score set.
    :return: Pair of account id and group id, ``None`` when the score set is gone.
    """
    row = connection.execute(
        select(Group.account_id, Group.id)
        .join(ScoreSet, ScoreSet.group_id == Group.id)
        .where(ScoreSet.id == score_set_id)
    ).first()
    return (row[0], row[1]) if row else None


def _account_of_group(connection: Connection, group_id: uuid.UUID) -> uuid.UUID | None:
    """Looks up the account of a group with plain SQL.

    :param connection: Connection of the flush in progress.
    :param group_id: The group.
    :return: Id of the account, ``None`` when the group is gone.
    """
    return connection.execute(select(Group.account_id).where(Group.id == group_id)).scalar()


@event.listens_for(ScoreFile, "after_insert")
def score_file_stored(mapper, connection, target: ScoreFile) -> None:  # noqa: ANN001
    """Adds the size of a new score file to the storage counter.

    :param mapper: Mapper of ``ScoreFile``.
    :param connection: Connection of the flush.
    :param target: The new file.
    """
    owner = _account_of_score_set(connection, target.score_set_id)
    if owner:
        book_on(
            connection,
            owner[0],
            QuotaMetric.STORAGE,
            target.size_bytes,
            group_id=owner[1],
            ref=f"file:{target.id}",
        )


@event.listens_for(ScoreFile, "after_delete")
def score_file_deleted(mapper, connection, target: ScoreFile) -> None:  # noqa: ANN001
    """Gives the size of a deleted score file back.

    :param mapper: Mapper of ``ScoreFile``.
    :param connection: Connection of the flush.
    :param target: The deleted file.
    """
    owner = _account_of_score_set(connection, target.score_set_id)
    if owner:
        book_on(
            connection,
            owner[0],
            QuotaMetric.STORAGE,
            -target.size_bytes,
            group_id=owner[1],
            ref=f"file:{target.id}",
        )


@event.listens_for(ImportJob, "after_insert")
def import_job_created(mapper, connection, target: ImportJob) -> None:  # noqa: ANN001
    """Counts the stored PDF and its pages for a new import job.

    :param mapper: Mapper of ``ImportJob``.
    :param connection: Connection of the flush.
    :param target: The new job.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        ref = f"import:{target.id}"
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            target.size_bytes,
            group_id=target.group_id,
            ref=ref,
        )
        book_on(
            connection,
            account_id,
            QuotaMetric.IMPORT_PAGES,
            target.page_count,
            group_id=target.group_id,
            ref=ref,
        )


@event.listens_for(ImportJob, "after_delete")
def import_job_removed(mapper, connection, target: ImportJob) -> None:  # noqa: ANN001
    """Gives the stored PDF of a removed import job back; the pages of the month stay counted.

    :param mapper: Mapper of ``ImportJob``.
    :param connection: Connection of the flush.
    :param target: The deleted job.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            -target.size_bytes,
            group_id=target.group_id,
            ref=f"import:{target.id}",
        )


@event.listens_for(InventoryAttachment, "after_insert")
def attachment_stored(mapper, connection, target: InventoryAttachment) -> None:  # noqa: ANN001
    """Adds file and preview of a new inventory attachment to the storage counter.

    Moving the item stays inside the account, so a changed group books nothing.

    :param mapper: Mapper of ``InventoryAttachment``.
    :param connection: Connection of the flush.
    :param target: The new attachment.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            target.size_bytes + target.preview_size_bytes,
            group_id=target.group_id,
            ref=f"attachment:{target.id}",
        )


@event.listens_for(InventoryAttachment, "after_delete")
def attachment_removed(mapper, connection, target: InventoryAttachment) -> None:  # noqa: ANN001
    """Gives file and preview of a removed inventory attachment back.

    :param mapper: Mapper of ``InventoryAttachment``.
    :param connection: Connection of the flush.
    :param target: The deleted attachment.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            -(target.size_bytes + target.preview_size_bytes),
            group_id=target.group_id,
            ref=f"attachment:{target.id}",
        )


@event.listens_for(PlanningAttachment, "after_insert")
def planning_attachment_stored(mapper, connection, target: PlanningAttachment) -> None:  # noqa: ANN001
    """Adds file and preview of a new project document (#449) to the storage counter.

    :param mapper: Mapper of ``PlanningAttachment``.
    :param connection: Connection of the flush.
    :param target: The new document.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            target.size_bytes + target.preview_size_bytes,
            group_id=target.group_id,
            ref=f"planning-attachment:{target.id}",
        )


@event.listens_for(PlanningAttachment, "after_delete")
def planning_attachment_removed(mapper, connection, target: PlanningAttachment) -> None:  # noqa: ANN001
    """Gives file and preview of a removed project document (#449) back.

    :param mapper: Mapper of ``PlanningAttachment``.
    :param connection: Connection of the flush.
    :param target: The deleted document.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            -(target.size_bytes + target.preview_size_bytes),
            group_id=target.group_id,
            ref=f"planning-attachment:{target.id}",
        )


@event.listens_for(CommitteeDocument, "after_insert")
def committee_document_stored(mapper, connection, target: CommitteeDocument) -> None:  # noqa: ANN001
    """Adds file and preview of a new committee document (#592) to the storage counter.

    :param mapper: Mapper of ``CommitteeDocument``.
    :param connection: Connection of the flush.
    :param target: The new document.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            target.size_bytes + target.preview_size_bytes,
            group_id=target.group_id,
            ref=f"committee-document:{target.id}",
        )


@event.listens_for(CommitteeDocument, "after_delete")
def committee_document_removed(mapper, connection, target: CommitteeDocument) -> None:  # noqa: ANN001
    """Gives file and preview of a removed committee document (#592) back.

    :param mapper: Mapper of ``CommitteeDocument``.
    :param connection: Connection of the flush.
    :param target: The deleted document.
    """
    account_id = _account_of_group(connection, target.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            -(target.size_bytes + target.preview_size_bytes),
            group_id=target.group_id,
            ref=f"committee-document:{target.id}",
        )


@event.listens_for(AccountingDocument, "after_insert")
def accounting_document_stored(mapper, connection, target: AccountingDocument) -> None:  # noqa: ANN001
    """Adds a new receipt of the books (#692) to the storage counter.

    A receipt that refers to a file of another module is counted there.

    :param mapper: Mapper of ``AccountingDocument``.
    :param connection: Connection of the flush.
    :param target: The new receipt.
    """
    if target.storage_key:
        book_on(
            connection,
            target.account_id,
            QuotaMetric.STORAGE,
            target.size,
            ref=f"accounting-document:{target.id}",
        )


@event.listens_for(AccountingDocument, "after_update")
def accounting_document_kept(mapper, connection, target: AccountingDocument) -> None:  # noqa: ANN001
    """Counts a receipt once the books take over the file of another module (#692).

    :param mapper: Mapper of ``AccountingDocument``.
    :param connection: Connection of the flush.
    :param target: The changed receipt.
    """
    history = inspect(target).attrs.storage_key.history
    if history.has_changes() and target.storage_key and not any(history.deleted):
        accounting_document_stored(mapper, connection, target)


@event.listens_for(AccountingDocument, "after_delete")
def accounting_document_removed(mapper, connection, target: AccountingDocument) -> None:  # noqa: ANN001
    """Gives the file of a removed receipt of the books (#692) back.

    :param mapper: Mapper of ``AccountingDocument``.
    :param connection: Connection of the flush.
    :param target: The deleted receipt.
    """
    if target.storage_key:
        book_on(
            connection,
            target.account_id,
            QuotaMetric.STORAGE,
            -target.size,
            ref=f"accounting-document:{target.id}",
        )


Claimed = AccountingExpenseClaim | AccountingExpenseDraft


def _book_claim(connection: Connection, target: Claimed, amount: int) -> None:
    """Books the receipt of an expense claim (#699) or of a draft (#707).

    :param connection: Connection of the flush.
    :param target: The claim or draft.
    :param amount: Bytes that came, negative for bytes that went.
    """
    if amount:
        kind = "expense" if isinstance(target, AccountingExpenseClaim) else "expense-draft"
        ref = f"accounting-{kind}:{target.id}"
        book_on(connection, target.account_id, QuotaMetric.STORAGE, amount, ref=ref)


@event.listens_for(AccountingExpenseClaim, "after_insert")
@event.listens_for(AccountingExpenseDraft, "after_insert")
def expense_receipt_stored(mapper, connection, target: Claimed) -> None:  # noqa: ANN001
    """Adds the receipt of a new expense claim or draft to the storage counter.

    :param mapper: Mapper of the model.
    :param connection: Connection of the flush.
    :param target: The new row.
    """
    _book_claim(connection, target, target.size or 0)


@event.listens_for(AccountingExpenseClaim, "after_update")
@event.listens_for(AccountingExpenseDraft, "after_update")
def expense_receipt_replaced(mapper, connection, target: Claimed) -> None:  # noqa: ANN001
    """Counts the difference when a claim or draft gets another receipt.

    :param mapper: Mapper of the model.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    history = inspect(target).attrs.size.history
    if history.has_changes() and history.deleted:
        _book_claim(connection, target, target.size - history.deleted[0])


@event.listens_for(AccountingExpenseClaim, "after_delete")
@event.listens_for(AccountingExpenseDraft, "after_delete")
def expense_receipt_removed(mapper, connection, target: Claimed) -> None:  # noqa: ANN001
    """Gives the receipt of a deleted claim or draft back.

    :param mapper: Mapper of the model.
    :param connection: Connection of the flush.
    :param target: The deleted row.
    """
    _book_claim(connection, target, -target.size)


@event.listens_for(AccountingDonationReceipt, "after_insert")
def donation_receipt_stored(mapper, connection, target: AccountingDonationReceipt) -> None:  # noqa: ANN001
    """Adds the PDF of an issued donation receipt to the storage counter (#700).

    :param mapper: Mapper of ``AccountingDonationReceipt``.
    :param connection: Connection of the flush.
    :param target: The new receipt; its file never changes.
    """
    ref = f"accounting-donation-receipt:{target.id}"
    book_on(connection, target.account_id, QuotaMetric.STORAGE, target.size, ref=ref)


@event.listens_for(AccountingDonationReceipt, "after_delete")
def donation_receipt_removed(mapper, connection, target: AccountingDonationReceipt) -> None:  # noqa: ANN001
    """Gives the PDF back when a receipt is deleted after its retention.

    :param mapper: Mapper of ``AccountingDonationReceipt``.
    :param connection: Connection of the flush.
    :param target: The deleted receipt.
    """
    ref = f"accounting-donation-receipt:{target.id}"
    book_on(connection, target.account_id, QuotaMetric.STORAGE, -target.size, ref=ref)


def _book_letter(connection: Connection, letter: CommitteeLetter, amount: int) -> None:
    """Adds an amount to the storage counter for the PDF of a sent letter (#1433).

    :param connection: Connection of the flush.
    :param letter: The letter.
    :param amount: Bytes, negative to give them back.
    """
    account_id = _account_of_group(connection, letter.group_id)
    if account_id:
        book_on(
            connection,
            account_id,
            QuotaMetric.STORAGE,
            amount,
            group_id=letter.group_id,
            ref=f"committee-letter:{letter.id}",
        )


@event.listens_for(CommitteeLetter, "after_insert")
def letter_taken_over(mapper, connection, target: CommitteeLetter) -> None:  # noqa: ANN001
    """Adds the PDF of a sent letter that comes with an import to the storage counter (#1433).

    :param mapper: Mapper of ``CommitteeLetter``.
    :param connection: Connection of the flush.
    :param target: The new letter; a draft has no file.
    """
    if target.size_bytes:
        _book_letter(connection, target, target.size_bytes)


@event.listens_for(CommitteeLetter, "after_update")
def letter_sent(mapper, connection, target: CommitteeLetter) -> None:  # noqa: ANN001
    """Adds the PDF of a letter to the storage counter when it is marked as sent (#1433).

    :param mapper: Mapper of ``CommitteeLetter``.
    :param connection: Connection of the flush.
    :param target: The changed letter; its file never changes.
    """
    history = inspect(target).attrs.size_bytes.history
    if history.has_changes() and history.deleted:
        _book_letter(connection, target, target.size_bytes - history.deleted[0])


@event.listens_for(CommitteeLetter, "after_delete")
def letter_removed(mapper, connection, target: CommitteeLetter) -> None:  # noqa: ANN001
    """Gives the PDF of a deleted letter back.

    :param mapper: Mapper of ``CommitteeLetter``.
    :param connection: Connection of the flush.
    :param target: The deleted letter.
    """
    if target.size_bytes:
        _book_letter(connection, target, -target.size_bytes)


@event.listens_for(AccountingAudit, "after_update")
def audit_report_stored(mapper, connection, target: AccountingAudit) -> None:  # noqa: ANN001
    """Adds the report of an audit to the storage counter when the audit is closed (#704).

    :param mapper: Mapper of ``AccountingAudit``.
    :param connection: Connection of the flush.
    :param target: The changed audit; its report never changes.
    """
    history = inspect(target).attrs.storage_key.history
    if history.has_changes() and target.storage_key:
        ref = f"accounting-audit:{target.id}"
        book_on(connection, target.account_id, QuotaMetric.STORAGE, target.size, ref=ref)


@event.listens_for(AccountingAudit, "after_delete")
def audit_report_removed(mapper, connection, target: AccountingAudit) -> None:  # noqa: ANN001
    """Gives the report back when an audit is deleted with its fiscal year.

    :param mapper: Mapper of ``AccountingAudit``.
    :param connection: Connection of the flush.
    :param target: The deleted audit.
    """
    if target.storage_key:
        ref = f"accounting-audit:{target.id}"
        book_on(connection, target.account_id, QuotaMetric.STORAGE, -target.size, ref=ref)
