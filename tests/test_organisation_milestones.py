# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for milestones and dependencies in the organisation module (#445).

Covers the services (milestones waiting for tasks and milestones, replacing the list, cycles
across tasks and milestones, other projects and groups, states, the open tasks leading to a
milestone, the event day as fixed milestone, the hint when something begins before what it waits
for ends, dates that never move), the pages (milestone section, form with errors at the field,
reached and reopened, deleting, "Wartet auf" in the task form, the hint at the task row), the
rights (members read but do not write, 404 for another group) and the same through the API.
"""

from datetime import time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_task, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    Membership,
    PlanningDependency,
    PlanningMilestone,
    PlanningProject,
    Role,
    TaskStatus,
)
from tutti.modules.organisation.milestones import (
    EVENT_DAY_NAME,
    MilestoneState,
    begins_before,
    milestone_state,
    parse_ref,
    project_milestones,
    task_plans,
)
from tutti.modules.organisation.service import (
    DependencyKind,
    DependencyRef,
    MilestoneValues,
    PlanningError,
    TaskValues,
    add_dependency,
    create_milestone,
    delete_milestone,
    dependencies,
    set_dependencies,
    set_milestone_reached,
    set_task_status,
    update_task,
)

ORG = "/g/beispiel/organisation"
API = "/api/v1/g/beispiel/organisation"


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
    """Creates a running project without an event day.

    :param db_session: Database session.
    :param group: The group.
    :return: The project.
    """
    return make_project(db_session, group, "Sommerfest Beispielstadt")


def milestone(
    db: Session, project: PlanningProject, name: str, days: int = 10, at: time | None = None
) -> PlanningMilestone:
    """Creates a milestone some days from today and commits.

    :param db: Database session.
    :param project: The project.
    :param name: Name of the milestone.
    :param days: Days from today, negative for the past.
    :param at: Time of day.
    :return: The milestone.
    """
    group = db.get(Group, project.group_id)
    created = create_milestone(
        db,
        group,
        project,
        MilestoneValues(name=name, due_on=today() + timedelta(days=days), due_time=at),
    )
    db.commit()
    return created


def task_ref(task: object) -> DependencyRef:
    """Names a task as an entry of "wartet auf".

    :param task: The task.
    :return: The entry.
    """
    return DependencyRef(DependencyKind.TASK, task.id)  # type: ignore[attr-defined]


def milestone_ref(item: PlanningMilestone) -> DependencyRef:
    """Names a milestone as an entry of "wartet auf".

    :param item: The milestone.
    :return: The entry.
    """
    return DependencyRef(DependencyKind.MILESTONE, item.id)


def join(db: Session, group: Group, name: str, role: Role = Role.MEMBER) -> Membership:
    """Adds a new user to the group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param role: Level in the group.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), role)


# --- Services -----------------------------------------------------------------------------------


def test_milestone_waits_for_task_and_milestone(db_session: Session, project) -> None:
    """A milestone waits for a task and another milestone of the project."""
    permit = make_task(db_session, project, "Genehmigung beantragen")
    program = milestone(db_session, project, "Programm steht", 5)
    print_ready = milestone(db_session, project, "Plakate gedruckt", 10)

    stored = set_dependencies(db_session, print_ready, [task_ref(permit), milestone_ref(program)])

    assert {(each.predecessor_task_id, each.predecessor_milestone_id) for each in stored} == {
        (permit.id, None),
        (None, program.id),
    }
    assert all(each.milestone_id == print_ready.id and each.task_id is None for each in stored)


def test_set_dependencies_replaces_the_list(db_session: Session, project) -> None:
    """Entries left out are removed, kept ones stay the same rows."""
    first = make_task(db_session, project, "A")
    second = make_task(db_session, project, "B")
    waiting = make_task(db_session, project, "C")
    kept = set_dependencies(db_session, waiting, [task_ref(first), task_ref(second)])
    kept_id = next(each.id for each in kept if each.predecessor_task_id == first.id)

    after = set_dependencies(db_session, waiting, [task_ref(first)])

    assert [each.id for each in after] == [kept_id]
    assert [each.predecessor_task_id for each in dependencies(db_session, waiting)] == [first.id]
    assert set_dependencies(db_session, waiting, []) == []


def test_cycle_through_a_milestone_is_rejected(db_session: Session, project) -> None:
    """Task A waits for milestone M, M waits for task B: B must not wait for A."""
    first = make_task(db_session, project, "A")
    second = make_task(db_session, project, "B")
    gate = milestone(db_session, project, "M")
    add_dependency(db_session, first, predecessor_milestone=gate)
    add_dependency(db_session, gate, predecessor_task=second)

    with pytest.raises(PlanningError) as caught:
        add_dependency(db_session, second, predecessor_task=first)

    assert caught.value.field == "depends_on"
    assert "Kreis" in str(caught.value)


def test_milestone_cannot_wait_for_itself(db_session: Session, project) -> None:
    """Waiting for itself is refused at the field."""
    gate = milestone(db_session, project, "M")

    with pytest.raises(PlanningError) as caught:
        set_dependencies(db_session, gate, [milestone_ref(gate)])

    assert caught.value.field == "depends_on"


def test_dependency_on_another_group_reads_like_unknown(
    db_session: Session, group: Group, project
) -> None:
    """A task of another group or project gets the same answer as an unknown id."""
    other = make_group(db_session, "andere")
    foreign = make_task(db_session, make_project(db_session, other, "Fremd"), "Fremd")
    neighbour = make_task(db_session, make_project(db_session, group, "Herbstfest"), "Nachbar")
    waiting = make_task(db_session, project, "A")
    unknown = DependencyRef(DependencyKind.TASK, foreign.project_id)

    messages = set()
    for ref in (task_ref(foreign), task_ref(neighbour), unknown):
        with pytest.raises(PlanningError) as caught:
            set_dependencies(db_session, waiting, [ref])
        messages.add(str(caught.value))

    assert len(messages) == 1


def test_task_values_carry_dependencies(db_session: Session, group: Group, project) -> None:
    """``depends_on`` in the values sets the list, ``None`` keeps it."""
    first = make_task(db_session, project, "A")
    waiting = make_task(db_session, project, "B")
    values = TaskValues(title="B", depends_on=(task_ref(first),))

    update_task(db_session, group, waiting, values)
    update_task(db_session, group, waiting, TaskValues(title="B neu"))

    assert [each.predecessor_task_id for each in dependencies(db_session, waiting)] == [first.id]


def test_deleting_a_milestone_drops_its_dependencies(db_session: Session, project) -> None:
    """Whatever waited for the milestone no longer does; the waiting task stays."""
    gate = milestone(db_session, project, "M")
    waiting = make_task(db_session, project, "A")
    add_dependency(db_session, waiting, predecessor_milestone=gate)
    db_session.commit()

    delete_milestone(db_session, gate)
    db_session.commit()

    assert db_session.scalars(select(PlanningDependency)).all() == []
    assert dependencies(db_session, waiting) == []


def test_milestone_states(db_session: Session, project) -> None:
    """Open while ahead, overdue once its day passed, reached with a day."""
    ahead = milestone(db_session, project, "Später", 3)
    late = milestone(db_session, project, "Vorbei", -3)
    reached = milestone(db_session, project, "Erledigt", -5)
    set_milestone_reached(db_session, reached, today() - timedelta(days=4))

    assert milestone_state(ahead) == MilestoneState.OPEN
    assert milestone_state(late) == MilestoneState.OVERDUE
    assert milestone_state(reached) == MilestoneState.REACHED


def test_reached_in_the_future_is_refused(db_session: Session, project) -> None:
    """A milestone cannot be reached tomorrow."""
    gate = milestone(db_session, project, "M")

    with pytest.raises(PlanningError) as caught:
        set_milestone_reached(db_session, gate, today() + timedelta(days=1))

    assert caught.value.field == "reached_on"


def test_open_tasks_leading_to_a_milestone(db_session: Session, project) -> None:
    """Open tasks before it count, through other milestones too; finished ones end the chain."""
    gate = milestone(db_session, project, "Plakate gedruckt", 10)
    program = milestone(db_session, project, "Programm steht", 5)
    layout = make_task(db_session, project, "Layout", due_on=today() + timedelta(days=8))
    bands = make_task(db_session, project, "Bands anfragen", due_on=today() + timedelta(days=2))
    done = make_task(db_session, project, "Saal buchen")
    behind_done = make_task(db_session, project, "Hinter erledigt")
    set_dependencies(db_session, gate, [task_ref(layout), milestone_ref(program)])
    set_dependencies(db_session, program, [task_ref(bands), task_ref(done)])
    set_dependencies(db_session, done, [task_ref(behind_done)])
    set_task_status(db_session, done, TaskStatus.DONE, None)
    db_session.commit()

    views = {view.name: view for view in project_milestones(db_session, project)}

    assert [task.title for task in views["Plakate gedruckt"].open_tasks] == [
        "Bands anfragen",
        "Layout",
    ]
    assert [task.title for task in views["Programm steht"].open_tasks] == ["Bands anfragen"]
    assert [entry.name for entry in views["Plakate gedruckt"].depends_on] == [
        "Layout",
        "Programm steht",
    ]


def test_dependencies_keep_their_order_when_the_clock_stands_still(
    db_session: Session, project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Entries stored in one go stay in the chosen order even if every timestamp is equal (#780)."""
    import tutti.models.base as base

    frozen = base.datetime.now(base.UTC)

    class FrozenClock(base.datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen

    monkeypatch.setattr(base, "datetime", FrozenClock)
    gate = milestone(db_session, project, "Plakate gedruckt", 10)
    for round_number in range(10):
        refs = [
            task_ref(make_task(db_session, project, f"Aufgabe {round_number}-{index}"))
            for index in range(3)
        ]
        set_dependencies(db_session, gate, [])
        set_dependencies(db_session, gate, refs)
        db_session.commit()

        assert [each.predecessor_task_id for each in dependencies(db_session, gate)] == [
            ref.id for ref in refs
        ]


def test_event_day_is_a_fixed_milestone(db_session: Session, group: Group) -> None:
    """The event day shows as fixed milestone with the open tasks due up to it."""
    day = today() + timedelta(days=20)
    festival = make_project(db_session, group, "Fest", event_starts_on=day)
    before = make_task(db_session, festival, "Bänke", due_on=day - timedelta(days=1))
    make_task(db_session, festival, "Abbau", due_on=day + timedelta(days=2))
    milestone(db_session, festival, "Anmeldeschluss", 5)

    views = project_milestones(db_session, festival)

    assert [view.name for view in views] == ["Anmeldeschluss", EVENT_DAY_NAME]
    event = views[1]
    assert event.fixed and event.milestone is None
    assert event.state == MilestoneState.OPEN
    assert [task.id for task in event.open_tasks] == [before.id]


def test_no_event_day_without_an_event(db_session: Session, project) -> None:
    """A project without an event day has no fixed milestone."""
    assert project_milestones(db_session, project) == []


def test_begins_before_compares_times_only_when_both_have_one() -> None:
    """Days decide; on the same day only two times can say "too early"."""
    day = today()

    assert begins_before((day, None), (day + timedelta(days=1), None))
    assert not begins_before((day, None), (day, time(18, 0)))
    assert begins_before((day, time(17, 0)), (day, time(18, 0)))
    assert not begins_before((day, time(18, 0)), (day, time(18, 0)))


def test_hint_when_a_task_begins_before_its_predecessor_ends(
    db_session: Session, group: Group, project
) -> None:
    """The hint names the late predecessor; dates stay as entered; a done one gives none."""
    order = make_task(db_session, project, "Bestellen", due_on=today() + timedelta(days=10))
    pick_up = make_task(db_session, project, "Abholen", due_on=today() + timedelta(days=5))
    add_dependency(db_session, pick_up, predecessor_task=order)
    db_session.commit()

    late = task_plans(db_session, [pick_up])[pick_up.id]
    set_task_status(db_session, order, TaskStatus.DONE, None)
    after = task_plans(db_session, [pick_up])[pick_up.id]

    assert late.late == ["Bestellen"]
    assert pick_up.due_on == today() + timedelta(days=5)
    assert after.late == [] and after.depends_on[0].finished


def test_milestone_before_its_predecessor_gets_a_hint(db_session: Session, project) -> None:
    """A milestone due before a task it waits for shows that task."""
    gate = milestone(db_session, project, "Druck", 3)
    layout = make_task(db_session, project, "Layout", due_on=today() + timedelta(days=6))
    set_dependencies(db_session, gate, [task_ref(layout)])

    view = next(each for each in project_milestones(db_session, project) if each.name == "Druck")

    assert view.late == ["Layout"]


def test_parse_ref_refuses_garbage() -> None:
    """Only ``task:<id>`` and ``milestone:<id>`` are read."""
    with pytest.raises(PlanningError):
        parse_ref("gruppe:1")
    with pytest.raises(PlanningError):
        parse_ref("task:kein-uuid")


# --- Pages --------------------------------------------------------------------------------------


def test_project_page_shows_milestones(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Members see state, open tasks and the fixed event day, but no actions."""
    festival = make_project(db_session, group, "Fest", event_starts_on=today() + timedelta(days=30))
    gate = milestone(db_session, festival, "Genehmigung liegt vor", -2)
    permit = make_task(db_session, festival, "Antrag stellen", due_on=today() - timedelta(days=5))
    set_dependencies(db_session, gate, [task_ref(permit)])
    db_session.commit()
    log_in(client, join(db_session, group, "Max").user, settings)

    page = client.get(f"{ORG}/projects/{festival.id}")

    section = page.text.split('id="meilensteine"')[1].split("</section>")[0]
    assert page.status_code == 200
    assert "Genehmigung liegt vor" in section and "Überfällig" in section
    assert EVENT_DAY_NAME in section and "fest" in section
    assert "Antrag stellen" in section and "wartet auf" in section
    assert "/edit" not in section and "/reached" not in section


def test_editor_creates_edits_reaches_and_deletes_a_milestone(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """Form, waiting list, reached and reopened, deleted."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    layout = make_task(db_session, project, "Layout")

    form = client.get(f"{ORG}/projects/{project.id}/milestones/new")
    created = client.post(
        f"{ORG}/projects/{project.id}/milestones",
        data={
            "name": "Plakate gedruckt",
            "due_on": (today() + timedelta(days=7)).isoformat(),
            "due_time": "10:00",
            "depends_on": [f"task:{layout.id}"],
        },
        follow_redirects=False,
    )
    gate = db_session.scalar(select(PlanningMilestone))
    edit = client.get(f"{ORG}/milestones/{gate.id}/edit")
    reached = client.post(
        f"{ORG}/milestones/{gate.id}/reached", data={"reached": "true"}, follow_redirects=False
    )
    db_session.refresh(gate)
    reached_on = gate.reached_on
    client.post(f"{ORG}/milestones/{gate.id}/reached", data={"reached": "false"})
    db_session.refresh(gate)
    reopened = gate.reached_on
    changed = client.post(
        f"{ORG}/milestones/{gate.id}",
        data={"name": "Plakate fertig", "due_on": gate.due_on.isoformat()},
        follow_redirects=False,
    )
    db_session.refresh(gate)
    waits_after_change = dependencies(db_session, gate)
    deleted = client.post(f"{ORG}/milestones/{gate.id}/delete", follow_redirects=False)

    assert form.status_code == 200 and "Layout" in form.text
    assert created.status_code == 303 and created.headers["location"].endswith("#meilensteine")
    assert f'value="task:{layout.id}" checked' in edit.text
    assert reached.status_code == 303 and reached_on == today()
    assert reopened is None
    assert changed.status_code == 303 and gate.name == "Plakate fertig"
    assert waits_after_change == []
    assert deleted.status_code == 303
    assert db_session.scalars(select(PlanningMilestone)).all() == []


def test_milestone_form_shows_errors_at_the_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A missing day and a cycle come back as 400 with the message."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    gate = milestone(db_session, project, "M")
    task = make_task(db_session, project, "A")
    add_dependency(db_session, task, predecessor_milestone=gate)
    db_session.commit()

    no_day = client.post(f"{ORG}/projects/{project.id}/milestones", data={"name": "X"})
    cycle = client.post(
        f"{ORG}/milestones/{gate.id}",
        data={"name": "M", "due_on": gate.due_on.isoformat(), "depends_on": [f"task:{task.id}"]},
    )

    assert no_day.status_code == 400 and "Der Tag fehlt" in no_day.text
    assert cycle.status_code == 400 and "Kreis" in cycle.text
    assert 'id="depends_on-error"' in cycle.text


def test_task_form_sets_waiting_and_row_shows_the_hint(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """The task form saves "Wartet auf"; the project page shows the hint at the task."""
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)
    order = make_task(db_session, project, "Bestellen", due_on=today() + timedelta(days=10))
    pick_up = make_task(db_session, project, "Abholen", due_on=today() + timedelta(days=5))

    saved = client.post(
        f"{ORG}/tasks/{pick_up.id}",
        data={
            "title": "Abholen",
            "due_on": pick_up.due_on.isoformat(),
            "priority": "normal",
            "status": "open",
            "depends_on": [f"task:{order.id}"],
        },
        follow_redirects=False,
    )
    page = client.get(f"{ORG}/projects/{project.id}")
    form = client.get(f"{ORG}/tasks/{pick_up.id}/edit")
    garbage = client.post(
        f"{ORG}/tasks/{pick_up.id}",
        data={"title": "Abholen", "priority": "normal", "depends_on": ["gruppe:1"]},
    )

    assert saved.status_code == 303
    assert "beginnt vor „Bestellen“" in page.text
    assert "Beginnt, bevor „Bestellen“ fertig ist" in form.text
    assert f'value="task:{pick_up.id}"' not in form.text
    assert garbage.status_code == 400


def test_member_cannot_write_milestones(
    client: TestClient, settings: Settings, db_session: Session, group: Group, project
) -> None:
    """A plain member gets 403 on the milestone forms and actions."""
    log_in(client, join(db_session, group, "Max").user, settings)
    gate = milestone(db_session, project, "M")

    for url in (f"{ORG}/projects/{project.id}/milestones/new", f"{ORG}/milestones/{gate.id}/edit"):
        assert client.get(url).status_code == 403, url
    for url in (
        f"{ORG}/projects/{project.id}/milestones",
        f"{ORG}/milestones/{gate.id}",
        f"{ORG}/milestones/{gate.id}/reached",
        f"{ORG}/milestones/{gate.id}/delete",
    ):
        assert client.post(url, data={"name": "x"}).status_code == 403, url


def test_milestone_of_another_group_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """An editor of one group gets 404 for the milestone of another."""
    other = make_group(db_session, "andere")
    other.enabled_modules = [*other.enabled_modules, "organisation"]
    db_session.commit()
    foreign = milestone(db_session, make_project(db_session, other, "Fremd"), "Fremd")
    log_in(client, join(db_session, group, "Ella", Role.EDITOR).user, settings)

    assert client.get(f"{ORG}/milestones/{foreign.id}/edit").status_code == 404
    assert client.post(f"{ORG}/milestones/{foreign.id}/delete").status_code == 404
    assert db_session.get(PlanningMilestone, foreign.id) is not None


# --- API ----------------------------------------------------------------------------------------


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


def test_api_milestones(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """Create with depends_on, list with the event day, reach, change and delete."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    festival = make_project(db_session, group, "Fest", event_starts_on=today() + timedelta(days=30))
    layout = make_task(db_session, festival, "Layout", due_on=today() + timedelta(days=9))
    base = f"{API}/projects/{festival.id}/milestones"

    created = client.post(
        base,
        json={
            "name": "Plakate gedruckt",
            "due_on": (today() + timedelta(days=7)).isoformat(),
            "due_time": "10:00",
            "depends_on": [{"kind": "task", "id": str(layout.id)}],
        },
        headers=headers,
    )
    milestone_id = created.json()["id"]
    listed = client.get(base, headers=headers)
    reached = client.patch(
        f"{API}/milestones/{milestone_id}",
        json={"reached_on": today().isoformat()},
        headers=headers,
    )
    cleared = client.patch(
        f"{API}/milestones/{milestone_id}", json={"depends_on": []}, headers=headers
    )
    future = client.patch(
        f"{API}/milestones/{milestone_id}",
        json={"reached_on": (today() + timedelta(days=1)).isoformat()},
        headers=headers,
    )
    no_name = client.patch(f"{API}/milestones/{milestone_id}", json={"name": None}, headers=headers)
    removed = client.delete(f"{API}/milestones/{milestone_id}", headers=headers)

    body = created.json()
    assert created.status_code == 201
    assert body["state"] == "open" and body["fixed"] is False and body["due_time"] == "10:00"
    assert body["depends_on"] == [
        {"kind": "task", "id": str(layout.id), "name": "Layout", "finished": False}
    ]
    assert body["open_task_ids"] == [str(layout.id)]
    assert body["schedule_conflict"] == ["Layout"]
    assert [each["name"] for each in listed.json()] == ["Plakate gedruckt", EVENT_DAY_NAME]
    assert listed.json()[1]["id"] is None and listed.json()[1]["fixed"] is True
    assert reached.json()["state"] == "reached" and reached.json()["reached_on"]
    assert reached.json()["depends_on"][0]["id"] == str(layout.id)
    assert cleared.json()["depends_on"] == []
    assert future.status_code == 422 and no_name.status_code == 422
    assert removed.status_code == 204


def test_api_task_depends_on_and_cycle(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """Tasks carry depends_on and schedule_conflict; a cycle and another project answer 422."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    gate = milestone(db_session, project, "Genehmigung", 10)
    foreign = make_task(db_session, make_project(db_session, group, "Anderes"), "Fremd")

    created = client.post(
        f"{API}/projects/{project.id}/tasks",
        json={
            "title": "Ausschank aufbauen",
            "due_on": (today() + timedelta(days=4)).isoformat(),
            "depends_on": [{"kind": "milestone", "id": str(gate.id)}],
        },
        headers=headers,
    )
    task_id = created.json()["id"]
    listed = client.get(f"{API}/projects/{project.id}/tasks", headers=headers)
    open_all = client.get(f"{API}/tasks", headers=headers)
    cycle = client.patch(
        f"{API}/milestones/{gate.id}",
        json={"depends_on": [{"kind": "task", "id": task_id}]},
        headers=headers,
    )
    across = client.patch(
        f"{API}/tasks/{task_id}",
        json={"depends_on": [{"kind": "task", "id": str(foreign.id)}]},
        headers=headers,
    )
    kept = client.patch(f"{API}/tasks/{task_id}", json={"title": "Aufbau"}, headers=headers)

    assert created.status_code == 201
    assert created.json()["depends_on"][0]["name"] == "Genehmigung"
    assert created.json()["schedule_conflict"] == ["Genehmigung"]
    assert listed.json()[0]["depends_on"][0]["kind"] == "milestone"
    assert open_all.json()["items"][0]["schedule_conflict"] == ["Genehmigung"]
    assert cycle.status_code == 422 and "Kreis" in cycle.json()["detail"]["message"]
    assert across.status_code == 422
    assert kept.json()["depends_on"][0]["id"] == str(gate.id)


def test_api_member_reads_milestones_but_does_not_write(
    db_session: Session, group: Group, project, client: TestClient, idp: FakeIdp
) -> None:
    """A plain member lists milestones and gets 403 on writing."""
    api_member(db_session, group)
    headers = bearer(idp.token())
    gate = milestone(db_session, project, "M")
    base = f"{API}/projects/{project.id}/milestones"

    assert client.get(base, headers=headers).status_code == 200
    denied = client.post(base, json={"name": "X", "due_on": today().isoformat()}, headers=headers)
    assert denied.status_code == 403
    assert client.patch(f"{API}/milestones/{gate.id}", json={}, headers=headers).status_code == 403
    assert client.delete(f"{API}/milestones/{gate.id}", headers=headers).status_code == 403


def test_api_milestone_of_another_group_is_404(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    """A milestone of another group answers 404 to an editor."""
    api_member(db_session, group, Role.EDITOR)
    headers = bearer(idp.token())
    other = make_group(db_session, "andere")
    foreign = milestone(db_session, make_project(db_session, other, "Fremd"), "Fremd")

    assert (
        client.patch(f"{API}/milestones/{foreign.id}", json={}, headers=headers).status_code == 404
    )
    assert client.delete(f"{API}/milestones/{foreign.id}", headers=headers).status_code == 404
