# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for deleting committee meetings and for the numbers of the offline sync (#592).

Deleting a meeting removes its history and documents, keeps topics; every change carries a change
number and a deleted object leaves a deletion record. Groups, names and dates are invented.
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_user,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    AttachmentKind,
    CommitteeDecision,
    CommitteeDocument,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeSyncDeletion,
    CommitteeTask,
    CommitteeTopic,
    Group,
    ObjectEvent,
    TopicStatus,
)
from tutti.modules.ausschuss.common import MeetingLocked, MinutesKept, Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision, delete_decision
from tutti.modules.ausschuss.documents import file_key
from tutti.modules.ausschuss.items import ItemValues, delete_item, schedule_topic, update_item
from tutti.modules.ausschuss.meetings import (
    cancel_meeting,
    close_meeting,
    delete_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task
from tutti.modules.ausschuss.topics import TopicValues, update_topic


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def events_of(db: Session, group: Group) -> list[ObjectEvent]:
    """Lists the history of a group.

    :param db: Database session.
    :param group: The group.
    :return: All events of the group.
    """
    return list(
        db.scalars(
            select(ObjectEvent).where(ObjectEvent.group_id == group.id).order_by(ObjectEvent.seq)
        )
    )


def test_deleting_a_meeting_removes_contents_history_and_documents(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """Meeting, items, decisions, tasks, documents and the history with names are gone."""
    store = file_store(settings)
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    gone_item = make_committee_item(db_session, group, section, "Früher gelöscht")
    create_decision(db_session, group, meeting, DecisionValues(text="Kaufen!", item_id=item.id))
    gone_decision = create_decision(db_session, group, meeting, DecisionValues(text="Zurück"))
    create_task(
        db_session,
        group,
        meeting,
        TaskValues(title="Angebot", assignees=(AssigneeValues(Person(name="Hilde Helfer")),)),
    )
    document = CommitteeDocument(
        group_id=group.id,
        meeting_id=meeting.id,
        kind=AttachmentKind.DOCUMENT,
        filename="angebot.pdf",
        stored_name="abc.pdf",
        content_type="application/pdf",
        size_bytes=4,
        sha256="0" * 64,
    )
    db_session.add(document)
    db_session.commit()
    store.write_bytes(file_key(document), b"%PDF")
    delete_item(db_session, gone_item)
    delete_decision(db_session, gone_decision)
    db_session.commit()
    other = make_committee_meeting(db_session, group, date(2027, 6, 9))
    assert events_of(db_session, group)
    meeting_id, other_id = meeting.id, other.id

    delete_meeting(db_session, meeting, store)
    db_session.commit()

    assert db_session.get(CommitteeMeeting, meeting_id) is None
    for table in (CommitteeSection, CommitteeDecision, CommitteeTask, CommitteeDocument):
        assert db_session.scalars(select(table).where(table.meeting_id == meeting_id)).all() == []
    assert db_session.scalars(select(CommitteeItem)).all() == []
    remaining = events_of(db_session, group)
    # One entry tells who deleted the meeting (#1458)
    assert [(event.object_id, event.event) for event in remaining] == [
        (other_id, "created"),
        (meeting_id, "deleted"),
    ]
    assert not [event for event in remaining if "Hilde Helfer" in str(event.data)]
    assert store.size(file_key(document)) is None


def test_deleting_a_meeting_keeps_topics_and_releases_the_ones_only_it_scheduled(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """Topics survive; one scheduled elsewhere too stays ``scheduled``, a done one stays done."""
    meeting = make_committee_meeting(db_session, group)
    later = make_committee_meeting(db_session, group, date(2027, 6, 9))
    section = make_committee_section(db_session, group, meeting)
    later_section = make_committee_section(db_session, group, later)
    alone = make_committee_topic(db_session, group, "Nur hier")
    both = make_committee_topic(db_session, group, "Hier und später")
    done = make_committee_topic(db_session, group, "Erledigt")
    schedule_topic(db_session, group, alone, section)
    schedule_topic(db_session, group, both, section)
    both.status = TopicStatus.DEFERRED
    schedule_topic(db_session, group, both, later_section)
    schedule_topic(db_session, group, done, section)
    done.status = TopicStatus.DONE
    db_session.commit()
    topic_ids = (alone.id, both.id, done.id)

    delete_meeting(db_session, meeting, file_store(settings))
    db_session.commit()

    statuses = {
        topic.title: topic.status
        for topic in db_session.scalars(
            select(CommitteeTopic).where(CommitteeTopic.id.in_(topic_ids))
        )
    }
    assert statuses == {
        "Nur hier": TopicStatus.REQUESTED,
        "Hier und später": TopicStatus.SCHEDULED,
        "Erledigt": TopicStatus.DONE,
    }
    # The history of the topics is not the meeting's and stays
    assert {e.object_id for e in events_of(db_session, group)} >= set(topic_ids)


def test_previous_meeting_link_is_emptied_on_delete(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """The following meeting loses its predecessor instead of the delete failing."""
    first = make_committee_meeting(db_session, group, date(2027, 3, 10))
    second = make_committee_meeting(db_session, group, date(2027, 4, 14))
    assert second.previous_meeting_id == first.id

    delete_meeting(db_session, first, file_store(settings))
    db_session.commit()
    db_session.refresh(second)

    assert second.previous_meeting_id is None


def test_changes_get_numbers_and_deleted_objects_leave_a_record(
    db_session: Session, group: Group
) -> None:
    """Items and decisions carry a growing ``change_seq``; a deletion is recorded with its own."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Kaufen!", item_id=item.id)
    )
    db_session.commit()
    db_session.refresh(item)
    created = item.change_seq
    assert created > 0

    update_item(db_session, group, item, ItemValues(title="Anderer Titel"), 0)
    db_session.commit()
    db_session.refresh(item)
    assert item.change_seq > created

    item_id = item.id
    db_session.refresh(decision)
    before_delete = decision.change_seq
    delete_item(db_session, item)
    db_session.commit()
    db_session.refresh(decision)

    record = db_session.scalars(
        select(CommitteeSyncDeletion).where(CommitteeSyncDeletion.object_id == item_id)
    ).one()
    assert (record.kind, record.group_id) == ("item", group.id)
    # The decision lost its item and is numbered again for the app
    assert decision.change_seq > before_delete
    assert record.change_seq > before_delete


def test_deleting_a_meeting_records_the_meeting_and_not_its_contents(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """The app drops the contents with the meeting, so only the meeting leaves a record."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    make_committee_item(db_session, group, section)
    meeting_id = meeting.id

    delete_meeting(db_session, meeting, file_store(settings))
    db_session.commit()

    kinds = [
        (record.kind, record.object_id)
        for record in db_session.scalars(
            select(CommitteeSyncDeletion).where(CommitteeSyncDeletion.group_id == group.id)
        )
    ]
    assert kinds == [("meeting", meeting_id)]


def test_topic_and_attendance_changes_renumber_what_carries_them(
    db_session: Session, group: Group
) -> None:
    """A topic change moves its number; an assignee renumbers its task."""
    topic = make_committee_topic(db_session, group)
    db_session.refresh(topic)
    first = topic.change_seq
    assert first > 0
    update_topic(db_session, group, topic, TopicValues(title="Neu"))
    db_session.commit()
    db_session.refresh(topic)
    assert topic.change_seq > first

    meeting = make_committee_meeting(db_session, group)
    task = create_task(db_session, group, meeting, TaskValues(title="Angebot"))
    db_session.commit()
    db_session.refresh(task)
    seq = task.change_seq
    from tutti.modules.ausschuss.tasks import update_task

    update_task(
        db_session,
        group,
        task,
        TaskValues(title="Angebot", assignees=(AssigneeValues(Person(name="Ben")),)),
    )
    db_session.commit()
    db_session.refresh(task)
    assert task.change_seq > seq


@pytest.mark.parametrize("require_signatures", [True, False])
def test_closed_minutes_cannot_be_deleted(
    db_session: Session, group: Group, settings: Settings, require_signatures: bool
) -> None:
    """Minutes in ``signing`` or ``final`` stay until they are reopened."""
    meeting = make_committee_meeting(db_session, group)
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, make_user(db_session), require_signatures=require_signatures)
    db_session.commit()

    with pytest.raises(MeetingLocked):
        delete_meeting(db_session, meeting, file_store(settings))

    db_session.rollback()
    assert db_session.get(CommitteeMeeting, meeting.id) is not None


@pytest.mark.parametrize("with_decision", [True, False])
def test_reopened_minutes_cannot_be_deleted(
    db_session: Session, group: Group, settings: Settings, with_decision: bool
) -> None:
    """Reopening does not free closed minutes: the version and given numbers stay (#1112)."""
    meeting = make_committee_meeting(db_session, group)
    if with_decision:
        create_decision(db_session, group, meeting, DecisionValues(text="Probenraum mieten"))
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, make_user(db_session), require_signatures=False)
    reopen_meeting(db_session, meeting, "Korrektur")
    db_session.commit()

    with pytest.raises(MinutesKept):
        delete_meeting(db_session, meeting, file_store(settings))

    db_session.rollback()
    assert db_session.get(CommitteeMeeting, meeting.id) is not None


def test_a_numbered_decision_alone_keeps_the_meeting(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """A number that came with an account import counts too, a decision without one does not."""
    meeting = make_committee_meeting(db_session, group)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Kaufen!"))
    decision.year, decision.number = 2027, 4
    db_session.commit()

    with pytest.raises(MinutesKept):
        delete_meeting(db_session, meeting, file_store(settings))

    db_session.rollback()
    decision.number = None
    db_session.commit()
    delete_meeting(db_session, meeting, file_store(settings))
    db_session.commit()
    assert db_session.scalars(select(CommitteeMeeting.id)).all() == []


def test_cancelled_and_planned_meetings_can_be_deleted(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """Only closed minutes are protected."""
    planned = make_committee_meeting(db_session, group, date(2027, 5, 12))
    cancelled = make_committee_meeting(db_session, group, date(2027, 6, 9))
    cancel_meeting(db_session, cancelled)
    db_session.commit()
    ids = [planned.id, cancelled.id]

    for meeting in (planned, cancelled):
        delete_meeting(db_session, meeting, file_store(settings))
    db_session.commit()

    assert all(db_session.get(CommitteeMeeting, meeting_id) is None for meeting_id in ids)
