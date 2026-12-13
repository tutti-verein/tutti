# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that keep the counters in step with the rows that cause them.

A stored score file, an inventory attachment (#203, original and preview), a project document
(#449, original and preview) and a running import add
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

from sqlalchemy import Connection, event, select

from tutti.models import (
    CommitteeDocument,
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
