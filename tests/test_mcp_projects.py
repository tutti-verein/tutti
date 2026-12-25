# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for projects and templates of the organisation module (#863).

Covers ``tutti.mcp_server.project_tools`` against the real API of the app, as
``tests/test_mcp_shift_tools.py`` does: dry runs write nothing, the real run writes, and a member
without the right gets the 403 of the API. Groups and projects are invented.
"""

# ruff: noqa: F811
from datetime import date
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_inventory_item, make_project, make_setlist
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
from tutti.config import Settings
from tutti.models import (
    PlanningBringCategory,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningContact,
    PlanningInfoSheet,
    PlanningMilestone,
    PlanningNote,
    PlanningProject,
    PlanningReference,
    PlanningRequest,
    PlanningReservation,
    PlanningTemplate,
    ShiftDayKind,
)
from tutti.modules.organisation.contacts import ContactValues, create_contact
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.shifts import DayValues, create_day

EVENT_DAY = date(2027, 6, 12)


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session of the test.
    :param model: Mapped class.
    :return: Number of rows.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def world(db: Session) -> tuple[Any, PlanningProject]:
    """Creates the group with a writing member, a plain member and a project.

    :param db: Database session, committed at the end.
    :return: The group and the project (an event on ``EVENT_DAY``).
    """
    group = organisation_group(db)
    group.enabled_modules = sorted({*group.enabled_modules, "inventar", "noten"})
    db.commit()
    member(db, group, extra_roles=("organisation", "inventar"))
    member(db, group, subject=OTHER_SUBJECT)
    return group, make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY)


def test_project_lifecycle_dry_runs_write_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, change, copy, move and delete a project: a dry run only plans."""
    _, project = world(db_session)
    pid = str(project.id)
    before = count(db_session, PlanningProject)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        planned = run("create_project", {"data": {"name": "Herbstfest", "kind": "project"}})
        changed = run("update_project", {"project_id": pid, "data": {"location": "Festplatz"}})
        copied = run(
            "copy_project",
            {"project_id": pid, "data": {"name": "Sommerfest 2028", "anchor": "2028-06-10"}},
        )
        moved = run("move_project_days", {"project_id": pid, "data": {"days": 7}})
        deleted = run("delete_project", {"project_id": pid})
        assert planned["dry_run"] and planned["would_create"]["name"] == "Herbstfest"
        assert changed["would_change"] == {"location": "Festplatz"} and not changed["written"]
        assert copied["written"] is False and moved["written"] is False
        assert deleted["would_delete"]["id"] == pid
        assert count(db_session, PlanningProject) == before
        db_session.refresh(project)
        assert project.location is None and project.event_starts_on == EVENT_DAY

        created = run(
            "create_project",
            {"data": {"name": "Herbstfest", "kind": "project"}, "dry_run": False},
        )
        new_id = created["project"]["id"]
        run(
            "update_project",
            {"project_id": new_id, "data": {"location": "Festplatz"}, "dry_run": False},
        )
        copy = run(
            "copy_project",
            {
                "project_id": pid,
                "data": {"name": "Sommerfest 2028", "anchor": "2028-06-10"},
                "dry_run": False,
            },
        )
        run("move_project_days", {"project_id": pid, "data": {"days": 7}, "dry_run": False})
        gone = run("delete_project", {"project_id": new_id, "dry_run": False})
    db_session.refresh(project)
    assert project.event_starts_on == date(2027, 6, 19)
    assert copy["project"]["event_starts_on"] == "2028-06-10" and gone["written"] is True
    assert count(db_session, PlanningProject) == before + 1


def test_notes_review_info_sheet_contacts_and_reads(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Entries on a project are written by the real run only and the reads show them."""
    group, project = world(db_session)
    contact = create_contact(db_session, group, ContactValues(name="Beispiel Bau GmbH"))
    db_session.commit()
    pid = str(project.id)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"project_id": pid, **arguments}))

        note = {"data": {"title": "Zelt bestellt"}}
        assert run("add_project_note", note)["written"] is False
        assert count(db_session, PlanningNote) == 0
        run("add_project_note", {**note, "dry_run": False})
        notes = run("list_project_notes", {})
        link = {"data": {"contact_id": str(contact.id), "role": "Lieferant"}}
        run("add_project_contact", {**link, "dry_run": False})
        contacts = run("list_project_contacts", {})
        link_dry = run("add_project_contact", link)
        assert link_dry["written"] is False and count(db_session, PlanningContact) == 1
        milestone_data = {"data": {"name": "Zelt steht", "due_on": "2027-06-11"}}
        milestone_dry = run("add_project_milestone", milestone_data)
        assert milestone_dry["written"] is False and count(db_session, PlanningMilestone) == 0
        milestone = run("add_project_milestone", {**milestone_data, "dry_run": False})
        assert count(db_session, PlanningMilestone) == 1
        review = {"data": {"text": "Lief gut."}}
        assert run("set_project_review", review)["current_text"] is None
        db_session.refresh(project)
        assert not project.review
        run("set_project_review", {**review, "dry_run": False})
        db_session.refresh(project)
        assert project.review == "Lief gut."
        sheet = run("set_project_info_sheet", {"data": {"intro": "Hallo"}})
        assert count(db_session, PlanningInfoSheet) == 0
        run("set_project_info_sheet", {"data": {"intro": "Hallo"}, "dry_run": False})
        assert count(db_session, PlanningInfoSheet) == 1
        timeline = run("get_project_timeline", {})
        checklist = call_tool(client, token(idp), "add_reservation_checklist", {"project_id": pid})
        dry_check = payload(checklist)
        previous = call_tool(
            client,
            token(idp),
            "copy_previous_requests",
            {"project_id": pid, "dry_run": False},
        )
        stored = run("get_project_review", {})
        info = run("get_project_info_sheet", {})
        people = run("list_shift_plan_people", {})
        empty = [
            run(name, {})["count"]
            for name in (
                "list_project_requests",
                "list_project_reservations",
                "list_project_setlists",
                "list_project_documents",
                "list_project_people",
                "get_project_committee",
            )
        ]
        bring = run("get_project_bring_list", {})
    assert notes["count"] == 1 and notes["notes"][0]["title"] == "Zelt bestellt"
    assert contacts["count"] == 1 and count(db_session, PlanningContact) == 1
    assert milestone["created"]["name"] == "Zelt steht"
    assert sheet["written"] is False and sheet["would_store"]["intro"] == "Hallo"
    assert link_dry["project"]["name"] == "Sommerfest Beispielstadt" and "note" in link_dry
    assert timeline["project_id"] == pid and dry_check["reservations"] == 0
    assert "Tutti antwortet 422" in error_text(previous)
    assert stored["text"] == "Lief gut." and info["intro"] == "Hallo" and info["own"] is True
    assert people["count"] == 0 and empty == [0, 0, 0, 0, 0, 0] and "days" in bring


def test_template_tools_and_save_as_template(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Save a project as a template, replace it, delete it: dry runs name, real runs write."""
    _, project = world(db_session)
    pid = str(project.id)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        dry = run("save_project_as_template", {"project_id": pid, "data": {"name": "Fest"}})
        assert dry["written"] is False and count(db_session, PlanningTemplate) == 0
        saved = run(
            "save_project_as_template",
            {"project_id": pid, "data": {"name": "Fest"}, "dry_run": False},
        )
        template_id = saved["template"]["id"]
        document = {**saved["template"]["document"], "description": "Jedes Jahr"}
        listing = run("list_project_templates", {})
        fetched = run("get_project_template", {"template": "fest"})
        replaced_dry = run("update_project_template", {"template": "Fest", "data": document})
        stored = db_session.scalars(select(PlanningTemplate)).one()
        db_session.refresh(stored)
        assert (stored.description or "") != "Jedes Jahr"
        replaced = run(
            "update_project_template",
            {"template": template_id, "data": document, "dry_run": False},
        )
        db_session.refresh(stored)
        assert stored.description == "Jedes Jahr"
        created_dry = run("create_project_template", {"data": document})
        created = run("create_project_template", {"data": document, "dry_run": False})
        plan = run("delete_project_template", {"template": template_id})
        assert count(db_session, PlanningTemplate) == 2
        gone = run("delete_project_template", {"template": template_id, "dry_run": False})
    assert listing["count"] == 1 and listing["templates"][0]["id"] == template_id
    assert fetched["id"] == template_id and fetched["document"]["name"] == "Fest"
    assert replaced_dry["current"]["name"] == "Fest" and replaced["template"]["document"]
    assert replaced_dry["written"] is False and "note" in replaced_dry
    assert created_dry["would_create"]["name"] == "Fest" and created["written"] is True
    assert plan["would_delete"]["id"] == template_id and gone["written"] is True
    assert count(db_session, PlanningTemplate) == 1


def test_plain_member_gets_the_403_of_the_api(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without organisation.schreiben cannot write, and a foreign id is a 404."""
    _, project = world(db_session)
    other = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as client:
        created = call_tool(
            client,
            other,
            "create_project",
            {"data": {"name": "Heimlich"}, "dry_run": False},
        )
        deleted = call_tool(
            client, other, "delete_project", {"project_id": str(project.id), "dry_run": False}
        )
        unknown = call_tool(
            client,
            token(idp),
            "delete_project",
            {"project_id": "00000000-0000-4000-8000-000000000000"},
        )
    assert "403" in error_text(created) and "403" in error_text(deleted)
    assert "404" in error_text(unknown)
    assert count(db_session, PlanningProject) == 1


def test_update_copy_and_move_change_the_database_only_on_the_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """update_project, copy_project and move_project_days: dry_run=true leaves the stored state
    alone, dry_run=false stores the change, the copy and the new day."""
    _, project = world(db_session)
    pid = str(project.id)
    copy_data = {"name": "Sommerfest 2029", "anchor": "2029-06-09"}
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"project_id": pid, **arguments}))

        run("update_project", {"data": {"location": "Festplatz", "name": "Sommerfest neu"}})
        run("copy_project", {"data": copy_data})
        run("move_project_days", {"data": {"anchor": "2027-07-03"}})
        db_session.refresh(project)
        assert (project.name, project.location) == ("Sommerfest Beispielstadt", None)
        assert project.event_starts_on == EVENT_DAY
        assert count(db_session, PlanningProject) == 1

        changed = run(
            "update_project",
            {"data": {"location": "Festplatz", "name": "Sommerfest neu"}, "dry_run": False},
        )
        copied = run("copy_project", {"data": copy_data, "dry_run": False})
        moved = run("move_project_days", {"data": {"anchor": "2027-07-03"}, "dry_run": False})
    db_session.refresh(project)
    assert changed["written"] is True and changed["project"]["location"] == "Festplatz"
    assert (project.name, project.location) == ("Sommerfest neu", "Festplatz")
    assert project.event_starts_on == date(2027, 7, 3)
    assert moved["project"]["event_starts_on"] == "2027-07-03"
    stored = db_session.scalars(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest 2029")
    ).one()
    assert str(stored.id) == copied["project"]["id"] and stored.event_starts_on == date(2029, 6, 9)
    assert count(db_session, PlanningProject) == 2


def test_update_and_move_refuse_empty_or_ambiguous_input(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """update_project without a field is refused by the tool, move_project_days with neither
    anchor nor days by the API, and nothing changes."""
    _, project = world(db_session)
    pid = str(project.id)
    with mcp_client(app, settings, db_session, idp) as client:
        empty = call_tool(
            client, token(idp), "update_project", {"project_id": pid, "data": {}, "dry_run": False}
        )
        both = call_tool(
            client,
            token(idp),
            "move_project_days",
            {"project_id": pid, "data": {}, "dry_run": False},
        )
    assert "Keine Änderung" in error_text(empty)
    assert "422" in error_text(both)
    db_session.refresh(project)
    assert project.event_starts_on == EVENT_DAY


def test_add_project_setlist_links_only_on_the_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """add_project_setlist: the dry run links nothing, the real run stores the link and
    list_project_setlists shows it; a second link of the same setlist is refused with 422."""
    group, project = world(db_session)
    setlist = make_setlist(db_session, group, "Sommerkonzert")
    arguments = {"project_id": str(project.id), "data": {"setlist_id": str(setlist.id)}}
    with mcp_client(app, settings, db_session, idp) as client:
        dry = payload(call_tool(client, token(idp), "add_project_setlist", arguments))
        before = count(db_session, PlanningReference)
        written = payload(
            call_tool(client, token(idp), "add_project_setlist", {**arguments, "dry_run": False})
        )
        listed = payload(
            call_tool(client, token(idp), "list_project_setlists", {"project_id": str(project.id)})
        )
        again = call_tool(
            client, token(idp), "add_project_setlist", {**arguments, "dry_run": False}
        )
    assert dry["written"] is False and before == 0
    assert written["written"] is True and written["created"]["label"] == "Sommerkonzert"
    assert listed["count"] == 1 and count(db_session, PlanningReference) == 1
    assert "409" in error_text(again)


def test_add_project_requests_puts_people_on_the_list_only_on_the_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """add_project_requests: the dry run writes no request, the real run adds the person once
    and list_project_requests shows them; a second call skips the person."""
    group, project = world(db_session)
    helper = create_person(db_session, group, PersonValues(first_name="Anna", last_name="Muster"))
    db_session.commit()
    arguments = {"project_id": str(project.id), "data": {"person_ids": [str(helper.id)]}}
    with mcp_client(app, settings, db_session, idp) as client:
        dry = payload(call_tool(client, token(idp), "add_project_requests", arguments))
        after_dry = count(db_session, PlanningRequest)
        real = {**arguments, "dry_run": False}
        written = payload(call_tool(client, token(idp), "add_project_requests", real))
        call_tool(client, token(idp), "add_project_requests", real)
        listed = payload(
            call_tool(client, token(idp), "list_project_requests", {"project_id": str(project.id)})
        )
    assert dry["written"] is False and after_dry == 0
    assert written["written"] is True
    assert listed["count"] == 1 and count(db_session, PlanningRequest) == 1


def test_add_project_requests_unknown_person_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A person id that is not in the card index of the group is refused and nothing is stored."""
    _, project = world(db_session)
    arguments = {
        "project_id": str(project.id),
        "data": {"person_ids": ["00000000-0000-4000-8000-000000000000"]},
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as client:
        refused = call_tool(client, token(idp), "add_project_requests", arguments)
    assert "422" in error_text(refused) or "404" in error_text(refused)
    assert count(db_session, PlanningRequest) == 0


def test_reservation_and_material_checklist_write_only_on_the_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """add_project_reservation and add_reservation_checklist: dry runs store nothing, the real
    runs store the reservation and a checklist with one item for it; without a reservation the
    checklist is refused with 422."""
    group, project = world(db_session)
    item = make_inventory_item(db_session, group, "Festzelt")
    pid = str(project.id)
    data = {"object_id": str(item.id), "starts_on": "2027-06-11", "ends_on": "2027-06-13"}
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"project_id": pid, **arguments}))

        refused = call_tool(
            client, token(idp), "add_reservation_checklist", {"project_id": pid, "dry_run": False}
        )
        dry = run("add_project_reservation", {"data": data})
        assert dry["written"] is False and count(db_session, PlanningReservation) == 0
        written = run("add_project_reservation", {"data": data, "dry_run": False})
        listed = run("list_project_reservations", {})
        plan_only = run("add_reservation_checklist", {})
        assert count(db_session, PlanningChecklist) == 0
        made = run("add_reservation_checklist", {"dry_run": False})
    assert "409" in error_text(refused)
    assert written["written"] is True and count(db_session, PlanningReservation) == 1
    assert listed["count"] == 1
    assert plan_only["reservations"] == 1 and plan_only["written"] is False
    assert made["written"] is True and made["added"] == 1
    assert count(db_session, PlanningChecklist) == 1
    assert count(db_session, PlanningChecklistItem) == 1


def test_reservation_with_a_period_in_reverse_is_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A reservation whose end lies before its start is refused and nothing is stored."""
    group, project = world(db_session)
    item = make_inventory_item(db_session, group, "Festzelt")
    data = {"object_id": str(item.id), "starts_on": "2027-06-13", "ends_on": "2027-06-11"}
    with mcp_client(app, settings, db_session, idp) as client:
        refused = call_tool(
            client,
            token(idp),
            "add_project_reservation",
            {"project_id": str(project.id), "data": data, "dry_run": False},
        )
    assert "422" in error_text(refused)
    assert count(db_session, PlanningReservation) == 0


def test_add_project_bring_category_writes_only_on_the_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """add_project_bring_category: the dry run stores no category, the real run adds "Kuchen"
    with its target to the day, visible in get_project_bring_list."""
    group, project = world(db_session)
    day = create_day(db_session, group, project, DayValues(EVENT_DAY, ShiftDayKind.EVENT))
    db_session.commit()
    pid = str(project.id)
    data = {"day_id": str(day.id), "name": "Kuchen", "needed": 30}
    with mcp_client(app, settings, db_session, idp) as client:
        dry = payload(
            call_tool(
                client, token(idp), "add_project_bring_category", {"project_id": pid, "data": data}
            )
        )
        after_dry = count(db_session, PlanningBringCategory)
        written = payload(
            call_tool(
                client,
                token(idp),
                "add_project_bring_category",
                {"project_id": pid, "data": data, "dry_run": False},
            )
        )
        bring = payload(
            call_tool(client, token(idp), "get_project_bring_list", {"project_id": pid})
        )
    assert dry["written"] is False and after_dry == 0
    assert written["written"] is True and count(db_session, PlanningBringCategory) == 1
    stored = db_session.scalars(select(PlanningBringCategory)).one()
    assert (stored.name, stored.needed) == ("Kuchen", 30)
    assert "Kuchen" in str(bring)


def test_copy_previous_requests_takes_over_the_people_of_the_previous_project(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """copy_previous_requests: a project without a previous project is refused with 422 already
    in the dry run; for a copy the dry run names the previous project and writes nothing, the
    real run puts the person of the previous project on the list, open."""
    group, project = world(db_session)
    helper = create_person(db_session, group, PersonValues(first_name="Anna", last_name="Muster"))
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        orphan = call_tool(
            client, token(idp), "copy_previous_requests", {"project_id": str(project.id)}
        )
        run(
            "add_project_requests",
            {
                "project_id": str(project.id),
                "data": {"person_ids": [str(helper.id)]},
                "dry_run": False,
            },
        )
        copied = run(
            "copy_project",
            {
                "project_id": str(project.id),
                "data": {"name": "Sommerfest 2028", "anchor": "2028-06-10"},
                "dry_run": False,
            },
        )
        new_id = copied["project"]["id"]
        dry = run("copy_previous_requests", {"project_id": new_id})
        after_dry = count(db_session, PlanningRequest)
        real = run("copy_previous_requests", {"project_id": new_id, "dry_run": False})
        listed = run("list_project_requests", {"project_id": new_id})
    assert "Tutti antwortet 422" in error_text(orphan)
    assert dry["written"] is False and dry["previous_project"]["id"] == str(project.id)
    assert "note" in dry and after_dry == 1
    assert real["written"] is True and real["added"] == 1
    assert count(db_session, PlanningRequest) == 2
    assert listed["count"] == 1
