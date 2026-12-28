# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the shift plan of a project (#541).

Covers the service (days, areas, shifts in the 15-minute grid with "bis Schluss" and an end on the
next day, assignments of people from the card index with own time and "vorläufig", placeholders of
a group with places, responsible people, first and last, the version against lost updates, the
figures, overlaps of a person, anonymising when a person is deleted, the copy part and templates),
the pages (grid, htmx cell, setup, duties, people, print, PDF, project page, "Meine Aufgaben",
the comparison on the request list), the rights (``organisation.schichten`` to change, members
read names only, another group 404) and the same through the API.
"""

import re
import uuid
from collections.abc import Collection
from datetime import date, datetime, time, timedelta
from types import ModuleType

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import count_queries, log_in
from tests.markup import refused_fields
from tutti import change_seq
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    PlanningPerson,
    PlanningProject,
    PlanningShift,
    PlanningShiftAssignment,
    ProjectStatus,
    Role,
    RolePermission,
    ShiftDayKind,
    ShiftRoleKind,
)
from tutti.modules.organisation import plan_templates, shifts
from tutti.modules.organisation.blueprint import Assignment
from tutti.modules.organisation.helpers import (
    PersonValues,
    add_requests,
    create_person,
    delete_person,
    project_requests,
    shift_counts,
)
from tutti.modules.organisation.plan_templates import (
    copy_project,
    project_from_template,
    save_as_template,
)
from tutti.modules.organisation.service import PlanningError
from tutti.modules.organisation.shift_pdf import render_shift_plan
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    RoleValues,
    ShiftConflict,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_role,
    create_shift,
    delete_day,
    my_duties,
    overlaps_elsewhere,
    people_duties,
    remove_assignment,
    shift_plan,
    summary_of,
    update_assignment,
    update_shift,
)

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"
FEST = date(2027, 7, 3)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a project of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt", event_starts_on=FEST)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake provider that signs the tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group, ``Role.EDITOR`` with every standard role.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


def person(db: Session, group: Group, last: str, first: str = "Mia") -> PlanningPerson:
    """Adds a person to the card index.

    :param db: Database session.
    :param group: The group.
    :param last: Last name.
    :param first: First name.
    :return: The person.
    """
    created = create_person(
        db, group, PersonValues(last_name=last, first_name=first, phone="0176 555 0123")
    )
    db.commit()
    return created


class Plan:
    """A small plan: a set-up day and the festival day, areas Kasse and Getränke, three shifts.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    """

    def __init__(self, db: Session, group: Group, project: PlanningProject) -> None:
        """Builds the plan.

        :param db: Database session.
        :param group: The group.
        :param project: The project.
        """
        self.setup = create_day(
            db, group, project, DayValues(FEST - timedelta(days=1), ShiftDayKind.SETUP)
        )
        self.fest = create_day(
            db, group, project, DayValues(FEST, ShiftDayKind.EVENT, "Festbetrieb")
        )
        self.kasse = create_area(db, group, project, AreaValues("Kasse", color="blau"))
        self.drinks = create_area(db, group, project, AreaValues("Getränke"))
        self.morning = create_shift(
            db,
            group,
            project,
            ShiftValues(self.kasse.id, self.fest.id, time(10), time(14), needed=2),
        )
        self.evening = create_shift(
            db,
            group,
            project,
            ShiftValues(self.drinks.id, self.fest.id, time(13), until_close=True, needed=3),
        )
        self.build = create_shift(
            db, group, project, ShiftValues(self.kasse.id, self.setup.id, time(17), time(20))
        )
        db.commit()


@pytest.fixture
def plan(db_session: Session, group: Group, project: PlanningProject) -> Plan:
    """Builds the small plan.

    :param db_session: Database session.
    :param group: The group.
    :param project: The project.
    :return: The plan.
    """
    return Plan(db_session, group, project)


# --- Service ------------------------------------------------------------------------------------


def test_shifts_keep_the_grid_and_the_rules(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Times lie on quarter hours, "bis Schluss" has no end, an earlier end is the next day."""
    with pytest.raises(PlanningError):
        create_shift(
            db_session,
            group,
            project,
            ShiftValues(plan.kasse.id, plan.fest.id, time(10, 5), time(12)),
        )
    db_session.rollback()
    night = create_shift(
        db_session, group, project, ShiftValues(plan.kasse.id, plan.fest.id, time(22), time(2))
    )
    db_session.commit()
    grid = shift_plan(db_session, group, project).grid(plan.fest)
    texts = [slot.text for slot, _ in grid.rows]
    assert "22:00–02:00" in texts[-1] or any("22:00" in each for each in texts)
    assert plan.evening.ends_at is None and plan.evening.until_close
    assert night.ends_at == time(2)
    with pytest.raises(PlanningError):
        create_day(db_session, group, project, DayValues(FEST))
    db_session.rollback()


def test_assignments_figures_and_version(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Firm, tentative and placeholders count apart; an old version is refused."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    version = plan.morning.version
    add_assignment(
        db_session, group, plan.morning, AssignmentValues(person_id=leo.id, tentative=True), version
    )
    add_assignment(
        db_session,
        group,
        plan.evening,
        AssignmentValues(placeholder="Brassband Musterhausen", places=2),
    )
    db_session.commit()
    with pytest.raises(ShiftConflict):
        add_assignment(
            db_session, group, plan.morning, AssignmentValues(placeholder="Spät"), version
        )
    db_session.rollback()
    with pytest.raises(PlanningError):
        add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    db_session.rollback()

    summary = summary_of(shift_plan(db_session, group, project))
    assert (summary.total.needed, summary.total.firm, summary.total.tentative) == (6, 1, 1)
    assert (summary.total.placeholders, summary.total.open) == (2, 2)
    by_area = {area.name: figures for area, figures in summary.by_area}
    assert by_area["Getränke"].open == 1 and by_area["Kasse"].open == 1
    assert shift_counts(db_session, [project.id]) == {
        (project.id, mia.id): 1,
        (project.id, leo.id): 1,
    }


def test_places_need_a_person_or_placeholder_of_the_index(
    db_session: Session, group: Group, plan: Plan
) -> None:
    """An empty place and an archived person are refused for a new place."""
    retired = create_person(db_session, group, PersonValues(last_name="Ruhestand", archived=True))
    db_session.commit()
    with pytest.raises(PlanningError, match="Person oder einen Platzhalter"):
        add_assignment(db_session, group, plan.morning, AssignmentValues())
    db_session.rollback()
    with pytest.raises(PlanningError, match="archiviert"):
        add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=retired.id))
    db_session.rollback()


def test_own_time_overlaps_and_people(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Own times stay inside the shift; two shifts at the same time warn on the person view."""
    mia = person(db_session, group, "Muster")
    with pytest.raises(PlanningError):
        add_assignment(
            db_session,
            group,
            plan.morning,
            AssignmentValues(person_id=mia.id, starts_at=time(9), ends_at=time(12)),
        )
    db_session.rollback()
    first = add_assignment(
        db_session,
        group,
        plan.morning,
        AssignmentValues(person_id=mia.id, starts_at=time(12), ends_at=time(14)),
    )
    add_assignment(db_session, group, plan.evening, AssignmentValues(person_id=mia.id))
    db_session.commit()
    rows = people_duties(shift_plan(db_session, group, project))
    assert len(rows) == 1 and rows[0].overlaps == {0, 1}
    update_assignment(
        db_session,
        group,
        first,
        AssignmentValues(person_id=mia.id, starts_at=time(10), ends_at=time(12, 45)),
    )
    db_session.commit()
    rows = people_duties(shift_plan(db_session, group, project))
    assert rows[0].overlaps == set()


def test_night_shift_overlaps_the_next_morning(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """22:00–02:00 overlaps a shift of the next day from 01:00; "bis Schluss" lasts until 03:00."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    night = create_shift(
        db_session, group, project, ShiftValues(plan.kasse.id, plan.setup.id, time(22), time(2))
    )
    early = create_shift(
        db_session, group, project, ShiftValues(plan.drinks.id, plan.fest.id, time(1), time(4))
    )
    late = create_shift(
        db_session, group, project, ShiftValues(plan.drinks.id, plan.fest.id, time(3), time(5))
    )
    closing = create_shift(
        db_session,
        group,
        project,
        ShiftValues(plan.drinks.id, plan.setup.id, time(20), until_close=True),
    )
    for target in (night, early):
        add_assignment(db_session, group, target, AssignmentValues(person_id=mia.id))
    for target in (closing, late):
        add_assignment(db_session, group, target, AssignmentValues(person_id=leo.id))
    db_session.commit()
    rows = {row.name: row for row in people_duties(shift_plan(db_session, group, project))}
    assert len(rows["Mia Muster"].overlaps) == 2
    # "bis Schluss" ends at 03:00, a shift from 03:00 no longer overlaps
    assert rows["Leo Beispiel"].overlaps == set()
    early_two = create_shift(
        db_session, group, project, ShiftValues(plan.kasse.id, plan.fest.id, time(2), time(4))
    )
    add_assignment(db_session, group, early_two, AssignmentValues(person_id=leo.id))
    db_session.commit()
    rows = {row.name: row for row in people_duties(shift_plan(db_session, group, project))}
    # 02:00–04:00 overlaps both "bis Schluss" (until 03:00) and 03:00–05:00
    assert len(rows["Leo Beispiel"].overlaps) == 3


def test_a_shift_in_another_open_project_warns(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """Assigning names the double booking of an open project (#1058) and still goes through."""
    mia = person(db_session, group, "Muster")
    names = {"Abbau": "planning", "Vorjahr": "done", "Abgesagt": "cancelled"}
    for name, status in names.items():
        other = make_project(db_session, group, name, event_starts_on=FEST, status=status)
        day = create_day(db_session, group, other, DayValues(FEST))
        area = create_area(db_session, group, other, AreaValues("Zelt"))
        shift = create_shift(
            db_session, group, other, ShiftValues(area.id, day.id, time(12), time(16))
        )
        add_assignment(db_session, group, shift, AssignmentValues(person_id=mia.id))
    db_session.commit()
    shifter = join(db_session, group, "Sina Schicht")
    only(db_session, group, shifter, "organisation.lesen", "organisation.schichten")
    log_in(client, shifter.user, settings)
    path = f"{ORG}/shifts/{plan.morning.id}/assignments"

    page = client.post(path, data={"person_id": str(mia.id)})

    assert "überschneidet sich mit: Zelt 03.07. 12:00–16:00 (Abbau)." in page.text
    assert "Vorjahr" not in page.text and "Abgesagt" not in page.text
    in_place = client.post(
        f"{ORG}/shifts/{plan.evening.id}/assignments",
        data={"person_id": str(mia.id)},
        headers={"HX-Request": "true"},
    )
    assert "Überschneidung mit" in in_place.text
    assert "Kasse 10:00–14:00, Zelt 12:00–16:00 (Abbau, " in in_place.text
    # Without reading the projects nobody assigns, so no name of one gets out
    only(db_session, group, shifter, "organisation.schichten")
    assert client.post(path, data={"person_id": str(mia.id)}).status_code == 403


def test_a_night_shift_of_another_project_warns_the_next_morning(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """The day before and after count too; placeholders and other people never warn."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    other = make_project(db_session, group, "Vorabend", event_starts_on=FEST)
    area = create_area(db_session, group, other, AreaValues("Bar"))
    before = create_day(db_session, group, other, DayValues(FEST - timedelta(days=1)))
    night = create_shift(
        db_session, group, other, ShiftValues(area.id, before.id, time(20), until_close=True)
    )
    early = create_shift(
        db_session, group, project, ShiftValues(plan.kasse.id, plan.fest.id, time(2), time(6))
    )
    later = create_shift(
        db_session, group, project, ShiftValues(plan.kasse.id, plan.fest.id, time(3), time(6))
    )

    def put(shift: PlanningShift, values: AssignmentValues) -> list[str | None]:
        """Assigns and gives the names of the projects of the overlapping shifts.

        :param shift: The shift.
        :param values: Who is assigned.
        :return: The names.
        """
        added = add_assignment(db_session, group, shift, values)
        of = db_session.get_one(PlanningProject, shift.project_id)
        rows = people_duties(shift_plan(db_session, group, of))
        found = overlaps_elsewhere(db_session, of, rows)
        return [each.project_name for each in found.get(added.id, [])]

    assert put(night, AssignmentValues(person_id=mia.id)) == []
    assert put(early, AssignmentValues(person_id=mia.id)) == ["Vorabend"]
    assert put(later, AssignmentValues(person_id=mia.id)) == []
    assert put(early, AssignmentValues(person_id=leo.id)) == []
    assert put(early, AssignmentValues(placeholder="Jugend")) == []
    # Seen from the other project the shift of the next day counts as well
    assert put(night, AssignmentValues(person_id=leo.id)) == [project.name]


def assign_elsewhere(
    db: Session,
    group: Group,
    name: str,
    who: PlanningPerson,
    status: str = "planning",
    tentative: bool = False,
) -> PlanningProject:
    """Puts a person into a shift from 12:00 to 16:00 of a project of their own.

    :param db: Database session, committed at the end.
    :param group: Group of the project.
    :param name: Name of the project.
    :param who: The person.
    :param status: Status of the project.
    :param tentative: Whether the person is only pencilled in.
    :return: The project.
    """
    other = make_project(db, group, name, event_starts_on=FEST, status=status)
    day = create_day(db, group, other, DayValues(FEST))
    area = create_area(db, group, other, AreaValues("Zelt"))
    shift = create_shift(db, group, other, ShiftValues(area.id, day.id, time(12), time(16)))
    add_assignment(db, group, shift, AssignmentValues(person_id=who.id, tentative=tentative))
    db.commit()
    return other


def test_the_people_view_names_overlaps_with_other_projects(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """Page and API name the shift of the other open project, with its place in time (#1182)."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    add_assignment(db_session, group, plan.build, AssignmentValues(person_id=mia.id))
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=leo.id))
    other = assign_elsewhere(db_session, group, "Abbau", mia)
    assign_elsewhere(db_session, group, "Vorjahr", mia, "done")
    assign_elsewhere(db_session, group, "Abgesagt", mia, "cancelled")
    reader = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, reader, "organisation.lesen")
    headers = bearer(idp.token())
    path = f"{API}/projects/{project.id}/shift-plan/people"

    rows = {row["name"]: row for row in client.get(path, headers=headers).json()}

    build, morning = rows["Mia Muster"]["duties"]
    assert build["overlaps_elsewhere"] == []
    [found] = morning["overlaps_elsewhere"]
    assert found.pop("shift_id")
    assert found == {
        "project_id": str(other.id),
        "project_name": "Abbau",
        "day": FEST.isoformat(),
        "title": "Zelt",
        "time_text": "12:00–16:00",
        "tentative": False,
    }
    # The mark for shifts of the same plan keeps its meaning
    assert morning["overlaps"] is False
    assert rows["Leo Beispiel"]["duties"][0]["overlaps_elsewhere"] == []
    filtered = client.get(path, params={"overlaps": True}, headers=headers).json()
    assert [row["name"] for row in filtered] == ["Mia Muster"]

    log_in(client, reader.user, settings)
    page = client.get(f"{ORG}/projects/{project.id}/shifts/people?overlaps=1")
    assert "Mia Muster" in page.text and "Leo Beispiel" not in page.text
    assert "Überschneidung mit" in page.text and "Zelt, 03.07." in page.text
    assert f'{ORG}/projects/{other.id}/shifts?day={FEST.isoformat()}">Abbau</a>' in page.text
    assert "Vorjahr" not in page.text and "Abgesagt" not in page.text


def test_an_overlap_with_a_tentative_shift_elsewhere_says_so(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """A shift the person is only pencilled in for is no reason to plan anew (#1260)."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    assign_elsewhere(db_session, group, "Abbau", mia)
    assign_elsewhere(db_session, group, "Probe", mia, tentative=True)
    reader = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, reader, "organisation.lesen")

    [row] = client.get(
        f"{API}/projects/{project.id}/shift-plan/people", headers=bearer(idp.token())
    ).json()

    found = {
        each["project_name"]: each["tentative"] for each in row["duties"][0]["overlaps_elsewhere"]
    }
    assert found == {"Abbau": False, "Probe": True}


def test_the_shifts_elsewhere_are_known_before_assigning(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """The API names the shifts of people who are not in the plan yet, with their span (#1257)."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    ida = person(db_session, group, "Frei", "Ida")
    other = assign_elsewhere(db_session, group, "Abbau", mia)
    assign_elsewhere(db_session, group, "Vorjahr", mia, "done")
    assign_elsewhere(db_session, group, "Abgesagt", mia, "cancelled")
    # Until close with an own start past midnight, and a day far from the plan
    bar = create_area(db_session, group, other, AreaValues("Bar"))
    for day in (FEST + timedelta(days=1), FEST + timedelta(days=9)):
        on = create_day(db_session, group, other, DayValues(day))
        night = create_shift(
            db_session, group, other, ShiftValues(bar.id, on.id, time(20), until_close=True)
        )
        add_assignment(
            db_session, group, night, AssignmentValues(person_id=leo.id, starts_at=time(1))
        )
    foreign = make_group(db_session, "fremd")
    namesake = person(db_session, foreign, "Muster")
    abroad = assign_elsewhere(db_session, foreign, "Fremdes Fest", namesake)
    reader = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, reader, "organisation.lesen")
    headers = bearer(idp.token())
    path = f"{API}/projects/{project.id}/shift-plan/elsewhere"
    ids = [str(each) for each in (leo.id, mia.id, ida.id, namesake.id, uuid.uuid4(), mia.id)]

    found = client.get(path, params={"person_ids": ids}, headers=headers)

    assert found.status_code == 200
    rows = found.json()
    assert all(row.pop("shift_id") for row in rows)
    named = {"project_id": str(other.id), "project_name": "Abbau", "tentative": False}
    assert rows == [
        {
            **named,
            "person_id": str(leo.id),
            "day": "2027-07-04",
            "title": "Bar",
            "time_text": "01:00–Schluss",
            "starts_on": "2027-07-05",
            "start_time": "01:00",
            "ends_on": "2027-07-05",
            "end_time": "03:00",
        },
        {
            **named,
            "person_id": str(mia.id),
            "day": "2027-07-03",
            "title": "Zelt",
            "time_text": "12:00–16:00",
            "starts_on": "2027-07-03",
            "start_time": "12:00",
            "ends_on": "2027-07-03",
            "end_time": "16:00",
        },
    ]
    # A project of another group does not exist here, and nobody asks for the whole card index
    strange = f"{API}/projects/{abroad.id}/shift-plan/elsewhere"
    assert client.get(strange, params={"person_ids": ids}, headers=headers).status_code == 404
    assert client.get(path, headers=headers).status_code == 422
    many = [str(uuid.uuid4()) for _ in range(101)]
    assert client.get(path, params={"person_ids": many}, headers=headers).status_code == 422


def test_nobody_without_reading_learns_of_another_project(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """Without ``organisation.lesen`` page and API give nothing, not even the name (#1182)."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    assign_elsewhere(db_session, group, "Geheimes Fest", mia)
    shifter = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, shifter, "organisation.schichten")

    answer = client.get(
        f"{API}/projects/{project.id}/shift-plan/people", headers=bearer(idp.token())
    )
    assert answer.status_code == 403 and "Geheimes Fest" not in answer.text
    ahead = client.get(
        f"{API}/projects/{project.id}/shift-plan/elsewhere",
        params={"person_ids": str(mia.id)},
        headers=bearer(idp.token()),
    )
    assert ahead.status_code == 403 and "Geheimes Fest" not in ahead.text
    log_in(client, shifter.user, settings)
    page = client.get(f"{ORG}/projects/{project.id}/shifts/people")
    assert page.status_code == 403 and "Geheimes Fest" not in page.text


def test_overlaps_never_look_into_another_group(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A person of the same name in another group never counts (#1182)."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    foreign = make_group(db_session, "fremd")
    namesake = person(db_session, foreign, "Muster")
    assign_elsewhere(db_session, foreign, "Fremdes Fest", namesake)

    assert shifts.plan_people(db_session, group, project).elsewhere == {}


def test_more_people_need_no_more_queries(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """The overlaps with other projects come in one query, however many people help (#1182)."""

    def reads() -> int:
        """Counts the queries of the people view.

        :return: Number of queries.
        """
        db_session.expire_all()
        assert project.id and group.id
        with count_queries(db_session.get_bind()) as statements:
            found = shifts.plan_people(db_session, group, project)
            ahead = shifts.shifts_elsewhere(
                db_session, project, [row.person_id for row in found.rows if row.person_id]
            )
        assert len(found.elsewhere) == len(ahead) == len(found.rows)
        return len(statements)

    first = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=first.id))
    assign_elsewhere(db_session, group, "Fest 0", first)
    few = reads()
    for number in range(1, 6):
        more = person(db_session, group, f"Muster {number}")
        add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=more.id))
        assign_elsewhere(db_session, group, f"Fest {number}", more)

    assert reads() == few


@pytest.mark.parametrize("day", [date.min, date.max])
def test_assigning_at_the_end_of_the_calendar(
    db_session: Session, group: Group, client: TestClient, settings: Settings, day: date
) -> None:
    """A mistyped year from before #1183 has no day before or after it; the warning still works."""
    mia = person(db_session, group, "Muster")
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    paths = []
    for name in ("Sommerfest", "Abbau"):
        with any_day():
            other = make_project(db_session, group, name, event_starts_on=day)
            on = create_day(db_session, group, other, DayValues(day))
        area = create_area(db_session, group, other, AreaValues("Bar"))
        for values in (
            ShiftValues(area.id, on.id, time(20), until_close=True),
            ShiftValues(area.id, on.id, time(21), time(2)),
        ):
            shift = create_shift(db_session, group, other, values)
            paths.append(f"{ORG}/shifts/{shift.id}/assignments")
    db_session.commit()

    answers = [client.post(path, data={"person_id": str(mia.id)}) for path in paths]

    assert [answer.status_code for answer in answers] == [200] * 4
    assert "(Sommerfest)" in answers[-1].text


def test_own_time_until_close_and_changed_shifts(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """An own end "bis Schluss" stops at 03:00; a moved shift resets own times outside it."""
    mia = person(db_session, group, "Muster")
    with pytest.raises(PlanningError):
        add_assignment(
            db_session,
            group,
            plan.evening,
            AssignmentValues(person_id=mia.id, ends_at=time(4)),
        )
    db_session.rollback()
    late = add_assignment(
        db_session, group, plan.evening, AssignmentValues(person_id=mia.id, ends_at=time(2))
    )
    early = add_assignment(
        db_session,
        group,
        plan.morning,
        AssignmentValues(person_id=mia.id, starts_at=time(12), ends_at=time(14)),
    )
    db_session.commit()
    assert late.ends_at == time(2)
    update_shift(
        db_session,
        group,
        project,
        plan.morning,
        ShiftValues(plan.kasse.id, plan.fest.id, time(8), time(11), needed=2),
    )
    db_session.commit()
    assert (early.starts_at, early.ends_at) == (None, None)


def test_member_in_card_index_and_duty_is_one_person(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A member named in a duty and linked in the card index shows once in the person view."""
    member = join(db_session, group, "Max Mitglied")
    own = create_person(db_session, group, PersonValues(last_name="Mitglied", first_name="Max"))
    own.membership_id = member.id
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=own.id))
    create_role(
        db_session,
        group,
        project,
        RoleValues(plan.fest.id, ShiftRoleKind.FIRST, membership_id=member.id),
    )
    db_session.commit()
    rows = people_duties(shift_plan(db_session, group, project))
    assert len(rows) == 1 and len(rows[0].duties) == 2


def test_foreign_people_and_members_are_refused(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """A person or membership of another group in the body answers 422."""
    api_member(db_session, group, Role.EDITOR)
    other = make_group(db_session, "fremd")
    stranger = create_person(db_session, other, PersonValues(last_name="Fremd"))
    foreign_member = join(db_session, other, "Fremdes Mitglied")
    db_session.commit()
    headers = bearer(idp.token())
    placed = client.post(
        f"{API}/shifts/{plan.morning.id}/assignments",
        json={"person_id": str(stranger.id)},
        headers=headers,
    )
    by_person = client.post(
        f"{API}/projects/{project.id}/shift-roles",
        json={"day_id": str(plan.fest.id), "kind": "first", "person_id": str(stranger.id)},
        headers=headers,
    )
    by_member = client.post(
        f"{API}/projects/{project.id}/shift-roles",
        json={
            "day_id": str(plan.fest.id),
            "kind": "first",
            "membership_id": str(foreign_member.id),
        },
        headers=headers,
    )
    assert (placed.status_code, by_person.status_code, by_member.status_code) == (422, 422, 422)


def test_api_refuses_null_for_required_fields(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """``null`` for a field that cannot be empty answers 422, not 500."""
    api_member(db_session, group, Role.EDITOR)
    mia = person(db_session, group, "Muster")
    placed = add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    db_session.commit()
    headers = bearer(idp.token())
    for url, body in (
        (f"{API}/shifts/{plan.morning.id}", {"needed": None}),
        (f"{API}/shift-days/{plan.fest.id}", {"kind": None}),
        (f"{API}/shift-assignments/{placed.id}", {"places": None}),
        (f"{API}/shift-assignments/{placed.id}", {"tentative": None}),
    ):
        assert client.patch(url, json=body, headers=headers).status_code == 422, body
    emptied = client.patch(f"{API}/shifts/{plan.morning.id}", json={"label": None}, headers=headers)
    assert emptied.status_code == 200


def only(db: Session, group: Group, membership: Membership, *keys: str) -> None:
    """Gives a member a role with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param membership: The member.
    :param keys: Permission keys.
    """
    role = GroupRole(group_id=group.id, name=f"Nur {'+'.join(keys)} {membership.id}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()


def test_shifts_permission_alone_assigns_write_alone_does_not(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
) -> None:
    """organisation.schichten fills places; organisation.schreiben alone gets 403, web and API."""
    mia = person(db_session, group, "Muster")
    leo = person(db_session, group, "Beispiel", "Leo")
    shifter = join(db_session, group, "Sina Schicht")
    only(db_session, group, shifter, "organisation.lesen", "organisation.schichten")
    writer = api_member(db_session, group, Role.MEMBER)
    only(db_session, group, writer, "organisation.lesen", "organisation.schreiben")

    log_in(client, shifter.user, settings)
    allowed = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"person_id": str(mia.id), "version": "0"},
        follow_redirects=False,
    )
    assert allowed.status_code == 303
    log_in(client, writer.user, settings)
    refused = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"person_id": str(leo.id), "version": "1"},
        follow_redirects=False,
    )
    assert refused.status_code == 403
    headers = bearer(idp.token())
    api = client.post(
        f"{API}/shifts/{plan.morning.id}/assignments",
        json={"person_id": str(leo.id)},
        headers=headers,
    )
    assert api.status_code == 403
    assert client.get(f"{API}/projects/{project.id}/shift-plan", headers=headers).status_code == 200
    api_shifter = api_member(db_session, group, Role.MEMBER, subject="schicht-sub")
    only(db_session, group, api_shifter, "organisation.lesen", "organisation.schichten")
    placed = client.post(
        f"{API}/shifts/{plan.morning.id}/assignments",
        json={"person_id": str(leo.id)},
        headers=bearer(idp.token(sub="schicht-sub")),
    )
    assert placed.status_code == 201


def test_deleting_a_person_keeps_the_place(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """The place stays filled as "Person gelöscht", the name is gone."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    create_role(
        db_session,
        group,
        project,
        RoleValues(plan.fest.id, ShiftRoleKind.LEAD, plan.kasse.id, person_id=mia.id),
    )
    db_session.commit()
    delete_person(db_session, mia)
    db_session.commit()
    plan_now = shift_plan(db_session, group, project)
    view = plan_now.view(plan.morning.id)
    assert [entry.kind for entry in view.entries] == ["deleted"]
    assert view.figures.firm == 1
    assert [entry.text for entry in plan_now.roles] == ["Person gelöscht"]
    grid = plan_now.grid(plan.fest)
    assert [entry.text for entry in grid.leads[plan.kasse.id]] == ["Person gelöscht"]


def test_a_duty_without_anybody_is_only_for_the_import(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """Entering a duty needs a person or a function; the import keeps the one of somebody deleted
    (#1355)."""
    values = RoleValues(plan.fest.id, ShiftRoleKind.LEAD, plan.kasse.id)
    with pytest.raises(PlanningError):
        create_role(db_session, group, project, values)
    create_role(db_session, group, project, values, anonymous=True)
    db_session.commit()
    texts = [entry.text for entry in shift_plan(db_session, group, project).roles]
    assert texts == ["Person gelöscht"]


def test_a_member_who_left_shows_as_deleted(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A duty of a member who left shows "Person gelöscht", never "None"."""
    member = join(db_session, group, "Max Mitglied")
    create_role(
        db_session,
        group,
        project,
        RoleValues(plan.fest.id, ShiftRoleKind.LAST, membership_id=member.id),
    )
    db_session.commit()
    db_session.delete(member)
    db_session.commit()
    texts = [entry.text for entry in shift_plan(db_session, group, project).roles]
    assert texts == ["Person gelöscht"]


def test_roles_need_an_area_for_leads(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A responsible person belongs to an area, first and last may be for the whole event."""
    with pytest.raises(PlanningError):
        create_role(db_session, group, project, RoleValues(plan.fest.id, ShiftRoleKind.LEAD))
    db_session.rollback()
    create_role(
        db_session, group, project, RoleValues(plan.fest.id, ShiftRoleKind.FIRST, role="Schlüssel")
    )
    db_session.commit()
    grid = shift_plan(db_session, group, project).grid(plan.fest)
    assert [entry.text for entry in grid.firsts[None]] == ["Schlüssel (offen)"]


def test_changing_and_deleting(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A changed shift raises its version; deleting a day takes its shifts along."""
    mia = person(db_session, group, "Muster")
    added = add_assignment(db_session, group, plan.build, AssignmentValues(person_id=mia.id))
    db_session.commit()
    before = plan.build.version
    update_shift(
        db_session,
        group,
        project,
        plan.build,
        ShiftValues(plan.kasse.id, plan.setup.id, time(16), time(20), needed=4),
        before,
    )
    db_session.commit()
    assert plan.build.version == before + 1
    with pytest.raises(ShiftConflict):
        remove_assignment(db_session, added, before)
    db_session.rollback()
    build_id = plan.build.id
    delete_day(db_session, plan.setup)
    db_session.commit()
    assert db_session.scalar(select(PlanningShift.id).where(PlanningShift.id == build_id)) is None
    assert db_session.scalars(select(PlanningShiftAssignment)).all() == []


def test_copy_and_template_keep_the_structure_only(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A copy moves the days with the anchor and brings people only when asked."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    db_session.commit()
    copy = copy_project(db_session, group, project, "Sommerfest 2028", FEST + timedelta(days=364))
    db_session.commit()
    copied = shift_plan(db_session, group, copy)
    assert [day.day for day in copied.days] == [
        FEST + timedelta(days=363),
        FEST + timedelta(days=364),
    ]
    assert len(copied.views) == 3
    assert copied.figures.firm == 0


def test_template_keeps_days_areas_shifts_and_functions(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """A template stores no person; a project from it gets the plan on its new days."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    create_role(
        db_session,
        group,
        project,
        RoleValues(
            plan.fest.id, ShiftRoleKind.LEAD, plan.kasse.id, person_id=mia.id, role="Kassenwart"
        ),
    )
    db_session.commit()
    template = save_as_template(db_session, group, project, "Sommerfest", {})
    db_session.commit()
    assert str(mia.id) not in str(template.extras)
    anchor = FEST + timedelta(days=371)
    created = project_from_template(db_session, group, template, "Fest 2028", anchor, Assignment())
    db_session.commit()
    copied = shift_plan(db_session, group, created)
    assert [day.day for day in copied.days] == [anchor - timedelta(days=1), anchor]
    assert len(copied.views) == 3 and copied.figures.firm == 0
    assert [entry.text for entry in copied.roles] == ["Kassenwart (offen)"]


def test_pdf_has_a_page_per_day(
    db_session: Session, group: Group, project: PlanningProject, plan: Plan
) -> None:
    """The PDF draws each day and no phone number."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    db_session.commit()
    full = shift_plan(db_session, group, project)
    data = render_shift_plan([full.grid(day) for day in full.days], project.name, group.name, FEST)
    document = pymupdf.open(stream=data, filetype="pdf")
    text = "".join(page.get_text() for page in document)
    assert document.page_count == 2
    assert "Mia Muster" in text and "0176 555 0123" not in text and "Kasse" in text


# --- Pages --------------------------------------------------------------------------------------


def test_pages_of_the_plan(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """Grid, setup, duties, people, print, PDF, project page; assigning through htmx."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    mia = person(db_session, group, "Muster")
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}/shifts"

    grid = client.get(base, params={"day": FEST.isoformat()})
    assert grid.status_code == 200 and "Kasse" in grid.text and "Einteilen" in grid.text
    form = client.get(f"{ORG}/shifts/{plan.morning.id}/assign", headers={"HX-Request": "true"})
    assert form.status_code == 200 and "Mia Muster" in form.text
    added = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"person_id": str(mia.id), "version": str(plan.morning.version)},
        headers={"HX-Request": "true"},
    )
    assert added.status_code == 200 and "Mia Muster" in added.text
    stale = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"placeholder": "Brassband Musterhausen", "version": "0"},
        headers={"HX-Request": "true"},
    )
    assert stale.status_code == 200 and "inzwischen" in stale.text
    plain = client.post(
        f"{ORG}/shifts/{plan.evening.id}/assignments",
        data={"person_id": str(mia.id), "version": "0"},
        follow_redirects=False,
    )
    assert plain.status_code == 303

    for url in (
        base,
        f"{base}?open=1",
        f"{base}?area={plan.kasse.id}&open=1",
        f"{base}/setup",
        f"{base}/roles?day={FEST.isoformat()}",
        f"{base}/people",
        f"{base}/people?overlaps=1",
        f"{base}/print",
        f"{base}/new?day={plan.fest.id}",
        f"{ORG}/shifts/{plan.morning.id}/edit",
        f"{ORG}/shifts/{plan.morning.id}/assign",
        f"{ORG}/projects/{project.id}",
    ):
        page = client.get(url)
        assert page.status_code == 200, url
        assert "0176 555 0123" not in page.text, url
    assert "data-print-base" in client.get(f"{base}/print").text
    pdf = client.get(f"{base}.pdf", params={"day": FEST.isoformat()})
    assert pdf.headers["content-type"] == "application/pdf"
    project_page = client.get(f"{ORG}/projects/{project.id}")
    assert "Schichtplan" in project_page.text and "?open=1" in project_page.text


def test_members_read_names_only(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """A member reads the plan without forms; every change answers 403, another group 404."""
    mia = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=mia.id))
    db_session.commit()
    member = join(db_session, group, "Max Mitglied")
    log_in(client, member.user, settings)
    base = f"{ORG}/projects/{project.id}/shifts"

    page = client.get(base, params={"day": FEST.isoformat()})
    assert page.status_code == 200 and "Mia Muster" in page.text
    assert "Einteilen" not in page.text and "0176 555 0123" not in page.text
    for url in (
        f"{base}/setup",
        f"{base}/roles",
        f"{base}/new",
        f"{ORG}/shifts/{plan.morning.id}/assign",
        f"{ORG}/shifts/{plan.morning.id}/edit",
    ):
        assert client.get(url).status_code == 403, url
    for url in (
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        f"{ORG}/projects/{project.id}/shift-days",
        f"{ORG}/shift-days/{plan.fest.id}/delete",
    ):
        assert client.post(url, data={"version": "0"}).status_code == 403, url

    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    log_in(client, join(db_session, other, "Fremde Orga", Role.EDITOR).user, settings)
    assert client.get(f"/g/fremd/organisation/shifts/{plan.morning.id}/assign").status_code == 404


def test_mine_and_request_comparison(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """The member sees their shift under "Meine Aufgaben"; the request list compares."""
    member = join(db_session, group, "Max Mitglied")
    own = create_person(db_session, group, PersonValues(last_name="Mitglied", first_name="Max"))
    own.membership_id = member.id
    other = person(db_session, group, "Muster")
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=own.id))
    add_assignment(db_session, group, plan.evening, AssignmentValues(person_id=other.id))
    requested = add_requests(db_session, group, project, [own.id])[0]
    db_session.commit()

    log_in(client, member.user, settings)
    # FEST lies ahead of the clock, so the shift counts as coming
    mine = client.get(f"{ORG}/mine")
    assert mine.status_code == 200 and "Kasse" in mine.text and "10:00–14:00" in mine.text
    assert "Überschneidung" not in mine.text

    second = make_project(db_session, group, "Abbau", event_starts_on=FEST)
    day = create_day(db_session, group, second, DayValues(FEST))
    area = create_area(db_session, group, second, AreaValues("Zelt"))
    for start in (12, 18):
        shift = create_shift(
            db_session, group, second, ShiftValues(area.id, day.id, time(start), time(start + 2))
        )
        add_assignment(db_session, group, shift, AssignmentValues(person_id=own.id))
    db_session.commit()
    # Kasse 10–14 and Zelt 12–14 overlap across the projects (#1058), Zelt 18–20 does not
    assert client.get(f"{ORG}/mine").text.count("Überschneidung") == 2

    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)
    rows = {row.request.id: row for row in project_requests(db_session, group, project)}
    assert rows[requested.id].shifts_planned == 1
    assert rows[requested.id].mismatch == "not_promised"
    page = client.get(f"{ORG}/projects/{project.id}/requests")
    assert "Eingeteilt, nicht zugesagt" in page.text
    assert "Eingeteilt, aber nicht auf der Liste" in page.text and "Mia Muster" in page.text


# --- API ----------------------------------------------------------------------------------------


def test_api_plan_and_changes(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """Read the plan, add days, areas, shifts and places; an old version answers 409."""
    api_member(db_session, group, Role.EDITOR)
    mia = person(db_session, group, "Muster")
    headers = bearer(idp.token())

    day = client.post(
        f"{API}/projects/{project.id}/shift-days",
        json={"day": (FEST + timedelta(days=1)).isoformat(), "kind": "teardown"},
        headers=headers,
    )
    area = client.post(
        f"{API}/projects/{project.id}/shift-areas",
        json={"name": "Spülen", "color": "gruen"},
        headers=headers,
    )
    shift = client.post(
        f"{API}/projects/{project.id}/shift-plan/shifts",
        json={
            "day_id": day.json()["id"],
            "area_id": area.json()["id"],
            "start_time": "09:00",
            "until_close": True,
            "needed": 2,
        },
        headers=headers,
    )
    assert (day.status_code, area.status_code, shift.status_code) == (201, 201, 201)
    shift_id = shift.json()["id"]
    filled = client.post(
        f"{API}/shifts/{shift_id}/assignments",
        json={"person_id": str(mia.id), "tentative": True, "version": 0},
        headers=headers,
    )
    assert filled.status_code == 201 and filled.json()["figures"]["tentative"] == 1
    stale = client.post(
        f"{API}/shifts/{shift_id}/assignments",
        json={"placeholder": "Brassband Musterhausen", "places": 2, "version": 0},
        headers=headers,
    )
    assert stale.status_code == 409
    bad = client.post(
        f"{API}/projects/{project.id}/shift-plan/shifts",
        json={"day_id": day.json()["id"], "area_id": area.json()["id"], "start_time": "09:10"},
        headers=headers,
    )
    assert bad.status_code == 422
    assignment_id = filled.json()["assignments"][0]["id"]
    firm = client.patch(
        f"{API}/shift-assignments/{assignment_id}",
        json={"tentative": False, "version": filled.json()["version"]},
        headers=headers,
    )
    assert firm.status_code == 200 and firm.json()["figures"]["firm"] == 1
    changed = client.patch(f"{API}/shifts/{shift_id}", json={"needed": 3}, headers=headers)
    assert changed.json()["needed"] == 3 and changed.json()["until_close"]
    renamed = client.patch(
        f"{API}/shift-areas/{area.json()['id']}", json={"name": "Spülküche"}, headers=headers
    )
    assert renamed.json()["name"] == "Spülküche"
    titled = client.patch(
        f"{API}/shift-days/{day.json()['id']}", json={"title": "Abbau"}, headers=headers
    )
    assert titled.json()["title"] == "Abbau"
    role = client.post(
        f"{API}/projects/{project.id}/shift-roles",
        json={"day_id": day.json()["id"], "kind": "last", "person_id": str(mia.id)},
        headers=headers,
    )
    assert role.status_code == 201 and role.json()["name"] == "Mia Muster"

    read = client.get(f"{API}/projects/{project.id}/shift-plan", headers=headers)
    body = read.json()
    assert read.status_code == 200 and len(body["days"]) == 3 and len(body["shifts"]) == 4
    assert body["summary"]["total"]["needed"] == 9
    assert "0176 555 0123" not in read.text
    people = client.get(f"{API}/projects/{project.id}/shift-plan/people", headers=headers)
    assert people.json()[0]["name"] == "Mia Muster"

    assert (
        client.delete(f"{API}/shift-roles/{role.json()['id']}", headers=headers).status_code == 204
    )
    assert (
        client.delete(f"{API}/shift-assignments/{assignment_id}", headers=headers).status_code
        == 204
    )
    assert client.delete(f"{API}/shifts/{shift_id}", headers=headers).status_code == 204
    assert (
        client.delete(f"{API}/shift-areas/{area.json()['id']}", headers=headers).status_code == 204
    )
    assert client.delete(f"{API}/shift-days/{day.json()['id']}", headers=headers).status_code == 204


@pytest.fixture
def gone(
    db_session: Session, group: Group, plan: Plan, monkeypatch: pytest.MonkeyPatch
) -> PlanningShiftAssignment:
    """Fills a place whose shift somebody else deletes just before the next request locks it.

    :param db_session: Database session.
    :param group: The group.
    :param plan: The small plan.
    :param monkeypatch: Slips the deletion in where the service takes the lock.
    :return: The place, in the shift ``plan.morning``.
    """
    place = add_assignment(
        db_session, group, plan.morning, AssignmentValues(placeholder="Nachbarverein")
    )
    db_session.commit()
    shift_id = plan.morning.id

    def deleted_first(db: Session, group_ids: list) -> None:
        """Deletes the shift as another connection would, past the objects of this session.

        :param db: Session of the request.
        :param group_ids: The groups to lock.
        """
        db.connection().execute(delete(PlanningShift).where(PlanningShift.id == shift_id))

    monkeypatch.setattr(shifts, "lock_groups", deleted_first)
    return place


@pytest.mark.parametrize("what", ["change", "delete", "fill", "change place", "free place"])
def test_pages_answer_404_for_a_shift_deleted_meanwhile(
    db_session: Session,
    group: Group,
    plan: Plan,
    gone: PlanningShiftAssignment,
    client: TestClient,
    settings: Settings,
    what: str,
) -> None:
    """The shift is there when the page loads it and gone when it is locked (#1057)."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    shift = f"{ORG}/shifts/{plan.morning.id}"
    place = f"{ORG}/shift-assignments/{gone.id}"
    times = {"starts_at": "10:00", "ends_at": "14:00"}
    ids = {"area_id": str(plan.kasse.id), "day_id": str(plan.fest.id)}
    path, data = {
        "change": (shift, {**ids, **times}),
        "delete": (f"{shift}/delete", {}),
        "fill": (f"{shift}/assignments", {"placeholder": "Jugend"}),
        "change place": (place, {"placeholder": "Nachbarverein", "places": "2"}),
        "free place": (f"{place}/delete", {}),
    }[what]

    assert client.post(path, data=data).status_code == 404


@pytest.mark.parametrize("what", ["change", "delete", "fill", "change place", "free place"])
def test_api_answers_404_for_a_shift_deleted_meanwhile(
    db_session: Session,
    group: Group,
    plan: Plan,
    gone: PlanningShiftAssignment,
    client: TestClient,
    idp: FakeIdp,
    what: str,
) -> None:
    """The same through the API (#1057)."""
    api_member(db_session, group, Role.EDITOR)
    shift = f"{API}/shifts/{plan.morning.id}"
    place = f"{API}/shift-assignments/{gone.id}"
    method, path, body = {
        "change": ("PATCH", shift, {"needed": 3}),
        "delete": ("DELETE", shift, None),
        "fill": ("POST", f"{shift}/assignments", {"placeholder": "Jugend"}),
        "change place": ("PATCH", place, {"places": 2}),
        "free place": ("DELETE", place, None),
    }[what]

    answer = client.request(method, path, json=body, headers=bearer(idp.token()))

    assert answer.status_code == 404


def delete_first(
    monkeypatch: pytest.MonkeyPatch, table: type, row_id: uuid.UUID, *modules: ModuleType
) -> None:
    """Lets somebody else delete a row just before the next request gets the lock of the group.

    :param monkeypatch: Slips the deletion in where the lock is taken.
    :param table: Table of the row.
    :param row_id: Id of the row.
    :param modules: Modules that lock the group themselves; every flush does it anyway.
    """

    def deleted(db: Session, group_ids: Collection[uuid.UUID]) -> None:
        """Deletes the row as another connection would, past the objects of this session.

        :param db: Session of the request.
        :param group_ids: The groups to lock.
        """
        with db.no_autoflush:
            db.connection().execute(delete(table).where(table.id == row_id))

    for module in (change_seq, *modules):
        monkeypatch.setattr(module, "lock_groups", deleted)


@pytest.mark.parametrize("api", [False, True], ids=["web", "api"])
@pytest.mark.parametrize("what", ["day", "area"])
def test_a_day_or_area_deleted_meanwhile_is_not_found(
    db_session: Session,
    group: Group,
    plan: Plan,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    api: bool,
) -> None:
    """The day or area is there when the request loads it and gone when it is written (#1181)."""
    row = plan.fest if what == "day" else plan.kasse
    path = f"shift-{what}s/{row.id}"
    new = {"day": FEST.isoformat(), "title": "Aufbau"} if what == "day" else {"name": "Kaffee"}
    if api:
        api_member(db_session, group, Role.EDITOR)
    else:
        log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    delete_first(monkeypatch, type(row), row.id, shifts)

    if api:
        answer = client.patch(f"{API}/{path}", json=new, headers=bearer(idp.token()))
    else:
        answer = client.post(f"{ORG}/{path}", data=new)

    assert answer.status_code == 404


@pytest.mark.parametrize("what", ["shift-days", "shift-areas", "notes", "shift"])
@pytest.mark.parametrize("api", [False, True], ids=["web", "api"])
def test_a_project_deleted_meanwhile_is_not_found(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    api: bool,
) -> None:
    """Somebody deletes the project while something is added to it or it is moved (#1181)."""
    new = {
        "shift-days": {"day": FEST.isoformat()},
        "shift-areas": {"name": "Kaffee"},
        "notes": {"title": "Zelt"},
        "shift": {"anchor": (FEST + timedelta(days=7)).isoformat()},
    }[what]
    path = f"projects/{project.id}/{what}"
    if api:
        api_member(db_session, group, Role.EDITOR)
    else:
        log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    delete_first(monkeypatch, PlanningProject, project.id, shifts, plan_templates)

    if api:
        answer = client.post(f"{API}/{path}", json=new, headers=bearer(idp.token()))
        assert answer.json()["detail"]["code"] == "not_found"
    else:
        answer = client.post(f"{ORG}/{path}", data=new)

    assert answer.status_code == 404


def test_api_rights(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    idp: FakeIdp,
) -> None:
    """A member reads the plan but changes nothing; the mine API lists own shifts."""
    member = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())
    own = create_person(db_session, group, PersonValues(last_name="Selbst"))
    own.membership_id = member.id
    add_assignment(db_session, group, plan.morning, AssignmentValues(person_id=own.id))
    db_session.commit()

    assert client.get(f"{API}/projects/{project.id}/shift-plan", headers=headers).status_code == 200
    assert (
        client.post(
            f"{API}/shifts/{plan.morning.id}/assignments",
            json={"placeholder": "X"},
            headers=headers,
        ).status_code
        == 403
    )
    assert client.delete(f"{API}/shift-days/{plan.fest.id}", headers=headers).status_code == 403
    mine = client.get(f"{API}/mine", headers=headers)
    assert [each["title"] for each in mine.json()["shifts"]] == ["Kasse"]


def test_assigning_opens_a_modal_that_loads_its_form(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """The plan has one modal that loads the forms per htmx; the page works without (#764)."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    mia = person(db_session, group, "Muster")
    log_in(client, editor.user, settings)
    base = f"{ORG}/projects/{project.id}/shifts"
    url = f"{ORG}/shifts/{plan.morning.id}/assign"

    grid = client.get(base, params={"day": FEST.isoformat()}).text
    loaded = client.get(url, headers={"HX-Request": "true"}).text
    added = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"person_id": str(mia.id), "version": str(plan.morning.version)},
        headers={"HX-Request": "true"},
    ).text
    page = client.get(url).text

    assert 'id="shift-assign-modal"' in grid and 'id="shift-assign-body"' in grid
    assert f'hx-get="{url}"' in grid and 'hx-target="#shift-assign-body"' in grid
    assert "js/organisation-modals.js" in grid and "data-error=" in grid
    assert 'data-bs-target="#shift-assign-modal"' in grid and "hx-post" not in grid
    # The forms of the modal post per htmx, the box of the plan follows as an out-of-band swap
    assert 'hx-post="' in loaded and f'id="shift-edit-{plan.morning.id}"' in loaded
    assert f'id="shift-{plan.morning.id}"' in added and 'hx-swap-oob="true"' in added
    assert "Mia Muster" in added
    # Without JavaScript the page has plain forms
    assert "hx-post" not in page and 'action="' in page and "Mia Muster" in page


def test_a_refused_assignment_names_its_field(
    db_session: Session, group: Group, plan: Plan, client: TestClient, settings: Settings
) -> None:
    """The message stands at the field, the rest of the form stays as entered (#1264)."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    log_in(client, editor.user, settings)
    path = f"{ORG}/shifts/{plan.morning.id}/assignments"
    sent = {"version": str(plan.morning.version), "starts_at": "09:15", "tentative": "true"}

    nobody = client.post(path, data=sent, headers={"HX-Request": "true"}).text
    places = client.post(
        path, data={**sent, "placeholder": "Jugend", "places": "0"}, headers={"HX-Request": "true"}
    ).text
    page = client.post(path, data=sent)

    message = "Bitte eine Person oder einen Platzhalter wählen."
    assert refused_fields(nobody) == {"person_id": message}
    assert 'name="starts_at" value="09:15"' in nobody
    assert re.search(r'name="tentative" value="true" checked', nobody)
    assert list(refused_fields(places)) == ["places"]
    assert 'value="Jugend"' in places
    # Without htmx the page of the cell comes back the same way
    assert page.status_code == 422 and refused_fields(page.text) == {"person_id": message}
    assert 'name="starts_at" value="09:15"' in page.text


def test_stale_version_in_the_modal_shows_note_and_fresh_cell(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """A stale version from the modal answers with a note and the fresh cell (#764)."""
    editor = join(db_session, group, "Ella Orga", Role.EDITOR)
    mia = person(db_session, group, "Muster")
    log_in(client, editor.user, settings)

    stale = client.post(
        f"{ORG}/shifts/{plan.morning.id}/assignments",
        data={"person_id": str(mia.id), "version": "-1"},
        headers={"HX-Request": "true"},
    ).text

    assert f'id="shift-edit-{plan.morning.id}"' in stale and "inzwischen" in stale
    assert f'id="shift-{plan.morning.id}"' in stale and 'hx-swap-oob="true"' in stale


def test_a_refused_place_keeps_what_was_typed(
    db_session: Session,
    group: Group,
    project: PlanningProject,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """The fresh form of the shift holds the typed values, saving again fills the place."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    mia = person(db_session, group, "Muster")
    url = f"{ORG}/shifts/{plan.morning.id}/assignments"
    typed = {"placeholder": "Brassband Musterhausen", "places": "3", "tentative": "true"}
    typed |= {"starts_at": "10:15", "ends_at": "11:45", "person_id": str(mia.id)}

    page = client.post(
        url, data=typed | {"version": "99"}, headers={"HX-Request": "true"}
    ).text.split('class="nw-shift-add"')[1]

    for name in ("placeholder", "places", "starts_at", "ends_at"):
        assert re.search(rf'name="{name}"[^>]* value="{typed[name]}"', page), name
    assert re.search(r'name="tentative"[^>]* checked', page)
    assert f'<option value="{mia.id}" selected>' in page
    version = re.search(r'name="version" value="(\d+)"', page)
    assert version is not None
    del typed["person_id"]
    done = client.post(url, data=typed | {"version": version[1]}, headers={"HX-Request": "true"})
    assert "Brassband Musterhausen" in done.text and 'value="10:15"' in done.text
    # The same without htmx: the note, what was typed and the version of now
    outdated = client.post(url, data=typed | {"version": "99"})
    assert outdated.status_code == 422 and "inzwischen" in outdated.text
    assert 'value="Brassband Musterhausen"' in outdated.text and 'value="99"' not in outdated.text
    # Once it is saved the form is empty again
    assert 'value="Brassband' not in done.text.split('class="nw-shift-add"')[1]


def test_an_outdated_shift_form_says_what_saving_does(
    db_session: Session,
    group: Group,
    plan: Plan,
    client: TestClient,
    settings: Settings,
) -> None:
    """The typed values stay with a way to the stored ones, saving again replaces those."""
    log_in(client, join(db_session, group, "Ella Orga", Role.EDITOR).user, settings)
    url = f"{ORG}/shifts/{plan.morning.id}"
    fields = re.compile(r'name="version" value="(\d+)"')
    old = fields.search(client.get(f"{url}/edit").text)
    assert old is not None
    form = {"area_id": str(plan.kasse.id), "day_id": str(plan.morning.day_id)}
    form |= {"starts_at": "10:00", "ends_at": "12:00", "needed": "2", "version": old[1]}
    client.post(url, data=form | {"label": "Fremd"})

    page = client.post(url, data=form | {"label": "Eigen"}).text
    assert "Deine Eingaben stehen noch da" in page and 'value="Eigen"' in page
    assert page.count("Deine Eingaben stehen noch da") == 1
    assert f'href="{url}/edit"' in page and "ist neu geladen" not in page
    new = fields.search(page)
    assert new is not None and new[1] != old[1]
    client.post(url, data=form | {"label": "Eigen", "version": new[1]})
    db_session.expire_all()
    assert plan.morning.label == "Eigen"


def test_a_night_shift_stays_until_it_ends(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It shows after midnight, the calendar looks a month back, also at finished events (#1054)."""
    fest = date(2027, 7, 3)
    member = add_member(db_session, group, make_user(db_session, "Mia"), Role.EDITOR)
    project = make_project(db_session, group, "Fest", event_starts_on=fest)
    day = create_day(db_session, group, project, DayValues(fest))
    area = create_area(db_session, group, project, AreaValues("Bar"))
    helper = create_person(db_session, group, PersonValues(last_name="Muster"))
    helper.membership_id = member.id
    for start, end in ((time(18), time(21)), (time(22), time(4)), (time(21), None)):
        shift = create_shift(
            db_session, group, project, ShiftValues(area.id, day.id, start, end, end is None)
        )
        add_assignment(db_session, group, shift, AssignmentValues(helper.id))
    ctx = GroupContext(group, member.user, member, frozenset())

    def seen(moment: datetime, back: timedelta = timedelta(0)) -> list[str]:
        """Lists the start hours the member sees at a moment.

        :param moment: Local time.
        :param back: How far to look back.
        :return: Hours of the shifts.
        """
        monkeypatch.setattr(shifts, "now", lambda: moment.astimezone())
        monkeypatch.setattr(shifts, "today", moment.date)
        return [entry.duty.time_text[:2] for entry in my_duties(db_session, ctx, back)]

    assert seen(datetime(2027, 7, 3, 23)) == ["18", "21", "22"]
    assert seen(datetime(2027, 7, 4, 0, 30)) == ["21", "22"]
    assert "22" not in seen(datetime(2027, 7, 4, 4))
    assert seen(datetime(2027, 7, 4, 12)) == []
    project.status, project.closed_on = ProjectStatus.DONE, fest
    month = timedelta(days=31)
    assert seen(datetime(2027, 7, 20), month) == ["18", "21", "22"]
    assert seen(datetime(2027, 8, 4), month) == []
