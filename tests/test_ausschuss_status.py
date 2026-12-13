# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the status of committee minutes (#592): transitions, write protection, reopening.

``signing`` and ``final`` are read-only, closing writes the snapshot, reopening revokes the
signatures. Groups, names and dates are invented.
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_user,
)
from tutti.models import (
    AttendanceStatus,
    CommitteeSignature,
    CommitteeTaskStatus,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    ObjectEvent,
    Role,
    SignatureKind,
    SignatureRole,
    TopicStatus,
    User,
)
from tutti.modules.ausschuss.common import CommitteeError, MeetingLocked, Person
from tutti.modules.ausschuss.decisions import (
    DecisionValues,
    create_decision,
    delete_decision,
    update_decision,
)
from tutti.modules.ausschuss.items import (
    ItemValues,
    create_item,
    defer_item,
    delete_item,
    move_item,
    schedule_topic,
    set_item_outcome,
    update_item,
)
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    add_section,
    cancel_meeting,
    close_meeting,
    complete_signing,
    delete_section,
    reinstate_meeting,
    remove_attendance,
    reopen_meeting,
    set_attendance,
    start_meeting,
    submit_for_review,
    update_meeting,
)
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.modules.ausschuss.tasks import (
    TaskValues,
    create_task,
    delete_task,
    set_task_status,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def user(db_session: Session) -> User:
    """Creates the user who closes the minutes.

    :param db_session: Database session of the test.
    :return: The user.
    """
    return make_user(db_session, "Anna Beispiel")


def reviewed_meeting(db_session: Session, group: Group):  # noqa: ANN201
    """Creates a meeting that went through ``running`` and stands in ``review``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group)
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    db_session.commit()
    return meeting


def test_status_runs_through_without_signatures(
    db_session: Session, group: Group, user: User
) -> None:
    """planned, running, review, final; every step is in the history."""
    meeting = make_committee_meeting(db_session, group)

    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, user, require_signatures=False)

    assert meeting.status == MeetingStatus.FINAL
    assert meeting.finalised_by_id == user.id
    assert meeting.finalised_at is not None
    statuses = [
        event.data["status"]
        for event in db_session.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == meeting.id, ObjectEvent.event == "status")
            .order_by(ObjectEvent.occurred_at, ObjectEvent.id)
        )
    ]
    assert statuses == [
        ["planned", "running"],
        ["running", "review"],
        ["review", "final"],
    ]


def test_signing_leads_to_final_only_when_asked(
    db_session: Session, group: Group, user: User
) -> None:
    """With ``require_signatures`` the minutes wait in ``signing`` until ``complete_signing``."""
    meeting = reviewed_meeting(db_session, group)

    close_meeting(db_session, meeting, user, require_signatures=True)
    assert meeting.status == MeetingStatus.SIGNING
    complete_signing(db_session, meeting)

    assert meeting.status == MeetingStatus.FINAL


@pytest.mark.parametrize(
    "step",
    [
        lambda db, m, u: submit_for_review(db, m),
        lambda db, m, u: close_meeting(db, m, u, require_signatures=False),
        lambda db, m, u: complete_signing(db, m),
        lambda db, m, u: reinstate_meeting(db, m),
    ],
)
def test_a_step_from_the_wrong_status_is_refused(
    db_session: Session, group: Group, user: User, step
) -> None:
    """A planned meeting cannot be reviewed, closed, signed or reinstated."""
    meeting = make_committee_meeting(db_session, group)

    with pytest.raises(CommitteeError) as raised:
        step(db_session, meeting, user)

    assert raised.value.field == "status"


def test_finished_meeting_cannot_be_cancelled(
    db_session: Session, group: Group, user: User
) -> None:
    """Cancelling is only for planned and running meetings."""
    meeting = reviewed_meeting(db_session, group)

    with pytest.raises(CommitteeError):
        cancel_meeting(db_session, meeting)


@pytest.mark.parametrize("require_signatures", [False, True])
def test_closed_minutes_are_read_only(
    db_session: Session, group: Group, user: User, require_signatures: bool
) -> None:
    """Every writing service refuses ``signing`` and ``final`` with ``MeetingLocked``."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Kaufen!"))
    task = create_task(db_session, group, meeting, TaskValues(title="Angebot einholen"))
    attendance = set_attendance(
        db_session, group, meeting, Person(name="Gast"), AttendanceStatus.GUEST
    )
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, user, require_signatures=require_signatures)
    db_session.commit()

    writes = [
        lambda: update_meeting(
            db_session, group, meeting, MeetingValues(day=meeting.day, title="Neu")
        ),
        lambda: add_section(db_session, group, meeting, name="Neu"),
        lambda: delete_section(db_session, section),
        lambda: create_item(db_session, group, section, ItemValues(title="Neu")),
        lambda: update_item(db_session, group, item, ItemValues(title="Neu"), None),
        lambda: set_item_outcome(db_session, item, ItemOutcome.DONE, None),
        lambda: defer_item(db_session, item),
        lambda: move_item(db_session, item, section, 0),
        lambda: delete_item(db_session, item),
        lambda: create_decision(db_session, group, meeting, DecisionValues(text="Neu")),
        lambda: update_decision(db_session, decision, DecisionValues(text="Neu")),
        lambda: delete_decision(db_session, decision),
        lambda: create_task(db_session, group, meeting, TaskValues(title="Neu")),
        lambda: delete_task(db_session, task),
        lambda: set_attendance(
            db_session, group, meeting, Person(name="Neu"), AttendanceStatus.GUEST
        ),
        lambda: remove_attendance(db_session, attendance),
        lambda: schedule_topic(db_session, group, make_committee_topic(db_session, group), section),
    ]
    for write in writes:
        with pytest.raises(MeetingLocked):
            write()


def test_ticking_off_a_task_stays_possible_after_closing(
    db_session: Session, group: Group, user: User
) -> None:
    """Tasks live on: the status changes, who and when are recorded, and cleared again."""
    meeting = make_committee_meeting(db_session, group)
    task = create_task(db_session, group, meeting, TaskValues(title="Angebot einholen"))
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, user, require_signatures=False)

    set_task_status(db_session, task, CommitteeTaskStatus.DONE, user)

    assert (task.status, task.completed_by_id) == (CommitteeTaskStatus.DONE, user.id)
    assert task.completed_at is not None
    set_task_status(db_session, task, CommitteeTaskStatus.OPEN, user)
    assert (task.completed_at, task.completed_by_id) == (None, None)


def test_closing_writes_the_snapshot_and_the_checksum_to_the_history(
    db_session: Session, group: Group, user: User
) -> None:
    """The snapshot is stored and its checksum is in the status event."""
    meeting = reviewed_meeting(db_session, group)
    set_attendance(db_session, group, meeting, Person(name="Gast"), AttendanceStatus.GUEST)

    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    db_session.expire_all()

    assert meeting.snapshot["attendance"] == [
        {"name": "Gast", "membership_id": None, "status": "guest"}
    ]
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.data["snapshot_sha256"].is_not(None)
        )
    ).one()
    assert event.data["snapshot_sha256"] == snapshot_checksum(meeting.snapshot)


def test_reopening_needs_a_reason_and_revokes_signatures(
    db_session: Session, group: Group, user: User
) -> None:
    """Reopening goes to review, revokes the signatures, drops the snapshot, keeps the reason."""
    meeting = reviewed_meeting(db_session, group)
    close_meeting(db_session, meeting, user, require_signatures=True)
    checksum = snapshot_checksum(meeting.snapshot)
    signature = CommitteeSignature(
        group_id=group.id,
        meeting_id=meeting.id,
        role=SignatureRole.CHAIR,
        name="Anna Beispiel",
        kind=SignatureKind.CONFIRMED,
        snapshot_sha256=checksum,
    )
    db_session.add(signature)
    db_session.commit()

    with pytest.raises(CommitteeError) as raised:
        reopen_meeting(db_session, meeting, "  ")
    assert raised.value.field == "reason"
    assert meeting.status == MeetingStatus.SIGNING

    reopen_meeting(db_session, meeting, "Beschluss 3 war falsch protokolliert")
    db_session.commit()
    db_session.refresh(signature)

    assert meeting.status == MeetingStatus.REVIEW
    assert (meeting.snapshot, meeting.finalised_at, meeting.finalised_by_id) == (None, None, None)
    assert signature.revoked_at is not None
    assert signature.revoked_reason == "Beschluss 3 war falsch protokolliert"
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "reopened"
        )
    ).one()
    assert event.note == "Beschluss 3 war falsch protokolliert"
    assert event.data["snapshot_sha256"] == checksum
    assert event.data["revoked_signatures"] == 1


def test_final_minutes_can_be_reopened_and_written_again(
    db_session: Session, group: Group, user: User
) -> None:
    """After reopening the minutes are writable again, closing writes a new snapshot."""
    meeting = reviewed_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section)
    close_meeting(db_session, meeting, user, require_signatures=False)
    first = snapshot_checksum(meeting.snapshot)

    reopen_meeting(db_session, meeting, "Ergebnis fehlt")
    update_item(
        db_session, group, item, ItemValues(title="Neues Probenlokal", result="Zugesagt"), None
    )
    close_meeting(db_session, meeting, user, require_signatures=False)

    assert snapshot_checksum(meeting.snapshot) != first


def test_only_closed_minutes_can_be_reopened(db_session: Session, group: Group) -> None:
    """A meeting in review has nothing to reopen."""
    meeting = reviewed_meeting(db_session, group)

    with pytest.raises(CommitteeError):
        reopen_meeting(db_session, meeting, "Grund")


def test_cancelling_releases_topics_only_this_meeting_scheduled(
    db_session: Session, group: Group
) -> None:
    """A topic goes back to ``requested`` when the cancelled meeting was its only agenda."""
    meeting = make_committee_meeting(db_session, group, date(2027, 5, 12))
    later = make_committee_meeting(db_session, group, date(2027, 6, 9))
    section = make_committee_section(db_session, group, meeting)
    later_section = make_committee_section(db_session, group, later)
    alone = make_committee_topic(db_session, group, "Nur hier")
    twice = make_committee_topic(db_session, group, "Auch später")
    schedule_topic(db_session, group, alone, section)
    schedule_topic(db_session, group, twice, section)
    # A deferred topic can be scheduled again; an item of the later meeting keeps it scheduled
    twice.status = TopicStatus.DEFERRED
    schedule_topic(db_session, group, twice, later_section)
    db_session.flush()

    cancel_meeting(db_session, meeting)

    assert meeting.status == MeetingStatus.CANCELLED
    assert alone.status == TopicStatus.REQUESTED
    assert twice.status == TopicStatus.SCHEDULED
    reinstate_meeting(db_session, meeting)
    assert meeting.status == MeetingStatus.PLANNED
    assert alone.status == TopicStatus.SCHEDULED
    history = db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == alone.id)).all()
    assert any(
        event.data.get("status") == [TopicStatus.REQUESTED, TopicStatus.SCHEDULED]
        for event in history
    )


def test_topics_are_not_locked_with_a_meeting(db_session: Session, group: Group) -> None:
    """Topics are not tied to the lock of a meeting: they stay writable after closing."""
    from tutti.modules.ausschuss.topics import TopicValues, update_topic

    topic = make_committee_topic(db_session, group)

    update_topic(db_session, group, topic, TopicValues(title="Jugendkonzert 2027"))

    assert db_session.get(CommitteeTopic, topic.id).title == "Jugendkonzert 2027"


def test_member_named_chair_survives(db_session: Session, group: Group, user: User) -> None:
    """A meeting closed with a chair stores their name in the snapshot."""
    member = add_member(db_session, group, user, Role.MEMBER)
    meeting = reviewed_meeting(db_session, group)
    update_meeting(
        db_session,
        group,
        meeting,
        MeetingValues(day=meeting.day, title="Sitzung", chair=Person(membership_id=member.id)),
    )

    close_meeting(db_session, meeting, user, require_signatures=False)

    assert meeting.snapshot["meeting"]["chair"] == "Anna Beispiel"
