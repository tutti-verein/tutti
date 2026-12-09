# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for the shift plan and the card index of helpers (#588).

Covers ``get_shift_plan``, ``create_shifts``, ``create_helpers``, ``assign_helpers``, the checklist
tools ``create_checklist`` and ``update_checklist_item``, the new ``parts`` of the dry run of
``plan_from_template`` and the pure helpers of ``tutti.mcp_server.shift_tools``. The server runs
around the test app like in ``tests/test_mcp_server.py``, whose helpers are reused. The dry runs
write nothing; the tests check the stored state, not only the answer.
"""

# ruff: noqa: F811
from datetime import date, datetime, time
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_project
from tests.test_mcp_server import (
    OTHER_SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    named_member,
    organisation_group,
    payload,
    rpc,
    token,
)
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
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.plan_templates import save_as_template
from tutti.modules.organisation.shifts import (
    AreaValues,
    DayValues,
    ShiftValues,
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
        tools = rpc(test_client, token(idp), "tools/list", {})["tools"]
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
    shift = {"day": "2027-06-12", "area": "Kasse", "starts_at": "10:00", "ends_at": "12:00"}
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
                "places": [{"day": "2027-06-12", "area": "Kasse", "starts_at": "16:00"}],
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
            {"day": "2027-06-11", "area": "Zelt", "starts_at": "09:00", "ends_at": "12:00"},
            {"day": "2027-06-12", "area": "Theke", "starts_at": "18:00", "until_close": True},
            {
                "day": "2027-06-12",
                "area": "Kasse",
                "starts_at": "22:00",
                "ends_at": "01:00",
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
    twice = {"day": "2027-06-12", "area": "Theke", "starts_at": "10:00", "ends_at": "12:00"}
    shifts = [
        {"day": "2027-06-12", "area": "Kasse", "starts_at": "10:10", "ends_at": "12:00"},
        {"day": "2027-06-12", "area": "Kasse", "starts_at": "13:00"},
        twice,
        twice,
        {"day": "2027-06-12", "area": "kasse", "starts_at": "16:00", "ends_at": "20:00"},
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
            {"day": "2027-06-12", "area": "Kasse", "starts_at": "16:00", "person": "Anna Beispiel"},
            {"day": "2027-06-12", "area": "Theke", "starts_at": "18:00", "person": "beispiel"},
            {
                "day": "2027-06-12",
                "area": "Theke",
                "starts_at": "18:00",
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
    place = {"day": "2027-06-12", "area": "Kasse", "starts_at": "16:00"}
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
            {"day": "2027-06-12", "area": "Kasse", "starts_at": "16:00", "person": "Anna Beispiel"}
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
    close = {"day": "2027-06-12", "starts_at": "21:00", "ends_at": None}
    evening = {"day": "2027-06-12", "starts_at": "16:00", "ends_at": "20:00"}

    def place(start: str | None, end: str | None) -> PlaceDraft:
        """Builds a place with an own time.

        :param start: Own start ``HH:MM`` or ``None``.
        :param end: Own end ``HH:MM`` or ``None``.
        :return: The place.
        """
        return PlaceDraft(
            placeholder="Jugend",
            own_starts_at=time.fromisoformat(start) if start else None,
            own_ends_at=time.fromisoformat(end) if end else None,
        )

    assert own_time_problem(close, place("02:30", None)) is None
    assert own_time_problem(close, place(None, "03:00")) is None
    assert own_time_problem(close, place(None, "03:15")) is not None
    assert own_time_problem(evening, place("17:00", "19:00")) is None
    assert own_time_problem(evening, place("20:00", None)) is not None
    assert own_time_problem(evening, place(None, "21:00")) is not None
    assert own_time_problem(evening, place("17:10", None)) is not None
