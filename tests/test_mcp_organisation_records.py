# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for single records of the organisation module (#863).

Covers ``organisation_record_tools.py`` (contacts, documents, notes, milestones, reservations,
links to setlists) and ``organisation_work_tools.py`` (tasks, own tasks, checklists, feedback)
against the real API of the test app: a dry run changes nothing in the database, the real run
does, and a member without the right gets the 403 or 404 of the API. Groups are invented.
"""

# ruff: noqa: F811
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_inventory_item, make_project, make_setlist, make_task
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    organisation_group,
    payload,
    token,
)
from tests.test_organisation_notes import pdf_bytes
from tutti.config import Settings
from tutti.models import (
    AttachmentKind,
    Group,
    PlanningAttachment,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningContactLink,
    PlanningFeedback,
    PlanningMilestone,
    PlanningNote,
    PlanningProject,
    PlanningReference,
    PlanningReservation,
    PlanningTask,
    TaskStatus,
    User,
)
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
    set_item_checked,
)
from tutti.modules.organisation.contacts import ContactValues, create_contact, link_contact
from tutti.modules.organisation.documents import add_document
from tutti.modules.organisation.feedback import create_feedback
from tutti.modules.organisation.notes import NoteValues, create_note
from tutti.modules.organisation.service import (
    MilestoneValues,
    Person,
    create_milestone,
    task_in_group,
)

EVENT_DAY = date(2027, 6, 12)
UNKNOWN = "00000000-0000-4000-8000-000000000000"


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session of the test.
    :param model: Mapped class.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def world(db: Session) -> tuple[Group, PlanningProject, Any]:
    """Creates the group with an organiser, a plain member and a project.

    :param db: Database session, committed at the end.
    :return: The group, the project (an event on ``EVENT_DAY``) and the membership of the organiser.
    """
    group = organisation_group(db)
    group.enabled_modules = sorted({*group.enabled_modules, "inventar", "noten"})
    db.commit()
    organiser = member(db, group, extra_roles=("organisation", "inventar"))
    member(db, group, subject=OTHER_SUBJECT)
    return (
        group,
        make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY),
        (organiser),
    )


def runner(client: Any, idp: FakeIdp, subject: str | None = None) -> Any:
    """Builds a function that calls a tool as a member and reads its answer.

    :param client: Client of the MCP app.
    :param idp: The fake provider.
    :param subject: Subject of the member, the organiser by default.
    :return: ``run(name, arguments)`` returning the parsed answer.
    """
    bearer = token(idp, subject) if subject else token(idp)

    def run(name: str, arguments: dict[str, Any]) -> Any:
        return payload(call_tool(client, bearer, name, arguments))

    return run


def test_contacts_and_their_links(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, change and delete a contact and its link: dry runs leave the database alone."""
    group, project, _ = world(db_session)
    contact = create_contact(db_session, group, ContactValues(name="Bau GmbH", phone="123"))
    link = link_contact(db_session, group, project, contact.id, "Lieferant")
    db_session.commit()
    pid, cid, lid = str(project.id), str(contact.id), str(link.id)
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        listed = run("list_contacts", {"query": "bau"})
        fetched = run("get_contact", {"contact_id": cid})
        dry = [
            run("create_contact", {"data": {"name": "Zelt AG"}}),
            run("update_contact", {"contact_id": cid, "data": {"phone": "999"}}),
            run(
                "update_contact_link",
                {"project_id": pid, "contact_link_id": lid, "data": {"role": "X"}},
            ),
            run("delete_contact_link", {"project_id": pid, "contact_link_id": lid}),
            run("delete_contact", {"contact_id": cid}),
        ]
        assert [item["written"] for item in dry] == [False] * 5
        assert dry[0]["would_create"]["name"] == "Zelt AG" and dry[1]["would_change"] == {
            "phone": "999"
        }
        assert (
            dry[2]["record"]["name"] == "Bau GmbH" and dry[3]["would_delete"]["role"] == "Lieferant"
        )
        assert dry[4]["would_delete"]["name"] == "Bau GmbH" and "hint" in dry[4]
        assert (
            count(db_session, PlanningContact) == 1 and count(db_session, PlanningContactLink) == 1
        )
        db_session.refresh(contact)
        db_session.refresh(link)
        assert contact.phone == "123" and link.role == "Lieferant"

        created = run("create_contact", {"data": {"name": "Zelt AG"}, "dry_run": False})
        run("update_contact", {"contact_id": cid, "data": {"phone": "999"}, "dry_run": False})
        run(
            "update_contact_link",
            {
                "project_id": pid,
                "contact_link_id": lid,
                "data": {"role": "Zeltbau"},
                "dry_run": False,
            },
        )
        db_session.refresh(contact)
        db_session.refresh(link)
        assert contact.phone == "999" and link.role == "Zeltbau"
        run("delete_contact_link", {"project_id": pid, "contact_link_id": lid, "dry_run": False})
        assert (
            count(db_session, PlanningContactLink) == 0 and count(db_session, PlanningContact) == 2
        )
        run("delete_contact", {"contact_id": cid, "dry_run": False})
    assert listed["count"] == 1 and fetched["name"] == "Bau GmbH" and created["written"] is True
    assert count(db_session, PlanningContact) == 1


def test_documents_notes_and_milestones(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Change and delete a document, a note and a milestone; dry runs write nothing."""
    group, project, organiser = world(db_session)
    task = make_task(db_session, project, "Genehmigung")
    document = add_document(
        db_session,
        settings,
        project,
        AttachmentKind.DOCUMENT,
        pdf_bytes(),
        "plan.pdf",
        title="Plan",
    )
    note = create_note(
        db_session, group, project, NoteValues(title="Zelt bestellt", body="Text"), None
    )
    milestone = create_milestone(
        db_session, group, project, MilestoneValues(name="Zelt steht", due_on=EVENT_DAY)
    )
    db_session.commit()
    pid = str(project.id)
    ids = {"document_id": str(document.id), "note_id": str(note.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        shown = [
            run("get_document", {"document_id": ids["document_id"]}),
            run("get_note", {"note_id": ids["note_id"]}),
        ]
        mine = {"project_id": pid, "milestone_id": str(milestone.id)}
        dry = [
            run(
                "update_document",
                {
                    "document_id": ids["document_id"],
                    "data": {"title": "Neu", "task_id": str(task.id)},
                },
            ),
            run("delete_document", {"document_id": ids["document_id"]}),
            run("update_note", {"note_id": ids["note_id"], "data": {"title": "Zelt da"}}),
            run("delete_note", {"note_id": ids["note_id"]}),
            run("update_milestone", {**mine, "data": {"reached_on": "2026-12-01"}}),
            run("delete_milestone", mine),
        ]
        assert [item["written"] for item in dry] == [False] * 6
        assert (
            dry[1]["would_delete"]["title"] == "Plan" and dry[4]["record"]["name"] == "Zelt steht"
        )
        assert count(db_session, PlanningAttachment) == 1 and count(db_session, PlanningNote) == 1
        assert count(db_session, PlanningMilestone) == 1
        for entry in (document, note, milestone):
            db_session.refresh(entry)
        assert (document.title, note.title, milestone.reached_on) == ("Plan", "Zelt bestellt", None)

        run(
            "update_document",
            {
                "document_id": ids["document_id"],
                "data": {"title": "Neu", "task_id": str(task.id)},
                "dry_run": False,
            },
        )
        run(
            "update_note",
            {"note_id": ids["note_id"], "data": {"title": "Zelt da"}, "dry_run": False},
        )
        run("update_milestone", {**mine, "data": {"reached_on": "2026-12-01"}, "dry_run": False})
        for entry in (document, note, milestone):
            db_session.refresh(entry)
        assert (document.title, document.task_id) == ("Neu", task.id)
        assert note.title == "Zelt da" and milestone.reached_on == date(2026, 12, 1)
        for name, arguments in (
            ("delete_document", {"document_id": ids["document_id"]}),
            ("delete_note", {"note_id": ids["note_id"]}),
            ("delete_milestone", mine),
        ):
            run(name, {**arguments, "dry_run": False})
    assert shown[0]["filename"] == "plan.pdf" and shown[1]["title"] == "Zelt bestellt"
    assert count(db_session, PlanningAttachment) == count(db_session, PlanningNote) == 0
    assert count(db_session, PlanningMilestone) == 0
    assert organiser is not None


def test_tasks_checklists_and_feedback(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Read and delete a task, tick it off with update_task, and manage a checklist and feedback."""
    group, project, organiser = world(db_session)
    task = make_task(db_session, project, "Plakate drucken")
    checklist = create_checklist(
        db_session,
        group,
        project,
        ChecklistValues(name="Packliste"),
        [ItemValues(title="Zelt"), ItemValues(title="Tische")],
    )
    first = db_session.scalars(
        select(PlanningChecklistItem).where(PlanningChecklistItem.title == "Zelt")
    ).one()
    set_item_checked(db_session, first, True, db_session.get(User, organiser.user_id))
    feedback, _ = create_feedback(
        db_session, group, project, "Zu wenig Tische", db_session.get(User, organiser.user_id)
    )
    db_session.commit()
    tid, cid, fid = str(task.id), str(checklist.id), str(feedback.id)
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        read = [run("get_task", {"task_id": tid}), run("get_checklist", {"checklist_id": cid})]
        dry = [
            run("delete_task", {"task_id": tid}),
            run("update_checklist", {"checklist_id": cid, "data": {"name": "Material"}}),
            run("reset_checklist", {"checklist_id": cid}),
            run("delete_checklist_item", {"checklist_id": cid, "item_id": str(first.id)}),
            run("delete_checklist", {"checklist_id": cid}),
            run("delete_feedback", {"feedback_id": fid}),
        ]
        assert [item["written"] for item in dry] == [False] * 6
        assert (
            dry[2]["would_clear"] == 1
            and dry[2]["of"] == 2
            and dry[4]["would_delete"]["total"] == 2
        )
        assert dry[5]["would_delete"]["text"] == "Zu wenig Tische"
        db_session.refresh(checklist)
        db_session.refresh(first)
        assert checklist.name == "Packliste" and first.checked_at is not None
        assert (
            count(db_session, PlanningChecklistItem) == 2
            and count(db_session, PlanningFeedback) == 1
        )

        ticked = run("update_task", {"task_id": tid, "status": "done"})
        db_session.refresh(task)
        assert ticked["status"] == "done" and task.status == TaskStatus.DONE
        run(
            "update_checklist",
            {"checklist_id": cid, "data": {"name": "Material"}, "dry_run": False},
        )
        db_session.refresh(checklist)
        assert checklist.name == "Material"
        run("reset_checklist", {"checklist_id": cid, "dry_run": False})
        db_session.refresh(first)
        assert first.checked_at is None
        run(
            "delete_checklist_item",
            {"checklist_id": cid, "item_id": str(first.id), "dry_run": False},
        )
        assert count(db_session, PlanningChecklistItem) == 1
        run("delete_checklist", {"checklist_id": cid, "dry_run": False})
        run("delete_feedback", {"feedback_id": fid, "dry_run": False})
        run("delete_task", {"task_id": tid, "dry_run": False})
    assert read[0]["title"] == "Plakate drucken" and read[1]["total"] == 2
    assert count(db_session, PlanningChecklist) == 0 and count(db_session, PlanningFeedback) == 0
    assert count(db_session, PlanningTask) == 0 and count(db_session, PlanningChecklistItem) == 0


def test_my_tasks(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """A member sets the status of own tasks, adds a note and ticks an own item."""
    group, project, organiser = world(db_session)
    task = make_task(db_session, project, "Bühne bauen", assignee_membership_id=organiser.id)
    other = make_task(db_session, project, "Fremde Aufgabe")
    create_checklist(
        db_session,
        group,
        project,
        ChecklistValues(name="Aufbau"),
        [ItemValues(title="Kabel", assignee=Person(membership_id=organiser.id))],
    )
    item = db_session.scalars(select(PlanningChecklistItem)).one()
    db_session.commit()
    tid = str(task.id)
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        overview = run("get_my_organisation_tasks", {})
        dry = [
            run("set_my_task_status", {"task_id": tid, "status": "in_progress"}),
            run("add_my_task_note", {"task_id": tid, "note": "Holz ist da"}),
            run("check_my_checklist_item", {"item_id": str(item.id)}),
        ]
        assert [entry["written"] for entry in dry] == [False] * 3
        assert dry[0]["task"]["title"] == "Bühne bauen" and dry[2]["item"]["title"] == "Kabel"
        db_session.refresh(task)
        db_session.refresh(item)
        assert task.status == TaskStatus.OPEN and item.checked_at is None
        foreign = call_tool(
            client,
            token(idp),
            "set_my_task_status",
            {"task_id": str(other.id), "status": "done", "dry_run": False},
        )

        run("set_my_task_status", {"task_id": tid, "status": "in_progress", "dry_run": False})
        noted = run("add_my_task_note", {"task_id": tid, "note": "Holz ist da", "dry_run": False})
        ticked = run("check_my_checklist_item", {"item_id": str(item.id), "dry_run": False})
    db_session.refresh(task)
    assert task.status == TaskStatus.IN_PROGRESS
    assert [entry["title"] for entry in overview["open"]] == ["Bühne bauen"]
    assert overview["checklist_items"][0]["title"] == "Kabel"
    assert noted["task"]["notes"][0]["note"] == "Holz ist da" and ticked["item"]["checked"] is True
    assert "404" in error_text(foreign)
    assert task_in_group(db_session, group, other.id).status == TaskStatus.OPEN


def test_reservations_and_setlist_links(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Change and cancel a reservation and unlink a setlist; dry runs write nothing."""
    group, project, _ = world(db_session)
    item = make_inventory_item(db_session, group, "Festzelt", quantity=3)
    setlist = make_setlist(db_session, group, "Sommerkonzert")
    reservation = PlanningReservation(
        group_id=group.id,
        project_id=project.id,
        kind="inventar.item",
        object_id=item.id,
        quantity=1,
        starts_on=date(2027, 6, 11),
        ends_on=date(2027, 6, 13),
    )
    reference = PlanningReference(
        group_id=group.id, project_id=project.id, kind="noten.setlist", object_id=setlist.id
    )
    db_session.add_all([reservation, reference])
    db_session.commit()
    rid, pid, ref = str(reservation.id), str(project.id), str(reference.id)
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        shown = run("get_reservation", {"reservation_id": rid})
        dry = [
            run("update_reservation", {"reservation_id": rid, "data": {"quantity": 2}}),
            run("delete_reservation", {"reservation_id": rid}),
            run("delete_project_setlist_link", {"project_id": pid, "reference_id": ref}),
        ]
        assert [entry["written"] for entry in dry] == [False] * 3
        assert (
            dry[0]["would_change"] == {"quantity": 2}
            and dry[2]["would_delete"]["label"] == "Sommerkonzert"
        )
        db_session.refresh(reservation)
        assert reservation.quantity == 1 and count(db_session, PlanningReference) == 1

        run(
            "update_reservation", {"reservation_id": rid, "data": {"quantity": 2}, "dry_run": False}
        )
        db_session.refresh(reservation)
        assert reservation.quantity == 2
        run("delete_reservation", {"reservation_id": rid, "dry_run": False})
        run(
            "delete_project_setlist_link",
            {"project_id": pid, "reference_id": ref, "dry_run": False},
        )
    assert shown["quantity"] == 1 and count(db_session, PlanningReservation) == 0
    assert count(db_session, PlanningReference) == 0


def test_refusals_come_through(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets the 403 of the API, an unknown or foreign id the 404, a bad value 422."""
    group, project, _ = world(db_session)
    note = create_note(db_session, group, project, NoteValues(title="Intern"), None)
    contact = create_contact(db_session, group, ContactValues(name="Bau GmbH"))
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        plain = token(idp, OTHER_SUBJECT)
        refused = [
            call_tool(client, plain, "delete_note", {"note_id": str(note.id), "dry_run": False}),
            call_tool(
                client,
                plain,
                "update_contact",
                {"contact_id": str(contact.id), "data": {"note": "x"}, "dry_run": False},
            ),
        ]
        unknown = [
            call_tool(client, token(idp), "delete_note", {"note_id": UNKNOWN}),
            call_tool(client, token(idp), "get_task", {"task_id": UNKNOWN}),
            call_tool(
                client,
                token(idp),
                "delete_milestone",
                {"project_id": str(project.id), "milestone_id": UNKNOWN},
            ),
        ]
        emptied = call_tool(
            client, token(idp), "update_note", {"note_id": str(note.id), "data": {"title": None}}
        )
        nothing = call_tool(
            client, token(idp), "update_note", {"note_id": str(note.id), "data": {}}
        )
    assert all("403" in error_text(result) for result in refused)
    assert all("404" in error_text(result) for result in unknown)
    assert "Das Feld braucht einen Wert." in error_text(emptied)
    assert "Keine Änderung" in error_text(nothing)
    assert count(db_session, PlanningNote) == 1 and count(db_session, PlanningContact) == 1


def test_own_tasks_reach_old_and_dropped_tasks_through_the_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A task finished long ago can be reopened, a dropped one gives the 422 of the API."""
    _, project, organiser = world(db_session)
    old = make_task(db_session, project, "Alte Aufgabe", assignee_membership_id=organiser.id)
    old.status = TaskStatus.DONE
    old.completed_at = datetime.now(UTC) - timedelta(days=30)
    dropped = make_task(db_session, project, "Entfallen", assignee_membership_id=organiser.id)
    dropped.status = TaskStatus.DROPPED
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        overview = run("get_my_organisation_tasks", {})
        dry = run("set_my_task_status", {"task_id": str(old.id), "status": "open"})
        reopened = run(
            "set_my_task_status", {"task_id": str(old.id), "status": "open", "dry_run": False}
        )
        refused = call_tool(
            client,
            token(idp),
            "add_my_task_note",
            {"task_id": str(dropped.id), "note": "x", "dry_run": False},
        )
    assert old.title not in [entry["title"] for entry in overview["recently_done"]]
    assert dry["written"] is False and "hint" in dry
    assert reopened["task"]["status"] == "open"
    assert "409" in error_text(refused) and "entfällt" in error_text(refused)


def test_update_task_done_alone_uses_the_done_route(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """status=done alone calls POST .../done, together with another field it is a PATCH."""
    _, project, _ = world(db_session)
    first = make_task(db_session, project, "Eins")
    second = make_task(db_session, project, "Zwei")
    db_session.commit()
    seen: list[tuple[str, str]] = []
    original = httpx2.AsyncClient.request

    async def spy(self: Any, method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append((method, str(url)))
        return await original(self, method, url, *args, **kwargs)

    monkeypatch.setattr(httpx2.AsyncClient, "request", spy)
    with mcp_client(app, settings, db_session, idp) as client:
        run = runner(client, idp)
        run("update_task", {"task_id": str(first.id), "status": "done"})
        alone = list(seen)
        seen.clear()
        run("update_task", {"task_id": str(second.id), "status": "done", "title": "Zwei neu"})
    assert [m for m, u in alone if u.endswith(f"{first.id}/done")] == ["POST"]
    assert [m for m, u in seen if str(second.id) in u] == ["PATCH"]


def test_dry_runs_without_the_right_are_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets the 403 already in the dry run of deleting tools."""
    group, project, _ = world(db_session)
    note = create_note(db_session, group, project, NoteValues(title="Intern"), None)
    contact = create_contact(db_session, group, ContactValues(name="Bau GmbH"))
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        plain = token(idp, OTHER_SUBJECT)
        notes = call_tool(client, plain, "delete_note", {"note_id": str(note.id)})
        contacts = call_tool(client, plain, "delete_contact", {"contact_id": str(contact.id)})
    assert "403" in error_text(notes) and "organisation.schreiben" in error_text(notes)
    assert "403" in error_text(contacts) and "organisation.helfer" in error_text(contacts)


def test_update_reservation_refuses_emptied_required_fields(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Emptying the period or the units is a 422 before anything is sent."""
    group, project, _ = world(db_session)
    item = make_inventory_item(db_session, group, "Festzelt", quantity=3)
    reservation = PlanningReservation(
        group_id=group.id,
        project_id=project.id,
        kind="inventar.item",
        object_id=item.id,
        quantity=1,
        starts_on=date(2027, 6, 11),
        ends_on=date(2027, 6, 13),
    )
    db_session.add(reservation)
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        result = call_tool(
            client,
            token(idp),
            "update_reservation",
            {"reservation_id": str(reservation.id), "data": {"quantity": None}},
        )
    assert "Das Feld braucht einen Wert." in error_text(result)
    assert "quantity" in error_text(result)
