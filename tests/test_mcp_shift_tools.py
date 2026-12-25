# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the shift plan and the card index of helpers (#588).

Covers ``get_shift_plan``, ``create_shifts``, ``create_helpers``, ``assign_helpers``, the checklist
tools ``create_checklist`` and ``update_checklist_item``, the new ``parts`` of the dry run of
``plan_from_template`` and the pure helpers of ``tutti.mcp_server.shift_tools``. The server runs
around the test app like in ``tests/test_mcp_server.py``, whose helpers are reused. The dry runs
write nothing; the tests check the stored state, not only the answer.
"""

# ruff: noqa: F811
import uuid
from collections.abc import Collection
from datetime import date, datetime, time
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    all_tools,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    named_member,
    organisation_group,
    payload,
    token,
)
from tests.test_organisation_shifts import only
from tutti.config import Settings
from tutti.mcp_server.shift_tools import (
    HelperDraft,
    PlaceDraft,
    busy_span,
    overlaps,
    own_time_problem,
    split_name,
)
from tutti.models import (
    Group,
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningPerson,
    PlanningProject,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
)
from tutti.modules.organisation import shift_api
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.plan_templates import save_as_template
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_shift,
)

EVENT_DAY = date(2027, 6, 12)


def count(db: Session, model: Any) -> int:
    """Counts the rows of a model.

    :param db: Database session of the test.
    :param model: Mapped class.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model)) or 0


def world(db: Session) -> tuple[Group, PlanningProject]:
    """Creates the group with a writing member (all organisation rights) and an empty project.

    :param db: Database session, committed at the end.
    :return: The group and a project with its event day on ``EVENT_DAY``.
    """
    group = organisation_group(db)
    member(db, group, extra_roles=("organisation",))
    project = make_project(db, group, "Sommerfest Beispielstadt", event_starts_on=EVENT_DAY)
    return group, project


def fill_plan(db: Session, group: Group, project: PlanningProject) -> dict[str, Any]:
    """Gives a project one event day, two areas and two overlapping shifts (16-20 and 18-22).

    :param db: Database session, committed at the end.
    :param group: The group.
    :param project: The project.
    :return: The day, the areas ``kasse`` and ``theke`` and the shifts ``early`` and ``late``.
    """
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
    late = create_shift(
        db,
        group,
        project,
        ShiftValues(
            area_id=theke.id, day_id=day.id, starts_at=time(18), ends_at=time(22), needed=4
        ),
    )
    db.commit()
    return {"day": day, "kasse": kasse, "theke": theke, "early": early, "late": late}


def card_person(db: Session, group: Group, first: str, last: str) -> PlanningPerson:
    """Adds a person to the card index.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param first: First name.
    :param last: Last name.
    :return: The person.
    """
    person = create_person(db, group, PersonValues(first_name=first, last_name=last))
    db.commit()
    return person


# --- Listing and rights ------------------------------------------------------------------------


def test_shift_and_checklist_tools_are_listed(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """tools/list offers the new tools of the shift plan, the card index and the checklists."""
    with mcp_client(app, settings, db_session, idp) as test_client:
        tools = all_tools(test_client, db_session, idp)
    names = {tool["name"] for tool in tools}
    assert {
        "get_shift_plan",
        "create_shifts",
        "create_helpers",
        "assign_helpers",
        "create_checklist",
        "update_checklist_item",
    } <= names


def test_dry_run_is_refused_with_403_without_the_right_but_the_plan_is_readable(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A plain member gets 403 for the dry runs of the writing tools, but may read the plan."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    member(db_session, group, subject=OTHER_SUBJECT)
    other = token(idp, OTHER_SUBJECT)
    shift = {"day": "2027-06-12", "area": "Kasse", "start_time": "10:00", "end_time": "12:00"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        shifts = call_tool(
            test_client, other, "create_shifts", {"project_id": str(project.id), "shifts": [shift]}
        )
        assigned = call_tool(
            test_client,
            other,
            "assign_helpers",
            {
                "project_id": str(project.id),
                "places": [{"day": "2027-06-12", "area": "Kasse", "start_time": "16:00"}],
            },
        )
        helpers = call_tool(
            test_client, other, "create_helpers", {"people": [{"name": "Erika Gast"}]}
        )
        plan = payload(
            call_tool(test_client, other, "get_shift_plan", {"project_id": str(project.id)})
        )
    assert "403" in error_text(shifts)
    assert "organisation.schichten" in error_text(shifts)
    assert "403" in error_text(assigned)
    assert "403" in error_text(helpers)
    assert "organisation.helfer" in error_text(helpers)
    assert len(plan["shifts"]) == 2


# --- create_shifts and get_shift_plan ----------------------------------------------------------


def test_create_shifts_dry_run_writes_nothing_then_creates(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run lists new days, areas and shifts; dry_run=false writes them and the plan shows
    them."""
    _, project = world(db_session)
    arguments = {
        "project_id": str(project.id),
        "days": [{"day": "2027-06-11", "kind": "setup", "title": "Aufbau"}],
        "shifts": [
            {"day": "2027-06-11", "area": "Zelt", "start_time": "09:00", "end_time": "12:00"},
            {"day": "2027-06-12", "area": "Theke", "start_time": "18:00", "until_close": True},
            {
                "day": "2027-06-12",
                "area": "Kasse",
                "start_time": "22:00",
                "end_time": "01:00",
                "needed": 2,
            },
        ],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "create_shifts", arguments))
        rows_after_dry = (count(db_session, PlanningShift), count(db_session, PlanningShiftDay))
        written = payload(
            call_tool(test_client, token(idp), "create_shifts", {**arguments, "dry_run": False})
        )
        plan = payload(
            call_tool(test_client, token(idp), "get_shift_plan", {"project_id": str(project.id)})
        )
    assert dry["written"] is False
    assert {(day["day"], day["kind"]) for day in dry["new_days"]} == {
        ("2027-06-11", "setup"),
        ("2027-06-12", "event"),
    }
    assert {area["name"] for area in dry["new_areas"]} == {"Zelt", "Theke", "Kasse"}
    assert [entry["time"] for entry in dry["shifts"]] == [
        "09:00–12:00",
        "18:00–Schluss",
        "22:00–01:00",
    ]
    assert dry["places_needed"] == 4
    assert rows_after_dry == (0, 0)
    assert written["written"] is True
    assert written["failed"] == []
    assert len(written["shifts"]) == 3
    assert count(db_session, PlanningShift) == 3
    assert count(db_session, PlanningShiftArea) == 3
    times = {(shift["area"], shift["time"]): shift for shift in plan["shifts"]}
    assert times[("Theke", "18:00–Schluss")]["open"] == 1
    assert times[("Kasse", "22:00–01:00")]["open"] == 2


def test_create_shifts_reports_all_errors_and_writes_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Quarter hour, missing end, a shift twice and one the plan has are collected; nothing is
    written."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    twice = {"day": "2027-06-12", "area": "Theke", "start_time": "10:00", "end_time": "12:00"}
    shifts = [
        {"day": "2027-06-12", "area": "Kasse", "start_time": "10:10", "end_time": "12:00"},
        {"day": "2027-06-12", "area": "Kasse", "start_time": "13:00"},
        twice,
        twice,
        {"day": "2027-06-12", "area": "kasse", "start_time": "16:00", "end_time": "20:00"},
    ]
    arguments = {"project_id": str(project.id), "shifts": shifts}
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "create_shifts", arguments))
        real = payload(
            call_tool(test_client, token(idp), "create_shifts", {**arguments, "dry_run": False})
        )
    for answer in (dry, real):
        assert answer["written"] is False
        assert len(answer["errors"]) == 4
    messages = [entry["error"] for entry in dry["errors"]]
    assert "Ende" in messages[1]
    assert "doppelt" in messages[2]
    assert "schon" in messages[3]
    assert count(db_session, PlanningShift) == 2


# --- create_helpers ----------------------------------------------------------------------------


def test_create_helpers_dry_run_splits_names_and_lists_existing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run splits the name and lists a known person under existing; dry_run=false creates
    the new ones."""
    group, _ = world(db_session)
    known = card_person(db_session, group, "Anna", "Beispiel")
    arguments = {
        "people": [
            {"name": "Erika Gast", "circle": "Aktiv"},
            {"name": "Anna Beispiel"},
        ]
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "create_helpers", arguments))
        people_after_dry = count(db_session, PlanningPerson)
        written = payload(
            call_tool(test_client, token(idp), "create_helpers", {**arguments, "dry_run": False})
        )
    assert dry["new"] == [{"first_name": "Erika", "last_name": "Gast", "circle": "Aktiv"}]
    assert [entry["person_id"] for entry in dry["existing"]] == [str(known.id)]
    assert people_after_dry == 1
    assert [entry["name"] for entry in written["created"]] == ["Erika Gast"]
    stored = db_session.scalars(
        select(PlanningPerson).where(PlanningPerson.last_name == "Gast")
    ).one()
    assert (stored.first_name, stored.circle) == ("Erika", "Aktiv")


def test_create_helpers_refuses_an_unknown_circle(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """An unknown circle is an error already in the dry run and nothing is written with
    dry_run=false."""
    world(db_session)
    arguments = {"people": [{"name": "Erika Gast", "circle": "Fantasie"}], "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as test_client:
        answer = payload(call_tool(test_client, token(idp), "create_helpers", arguments))
    assert answer["written"] is False
    assert "Kreis" in answer["errors"][0]["error"]
    assert count(db_session, PlanningPerson) == 0


# --- assign_helpers ----------------------------------------------------------------------------


def test_assign_helpers_by_name_and_placeholder_warns_about_overlaps(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Dry run: matched person, placeholder with places and an overlap warning, nothing written;
    then written."""
    group, project = world(db_session)
    parts = fill_plan(db_session, group, project)
    anna = card_person(db_session, group, "Anna", "Beispiel")
    arguments = {
        "project_id": str(project.id),
        "places": [
            {
                "day": "2027-06-12",
                "area": "Kasse",
                "start_time": "16:00",
                "person": "Anna Beispiel",
            },
            {"day": "2027-06-12", "area": "Theke", "start_time": "18:00", "person": "beispiel"},
            {
                "day": "2027-06-12",
                "area": "Theke",
                "start_time": "18:00",
                "placeholder": "Jugend",
                "places": 3,
            },
        ],
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
        after_dry = count(db_session, PlanningShiftAssignment)
        written = payload(
            call_tool(test_client, token(idp), "assign_helpers", {**arguments, "dry_run": False})
        )
    assert dry["written"] is False
    assert [entry["person"] for entry in dry["places"]] == ["Anna Beispiel", "Anna Beispiel", None]
    assert dry["places"][2]["placeholder"] == "Jugend"
    assert dry["places"][2]["places"] == 3
    assert len(dry["overlaps"]) == 1
    assert dry["overlaps"][0]["name"] == "Anna Beispiel"
    assert after_dry == 0
    assert written["written"] is True
    assert written["failed"] == []
    stored = db_session.scalars(select(PlanningShiftAssignment)).all()
    assert len(stored) == 3
    assert {entry.person_id for entry in stored if entry.person_id} == {anna.id}
    assert [entry.places for entry in stored if entry.placeholder == "Jugend"] == [3]
    assert {entry.shift_id for entry in stored} == {parts["early"].id, parts["late"].id}


def test_assign_helpers_names_overlaps_with_another_project(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The shift of the other project is named for the new place only, after writing (#1182) and
    already in the dry run (#1257)."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    other = make_project(db_session, group, "Landesfest", event_starts_on=EVENT_DAY)
    elsewhere = fill_plan(db_session, group, other)
    anna = card_person(db_session, group, "Anna", "Beispiel")
    add_assignment(db_session, group, elsewhere["early"], AssignmentValues(person_id=anna.id))
    card_person(db_session, group, "Bert", "Frei")
    db_session.commit()

    def place(who: str, area: str, starts: str) -> dict[str, Any]:
        """Builds the arguments for one place.

        :param who: Name of the person.
        :param area: Area of the shift.
        :param starts: Start of the shift.
        :return: The arguments.
        """
        entry = {"day": "2027-06-12", "area": area, "start_time": starts, "person": who}
        return {"project_id": str(project.id), "places": [entry]}

    with mcp_client(app, settings, db_session, idp) as test_client:

        def assign(arguments: dict[str, Any], dry_run: bool) -> Any:
            """Calls the tool.

            :param arguments: Arguments of ``place``.
            :param dry_run: Whether to write nothing.
            :return: The answer.
            """
            arguments = {**arguments, "dry_run": dry_run}
            return payload(call_tool(test_client, token(idp), "assign_helpers", arguments))

        dry = assign(place("Anna Beispiel", "Theke", "18:00"), True)
        written = assign(place("Anna Beispiel", "Theke", "18:00"), False)
        free = assign(place("Bert Frei", "Kasse", "16:00"), False)

    assert dry["written"] is False and dry["notes"] == []
    assert dry["overlaps_elsewhere"] == written["overlaps_elsewhere"]
    assert "prüfenswert" in dry["note"]
    assert written["overlaps"] == []
    [found] = written["overlaps_elsewhere"]
    assert found["name"] == "Anna Beispiel" and "Theke" in found["shift"]
    assert [(each["project_name"], each["title"]) for each in found["with"]] == [
        ("Landesfest", "Kasse")
    ]
    assert free["written"] is True and free["overlaps_elsewhere"] == []


def test_the_dry_run_names_the_same_overlaps_as_writing(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Own times, a night until close, several people and places in one call; a project that is over
    never counts, a place already in the plan is not named again (#1257)."""
    group, project = world(db_session)
    parts = fill_plan(db_session, group, project)
    anna = card_person(db_session, group, "Anna", "Beispiel")
    bert = card_person(db_session, group, "Bert", "Muster")
    cora = card_person(db_session, group, "Cora", "Frei")
    # The evening before runs until close, so until 03:00 of the event day
    night_before = make_project(db_session, group, "Vorabend", event_starts_on=EVENT_DAY)
    eve = create_day(db_session, group, night_before, DayValues(day=date(2027, 6, 11)))
    bar = create_area(db_session, group, night_before, AreaValues(name="Bar"))
    values = ShiftValues(area_id=bar.id, day_id=eve.id, starts_at=time(20), until_close=True)
    night = create_shift(db_session, group, night_before, values)
    add_assignment(db_session, group, night, AssignmentValues(person_id=bert.id))
    # Anna helps there from 19:00 only, after the end of her own time in the first shift
    other = make_project(db_session, group, "Landesfest", event_starts_on=EVENT_DAY)
    elsewhere = fill_plan(db_session, group, other)
    late = AssignmentValues(person_id=anna.id, starts_at=time(19), ends_at=time(21))
    add_assignment(db_session, group, elsewhere["late"], late)
    add_assignment(db_session, group, elsewhere["early"], AssignmentValues(person_id=bert.id))
    for number, status in enumerate(("done", "cancelled")):
        over = make_project(
            db_session, group, f"Vorbei {number}", event_starts_on=EVENT_DAY, status=status
        )
        shifts = fill_plan(db_session, group, over)
        for who in (anna, bert, cora):
            add_assignment(db_session, group, shifts["early"], AssignmentValues(person_id=who.id))
    dawn = create_shift(
        db_session,
        group,
        project,
        ShiftValues(
            area_id=parts["kasse"].id, day_id=parts["day"].id, starts_at=time(2), ends_at=time(6)
        ),
    )
    # In the plan already: named by the person view, not as something new
    add_assignment(db_session, group, parts["early"], AssignmentValues(person_id=bert.id))
    db_session.commit()
    early, late_shift = str(parts["early"].id), str(parts["late"].id)
    places = [
        {"shift_id": str(dawn.id), "person_id": str(bert.id)},
        {"shift_id": early, "person": "Anna Beispiel", "own_end_time": "19:00"},
        {"shift_id": late_shift, "person": "Anna Beispiel"},
        {"shift_id": early, "person": "Cora Frei"},
        {"shift_id": late_shift, "placeholder": "Jugend"},
    ]
    arguments = {"project_id": str(project.id), "places": places}
    # More people than one request takes are asked for in several
    monkeypatch.setattr("tutti.mcp_server.shift_tools.MAX_LOOKED_UP", 2)
    asked: list[int] = []
    look = shift_api.shifts_elsewhere

    def counted(db: Session, of: PlanningProject, person_ids: Collection[uuid.UUID]) -> Any:
        """Notes how many people a request asks for.

        :param db: Database session of the request.
        :param of: The project.
        :param person_ids: The people.
        :return: The answer of the service.
        """
        asked.append(len(person_ids))
        return look(db, of, person_ids)

    monkeypatch.setattr(shift_api, "shifts_elsewhere", counted)
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
        written = payload(
            call_tool(test_client, token(idp), "assign_helpers", {**arguments, "dry_run": False})
        )

    assert dry["written"] is False and written["failed"] == []
    assert asked == [2, 1]
    assert [each["person_id"] for each in dry["overlaps_elsewhere"]] == [str(anna.id), str(bert.id)]
    named = [
        (
            each["name"],
            each["shift"].split(" ", 1)[1],
            [row["project_name"] for row in each["with"]],
        )
        for each in dry["overlaps_elsewhere"]
    ]
    assert named == [
        ("Anna Beispiel", "Theke 18:00–22:00", ["Landesfest"]),
        ("Bert Muster", "Kasse 02:00–06:00", ["Vorabend"]),
    ]
    assert dry["overlaps_elsewhere"] == written["overlaps_elsewhere"]


def test_without_the_card_index_the_dry_run_names_the_person_by_id(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Without ``organisation.helfer`` the name shows only after writing, the id always (#1257)."""
    group, project = world(db_session)
    parts = fill_plan(db_session, group, project)
    other = make_project(db_session, group, "Landesfest", event_starts_on=EVENT_DAY)
    elsewhere = fill_plan(db_session, group, other)
    anna = card_person(db_session, group, "Anna", "Beispiel")
    add_assignment(db_session, group, elsewhere["late"], AssignmentValues(person_id=anna.id))
    planner = member(db_session, group, subject=OTHER_SUBJECT)
    only(db_session, group, planner, "organisation.lesen", "organisation.schichten")
    who = str(anna.id)
    place = {"shift_id": str(parts["late"].id), "person_id": who}
    arguments = {"project_id": str(project.id), "places": [place]}
    other_token = token(idp, OTHER_SUBJECT)
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, other_token, "assign_helpers", arguments))
        written = payload(
            call_tool(test_client, other_token, "assign_helpers", {**arguments, "dry_run": False})
        )

    [ahead], [after] = dry["overlaps_elsewhere"], written["overlaps_elsewhere"]
    assert (ahead["person_id"], ahead["name"]) == (who, who)
    assert (after["person_id"], after["name"]) == (who, "Anna Beispiel")
    assert ahead["with"] == after["with"]


def test_the_dry_run_goes_on_when_the_other_projects_cannot_be_read(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The overlaps are a hint: without them the dry run still answers and says so (#1257)."""
    group, project = world(db_session)
    parts = fill_plan(db_session, group, project)
    card_person(db_session, group, "Anna", "Beispiel")

    def broken(*args: Any, **kwargs: Any) -> None:
        """Fails like an API that is short of a resource.

        :param args: Unused.
        :param kwargs: Unused.
        :raises HTTPException: Always.
        """
        raise HTTPException(503, "Gerade nicht erreichbar.")

    monkeypatch.setattr(shift_api, "shifts_elsewhere", broken)
    entry = {"shift_id": str(parts["late"].id), "person": "Anna Beispiel"}
    arguments = {"project_id": str(project.id), "places": [entry]}
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))

    assert [place["person"] for place in dry["places"]] == ["Anna Beispiel"]
    assert dry["overlaps_elsewhere"] == []
    [note] = dry["notes"]
    assert "nicht geprüft" in note and "503" in note


def test_assign_helpers_tells_what_is_written_when_the_check_after_it_fails(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The place stays and the answer says so; only the other projects are not checked (#1182)."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    anna = card_person(db_session, group, "Anna", "Beispiel")

    def broken(*args: Any, **kwargs: Any) -> None:
        """Fails like an API that is short of a resource.

        :param args: Unused.
        :param kwargs: Unused.
        :raises HTTPException: Always.
        """
        raise HTTPException(503, "Gerade nicht erreichbar.")

    monkeypatch.setattr(shift_api, "plan_people", broken)
    entry = {
        "day": "2027-06-12",
        "area": "Theke",
        "start_time": "18:00",
        "person": "Anna Beispiel",
    }
    arguments = {"project_id": str(project.id), "places": [entry], "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))

    assert written["written"] is True and written["failed"] == []
    assert [place["person"] for place in written["places"]] == ["Anna Beispiel"]
    assert written["overlaps_elsewhere"] == []
    [note] = written["notes"]
    assert "nicht geprüft" in note and "503" in note
    assert db_session.scalars(select(PlanningShiftAssignment.person_id)).all() == [anna.id]


def test_assign_helpers_writes_a_duty_of_an_area(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A lead duty for an area is written with the person of the card index."""
    group, project = world(db_session)
    parts = fill_plan(db_session, group, project)
    anna = card_person(db_session, group, "Anna", "Beispiel")
    arguments = {
        "project_id": str(project.id),
        "duties": [
            {
                "day": "2027-06-12",
                "kind": "lead",
                "area": "Theke",
                "person": "Anna",
                "role": "Chefin",
            }
        ],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        written = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
    assert written["written"] is True
    role = db_session.scalars(select(PlanningShiftRole)).one()
    assert (role.person_id, role.area_id, role.kind.value, role.role) == (
        anna.id,
        parts["theke"].id,
        "lead",
        "Chefin",
    )


def test_assign_helpers_asks_back_for_ambiguous_and_unknown_names(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Two Annas and an unknown name return a question and write nothing with dry_run=false."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    card_person(db_session, group, "Anna", "Beispiel")
    card_person(db_session, group, "Anna", "Muster")
    place = {"day": "2027-06-12", "area": "Kasse", "start_time": "16:00"}
    arguments = {
        "project_id": str(project.id),
        "places": [{**place, "person": "Anna"}, {**place, "person": "Zacharias Niemand"}],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        asked = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
    assert asked["written"] is False
    assert asked["ambiguous"][0]["name"] == "Anna"
    assert {entry["name"] for entry in asked["ambiguous"][0]["candidates"]} == {
        "Anna Beispiel",
        "Anna Muster",
    }
    assert asked["unknown"] == ["Zacharias Niemand"]
    assert count(db_session, PlanningShiftAssignment) == 0


def test_assign_helpers_refuses_a_person_already_in_the_shift(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Assigning the same person twice to one shift is an error and is not written again."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    card_person(db_session, group, "Anna", "Beispiel")
    arguments = {
        "project_id": str(project.id),
        "places": [
            {"day": "2027-06-12", "area": "Kasse", "start_time": "16:00", "person": "Anna Beispiel"}
        ],
        "dry_run": False,
    }
    with mcp_client(app, settings, db_session, idp) as test_client:
        first = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
        second = payload(call_tool(test_client, token(idp), "assign_helpers", arguments))
    assert first["written"] is True
    assert second["written"] is False
    assert "schon in der Schicht" in second["errors"][0]["error"]
    assert count(db_session, PlanningShiftAssignment) == 1


# --- Checklists --------------------------------------------------------------------------------


def test_create_checklist_validates_creates_appends_and_item_is_updated(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Off-quarter time is an error; a valid list is created; the same name appends; an item moves
    and is retitled."""
    group, project = world(db_session)
    bernd = named_member(db_session, group, "Bernd Muster")
    base = {"project_id": str(project.id), "name": "Ablauf"}
    broken = {**base, "items": [{"title": "Kasse zählen", "assignee": "Bernd", "at_time": "10:10"}]}
    valid = {
        **base,
        "items": [
            {"title": "Kasse zählen", "assignee": "Bernd", "at_time": "10:15"},
            {"title": "Zelt abbauen"},
        ],
        "dry_run": False,
    }
    more = {**base, "items": [{"title": "Müll wegbringen"}], "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as test_client:
        error = payload(call_tool(test_client, token(idp), "create_checklist", broken))
        lists_after_error = count(db_session, PlanningChecklist)
        created = payload(call_tool(test_client, token(idp), "create_checklist", valid))
        appended = payload(call_tool(test_client, token(idp), "create_checklist", more))
        moved = payload(
            call_tool(
                test_client,
                token(idp),
                "update_checklist_item",
                {"item_id": appended["items"][0]["id"], "position": 0, "title": "Müll trennen"},
            )
        )
    assert error["written"] is False
    assert error["errors"][0]["title"] == "Kasse zählen"
    assert lists_after_error == 0
    assert created["written"] is True
    assert len(created["items"]) == 2
    assert appended["checklist_id"] == created["checklist_id"]
    assert count(db_session, PlanningChecklist) == 1
    assert moved["title"] == "Müll trennen"
    ordered = db_session.scalars(
        select(PlanningChecklistItem).order_by(PlanningChecklistItem.position)
    ).all()
    assert [item.title for item in ordered] == ["Müll trennen", "Kasse zählen", "Zelt abbauen"]
    assert ordered[1].assignee_membership_id == bernd.id


# --- Template ----------------------------------------------------------------------------------


def test_plan_from_template_dry_run_shows_the_parts_of_a_shift_plan(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A template saved from a project with a shift plan reports its figures under
    parts.shift_plan."""
    group, project = world(db_session)
    fill_plan(db_session, group, project)
    save_as_template(db_session, group, project, "Sommerfest", {}, write_back=True)
    db_session.commit()
    arguments = {"template": "Sommerfest", "anchor": "2028-06-10"}
    with mcp_client(app, settings, db_session, idp) as test_client:
        dry = payload(call_tool(test_client, token(idp), "plan_from_template", arguments))
    assert dry["written"] is False
    assert dry["parts"]["shift_plan"] == {"days": 1, "areas": 2, "shifts": 2, "places": 6}


# --- Pure helpers ------------------------------------------------------------------------------


def test_split_name_takes_the_last_word_as_last_name() -> None:
    """The whole name splits at the last word; explicit fields win; one word is a last name."""
    assert split_name(HelperDraft(name="Erika Gast")) == ("Erika", "Gast")
    assert split_name(HelperDraft(name="Anna Maria Beispiel")) == ("Anna Maria", "Beispiel")
    assert split_name(HelperDraft(name="Gast")) == (None, "Gast")
    assert split_name(HelperDraft(first_name="Erika", last_name="von Gast")) == (
        "Erika",
        "von Gast",
    )
    assert split_name(HelperDraft()) == (None, None)


def test_busy_span_runs_over_midnight_and_until_close() -> None:
    """An end before the start lies on the next day; until close ends at 03:00 on the next day."""
    night = busy_span("2027-06-12", "22:00", "01:00", None, None)
    assert night == (datetime(2027, 6, 12, 22), datetime(2027, 6, 13, 1))
    close = busy_span("2027-06-12", "21:00", None, None, None)
    assert close == (datetime(2027, 6, 12, 21), datetime(2027, 6, 13, 3))
    own = busy_span("2027-06-12", "16:00", "20:00", "17:00", "19:00")
    assert own == (datetime(2027, 6, 12, 17), datetime(2027, 6, 12, 19))
    # An own start past midnight takes its end along
    late = busy_span("2027-06-12", "02:00", None, "00:30", "02:30")
    assert late == (datetime(2027, 6, 13, 0, 30), datetime(2027, 6, 13, 2, 30))


def test_overlaps_warns_only_for_shifts_that_really_overlap() -> None:
    """Touching shifts do not overlap; an overlap counts only when a new place is part of it."""
    at = datetime(2027, 6, 12)
    spans = {
        "p-anna": [
            (at.replace(hour=16), at.replace(hour=20), "Kasse", False),
            (at.replace(hour=18), at.replace(hour=22), "Theke", True),
        ],
        "p-erika": [
            (at.replace(hour=16), at.replace(hour=18), "Kasse", True),
            (at.replace(hour=18), at.replace(hour=20), "Theke", True),
        ],
        "p-bernd": [
            (at.replace(hour=16), at.replace(hour=20), "Kasse", False),
            (at.replace(hour=18), at.replace(hour=22), "Theke", False),
        ],
    }
    names = {"p-anna": "Anna Beispiel", "p-erika": "Erika Gast", "p-bernd": "Bernd Muster"}
    assert overlaps(spans, names) == [{"name": "Anna Beispiel", "shifts": ["Kasse", "Theke"]}]


def test_own_time_follows_the_rules_of_the_service() -> None:
    """An own time lies inside the shift; „bis Schluss“ allows a start after 02:00 and an end up
    to 03:00 of the next day, as the service does."""
    close = {"day": "2027-06-12", "start_time": "21:00", "end_time": None}
    evening = {"day": "2027-06-12", "start_time": "16:00", "end_time": "20:00"}

    def place(start: str | None, end: str | None) -> PlaceDraft:
        """Builds a place with an own time.

        :param start: Own start ``HH:MM`` or ``None``.
        :param end: Own end ``HH:MM`` or ``None``.
        :return: The place.
        """
        return PlaceDraft(
            placeholder="Jugend",
            own_start_time=time.fromisoformat(start) if start else None,
            own_end_time=time.fromisoformat(end) if end else None,
        )

    assert own_time_problem(close, place("02:30", None)) is None
    assert own_time_problem(close, place(None, "03:00")) is None
    assert own_time_problem(close, place(None, "03:15")) is not None
    assert own_time_problem(evening, place("17:00", "19:00")) is None
    assert own_time_problem(evening, place("20:00", None)) is not None
    assert own_time_problem(evening, place(None, "21:00")) is not None
    assert own_time_problem(evening, place("17:10", None)) is not None
