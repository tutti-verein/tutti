# SPDX-License-Identifier: AGPL-3.0-or-later
"""Planning the agenda of a meeting (#594): order of sections and items, carrying items over.

``order_meeting`` sorts the sections and the items of a meeting in one call and may move items
into other sections. ``carry_over_candidates`` and ``carry_over`` take the open items of the
meeting before into a new one. An item that was carried over refers to the same topic of the
topic store as its origin (``CommitteeItem.topic_id``), so it is never offered twice; an item
without a topic gets one for that.

Confidential items are only seen by readers with the right (``visibility.py``): everything here
gets ``can_confidential`` and treats the others as if they did not exist.
"""

import uuid
from collections.abc import Sequence
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.common import CommitteeError, writable_meeting
from tutti.modules.ausschuss.history import ITEM_KIND, MEETING_KIND
from tutti.modules.ausschuss.items import ItemValues, create_item, topic_from_item
from tutti.modules.ausschuss.meetings import add_section
from tutti.modules.ausschuss.topics import change_topic_status
from tutti.modules.ausschuss.visibility import visible_items


class _HasId(Protocol):
    """Anything with an id, here sections and items."""

    id: uuid.UUID


def previous_meeting(
    db: Session, meeting: CommitteeMeeting, *, skip_imported: bool = False
) -> CommitteeMeeting | None:
    """Finds the meeting before a meeting: the latest earlier one that is not cancelled.

    Always looked up again, so a meeting planned later between two others counts
    (``previous_meeting_id`` is only a hint for readers of the API).

    :param db: Database session.
    :param meeting: The meeting.
    :param skip_imported: Pass over taken-over minutes (#603), for the carry-over of open items:
        old minutes from before Tutti carry nothing into a new meeting.
    :return: The meeting before, ``None`` for the first one.
    """
    query = select(CommitteeMeeting).where(
        CommitteeMeeting.group_id == meeting.group_id,
        CommitteeMeeting.id != meeting.id,
        CommitteeMeeting.day < meeting.day,
        CommitteeMeeting.status != MeetingStatus.CANCELLED,
    )
    if skip_imported:
        query = query.where(CommitteeMeeting.imported.is_(False))
    return db.scalar(
        query.order_by(
            CommitteeMeeting.day.desc(),
            CommitteeMeeting.created_at.desc(),
            CommitteeMeeting.id.desc(),
        ).limit(1)
    )


def carry_over_candidates(
    db: Session, meeting: CommitteeMeeting, *, can_confidential: bool
) -> list[CommitteeItem]:
    """Lists the open items of the meeting before that can be taken into a meeting.

    Not offered are items whose topic already is on the agenda of this meeting (they were carried
    over or scheduled from the topic store), and for readers without the right confidential items
    and those of a confidential topic: the new item would be confidential as well (#1087).

    :param db: Database session.
    :param meeting: The meeting that takes them over, loaded with ``loading.meeting_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Items with ``outcome`` ``open`` in the agenda order of the meeting before.
    """
    previous = previous_meeting(db, meeting, skip_imported=True)
    if previous is None or meeting.imported:
        return []
    taken = {
        item.topic_id for item in visible_items(db, meeting, True) if item.topic_id is not None
    }
    offered = [
        item
        for item in visible_items(db, previous, can_confidential)
        if item.outcome == ItemOutcome.OPEN and item.topic_id not in taken
    ]
    if can_confidential:
        return offered
    secret = set(
        db.scalars(
            select(CommitteeTopic.id).where(
                CommitteeTopic.id.in_([item.topic_id for item in offered if item.topic_id]),
                CommitteeTopic.confidential.is_(True),
            )
        )
    )
    return [item for item in offered if item.topic_id not in secret]


def _section_for(
    db: Session, group: Group, meeting: CommitteeMeeting, origin: CommitteeSection
) -> CommitteeSection:
    """Finds the section of a meeting an item goes into, or adds it.

    The section of the same rubric, else the one with the same name, else a new one at the end.

    :param db: Database session.
    :param group: Group of the committee.
    :param meeting: The meeting that takes the item over.
    :param origin: Section the item stood in.
    :return: The section.
    """
    sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    for section in sections:
        if origin.rubric_id is not None and section.rubric_id == origin.rubric_id:
            return section
    for section in sections:
        if section.name == origin.name:
            return section
    return add_section(
        db,
        group,
        meeting,
        rubric_id=origin.rubric_id,
        name=origin.name,
        blocks=tuple(origin.blocks),
    )


def _lock_topics_of(db: Session, item_ids: Sequence[uuid.UUID]) -> None:
    """Locks the topics of some items and reads both freshly, in a fixed order.

    Somebody may flag a topic confidential at the same moment; the new item has to follow it.

    :param db: Database session.
    :param item_ids: Ids of the items.
    """
    items = select(CommitteeItem.topic_id).where(CommitteeItem.id.in_(item_ids))
    for query in (
        select(CommitteeTopic)
        .where(CommitteeTopic.id.in_(items))
        .order_by(CommitteeTopic.id)
        .with_for_update(),
        select(CommitteeItem).where(CommitteeItem.id.in_(item_ids)),
    ):
        db.scalars(query.execution_options(populate_existing=True)).all()


def carry_over(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    item_ids: Sequence[uuid.UUID],
    *,
    can_confidential: bool,
) -> list[CommitteeItem]:
    """Takes chosen open items of the meeting before into a meeting.

    Each new item copies title, preparation and confidentiality, lands in the section of the same
    rubric (or name; a section is added if there is none) and refers to the topic of its origin.
    An origin without a topic gets one, ``scheduled``. The origin stays as it is and only gets the
    link, which also works when its minutes are closed: it is no change of the minutes.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting that takes them over.
    :param item_ids: Ids of the items to take, from ``carry_over_candidates``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The new items in the order of ``item_ids``, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when an id is listed twice or is not a candidate (an unknown id, a
        confidential one for a reader without the right and a taken one answer alike).
    """
    meeting = writable_meeting(db, meeting.id)
    if len(set(item_ids)) != len(item_ids):
        raise CommitteeError(_("Ein Punkt ist mehrfach genannt."), "item_ids")
    _lock_topics_of(db, item_ids)
    candidates = {
        item.id: item
        for item in carry_over_candidates(db, meeting, can_confidential=can_confidential)
    }
    unknown = [item_id for item_id in item_ids if item_id not in candidates]
    if unknown:
        raise CommitteeError(_("Dieser Punkt lässt sich nicht übernehmen."), "item_ids")
    created: list[CommitteeItem] = []
    for item_id in item_ids:
        origin = candidates[item_id]
        origin_section = db.get(CommitteeSection, origin.section_id)
        topic = db.get(CommitteeTopic, origin.topic_id) if origin.topic_id else None
        if topic is None:
            topic = topic_from_item(db, origin, origin_section, TopicStatus.SCHEDULED)  # type: ignore[arg-type]
            origin.topic_id = topic.id
        else:
            change_topic_status(db, topic, TopicStatus.SCHEDULED, "scheduled")
        section = _section_for(db, group, meeting, origin_section)  # type: ignore[arg-type]
        created.append(
            create_item(
                db,
                group,
                section,
                ItemValues(
                    title=origin.title,
                    preparation=origin.preparation,
                    confidential=origin.confidential or topic.confidential,
                ),
                topic=topic,
            )
        )
    db.flush()
    return created


def _merge_order(current: list, wanted: list, removed: set[uuid.UUID]) -> list:
    """Puts the wanted objects into the places they take, the others keep theirs.

    The listed objects fill the places that listed objects held in ``current`` (and the places
    after them for objects that come from elsewhere); every other object keeps its place, so
    objects the caller does not know about (confidential items) do not move. Once the listed
    objects are used up (some left the list), the remaining fixed objects follow as they are.

    :param current: Objects now in the list, in order.
    :param wanted: Objects in the order they are to take.
    :param removed: Ids of objects that leave the list (moved elsewhere).
    :return: The new order.
    """
    wanted_ids = {each.id for each in wanted}
    fixed = [
        (index, each)
        for index, each in enumerate(current)
        if each.id not in wanted_ids and each.id not in removed
    ]
    result: list = []
    taken = 0
    kept = 0
    while kept < len(fixed) or taken < len(wanted):
        fixed_is_due = kept < len(fixed) and (fixed[kept][0] <= len(result) or taken >= len(wanted))
        if fixed_is_due:
            result.append(fixed[kept][1])
            kept += 1
            continue
        result.append(wanted[taken])
        taken += 1
    return result


def order_meeting(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    *,
    sections: Sequence[uuid.UUID] | None = None,
    items: dict[uuid.UUID, Sequence[uuid.UUID]] | None = None,
    can_confidential: bool,
) -> None:
    """Sorts the sections and the items of a meeting in one call.

    ``sections`` lists section ids in the wanted order; sections not listed keep their places.
    ``items`` maps a section id to the item ids it is to hold, in order: an item listed under
    another section moves there (its history says so), items of the section that are not listed
    stay where they are. Items that change section or place get their version counted up. The
    history of the meeting gets ``ordered`` only when the order of the sections changed; items
    that moved show ``moved`` at the item.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param sections: Section ids in the wanted order.
    :param items: Item ids by section id.
    :param can_confidential: Whether the reader holds the right for confidential items; items
        they may not see are unknown ids.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when an id is listed twice.
    :raises LookupError: for an id that is not a section or visible item of this meeting.
    """
    meeting = writable_meeting(db, meeting.id)
    all_sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    by_section = {section.id: section for section in all_sections}
    visible = {item.id: item for item in visible_items(db, meeting, can_confidential)}
    items = items or {}
    listed = [item_id for ids in items.values() for item_id in ids]
    for field, named in (("sections", sections or ()), ("items", listed)):
        if len(set(named)) != len(named):
            raise CommitteeError(_("Ein Eintrag ist mehrfach genannt."), field)
    if any(section_id not in by_section for section_id in (*(sections or ()), *items)):
        raise LookupError("section")
    if any(item_id not in visible for item_id in listed):
        raise LookupError("item")

    sections_changed = _order_sections(all_sections, sections)
    _order_items(db, meeting, by_section, visible, items)
    db.flush()
    if sections_changed:
        record_event(
            db,
            group_id=group.id,
            kind=MEETING_KIND,
            object_id=meeting.id,
            event="ordered",
            data={"sections": [section.name for section in sorted(all_sections, key=_place)]},
        )


def _place(section: CommitteeSection) -> int:
    """Gives the place of a section for sorting.

    :param section: The section.
    :return: Its position.
    """
    return section.position


def _order_sections(
    all_sections: list[CommitteeSection], wanted: Sequence[uuid.UUID] | None
) -> bool:
    """Writes the new order of the sections.

    :param all_sections: Sections of the meeting in their current order.
    :param wanted: Ids in the wanted order, or none.
    :return: ``True`` when a position changed.
    """
    if not wanted:
        return False
    by_id = {section.id: section for section in all_sections}
    new = _merge_order(all_sections, [by_id[section_id] for section_id in wanted], set())
    changed = False
    for position, section in enumerate(new):
        if section.position != position:
            section.position = position
            changed = True
    return changed


def _order_items(
    db: Session,
    meeting: CommitteeMeeting,
    by_section: dict[uuid.UUID, CommitteeSection],
    visible: dict[uuid.UUID, CommitteeItem],
    wanted: dict[uuid.UUID, Sequence[uuid.UUID]],
) -> list[CommitteeItem]:
    """Writes the new order of the items.

    :param db: Database session.
    :param meeting: The locked meeting.
    :param by_section: Sections of the meeting by id.
    :param visible: Items the caller sees by id.
    :param wanted: Item ids by section id as the caller sent them.
    :return: The items that changed section or place.
    """
    if not wanted:
        return []
    target = {item_id: section_id for section_id, ids in wanted.items() for item_id in ids}
    affected = set(wanted) | {visible[item_id].section_id for item_id in target}
    changed: list[CommitteeItem] = []
    for section_id in sorted(affected, key=lambda each: by_section[each].position):
        current = list(
            db.scalars(
                select(CommitteeItem)
                .where(CommitteeItem.section_id == section_id)
                .order_by(CommitteeItem.position, CommitteeItem.id)
            )
        )
        removed = {item_id for item_id, where in target.items() if where != section_id}
        new = _merge_order(
            current, [visible[item_id] for item_id in wanted.get(section_id, ())], removed
        )
        if [item.id for item in new] == [item.id for item in current if item.id not in removed]:
            continue
        for position, item in enumerate(new):
            origin = by_section[item.section_id]
            if item.section_id == section_id and item.position == position:
                continue
            old_place = (origin.name, item.position)
            item.section_id = section_id
            item.position = position
            item.version = (item.version or 0) + 1
            changed.append(item)
            if origin.id != section_id:
                db.flush()
                record_event(
                    db,
                    group_id=item.group_id,
                    kind=ITEM_KIND,
                    object_id=item.id,
                    event="moved",
                    data={
                        "section": [old_place[0], by_section[section_id].name],
                        "position": [old_place[1], position],
                        "meeting": str(meeting.id),
                    },
                )
    return changed
