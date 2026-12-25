# SPDX-License-Identifier: AGPL-3.0-or-later
"""The topic store of the committee (#592): topics that live across meetings.

A topic is requested, put on the agenda of a meeting (``items.schedule_topic``: status
``scheduled``), postponed (``deferred``, ``items.defer_item``) or done. Topics are not tied to a
meeting, so they stay writable when a meeting is closed; what the minutes say about them lives in
the items. A topic flagged confidential is invisible to readers without the right
(``visibility.visible_topics``).
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    Person,
    changes_of,
    deleted_flag,
    lock_and_reread,
    required_text,
    resolve_person,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.confidentiality import (
    lock_affected,
    make_topic_confidential,
    open_closed_items,
)
from tutti.modules.ausschuss.history import TOPIC_FIELDS, TOPIC_KIND
from tutti.modules.ausschuss.loading import rubric_in_group
from tutti.modules.ausschuss.visibility import visible_topics

# Statuses of topics that still wait for a decision; the list shows them unless asked otherwise
ACTIVE_STATUSES = (TopicStatus.REQUESTED, TopicStatus.DEFERRED, TopicStatus.SCHEDULED)


@dataclass(frozen=True)
class TopicValues:
    """What is entered for a topic.

    :param title: Short title.
    :param description: Markdown text.
    :param rubric_id: Rubric of the group the topic belongs to, or none.
    :param requested_by: Who asked for it.
    :param wanted_for: Day of the meeting it is wanted for, or any day (by convention the first)
        of the month it is wanted in; a meeting of that day or month matches (``month_bounds``).
    :param confidential: Whether only readers with the right for confidential items see it.
    :param is_motion: Motion of a member to a general meeting (#755).
    :param received_on: Day the motion came in; left out on a motion, today (it decides whether a
        motion is late, ``assembly.timeline``).
    :param motion_by: Who put the motion, as text.
    :param of_meeting: Whether ``wanted_for`` is the day of a meeting that was chosen, so nobody
        entered it and it may have any year (#1183).
    """

    title: str
    description: str | None = None
    rubric_id: uuid.UUID | None = None
    requested_by: Person = Person()
    wanted_for: date | None = None
    confidential: bool = False
    is_motion: bool = False
    received_on: date | None = None
    motion_by: str | None = None
    of_meeting: bool = False


def month_bounds(day: date) -> tuple[date, date]:
    """Gives the first day of the month of a day and the first day of the next month.

    :param day: Any day.
    :return: First day of its month and first day of the following month.
    """
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1)


def values_from_topic(topic: CommitteeTopic) -> TopicValues:
    """Reads the entered values back out of a topic, as a base for a change.

    :param topic: The topic.
    :return: Its values, the person as it is stored.
    """
    return TopicValues(
        title=topic.title,
        description=topic.description,
        rubric_id=topic.rubric_id,
        requested_by=Person(
            membership_id=topic.requested_by_membership_id, name=topic.requested_by_name
        ),
        wanted_for=topic.wanted_for,
        confidential=topic.confidential,
        is_motion=topic.is_motion,
        received_on=topic.received_on,
        motion_by=topic.motion_by,
    )


def list_topics(
    db: Session,
    group: Group,
    can_confidential: bool,
    *,
    statuses: tuple[TopicStatus, ...] | None = None,
    rubric_id: uuid.UUID | None = None,
    wanted_month: date | None = None,
) -> list[CommitteeTopic]:
    """Lists the topics of the store a reader may see, with filters.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items; the
        confidential topics are left out without it.
    :param statuses: Only topics in these statuses; without, every topic that is not ``done``.
    :param rubric_id: Only topics of this rubric.
    :param wanted_month: Only topics noted for the month of this day (see ``month_bounds``).
    :return: Topics by wanted day (those without one last), then creation.
    """
    first, after = month_bounds(wanted_month) if wanted_month is not None else (None, None)
    return visible_topics(
        db,
        group,
        can_confidential,
        statuses=tuple(statuses or ACTIVE_STATUSES),
        rubric_id=rubric_id,
        wanted_from=first,
        wanted_before=after,
    )


def _apply_topic(db: Session, group: Group, topic: CommitteeTopic, values: TopicValues) -> None:
    """Checks the values of a topic and writes them into it.

    :param db: Database session.
    :param group: Group of the topic.
    :param topic: The topic to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when the rubric is not one of the group.
    """
    # Whoever chose a meeting did not enter its day, old minutes may lie before 1900
    wanted = None if values.of_meeting else values.wanted_for
    check_days(CommitteeError, topic, wanted_for=wanted, received_on=values.received_on)
    topic.title = required_text(values.title, "title", _("Der Titel"))
    topic.description = text_or_none(
        values.description, "description", _("Die Beschreibung"), MAX_TEXT
    )
    if values.rubric_id is not None:
        rubric_in_group(db, group, values.rubric_id)
    topic.rubric_id = values.rubric_id
    topic.requested_by_membership_id, topic.requested_by_name = resolve_person(
        db, group, values.requested_by, "requested_by_"
    )
    topic.wanted_for = values.wanted_for
    topic.confidential = values.confidential
    topic.is_motion = values.is_motion
    topic.motion_by = text_or_none(values.motion_by, "motion_by", _("Der Antragsteller"))
    # A motion carries the day it came in; without one it came in today
    topic.received_on = (
        values.received_on if values.received_on is not None or not values.is_motion else today()
    )


def create_topic(db: Session, group: Group, values: TopicValues) -> CommitteeTopic:
    """Puts a new topic into the topic store, status ``requested``.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :return: The new topic, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    topic = CommitteeTopic(id=uuid.uuid4(), group_id=group.id, status=TopicStatus.REQUESTED)
    _apply_topic(db, group, topic, values)
    db.add(topic)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=TOPIC_KIND,
        object_id=topic.id,
        event="created",
        data=values_of(topic, TOPIC_FIELDS),
    )
    return topic


def update_topic(
    db: Session, group: Group, topic: CommitteeTopic, values: TopicValues
) -> CommitteeTopic:
    """Changes a topic and records what changed.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param topic: The topic, loaded with ``loading.topic_in_group``.
    :param values: Entered values.
    :return: The topic, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    flipped = values.confidential != topic.confidential
    if flipped:
        lock_affected(db, group.id, topic_id=topic.id)
    before = values_of(topic, TOPIC_FIELDS)
    _apply_topic(db, group, topic, values)
    db.flush()
    changes = changes_of(before, values_of(topic, TOPIC_FIELDS))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=TOPIC_KIND,
            object_id=topic.id,
            event="updated",
            data={"changes": changes},
        )
    if flipped and topic.confidential:
        make_topic_confidential(db, topic.id)
    elif flipped:
        open_closed_items(db, topic.id)
    return topic


def set_topic_status(db: Session, topic: CommitteeTopic, status: TopicStatus) -> CommitteeTopic:
    """Sets the status of a topic by hand, e.g. ``done`` once it is settled.

    Scheduling and postponing go through ``items.schedule_topic`` and ``items.defer_item`` so the
    agenda stays right; this is for ``done`` and for taking a topic back to ``requested``.

    :param db: Database session, the caller commits.
    :param topic: The topic.
    :param status: ``requested`` or ``done``.
    :return: The topic, flushed.
    :raises LookupError: when the topic was deleted in the meantime.
    :raises CommitteeError: for ``scheduled`` or ``deferred``, and for a topic that is
        ``scheduled`` (it sits on an agenda; taking its item off or closing the meeting moves it).
    """
    if status in (TopicStatus.SCHEDULED, TopicStatus.DEFERRED):
        raise CommitteeError(
            _("Ein Thema wird über die Tagesordnung eingeplant oder zurückgestellt."), "status"
        )
    lock_and_reread(db, topic)
    if topic.status == TopicStatus.SCHEDULED:
        raise coded(
            CommitteeError(
                _("Ein eingeplantes Thema lässt sich nicht von Hand ändern."),
                "status",
            ),
            "conflict",
        )
    change_topic_status(db, topic, status)
    return topic


def change_topic_status(
    db: Session, topic: CommitteeTopic, status: TopicStatus, event: str = "updated"
) -> None:
    """Writes a status and records the change.

    :param db: Database session.
    :param topic: The topic.
    :param status: The new status.
    :param event: Event to record.
    """
    if topic.status == status:
        return
    old = topic.status
    topic.status = status
    db.flush()
    record_event(
        db,
        group_id=topic.group_id,
        kind=TOPIC_KIND,
        object_id=topic.id,
        event=event,
        data={"status": [old, status]},
    )


def delete_topic(db: Session, topic: CommitteeTopic) -> None:
    """Deletes a topic; the items that dealt with it stay, without the link.

    :param db: Database session, the caller commits.
    :param topic: The topic.
    :raises LookupError: when it was deleted in the meantime.
    """
    lock_and_reread(db, topic)
    record_event(
        db,
        group_id=topic.group_id,
        kind=TOPIC_KIND,
        object_id=topic.id,
        event="deleted",
        data={"title": topic.title, **deleted_flag(topic.confidential)},
    )
    db.delete(topic)
    db.flush()


def release_topic_if_unused(db: Session, topic: CommitteeTopic | None) -> None:
    """Takes a scheduled topic back to ``requested`` when no live item refers to it any more.

    Items of cancelled meetings do not count: the meeting does not take place.

    :param db: Database session.
    :param topic: The topic, or none (the call does nothing).
    """
    if topic is None or topic.status != TopicStatus.SCHEDULED:
        return
    db.flush()
    used = db.scalar(
        select(func.count())
        .select_from(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .join(CommitteeMeeting, CommitteeMeeting.id == CommitteeSection.meeting_id)
        .where(
            CommitteeItem.topic_id == topic.id,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
        )
    )
    if not used:
        change_topic_status(db, topic, TopicStatus.REQUESTED, "released")
