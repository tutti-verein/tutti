# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the list to bring and its slip templates (#863).

Covers ``tutti.mcp_server.bring_tools`` against the real API of the app, as
``tests/test_mcp_projects.py`` does: a dry run writes nothing (the tests look at the database),
the real run writes, and a member without the right, an unknown id and a broken rule get the
errors of the API. Groups, people and cakes are invented.
"""

# ruff: noqa: F811
from datetime import date
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_project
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
    Group,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningProject,
)
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.bring_slips import SlipTemplateValues, create_slip_template
from tutti.modules.organisation.shifts import DayValues, create_day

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


def world(
    db: Session,
) -> tuple[Group, PlanningProject, PlanningBringCategory, PlanningBringPledge]:
    """Creates the group with a writing and a plain member, a project and a category with a pledge.

    :param db: Database session, committed at the end.
    :return: The group, the project, the category "Kuchen" and Erika's pledge in it.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    member(db, group, subject=OTHER_SUBJECT)
    project = make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY)
    day = create_day(db, group, project, DayValues(day=EVENT_DAY))
    category = create_category(
        db, group, project, CategoryValues(day_id=day.id, name="Kuchen", needed=10)
    )
    pledge = add_pledge(
        db, group, category, PledgeValues(name="Erika Muster", variety="Käsekuchen", quantity=2)
    )
    db.commit()
    return group, project, category, pledge


def test_category_dry_runs_write_nothing_and_the_real_run_does(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Reading, changing and deleting a category, and recording a pledge."""
    _, _, category, _ = world(db_session)
    cid = str(category.id)
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"category_id": cid, **arguments}))

        read = run("get_bring_category", {})
        assert read["name"] == "Kuchen" and len(read["pledges"]) == 1

        patch = {"data": {"needed": 20, "drop_off_place": "Kuchenstand"}}
        dry = run("update_bring_category", patch)
        assert dry["written"] is False and dry["current"]["needed"] == 10
        assert dry["category"] == {
            "id": cid,
            "name": "Kuchen",
            "day": EVENT_DAY.isoformat(),
            "needed": 10,
            "pledges": 1,
        }
        db_session.refresh(category)
        assert category.needed == 10 and category.drop_off_place is None
        run("update_bring_category", {**patch, "dry_run": False})
        db_session.refresh(category)
        assert category.needed == 20 and category.drop_off_place == "Kuchenstand"

        pledge = {"data": {"name": "Hans Beispiel", "quantity": 3}}
        planned = run("add_bring_pledge", pledge)
        assert planned["written"] is False and planned["would_create"]["quantity"] == 3
        assert count(db_session, PlanningBringPledge) == 1
        created = run("add_bring_pledge", {**pledge, "dry_run": False})
        assert created["created"]["name"] == "Hans Beispiel"
        assert count(db_session, PlanningBringPledge) == 2

        dry_delete = run("delete_bring_category", {})
        assert dry_delete["would_delete"]["pledges"] == 2 and "5 Stück" in dry_delete["hint"]
        assert count(db_session, PlanningBringCategory) == 1
        gone = run("delete_bring_category", {"dry_run": False})
    assert gone["written"] and gone["deleted"]["name"] == "Kuchen"
    assert count(db_session, PlanningBringCategory) == 0
    assert count(db_session, PlanningBringPledge) == 0


def test_pledge_change_and_deletion(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A pledge is found in its category; a pledge of another category is a 404."""
    group, project, category, pledge = world(db_session)
    day = category.day_id
    other = create_category(db_session, group, project, CategoryValues(day_id=day, name="Salat"))
    db_session.commit()
    base = {"category_id": str(category.id), "pledge_id": str(pledge.id)}
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {**base, **arguments}))

        patch = {"data": {"quantity": 5, "tentative": True}}
        dry = run("update_bring_pledge", patch)
        assert dry["written"] is False and dry["current"] == {"quantity": 2, "tentative": False}
        assert dry["pledge"]["category"] == f"Kuchen ({EVENT_DAY.isoformat()})"
        db_session.refresh(pledge)
        assert pledge.quantity == 2 and pledge.tentative is False
        stored = run("update_bring_pledge", {**patch, "dry_run": False})
        assert stored["pledge"]["quantity"] == 5 and stored["pledge"]["tentative"] is True

        wrong = call_tool(
            client,
            token(idp),
            "delete_bring_pledge",
            {"category_id": str(other.id), "pledge_id": str(pledge.id), "dry_run": False},
        )
        assert "Tutti antwortet 404" in error_text(wrong)
        assert count(db_session, PlanningBringPledge) == 1
        dry_delete = run("delete_bring_pledge", {})
        assert dry_delete["would_delete"]["name"] == "Erika Muster"
        assert count(db_session, PlanningBringPledge) == 1
        run("delete_bring_pledge", {"dry_run": False})
    assert count(db_session, PlanningBringPledge) == 0
    assert count(db_session, PlanningBringCategory) == 2


def test_slip_templates_lifecycle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Slip templates: create, the example, change, remove the picture, delete; by name or id."""
    with mcp_client(app, settings, db_session, idp) as client:
        _, _, category, _ = world(db_session)

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, arguments))

        data = {
            "data": {
                "name": "Torte",
                "title": "Wir brauchen Kuchen",
                "ingredients": [{"name": "Mehl", "variety": True}],
            }
        }
        planned = run("create_bring_slip_template", data)
        assert planned["written"] is False and planned["would_create"]["name"] == "Torte"
        assert count(db_session, PlanningBringSlipTemplate) == 0
        created = run("create_bring_slip_template", {**data, "dry_run": False})
        assert created["template"]["name"] == "Torte"
        listed = run("list_bring_slip_templates", {})
        assert (
            listed["count"] == 1
            and run("get_bring_slip_template", {"template": "tort"})["id"]
            == (created["template"]["id"])
        )

        example = run("create_example_bring_slip_template", {})
        assert example["written"] is False and count(db_session, PlanningBringSlipTemplate) == 1
        made = run("create_example_bring_slip_template", {"dry_run": False})
        assert made["template"]["name"] == "Kuchen" and made["template"]["has_image"] is True
        assert count(db_session, PlanningBringSlipTemplate) == 2

        patch = {"template": "Torte", "data": {"title": "Kuchen gesucht"}}
        dry = run("update_bring_slip_template", patch)
        assert dry["current"] == {"title": "Wir brauchen Kuchen"} and dry["written"] is False
        run("update_bring_slip_template", {**patch, "dry_run": False})
        assert run("get_bring_slip_template", {"template": "Torte"})["title"] == "Kuchen gesucht"

        image = {"template": "Kuchen"}
        assert run("remove_bring_slip_template_image", image)["written"] is False
        assert run("get_bring_slip_template", image)["has_image"] is True
        assert run("remove_bring_slip_template_image", {**image, "dry_run": False})["written"]
        assert run("get_bring_slip_template", image)["has_image"] is False

        # A category that uses the template is left without one when the template goes
        run(
            "update_bring_category",
            {
                "category_id": str(category.id),
                "data": {"slip_template_id": made["template"]["id"]},
                "dry_run": False,
            },
        )
        db_session.refresh(category)
        assert category.slip_template_id is not None
        dry_delete = run("delete_bring_slip_template", image)
        assert dry_delete["would_delete"]["name"] == "Kuchen"
        assert count(db_session, PlanningBringSlipTemplate) == 2
        run("delete_bring_slip_template", {**image, "dry_run": False})
        db_session.refresh(category)
    assert category.slip_template_id is None
    assert count(db_session, PlanningBringSlipTemplate) == 1


def test_errors_of_the_api_come_through(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 even for a dry run, unknown ids 404, a broken rule 422."""
    group, _, category, pledge = world(db_session)
    create_slip_template(db_session, group, SlipTemplateValues(name="Torte"))
    db_session.commit()
    cid, pid = str(category.id), str(pledge.id)
    other = token(idp, OTHER_SUBJECT)
    mine = token(idp)
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in (
            ("update_bring_category", {"category_id": cid, "data": {"needed": 1}}),
            ("delete_bring_category", {"category_id": cid}),
            ("add_bring_pledge", {"category_id": cid, "data": {"name": "X"}}),
            ("update_bring_pledge", {"category_id": cid, "pledge_id": pid, "data": {"hint": "x"}}),
            ("delete_bring_pledge", {"category_id": cid, "pledge_id": pid}),
            ("create_bring_slip_template", {"data": {"name": "Neu"}}),
            ("create_example_bring_slip_template", {}),
            ("update_bring_slip_template", {"template": "Torte", "data": {"title": "x"}}),
            ("delete_bring_slip_template", {"template": "Torte"}),
            ("remove_bring_slip_template_image", {"template": "Torte"}),
        ):
            for dry_run in (True, False):
                result = call_tool(client, other, name, {**arguments, "dry_run": dry_run})
                assert "Tutti antwortet 403" in error_text(result), name
        # Reading is allowed for everybody who sees the module
        assert payload(call_tool(client, other, "list_bring_slip_templates", {}))["count"] == 1

        for name, arguments in (
            ("get_bring_category", {"category_id": UNKNOWN}),
            ("delete_bring_category", {"category_id": UNKNOWN}),
            ("add_bring_pledge", {"category_id": UNKNOWN, "data": {"name": "X"}}),
            (
                "update_bring_pledge",
                {"category_id": cid, "pledge_id": UNKNOWN, "data": {"hint": "x"}},
            ),
        ):
            assert "Tutti antwortet 404" in error_text(call_tool(client, mine, name, arguments))
        unknown = call_tool(client, mine, "get_bring_slip_template", {"template": UNKNOWN})
        assert "Keine Vorlage passt" in error_text(unknown)

        clash = call_tool(
            client,
            mine,
            "create_bring_slip_template",
            {"data": {"name": "Torte"}, "dry_run": False},
        )
        assert "Tutti antwortet 409" in error_text(clash)
        no_person = call_tool(
            client,
            mine,
            "add_bring_pledge",
            {"category_id": cid, "data": {"quantity": 1}, "dry_run": False},
        )
        assert "Tutti antwortet 422" in error_text(no_person)
        empty = call_tool(client, mine, "update_bring_category", {"category_id": cid, "data": {}})
        assert "Keine Änderung" in error_text(empty)
    assert count(db_session, PlanningBringPledge) == 1
    assert count(db_session, PlanningBringSlipTemplate) == 1


def test_category_and_pledge_of_another_group_are_a_404_and_stay(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A real category and pledge of another group, asked through the own group, are a 404."""
    world(db_session)
    other = make_group(db_session, "musterhausen", "Musikverein Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    project = make_project(db_session, other, "Herbstfest", event_starts_on=EVENT_DAY)
    day = create_day(db_session, other, project, DayValues(day=EVENT_DAY))
    category = create_category(
        db_session, other, project, CategoryValues(day_id=day.id, name="Torten", needed=4)
    )
    pledge = add_pledge(db_session, other, category, PledgeValues(name="Fremd", quantity=1))
    db_session.commit()
    cid, pid = str(category.id), str(pledge.id)
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in (
            ("get_bring_category", {"category_id": cid}),
            ("update_bring_category", {"category_id": cid, "data": {"needed": 1}}),
            ("delete_bring_category", {"category_id": cid}),
            ("add_bring_pledge", {"category_id": cid, "data": {"name": "X"}}),
            ("update_bring_pledge", {"category_id": cid, "pledge_id": pid, "data": {"hint": "x"}}),
            ("delete_bring_pledge", {"category_id": cid, "pledge_id": pid}),
        ):
            for dry_run in (True, False):
                extra = {"dry_run": dry_run} if name != "get_bring_category" else {}
                result = call_tool(client, token(idp), name, {**arguments, **extra})
                assert "Tutti antwortet 404" in error_text(result), (name, dry_run)
    assert count(db_session, PlanningBringCategory) == 2
    assert count(db_session, PlanningBringPledge) == 2
    db_session.expire_all()
    assert db_session.get(PlanningBringCategory, category.id).needed == 4
