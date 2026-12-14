# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools that change single parts of a shift plan, and of work packages (#863).

Covers ``tutti.mcp_server.shift_edit_tools`` and the work package tools of
``tutti.mcp_server.project_tools`` against the real API of the app, as
``tests/test_mcp_shift_tools.py`` does: a dry run writes nothing (the tests look at the
database), the real run writes, and a member without the right, an id the plan does not have and
a broken rule get the errors of the API. Groups, people and shifts are invented.
"""

# ruff: noqa: F811
from datetime import date, time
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
    PlanningPackage,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
    ShiftRoleKind,
)
from tutti.modules.organisation.bring import CategoryValues, create_category
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.service import PackageValues, Person, create_package
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    RoleValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_role,
    create_shift,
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


def world(db: Session) -> tuple[Group, PlanningProject, dict[str, Any]]:
    """Creates the group, a project with a shift plan of one day, two areas and one filled shift.

    :param db: Database session, committed at the end.
    :return: The group, the project and the day, area ``kasse``, area ``theke``, the shift
        ``early`` with Erika, her place ``place`` and a duty ``duty``.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    member(db, group, subject=OTHER_SUBJECT)
    project = make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY)
    day = create_day(db, group, project, DayValues(day=EVENT_DAY))
    kasse = create_area(db, group, project, AreaValues(name="Kasse"))
    theke = create_area(db, group, project, AreaValues(name="Theke"))
    early = create_shift(
        db,
        group,
        project,
        ShiftValues(
            area_id=kasse.id, day_id=day.id, starts_at=time(16), ends_at=time(20), needed=2
        ),
    )
    person = create_person(db, group, PersonValues(last_name="Muster", first_name="Erika"))
    place = add_assignment(db, group, early, AssignmentValues(person_id=person.id))
    duty = create_role(
        db,
        group,
        project,
        RoleValues(day_id=day.id, kind=ShiftRoleKind.LEAD, area_id=kasse.id, person_id=person.id),
    )
    db.commit()
    return (
        group,
        project,
        {
            "day": day,
            "kasse": kasse,
            "theke": theke,
            "early": early,
            "place": place,
            "duty": duty,
        },
    )


def test_day_and_area_changes_and_deletions(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Days and areas: the dry run names them and counts what goes along, nothing is written."""
    _, project, parts = world(db_session)
    pid = str(project.id)
    day, theke = parts["day"], parts["theke"]
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"project_id": pid, **arguments}))

        patch = {"shift_day_id": str(day.id), "data": {"title": "Festsonntag"}}
        dry = run("update_shift_day", patch)
        assert dry["written"] is False and dry["current"] == {"title": None}
        assert dry["day"]["shifts"] == 1 and dry["day"]["day"] == EVENT_DAY.isoformat()
        db_session.refresh(day)
        assert day.title is None
        stored = run("update_shift_day", {**patch, "dry_run": False})
        assert stored["day"]["title"] == "Festsonntag"

        area = {"shift_area_id": str(theke.id), "data": {"color": "orange", "name": "Bar"}}
        dry = run("update_shift_area", area)
        assert dry["area"]["name"] == "Theke" and dry["would_change"]["name"] == "Bar"
        db_session.refresh(theke)
        assert theke.name == "Theke" and theke.color is None
        run("update_shift_area", {**area, "dry_run": False})
        db_session.refresh(theke)
        assert theke.name == "Bar" and theke.color == "orange"

        kasse = {"shift_area_id": str(parts["kasse"].id)}
        dry = run("delete_shift_area", kasse)
        assert dry["would_delete"]["name"] == "Kasse" and "1 Schichten" in dry["hint"]
        assert count(db_session, PlanningShiftArea) == 2
        run("delete_shift_area", {**kasse, "dry_run": False})
        assert count(db_session, PlanningShiftArea) == 1
        assert count(db_session, PlanningShift) == 0

        dry = run("delete_shift_day", {"shift_day_id": str(day.id)})
        assert dry["would_delete"]["day"] == EVENT_DAY.isoformat()
        assert count(db_session, PlanningShiftDay) == 1
        run("delete_shift_day", {"shift_day_id": str(day.id), "dry_run": False})
    assert count(db_session, PlanningShiftDay) == 0


def test_shift_place_and_duty(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A shift is read and changed, a place is changed and freed, a duty is deleted."""
    _, project, parts = world(db_session)
    pid = str(project.id)
    early, place, duty = parts["early"], parts["place"], parts["duty"]
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {"project_id": pid, **arguments}))

        read = run("get_shift", {"shift_id": str(early.id)})
        assert read["needed"] == 2 and read["assignments"][0]["name"] == "Erika Muster"

        patch = {"shift_id": str(early.id), "data": {"needed": 4, "label": "Aufbau"}}
        dry = run("update_shift", patch)
        assert dry["written"] is False and dry["current"] == {"needed": 2, "label": None}
        assert dry["shift"]["area"] == "Kasse" and dry["shift"]["time"] == "16:00–20:00"
        db_session.refresh(early)
        assert early.needed == 2
        stored = run("update_shift", {**patch, "dry_run": False})
        assert stored["shift"]["needed"] == 4 and stored["shift"]["label"] == "Aufbau"

        change = {"shift_assignment_id": str(place.id), "data": {"tentative": True}}
        dry = run("update_shift_assignment", change)
        assert dry["assignment"]["name"] == "Erika Muster"
        assert dry["written"] is False and dry["assignment"]["shift"]["area"] == "Kasse"
        db_session.refresh(place)
        assert place.tentative is False
        run("update_shift_assignment", {**change, "dry_run": False})
        db_session.refresh(place)
        assert place.tentative is True

        free = {"shift_assignment_id": str(place.id)}
        assert run("remove_shift_assignment", free)["would_delete"]["name"] == "Erika Muster"
        assert count(db_session, PlanningShiftAssignment) == 1
        run("remove_shift_assignment", {**free, "dry_run": False})
        assert count(db_session, PlanningShiftAssignment) == 0

        lead = {"shift_role_id": str(duty.id)}
        dry = run("delete_shift_duty", lead)
        assert dry["would_delete"]["area"] == "Kasse" and dry["would_delete"]["kind"] == "lead"
        assert count(db_session, PlanningShiftRole) == 1
        run("delete_shift_duty", {**lead, "dry_run": False})
        assert count(db_session, PlanningShiftRole) == 0

        shift = {"shift_id": str(early.id)}
        assert run("delete_shift", shift)["would_delete"]["label"] == "Aufbau"
        assert count(db_session, PlanningShift) == 1
        run("delete_shift", {**shift, "dry_run": False})
    assert count(db_session, PlanningShift) == 0


def test_stale_version_and_broken_rules_are_refused(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The API's 409 for an old version and 422 for times off the quarter hour come through."""
    _, project, parts = world(db_session)
    pid, shift_id = str(project.id), str(parts["early"].id)
    with mcp_client(app, settings, db_session, idp) as client:
        stale = call_tool(
            client,
            token(idp),
            "update_shift",
            {
                "project_id": pid,
                "shift_id": shift_id,
                "data": {"needed": 3, "version": 99},
                "dry_run": False,
            },
        )
        assert "Tutti antwortet 409" in error_text(stale)
        off = call_tool(
            client,
            token(idp),
            "update_shift",
            {
                "project_id": pid,
                "shift_id": shift_id,
                "data": {"starts_at": "16:07:00"},
                "dry_run": False,
            },
        )
        assert "Tutti antwortet 422" in error_text(off)
        for name, arguments in (
            ("delete_shift", {"shift_id": shift_id}),
            ("remove_shift_assignment", {"shift_assignment_id": str(parts["place"].id)}),
        ):
            old = call_tool(
                client,
                token(idp),
                name,
                {"project_id": pid, **arguments, "version": 99, "dry_run": False},
            )
            assert "Tutti antwortet 409" in error_text(old), name
    db_session.refresh(parts["early"])
    assert parts["early"].needed == 2
    assert count(db_session, PlanningShift) == 1
    assert count(db_session, PlanningShiftAssignment) == 1


def test_errors_of_the_api_come_through(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 even for a dry run; ids the plan lacks and foreign projects 404."""
    _, project, parts = world(db_session)
    pid = str(project.id)
    ids = {
        "day": str(parts["day"].id),
        "area": str(parts["kasse"].id),
        "shift": str(parts["early"].id),
        "place": str(parts["place"].id),
        "duty": str(parts["duty"].id),
    }
    calls = (
        ("update_shift_day", {"shift_day_id": ids["day"], "data": {"title": "x"}}),
        ("delete_shift_day", {"shift_day_id": ids["day"]}),
        ("update_shift_area", {"shift_area_id": ids["area"], "data": {"hint": "x"}}),
        ("delete_shift_area", {"shift_area_id": ids["area"]}),
        ("update_shift", {"shift_id": ids["shift"], "data": {"needed": 3}}),
        ("delete_shift", {"shift_id": ids["shift"]}),
        ("update_shift_assignment", {"shift_assignment_id": ids["place"], "data": {"places": 1}}),
        ("remove_shift_assignment", {"shift_assignment_id": ids["place"]}),
        ("delete_shift_duty", {"shift_role_id": ids["duty"]}),
    )
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in calls:
            for dry_run in (True, False):
                result = call_tool(
                    client,
                    token(idp, OTHER_SUBJECT),
                    name,
                    {"project_id": pid, **arguments, "dry_run": dry_run},
                )
                assert "Tutti antwortet 403" in error_text(result), name
            # An id that is not in the plan of this project
            wrong = {
                key: UNKNOWN if key.endswith("_id") else value for key, value in arguments.items()
            }
            result = call_tool(client, token(idp), name, {"project_id": pid, **wrong})
            assert "Tutti antwortet 404" in error_text(result), name
            foreign = call_tool(client, token(idp), name, {"project_id": UNKNOWN, **arguments})
            assert "Tutti antwortet 404" in error_text(foreign), name
        empty = call_tool(
            client,
            token(idp),
            "update_shift",
            {"project_id": pid, "shift_id": ids["shift"], "data": {}},
        )
        assert "Keine Änderung" in error_text(empty)
        assert "Tutti antwortet 404" in error_text(
            call_tool(client, token(idp), "get_shift", {"shift_id": UNKNOWN})
        )
    assert count(db_session, PlanningShift) == 1
    assert count(db_session, PlanningShiftAssignment) == 1


def test_work_packages(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """A work package is changed and deleted; dry runs write nothing, errors come through."""
    group, project, _ = world(db_session)
    package = create_package(
        db_session, group, project, PackageValues(name="Zelt", assignee=Person(name="Hans"))
    )
    db_session.commit()
    base = {"project_id": str(project.id), "package_id": str(package.id)}
    with mcp_client(app, settings, db_session, idp) as client:

        def run(name: str, arguments: dict[str, Any]) -> Any:
            return payload(call_tool(client, token(idp), name, {**base, **arguments}))

        patch = {"data": {"name": "Zeltbau", "description": "Festzelt"}}
        dry = run("update_work_package", patch)
        assert dry["written"] is False and dry["current"]["name"] == "Zelt"
        assert dry["package"]["assignee_name"] == "Hans"
        db_session.refresh(package)
        assert package.name == "Zelt"
        stored = run("update_work_package", {**patch, "dry_run": False})
        assert stored["package"]["name"] == "Zeltbau"

        empty = call_tool(client, token(idp), "update_work_package", {**base, "data": {}})
        assert "Keine Änderung" in error_text(empty)
        assert run("delete_work_package", {})["would_delete"]["name"] == "Zeltbau"
        assert count(db_session, PlanningPackage) == 1
        run("delete_work_package", {"dry_run": False})
        assert count(db_session, PlanningPackage) == 0

        member_token = token(idp, OTHER_SUBJECT)
        for name, extra in (
            ("update_work_package", {"data": {"name": "x"}}),
            ("delete_work_package", {}),
        ):
            denied = call_tool(client, member_token, name, {**base, **extra})
            assert "Tutti antwortet 403" in error_text(denied)
        gone = call_tool(client, token(idp), "delete_work_package", base)
        assert "Tutti antwortet 404" in error_text(gone)


def test_day_with_bring_categories_is_refused_in_the_dry_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run of deleting a day names the categories of the list to bring, as the API will."""
    group, project, parts = world(db_session)
    create_category(
        db_session, group, project, CategoryValues(day_id=parts["day"].id, name="Kuchen", needed=3)
    )
    db_session.commit()
    arguments = {"project_id": str(project.id), "shift_day_id": str(parts["day"].id)}
    with mcp_client(app, settings, db_session, idp) as client:
        for dry_run in (True, False):
            result = call_tool(
                client, token(idp), "delete_shift_day", {**arguments, "dry_run": dry_run}
            )
            assert "422" in error_text(result), dry_run
        assert "Kuchen" in error_text(call_tool(client, token(idp), "delete_shift_day", arguments))
    assert count(db_session, PlanningShiftDay) == 1


def test_parts_of_another_group_are_a_404_and_stay(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A real shift plan and package of another group, asked through the own group, are a 404."""
    world(db_session)
    other = make_group(db_session, "musterhausen", "Musikverein Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    project = make_project(db_session, other, "Herbstfest", event_starts_on=EVENT_DAY)
    day = create_day(db_session, other, project, DayValues(day=EVENT_DAY))
    area = create_area(db_session, other, project, AreaValues(name="Bar"))
    shift = create_shift(
        db_session,
        other,
        project,
        ShiftValues(area_id=area.id, day_id=day.id, starts_at=time(16), ends_at=time(20)),
    )
    person = create_person(db_session, other, PersonValues(last_name="Fremd"))
    place = add_assignment(db_session, other, shift, AssignmentValues(person_id=person.id))
    package = create_package(db_session, other, project, PackageValues(name="Fremdes Zelt"))
    db_session.commit()
    pid = str(project.id)
    calls = (
        ("update_shift", {"shift_id": str(shift.id), "data": {"needed": 3}}),
        ("delete_shift", {"shift_id": str(shift.id)}),
        ("delete_shift_day", {"shift_day_id": str(day.id)}),
        ("delete_shift_area", {"shift_area_id": str(area.id)}),
        ("remove_shift_assignment", {"shift_assignment_id": str(place.id)}),
        ("update_work_package", {"package_id": str(package.id), "data": {"name": "x"}}),
        ("delete_work_package", {"package_id": str(package.id)}),
    )
    with mcp_client(app, settings, db_session, idp) as client:
        for name, arguments in calls:
            for dry_run in (True, False):
                result = call_tool(
                    client, token(idp), name, {"project_id": pid, **arguments, "dry_run": dry_run}
                )
                assert "Tutti antwortet 404" in error_text(result), (name, dry_run)
    assert count(db_session, PlanningShift) == 2
    assert count(db_session, PlanningShiftAssignment) == 2
    assert count(db_session, PlanningShiftDay) == 2
    assert count(db_session, PlanningShiftArea) == 3
    assert count(db_session, PlanningPackage) == 1
