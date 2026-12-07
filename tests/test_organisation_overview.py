# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the figures, charts and start page of the organisation module (#450).

Covers the live counts (closed projects, dropped tasks and other groups do not count), the nightly
snapshot and the API of the statistics, the charts of due and finished tasks, and the start page
``/g/{slug}/organisation`` with figures, the member's own open tasks (only with
``organisation.eigene`` and a membership), 403 without the read right and 404 for outsiders.
Groups and names are invented.
"""

from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    Membership,
    ProjectStatus,
    Role,
    RolePermission,
    TaskStatus,
    User,
)
from tutti.modules.organisation import stats as org_stats
from tutti.modules.organisation.access import OWN, READ
from tutti.modules.organisation.service import (
    MilestoneValues,
    create_milestone,
    set_milestone_reached,
    set_project_status,
    set_task_status,
)
from tutti.stats.charts import month_starts
from tutti.stats.daily import snapshot_group

PAGE = "/g/beispiel/organisation"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates the group ``musterhausen`` with the module Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    created.enabled_modules = [*created.enabled_modules, "organisation"]
    db_session.commit()
    return created


def member_with_permissions(
    db: Session, group: Group, permissions: list[str]
) -> tuple[User, Membership]:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: Group to join.
    :param permissions: Permission keys of the role.
    :return: The user and the membership.
    """
    role = GroupRole(group_id=group.id, name="Nur lesen")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    user = make_user(db, "Lena")
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user, membership


def fill(db: Session, group: Group, assignee=None) -> None:
    """Writes a running festival with open, overdue, done and dropped tasks and milestones.

    :param db: Database session of the test.
    :param group: The group.
    :param assignee: Membership id that gets the overdue and the open task, or none.
    """
    now = today()
    festival = make_project(db, group, "Sommerfest", event_starts_on=now + timedelta(days=40))
    make_task(db, festival, "Zelt bestellen", assignee_membership_id=assignee)
    make_task(
        db,
        festival,
        "Ausschank anmelden",
        due_on=now - timedelta(days=3),
        assignee_membership_id=assignee,
    )
    make_task(db, festival, "Plakate drucken", due_on=now + timedelta(days=10))
    done = make_task(db, festival, "Bänke reservieren")
    set_task_status(db, done, TaskStatus.DONE, None)
    dropped = make_task(db, festival, "Feuerwerk", due_on=now - timedelta(days=1))
    set_task_status(db, dropped, TaskStatus.DROPPED, None)
    create_milestone(
        db,
        group,
        festival,
        MilestoneValues(name="Getränke bestellt", due_on=now + timedelta(days=5)),
    )
    create_milestone(
        db, group, festival, MilestoneValues(name="Eröffnung", due_on=now + timedelta(days=40))
    )
    reached = create_milestone(
        db, group, festival, MilestoneValues(name="Programm steht", due_on=now + timedelta(days=2))
    )
    set_milestone_reached(db, reached, now)
    # A finished project: its open task and milestone do not count any more
    past = make_project(db, group, "Frühjahrskonzert", event_starts_on=now - timedelta(days=20))
    make_task(db, past, "Liegengeblieben", due_on=now - timedelta(days=30))
    create_milestone(
        db, group, past, MilestoneValues(name="Nachlese", due_on=now + timedelta(days=3))
    )
    set_project_status(db, past, ProjectStatus.DONE, now)
    db.commit()


def test_counts_leave_out_closed_projects_dropped_tasks_and_other_groups(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """Only the running festival counts; the other group's data stays out."""
    fill(db_session, group)
    fill(db_session, other_group)

    values = org_stats.counts(db_session, group)

    assert values == {
        "organisation.projects_open": 1,
        "organisation.projects_done_year": 1,
        "organisation.tasks_open": 3,
        "organisation.tasks_overdue": 1,
        "organisation.milestones_next": 1,
        "organisation.tasks_done_month": 1,
    }


def test_snapshot_announces_exactly_the_stat_figures(db_session: Session, group: Group) -> None:
    """The nightly snapshot returns a value for every announced figure and nothing else."""
    fill(db_session, group)

    snapshot = org_stats.stat_snapshot(db_session, group)

    assert set(snapshot) == {figure.key for figure in org_stats.STAT_FIGURES}
    assert all(not figure.additive for figure in org_stats.STAT_FIGURES)


def test_done_chart_counts_by_local_month_of_completion(db_session: Session, group: Group) -> None:
    """A task finished two months ago lands in that month, reopened tasks do not count."""
    project = make_project(db_session, group, "Ausflug")
    earlier = make_task(db_session, project, "Bus buchen")
    set_task_status(db_session, earlier, TaskStatus.DONE, None)
    starts = month_starts()
    earlier.completed_at = datetime.combine(starts[-3] + timedelta(days=4), time(12)).astimezone()
    now_done = make_task(db_session, project, "Route planen")
    set_task_status(db_session, now_done, TaskStatus.DONE, None)
    reopened = make_task(db_session, project, "Proviant")
    set_task_status(db_session, reopened, TaskStatus.DONE, None)
    set_task_status(db_session, reopened, TaskStatus.OPEN, None)
    db_session.commit()

    chart = org_stats.done_chart(db_session, group)

    values = chart.series[0].values
    assert values[-1] == 1 and values[-3] == 1 and sum(values) == 2


def test_charts_skip_counting_without_the_read_right(db_session: Session, group: Group) -> None:
    """Nobody without the read right gets a chart; with it both charts come in order."""
    fill(db_session, group)

    assert org_stats.overview_charts(db_session, group, lambda _permission: False) == []
    charts = org_stats.overview_charts(db_session, group, lambda _permission: True)
    assert [chart.key for chart in charts] == [
        "organisation.tasks_due",
        "organisation.tasks_done",
    ]
    due = charts[0].series[0].values
    # Overdue first, then the task due in ten days; the undated task is only in the note
    assert due[0] == 1 and sum(due) == 2
    assert "1 Aufgabe ohne Fälligkeit" in charts[0].note


def test_start_page_shows_figures_charts_and_own_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with reading and own tasks sees the figures, the charts and their tasks."""
    user = make_user(db_session, "Nora")
    membership = add_member(db_session, group, user, Role.MEMBER)
    fill(db_session, group, assignee=membership.id)
    log_in(client, user, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    text = response.text
    assert 'aria-label="Kennzahlen"' in text
    assert "offene Aufgaben" in text and "Meilensteine in 30 Tagen" in text
    assert "Fällige Aufgaben" in text and "Erledigte Aufgaben je Monat" in text
    assert "Meine offenen Aufgaben" in text
    assert "Ausschank anmelden" in text and "überfällig" in text
    assert f'href="{PAGE}/mine#aufgaben"' in text
    # The other member's figures are no person figures: nobody's name appears among them
    assert "Nora" not in text.split('aria-label="Kennzahlen"')[1].split("</ul>")[0]


def test_start_page_without_own_tasks_permission_hides_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Reading alone shows figures, not the own tasks, even when tasks are assigned."""
    user, membership = member_with_permissions(db_session, group, [READ])
    fill(db_session, group, assignee=membership.id)
    log_in(client, user, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert 'aria-label="Kennzahlen"' in response.text
    assert "Meine offenen Aufgaben" not in response.text


def test_start_page_without_read_permission_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Own tasks alone do not open the start page with its figures."""
    user, membership = member_with_permissions(db_session, group, [OWN])
    fill(db_session, group, assignee=membership.id)
    log_in(client, user, settings)

    assert client.get(PAGE).status_code == 403


def test_start_page_of_another_group_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, other_group: Group
) -> None:
    """A member of Musterhausen learns nothing about the figures of Beispielstadt."""
    fill(db_session, group)
    user = make_user(db_session, "Fremd")
    add_member(db_session, other_group, user, Role.EDITOR)
    log_in(client, user, settings)

    assert client.get(PAGE).status_code == 404


def test_start_page_lists_at_most_five_own_tasks(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With more own tasks the page links to the rest under "Meine Aufgaben"."""
    user = make_user(db_session, "Nora")
    membership = add_member(db_session, group, user, Role.MEMBER)
    project = make_project(db_session, group, "Jubiläum")
    for number in range(7):
        make_task(
            db_session,
            project,
            f"Aufgabe Nummer {number}",
            assignee_membership_id=membership.id,
            due_on=today() + timedelta(days=number),
        )
    log_in(client, user, settings)

    text = client.get(PAGE).text

    assert text.count("Aufgabe Nummer") == 5
    assert "2 weitere Aufgaben" in text


def test_api_statistics_carry_the_organisation_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The API of the statistics lists the module like Noten and Inventar, as snapshots."""
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    owner = make_user(db_session, "Vorstand")
    add_member(db_session, group, owner, Role.EDITOR)
    fill(db_session, group)
    snapshot_group(db_session, group, today())
    db_session.commit()
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    headers = bearer(idp.token(sub=owner.oidc_subject, email=owner.email, groups=[]))

    body = client.get(f"/api/v1/g/{group.slug}/stats", headers=headers).json()

    section = next(m for m in body["modules"] if m["module"] == "organisation")
    figures = {f["key"]: (f["value"], f["kind"]) for f in section["figures"]}
    assert figures["organisation.tasks_open"] == (3, "snapshot")
    assert figures["organisation.tasks_overdue"] == (1, "snapshot")
    assert figures["organisation.milestones_next"] == (1, "snapshot")
    assert set(figures) == {figure.key for figure in org_stats.STAT_FIGURES}
