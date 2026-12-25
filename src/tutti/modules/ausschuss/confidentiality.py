# SPDX-License-Identifier: AGPL-3.0-or-later
"""Carries "vertraulich" between an agenda item and its topic (#1087).

Item and topic are two rows with the same content, each with a flag of its own. Setting one of them
confidential would leave the text readable at the other, in the topic store or on an agenda, so the
flag goes along in the same transaction. Taking it away does not: that makes text public, and
somebody has to decide it for each of the two. The exception are items in closed minutes. Nobody
can change them there, so they follow their topic both ways, back to what the minutes say.

The stored minutes stay as they are. ``visibility.visible_snapshot`` hides what is confidential
today in every version, and ``events.py`` sends the minutes that name it to the apps again.
"""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, undefer

from tutti.change_seq import lock_groups
from tutti.history.service import record_event
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTask,
    CommitteeTopic,
)
from tutti.modules.ausschuss.common import LOCKED_STATUSES, lock_by_id, lock_meeting
from tutti.modules.ausschuss.history import ITEM_KIND, TOPIC_KIND
from tutti.modules.ausschuss.visibility import snapshot_names, stored_names


def lock_affected(
    db: Session,
    group_id: uuid.UUID,
    *,
    topic_id: uuid.UUID | None = None,
    item_id: uuid.UUID | None = None,
) -> None:
    """Locks the meetings and the topic a change of the flag reaches, always in the same order.

    Those are the meetings with an item of the topic or with the item itself, and the closed ones
    whose minutes name them, their decisions or tasks. Call it before the first row is locked or
    changed: two people who flag two items of one topic would otherwise wait for each other. The
    group comes before all of them, as for every change of the committee (``events``).

    :param db: Database session.
    :param group_id: The group.
    :param topic_id: The topic, if there is one.
    :param item_id: The item, if the change starts there.
    """
    lock_groups(db, [group_id])
    given = {each for each in (topic_id, item_id) if each is not None}
    concerned = CommitteeItem.id.in_(given) | CommitteeItem.topic_id.in_(given)
    items = set(db.scalars(select(CommitteeItem.id).where(concerned)))
    ids = items | given
    for table in (CommitteeDecision, CommitteeTask):
        ids.update(db.scalars(select(table.id).where(table.item_id.in_(items))))
    holding = (
        select(CommitteeSection.meeting_id)
        .join(CommitteeItem, CommitteeItem.section_id == CommitteeSection.id)
        .where(CommitteeItem.id.in_(items))
    )
    meetings = db.scalars(
        select(CommitteeMeeting.id)
        .where(
            CommitteeMeeting.group_id == group_id,
            or_(CommitteeMeeting.id.in_(holding), snapshot_names(ids)),
        )
        .order_by(CommitteeMeeting.id)
    ).all()
    for meeting_id in meetings:
        lock_meeting(db, meeting_id)
    if topic_id is not None:
        db.execute(select(CommitteeTopic.id).where(CommitteeTopic.id == topic_id).with_for_update())


def _items_of_topic(
    db: Session, topic_id: uuid.UUID, confidential: bool
) -> list[tuple[CommitteeItem, CommitteeMeeting]]:
    """Locks and reads the items of a topic that carry a flag.

    :param db: Database session with the meetings of the topic locked.
    :param topic_id: The topic.
    :param confidential: The flag to look for.
    :return: Items with their meeting.
    """
    rows = db.execute(
        select(CommitteeItem, CommitteeMeeting)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
        .where(CommitteeItem.topic_id == topic_id, CommitteeItem.confidential.is_(confidential))
        .order_by(CommitteeItem.id)
        .with_for_update(of=CommitteeItem)
        .options(undefer(CommitteeMeeting.snapshot))
        .execution_options(populate_existing=True)
    ).tuples()
    return list(rows)


def _flag_item(
    db: Session, item: CommitteeItem, meeting: CommitteeMeeting, confidential: bool
) -> None:
    """Sets the flag of an item that follows, with its event.

    :param db: Database session, flushed.
    :param item: The locked item.
    :param meeting: Its meeting.
    :param confidential: The new flag, different from the old one.
    """
    item.confidential = confidential
    item.version = (item.version or 0) + 1
    db.flush()
    record_event(
        db,
        group_id=item.group_id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="updated",
        data={
            "changes": {"confidential": [not confidential, confidential]},
            "meeting": str(meeting.id),
        },
    )


def make_topic_confidential(db: Session, topic_id: uuid.UUID) -> None:
    """Sets a topic and all its items confidential, whichever is not yet.

    :param db: Database session after ``lock_affected``; flushed, not committed.
    :param topic_id: The topic.
    """
    topic = lock_by_id(db, CommitteeTopic, topic_id)
    if not topic.confidential:
        topic.confidential = True
        db.flush()
        record_event(
            db,
            group_id=topic.group_id,
            kind=TOPIC_KIND,
            object_id=topic.id,
            event="updated",
            data={"changes": {"confidential": [False, True]}},
        )
    for item, meeting in _items_of_topic(db, topic.id, False):
        _flag_item(db, item, meeting, True)


def open_closed_items(db: Session, topic_id: uuid.UUID) -> None:
    """Makes the items of a topic readable again in the closed minutes that have them as public.

    An item that was confidential when the minutes were closed stays confidential, and so does
    every item of open minutes, where somebody can change it.

    :param db: Database session after ``lock_affected``; flushed, not committed.
    :param topic_id: The topic, not confidential any more.
    """
    for item, meeting in _items_of_topic(db, topic_id, True):
        if meeting.status not in LOCKED_STATUSES:
            continue
        entries = (meeting.snapshot or {}).get("items", [])
        names = stored_names(db, item.group_id, item.id)
        if any(e.get("id") in names and not e.get("confidential") for e in entries):
            _flag_item(db, item, meeting, False)


def topic_stays_confidential(db: Session, item: CommitteeItem) -> bool:
    """Tells whether the topic of an item is still confidential, for the hint after opening it.

    :param db: Database session.
    :param item: The item somebody just made readable.
    :return: ``True`` when the item has a topic and that is confidential.
    """
    return bool(
        db.scalar(select(CommitteeTopic.confidential).where(CommitteeTopic.id == item.topic_id))
    )


def has_items(db: Session, topic: CommitteeTopic) -> bool:
    """Tells whether a topic has items in meetings, for the hint after opening it.

    :param db: Database session.
    :param topic: The topic somebody just made readable.
    :return: ``True`` when at least one item deals with the topic.
    """
    found = select(CommitteeItem.id).where(CommitteeItem.topic_id == topic.id).limit(1)
    return db.scalar(found) is not None
