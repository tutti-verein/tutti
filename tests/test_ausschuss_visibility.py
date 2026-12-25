# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for confidentiality and the snapshot of committee minutes (#592).

One filter (``visibility.py``) serves items, decisions, tasks, documents and topics; the snapshot
keeps confidential entries but flags them. Groups, names and dates are invented.
"""

import uuid
from datetime import date, time
from decimal import Decimal

import pytest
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
    AppointmentStatus,
    AttachmentKind,
    AttendanceStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeDocument,
    CommitteeItemLink,
    Group,
    Role,
)
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, assign_numbers, create_decision
from tutti.modules.ausschuss.loading import document_in_group
from tutti.modules.ausschuss.meetings import (
    add_section,
    close_meeting,
    set_attendance,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.snapshot import (
    BLOCK_APPOINTMENTS,
    BLOCK_BIRTHDAYS,
    build_snapshot,
    snapshot_checksum,
)
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task
from tutti.modules.ausschuss.visibility import (
    confidential_object_ids,
    may_see,
    visible_decisions,
    visible_documents,
    visible_group_tasks,
    visible_items,
    visible_links,
    visible_snapshot,
    visible_tasks,
    visible_topics,
)

DAY = date(2027, 5, 12)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def build_minutes(db: Session, group: Group):  # noqa: ANN201
    """Creates a meeting with one open and one confidential item, each with decision and task.

    :param db: Database session.
    :param group: The group.
    :return: The meeting, the open item and the confidential item.
    """
    meeting = make_committee_meeting(db, group, DAY)
    section = make_committee_section(db, group, meeting)
    open_item = make_committee_item(db, group, section, "Probenplan")
    secret_item = make_committee_item(db, group, section, "Personalfrage", confidential=True)
    for item, name in ((open_item, "Offen"), (secret_item, "Geheim")):
        create_decision(db, group, meeting, DecisionValues(text=name, item_id=item.id))
        create_task(db, group, meeting, TaskValues(title=name, item_id=item.id))
    create_decision(db, group, meeting, DecisionValues(text="Ohne Punkt"))
    create_task(db, group, meeting, TaskValues(title="Ohne Punkt"))
    db.add(
        CommitteeDocument(
            group_id=group.id,
            meeting_id=meeting.id,
            item_id=secret_item.id,
            kind=AttachmentKind.DOCUMENT,
            filename="geheim.pdf",
            stored_name="a",
            content_type="application/pdf",
            size_bytes=0,
            sha256="0" * 64,
        )
    )
    db.add(
        CommitteeDocument(
            group_id=group.id,
            meeting_id=meeting.id,
            kind=AttachmentKind.DOCUMENT,
            filename="offen.pdf",
            stored_name="b",
            content_type="application/pdf",
            size_bytes=0,
            sha256="1" * 64,
        )
    )
    db.commit()
    return meeting, open_item, secret_item


def test_may_see_is_the_one_rule() -> None:
    """Confidential objects need the right, others do not."""
    assert may_see(False, False)
    assert may_see(True, True)
    assert not may_see(True, False)


def test_reader_without_the_right_sees_no_confidential_object(
    db_session: Session, group: Group
) -> None:
    """Items, decisions, tasks and documents of a confidential item are filtered everywhere."""
    meeting, _open_item, _secret_item = build_minutes(db_session, group)

    assert [i.title for i in visible_items(db_session, meeting, False)] == ["Probenplan"]
    assert sorted(d.text for d in visible_decisions(db_session, meeting, False)) == [
        "Offen",
        "Ohne Punkt",
    ]
    assert sorted(t.title for t in visible_tasks(db_session, meeting, False)) == [
        "Offen",
        "Ohne Punkt",
    ]
    assert sorted(t.title for t in visible_group_tasks(db_session, group, False)) == [
        "Offen",
        "Ohne Punkt",
    ]
    assert [d.filename for d in visible_documents(db_session, meeting, False)] == ["offen.pdf"]


def test_reader_with_the_right_sees_everything_in_agenda_order(
    db_session: Session, group: Group
) -> None:
    """The right shows all; items come in the order of the agenda."""
    meeting, _open_item, _secret_item = build_minutes(db_session, group)

    assert [i.title for i in visible_items(db_session, meeting, True)] == [
        "Probenplan",
        "Personalfrage",
    ]
    assert len(visible_decisions(db_session, meeting, True)) == 3
    assert len(visible_tasks(db_session, meeting, True)) == 3
    assert len(visible_documents(db_session, meeting, True)) == 2


def test_topics_follow_their_own_flag(db_session: Session, group: Group) -> None:
    """A confidential topic is hidden from readers without the right."""
    make_committee_topic(db_session, group, "Offen")
    make_committee_topic(db_session, group, "Geheim", confidential=True)

    assert [t.title for t in visible_topics(db_session, group, False)] == ["Offen"]
    assert sorted(t.title for t in visible_topics(db_session, group, True)) == ["Geheim", "Offen"]
    assert [t.title for t in visible_topics(db_session, group, True, statuses=("done",))] == []


def test_confidential_object_ids_name_what_history_pages_must_hide(
    db_session: Session, group: Group
) -> None:
    """Item, topic, decision and task of a confidential item are listed, the rest is not."""
    meeting, open_item, secret_item = build_minutes(db_session, group)
    topic = make_committee_topic(db_session, group, "Geheim", confidential=True)

    ids = confidential_object_ids(db_session, group.id)

    assert secret_item.id in ids
    assert topic.id in ids
    assert open_item.id not in ids
    assert len(ids) == 4


def test_snapshot_checksum_is_stable_and_does_not_depend_on_key_order(
    db_session: Session, group: Group
) -> None:
    """Building twice, reading back from the database and reordering keys give one checksum."""
    meeting, _open_item, _secret_item = build_minutes(db_session, group)
    set_attendance(db_session, group, meeting, Person(name="Gast"), AttendanceStatus.GUEST)

    # Closing numbers the decisions, so they have their numbers before the first snapshot
    assign_numbers(db_session, meeting)
    first = build_snapshot(db_session, meeting)
    second = build_snapshot(db_session, meeting)
    reordered = dict(reversed(list(first.items())))

    assert first == second
    assert snapshot_checksum(first) == snapshot_checksum(second) == snapshot_checksum(reordered)
    assert len(snapshot_checksum(first)) == 64
    # Stored and read back through JSONB
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, make_user(db_session, "Anna"), require_signatures=False)
    db_session.commit()
    db_session.expire_all()
    assert snapshot_checksum(meeting.snapshot) == snapshot_checksum(first)


def test_a_change_changes_the_checksum(db_session: Session, group: Group) -> None:
    """A task done or a text edited moves the checksum."""
    meeting, open_item, _secret_item = build_minutes(db_session, group)
    before = snapshot_checksum(build_snapshot(db_session, meeting))

    create_task(db_session, group, meeting, TaskValues(title="Noch eine"))

    assert snapshot_checksum(build_snapshot(db_session, meeting)) != before


def test_snapshot_holds_living_objects_as_they_stand(db_session: Session, group: Group) -> None:
    """Attendance, tasks with people, appointments, birthdays and links with their state."""
    anna = add_member(db_session, group, make_user(db_session, "Anna Beispiel"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group, DAY)
    add_section(
        db_session, group, meeting, name="Vorstand", blocks=(BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS)
    )
    section = make_committee_section(db_session, group, meeting, "Musik")
    item = make_committee_item(db_session, group, section, "Probenplan")
    earlier = make_committee_meeting(db_session, group, date(2027, 4, 14))
    carried = create_task(db_session, group, earlier, TaskValues(title="Noch offen"))
    create_task(
        db_session,
        group,
        meeting,
        TaskValues(
            title="Notenmappen",
            assignees=(AssigneeValues(Person(membership_id=anna.id), tentative=True),),
        ),
    )
    set_attendance(
        db_session, group, meeting, Person(membership_id=anna.id), AttendanceStatus.PRESENT
    )
    db_session.add_all(
        [
            CommitteeAppointment(
                group_id=group.id,
                title="Sommerfest Musterhausen",
                starts_on=date(2027, 7, 3),
                starts_at=time(14, 0),
                status=AppointmentStatus.ACCEPTED,
            ),
            CommitteeAppointment(
                group_id=group.id,
                title="Schon vorbei",
                starts_on=date(2027, 5, 1),
                status=AppointmentStatus.ACCEPTED,
            ),
            CommitteeBirthday(
                group_id=group.id,
                name="Max Beispiel",
                day=date(2027, 6, 1),
                age=70,
                gift_amount=Decimal("25.00"),
            ),
            CommitteeBirthday(group_id=group.id, name="Zu spät", day=date(2028, 1, 1)),
            CommitteeItemLink(
                group_id=group.id,
                item_id=item.id,
                kind="organisation.project",
                ref_id=uuid.uuid4(),
                label="Sommerfest",
                status_snapshot={"status": "planning"},
            ),
        ]
    )
    db_session.commit()

    snapshot = build_snapshot(db_session, meeting)

    assert snapshot["attendance"] == [
        {"name": "Anna Beispiel", "membership_id": str(anna.id), "status": "present"}
    ]
    tasks = {task["title"]: task for task in snapshot["tasks"]}
    assert tasks["Notenmappen"]["assignees"] == [{"name": "Anna Beispiel", "tentative": True}]
    assert tasks["Noch offen"]["meeting_id"] == str(earlier.id)
    assert carried.id and snapshot["tasks"][0]["title"] == "Notenmappen"
    assert [a["title"] for a in snapshot["appointments"]] == ["Sommerfest Musterhausen"]
    assert [b["name"] for b in snapshot["birthdays"]] == ["Max Beispiel"]
    assert snapshot["birthdays"][0]["gift_amount"] == "25.00"
    assert snapshot["links"][0]["status_snapshot"] == {"status": "planning"}
    assert snapshot["links"][0]["label"] == "Sommerfest"


def test_snapshot_without_blocks_has_no_appointments_or_birthdays(
    db_session: Session, group: Group
) -> None:
    """Only sections with the building blocks pull in appointments and birthdays."""
    meeting = make_committee_meeting(db_session, group, DAY)
    db_session.add(CommitteeAppointment(group_id=group.id, title="Termin", starts_on=DAY))
    db_session.commit()

    snapshot = build_snapshot(db_session, meeting)

    assert (snapshot["appointments"], snapshot["birthdays"]) == ([], [])


def test_visible_snapshot_drops_confidential_entries(db_session: Session, group: Group) -> None:
    """The snapshot keeps them, a reader without the right does not get them."""
    meeting, _open_item, _secret_item = build_minutes(db_session, group)
    snapshot = build_snapshot(db_session, meeting)

    shown = visible_snapshot(snapshot, False)

    assert [i["title"] for i in snapshot["items"]] == ["Probenplan", "Personalfrage"]
    assert [i["title"] for i in shown["items"]] == ["Probenplan"]
    assert sorted(t["title"] for t in shown["tasks"]) == ["Offen", "Ohne Punkt"]
    assert sorted(d["text"] for d in shown["decisions"]) == ["Offen", "Ohne Punkt"]
    assert visible_snapshot(snapshot, True) == snapshot
    assert visible_snapshot(None, False) == {}


def test_links_of_a_confidential_item_need_the_right(db_session: Session, group: Group) -> None:
    """``visible_links`` takes one item or several and filters by the item."""
    _meeting, open_item, secret_item = build_minutes(db_session, group)
    for item, label in ((open_item, "Sommerfest"), (secret_item, "Entlassung")):
        db_session.add(
            CommitteeItemLink(
                group_id=group.id,
                item_id=item.id,
                kind="organisation.project",
                ref_id=uuid.uuid4(),
                label=label,
            )
        )
    db_session.commit()
    both = [open_item, secret_item]

    assert [link.label for link in visible_links(db_session, both, False)] == ["Sommerfest"]
    assert [link.label for link in visible_links(db_session, secret_item, False)] == []
    assert sorted(link.label for link in visible_links(db_session, both, True)) == [
        "Entlassung",
        "Sommerfest",
    ]
    assert visible_links(db_session, [], True) == []


def test_documents_of_a_confidential_item_load_only_with_the_right(
    db_session: Session, group: Group
) -> None:
    """``document_in_group`` answers like a missing id for a reader without the right."""
    meeting, _open_item, _secret_item = build_minutes(db_session, group)
    documents = {d.filename: d for d in visible_documents(db_session, meeting, True)}
    other = make_group(db_session, "nachbar")

    assert (
        document_in_group(db_session, group, documents["offen.pdf"].id, can_confidential=False)
        is documents["offen.pdf"]
    )
    assert (
        document_in_group(db_session, group, documents["geheim.pdf"].id, can_confidential=True)
        is documents["geheim.pdf"]
    )
    with pytest.raises(LookupError):
        document_in_group(db_session, group, documents["geheim.pdf"].id, can_confidential=False)
    with pytest.raises(LookupError):
        document_in_group(db_session, other, documents["offen.pdf"].id, can_confidential=True)
    with pytest.raises(LookupError):
        document_in_group(db_session, group, uuid.uuid4(), can_confidential=True)
