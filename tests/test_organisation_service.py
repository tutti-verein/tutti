# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the rules of the planning service (#442): validation, history, group isolation.

They call ``tutti.modules.organisation.service`` directly against the migrated test database, so
the rules hold for web pages and the API alike. Two tests also check the CHECK constraints and
the change numbers that the migration ``0072_planning`` and the mapper events provide.
"""

import uuid
from datetime import date, time

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_task, make_user
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    Group,
    Membership,
    ObjectEvent,
    PlanningProject,
    PlanningTask,
    ProjectKind,
    ProjectStatus,
    Role,
    TaskStatus,
)
from tutti.modules.organisation.service import (
    PROJECT_KIND,
    TASK_KIND,
    MilestoneValues,
    PackageValues,
    Person,
    PlanningError,
    ProjectValues,
    TaskValues,
    add_dependency,
    create_milestone,
    create_package,
    create_project,
    create_task,
    delete_package,
    delete_project,
    delete_task,
    milestone_in_group,
    package_in_group,
    package_period,
    project_in_group,
    set_task_status,
    task_in_group,
    update_project,
    update_task,
)

DAY = date(2027, 6, 10)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def other_group(db_session: Session) -> Group:
    """Creates a second group ``nachbar`` for tests of isolation.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "nachbar")


@pytest.fixture
def project(db_session: Session, group: Group) -> PlanningProject:
    """Creates a project in ``beispiel``.

    :param db_session: Database session of the test.
    :param group: Group of the project.
    :return: The project.
    """
    return make_project(db_session, group)


def events_of(db: Session, kind: str, object_id: uuid.UUID) -> list[ObjectEvent]:
    """Reads the history of an object in the order it was written.

    :param db: Database session.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :return: Its events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.kind == kind, ObjectEvent.object_id == object_id)
            .order_by(ObjectEvent.seq)
        )
    )


def project_values(project: PlanningProject, **changes) -> ProjectValues:  # noqa: ANN003
    """Builds the values of a project as they are now, with some changes.

    :param project: The project.
    :param changes: Fields to replace.
    :return: Values for ``update_project``.
    """
    values = {
        "name": project.name,
        "kind": project.kind,
        "event_starts_on": project.event_starts_on,
        "status": project.status,
    }
    values.update(changes)
    return ProjectValues(**values)


def task_values(task: PlanningTask, **changes) -> TaskValues:  # noqa: ANN003
    """Builds the values of a task as they are now, with some changes.

    :param task: The task.
    :param changes: Fields to replace.
    :return: Values for ``update_task``.
    """
    values = {
        "title": task.title,
        "assignee": Person(membership_id=task.assignee_membership_id, name=task.assignee_name),
        "starts_on": task.starts_on,
        "start_time": task.start_time,
        "due_on": task.due_on,
        "due_time": task.due_time,
    }
    values.update(changes)
    return TaskValues(**values)


def member_of(db: Session, group: Group, name: str) -> Membership:
    """Adds a new member to a group.

    :param db: Database session.
    :param group: The group.
    :param name: Display name of the member.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), Role.MEMBER)


# --- Projects -------------------------------------------------------------------------------


def test_create_project_records_created_event(db_session: Session, group: Group) -> None:
    """Creating a project writes one event "created" of the kind organisation.project."""
    created = create_project(db_session, group, ProjectValues(name="Sommerfest"))

    events = events_of(db_session, PROJECT_KIND, created.id)
    assert [event.event for event in events] == ["created"]
    assert events[0].group_id == group.id
    assert events[0].data["name"] == "Sommerfest"


def test_update_project_records_status_and_updated_separately(
    db_session: Session, project: PlanningProject
) -> None:
    """A change of status and name writes the events "status" and "updated" separately."""
    group = db_session.get(Group, project.group_id)

    update_project(
        db_session,
        group,
        project,
        project_values(project, name="Herbstfest", status=ProjectStatus.RUNNING),
    )

    events = events_of(db_session, PROJECT_KIND, project.id)
    assert [event.event for event in events] == ["created", "status", "updated"]
    assert set(events[1].data) == {"status"}
    assert set(events[2].data) == {"name"}


def test_project_with_event_day_is_rejected_for_kind_project(
    db_session: Session, group: Group
) -> None:
    """A project without event (kind PROJECT) must not have an event day."""
    with pytest.raises(PlanningError) as caught:
        create_project(
            db_session,
            group,
            ProjectValues(name="Umbau", kind=ProjectKind.PROJECT, event_starts_on=DAY),
        )

    assert caught.value.field == "event_starts_on"


def test_project_ending_before_it_starts_is_rejected(db_session: Session, group: Group) -> None:
    """A planning period that ends before its first day is refused on the field ends_on."""
    with pytest.raises(PlanningError) as caught:
        create_project(
            db_session,
            group,
            ProjectValues(name="Fest", starts_on=date(2027, 6, 10), ends_on=date(2027, 6, 1)),
        )

    assert caught.value.field == "ends_on"


def test_lead_membership_takes_display_name(db_session: Session, group: Group) -> None:
    """A lead given as membership is stored with the display name of the member."""
    lead = member_of(db_session, group, "Erika Muster")

    created = create_project(
        db_session, group, ProjectValues(name="Fest", lead=Person(membership_id=lead.id))
    )

    assert created.lead_membership_id == lead.id
    assert created.lead_name == "Erika Muster"


def test_lead_from_another_group_is_rejected(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A membership of another group cannot be project lead (field lead)."""
    stranger = member_of(db_session, other_group, "Franz Fremd")

    with pytest.raises(PlanningError) as caught:
        create_project(
            db_session, group, ProjectValues(name="Fest", lead=Person(membership_id=stranger.id))
        )

    assert caught.value.field == "lead"


def test_project_in_group_hides_project_of_another_group(
    db_session: Session, project: PlanningProject, other_group: Group
) -> None:
    """Loading a project through another group raises LookupError."""
    with pytest.raises(LookupError):
        project_in_group(db_session, other_group, project.id)


def test_task_in_group_hides_task_of_another_group(
    db_session: Session, project: PlanningProject, other_group: Group
) -> None:
    """Loading a task through another group raises LookupError."""
    task = make_task(db_session, project)

    with pytest.raises(LookupError):
        task_in_group(db_session, other_group, task.id)


def test_package_in_group_hides_package_of_another_group(
    db_session: Session, group: Group, project: PlanningProject, other_group: Group
) -> None:
    """Loading a work package through another group raises LookupError."""
    package = create_package(db_session, group, project, PackageValues(name="Technik"))

    with pytest.raises(LookupError):
        package_in_group(db_session, other_group, package.id)


def test_milestone_in_group_hides_milestone_of_another_group(
    db_session: Session, group: Group, project: PlanningProject, other_group: Group
) -> None:
    """Loading a milestone through another group raises LookupError."""
    milestone = create_milestone(
        db_session, group, project, MilestoneValues(name="Plan", due_on=DAY)
    )

    with pytest.raises(LookupError):
        milestone_in_group(db_session, other_group, milestone.id)


def test_delete_project_removes_tasks_and_their_history(
    db_session: Session, group: Group, project: PlanningProject, settings: Settings
) -> None:
    """Deleting a project removes its tasks and the events of both; one tells of the deletion."""
    task = make_task(db_session, project, assignee_name="Hilde Helfer")
    task_id, project_id = task.id, project.id
    assert events_of(db_session, TASK_KIND, task_id)

    delete_project(db_session, project, file_store(settings))

    assert db_session.get(PlanningProject, project_id) is None
    # Query instead of get(): the session may still hold an object the database cascade removed
    remaining = db_session.scalars(select(PlanningTask).where(PlanningTask.id == task_id))
    assert remaining.first() is None
    left = events_of(db_session, PROJECT_KIND, project_id)
    assert [event.event for event in left] == ["deleted"]
    assert events_of(db_session, TASK_KIND, task_id) == []
    leftovers = db_session.scalars(select(ObjectEvent).where(ObjectEvent.group_id == group.id))
    assert not [event for event in leftovers if "Hilde Helfer" in str(event.data)]


def test_delete_task_records_deleted_event_with_project_id(
    db_session: Session, project: PlanningProject
) -> None:
    """Deleting a task writes the event "deleted" whose data names the project id as text."""
    task = make_task(db_session, project)
    task_id = task.id

    delete_task(db_session, task)

    events = events_of(db_session, TASK_KIND, task_id)
    assert [event.event for event in events] == ["created", "deleted"]
    assert events[1].data["project"] == str(project.id)


def test_delete_project_after_task_removes_history_of_deleted_task(
    db_session: Session, group: Group, project: PlanningProject, settings: Settings
) -> None:
    """A task deleted earlier leaves no event behind once its project goes."""
    task = make_task(db_session, project, assignee_name="Erika Beispiel")
    task_id = task.id
    delete_task(db_session, task)
    assert events_of(db_session, TASK_KIND, task_id)

    delete_project(db_session, project, file_store(settings))

    assert events_of(db_session, TASK_KIND, task_id) == []
    leftovers = db_session.scalars(select(ObjectEvent).where(ObjectEvent.group_id == group.id))
    assert not [event for event in leftovers if "Erika Beispiel" in str(event.data)]


# --- Task times -----------------------------------------------------------------------------


def test_task_accepts_quarter_hour(
    db_session: Session, project: PlanningProject, group: Group
) -> None:
    """A due time of 14:15 on a given day is stored unchanged."""
    task = create_task(
        db_session, group, project, TaskValues(title="Aufbau", due_on=DAY, due_time=time(14, 15))
    )

    assert task.due_time == time(14, 15)


def test_task_rejects_time_off_the_quarter_hour(
    db_session: Session, project: PlanningProject, group: Group
) -> None:
    """A due time of 14:10 is refused on the field due_time."""
    with pytest.raises(PlanningError) as caught:
        create_task(
            db_session,
            group,
            project,
            TaskValues(title="Aufbau", due_on=DAY, due_time=time(14, 10)),
        )

    assert caught.value.field == "due_time"


def test_task_rejects_time_without_day(
    db_session: Session, project: PlanningProject, group: Group
) -> None:
    """A due time without a due day is refused."""
    with pytest.raises(PlanningError) as caught:
        create_task(db_session, group, project, TaskValues(title="Aufbau", due_time=time(14, 0)))

    assert caught.value.field == "due_on"


def test_database_check_rejects_time_off_the_quarter_hour(
    db_session: Session, project: PlanningProject
) -> None:
    """The CHECK of the migration refuses 14:10 even when a row is inserted past the service."""
    row = PlanningTask(
        id=uuid.uuid4(),
        group_id=project.group_id,
        project_id=project.id,
        title="Direkt",
        position=0,
        status=TaskStatus.OPEN,
        due_on=DAY,
        due_time=time(14, 10),
    )

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(row)
        db_session.flush()


def test_task_rejects_due_time_before_start_time_on_same_day(
    db_session: Session, project: PlanningProject, group: Group
) -> None:
    """On one day the due time must not lie before the start time (field due_time)."""
    with pytest.raises(PlanningError) as caught:
        create_task(
            db_session,
            group,
            project,
            TaskValues(
                title="Aufbau",
                starts_on=DAY,
                start_time=time(15, 0),
                due_on=DAY,
                due_time=time(14, 0),
            ),
        )

    assert caught.value.field == "due_time"


def test_task_rejects_package_of_another_project(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A task cannot sit in a work package of another project (field package_id)."""
    other = make_project(db_session, group, "Herbstfest")
    package = create_package(db_session, group, other, PackageValues(name="Technik"))

    with pytest.raises(PlanningError) as caught:
        create_task(db_session, group, project, TaskValues(title="Kabel", package_id=package.id))

    assert caught.value.field == "package_id"


# --- Updating and status of tasks -----------------------------------------------------------


def test_update_task_assignee_writes_assigned(
    db_session: Session, project: PlanningProject
) -> None:
    """A new responsible person writes the event "assigned" and nothing else."""
    group = db_session.get(Group, project.group_id)
    task = make_task(db_session, project, assignee_name="Hilde")

    update_task(db_session, group, task, task_values(task, assignee=Person(name="Klaus")))

    events = events_of(db_session, TASK_KIND, task.id)
    assert [event.event for event in events] == ["created", "assigned"]
    assert events[1].data["assignee_name"] == ["Hilde", "Klaus"]


def test_update_task_same_name_other_member_writes_assigned(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Another member with the same display name is another person, so "assigned" is written."""
    first = member_of(db_session, group, "Klara Gleich")
    second = member_of(db_session, group, "Klara Gleich")
    task = make_task(db_session, project, assignee_membership_id=first.id)

    update_task(
        db_session, group, task, task_values(task, assignee=Person(membership_id=second.id))
    )

    events = events_of(db_session, TASK_KIND, task.id)
    assert [event.event for event in events] == ["created", "assigned"]
    assert events[1].data["assignee_name"] == ["Klara Gleich", "Klara Gleich"]
    assert task.assignee_membership_id == second.id


def test_update_task_due_day_writes_rescheduled(
    db_session: Session, project: PlanningProject
) -> None:
    """A new due day writes the event "rescheduled" and nothing else."""
    group = db_session.get(Group, project.group_id)
    task = make_task(db_session, project, due_on=DAY)

    update_task(db_session, group, task, task_values(task, due_on=date(2027, 6, 12)))

    events = events_of(db_session, TASK_KIND, task.id)
    assert [event.event for event in events] == ["created", "rescheduled"]
    assert set(events[1].data) == {"due_on"}


def test_update_task_title_writes_updated(db_session: Session, project: PlanningProject) -> None:
    """A new title writes the event "updated" and nothing else."""
    group = db_session.get(Group, project.group_id)
    task = make_task(db_session, project)

    update_task(db_session, group, task, task_values(task, title="Bier bestellen"))

    events = events_of(db_session, TASK_KIND, task.id)
    assert [event.event for event in events] == ["created", "updated"]
    assert set(events[1].data) == {"title"}


def test_task_done_sets_completion_and_reopening_clears_it(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Done stores when and by whom, reopening forgets both, each change writes "status"."""
    user = make_user(db_session, "Erika Muster")
    task = make_task(db_session, project)

    set_task_status(db_session, task, TaskStatus.DONE, user)
    assert task.completed_at is not None
    assert task.completed_by_id == user.id

    set_task_status(db_session, task, TaskStatus.OPEN, user)
    assert task.completed_at is None
    assert task.completed_by_id is None
    names = [event.event for event in events_of(db_session, TASK_KIND, task.id)]
    assert names == ["created", "status", "status"]


# --- Packages and milestones ----------------------------------------------------------------


def test_delete_package_keeps_its_tasks(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Deleting a work package leaves its tasks in the project without a package."""
    package = create_package(db_session, group, project, PackageValues(name="Technik"))
    task = create_task(db_session, group, project, TaskValues(title="Kabel", package_id=package.id))

    delete_package(db_session, package)

    db_session.refresh(task)
    assert task.package_id is None
    assert db_session.get(PlanningTask, task.id) is not None


def test_package_period_is_computed_from_tasks_and_milestones(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Without hand-set days the period spans the days of tasks and milestones."""
    package = create_package(db_session, group, project, PackageValues(name="Technik"))
    create_task(
        db_session,
        group,
        project,
        TaskValues(title="Kabel", package_id=package.id, starts_on=date(2027, 6, 2), due_on=DAY),
    )
    create_milestone(
        db_session,
        group,
        project,
        MilestoneValues(name="Abnahme", due_on=date(2027, 6, 20), package_id=package.id),
    )

    assert package_period(db_session, package) == (date(2027, 6, 2), date(2027, 6, 20))


def test_package_period_prefers_manual_value(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A start or end set by hand wins over the days of the tasks."""
    package = create_package(
        db_session,
        group,
        project,
        PackageValues(name="Technik", starts_on=date(2027, 5, 1), ends_on=date(2027, 7, 1)),
    )
    create_task(
        db_session, group, project, TaskValues(title="Kabel", package_id=package.id, due_on=DAY)
    )

    assert package_period(db_session, package) == (date(2027, 5, 1), date(2027, 7, 1))


def test_milestone_without_day_is_rejected(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A milestone needs a day (field due_on)."""
    with pytest.raises(PlanningError) as caught:
        create_milestone(db_session, group, project, MilestoneValues(name="Plan", due_on=None))

    assert caught.value.field == "due_on"


# --- Dependencies ---------------------------------------------------------------------------


def test_dependency_across_projects_is_rejected(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A task cannot wait for a task of another project."""
    other = make_project(db_session, group, "Herbstfest")
    task = make_task(db_session, project, "A")
    foreign = make_task(db_session, other, "B")

    with pytest.raises(PlanningError):
        add_dependency(db_session, task, predecessor_task=foreign)


def test_dependency_cycle_is_rejected(db_session: Session, project: PlanningProject) -> None:
    """A waits for B, so B must not wait for A."""
    first = make_task(db_session, project, "A")
    second = make_task(db_session, project, "B")
    add_dependency(db_session, first, predecessor_task=second)

    with pytest.raises(PlanningError):
        add_dependency(db_session, second, predecessor_task=first)


def test_same_dependency_twice_returns_existing(
    db_session: Session, project: PlanningProject
) -> None:
    """Adding the same dependency again returns the first one instead of a duplicate."""
    first = make_task(db_session, project, "A")
    second = make_task(db_session, project, "B")

    once = add_dependency(db_session, first, predecessor_task=second)
    twice = add_dependency(db_session, first, predecessor_task=second)

    assert twice.id == once.id


def test_dependency_on_milestone_works(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A task can wait for a milestone of the same project."""
    task = make_task(db_session, project, "A")
    milestone = create_milestone(
        db_session, group, project, MilestoneValues(name="Plan", due_on=DAY)
    )

    dependency = add_dependency(db_session, task, predecessor_milestone=milestone)

    assert dependency.predecessor_milestone_id == milestone.id
    assert dependency.predecessor_task_id is None


# --- Change numbers -------------------------------------------------------------------------


def test_creating_task_numbers_it_and_raises_group_counter(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """A new task gets a change_seq above 0 and the group counter rises."""
    db_session.refresh(group)
    before = group.change_seq

    task = create_task(db_session, group, project, TaskValues(title="Kabel"))
    db_session.refresh(task)
    db_session.refresh(group)

    assert task.change_seq > 0
    assert group.change_seq > before


def test_updating_task_raises_its_change_seq(
    db_session: Session, group: Group, project: PlanningProject
) -> None:
    """Changing a task gives it a new, higher change_seq and raises the group counter again."""
    task = create_task(db_session, group, project, TaskValues(title="Kabel"))
    db_session.refresh(task)
    db_session.refresh(group)
    seq, counter = task.change_seq, group.change_seq

    update_task(db_session, group, task, task_values(task, title="Strom"))
    db_session.refresh(task)
    db_session.refresh(group)

    assert task.change_seq > seq
    assert group.change_seq > counter
