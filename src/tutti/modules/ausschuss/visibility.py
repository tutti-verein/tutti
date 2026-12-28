# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who sees which committee objects (#592): the one place confidentiality is decided.

``confidential`` on an item holds for the item with its decisions, tasks, documents and history
(decision of the issue: the filter sits in one place, never in routes or templates). A document
of the meeting itself can be confidential on its own (``CommitteeDocument.confidential``, #603,
the original of a taken-over minute); ``document_visible`` joins both flags. Everything
that lists or loads those objects asks this file, passing whether the reader holds the right for
confidential items (``access.CONFIDENTIAL``, ``ctx.can(...)`` in the route). A decision, task or
document without an item is never confidential (a document only by its own flag); the services
refuse to delete a confidential item that still has any of them, so none can slip out of the
filter. A topic has a flag of its own.
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from datetime import date
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    cast,
    exists,
    func,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.orm import Session, aliased

from tutti.models import (
    BylawStatus,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeDocument,
    CommitteeItem,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeStoredId,
    CommitteeTask,
    CommitteeTaskStatus,
    CommitteeTopic,
    Group,
    MeetingStatus,
    ObjectEvent,
    TopicStatus,
)


def may_see(confidential: bool, can_confidential: bool) -> bool:
    """Decides whether a reader sees an object flagged or not flagged confidential.

    :param confidential: Whether the object is confidential.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: ``True`` when the reader may see it.
    """
    return can_confidential or not confidential


def item_visible(can_confidential: bool) -> ColumnElement[bool]:
    """Builds the condition on ``CommitteeItem`` rows, joined or not, a reader may see.

    A missing item (outer join without a match) counts as not confidential.

    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: SQL condition.
    """
    if can_confidential:
        return true()
    return func.coalesce(CommitteeItem.confidential, False).is_(False)


def document_visible(can_confidential: bool) -> ColumnElement[bool]:
    """Builds the condition on ``CommitteeDocument`` rows a reader may see (#603).

    A document is confidential by the flag of its item (outer-joined ``CommitteeItem``) or by its
    own flag; the caller joins ``CommitteeItem`` on ``CommitteeDocument.item_id``.

    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: SQL condition.
    """
    if can_confidential:
        return true()
    return and_(item_visible(False), CommitteeDocument.confidential.is_(False))


def visible_items(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeItem]:
    """Lists the agenda items of a meeting a reader may see, in agenda order.

    :param db: Database session.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Items by section position and item position.
    """
    return list(
        db.scalars(
            select(CommitteeItem)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .where(CommitteeSection.meeting_id == meeting.id, item_visible(can_confidential))
            .order_by(CommitteeSection.position, CommitteeItem.position, CommitteeItem.id)
        )
    )


def next_open_item(
    db: Session, meeting: CommitteeMeeting, current: CommitteeItem, can_confidential: bool
) -> CommitteeItem | None:
    """Finds the item after ``current`` that has no result yet, for "Speichern und weiter" (#946).

    :param db: Database session.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param current: The item just saved.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The next visible item without a result; the plain next one when all later items have
        one; ``None`` after the last item.
    """
    items = visible_items(db, meeting, can_confidential)
    try:
        index = [item.id for item in items].index(current.id)
    except ValueError:
        return None
    later = items[index + 1 :]
    return next((item for item in later if not item.result), later[0] if later else None)


def item_numbers(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> dict[uuid.UUID, int]:
    """Numbers the agenda items a reader sees, from 1 in agenda order.

    Confidential items count for nobody without the right: the numbers a reader sees have no
    gap, and a number does not tell that an item is missing.

    :param db: Database session.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Number by item id, only for the visible items.
    """
    return {
        item.id: number
        for number, item in enumerate(visible_items(db, meeting, can_confidential), start=1)
    }


def item_counts(db: Session, group: Group, can_confidential: bool) -> dict[uuid.UUID, int]:
    """Counts the agenda items a reader sees for every meeting of a group in one query.

    :param db: Database session.
    :param group: Group of the committee.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Number of visible items by meeting id; meetings without any are missing.
    """
    rows = db.execute(
        select(CommitteeSection.meeting_id, func.count(CommitteeItem.id))
        .join(CommitteeItem, CommitteeItem.section_id == CommitteeSection.id)
        .where(CommitteeSection.group_id == group.id, item_visible(can_confidential))
        .group_by(CommitteeSection.meeting_id)
    )
    return {meeting_id: count for meeting_id, count in rows}


# Statuses of a version of a regulation the offline sync delivers (#800); the same as
# ``bylaws.PUBLIC_STATUSES``, which this file may not import
SYNCED_BYLAW_STATUSES = (BylawStatus.IN_FORCE, BylawStatus.SUPERSEDED)


def public_only(query: Select[Any], table: type) -> Select[Any]:
    """Restricts a query on one table of the committee to the rows the offline sync delivers (#601).

    For the offline sync, which never delivers confidential objects, not even to readers with
    ``ausschuss.vertraulich``: an item and a topic by their own flag, a decision, task or document
    by the flag of its item (one without an item is public), a document also by its own flag.
    A version of a regulation travels once it is in force or superseded (#800): drafts and adopted
    versions are for the maintainers only. Other tables pass unchanged.

    :param query: Select statement whose from-clause is ``table``.
    :param table: ``CommitteeItem``, ``CommitteeTopic``, ``CommitteeDecision``,
        ``CommitteeTask``, ``CommitteeDocument`` or ``CommitteeBylawVersion``.
    :return: The query with the condition; an outer join of ``CommitteeItem`` is added for the
        decisions, tasks and documents.
    """
    if table in (CommitteeItem, CommitteeTopic):
        return query.where(table.confidential.is_(False))
    if table is CommitteeBylawVersion:
        return query.where(CommitteeBylawVersion.status.in_(SYNCED_BYLAW_STATUSES))
    if table is CommitteeDocument:
        return query.outerjoin(CommitteeItem, CommitteeItem.id == table.item_id).where(
            document_visible(False)
        )
    if table in (CommitteeDecision, CommitteeTask):
        return query.outerjoin(CommitteeItem, CommitteeItem.id == table.item_id).where(
            item_visible(False)
        )
    return query


def item_query(group: Group, can_confidential: bool) -> Select[tuple[CommitteeItem]]:
    """Starts a query for the agenda items of a group a reader may see (#600).

    The one place that leaves out confidential items for the search and the overview: every list,
    count and hit of items across meetings builds on it. ``CommitteeSection`` and
    ``CommitteeMeeting`` are joined, so callers may add conditions, columns and ordering.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The query, not ordered.
    """
    return (
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
        .where(CommitteeItem.group_id == group.id, item_visible(can_confidential))
    )


def topic_query(group: Group, can_confidential: bool) -> Select[tuple[CommitteeTopic]]:
    """Starts a query for the topics of the topic store of a group a reader may see (#600).

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The query, not ordered.
    """
    query = select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)
    if not can_confidential:
        query = query.where(CommitteeTopic.confidential.is_(False))
    return query


def not_open_import() -> ColumnElement[bool]:
    """Builds the condition that a task is not an open task of taken-over minutes (#603).

    Taken-over minutes (``CommitteeMeeting.imported``) are history: their tasks never count as
    open, overdue or due, not in a list, a count, "Für mich", the overview or the statistics,
    even while the minutes are still a draft. Tasks that are done or dropped always pass.

    :return: SQL condition on ``CommitteeTask``.
    """
    # An alias, so the subquery is no part of a query that has the meeting joined already
    taken_over = aliased(CommitteeMeeting)
    return or_(
        CommitteeTask.status.notin_((CommitteeTaskStatus.OPEN, CommitteeTaskStatus.IN_PROGRESS)),
        ~exists().where(taken_over.id == CommitteeTask.meeting_id, taken_over.imported.is_(True)),
    )


def task_query(
    group: Group, can_confidential: bool, *, with_imported: bool = False
) -> Select[tuple[CommitteeTask]]:
    """Starts a query for the tasks of a group a reader may see (#597).

    The one place that leaves out the tasks of confidential items: every list, count and export
    of tasks builds on it. The query selects ``CommitteeTask`` and has ``CommitteeItem`` joined
    (outer), so callers may add conditions and ordering.

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param with_imported: Also the open tasks of taken-over minutes (``not_open_import``), only
        for a list of one meeting.
    :return: The query, not ordered.
    """
    query = (
        select(CommitteeTask)
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeTask.item_id)
        .where(CommitteeTask.group_id == group.id, item_visible(can_confidential))
    )
    if with_imported:
        return query
    return query.where(not_open_import())


def decision_query(group: Group, can_confidential: bool) -> Select[tuple[CommitteeDecision]]:
    """Starts a query for the decisions of a group a reader may see (#597).

    Like ``task_query``: the decisions of confidential items are left out for a reader without
    the right, in every list, count and export. ``CommitteeItem`` is joined (outer).

    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The query, not ordered.
    """
    return (
        select(CommitteeDecision)
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeDecision.item_id)
        .where(CommitteeDecision.group_id == group.id, item_visible(can_confidential))
    )


def visible_decisions(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeDecision]:
    """Lists the decisions of a meeting a reader may see.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Decisions by number.
    """
    return list(
        db.scalars(
            select(CommitteeDecision)
            .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeDecision.item_id)
            .where(CommitteeDecision.meeting_id == meeting.id, item_visible(can_confidential))
            .order_by(
                CommitteeDecision.year,
                CommitteeDecision.number.is_(None),
                CommitteeDecision.number,
                CommitteeDecision.created_at,
                CommitteeDecision.id,
            )
        )
    )


def visible_tasks(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeTask]:
    """Lists the tasks of a meeting a reader may see.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Tasks by creation.
    """
    return list(
        db.scalars(
            select(CommitteeTask)
            .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeTask.item_id)
            .where(CommitteeTask.meeting_id == meeting.id, item_visible(can_confidential))
            .order_by(CommitteeTask.created_at, CommitteeTask.id)
        )
    )


def visible_group_tasks(
    db: Session, group: Group, can_confidential: bool, *, only_active: bool = True
) -> list[CommitteeTask]:
    """Lists the tasks of all meetings of a group a reader may see (the list of open tasks).

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param only_active: Only open tasks and tasks in progress.
    :return: Tasks by due day (those without a day last), then creation.
    """
    query = (
        select(CommitteeTask)
        .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeTask.item_id)
        .where(
            CommitteeTask.group_id == group.id,
            item_visible(can_confidential),
            not_open_import(),
        )
    )
    if only_active:
        query = query.where(CommitteeTask.status.in_(("open", "in_progress")))
    return list(
        db.scalars(
            query.order_by(
                CommitteeTask.due_on.is_(None),
                CommitteeTask.due_on,
                CommitteeTask.created_at,
                CommitteeTask.id,
            )
        )
    )


def visible_documents(
    db: Session, meeting: CommitteeMeeting, can_confidential: bool
) -> list[CommitteeDocument]:
    """Lists the documents of a meeting a reader may see.

    :param db: Database session.
    :param meeting: The meeting.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Documents by creation.
    """
    return list(
        db.scalars(
            select(CommitteeDocument)
            .outerjoin(CommitteeItem, CommitteeItem.id == CommitteeDocument.item_id)
            .where(CommitteeDocument.meeting_id == meeting.id, document_visible(can_confidential))
            .order_by(CommitteeDocument.created_at, CommitteeDocument.id)
        )
    )


def visible_links(
    db: Session, items: CommitteeItem | Iterable[CommitteeItem], can_confidential: bool
) -> list[CommitteeItemLink]:
    """Lists the links of one or several items a reader may see.

    The links of a confidential item are confidential with it.

    :param db: Database session.
    :param items: An item or several items.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Links by item, kind and label.
    """
    wanted = [items] if isinstance(items, CommitteeItem) else list(items)
    if not wanted:
        return []
    return list(
        db.scalars(
            select(CommitteeItemLink)
            .join(CommitteeItem, CommitteeItem.id == CommitteeItemLink.item_id)
            .where(
                CommitteeItemLink.item_id.in_([item.id for item in wanted]),
                item_visible(can_confidential),
            )
            .order_by(
                CommitteeItemLink.item_id,
                CommitteeItemLink.kind,
                CommitteeItemLink.label,
                CommitteeItemLink.id,
            )
        )
    )


def visible_topics(
    db: Session,
    group: Group,
    can_confidential: bool,
    *,
    statuses: tuple[str, ...] | None = None,
    rubric_id: uuid.UUID | None = None,
    wanted_from: date | None = None,
    wanted_before: date | None = None,
) -> list[CommitteeTopic]:
    """Lists the topics of the topic store a reader may see.

    The one place that leaves out confidential topics: the lists, the suggestions for a meeting
    and the API build on it.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param statuses: Only topics in these statuses, all when left out.
    :param rubric_id: Only topics of this rubric.
    :param wanted_from: Only topics wanted for this day or later (topics without a wish drop out).
    :param wanted_before: Only topics wanted for a day before this one (like ``wanted_from``).
    :return: Topics by wanted day (those without one last), then creation.
    """
    query = select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)
    if not can_confidential:
        query = query.where(CommitteeTopic.confidential.is_(False))
    if statuses is not None:
        query = query.where(CommitteeTopic.status.in_(statuses))
    if rubric_id is not None:
        query = query.where(CommitteeTopic.rubric_id == rubric_id)
    if wanted_from is not None:
        query = query.where(CommitteeTopic.wanted_for >= wanted_from)
    if wanted_before is not None:
        query = query.where(CommitteeTopic.wanted_for < wanted_before)
    query = query.order_by(
        CommitteeTopic.wanted_for.is_(None),
        CommitteeTopic.wanted_for,
        CommitteeTopic.created_at,
        CommitteeTopic.id,
    )
    return list(db.scalars(query))


def topic_counts(db: Session, group: Group, can_confidential: bool) -> dict[TopicStatus, int]:
    """Counts the topics a reader may see by status, with one query.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Number of topics by status; a status without a topic is missing.
    """
    query = (
        select(CommitteeTopic.status, func.count())
        .where(CommitteeTopic.group_id == group.id)
        .group_by(CommitteeTopic.status)
    )
    if not can_confidential:
        query = query.where(CommitteeTopic.confidential.is_(False))
    return {status: count for status, count in db.execute(query)}


def visible_topic_ids(
    db: Session, group: Group, topic_ids: Iterable[uuid.UUID], can_confidential: bool
) -> set[uuid.UUID]:
    """Picks the topics among some ids that a reader may see, e.g. to link them from an item.

    :param db: Database session.
    :param group: The group.
    :param topic_ids: Ids to check, may be empty.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The ids of topics of the group the reader sees.
    """
    ids = set(topic_ids)
    if not ids:
        return set()
    query = select(CommitteeTopic.id).where(
        CommitteeTopic.group_id == group.id, CommitteeTopic.id.in_(ids)
    )
    if not can_confidential:
        query = query.where(CommitteeTopic.confidential.is_(False))
    return set(db.scalars(query))


def topic_items(
    db: Session, topic: CommitteeTopic, can_confidential: bool
) -> list[tuple[CommitteeItem, CommitteeSection, CommitteeMeeting]]:
    """Lists the agenda items that dealt with a topic, newest meeting first.

    Items of cancelled meetings are left out (the meeting did not take place), and so are
    confidential items for a reader without the right.

    :param db: Database session.
    :param topic: The topic, loaded with ``loading.topic_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Item, section and meeting, by day of the meeting descending, then the agenda order.
    """
    rows = db.execute(
        select(CommitteeItem, CommitteeSection, CommitteeMeeting)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
        .where(
            CommitteeItem.topic_id == topic.id,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
            item_visible(can_confidential),
        )
        .order_by(
            CommitteeMeeting.day.desc(),
            CommitteeMeeting.created_at.desc(),
            CommitteeSection.position,
            CommitteeItem.position,
            CommitteeItem.id,
        )
    )
    return [(item, section, meeting) for item, section, meeting in rows]


def confidential_object_ids(db: Session, group_id: uuid.UUID) -> set[uuid.UUID]:
    """Collects the ids whose history a reader without the right must not see.

    For the history pages and stored snapshots: items, topics and the decisions and tasks of
    items flagged confidential. What was confidential when it was deleted counts too: stored
    minutes still name it, and its ``deleted`` event says so (all but items since #1087). Imported
    minutes name the ids of the installation they come from, those are among the ids too (#1118).

    :param db: Database session.
    :param group_id: The group.
    :return: Ids of confidential items, topics, decisions and tasks.
    """
    # history.py reads this module through quorum.py and events.py
    from tutti.modules.ausschuss.history import DECISION_KIND, ITEM_KIND, TASK_KIND, TOPIC_KIND

    confidential_items = select(CommitteeItem.id).where(
        CommitteeItem.group_id == group_id, CommitteeItem.confidential.is_(True)
    )
    # One query, the sync asks for it on every page with closed minutes
    ids = union_all(
        select(ObjectEvent.object_id).where(
            ObjectEvent.group_id == group_id,
            ObjectEvent.kind.in_((ITEM_KIND, TOPIC_KIND, DECISION_KIND, TASK_KIND)),
            ObjectEvent.event == "deleted",
            ObjectEvent.data.contains({"confidential": True}),
        ),
        confidential_items,
        select(CommitteeTopic.id).where(
            CommitteeTopic.group_id == group_id, CommitteeTopic.confidential.is_(True)
        ),
        select(CommitteeDecision.id).where(
            CommitteeDecision.group_id == group_id,
            CommitteeDecision.item_id.in_(confidential_items),
        ),
        select(CommitteeTask.id).where(
            CommitteeTask.group_id == group_id, CommitteeTask.item_id.in_(confidential_items)
        ),
    ).cte("confidential")
    stored = select(CommitteeStoredId.stored_id).where(
        CommitteeStoredId.group_id == group_id,
        or_(
            CommitteeStoredId.object_id.is_(None),
            CommitteeStoredId.object_id.in_(select(ids.c[0])),
        ),
    )
    return set(db.scalars(union_all(select(ids.c[0]), stored)))


def snapshot_names(object_ids: Iterable[uuid.UUID]) -> ColumnElement[bool]:
    """Builds the condition for meetings whose stored minutes name one of some objects.

    :param object_ids: Ids of items, topics, decisions or tasks.
    :return: Condition on ``CommitteeMeeting``; minutes that are not closed never meet it. Imported
        minutes meet it when they name the object by its former id (#1118).
    """
    wanted = list(object_ids)
    text = cast(CommitteeMeeting.snapshot, Text)
    imported = exists().where(
        CommitteeStoredId.group_id == CommitteeMeeting.group_id,
        CommitteeStoredId.object_id.in_(wanted),
        text.contains(cast(CommitteeStoredId.stored_id, Text)),
    )
    return or_(imported, *(text.contains(str(object_id)) for object_id in wanted))


def stored_names(db: Session, group_id: uuid.UUID, object_id: uuid.UUID) -> set[str]:
    """Lists the ids by which stored minutes of a group may name an object.

    :param db: Database session.
    :param group_id: The group.
    :param object_id: Id of an item, topic, decision or task.
    :return: Its id and, for an imported object, its former ones, as text.
    """
    former = db.scalars(
        select(CommitteeStoredId.stored_id).where(
            CommitteeStoredId.group_id == group_id, CommitteeStoredId.object_id == object_id
        )
    )
    return {str(object_id), *(str(each) for each in former)}


def visible_snapshot(
    snapshot: dict[str, Any] | None,
    can_confidential: bool,
    confidential_now: Collection[uuid.UUID] = (),
) -> dict[str, Any]:
    """Takes the confidential entries out of the snapshot of a closed meeting for a reader.

    The snapshot keeps them (its checksum covers them); every list entry that carries
    ``"confidential": true`` is left out here, and so is one that became confidential since, or
    hangs at an item or decision that did (#1087).

    :param snapshot: ``CommitteeMeeting.snapshot``, ``None`` before the meeting was closed.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param confidential_now: Ids of what is confidential today, ``confidential_object_ids``.
    :return: A copy without confidential entries; the unchanged copy for a reader with the right.
    """
    if not snapshot:
        return {}
    if can_confidential:
        return dict(snapshot)
    hidden = {str(each) for each in confidential_now}
    return {
        key: (
            [entry for entry in value if not _is_confidential(entry, hidden)]
            if isinstance(value, list)
            else value
        )
        for key, value in snapshot.items()
    }


def leaves_items_out(
    snapshot: dict[str, Any] | None,
    can_confidential: bool,
    confidential_now: Collection[uuid.UUID] = (),
) -> bool:
    """Tells whether a reader gets fewer items of closed minutes than were stored (#1360).

    For whoever signs: the page to sign and the API say that the minutes hold more than they show,
    never how much or what.

    :param snapshot: ``CommitteeMeeting.snapshot``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param confidential_now: Ids of what is confidential today, ``confidential_object_ids``.
    :return: ``True`` when at least one confidential item is left out.
    """
    shown = visible_snapshot(snapshot, can_confidential, confidential_now)
    return len(shown.get("items", [])) < len((snapshot or {}).get("items", []))


def current_topics(
    db: Session,
    group_id: uuid.UUID,
    lists: Sequence[list[dict[str, Any]]],
    can_confidential: bool,
) -> list[list[dict[str, Any]]]:
    """Keeps the topics of snapshot lists that are there and visible to the reader today (#795).

    The snapshot keeps ``confidential`` as it was when the minutes were closed (its checksum
    covers it, #756); a topic flagged confidential or deleted since must not show to a reader
    without the right. A topic id of another group (a snapshot is data, not trusted) counts as
    not there. One query for all lists together.

    :param db: Database session.
    :param group_id: Group of the meeting; only its topics count.
    :param lists: ``deferred_topics`` and ``wanted_topics`` of a snapshot or document.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: One list per input list with the entries whose topic is there and visible now, in
        their order; entries without a readable ``id`` are dropped as they cannot be checked. An
        entry of imported minutes carries the ``id`` the topic has here (#1118).
    """
    parsed: list[list[tuple[dict[str, Any], uuid.UUID | None]]] = []
    wanted: set[uuid.UUID] = set()
    for entries in lists:
        row: list[tuple[dict[str, Any], uuid.UUID | None]] = []
        for entry in entries:
            try:
                topic_id: uuid.UUID | None = uuid.UUID(str(entry.get("id")))
            except ValueError:
                topic_id = None
            if topic_id is not None:
                wanted.add(topic_id)
            row.append((entry, topic_id))
        parsed.append(row)
    visible: dict[uuid.UUID | None, uuid.UUID] = {}
    if wanted:
        readable = (
            CommitteeTopic.group_id == group_id,
            true() if can_confidential else CommitteeTopic.confidential.is_(False),
        )
        named = union_all(
            select(CommitteeTopic.id.label("stored_id"), CommitteeTopic.id.label("topic_id")).where(
                CommitteeTopic.id.in_(wanted), *readable
            ),
            select(CommitteeStoredId.stored_id, CommitteeTopic.id)
            .join(CommitteeTopic, CommitteeTopic.id == CommitteeStoredId.object_id)
            .where(
                CommitteeStoredId.group_id == group_id,
                CommitteeStoredId.stored_id.in_(wanted),
                *readable,
            ),
        )
        visible = {row.stored_id: row.topic_id for row in db.execute(named)}
    return [
        [{**entry, "id": str(visible[topic_id])} for entry, topic_id in row if topic_id in visible]
        for row in parsed
    ]


def _is_confidential(entry: Any, hidden: Collection[str]) -> bool:
    """Tells whether an entry of a snapshot list is confidential, then or today.

    :param entry: Entry of a list in the snapshot.
    :param hidden: Ids of what is confidential today.
    :return: ``True`` for a mapping with ``confidential`` set, or one that is or belongs to
        something of ``hidden``.
    """
    return isinstance(entry, dict) and (
        bool(entry.get("confidential"))
        or any(str(entry.get(key)) in hidden for key in ("id", "item_id", "decision_id"))
    )
