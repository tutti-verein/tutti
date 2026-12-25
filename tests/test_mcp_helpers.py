# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the helper card index and its requests (#863).

Covers ``tutti.mcp_server.helper_tools`` against the real API of the app, as
``tests/test_mcp_projects.py`` does: a dry run writes nothing (the tests look at the database),
the real run writes, and a member without the right, an unknown id and a broken rule get the
errors of the API. Groups and people are invented.
"""

# ruff: noqa: F811
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_project
from tests.test_helper_register_link import register_person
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
from tutti.mcp_server import paging
from tutti.models import (
    Group,
    Membership,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    RequestStatus,
)
from tutti.modules import switch_modules
from tutti.modules.organisation.helpers import PersonValues, add_requests, create_person
from tutti.modules.organisation.register_link import link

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


def world(db: Session) -> tuple[Group, PlanningProject, PlanningPerson, PlanningRequest]:
    """Creates the group with a writing member, a plain member, a project and one asked person.

    :param db: Database session, committed at the end.
    :return: The group, the project, a person of the card index and its request.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    member(db, group, subject=OTHER_SUBJECT)
    project = make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY)
    person = create_person(db, group, PersonValues(last_name="Muster", first_name="Erika"))
    (request,) = add_requests(db, group, project, [person.id])
    db.commit()
    return group, project, person, request


def test_helper_changes_and_deletion_plan_first(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Changing and deleting a person: the dry run names it and writes nothing."""
    _, _, person, _ = world(db_session)
    pid = str(person.id)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        read = run("get_helper", {"helper_id": pid})
        projects = run("list_helper_projects", {"helper_id": pid})
        changed = run("update_helper", {"helper_id": pid, "data": {"phone": "0123 4567"}})
        deleted = run("delete_helper", {"helper_id": pid})
        assert read["name"] == "Erika Muster" and projects["count"] == 1
        assert changed["written"] is False and changed["would_change"] == {"phone": "0123 4567"}
        assert changed["current"] == {"phone": None} and "Nichts geschrieben" in changed["note"]
        assert changed["helper"]["name"] == "Erika Muster"
        assert deleted["would_delete"]["id"] == pid and "Sommerfest" in deleted["hint"]
        db_session.expire_all()
        assert db_session.get(PlanningPerson, person.id).phone is None
        assert count(db_session, PlanningPerson) == 1

        stored = run(
            "update_helper",
            {"helper_id": pid, "data": {"phone": "0123 4567", "circle": None}, "dry_run": False},
        )
        gone = run("delete_helper", {"helper_id": pid, "dry_run": False})
    assert stored["written"] and stored["helper"]["phone"] == "0123 4567"
    assert gone["written"] and gone["deleted"]["id"] == pid
    assert count(db_session, PlanningPerson) == 0
    # The request stays, without a person
    assert count(db_session, PlanningRequest) == 1


def test_all_projects_of_a_helper_are_read(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API gives the projects in pages, the tools read them to the end (#1275)."""
    group, _, person, _ = world(db_session)
    earlier = make_project(db_session, group, "Herbstfest", event_starts_on=date(2020, 10, 3))
    add_requests(db_session, group, earlier, [person.id])
    db_session.commit()
    monkeypatch.setattr(paging, "MAX_PER_PAGE", 1)
    helper = {"helper_id": str(person.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        listed = payload(call_tool(client, token(idp), "list_helper_projects", helper))
        deleted = payload(call_tool(client, token(idp), "delete_helper", helper))
    names = [row["project_name"] for row in listed["projects"]]
    assert names == ["Sommerfest Beispielstadt", "Herbstfest"] and listed["count"] == 2
    assert "Angefragt für 2 Projekte: Sommerfest Beispielstadt, Herbstfest." in deleted["hint"]


def test_members_come_into_the_card_index_and_settings_change(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Taking members in and changing the circles: dry run first, then the real run."""
    group, *_ = world(db_session)
    memberships = [
        str(each)
        for each in db_session.scalars(select(Membership.id).where(Membership.group_id == group.id))
    ]
    assert memberships
    before = count(db_session, PlanningPerson)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        arguments = {"data": {"membership_ids": memberships}}
        planned = run("add_helpers_from_members", arguments)
        assert planned["written"] is False
        assert {each["membership_id"] for each in planned["would_add"]} == set(memberships)
        assert all(each["name"] for each in planned["would_add"])
        assert count(db_session, PlanningPerson) == before
        created = run("add_helpers_from_members", {**arguments, "dry_run": False})
        assert created["count"] == len(memberships)
        assert count(db_session, PlanningPerson) == before + len(memberships)
        again = run("add_helpers_from_members", arguments)
        assert again["would_add"] == []
        assert {each["membership_id"] for each in again["already_in_card_index"]} == set(
            memberships
        )
        foreign = call_tool(
            client, token(idp), "add_helpers_from_members", {"data": {"membership_ids": [UNKNOWN]}}
        )
        assert "422" in error_text(foreign) and UNKNOWN in error_text(foreign)
        bad_circle = call_tool(
            client,
            token(idp),
            "add_helpers_from_members",
            {"data": {"membership_ids": memberships, "circle": "Gibt es nicht"}},
        )
        assert "422" in error_text(bad_circle) and "Kreise" in error_text(bad_circle)

        change = {"data": {"retention_years": 5}}
        dry = run("update_helper_settings", change)
        assert dry["written"] is False and dry["would_change"] == {"retention_years": 5}
        before_years = dry["current"]["retention_years"]
        assert before_years != 5
        stored = run("update_helper_settings", {**change, "dry_run": False})
        assert stored["settings"]["retention_years"] == 5
        empty = call_tool(client, token(idp), "update_helper_settings", {"data": {}})
    assert "Keine Änderung" in error_text(empty)


def test_request_answer_deletion_and_history(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A request is answered, corrected in its history and deleted; dry runs only plan."""
    _, _, _, request = world(db_session)
    rid = str(request.id)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"request_id": rid, **arguments}))

        assert run("get_helper_request", {})["status"] == "open"
        patch = {"data": {"status": "yes", "shifts": 2}}
        dry = run("update_helper_request", patch)
        assert dry["written"] is False and dry["current"]["status"] == "open"
        db_session.expire_all()
        assert db_session.get(PlanningRequest, request.id).status == RequestStatus.OPEN
        stored = run("update_helper_request", {**patch, "dry_run": False})
        assert stored["request"]["status"] == "yes" and stored["request"]["shifts"] == 2

        note = {"data": {"note": "Rief zurück, kommt gern"}}
        before = run("list_helper_request_events", {})
        dry_note = run("add_helper_request_event", note)
        assert dry_note["written"] is False
        assert run("list_helper_request_events", {})["total"] == before["total"]
        written = run("add_helper_request_event", {**note, "dry_run": False})
        assert written["event"]["note"] == "Rief zurück, kommt gern"
        assert run("list_helper_request_events", {})["total"] == before["total"] + 1

        dry_delete = run("delete_helper_request", {})
        assert dry_delete["would_delete"]["id"] == rid and dry_delete["written"] is False
        assert count(db_session, PlanningRequest) == 1
        run("delete_helper_request", {"dry_run": False})
    assert count(db_session, PlanningRequest) == 0
    assert count(db_session, PlanningPerson) == 1


def test_errors_of_the_api_come_through(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 even for a dry run, a foreign id 404, a broken rule 422."""
    _, _, person, request = world(db_session)
    other = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as client:
        pid, rid = str(person.id), str(request.id)
        for name, arguments in (
            ("update_helper", {"helper_id": pid, "data": {"note": "x"}}),
            ("delete_helper", {"helper_id": pid}),
            ("update_helper_request", {"request_id": rid, "data": {"shifts": 1}}),
            ("delete_helper_request", {"request_id": rid}),
            ("add_helper_request_event", {"request_id": rid, "data": {"note": "x"}}),
            ("update_helper_settings", {"data": {"retention_years": 2}}),
            ("add_helpers_from_members", {"data": {"membership_ids": [UNKNOWN]}}),
        ):
            for dry_run in (True, False):
                result = call_tool(client, other, name, {**arguments, "dry_run": dry_run})
                assert "Tutti antwortet 403" in error_text(result), name
        mine = token(idp)
        missing = call_tool(client, mine, "get_helper", {"helper_id": UNKNOWN})
        assert "Tutti antwortet 404" in error_text(missing)
        gone = call_tool(client, mine, "delete_helper_request", {"request_id": UNKNOWN})
        assert "Tutti antwortet 404" in error_text(gone)
        gone = call_tool(
            client,
            mine,
            "update_helper_request",
            {"request_id": UNKNOWN, "data": {"shifts": 1}, "dry_run": False},
        )
        assert "Tutti antwortet 404" in error_text(gone)
        too_long = call_tool(
            client,
            mine,
            "update_helper_request",
            {"request_id": rid, "data": {"shifts": 100000}, "dry_run": False},
        )
        assert too_long["isError"]
        blank = call_tool(
            client,
            mine,
            "add_helper_request_event",
            {"request_id": rid, "data": {"note": "   "}, "dry_run": False},
        )
        assert "Tutti antwortet 422" in error_text(blank)
        empty = call_tool(client, mine, "update_helper", {"helper_id": pid, "data": {}})
        assert "Keine Änderung" in error_text(empty)
        foreign = call_tool(
            client,
            mine,
            "add_helpers_from_members",
            {"data": {"membership_ids": [UNKNOWN]}, "dry_run": False},
        )
        assert "Tutti antwortet 422" in error_text(foreign)
    assert count(db_session, PlanningPerson) == 1


def test_objects_of_another_group_are_a_404_and_stay(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A real person and request of another group, asked through the own group, are a 404."""
    world(db_session)
    other_group = make_group(db_session, "musterhausen", "Musikverein Musterhausen")
    other_group.enabled_modules = [*other_group.enabled_modules, "organisation"]
    project = make_project(db_session, other_group, "Herbstfest", event_starts_on=EVENT_DAY)
    stranger = create_person(db_session, other_group, PersonValues(last_name="Fremd"))
    (stranger_request,) = add_requests(db_session, other_group, project, [stranger.id])
    db_session.commit()
    pid, rid = str(stranger.id), str(stranger_request.id)
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in (
            ("get_helper", {"helper_id": pid}),
            ("update_helper", {"helper_id": pid, "data": {"note": "x"}}),
            ("delete_helper", {"helper_id": pid}),
            ("update_helper_request", {"request_id": rid, "data": {"shifts": 1}}),
            ("delete_helper_request", {"request_id": rid}),
        ):
            for dry_run in (True, False):
                extra = {"dry_run": dry_run} if name != "get_helper" else {}
                result = call_tool(client, token(idp), name, {**arguments, **extra})
                assert "Tutti antwortet 404" in error_text(result), (name, dry_run)
    db_session.expire_all()
    assert db_session.get(PlanningPerson, stranger.id).note is None
    assert count(db_session, PlanningPerson) == 2
    assert count(db_session, PlanningRequest) == 2


def test_register_people_need_the_right_to_read_the_register(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without ``mitglieder.lesen`` nobody is offered, taken over or linked; unlinking works."""
    group, _, person, _ = world(db_session)
    switch_modules(db_session, group, {*group.enabled_modules, "mitglieder"})
    anna = register_person(db_session, group, "Anna", "Beispiel")
    ben = register_person(db_session, group, "Ben", "Geheimnis")
    link(db_session, group, person, anna.id)
    db_session.commit()
    pid = str(person.id)
    with mcp_client(app, settings, db_session, idp) as client:
        refused = [call_tool(client, token(idp), "list_helper_register_candidates", {})]
        for dry_run in (True, False):
            refused += [
                call_tool(
                    client,
                    token(idp),
                    "add_helpers_from_register",
                    {"data": {"register_person_ids": [str(ben.id)]}, "dry_run": dry_run},
                ),
                call_tool(
                    client,
                    token(idp),
                    "link_helper_to_register",
                    {
                        "helper_id": pid,
                        "data": {"register_person_id": str(ben.id)},
                        "dry_run": dry_run,
                    },
                ),
            ]
        texts = [error_text(each) for each in refused]
        db_session.expire_all()
        assert db_session.get(PlanningPerson, person.id).register_person_id == anna.id
        assert count(db_session, PlanningPerson) == 1
        cleared = payload(
            call_tool(
                client,
                token(idp),
                "link_helper_to_register",
                {"helper_id": pid, "data": {"register_person_id": None}, "dry_run": False},
            )
        )
    assert all("mitglieder.lesen" in text and "Geheimnis" not in text for text in texts)
    assert cleared["written"]
    db_session.expire_all()
    assert db_session.get(PlanningPerson, person.id).register_person_id is None
