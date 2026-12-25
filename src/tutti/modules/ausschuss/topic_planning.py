# SPDX-License-Identifier: AGPL-3.0-or-later
"""Topics and meetings (#598): what to suggest for a meeting, taking topics in, a topic's course.

``suggestions`` lists the topics worth putting on the agenda of a meeting: first those wanted for
its day or month, then the ones waiting longest. ``take_into_meeting`` puts chosen topics on the
agenda, each into the section of its rubric, several at once. ``topic_history`` collects what the
meetings did with a topic: items, decisions and tasks, newest first. Confidential topics, items,
decisions and tasks are left out for a reader without ``ausschuss.vertraulich``
(``visibility.py``).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.i18n import _
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTask,
    CommitteeTopic,
    Group,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.common import CommitteeError, writable_meeting
from tutti.modules.ausschuss.items import schedule_topic
from tutti.modules.ausschuss.loading import topic_in_group
from tutti.modules.ausschuss.meetings import add_section
from tutti.modules.ausschuss.topics import month_bounds
from tutti.modules.ausschuss.visibility import topic_items, visible_topics

# Most topics taken onto an agenda at once, so a pasted list cannot make hundreds of items
MAX_TAKE = 50


class SuggestionReason(StrEnum):
    """Why a topic is suggested for a meeting."""

    WANTED = "wanted"
    DEFERRED = "deferred"
    OPEN = "open"


@dataclass(frozen=True)
class TopicSuggestion:
    """A topic suggested for a meeting.

    :param topic: The topic.
    :param reason: ``wanted`` (wanted for the day or month of the meeting), ``deferred`` or
        ``open``.
    """

    topic: CommitteeTopic
    reason: SuggestionReason


@dataclass(frozen=True)
class TopicHistoryEntry:
    """What happened with a topic in one meeting.

    :param meeting: The meeting.
    :param section: Section the item stood in.
    :param item: The agenda item that dealt with the topic.
    :param decisions: Decisions taken at the item.
    :param tasks: Tasks that came out of the item.
    """

    meeting: CommitteeMeeting
    section: CommitteeSection
    item: CommitteeItem
    decisions: list[CommitteeDecision]
    tasks: list[CommitteeTask]


def suggestions(
    db: Session, group: Group, meeting: CommitteeMeeting, can_confidential: bool
) -> list[TopicSuggestion]:
    """Lists the topics to suggest when planning a meeting.

    Candidates are topics that are ``requested`` or ``deferred``. First come those wanted for the
    day of the meeting (by day, so the exact day comes before the rest of the month), then the
    others by how long they have waited: ``deferred`` before ``requested``, longest first. A topic
    wanted for a later month is not suggested yet; one wanted for an earlier month still is.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The suggestions in the order to show them.
    """
    first, after = month_bounds(meeting.day)
    wanted: list[CommitteeTopic] = []
    waiting: list[CommitteeTopic] = []
    for topic in visible_topics(
        db, group, can_confidential, statuses=(TopicStatus.REQUESTED, TopicStatus.DEFERRED)
    ):
        if topic.wanted_for is None or topic.wanted_for < first:
            waiting.append(topic)
        elif topic.wanted_for < after:
            wanted.append(topic)
    wanted.sort(
        key=lambda topic: (
            topic.wanted_for != meeting.day,
            topic.wanted_for,
            topic.created_at,
            str(topic.id),
        )
    )
    waiting.sort(
        key=lambda topic: (
            topic.status != TopicStatus.DEFERRED,
            topic.updated_at,
            str(topic.id),
        )
    )
    return [TopicSuggestion(topic, SuggestionReason.WANTED) for topic in wanted] + [
        TopicSuggestion(
            topic,
            SuggestionReason.DEFERRED
            if topic.status == TopicStatus.DEFERRED
            else SuggestionReason.OPEN,
        )
        for topic in waiting
    ]


def _section_for_topic(
    db: Session, group: Group, meeting: CommitteeMeeting, topic: CommitteeTopic
) -> CommitteeSection:
    """Finds the section of a meeting a topic goes into, or adds it.

    The section of the rubric of the topic; a topic without a rubric goes into the section
    "Sonstiges". Either is added at the end when the meeting has none.

    :param db: Database session.
    :param group: Group of the committee.
    :param meeting: The locked, writable meeting.
    :param topic: The topic.
    :return: The section.
    """
    sections = list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position, CommitteeSection.id)
        )
    )
    if topic.rubric_id is not None:
        for section in sections:
            if section.rubric_id == topic.rubric_id:
                return section
        return add_section(db, group, meeting, rubric_id=topic.rubric_id)
    default_name = _("Sonstiges")
    for section in sections:
        if section.rubric_id is None and section.name == default_name:
            return section
    return add_section(db, group, meeting, name=default_name)


def take_into_meeting(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    topic_ids: Sequence[uuid.UUID],
    *,
    can_confidential: bool,
) -> list[CommitteeItem]:
    """Puts chosen topics on the agenda of a meeting.

    Each topic becomes an item at the end of the section of its rubric (``Sonstiges`` without
    one), takes title, description and confidentiality, and is ``scheduled`` (``schedule_topic``).
    All or none: one topic that cannot be taken stops the whole call.

    :param db: Database session, the caller commits (and rolls back on an error).
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param topic_ids: Ids of the topics, in the order they are put on the agenda.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The new items in the order of ``topic_ids``, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: when the meeting is not ``planned`` or ``running``, an id is listed
        twice, a topic is already scheduled or done or there are more than ``MAX_TAKE``.
    :raises LookupError: for an id that is no topic of the group or a confidential one for a
        reader without the right.
    """
    locked = writable_meeting(db, meeting.id)
    if locked.status not in (MeetingStatus.PLANNED, MeetingStatus.RUNNING):
        raise coded(
            CommitteeError(
                _("Themen lassen sich nur in eine geplante oder laufende Sitzung aufnehmen."),
                "meeting",
            ),
            "conflict",
        )
    if not topic_ids:
        raise CommitteeError(_("Es ist kein Thema genannt."), "topic_ids")
    if len(topic_ids) > MAX_TAKE:
        raise CommitteeError(_("Es sind zu viele Themen ausgewählt."), "topic_ids")
    if len(set(topic_ids)) != len(topic_ids):
        raise CommitteeError(_("Ein Thema ist mehrfach genannt."), "topic_ids")
    topics = [
        topic_in_group(db, group, topic_id, can_confidential=can_confidential)
        for topic_id in topic_ids
    ]
    # Lock in a fixed id order (two calls cannot deadlock) and read the status afterwards, so two
    # requests for the same topic cannot both schedule it
    locked_topics = db.scalars(
        select(CommitteeTopic)
        .where(CommitteeTopic.id.in_([topic.id for topic in topics]))
        .order_by(CommitteeTopic.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if any(
        topic.status not in (TopicStatus.REQUESTED, TopicStatus.DEFERRED) for topic in locked_topics
    ):
        raise coded(
            CommitteeError(
                _("Dieses Thema steht schon auf einer Tagesordnung oder ist erledigt."), "topic_ids"
            ),
            "already_done",
        )
    return [
        schedule_topic(db, group, topic, _section_for_topic(db, group, locked, topic))
        for topic in topics
    ]


def topic_history(
    db: Session, topic: CommitteeTopic, can_confidential: bool
) -> list[TopicHistoryEntry]:
    """Collects what the meetings did with a topic: items, decisions and tasks.

    One entry per item that refers to the topic, newest meeting first. A confidential item is
    left out with its decisions and tasks for a reader without the right.

    :param db: Database session.
    :param topic: The topic, loaded with ``loading.topic_in_group``.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: The entries, newest first; empty for a topic no meeting dealt with.
    """
    rows = topic_items(db, topic, can_confidential)
    if not rows:
        return []
    item_ids = [item.id for item, _section, _meeting in rows]
    decisions: dict[uuid.UUID, list[CommitteeDecision]] = {}
    for decision in db.scalars(
        select(CommitteeDecision)
        .where(CommitteeDecision.item_id.in_(item_ids))
        .order_by(
            CommitteeDecision.year,
            CommitteeDecision.number,
            CommitteeDecision.created_at,
            CommitteeDecision.id,
        )
    ):
        decisions.setdefault(decision.item_id, []).append(decision)  # type: ignore[arg-type]
    tasks: dict[uuid.UUID, list[CommitteeTask]] = {}
    for task in db.scalars(
        select(CommitteeTask)
        .where(CommitteeTask.item_id.in_(item_ids))
        .order_by(CommitteeTask.created_at, CommitteeTask.id)
    ):
        tasks.setdefault(task.item_id, []).append(task)  # type: ignore[arg-type]
    return [
        TopicHistoryEntry(
            meeting=meeting,
            section=section,
            item=item,
            decisions=decisions.get(item.id, []),
            tasks=tasks.get(item.id, []),
        )
        for item, section, meeting in rows
    ]
