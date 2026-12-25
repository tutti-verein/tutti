# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that number every change of the committee for the offline sync of the app.

A new or changed meeting, topic, item, decision, task, document, appointment or version of a
regulation gets the next change number of its group in ``change_seq``
(``tutti.change_seq``). A deletion through the
session of one of these kinds leaves a ``CommitteeSyncDeletion`` with a number of its own. Rows the
database removes or changes along with their parent fire no event, so the events number what the
app has to learn about them:

- a meeting carries its attendance and its sections, so changing one of them renumbers the
  meeting; a task carries its assignees likewise; an item and a decision carry their links to
  projects of the organisation (#772), so linking, unlinking and taking over a state renumber them;
- deleting an item renumbers the decisions, tasks and documents that named it (the database
  empties their item), deleting a topic the items that referred to it, deleting a decision the
  decisions it replaced, deleting a meeting the meeting that named it as its predecessor and the
  versions of regulations its decisions adopted (#800);
- an item that becomes confidential leaves a deletion record for itself and for its decisions,
  tasks and documents, a topic for itself (#601): the sync never delivers confidential objects,
  so the app drops what it already holds. When the flag is taken away again the item and the
  rows that went with it are renumbered and travel as changes, with the decisions they replaced
  (their ``replaced_by_id`` shows the replacement only while it is public). A decision, task or
  document moved to a confidential item from a public one (or from none) leaves a deletion
  record for itself. Deleting a confidential object
  leaves no record, the app never had it;
- the contents of a deleted meeting leave no record: the app drops them with it;
- a version of a regulation (#800) travels while it is in force or superseded (``public_only``);
  it carries the title and kind of its regulation and the decision that adopted it, so renaming
  the regulation renumbers its versions, and so does deleting a decision, moving it to another
  item or flipping the flag of its item (the app shows the decision only while it is public).
  Deleting a version or the regulation (the database removes its versions) leaves a record for
  every version that was in force or superseded, a version that leaves these statuses a record for
  itself; drafts and adopted versions never travelled and leave none;
- a member who leaves the group keeps their place in the minutes as a name: seats, attendance,
  chair, minute taker, requesters of topics, people responsible for tasks and signatures get the
  display name of the member as free text before the database empties the link, and the
  meetings, topics and tasks that show it are renumbered.

Numbering locks the group row, and whoever leaves the group holds it already before their name
goes into the meetings and tasks. Every change therefore locks the group first and its own rows
afterwards (``tutti.change_seq.lock_groups_before_flush``); the other way round two requests would
wait for each other (#1188). Code that locks rows itself (``with_for_update``, bulk ``update()``)
calls ``tutti.change_seq.lock_groups`` before it.

Rows must be written through the session (the services); bulk ``update()`` and ``delete()``
statements fire no events. Importing this module registers the events.
"""

import uuid

from sqlalchemy import Connection, event, inspect, select, update

from tutti.change_seq import has_changes, lock_groups_before_flush, next_change
from tutti.models import (
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDecisionLink,
    CommitteeDocument,
    CommitteeElectionCandidate,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeRubricResponsible,
    CommitteeSeat,
    CommitteeSection,
    CommitteeSignature,
    CommitteeSyncDeletion,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTopic,
    CommitteeTopicResponsible,
    Membership,
    User,
)
from tutti.models.base import Base, utc_now
from tutti.modules.ausschuss.visibility import SYNCED_BYLAW_STATUSES, snapshot_names

# Kinds of objects the offline sync delivers, in the order of a full sync: parents before children
MEETING = "meeting"
ITEM = "item"
TOPIC = "topic"
DECISION = "decision"
TASK = "task"
DOCUMENT = "document"
APPOINTMENT = "appointment"
BYLAW_VERSION = "bylaw_version"
SYNC_KINDS: dict[str, type] = {
    MEETING: CommitteeMeeting,
    TOPIC: CommitteeTopic,
    ITEM: CommitteeItem,
    DECISION: CommitteeDecision,
    TASK: CommitteeTask,
    DOCUMENT: CommitteeDocument,
    APPOINTMENT: CommitteeAppointment,
    BYLAW_VERSION: CommitteeBylawVersion,
}
# Kinds whose rows hang at an agenda item and are confidential with it
ITEM_CHILDREN = (CommitteeDecision, CommitteeTask, CommitteeDocument)
KIND_OF = {table: kind for kind, table in SYNC_KINDS.items()}

# Tables whose rows carry a change number
NUMBERED = tuple(SYNC_KINDS.values())

lock_groups_before_flush("committee_")


def mark_changed(connection: Connection, table: type, object_id: uuid.UUID) -> None:
    """Gives a row of the committee the next change number of its group.

    :param connection: Connection of the flush.
    :param table: One of ``NUMBERED``.
    :param object_id: Id of the row; a row that is gone (deleted in the same flush) is skipped.
    """
    group_id = connection.execute(select(table.group_id).where(table.id == object_id)).scalar()
    if group_id is None:
        return
    seq = next_change(connection, group_id)
    connection.execute(update(table).where(table.id == object_id).values(change_seq=seq))


def _numbered_on_insert(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a new row.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The new row.
    """
    mark_changed(connection, type(target), target.id)


def _numbered_on_update(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers a changed row, not one only touched through a relationship.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    if has_changes(target):
        mark_changed(connection, type(target), target.id)


def _record(connection: Connection, table: type, group_id: uuid.UUID, object_id: uuid.UUID) -> None:
    """Leaves a deletion record with the next change number of the group.

    :param connection: Connection of the flush.
    :param table: One of ``SYNC_KINDS``.
    :param group_id: Group of the object.
    :param object_id: Id of the object that is gone for the app.
    """
    seq = next_change(connection, group_id)
    if seq is None:
        return
    connection.execute(
        CommitteeSyncDeletion.__table__.insert().values(
            id=uuid.uuid4(),
            group_id=group_id,
            kind=KIND_OF[table],
            object_id=object_id,
            change_seq=seq,
            deleted_at=utc_now(),
        )
    )


def _was_confidential(connection: Connection, target: object) -> bool:
    """Tells whether a row the app never held (confidential) is being deleted.

    :param connection: Connection of the flush.
    :param target: The deleted row, one of ``SYNC_KINDS``.
    :return: ``True`` for a confidential item or topic, for a confidential document and for a
        decision, task or document of a confidential item.
    """
    if (
        isinstance(target, CommitteeItem | CommitteeTopic | CommitteeDocument)
        and target.confidential
    ):
        return True
    if isinstance(target, CommitteeItem | CommitteeTopic):
        return False
    item_id = getattr(target, "item_id", None)
    if item_id is None:
        return False
    return bool(
        connection.execute(
            select(CommitteeItem.confidential).where(CommitteeItem.id == item_id)
        ).scalar()
    )


def _recorded_on_delete(mapper, connection, target) -> None:  # noqa: ANN001
    """Leaves a deletion record for a deleted object the sync delivers.

    A confidential object leaves none: the sync never delivered it, and a record would tell
    every member that something confidential was deleted. One that became confidential after the
    app had it left its record then (``_confidentiality_changed``). A draft or adopted version of
    a regulation never travelled and leaves none either.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The deleted row.
    """
    if _was_confidential(connection, target):
        return
    if isinstance(target, CommitteeBylawVersion) and target.status not in SYNCED_BYLAW_STATUSES:
        return
    _record(connection, type(target), target.group_id, target.id)


def _mark_all(connection: Connection, table: type, column: object, value: object) -> None:
    """Numbers every row of a table whose column holds a value, in a fixed order.

    :param connection: Connection of the flush.
    :param table: One of ``NUMBERED``.
    :param column: Column to compare, e.g. ``CommitteeTask.item_id``.
    :param value: The value, e.g. the id of an item being deleted.
    """
    _mark_all_where(connection, table, column == value)


def _mark_all_where(connection: Connection, table: type, condition: object) -> None:
    """Numbers every row of a table that meets a condition, in a fixed order.

    Versions of regulations are numbered only while the sync lists them (in force or superseded):
    a draft or an adopted version never travels, so a number would only cost the apps a pass.

    :param connection: Connection of the flush.
    :param table: One of ``NUMBERED``.
    :param condition: SQL condition on the table, e.g. a column ``in_`` a subquery.
    """
    query = select(table.id).where(condition)
    if table is CommitteeBylawVersion:
        query = query.where(CommitteeBylawVersion.status.in_(SYNCED_BYLAW_STATUSES))
    for object_id in list(connection.execute(query.order_by(table.id)).scalars()):
        mark_changed(connection, table, object_id)


def _bylaw_renamed(mapper, connection, target: CommitteeBylaw) -> None:  # noqa: ANN001
    """Numbers the versions of a regulation whose title, kind or place changed (#800).

    The versions carry the title and kind of their regulation, so the app that holds them learns
    of a change with the next delta.

    :param mapper: Mapper of ``CommitteeBylaw``.
    :param connection: Connection of the flush.
    :param target: The changed regulation.
    """
    if has_changes(target):
        _mark_all(connection, CommitteeBylawVersion, CommitteeBylawVersion.bylaw_id, target.id)


def _bylaw_deleted(mapper, connection, target: CommitteeBylaw) -> None:  # noqa: ANN001
    """Leaves a deletion record for every version the database removes with a regulation (#800).

    Only versions the app may hold (in force or superseded) get one; drafts and adopted versions
    never travelled.

    :param mapper: Mapper of ``CommitteeBylaw``.
    :param connection: Connection of the flush.
    :param target: The regulation being deleted.
    """
    ids = connection.execute(
        select(CommitteeBylawVersion.id)
        .where(
            CommitteeBylawVersion.bylaw_id == target.id,
            CommitteeBylawVersion.status.in_(SYNCED_BYLAW_STATUSES),
        )
        .order_by(CommitteeBylawVersion.id)
    ).scalars()
    for object_id in list(ids):
        _record(connection, CommitteeBylawVersion, target.group_id, object_id)


def _bylaw_version_left(mapper, connection, target: CommitteeBylawVersion) -> None:  # noqa: ANN001
    """Tells the sync that a version is no longer in force or superseded (#800).

    The row keeps its number but the sync lists only these statuses, so the app that holds it
    would keep it: it gets a deletion record. A version that comes back is an ordinary change.

    :param mapper: Mapper of ``CommitteeBylawVersion``.
    :param connection: Connection of the flush.
    :param target: The changed version.
    """
    history = inspect(target).attrs.status.history
    if not history.has_changes() or target.status in SYNCED_BYLAW_STATUSES:
        return
    if any(old in SYNCED_BYLAW_STATUSES for old in history.deleted):
        _record(connection, CommitteeBylawVersion, target.group_id, target.id)


def _decision_moved(mapper, connection, target: CommitteeDecision) -> None:  # noqa: ANN001
    """Numbers the versions a decision adopted when it moves to another item (#800).

    The app shows the decision of a version only while it is public, and that depends on its item.

    :param mapper: Mapper of ``CommitteeDecision``.
    :param connection: Connection of the flush.
    :param target: The changed decision.
    """
    if inspect(target).attrs.item_id.history.has_changes():
        _mark_all(connection, CommitteeBylawVersion, CommitteeBylawVersion.decision_id, target.id)


def _part_of_meeting_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Numbers the meeting an attendance or a section belongs to.

    :param mapper: Mapper of ``CommitteeAttendance`` or ``CommitteeSection``.
    :param connection: Connection of the flush.
    :param target: The new, changed or deleted row.
    """
    mark_changed(connection, CommitteeMeeting, target.meeting_id)


def _assignee_changed(mapper, connection, target: CommitteeTaskAssignee) -> None:  # noqa: ANN001
    """Numbers the task of a new, changed or removed assignee.

    :param mapper: Mapper of ``CommitteeTaskAssignee``.
    :param connection: Connection of the flush.
    :param target: The assignee.
    """
    mark_changed(connection, CommitteeTask, target.task_id)


def _rubric_responsible_changed(mapper, connection, target: CommitteeRubricResponsible) -> None:  # noqa: ANN001
    """Numbers the topics of a rubric whose responsibles changed (#842).

    The topics carry their effective responsibles, those of the rubric included.

    :param mapper: Mapper of ``CommitteeRubricResponsible``.
    :param connection: Connection of the flush.
    :param target: The new or removed responsible.
    """
    _mark_all(connection, CommitteeTopic, CommitteeTopic.rubric_id, target.rubric_id)


def _topic_responsible_changed(mapper, connection, target: CommitteeTopicResponsible) -> None:  # noqa: ANN001
    """Numbers the topic of a new or removed responsible (#842).

    :param mapper: Mapper of ``CommitteeTopicResponsible``.
    :param connection: Connection of the flush.
    :param target: The responsible.
    """
    mark_changed(connection, CommitteeTopic, target.topic_id)


def _renumber_responsible_topics(connection: Connection, membership_id: uuid.UUID) -> None:
    """Numbers the topics that lose a responsible when a member leaves the group (#842).

    The database removes the responsible rows along with the membership and fires no event.

    :param connection: Connection of the flush.
    :param membership_id: The member who leaves.
    """
    _mark_all_where(
        connection,
        CommitteeTopic,
        CommitteeTopic.id.in_(
            select(CommitteeTopicResponsible.topic_id).where(
                CommitteeTopicResponsible.membership_id == membership_id
            )
        )
        | CommitteeTopic.rubric_id.in_(
            select(CommitteeRubricResponsible.rubric_id).where(
                CommitteeRubricResponsible.membership_id == membership_id
            )
        ),
    )


def _item_link_changed(mapper, connection, target: CommitteeItemLink) -> None:  # noqa: ANN001
    """Numbers the item of a new, changed or removed link to a project (#772).

    :param mapper: Mapper of ``CommitteeItemLink``.
    :param connection: Connection of the flush.
    :param target: The link.
    """
    mark_changed(connection, CommitteeItem, target.item_id)


def _decision_link_changed(mapper, connection, target: CommitteeDecisionLink) -> None:  # noqa: ANN001
    """Numbers the decision of a new or removed link to a project (#772).

    :param mapper: Mapper of ``CommitteeDecisionLink``.
    :param connection: Connection of the flush.
    :param target: The link.
    """
    mark_changed(connection, CommitteeDecision, target.decision_id)


def _item_deleted(mapper, connection, target: CommitteeItem) -> None:  # noqa: ANN001
    """Numbers the decisions, tasks and documents the database empties of this item.

    :param mapper: Mapper of ``CommitteeItem``.
    :param connection: Connection of the flush.
    :param target: The item being deleted.
    """
    for table in ITEM_CHILDREN:
        _mark_all(connection, table, table.item_id, target.id)
    # Without the item the decisions are public, so the versions that name them show them (#800)
    _mark_all_where(
        connection,
        CommitteeBylawVersion,
        CommitteeBylawVersion.decision_id.in_(
            select(CommitteeDecision.id).where(CommitteeDecision.item_id == target.id)
        ),
    )


def _topic_deleted(mapper, connection, target: CommitteeTopic) -> None:  # noqa: ANN001
    """Numbers the items the database empties of this topic.

    :param mapper: Mapper of ``CommitteeTopic``.
    :param connection: Connection of the flush.
    :param target: The topic being deleted.
    """
    _mark_all(connection, CommitteeItem, CommitteeItem.topic_id, target.id)


def _decision_deleted(mapper, connection, target: CommitteeDecision) -> None:  # noqa: ANN001
    """Numbers the decisions the database empties of this replacement and the versions it adopted.

    :param mapper: Mapper of ``CommitteeDecision``.
    :param connection: Connection of the flush.
    :param target: The decision being deleted.
    """
    _mark_all(connection, CommitteeDecision, CommitteeDecision.replaced_by_id, target.id)
    # The database empties the decision of the versions it adopted (#800)
    _mark_all(connection, CommitteeBylawVersion, CommitteeBylawVersion.decision_id, target.id)


def _meeting_deleted(mapper, connection, target: CommitteeMeeting) -> None:  # noqa: ANN001
    """Numbers the meetings that named this one as their predecessor and the versions it adopted.

    The decisions of the meeting go with it (cascade) and the database empties the decision of
    the versions they adopted (#800) without a new number.

    :param mapper: Mapper of ``CommitteeMeeting``.
    :param connection: Connection of the flush.
    :param target: The meeting being deleted.
    """
    _mark_all(connection, CommitteeMeeting, CommitteeMeeting.previous_meeting_id, target.id)
    _mark_all_where(
        connection,
        CommitteeBylawVersion,
        CommitteeBylawVersion.decision_id.in_(
            select(CommitteeDecision.id).where(CommitteeDecision.meeting_id == target.id)
        ),
    )


def _confidentiality_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Tells the sync that an item or topic became confidential or public (#601).

    The sync delivers no confidential object. One that becomes confidential gets a deletion
    record for everybody, an item with the records of its decisions, tasks and documents: the
    flag of the item holds for them (``visibility.py``) but changes none of their rows. One that
    becomes public is numbered again, an item with its decisions, tasks and documents, so they
    reach the apps as changes. The closed minutes that name it travel again with either flip,
    without it or with it (#1087).

    :param mapper: Mapper of ``CommitteeItem`` or ``CommitteeTopic``.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    if not inspect(target).attrs.confidential.history.has_changes():
        return
    if target.confidential:
        _record(connection, type(target), target.group_id, target.id)
    _mark_minutes_naming(connection, target)
    if not isinstance(target, CommitteeItem):
        return
    for table in ITEM_CHILDREN:
        if target.confidential:
            ids = connection.execute(
                select(table.id).where(table.item_id == target.id).order_by(table.id)
            ).scalars()
            for object_id in list(ids):
                _record(connection, table, target.group_id, object_id)
        else:
            _mark_all(connection, table, table.item_id, target.id)
    # The decisions that were replaced by one of this item show the id of the replacement only
    # while it is public (``sync_api._decisions_out``), so they travel again with either flip
    replaced = select(CommitteeDecision.id).where(CommitteeDecision.item_id == target.id)
    older = connection.execute(
        select(CommitteeDecision.id)
        .where(CommitteeDecision.replaced_by_id.in_(replaced))
        .order_by(CommitteeDecision.id)
    ).scalars()
    for object_id in list(older):
        mark_changed(connection, CommitteeDecision, object_id)
    # The versions of regulations that name one of these decisions show it only while it is public
    _mark_all_where(
        connection,
        CommitteeBylawVersion,
        CommitteeBylawVersion.decision_id.in_(replaced),
    )


def _moved_to_confidential(mapper, connection, target) -> None:  # noqa: ANN001
    """Tells the sync that a decision, task or document moved to a confidential item (#601).

    The row keeps its flag-less data, so the app that holds it would keep it: it gets a deletion
    record. A move to a public item or off any item is an ordinary change (numbered by
    ``_numbered_on_update``), and so is a move from one confidential item to another, the app
    never had the row.

    :param mapper: Mapper of ``CommitteeDecision``, ``CommitteeTask`` or ``CommitteeDocument``.
    :param connection: Connection of the flush.
    :param target: The changed row.
    """
    history = inspect(target).attrs.item_id.history
    if not history.has_changes() or target.item_id is None:
        return
    if not _item_confidential(connection, target.item_id):
        return
    old_ids = [each for each in history.deleted if each is not None]
    if old_ids and _item_confidential(connection, old_ids[0]):
        return
    _record(connection, type(target), target.group_id, target.id)
    _mark_minutes_naming(connection, target)


def _mark_minutes_naming(connection: Connection, target: Base) -> None:
    """Numbers the meetings whose closed minutes name an object.

    :param connection: Connection of the flush.
    :param target: Item, topic, decision, task or document; an item counts with its decisions and
        tasks, which other minutes may name without it.
    """
    ids = [target.id]
    if isinstance(target, CommitteeItem):
        for table in (CommitteeDecision, CommitteeTask):
            ids += connection.execute(select(table.id).where(table.item_id == target.id)).scalars()
    _mark_all_where(
        connection,
        CommitteeMeeting,
        (CommitteeMeeting.group_id == target.group_id) & snapshot_names(ids),
    )


def _item_confidential(connection: Connection, item_id: uuid.UUID) -> bool:
    """Reads the flag of an item.

    :param connection: Connection of the flush.
    :param item_id: Id of the item.
    :return: ``True`` for a confidential item.
    """
    return bool(
        connection.execute(
            select(CommitteeItem.confidential).where(CommitteeItem.id == item_id)
        ).scalar()
    )


# Places where a member shows as a person: table, link to the membership and free-text name
PERSON_COLUMNS = (
    (CommitteeSeat, "membership_id", "name"),
    (CommitteeAttendance, "membership_id", "name"),
    (CommitteeMeeting, "chair_membership_id", "chair_name"),
    (CommitteeMeeting, "minutes_by_membership_id", "minutes_by_name"),
    (CommitteeTopic, "requested_by_membership_id", "requested_by_name"),
    (CommitteeTaskAssignee, "membership_id", "name"),
    (CommitteeSignature, "membership_id", "name"),
    (CommitteeElectionCandidate, "membership_id", "name"),
)


def _member_left(mapper, connection, target: Membership) -> None:  # noqa: ANN001
    """Keeps the name of a member who leaves the group where the minutes show them.

    The database would set the links to the membership to empty and the name would be lost; the
    tables allow a member or a name, never both, so the name is written in the same statement
    that empties the link. Rows that show a name are renumbered for the sync of the app.

    :param mapper: Mapper of ``Membership``.
    :param connection: Connection of the flush.
    :param target: The membership being deleted.
    """
    name = connection.execute(
        select(User.display_name).where(User.id == target.user_id)
    ).scalar_one_or_none()
    if name is None:
        return
    _renumber_responsible_topics(connection, target.id)
    for table, link, name_column in PERSON_COLUMNS:
        link_column = getattr(table, link)
        rows = list(
            connection.execute(select(table.id).where(link_column == target.id).order_by(table.id))
            .scalars()
            .all()
        )
        if not rows:
            continue
        connection.execute(
            update(table)
            .where(link_column == target.id)
            .values({link: None, name_column: name[:200]})
        )
        if table is CommitteeSignature:
            # The line keeps the name it was signed with, the checksum is made of it
            connection.execute(
                update(table)
                .where(table.id.in_(rows), table.signer_name != "")
                .values(name=table.signer_name)
            )
        for row_id in rows:
            if table is CommitteeAttendance:
                owner = connection.execute(
                    select(CommitteeAttendance.meeting_id).where(CommitteeAttendance.id == row_id)
                ).scalar_one()
                mark_changed(connection, CommitteeMeeting, owner)
            elif table is CommitteeTaskAssignee:
                owner = connection.execute(
                    select(CommitteeTaskAssignee.task_id).where(CommitteeTaskAssignee.id == row_id)
                ).scalar_one()
                mark_changed(connection, CommitteeTask, owner)
            elif table in NUMBERED:
                mark_changed(connection, table, row_id)


for _table in NUMBERED:
    event.listen(_table, "after_insert", _numbered_on_insert)
    event.listen(_table, "after_update", _numbered_on_update)
    event.listen(_table, "after_delete", _recorded_on_delete)
for _table in (CommitteeAttendance, CommitteeSection):
    event.listen(_table, "after_insert", _part_of_meeting_changed)
    event.listen(_table, "after_update", _part_of_meeting_changed)
    event.listen(_table, "after_delete", _part_of_meeting_changed)
event.listen(CommitteeTaskAssignee, "after_insert", _assignee_changed)
event.listen(CommitteeTaskAssignee, "after_update", _assignee_changed)
event.listen(CommitteeTaskAssignee, "after_delete", _assignee_changed)
for _event_name in ("after_insert", "after_update", "after_delete"):
    event.listen(CommitteeItemLink, _event_name, _item_link_changed)
for _event_name in ("after_insert", "after_update", "after_delete"):
    event.listen(CommitteeDecisionLink, _event_name, _decision_link_changed)
for _table in ITEM_CHILDREN:
    event.listen(_table, "after_update", _moved_to_confidential)
event.listen(CommitteeBylaw, "after_update", _bylaw_renamed)
event.listen(CommitteeBylaw, "before_delete", _bylaw_deleted)
event.listen(CommitteeBylawVersion, "after_update", _bylaw_version_left)
event.listen(CommitteeDecision, "after_update", _decision_moved)
event.listen(CommitteeItem, "after_update", _confidentiality_changed)
event.listen(CommitteeTopic, "after_update", _confidentiality_changed)
event.listen(CommitteeItem, "before_delete", _item_deleted)
event.listen(CommitteeTopic, "before_delete", _topic_deleted)
event.listen(CommitteeDecision, "before_delete", _decision_deleted)
event.listen(CommitteeMeeting, "before_delete", _meeting_deleted)
event.listen(Membership, "before_delete", _member_left)
for _event_name in ("after_insert", "after_delete"):
    event.listen(CommitteeRubricResponsible, _event_name, _rubric_responsible_changed)
    event.listen(CommitteeTopicResponsible, _event_name, _topic_responsible_changed)
