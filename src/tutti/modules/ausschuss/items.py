# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules for the agenda items of a meeting (#592): create, change, move, postpone, delete.

An item carries two texts, the preparation written before the meeting and the result added in it.
Every change counts ``version`` up; whoever changes an item sends the version they saw, a
different one raises ``ItemConflict`` (like ``PlanningShift``). Items of a closed meeting
(``signing`` or ``final``) are read-only. An item may refer to a topic of the topic store:
scheduling a topic (``schedule_topic``) creates the item and sets the topic ``scheduled``,
postponing the item (``defer_item``) sets the item ``deferred`` and the topic ``deferred``.

``confidential`` holds for the item with its decisions, tasks, documents and history
(``visibility.py``). A confidential item with decisions, tasks or documents cannot be deleted:
the database would empty their item and with it their confidentiality. Setting it goes on to the
topic of the item and back (``confidentiality.py``).
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import and_, not_, select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CommitteeDecision,
    CommitteeDocument,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTask,
    CommitteeTemplateSection,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    ItemConflict,
    changes_of,
    lock_by_id,
    required_text,
    text_or_none,
    values_of,
    writable_meeting,
)
from tutti.modules.ausschuss.confidentiality import lock_affected, make_topic_confidential
from tutti.modules.ausschuss.history import ITEM_FIELDS, ITEM_KIND, TOPIC_KIND
from tutti.modules.ausschuss.topics import (
    change_topic_status,
    release_topic_if_unused,
)
from tutti.modules.ausschuss.visibility import may_see


@dataclass(frozen=True)
class ItemValues:
    """What is entered for an agenda item.

    :param title: Short title.
    :param preparation: Markdown text written before the meeting; left out on a new item, the
        text preset of the template section is taken.
    :param result: Markdown text added in the meeting.
    :param confidential: Whether only readers with the right for confidential items see it.
    """

    title: str
    preparation: str | None = None
    result: str | None = None
    confidential: bool = False


def _lock_item(db: Session, item: CommitteeItem, version: int | None) -> CommitteeItem:
    """Locks an item for the change and checks the version the caller saw.

    :param db: Database session.
    :param item: The item.
    :param version: Version the caller saw, ``None`` skips the check (e.g. the API without one).
    :return: The item, freshly read and locked until the commit.
    :raises ItemConflict: when the version differs.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    locked = lock_by_id(db, CommitteeItem, item.id)
    if version is not None and locked.version != version:
        raise ItemConflict(locked)
    return locked


def _writable_item(
    db: Session, item: CommitteeItem, version: int | None
) -> tuple[CommitteeItem, CommitteeSection, CommitteeMeeting]:
    """Locks the meeting of an item, checks it is writable, then locks the item.

    :param db: Database session.
    :param item: The item.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The locked item, its section and its locked meeting.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when the version differs.
    """
    section = db.get(CommitteeSection, item.section_id)
    meeting = writable_meeting(db, section.meeting_id)  # type: ignore[union-attr]
    return _lock_item(db, item, version), section, meeting  # type: ignore[return-value]


def _bump(item: CommitteeItem) -> None:
    """Raises the version of an item after a change.

    :param item: The item.
    """
    item.version = (item.version or 0) + 1


def _item_data(item: CommitteeItem, meeting_id: uuid.UUID) -> dict:
    """Builds the details of an event of an item.

    :param item: The item.
    :param meeting_id: Its meeting; the ``deleted`` event names it so the history can go with it.
    :return: Fields of the item and the meeting.
    """
    return {**values_of(item, ITEM_FIELDS), "meeting": str(meeting_id)}


def _preset(db: Session, meeting: CommitteeMeeting, section: CommitteeSection) -> str | None:
    """Looks up the text preset the template gave the rubric of a section.

    :param db: Database session.
    :param meeting: The meeting, with its template.
    :param section: The section.
    :return: The preset, ``None`` without template, rubric or preset.
    """
    if meeting.template_id is None or section.rubric_id is None:
        return None
    return db.scalar(
        select(CommitteeTemplateSection.preset).where(
            CommitteeTemplateSection.template_id == meeting.template_id,
            CommitteeTemplateSection.rubric_id == section.rubric_id,
        )
    )


def _next_position(db: Session, section: CommitteeSection) -> int:
    """Finds the position after the last item of a section.

    :param db: Database session.
    :param section: The section.
    :return: Position for a new item.
    """
    last = db.scalar(
        select(CommitteeItem.position)
        .where(CommitteeItem.section_id == section.id)
        .order_by(CommitteeItem.position.desc())
        .limit(1)
    )
    return 0 if last is None else last + 1


def _apply_item(item: CommitteeItem, values: ItemValues) -> None:
    """Checks the values of an item and writes them into it.

    :param item: The item to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    item.title = required_text(values.title, "title", _("Der Titel"))
    item.preparation = text_or_none(
        values.preparation, "preparation", _("Die Vorbereitung"), MAX_TEXT
    )
    item.result = text_or_none(values.result, "result", _("Das Ergebnis"), MAX_TEXT)
    item.confidential = values.confidential


def create_item(
    db: Session,
    group: Group,
    section: CommitteeSection,
    values: ItemValues,
    *,
    topic: CommitteeTopic | None = None,
) -> CommitteeItem:
    """Adds an item to the end of a section.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param section: The section, loaded with ``loading.section_in_group``.
    :param values: Entered values.
    :param topic: Topic of the group the item deals with; ``schedule_topic`` sets its status.
    :return: The new item, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the section or the topic belongs to another group.
    """
    if section.group_id != group.id or (topic is not None and topic.group_id != group.id):
        raise LookupError(section.id)
    meeting = writable_meeting(db, section.meeting_id)
    item = CommitteeItem(
        id=uuid.uuid4(),
        group_id=group.id,
        section_id=section.id,
        topic_id=topic.id if topic else None,
        position=_next_position(db, section),
        outcome=ItemOutcome.OPEN,
        version=0,
    )
    _apply_item(item, values)
    if item.preparation is None:
        item.preparation = _preset(db, meeting, section)
    db.add(item)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="created",
        data=_item_data(item, meeting.id),
    )
    return item


def update_item(
    db: Session,
    group: Group,
    item: CommitteeItem,
    values: ItemValues,
    version: int | None,
    outcome: ItemOutcome | None = None,
) -> CommitteeItem:
    """Changes an item and records what changed.

    With ``outcome`` the text and what became of the item change under one version check, as
    the page of the minutes saves them: ``deferred`` puts the item into the topic store like
    ``defer_item``.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param item: The item, loaded with ``loading.item_in_group``.
    :param values: Entered values.
    :param version: Version the caller saw, ``None`` skips the check.
    :param outcome: New outcome, ``None`` or the current one leaves it as it is.
    :return: The item, flushed, with its version raised.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    :raises CommitteeError: when a value breaks a rule.
    """
    if values.confidential != item.confidential:
        lock_affected(db, group.id, topic_id=item.topic_id, item_id=item.id)
    item, section, meeting = _writable_item(db, item, version)
    was_confidential = item.confidential
    item = _update_locked(db, group, item, section, meeting, values, outcome)
    if item.confidential and not was_confidential and item.topic_id:
        make_topic_confidential(db, item.topic_id)
    return item


def save_result(
    db: Session,
    group: Group,
    item: CommitteeItem,
    result: str,
    version: int,
    outcome: ItemOutcome | None,
    *,
    can_confidential: bool,
) -> CommitteeItem:
    """Saves only the result and the outcome of an item, as the page of the minutes does.

    The other fields are taken from the locked item, never from the copy loaded before, so a
    save cannot write back an older title or preparation or reset the confidential flag. The
    item is looked at after the lock: it may have become confidential since it was loaded.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param item: The item, loaded with ``loading.item_in_group``.
    :param result: Markdown text of the result.
    :param version: Version the caller saw; required.
    :param outcome: New outcome, ``None`` leaves it as it is.
    :param can_confidential: Whether the caller holds the right for confidential items.
    :return: The item, flushed, with its version raised.
    :raises MeetingLocked: when the minutes are closed.
    :raises LookupError: when the item is confidential now and the caller may not see it.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    :raises CommitteeError: when a value breaks a rule.
    """
    item, section, meeting = _writable_item(db, item, None)
    if not may_see(item.confidential, can_confidential):
        raise LookupError(item.id)
    if item.version != version:
        raise ItemConflict(item)
    values = ItemValues(
        title=item.title,
        preparation=item.preparation,
        result=result,
        confidential=item.confidential,
    )
    return _update_locked(db, group, item, section, meeting, values, outcome)


def _update_locked(
    db: Session,
    group: Group,
    item: CommitteeItem,
    section: CommitteeSection,
    meeting: CommitteeMeeting,
    values: ItemValues,
    outcome: ItemOutcome | None,
) -> CommitteeItem:
    """Writes values and outcome into an item that is locked and whose version was checked.

    :param db: Database session.
    :param group: Group of the request.
    :param item: The locked item.
    :param section: Its section.
    :param meeting: Its locked, writable meeting.
    :param values: Entered values.
    :param outcome: New outcome, ``None`` or the current one leaves it as it is.
    :return: The item, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    before = values_of(item, ITEM_FIELDS)
    _apply_item(item, values)
    changes = changes_of(before, values_of(item, ITEM_FIELDS))
    if changes:
        _bump(item)
        db.flush()
        record_event(
            db,
            group_id=group.id,
            kind=ITEM_KIND,
            object_id=item.id,
            event="updated",
            data={"changes": changes, "meeting": str(meeting.id)},
        )
    if outcome is not None and outcome != item.outcome:
        _apply_outcome(db, item, section, meeting, outcome)
    return item


def append_to_result(
    db: Session, group: Group, item: CommitteeItem, text: str, version: int | None
) -> CommitteeItem:
    """Appends a text to the result of an item, below what is there (#772).

    Used to take over the state of a linked project: the text joins the result after a blank line
    and stays editable like any other. The item is locked first, so a text typed meanwhile is
    never overwritten.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param item: The item, loaded with ``loading.item_in_group``.
    :param text: Markdown to append.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The item, flushed, with its version raised.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    :raises CommitteeError: when the result gets too long.
    """
    item, section, meeting = _writable_item(db, item, version)
    current = (item.result or "").rstrip()
    joined = f"{current}\n\n{text}" if current else text
    values = ItemValues(
        title=item.title,
        preparation=item.preparation,
        result=joined,
        confidential=item.confidential,
    )
    return _update_locked(db, group, item, section, meeting, values, None)


def lock_writable_item(db: Session, item: CommitteeItem) -> tuple[CommitteeItem, CommitteeMeeting]:
    """Locks an item and its meeting for a change that hangs at the item, e.g. a link (#772).

    The version of the item stays as it is: a link is no text, so a person typing the result is
    not bothered by it.

    :param db: Database session.
    :param item: The item.
    :return: The locked item and its locked meeting.
    :raises MeetingLocked: when the minutes are closed.
    """
    locked, _section, meeting = _writable_item(db, item, None)
    return locked, meeting


def set_item_outcome(
    db: Session, item: CommitteeItem, outcome: ItemOutcome, version: int | None
) -> CommitteeItem:
    """Sets what became of an item; ``deferred`` is ``defer_item``.

    A topic follows: ``done`` makes it done, ``open`` makes a done topic scheduled again.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param outcome: The new outcome.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The item, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    """
    if outcome == ItemOutcome.DEFERRED:
        return defer_item(db, item, version)
    item, section, meeting = _writable_item(db, item, version)
    if item.outcome == outcome:
        return item
    return _apply_outcome(db, item, section, meeting, outcome)


def _apply_outcome(
    db: Session,
    item: CommitteeItem,
    section: CommitteeSection,
    meeting: CommitteeMeeting,
    outcome: ItemOutcome,
) -> CommitteeItem:
    """Sets the outcome of a locked item and lets its topic follow.

    :param db: Database session.
    :param item: The locked item.
    :param section: Its section.
    :param meeting: Its locked, writable meeting.
    :param outcome: The new outcome; ``deferred`` goes through ``_defer``.
    :return: The item, flushed.
    """
    if outcome == ItemOutcome.DEFERRED:
        return _defer(db, item, section, meeting)
    old = item.outcome
    item.outcome = outcome
    _bump(item)
    db.flush()
    record_event(
        db,
        group_id=item.group_id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="updated",
        data={"outcome": [old, outcome], "meeting": str(meeting.id)},
    )
    topic = db.get(CommitteeTopic, item.topic_id) if item.topic_id else None
    if topic is not None:
        if outcome == ItemOutcome.DONE:
            change_topic_status(db, topic, TopicStatus.DONE, "done")
        elif topic.status in (TopicStatus.DONE, TopicStatus.DEFERRED):
            change_topic_status(db, topic, TopicStatus.SCHEDULED)
    return item


def topic_from_item(
    db: Session, item: CommitteeItem, section: CommitteeSection, status: TopicStatus
) -> CommitteeTopic:
    """Makes a topic of the topic store from an item, so it is found for a later meeting.

    The topic takes title, preparation (as description), rubric and confidentiality of the item.
    The item is not linked to it; the caller sets ``topic_id``.

    :param db: Database session.
    :param item: The item.
    :param section: Section of the item, for its rubric.
    :param status: Status of the new topic, ``deferred`` or ``scheduled``.
    :return: The new topic, flushed.
    """
    topic = CommitteeTopic(
        id=uuid.uuid4(),
        group_id=item.group_id,
        title=item.title,
        description=item.preparation,
        rubric_id=section.rubric_id,
        status=status,
        confidential=item.confidential,
    )
    db.add(topic)
    db.flush()
    record_event(
        db,
        group_id=item.group_id,
        kind=TOPIC_KIND,
        object_id=topic.id,
        event="created",
        data={"title": topic.title, "status": status, "confidential": topic.confidential},
    )
    return topic


def defer_item(db: Session, item: CommitteeItem, version: int | None = None) -> CommitteeItem:
    """Postpones an item: ``outcome`` becomes ``deferred`` and its topic ``deferred``.

    An item without a topic gets one from its title, preparation and rubric, so what was
    postponed is found in the topic store for the next meeting.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The item, flushed, linked to its topic.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    """
    item, section, meeting = _writable_item(db, item, version)
    return _defer(db, item, section, meeting)


def _defer(
    db: Session, item: CommitteeItem, section: CommitteeSection, meeting: CommitteeMeeting
) -> CommitteeItem:
    """Postpones a locked item (see ``defer_item``).

    :param db: Database session.
    :param item: The locked item.
    :param section: Its section.
    :param meeting: Its locked, writable meeting.
    :return: The item, flushed, linked to its topic.
    """
    topic = db.get(CommitteeTopic, item.topic_id) if item.topic_id else None
    if topic is None:
        topic = topic_from_item(db, item, section, TopicStatus.DEFERRED)
        item.topic_id = topic.id
    else:
        change_topic_status(db, topic, TopicStatus.DEFERRED, "deferred")
    old = item.outcome
    item.outcome = ItemOutcome.DEFERRED
    _bump(item)
    db.flush()
    record_event(
        db,
        group_id=item.group_id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="deferred",
        data={"outcome": [old, ItemOutcome.DEFERRED], "meeting": str(meeting.id)},
    )
    return item


def _handled_later(db: Session, topic: CommitteeTopic, meeting: CommitteeMeeting) -> bool:
    """Tells whether an item of a later live meeting deals with a topic, whatever its outcome.

    Only meetings after the day of ``meeting`` count, so closing an old meeting again never
    sets back what a later one settled. A carried-over item stays ``open`` in its closed
    origin; such an origin (minutes in ``signing`` or ``final``) does not count.

    :param db: Database session.
    :param topic: The topic.
    :param meeting: The meeting being settled.
    :return: ``True`` when such an item exists.
    """
    closed_origin = and_(
        CommitteeMeeting.status.in_([MeetingStatus.SIGNING, MeetingStatus.FINAL]),
        CommitteeItem.outcome == ItemOutcome.OPEN,
    )
    return (
        db.scalar(
            select(CommitteeItem.id)
            .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
            .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
            .where(
                CommitteeItem.topic_id == topic.id,
                CommitteeMeeting.id != meeting.id,
                CommitteeMeeting.day > meeting.day,
                CommitteeMeeting.status != MeetingStatus.CANCELLED,
                not_(closed_origin),
            )
            .limit(1)
        )
        is not None
    )


def settle_topics(db: Session, meeting: CommitteeMeeting) -> None:
    """Brings the topic store in line with what became of the items of a meeting at its closing.

    A postponed item belongs to a topic that is ``deferred``: an item without one gets one, an
    item with one sets it ``deferred`` (never a second topic). A finished item sets its topic
    ``done``. An open item leaves its topic as it is, ``scheduled``, so it is carried over.
    What was settled before (``defer_item``, ``set_item_outcome``) is not written again, and a
    topic that an item of a later meeting deals with stays as it is (an old meeting reopened and
    closed again must not undo what a later one settled).

    :param db: Database session; the caller holds the lock on the meeting and commits.
    :param meeting: The meeting being closed.
    """
    rows = db.execute(
        select(CommitteeItem, CommitteeSection)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position, CommitteeItem.position, CommitteeItem.id)
    ).all()
    for item, section in rows:
        topic = db.get(CommitteeTopic, item.topic_id) if item.topic_id else None
        if topic is not None and _handled_later(db, topic, meeting):
            continue
        if item.outcome == ItemOutcome.DEFERRED:
            if topic is None:
                item.topic_id = topic_from_item(db, item, section, TopicStatus.DEFERRED).id
            else:
                change_topic_status(db, topic, TopicStatus.DEFERRED, "deferred")
        elif item.outcome == ItemOutcome.DONE and topic is not None:
            change_topic_status(db, topic, TopicStatus.DONE, "done")


def move_item(
    db: Session,
    item: CommitteeItem,
    section: CommitteeSection,
    index: int,
    version: int | None = None,
) -> CommitteeItem:
    """Moves an item to a place in a section of the same meeting.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param section: Target section, of the same meeting.
    :param index: Place in the section from 0; too large puts it last.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The item, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    :raises CommitteeError: when the target section belongs to another meeting.
    """
    item, old_section, meeting = _writable_item(db, item, version)
    if section.meeting_id != meeting.id or section.group_id != item.group_id:
        raise CommitteeError(_("Die Rubrik gehört zu einer anderen Sitzung."), "section")
    old_place = (old_section.id, item.position)
    siblings = list(
        db.scalars(
            select(CommitteeItem)
            .where(CommitteeItem.section_id == section.id, CommitteeItem.id != item.id)
            .order_by(CommitteeItem.position, CommitteeItem.id)
        )
    )
    index = max(0, min(index, len(siblings)))
    siblings.insert(index, item)
    item.section_id = section.id
    for position, sibling in enumerate(siblings):
        if sibling.position != position:
            sibling.position = position
    if old_section.id != section.id:
        for position, sibling in enumerate(
            db.scalars(
                select(CommitteeItem)
                .where(CommitteeItem.section_id == old_section.id)
                .order_by(CommitteeItem.position, CommitteeItem.id)
            )
        ):
            sibling.position = position
    if old_place != (section.id, item.position):
        _bump(item)
        db.flush()
        record_event(
            db,
            group_id=item.group_id,
            kind=ITEM_KIND,
            object_id=item.id,
            event="moved",
            data={
                "section": [old_section.name, section.name],
                "position": [old_place[1], item.position],
                "meeting": str(meeting.id),
            },
        )
    return item


def delete_item(db: Session, item: CommitteeItem, version: int | None = None) -> None:
    """Deletes an item; its decisions, tasks and documents stay in the meeting, without the item.

    A topic that only this item had scheduled goes back to ``requested``.

    :param db: Database session, the caller commits.
    :param item: The item.
    :param version: Version the caller saw, ``None`` skips the check.
    :raises MeetingLocked: when the minutes are closed.
    :raises ItemConflict: when somebody else changed the item meanwhile.
    :raises CommitteeError: when a confidential item still has decisions, tasks or documents.
    """
    item, _section, meeting = _writable_item(db, item, version)
    if item.confidential and any(
        db.scalar(select(table.id).where(table.item_id == item.id).limit(1))
        for table in (CommitteeDecision, CommitteeTask, CommitteeDocument)
    ):
        raise coded(
            CommitteeError(
                _(
                    "Ein vertraulicher Punkt mit Beschlüssen, Aufgaben oder Dokumenten kann nicht "
                    "gelöscht werden. Sie müssen zuerst entfernt werden."
                )
            ),
            "in_use",
        )
    topic = db.get(CommitteeTopic, item.topic_id) if item.topic_id else None
    record_event(
        db,
        group_id=item.group_id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="deleted",
        data=_item_data(item, meeting.id),
    )
    db.delete(item)
    db.flush()
    release_topic_if_unused(db, topic)


def schedule_topic(
    db: Session,
    group: Group,
    topic: CommitteeTopic,
    section: CommitteeSection,
) -> CommitteeItem:
    """Puts a topic of the topic store on the agenda of a meeting.

    The item takes title, description (as preparation) and confidentiality of the topic; the
    topic becomes ``scheduled``.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param topic: The topic, ``requested`` or ``deferred``.
    :param section: Section of the meeting it goes into.
    :return: The new item, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the topic is already scheduled or done.
    :raises LookupError: when the topic or the section belongs to another group.
    """
    if topic.group_id != group.id or section.group_id != group.id:
        raise LookupError(topic.id)
    if topic.status not in (TopicStatus.REQUESTED, TopicStatus.DEFERRED):
        raise coded(
            CommitteeError(_("Dieses Thema steht schon auf einer Tagesordnung oder ist erledigt.")),
            "already_done",
        )
    item = create_item(
        db,
        group,
        section,
        ItemValues(
            title=topic.title, preparation=topic.description, confidential=topic.confidential
        ),
        topic=topic,
    )
    old = topic.status
    topic.status = TopicStatus.SCHEDULED
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=TOPIC_KIND,
        object_id=topic.id,
        event="scheduled",
        data={"status": [old, TopicStatus.SCHEDULED], "meeting": str(section.meeting_id)},
    )
    return item
