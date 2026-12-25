# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of tasks and decisions of the committee (#597).

The forms at an item (add, change, tick off, delete), "Offen aus früheren Sitzungen", the page
"Aufgaben" with its filters and the handover to a project, the decision book with its search and
the CSV export, rights (200, 403, 404, module off), confidential items missing without
``ausschuss.vertraulich`` and refused entries. Groups, names and dates are invented.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_topic,
    make_group,
    make_project,
)
from tests.helpers import log_in
from tests.race_helpers import delete_while_waiting
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeSection,
    CommitteeTask,
    CommitteeTaskStatus,
    Group,
    MeetingStatus,
    PlanningTask,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, OWN, READ, TEMPLATES, WRITE
from tutti.modules.ausschuss.appointments import AppointmentValues, create_appointment
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import (
    DecisionValues,
    assign_numbers,
    create_decision,
    set_replaced,
)
from tutti.modules.ausschuss.meetings import add_section, reopen_meeting
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task

BASE = "/g/beispiel/committee"
SECRET = "Gehalt der Dirigentin"
DAY = date(2027, 5, 12)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


@pytest.fixture
def meeting(db_session: Session, group: Group) -> CommitteeMeeting:
    """Creates a running meeting with one open and one confidential item.

    :return: The meeting.
    """
    meeting = make_committee_meeting(db_session, group, DAY, title="Sitzung Mai")
    section = add_section(db_session, group, meeting, name="Vorstand")
    make_committee_item(db_session, group, section, "Probenraum")
    make_committee_item(db_session, group, section, SECRET, confidential=True)
    meeting.status = MeetingStatus.RUNNING
    db_session.commit()
    return meeting


def item_of(db: Session, meeting: CommitteeMeeting, *, confidential: bool = False) -> CommitteeItem:
    """Loads one of the two items of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :param confidential: Which of the two items.
    :return: The item.
    """
    db.expire_all()
    return db.scalars(
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeSection.id == CommitteeItem.section_id)
        .where(
            CommitteeSection.meeting_id == meeting.id, CommitteeItem.confidential == confidential
        )
    ).one()


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who reads and writes, without the right for confidential items.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE)
    return client


def make_task(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    item: CommitteeItem | None,
    **fields: object,
) -> CommitteeTask:
    """Creates a task through the service.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param meeting: The meeting.
    :param item: The item it hangs at, or none.
    :param fields: Further fields of ``TaskValues``.
    :return: The task.
    """
    values = {"title": "Angebot einholen", **fields}
    task = create_task(
        db,
        group,
        meeting,
        TaskValues(item_id=item.id if item else None, **values),  # type: ignore[arg-type]
    )
    db.commit()
    return task


def make_decision(
    db: Session,
    group: Group,
    meeting: CommitteeMeeting,
    item: CommitteeItem | None,
    **fields: object,
) -> CommitteeDecision:
    """Creates a decision through the service.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param meeting: The meeting.
    :param item: The item it hangs at, or none.
    :param fields: Further fields of ``DecisionValues``.
    :return: The decision.
    """
    values = {"text": "Neue Becken kaufen", **fields}
    decision = create_decision(
        db,
        group,
        meeting,
        DecisionValues(item_id=item.id if item else None, **values),  # type: ignore[arg-type]
    )
    db.commit()
    return decision


def close(db: Session, meeting: CommitteeMeeting) -> None:
    """Numbers the decisions and locks the minutes the way closing does.

    :param db: Database session, committed at the end.
    :param meeting: The meeting.
    """
    assign_numbers(db, meeting)
    meeting.status = MeetingStatus.FINAL
    db.commit()


# --- Access -----------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/tasks", "/decisions", "/decisions.csv"])
def test_pages_follow_the_read_right_and_the_module_switch(
    client: TestClient, settings: Settings, db_session: Session, group: Group, path: str
) -> None:
    """A reader gets 200, a plain member 403, a group with the module off 404."""
    sign_in(client, settings, db_session, group, READ)
    assert client.get(f"{BASE}{path}").status_code == 200

    other = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Ohne Recht")
    log_in(other, user, settings)
    assert other.get(f"{BASE}{path}").status_code == 403

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}{path}").status_code == 404


def test_reader_sees_the_lists_without_buttons(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Without ``ausschuss.schreiben`` the pages show tasks and decisions but no forms."""
    item = item_of(db_session, meeting)
    make_task(db_session, group, meeting, item, title="Becken prüfen")
    make_decision(db_session, group, meeting, item)
    sign_in(client, settings, db_session, group, READ)

    tasks = client.get(f"{BASE}/tasks").text
    minutes = client.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert "Becken prüfen" in tasks and "task-modal" not in tasks
    assert "Becken prüfen" in minutes and "Neue Becken kaufen" in minutes
    assert "task-modal" not in minutes and "data-new-task" not in minutes


def test_writer_form_routes_need_the_write_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Every form route answers 403 to a reader."""
    item = item_of(db_session, meeting)
    task = make_task(db_session, group, meeting, item)
    decision = make_decision(db_session, group, meeting, item)
    sign_in(client, settings, db_session, group, READ)
    data = {"title": "x", "text": "x"}

    for path in (
        f"/meetings/{meeting.id}/tasks",
        f"/tasks/{task.id}",
        f"/tasks/{task.id}/status",
        f"/tasks/{task.id}/delete",
        f"/tasks/{task.id}/handover",
        f"/meetings/{meeting.id}/decisions",
        f"/decisions/{decision.id}",
        f"/decisions/{decision.id}/delete",
    ):
        assert client.post(f"{BASE}{path}", data=data).status_code == 403, path


def test_foreign_objects_answer_404(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A meeting, task or decision of another group does not exist for the writer."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    other = make_committee_meeting(db_session, foreign, DAY)
    section = add_section(db_session, foreign, other, name="Vorstand")
    item = make_committee_item(db_session, foreign, section, "Fremd")
    task = make_task(db_session, foreign, other, item)
    decision = make_decision(db_session, foreign, other, item)

    assert writer.post(f"{BASE}/meetings/{other.id}/tasks", data={"title": "x"}).status_code == 404
    assert writer.post(f"{BASE}/tasks/{task.id}", data={"title": "x"}).status_code == 404
    assert writer.post(f"{BASE}/tasks/{task.id}/status", data={"status": "done"}).status_code == 404
    assert writer.post(f"{BASE}/decisions/{decision.id}", data={"text": "x"}).status_code == 404
    # An item of another group named in the form of an own meeting
    own = writer.post(
        f"{BASE}/meetings/{meeting.id}/tasks", data={"title": "x", "item": str(item.id)}
    )
    assert own.status_code == 404


# --- Confidential -----------------------------------------------------------------------------


def test_confidential_tasks_and_decisions_are_missing_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Pages, counts, the book and the CSV leave them out; with the right they are there."""
    secret = item_of(db_session, meeting, confidential=True)
    make_task(db_session, group, meeting, secret, title="Gehaltsrunde vorbereiten")
    hidden = make_decision(db_session, group, meeting, secret, text="Gehalt um 100 Euro erhöhen")
    close(db_session, meeting)
    sign_in(client, settings, db_session, group, READ, WRITE)

    for path in (
        "/tasks?status=all",
        "/decisions",
        "/decisions.csv",
        f"/meetings/{meeting.id}/minutes",
        f"/meetings/{meeting.id}",
    ):
        page = client.get(f"{BASE}{path}").text
        assert "Gehaltsrunde" not in page and "Gehalt um 100" not in page, path
    assert client.post(f"{BASE}/decisions/{hidden.id}", data={"text": "x"}).status_code == 404

    second = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Vertraut", READ, WRITE, CONFIDENTIAL)
    log_in(second, user, settings)
    assert "Gehaltsrunde vorbereiten" in second.get(f"{BASE}/tasks?status=all").text
    assert "Gehalt um 100 Euro erhöhen" in second.get(f"{BASE}/decisions").text
    assert "Gehalt um 100" in second.get(f"{BASE}/decisions.csv").text
    # A year that is no number filters nothing
    page = second.get(f"{BASE}/decisions", params={"year": "²"})
    assert page.status_code == 200 and "Gehalt um 100 Euro erhöhen" in page.text


# --- Tasks at an item -------------------------------------------------------------------------


def test_task_with_two_people_and_a_name_is_added_and_listed(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The dialog makes a task with members, a seat holder's name and an unsure free name."""
    item = item_of(db_session, meeting)
    _anna_user, anna = with_permissions(db_session, group, "Anna Beispiel", READ)
    _ben_user, ben = with_permissions(db_session, group, "Ben Muster", READ)

    answer = writer.post(
        f"{BASE}/meetings/{meeting.id}/tasks",
        data={
            "title": "Probenraum klären",
            "item": str(item.id),
            "member": [str(anna.id), str(ben.id)],
            "names": "Cora Gast?\nDora Gast",
            "due_on": "2027-06-09",
            "note": "Schlüssel nicht vergessen",
            "return_to": f"{BASE}/meetings/{meeting.id}/minutes#item-{item.id}",
        },
    )

    assert answer.status_code == 200
    assert "Aufgabe angelegt." in answer.text
    task = db_session.scalars(select(CommitteeTask)).one()
    assert (task.title, task.due_on, task.item_id) == (
        "Probenraum klären",
        date(2027, 6, 9),
        item.id,
    )
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    for text in ("Probenraum klären", "Anna Beispiel", "Ben Muster", "Cora Gast?", "Dora Gast"):
        assert text in page
    assert "Schlüssel nicht vergessen" in page
    assert f"{BASE}/tasks" in page and "committee-work.js" in page


def test_task_appears_for_both_people_under_for_me(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """A task with two people is on the own page of each of them (acceptance)."""
    item = item_of(db_session, meeting)
    first, first_member = with_permissions(db_session, group, "Anna Beispiel", OWN)
    second, second_member = with_permissions(db_session, group, "Ben Muster", OWN)
    make_task(
        db_session,
        group,
        meeting,
        item,
        title="Plakate drucken",
        assignees=(
            AssigneeValues(person=_person(first_member)),
            AssigneeValues(person=_person(second_member)),
        ),
    )

    for user in (first, second):
        log_in(client, user, settings)
        page = client.get(f"{BASE}/mine")
        assert page.status_code == 200 and "Plakate drucken" in page.text


def _person(membership):  # noqa: ANN001, ANN202
    """Names a member as a person of a task.

    :param membership: The member.
    :return: The person.
    """
    from tutti.modules.ausschuss.common import Person

    return Person(membership_id=membership.id)


def test_refused_task_entries_come_back_as_a_toast(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A missing title, a bad day and a bad id are refused with a message, nothing is saved."""
    item = item_of(db_session, meeting)
    url = f"{BASE}/meetings/{meeting.id}/tasks"

    empty = writer.post(url, data={"title": "  ", "item": str(item.id)})
    bad_day = writer.post(url, data={"title": "x", "due_on": "morgen"})
    bad_member = writer.post(url, data={"title": "x", "member": ["kein-id"]})

    assert "Der Titel fehlt" in empty.text or "Titel" in empty.text
    assert "gültiges Datum" in bad_day.text
    assert "Dieses Mitglied gibt es nicht." in bad_member.text
    assert db_session.scalars(select(CommitteeTask)).all() == []


def test_task_is_changed_ticked_off_and_deleted(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Change, tick off and delete work while the minutes are open."""
    item = item_of(db_session, meeting)
    task = make_task(db_session, group, meeting, item)

    changed = writer.post(
        f"{BASE}/tasks/{task.id}",
        data={"title": "Angebot prüfen", "due_on": "2027-07-01", "status": "in_progress"},
    )
    ticked = writer.post(f"{BASE}/tasks/{task.id}/status", data={"status": "done"})
    db_session.expire_all()
    row = db_session.get(CommitteeTask, task.id)
    assert (row.title, row.due_on, row.status) == (
        "Angebot prüfen",
        date(2027, 7, 1),
        CommitteeTaskStatus.DONE,
    )
    assert changed.status_code == 200 and ticked.status_code == 200
    assert row.completed_at is not None

    bad = writer.post(f"{BASE}/tasks/{task.id}/status", data={"status": "kaputt"})
    assert "Diesen Status gibt es nicht." in bad.text

    writer.post(f"{BASE}/tasks/{task.id}/delete", data={})
    assert db_session.scalars(select(CommitteeTask)).all() == []


def test_after_closing_only_status_due_day_note_and_people_change(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The title stays, deleting is refused, the due day and the tick still work."""
    item = item_of(db_session, meeting)
    task = make_task(db_session, group, meeting, item)
    close(db_session, meeting)

    renamed = writer.post(f"{BASE}/tasks/{task.id}", data={"title": "Anders"})
    moved = writer.post(
        f"{BASE}/tasks/{task.id}", data={"title": "Angebot einholen", "due_on": "2027-08-01"}
    )
    deleted = writer.post(f"{BASE}/tasks/{task.id}/delete", data={})
    ticked = writer.post(f"{BASE}/tasks/{task.id}/status", data={"status": "done"})

    assert "nicht mehr ändern" in renamed.text
    assert moved.status_code == 200 and deleted.status_code == 200 and ticked.status_code == 200
    db_session.expire_all()
    row = db_session.get(CommitteeTask, task.id)
    assert (row.title, row.due_on, row.status) == (
        "Angebot einholen",
        date(2027, 8, 1),
        CommitteeTaskStatus.DONE,
    )
    page = writer.get(f"{BASE}/tasks?status=all").text
    assert "Angebot einholen" in page and "data-task=" in page


def test_open_tasks_of_earlier_meetings_are_listed_and_ticked_off_first(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The minutes of a running meeting list what is still open, ticking it off removes it."""
    earlier = make_committee_meeting(db_session, group, DAY - timedelta(days=60), title="Alt")
    section = add_section(db_session, group, earlier, name="Vorstand")
    item = make_committee_item(db_session, group, section, "Alter Punkt")
    open_task = make_task(db_session, group, earlier, item, title="Noch offen")
    done_task = make_task(db_session, group, earlier, item, title="Schon fertig")
    writer.post(f"{BASE}/tasks/{done_task.id}/status", data={"status": "done"})

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Offen aus früheren Sitzungen" in page
    assert "Noch offen" in page and "Schon fertig" not in page
    assert page.index("Offen aus früheren Sitzungen") < page.index("Probenraum")

    writer.post(
        f"{BASE}/tasks/{open_task.id}/status",
        data={"status": "done", "return_to": f"{BASE}/meetings/{meeting.id}/minutes#offen"},
    )
    assert (
        "Offen aus früheren Sitzungen"
        not in writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    )


def test_planned_meeting_page_lists_open_tasks_too(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The page of a planned meeting shows the open tasks of earlier meetings."""
    earlier = make_committee_meeting(db_session, group, DAY - timedelta(days=60))
    make_task(db_session, group, earlier, None, title="Liegt noch")
    planned = make_committee_meeting(db_session, group, DAY, title="Geplant")

    assert "Liegt noch" in writer.get(f"{BASE}/meetings/{planned.id}").text


def test_reader_gets_no_tick_hint_and_no_circle_for_earlier_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The hint "Hake ab" is for writers; a reader sees the status as a badge, not a circle."""
    earlier = make_committee_meeting(db_session, group, DAY - timedelta(days=60))
    make_task(db_session, group, earlier, None, title="Liegt noch")
    planned = make_committee_meeting(db_session, group, DAY, title="Geplant")
    sign_in(client, settings, db_session, group, READ)

    page = client.get(f"{BASE}/meetings/{planned.id}").text

    assert "Liegt noch" in page
    assert "Hake ab" not in page
    assert "nw-task-check" not in page
    assert 'bi bi-circle"' not in page
    assert '<span class="nw-badge nw-badge-muted">Offen</span>' in page


def test_replaced_badge_names_the_number_or_a_short_text_and_the_csv_says_when_unnumbered(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A replacing decision without a number shows the start of its text, cut with an ellipsis."""
    earlier_meeting = make_committee_meeting(db_session, group, DAY - timedelta(days=90))
    old = make_decision(db_session, group, earlier_meeting, None, text="Probe montags")
    close(db_session, earlier_meeting)
    new = make_decision(
        db_session,
        group,
        meeting,
        None,
        text="Die Probe findet künftig donnerstags um 19 Uhr im Keller statt",
    )
    set_replaced(db_session, new, [old], can_confidential=True)
    db_session.commit()

    book = writer.get(f"{BASE}/decisions").text
    csv = writer.get(f"{BASE}/decisions.csv").text

    assert "Ersetzt durch Die Probe findet künftig donnerstags um…" in book
    assert "nw-badge-replaced" in book
    assert "(noch ohne Nummer)" in csv


def test_task_from_an_invitation_hangs_at_the_first_item_of_the_block(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """ "Aufgabe daraus" makes a task named after the answer, at the first item of the section."""
    meeting = make_committee_meeting(db_session, group, DAY)
    section = add_section(db_session, group, meeting, name="Termine", blocks=(BLOCK_APPOINTMENTS,))
    first = make_committee_item(db_session, group, section, "Erster")
    meeting.status = MeetingStatus.RUNNING
    invitation = create_appointment(
        db_session,
        group,
        AppointmentValues(
            title="Weinfest",
            starts_on=DAY + timedelta(days=100),
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.ACCEPTED,
        ),
    )
    db_session.commit()

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Aufgabe daraus" in page
    writer.post(f"{BASE}/meetings/{meeting.id}/appointments/{invitation.id}/task", data={})

    task = db_session.scalars(select(CommitteeTask)).one()
    assert (task.title, task.item_id) == ("Zusage schicken: Weinfest", first.id)


def test_task_from_an_appointment_without_item_shows_in_the_extra_section(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Without an item in the section the task hangs at none and has a section of its own."""
    meeting = make_committee_meeting(db_session, group, DAY)
    add_section(db_session, group, meeting, name="Termine", blocks=(BLOCK_APPOINTMENTS,))
    meeting.status = MeetingStatus.RUNNING
    invitation = create_appointment(
        db_session,
        group,
        AppointmentValues(
            title="Hoffest",
            starts_on=DAY + timedelta(days=50),
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.DECLINED,
        ),
    )
    db_session.commit()

    writer.post(f"{BASE}/meetings/{meeting.id}/appointments/{invitation.id}/task", data={})

    task = db_session.scalars(select(CommitteeTask)).one()
    assert (task.title, task.item_id) == ("Absage schicken: Hoffest", None)
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert 'id="ohne-punkt"' in page and "Absage schicken: Hoffest" in page


# --- Page "Aufgaben" --------------------------------------------------------------------------


def test_tasks_page_filters_and_counts(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Open, overdue and all, by person and by meeting; the counts tell open and overdue."""
    item = item_of(db_session, meeting)
    _user, anna = with_permissions(db_session, group, "Anna Beispiel", READ)
    make_task(
        db_session,
        group,
        meeting,
        item,
        title="Überfällige Sache",
        due_on=today() - timedelta(days=3),
        assignees=(AssigneeValues(person=_person(anna)),),
    )
    make_task(
        db_session,
        group,
        meeting,
        item,
        title="Zukünftige Sache",
        due_on=today() + timedelta(days=30),
        assignees=(AssigneeValues(person=_name("Zoe Gast")),),
    )
    finished = make_task(db_session, group, meeting, item, title="Erledigte Sache")
    writer.post(f"{BASE}/tasks/{finished.id}/status", data={"status": "done"})

    open_page = writer.get(f"{BASE}/tasks").text
    assert "Überfällige Sache" in open_page and "Zukünftige Sache" in open_page
    assert "Erledigte Sache" not in open_page
    assert "2 offen" in open_page and "1 überfällig" in open_page
    overdue = writer.get(f"{BASE}/tasks?status=overdue").text
    assert "Überfällige Sache" in overdue and "Zukünftige Sache" not in overdue
    assert "Erledigte Sache" in writer.get(f"{BASE}/tasks?status=done").text
    everything = writer.get(f"{BASE}/tasks?status=all").text
    assert all(
        t in everything for t in ("Überfällige Sache", "Zukünftige Sache", "Erledigte Sache")
    )
    by_person = writer.get(f"{BASE}/tasks?person={anna.id}").text
    assert "Überfällige Sache" in by_person and "Zukünftige Sache" not in by_person
    by_name = writer.get(f"{BASE}/tasks?person=name:zoe gast").text
    assert "Zukünftige Sache" in by_name and "Überfällige Sache" not in by_name
    by_meeting = writer.get(f"{BASE}/tasks?meeting={meeting.id}").text
    assert "Überfällige Sache" in by_meeting
    assert writer.get(f"{BASE}/tasks?meeting=kein-id&person=x&status=y").status_code == 200


def test_free_names_of_confidential_tasks_stay_out_of_the_filter_without_the_right(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A name that only occurs at a task of a confidential item is not offered to the writer."""
    make_task(
        db_session,
        group,
        meeting,
        item_of(db_session, meeting, confidential=True),
        title="Gehaltsrunde",
        assignees=(AssigneeValues(person=_name("Heimlich Gast")),),
    )
    make_task(
        db_session,
        group,
        meeting,
        item_of(db_session, meeting),
        assignees=(AssigneeValues(person=_name("Offen Gast")),),
    )

    page = writer.get(f"{BASE}/tasks?status=all").text

    assert "Offen Gast" in page
    assert "Heimlich Gast" not in page


def test_an_ended_seat_stays_a_choice_for_the_task_that_has_it(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The dialog lists an ended seat only when a task on the page is assigned to it."""
    used = CommitteeSeat(group_id=group.id, name="Ehemals Kasse", active_to=today() - timedelta(1))
    unused = CommitteeSeat(group_id=group.id, name="Ehemals Hut", active_to=today() - timedelta(1))
    db_session.add_all([used, unused])
    db_session.commit()
    make_task(
        db_session,
        group,
        meeting,
        item_of(db_session, meeting),
        assignees=(AssigneeValues(person=Person(), seat_id=used.id),),
    )

    for path in ("/tasks", f"/meetings/{meeting.id}/minutes"):
        page = writer.get(f"{BASE}{path}").text
        assert f'id="task-seat-{used.id}"' in page, path
        assert "Ehemals Kasse (beendet)" in page, path
        assert f'id="task-seat-{unused.id}"' not in page, path


def _name(name: str):  # noqa: ANN202
    """Names a free-text person of a task.

    :param name: The name.
    :return: The person.
    """
    from tutti.modules.ausschuss.common import Person

    return Person(name=name)


def test_handover_needs_the_right_of_the_organisation(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """Without ``organisation.schreiben`` the page offers nothing and the route is 403."""
    item = item_of(db_session, meeting)
    task = make_task(db_session, group, meeting, item)
    project = make_project(db_session, group, "Sommerfest")
    sign_in(client, settings, db_session, group, READ, WRITE)

    page = client.get(f"{BASE}/tasks").text
    assert "handover-modal" not in page
    assert (
        client.post(
            f"{BASE}/tasks/{task.id}/handover", data={"project": str(project.id)}
        ).status_code
        == 403
    )


def test_handover_makes_a_task_in_the_project_and_keeps_a_reference(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """The task is done here, the project has it, and the page links to it."""
    item = item_of(db_session, meeting)
    _user, anna = with_permissions(db_session, group, "Anna Beispiel", READ)
    task = make_task(
        db_session,
        group,
        meeting,
        item,
        title="Zelt bestellen",
        assignees=(AssigneeValues(person=_person(anna)),),
    )
    project = make_project(db_session, group, "Sommerfest")
    sign_in(
        client,
        settings,
        db_session,
        group,
        READ,
        WRITE,
        "organisation.schreiben",
        "organisation.lesen",
    )

    page = client.get(f"{BASE}/tasks").text
    assert "handover-modal" in page and "Sommerfest" in page
    answer = client.post(f"{BASE}/tasks/{task.id}/handover", data={"project": str(project.id)})

    assert answer.status_code == 200 and "übergeben" in answer.text
    db_session.expire_all()
    row = db_session.get(CommitteeTask, task.id)
    assert row.status == CommitteeTaskStatus.DONE and row.handover_id is not None
    created = db_session.scalars(select(PlanningTask)).one()
    assert (created.title, created.project_id) == ("Zelt bestellen", project.id)
    assert "Übergeben: " in client.get(f"{BASE}/tasks?status=all").text
    again = client.post(f"{BASE}/tasks/{task.id}/handover", data={"project": str(project.id)})
    assert "schon übergeben" in again.text
    missing = client.post(f"{BASE}/tasks/{task.id}/handover", data={"project": ""})
    assert "Projekt wählen" in missing.text
    reopened = client.post(f"{BASE}/tasks/{task.id}/status", data={"status": "open"})
    assert "an ein Projekt übergeben, dort wird sie weiterbearbeitet" in reopened.text
    db_session.expire_all()
    assert db_session.get(CommitteeTask, task.id).status == CommitteeTaskStatus.DONE


def test_handover_without_the_organisation_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, meeting
) -> None:
    """A group without the module Organisation has no target."""
    item = item_of(db_session, meeting)
    task = make_task(db_session, group, meeting, item)
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE)

    assert "handover-modal" not in client.get(f"{BASE}/tasks").text
    answer = client.post(f"{BASE}/tasks/{task.id}/handover", data={"project": str(uuid.uuid4())})
    assert answer.status_code == 404


# --- Decisions --------------------------------------------------------------------------------


def test_decision_is_noted_numbered_on_closing_and_found_in_the_book(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Votes, amount in German notation and condition are stored; the book shows the number."""
    item = item_of(db_session, meeting)
    answer = writer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={
            "text": "Neue Becken kaufen",
            "item": str(item.id),
            "result": "accepted",
            "votes_yes": "5",
            "votes_no": "1",
            "votes_abstain": "",
            "amount": "1.250,50",
            "condition": "erst nach einem zweiten Angebot",
        },
    )
    assert "Beschluss notiert." in answer.text
    decision = db_session.scalars(select(CommitteeDecision)).one()
    assert (decision.votes_yes, decision.votes_no, decision.votes_abstain) == (5, 1, None)
    assert decision.amount == Decimal("1250.50") and decision.number is None
    assert "Nummer folgt beim Abschluss" in writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Neue Becken" not in writer.get(f"{BASE}/decisions").text

    close(db_session, meeting)
    book = writer.get(f"{BASE}/decisions").text
    assert "2027-001" in book and "Neue Becken kaufen" in book
    assert "zweiten Angebot" in book and "1.250,50 €" in book
    assert "Ja 5 · Nein 1" in book


def test_a_thousands_dot_in_the_amount_of_a_decision(
    writer: TestClient, db_session: Session, meeting
) -> None:
    """ "1.000" without a comma is stored as a thousand euros, not as one euro (#1013)."""
    writer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={"text": "Neue Pauken kaufen", "result": "accepted", "amount": "1.000"},
    )
    decision = db_session.scalars(select(CommitteeDecision)).one()
    assert decision.amount == Decimal("1000.00")


def test_refused_decision_entries(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Empty text, bad votes, a bad amount and a bad result are refused."""
    url = f"{BASE}/meetings/{meeting.id}/decisions"

    assert "Beschluss" in writer.post(url, data={"text": ""}).text
    assert "ganze Zahl" in writer.post(url, data={"text": "x", "votes_yes": "viele"}).text
    assert "keine Zahl" in writer.post(url, data={"text": "x", "amount": "viel"}).text
    assert (
        "angenommen oder abgelehnt"
        in writer.post(url, data={"text": "x", "result": "vielleicht"}).text
    )
    assert db_session.scalars(select(CommitteeDecision)).all() == []


def test_decision_replaces_an_earlier_one_and_both_show_it(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Replacing is chosen in the dialog; the book shows both sides."""
    earlier_meeting = make_committee_meeting(db_session, group, DAY - timedelta(days=90))
    old = make_decision(db_session, group, earlier_meeting, None, text="Probe montags")
    close(db_session, earlier_meeting)

    writer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={"text": "Probe donnerstags", "replaces": [str(old.id)]},
    )
    new = db_session.scalars(select(CommitteeDecision).where(CommitteeDecision.id != old.id)).one()
    close(db_session, meeting)

    book = writer.get(f"{BASE}/decisions").text
    assert "Ersetzt durch 2027-002" in book
    assert "Hebt auf oder ersetzt" in book
    db_session.expire_all()
    assert db_session.get(CommitteeDecision, old.id).replaced_by_id == new.id
    minutes = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert "Probe donnerstags" in minutes


def test_decision_of_closed_minutes_is_read_only(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Changing or deleting a decision of closed minutes is refused."""
    item = item_of(db_session, meeting)
    decision = make_decision(db_session, group, meeting, item)
    close(db_session, meeting)

    changed = writer.post(f"{BASE}/decisions/{decision.id}", data={"text": "Anders"})
    deleted = writer.post(f"{BASE}/decisions/{decision.id}/delete", data={})

    assert (
        "abgeschlossen" in changed.text or "gesperrt" in changed.text or changed.status_code == 200
    )
    db_session.expire_all()
    assert db_session.get(CommitteeDecision, decision.id).text == "Neue Becken kaufen"
    assert deleted.status_code == 200


def test_decision_is_changed_and_deleted_while_open(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Change and delete work while the minutes are open."""
    item = item_of(db_session, meeting)
    decision = make_decision(db_session, group, meeting, item)

    writer.post(
        f"{BASE}/decisions/{decision.id}",
        data={"text": "Becken und Stöcke kaufen", "result": "rejected", "amount": "99.5"},
    )
    db_session.expire_all()
    row = db_session.get(CommitteeDecision, decision.id)
    assert (row.text, row.result.value, row.amount) == (
        "Becken und Stöcke kaufen",
        "rejected",
        Decimal("99.50"),
    )

    writer.post(f"{BASE}/decisions/{decision.id}/delete", data={})
    assert db_session.scalars(select(CommitteeDecision)).all() == []


def test_a_numbered_decision_is_not_deleted_after_reopening(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The delete button is gone, the route refuses, and the next number is still the next."""
    item = item_of(db_session, meeting)
    first = make_decision(db_session, group, meeting, item, text="Erster Beschluss")
    close(db_session, meeting)
    reopen_meeting(db_session, meeting, "Korrektur")
    db_session.commit()

    minutes = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    refused = writer.post(f"{BASE}/decisions/{first.id}/delete", data={})
    second = make_decision(db_session, group, meeting, item, text="Zweiter Beschluss")
    minutes_with_open = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    close(db_session, meeting)

    assert f"/decisions/{first.id}/delete" not in minutes
    assert f"/decisions/{second.id}/delete" in minutes_with_open
    assert "nummerierter Beschluss kann nicht gelöscht werden" in refused.text
    db_session.expire_all()
    assert db_session.get(CommitteeDecision, first.id) is not None
    assert (first.number, db_session.get(CommitteeDecision, second.id).number) == (1, 2)


def test_editing_a_decision_keeps_links_to_decisions_the_writer_cannot_see(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """A confidential earlier decision stays replaced, however the dialog was filled."""
    earlier_meeting = make_committee_meeting(db_session, group, DAY - timedelta(days=90))
    section = add_section(db_session, group, earlier_meeting, name="Vorstand")
    secret_item = make_committee_item(db_session, group, section, SECRET, confidential=True)
    secret = make_decision(db_session, group, earlier_meeting, secret_item, text="Gage Dirigentin")
    open_one = make_decision(db_session, group, earlier_meeting, None, text="Probe montags")
    close(db_session, earlier_meeting)
    new = make_decision(db_session, group, meeting, item_of(db_session, meeting), text="Neu")
    set_replaced(db_session, new, [secret, open_one], can_confidential=True)
    db_session.commit()

    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    writer.post(f"{BASE}/decisions/{new.id}", data={"text": "Neu geschrieben"})

    assert "Gage Dirigentin" not in page
    db_session.expire_all()
    assert db_session.get(CommitteeDecision, secret.id).replaced_by_id == new.id
    assert db_session.get(CommitteeDecision, open_one.id).replaced_by_id is None


def test_decision_book_search_year_rubric_amount_and_csv(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """The filters narrow the book, the CSV carries the same filters, bad values are reported."""
    item = item_of(db_session, meeting)
    make_decision(db_session, group, meeting, item, text="Becken kaufen", amount=Decimal("800"))
    make_decision(db_session, group, meeting, item, text="Probenplan ändern")
    close(db_session, meeting)

    everything = writer.get(f"{BASE}/decisions").text
    assert "Becken kaufen" in everything and "Probenplan ändern" in everything
    assert "Becken kaufen" not in writer.get(f"{BASE}/decisions?q=probenplan").text
    assert "Probenplan" not in writer.get(f"{BASE}/decisions?year=2027&q=Becken").text
    assert "Becken kaufen" not in writer.get(f"{BASE}/decisions?year=2020").text
    assert "Probenplan" not in writer.get(f"{BASE}/decisions?amount_min=500").text
    assert "Becken kaufen" not in writer.get(f"{BASE}/decisions?amount_max=500,00").text
    bad = writer.get(f"{BASE}/decisions?amount_min=viel")
    assert bad.status_code == 200 and "keine Zahl" in bad.text

    file = writer.get(f"{BASE}/decisions.csv?q=Becken")
    assert file.headers["content-type"].startswith("text/csv")
    assert "attachment" in file.headers["content-disposition"]
    assert "Becken kaufen" in file.text and "Probenplan" not in file.text
    assert "2027-001" in file.text and "800,00" in file.text
    assert "decisions.csv?q=Becken" in writer.get(f"{BASE}/decisions?q=Becken").text


def test_open_meeting_decisions_only_show_when_asked_for(
    writer: TestClient, db_session: Session, group: Group, meeting
) -> None:
    """Decisions of a meeting that is not closed have no number and only show with the box."""
    make_decision(db_session, group, meeting, item_of(db_session, meeting), text="Noch offen")

    assert "Noch offen" not in writer.get(f"{BASE}/decisions").text
    assert "Noch offen" in writer.get(f"{BASE}/decisions?open=1").text


def test_pages_work_without_any_data(writer: TestClient) -> None:
    """The empty states render."""
    assert "Keine Aufgaben gefunden." in writer.get(f"{BASE}/tasks").text
    assert "Keine Beschlüsse gefunden." in writer.get(f"{BASE}/decisions").text


@pytest.mark.parametrize(
    ("what", "action", "form"),
    [
        ("task", "tasks/{id}", {"title": "Neu", "status": "done"}),
        ("task", "tasks/{id}/status", {"status": "done"}),
        ("task", "tasks/{id}/delete", {}),
        ("own", "mine/tasks/{id}", {"status": "done"}),
        ("topic", "topics/{id}", {"title": "Neu"}),
        ("topic", "topics/{id}/status", {"status": "done"}),
        ("topic", "topics/{id}/delete", {}),
        ("decision", "decisions/{id}/adopt-bylaw", {}),
    ],
)
def test_what_was_deleted_a_moment_earlier_answers_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    meeting: CommitteeMeeting,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    action: str,
    form: dict[str, str],
) -> None:
    """A page that is still open gets the answer of a deleted entry, not an error (#1188)."""
    member = sign_in(client, settings, db_session, group, READ, WRITE, OWN, TEMPLATES)
    if what == "topic":
        row = make_committee_topic(db_session, group)
    elif what == "decision":
        row = make_decision(db_session, group, meeting, None)
    else:
        who = AssigneeValues(Person(membership_id=member.id))
        row = make_task(db_session, group, meeting, None, assignees=(who,))
    path = action.format(id=row.id)
    delete_while_waiting(monkeypatch, row)

    answer = client.post(f"{BASE}/{path}", data=form, follow_redirects=False)

    assert answer.status_code == 404, answer.text
