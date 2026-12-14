# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of score sets and setlists per group.

Whatever changes what the app keeps offline gets the next change number of its group: a score set
when its own row, one of its files or its piece changes, a setlist when its row, one of its entries
or the piece of an entry changes, or when its setlist type is renamed. A deleted score set or
setlist leaves a ``SyncDeletion``. The number comes from ``groups.change_seq``; raising it locks the
group row until the transaction ends, so a reader never sees number 7 before number 6 is committed
and a cursor cannot skip a change.

Like the quota events, this relies on rows being written through the session; bulk ``update()``
and ``delete()`` statements fire no events and must not be used on these tables.
"""

import uuid

from sqlalchemy import Connection, event, select, update

from tutti.change_seq import has_changes, next_change
from tutti.models import (
    Piece,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistType,
    SyncDeletion,
)
from tutti.models.base import utc_now

SCORE_SET = "score_set"
SETLIST = "setlist"


def mark_changed(connection: Connection, table: type, object_id: uuid.UUID) -> None:
    """Gives a score set or setlist the next change number of its group.

    :param connection: Connection of the flush.
    :param table: ``ScoreSet`` or ``Setlist``.
    :param object_id: Id of the row; a row that is gone (deleted in the same flush) is skipped.
    """
    group_id = connection.execute(select(table.group_id).where(table.id == object_id)).scalar()
    if group_id is None:
        return
    seq = next_change(connection, group_id)
    connection.execute(update(table).where(table.id == object_id).values(change_seq=seq))


@event.listens_for(ScoreSet, "after_insert")
@event.listens_for(Setlist, "after_insert")
def numbered_on_insert(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a new score set or setlist.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The new row.
    """
    mark_changed(connection, type(target), target.id)


@event.listens_for(ScoreSet, "after_update")
@event.listens_for(Setlist, "after_update")
def numbered_on_update(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a changed score set or setlist.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    if has_changes(target):
        mark_changed(connection, type(target), target.id)


@event.listens_for(ScoreSet, "after_delete")
@event.listens_for(Setlist, "after_delete")
def recorded_on_delete(mapper, connection, target) -> None:  # noqa: ANN001
    """Leaves a deletion record for a deleted score set or setlist.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The deleted row.
    """
    seq = next_change(connection, target.group_id)
    if seq is None:
        return
    connection.execute(
        SyncDeletion.__table__.insert().values(
            id=uuid.uuid4(),
            group_id=target.group_id,
            kind=SCORE_SET if isinstance(target, ScoreSet) else SETLIST,
            object_id=target.id,
            change_seq=seq,
            deleted_at=utc_now(),
        )
    )


@event.listens_for(ScoreFile, "after_insert")
@event.listens_for(ScoreFile, "after_delete")
def file_added_or_removed(mapper, connection, target: ScoreFile) -> None:  # noqa: ANN001
    """Numbers the score set of a new or deleted file.

    :param mapper: Mapper of ``ScoreFile``.
    :param connection: Connection of the flush.
    :param target: The file.
    """
    mark_changed(connection, ScoreSet, target.score_set_id)


@event.listens_for(ScoreFile, "after_update")
def file_changed(mapper, connection, target: ScoreFile) -> None:  # noqa: ANN001
    """Numbers the score set of a changed file (instrument, part number, role).

    :param mapper: Mapper of ``ScoreFile``.
    :param connection: Connection of the flush.
    :param target: The file.
    """
    if has_changes(target):
        mark_changed(connection, ScoreSet, target.score_set_id)


@event.listens_for(SetlistEntry, "after_insert")
@event.listens_for(SetlistEntry, "after_delete")
def entry_added_or_removed(mapper, connection, target: SetlistEntry) -> None:  # noqa: ANN001
    """Numbers the setlist of a new or deleted entry.

    :param mapper: Mapper of ``SetlistEntry``.
    :param connection: Connection of the flush.
    :param target: The entry.
    """
    mark_changed(connection, Setlist, target.setlist_id)


@event.listens_for(SetlistEntry, "after_update")
def entry_changed(mapper, connection, target: SetlistEntry) -> None:  # noqa: ANN001
    """Numbers the setlist of a changed entry (position, text, score set).

    :param mapper: Mapper of ``SetlistEntry``.
    :param connection: Connection of the flush.
    :param target: The entry.
    """
    if has_changes(target):
        mark_changed(connection, Setlist, target.setlist_id)


@event.listens_for(Piece, "after_update")
def piece_changed(mapper, connection, target: Piece) -> None:  # noqa: ANN001
    """Numbers the score sets of a changed piece and the setlists that list them.

    Title, composer and duration appear in both. Groups are visited in a fixed order, so two
    transactions changing pieces of several groups cannot lock the group rows crosswise.

    :param mapper: Mapper of ``Piece``.
    :param connection: Connection of the flush.
    :param target: The piece.
    """
    if not has_changes(target):
        return
    score_sets = connection.execute(
        select(ScoreSet.id, ScoreSet.group_id)
        .where(ScoreSet.piece_id == target.id)
        .order_by(ScoreSet.group_id, ScoreSet.id)
    ).all()
    setlists = connection.execute(
        select(Setlist.id, Setlist.group_id)
        .join(SetlistEntry, SetlistEntry.setlist_id == Setlist.id)
        .join(ScoreSet, ScoreSet.id == SetlistEntry.score_set_id)
        .where(ScoreSet.piece_id == target.id)
        .distinct()
        .order_by(Setlist.group_id, Setlist.id)
    ).all()
    for table, rows in ((ScoreSet, score_sets), (Setlist, setlists)):
        for object_id, group_id in rows:
            seq = next_change(connection, group_id)
            connection.execute(update(table).where(table.id == object_id).values(change_seq=seq))


@event.listens_for(SetlistType, "after_update")
def setlist_type_changed(mapper, connection, target: SetlistType) -> None:  # noqa: ANN001
    """Numbers the setlists of a renamed type, so the apps reload its name.

    The setlist detail carries the type name. Setlists are visited in a fixed order, and a type is
    only deleted when no setlist uses it, so no deletion needs handling here.

    :param mapper: Mapper of ``SetlistType``.
    :param connection: Connection of the flush.
    :param target: The type.
    """
    if not has_changes(target):
        return
    setlist_ids = connection.execute(
        select(Setlist.id).where(Setlist.type_id == target.id).order_by(Setlist.id)
    ).scalars()
    for setlist_id in list(setlist_ids):
        mark_changed(connection, Setlist, setlist_id)
