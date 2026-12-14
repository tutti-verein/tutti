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

from datetime import date, time, timedelta

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    PlanningPerson,
    PlanningProject,
    PlanningShift,
    PlanningShiftAssignment,
    Role,
    RolePermission,
    ShiftDayKind,
    ShiftRoleKind,
)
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
            "starts_at": "09:00",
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
        json={"day_id": day.json()["id"], "area_id": area.json()["id"], "starts_at": "09:10"},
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
