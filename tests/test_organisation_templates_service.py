# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for templates, copies and shifts of projects (#448) at the level of the services.

They build a festival with packages, tasks, milestones, a dependency and a checklist, save it as a
template, make a new project from it, copy it onto a new day and shift it, and read and write the
JSON document of export and import, against the migrated test database.
"""

import json
import uuid
from dataclasses import replace
from datetime import date, time, timedelta

import pytest
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_user
from tests.helpers import count_queries
from tutti.date_limits import any_day, last_day
from tutti.models import (
    Group,
    Membership,
    ObjectEvent,
    PlanningChecklistItem,
    PlanningContactLink,
    PlanningMilestone,
    PlanningProject,
    PlanningReservation,
    PlanningShiftDay,
    PlanningTask,
    PlanningTemplateTask,
    ProjectKind,
    ProjectStatus,
    Role,
    TaskStatus,
)
from tutti.modules.organisation.blueprint import (
    Assignment,
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
    check_blueprint,
    describe_offset,
    read_project,
    read_template,
    write_project,
)
from tutti.modules.organisation.blueprint_doc import MAX_FILE_BYTES, read_file, write_file
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
    set_item_checked,
)
from tutti.modules.organisation.contacts import ContactValues, create_contact, link_contact
from tutti.modules.organisation.plan_templates import (
    copy_project,
    create_template,
    delete_template,
    edit_template,
    last_project_of,
    people_of,
    plan_preview,
    previous_project,
    project_from_template,
    save_as_template,
    shift_project,
    shift_project_to,
    suggest_lead,
    suggest_people,
    template_in_group,
    template_rows,
)
from tutti.modules.organisation.service import (
    PROJECT_KIND,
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
    set_project_status,
    set_task_status,
)

DAY = date(2026, 7, 4)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def member(db_session: Session, group: Group) -> Membership:
    """Adds the member Kassierin Klara.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: Her membership.
    """
    return add_member(db_session, group, make_user(db_session, "Klara"), Role.MEMBER)


def festival(db: Session, group: Group, member: Membership) -> PlanningProject:
    """Builds last year's festival: a package, two tasks with a dependency, a milestone, a list.

    :param db: Database session.
    :param group: The group.
    :param member: Responsible member.
    :return: The finished project.
    """
    project = create_project(
        db,
        group,
        ProjectValues(
            name="Sommerfest 2026",
            starts_on=DAY - timedelta(days=90),
            ends_on=DAY + timedelta(days=14),
            event_starts_on=DAY,
            event_ends_on=DAY + timedelta(days=1),
            status=ProjectStatus.PLANNING,
            lead=Person(membership_id=member.id),
        ),
    )
    drinks = create_package(
        db, group, project, PackageValues(name="Getränke", assignee=Person(name="Erika"))
    )
    permit = create_task(
        db,
        group,
        project,
        TaskValues(
            title="Ausschank anmelden",
            assignee=Person(membership_id=member.id),
            starts_on=DAY - timedelta(days=70),
            due_on=DAY - timedelta(days=42),
        ),
    )
    order = create_task(
        db,
        group,
        project,
        TaskValues(
            title="Getränke bestellen",
            package_id=drinks.id,
            assignee=Person(name="Erika"),
            due_on=DAY - timedelta(days=7),
            due_time=time(18, 0),
        ),
    )
    add_dependency(db, order, predecessor_task=permit)
    set_task_status(db, permit, TaskStatus.DONE, None)
    create_milestone(
        db, group, project, MilestoneValues(name="Plakate hängen", due_on=DAY - timedelta(days=14))
    )
    checklist = create_checklist(
        db,
        group,
        project,
        ChecklistValues(name="Ablauf Samstag"),
        [
            ItemValues(title="Kasse zählen", assignee=Person(membership_id=member.id)),
            ItemValues(title="Anstich", at_time=time(15, 0)),
        ],
    )
    set_item_checked(db, db.scalars(select(PlanningChecklistItem)).first(), True, None)
    del checklist
    set_project_status(db, project, ProjectStatus.DONE, DAY + timedelta(days=10))
    db.flush()
    return project


def test_save_as_template_keeps_relative_days_and_functions(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Days become offsets to the event day; people become functions, ticks and statuses go."""
    project = festival(db_session, group, member)
    template = save_as_template(
        db_session,
        group,
        project,
        "Sommerfest",
        {f"m:{member.id}": "Kassier", "n:Erika": "Getränkewart"},
        lead_role="Vorsitz",
        write_back=True,
    )

    plan = read_template(db_session, template)
    assert plan.event_days == 2
    assert (plan.starts, plan.ends) == (-90, 14)
    assert plan.lead_role == "Vorsitz"
    permit = next(each for each in plan.tasks if each.title == "Ausschank anmelden")
    order = next(each for each in plan.tasks if each.title == "Getränke bestellen")
    assert (permit.starts, permit.due, permit.role) == (-70, -42, "Kassier")
    assert (order.due, order.due_time, order.role) == (-7, time(18, 0), "Getränkewart")
    assert order.depends_on == [permit.key]
    assert plan.packages[0].role == "Getränkewart"
    assert plan.milestones[0].due == -14
    assert [(item.title, item.role) for item in plan.checklists[0].items] == [
        ("Kasse zählen", "Kassier"),
        ("Anstich", None),
    ]
    assert template.source_project_id == project.id
    # The functions are written back, so the next project finds the people again
    assert project.lead_role == "Vorsitz"
    assert (
        db_session.get(
            PlanningTask, project_task_id(db_session, project, "Ausschank anmelden")
        ).assignee_role
        == "Kassier"
    )


def project_task_id(db: Session, project: PlanningProject, title: str) -> object:
    """Finds a task of a project by title.

    :param db: Database session.
    :param project: The project.
    :param title: Title of the task.
    :return: Its id.
    """
    return db.scalar(
        select(PlanningTask.id).where(
            PlanningTask.project_id == project.id, PlanningTask.title == title
        )
    )


def test_project_from_template_computes_days_and_suggests_people(
    db_session: Session, group: Group, member: Membership
) -> None:
    """A new project gets every day from the anchor day and the people of the previous project."""
    old = festival(db_session, group, member)
    template = save_as_template(
        db_session,
        group,
        old,
        "Sommerfest",
        {f"m:{member.id}": "Kassier"},
        lead_role="Vorsitz",
        write_back=True,
    )
    assert last_project_of(db_session, template) == old
    plan = read_template(db_session, template)
    suggested = suggest_people(db_session, old, plan.roles())
    assert suggested["Kassier"] == Person(membership_id=member.id, name=None)
    assert suggest_lead(old) == Person(membership_id=member.id)
    anchor = date(2027, 7, 3)
    preview = plan_preview(plan, anchor)
    assert preview.event_ends_on == anchor + timedelta(days=1)
    assert any(
        row.name == "Ausschank anmelden" and row.due_on == anchor - timedelta(days=42)
        for row in preview.rows
    )

    project = project_from_template(
        db_session,
        group,
        template,
        "Sommerfest 2027",
        anchor,
        Assignment(people=suggested, lead=suggest_lead(old)),
    )

    assert project.event_starts_on == anchor
    assert project.event_ends_on == anchor + timedelta(days=1)
    assert project.starts_on == anchor - timedelta(days=90)
    assert project.status == ProjectStatus.PLANNING
    assert project.origin_template_id == template.id
    assert project.origin_project_id == old.id
    assert previous_project(db_session, project) == old
    tasks = {
        task.title: task
        for task in db_session.scalars(
            select(PlanningTask).where(PlanningTask.project_id == project.id)
        )
    }
    permit = tasks["Ausschank anmelden"]
    assert permit.status == TaskStatus.OPEN
    assert permit.due_on == anchor - timedelta(days=42)
    assert permit.assignee_membership_id == member.id
    assert permit.assignee_role == "Kassier"
    # Erika had no function, so the template has nobody there
    assert tasks["Getränke bestellen"].assignee_name is None
    assert tasks["Getränke bestellen"].due_time == time(18, 0)
    milestone = db_session.scalars(
        select(PlanningMilestone).where(PlanningMilestone.project_id == project.id)
    ).one()
    assert milestone.due_on == anchor - timedelta(days=14)
    items = db_session.scalars(
        select(PlanningChecklistItem).where(PlanningChecklistItem.checked_at.is_not(None))
    ).all()
    assert len(items) == 1  # only last year's tick
    rows = template_rows(db_session, group)
    assert rows[0].tasks == 2 and rows[0].projects == 1


def test_copy_project_keeps_people_and_contacts(
    db_session: Session, group: Group, member: Membership
) -> None:
    """ "Nächstes Mal planen" copies onto a new day with people and contact links."""
    old = festival(db_session, group, member)
    contact = create_contact(db_session, group, ContactValues(name="Getränke Muster"))
    link_contact(db_session, group, old, contact.id, "Liefert Getränke")
    anchor = DAY + timedelta(days=364)

    copy = copy_project(db_session, group, old, "Sommerfest 2027", anchor)

    assert copy.origin_project_id == old.id
    assert copy.event_starts_on == anchor
    assert copy.lead_membership_id == member.id
    order = db_session.scalars(
        select(PlanningTask).where(
            PlanningTask.project_id == copy.id, PlanningTask.title == "Getränke bestellen"
        )
    ).one()
    assert order.assignee_name == "Erika"
    assert order.due_on == anchor - timedelta(days=7)
    links = db_session.scalars(
        select(PlanningContactLink).where(PlanningContactLink.project_id == copy.id)
    ).all()
    assert [link.role for link in links] == ["Liefert Getränke"]

    empty = copy_project(db_session, group, old, "Ohne Leute", anchor, keep_people=False)
    assert empty.lead_membership_id is None
    assert all(
        task.assignee_name is None
        for task in db_session.scalars(
            select(PlanningTask).where(PlanningTask.project_id == empty.id)
        )
    )


def chain_plan(size: int) -> Blueprint:
    """Builds the plan of a festival whose tasks each wait for the two before.

    :param size: Number of packages, tasks, milestones and items.
    :return: The plan.
    """
    keys = [str(n) for n in range(size)]
    return Blueprint(
        name="Fest",
        event_days=1,
        packages=[PackagePlan(key=f"p{key}", name=f"Paket {key}", role="Technik") for key in keys],
        tasks=[
            TaskPlan(
                key=f"t{n}",
                title=f"Aufgabe {n}",
                package=f"p{n}",
                role="Aufbau" if n % 2 else None,
                due=n,
                depends_on=[f"t{m}" for m in (n - 1, n - 2) if m >= 0],
            )
            for n in range(size)
        ],
        milestones=[
            MilestonePlan(key=f"m{n}", name=f"Stein {n}", due=n, depends_on=[f"t{n}"])
            for n in range(size)
        ],
        checklists=[
            ChecklistPlan(
                key="c",
                name="Ablauf",
                items=[
                    ItemPlan(title="Runde", at_time=time(20 - n % 5), role=f"R{n}")
                    for n in range(size)
                ],
            )
        ],
    )


def test_a_big_project_is_written_at_once(
    db_session: Session, db_connection: Connection, group: Group
) -> None:
    """A long plan takes as many queries as a short one and arrives in its order (#1055)."""
    counts = []
    for size in (3, 40):
        plan = check_blueprint(chain_plan(size))
        with count_queries(db_connection) as seen:
            project = write_project(db_session, group, plan, f"Fest {size}", DAY, Assignment())
        counts.append(len(seen))

    assert counts[0] == counts[1]
    again = read_project(db_session, project)
    names = {entry.key: entry.title for entry in again.tasks}
    assert [names[key] for key in again.tasks[7].depends_on] == ["Aufgabe 6", "Aufgabe 5"]
    assert [entry.title for entry in again.tasks] == [f"Aufgabe {n}" for n in range(40)]
    assert [entry.role for entry in again.tasks[:3]] == [None, "Aufbau", None]
    assert [entry.role for entry in again.packages] == ["Technik"] * 40
    assert [names[entry.depends_on[0]] for entry in again.milestones][:2] == [
        "Aufgabe 0",
        "Aufgabe 1",
    ]
    # Items of one title keep the function that belongs to their time
    items = again.checklists[0].items
    assert [item.at_time for item in items] == sorted(item.at_time for item in items)
    assert [item.role for item in items if item.at_time == time(20)][:3] == ["R0", "R5", "R10"]
    numbers = list(
        db_session.scalars(
            select(PlanningTask.change_seq).where(PlanningTask.project_id == project.id)
        )
    )
    assert len(set(numbers)) == 40 and min(numbers) > 0


def test_a_copy_reads_its_members_at_once(
    db_session: Session, db_connection: Connection, group: Group
) -> None:
    """A copy that keeps everyone takes as many queries for thirty members as for two (#1055)."""
    counts = []
    for size in (2, 30):
        people = [
            Person(
                membership_id=add_member(
                    db_session, group, make_user(db_session, f"Mitglied {size}-{n}"), Role.MEMBER
                ).id
            )
            for n in range(size)
        ]
        plan = check_blueprint(
            Blueprint(
                name="Fest",
                event_days=1,
                packages=[
                    PackagePlan(key=f"p{n}", name=f"Paket {n}", person=person)
                    for n, person in enumerate(people)
                ],
                tasks=[
                    TaskPlan(key=f"t{n}", title=f"Aufgabe {n}", person=person)
                    for n, person in enumerate(people)
                ],
                checklists=[
                    ChecklistPlan(
                        key="c",
                        name="Liste",
                        items=[
                            ItemPlan(title=f"Punkt {n}", person=p) for n, p in enumerate(people)
                        ],
                    )
                ],
            )
        )
        # As in a new request, where no member is loaded yet
        db_session.expire_all()
        with count_queries(db_connection) as seen:
            project = write_project(
                db_session, group, plan, f"Fest {size}", DAY, Assignment(keep_people=True)
            )
        counts.append(len(seen))
        found = read_project(db_session, project)
        for entries in (found.packages, found.tasks, found.checklists[0].items):
            assert [entry.person.membership_id for entry in entries] == [
                person.membership_id for person in people
            ]

    assert counts[0] == counts[1]


def test_copy_needs_an_anchor_day(db_session: Session, group: Group, member: Membership) -> None:
    """Without a new day nothing is copied."""
    old = festival(db_session, group, member)

    with pytest.raises(PlanningError) as error:
        copy_project(db_session, group, old, "Kopie", None)

    assert error.value.field == "anchor"


def test_shift_project_moves_every_day(
    db_session: Session, group: Group, member: Membership
) -> None:
    """All planned days move, the history records the event "shifted"."""
    project = festival(db_session, group, member)
    closed_on = project.closed_on

    shift_project(db_session, project, 7)

    assert project.event_starts_on == DAY + timedelta(days=7)
    assert project.starts_on == DAY - timedelta(days=83)
    assert project.closed_on == closed_on
    task = db_session.get(PlanningTask, project_task_id(db_session, project, "Ausschank anmelden"))
    assert task.due_on == DAY - timedelta(days=35)
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == PROJECT_KIND,
            ObjectEvent.object_id == project.id,
            ObjectEvent.event == "shifted",
        )
    ).one()
    assert event.data["days"] == 7
    with pytest.raises(PlanningError):
        shift_project(db_session, project, 0)


def test_a_project_without_a_day_cannot_move_to_one(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Somebody took the day away meanwhile: the message fits page and API, no field name in it."""
    project = festival(db_session, group, member)
    project.event_starts_on = project.event_ends_on = None
    project.starts_on = project.ends_on = None
    project.kind = ProjectKind.PROJECT
    db_session.flush()

    with pytest.raises(PlanningError, match="keinen Tag") as refused:
        shift_project_to(db_session, project, DAY)

    assert refused.value.field == "anchor"
    assert "days" not in str(refused.value)


@pytest.mark.parametrize("what", ["task", "milestone", "reservation", "shift day"])
def test_a_mistyped_year_is_told_when_moving(
    db_session: Session, group: Group, member: Membership, what: str
) -> None:
    """An entry stored in the year 9999 cannot move any further: a message, no crash (#1057)."""
    project = festival(db_session, group, member)
    last = date(9999, 12, 31)
    if what == "task":
        with any_day():
            create_task(db_session, group, project, TaskValues(title="Zelt", due_on=last))
    elif what == "milestone":
        with any_day():
            create_milestone(db_session, group, project, MilestoneValues(name="Zelt", due_on=last))
    elif what == "reservation":
        db_session.add(
            PlanningReservation(
                group_id=group.id,
                project_id=project.id,
                kind="item",
                object_id=uuid.uuid4(),
                starts_on=last,
                ends_on=last,
            )
        )
    else:
        db_session.add(PlanningShiftDay(group_id=group.id, project_id=project.id, day=last))
    db_session.flush()

    with pytest.raises(PlanningError, match="31.12.9999"):
        shift_project(db_session, project, 7)


@pytest.mark.parametrize("what", ["task", "milestone", "package", "shift day", "end"])
def test_a_copy_names_the_entry_with_the_mistyped_year(
    db_session: Session, group: Group, member: Membership, what: str
) -> None:
    """The message names the entry to look at, not only the new day (#1057)."""
    project = festival(db_session, group, member)
    last = date(9999, 12, 31)
    name = "Zelt"
    if what == "task":
        with any_day():
            create_task(db_session, group, project, TaskValues(title=name, due_on=last))
    elif what == "milestone":
        with any_day():
            create_milestone(db_session, group, project, MilestoneValues(name=name, due_on=last))
    elif what == "package":
        with any_day():
            create_package(
                db_session, group, project, PackageValues(name=name, starts_on=last, ends_on=last)
            )
    elif what == "shift day":
        db_session.add(
            PlanningShiftDay(group_id=group.id, project_id=project.id, day=last, title=name)
        )
    else:
        name = "Ende der Planung"
        project.ends_on = last
    db_session.flush()

    with pytest.raises(PlanningError, match=f"„{name}“ liegt vom 05.07.2027 aus") as copied:
        copy_project(db_session, group, project, "Sommerfest", date(2027, 7, 5))

    assert copied.value.field == "anchor"


def test_moving_by_days_keeps_every_day_in_its_limits(
    db_session: Session, group: Group, member: Membership
) -> None:
    """A fine day must not leave what a date field takes, wherever it stands (#1183)."""
    project = festival(db_session, group, member)
    create_task(
        db_session, group, project, TaskValues(title="Nachweis", due_on=last_day() - timedelta(5))
    )

    with pytest.raises(PlanningError, match="Bitte prüfe das Jahr") as by_days:
        shift_project(db_session, project, 7)
    db_session.refresh(project)
    with pytest.raises(PlanningError, match="Bitte prüfe das Jahr") as to_day:
        shift_project_to(db_session, project, project.event_starts_on + timedelta(days=7))

    assert (by_days.value.field, to_day.value.field) == ("days", "anchor")


def test_an_old_slip_moves_along_and_is_copied(
    db_session: Session, group: Group, member: Membership
) -> None:
    """A typing error from before the rule holds up neither the move nor the copy (#1183)."""
    project = festival(db_session, group, member)
    with any_day():
        task = create_task(
            db_session, group, project, TaskValues(title="Zelt", due_on=date(26, 7, 1))
        )

    shift_project(db_session, project, 7)
    assert (project.event_starts_on, task.due_on) == (DAY + timedelta(days=7), date(26, 7, 8))

    copy = copy_project(db_session, group, project, "Sommerfest", DAY + timedelta(days=371))
    copied = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == copy.id, PlanningTask.title == "Zelt")
    ).one()
    assert copied.due_on == date(26, 7, 8) + timedelta(days=364)


def test_a_copy_keeps_its_days_in_their_limits(
    db_session: Session, group: Group, member: Membership
) -> None:
    """A good new day whose entries lie after the last possible one is refused (#1183)."""
    project = festival(db_session, group, member)

    with pytest.raises(PlanningError, match="Bitte prüfe das Jahr") as refused:
        copy_project(db_session, group, project, "Sommerfest", last_day())

    assert refused.value.field == "anchor"


def test_a_slip_in_the_old_anchor_does_not_move_fine_days(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Counted from 0026 fine days of 2026 would land in 4027; a lone wrong day is fine (#1183)."""
    project = festival(db_session, group, member)
    slip = DAY.replace(year=26)
    project.event_starts_on = project.event_ends_on = slip
    db_session.flush()

    with pytest.raises(PlanningError, match="im bisherigen Projekt") as refused:
        copy_project(db_session, group, project, "Sommerfest", DAY + timedelta(days=364))
    assert refused.value.field == "anchor"

    lone = make_project(db_session, group, "Ausflug", event_starts_on=DAY)
    lone.event_starts_on = slip
    db_session.flush()
    copy = copy_project(db_session, group, lone, "Ausflug", DAY + timedelta(days=364))
    assert copy.event_starts_on == DAY + timedelta(days=364)


@pytest.mark.parametrize("what", ["task", "shift day"])
def test_a_fine_day_far_from_the_anchor_stays_in_its_limits(
    db_session: Session, group: Group, member: Membership, what: str
) -> None:
    """The distance alone does not make an old slip of an entry (#1183)."""
    project = festival(db_session, group, member)
    far = last_day() - timedelta(days=5)
    if what == "task":
        create_task(db_session, group, project, TaskValues(title="Vertrag", due_on=far))
    else:
        db_session.add(PlanningShiftDay(group_id=group.id, project_id=project.id, day=far))
        db_session.flush()

    with pytest.raises(PlanningError, match="im bisherigen Projekt") as refused:
        copy_project(db_session, group, project, "Sommerfest", DAY + timedelta(days=364))

    assert refused.value.field == "anchor"


def test_an_old_slip_of_the_shift_plan_is_copied(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Parts with days of their own follow the same rule as tasks (#1183)."""
    project = festival(db_session, group, member)
    slip = DAY.replace(year=26)
    db_session.add(PlanningShiftDay(group_id=group.id, project_id=project.id, day=slip))
    db_session.flush()

    copy = copy_project(db_session, group, project, "Sommerfest", DAY + timedelta(days=364))

    copied = db_session.scalars(
        select(PlanningShiftDay.day).where(PlanningShiftDay.project_id == copy.id)
    ).all()
    assert copied == [slip + timedelta(days=364)]


def test_an_anchor_in_the_last_year_is_told(
    db_session: Session, group: Group, member: Membership
) -> None:
    """A copy or preview whose entries lie after the last day there is gets a message (#1057)."""
    project = festival(db_session, group, member)

    with pytest.raises(PlanningError) as copied:
        copy_project(db_session, group, project, "Sommerfest", date(9999, 12, 31))
    with pytest.raises(PlanningError):
        plan_preview(read_project(db_session, project), date(9999, 12, 31))

    assert copied.value.field == "anchor"


def test_a_project_without_anchor_cannot_become_a_template(
    db_session: Session, group: Group
) -> None:
    """Days need a day to count from."""
    project = create_project(
        db_session, group, ProjectValues(name="Ohne Tag", kind=ProjectKind.PROJECT)
    )
    create_task(db_session, group, project, TaskValues(title="Irgendwann", due_on=DAY))

    with pytest.raises(PlanningError):
        save_as_template(db_session, group, project, "Vorlage", {})


def test_edit_template_keeps_ids_and_checks_cycles(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Editing one task keeps the ids of the rows; a circle is refused."""
    template = save_as_template(db_session, group, festival(db_session, group, member), "Fest", {})
    ids = set(
        db_session.scalars(
            select(PlanningTemplateTask.id).where(PlanningTemplateTask.template_id == template.id)
        )
    )

    def rename(plan: Blueprint) -> Blueprint:
        """Renames the first task.

        :param plan: The blueprint.
        :return: The changed blueprint.
        """
        plan.tasks[0].title = "Neuer Titel"
        return plan

    edit_template(db_session, template, rename)
    assert (
        set(
            db_session.scalars(
                select(PlanningTemplateTask.id).where(
                    PlanningTemplateTask.template_id == template.id
                )
            )
        )
        == ids
    )

    def circle(plan: Blueprint) -> Blueprint:
        """Lets the first task wait for the second, which already waits for it.

        :param plan: The blueprint.
        :return: The changed blueprint.
        """
        first, second = plan.tasks
        first.depends_on = [second.key]
        return plan

    with pytest.raises(PlanningError):
        edit_template(db_session, template, circle)


def test_document_round_trip_and_checks(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Export and import give the same template in another group; broken files are refused."""
    template = save_as_template(
        db_session,
        group,
        festival(db_session, group, member),
        "Fest",
        {f"m:{member.id}": "Kassier"},
    )
    data = write_file(read_template(db_session, template))
    assert b"Klara" not in data  # people never leave as names
    other = make_group(db_session, "musterhausen")

    copy = create_template(db_session, other, read_file(data))

    plan = read_template(db_session, copy)
    assert [each.title for each in plan.tasks] == ["Ausschank anmelden", "Getränke bestellen"]
    assert plan.tasks[1].depends_on == [plan.tasks[0].key]
    with pytest.raises(LookupError):
        template_in_group(db_session, group, copy.id)

    document = json.loads(data)
    document["tasks"][0]["due_offset"] = -100
    document["tasks"][0]["starts_offset"] = -70
    with pytest.raises(PlanningError, match="Aufgabe 1"):
        read_file(json.dumps(document).encode())
    document["tasks"][0]["due_offset"] = -42
    document["tasks"][0]["due_time"] = "18:10"
    with pytest.raises(PlanningError, match="15 Minuten"):
        read_file(json.dumps(document).encode())
    document["tasks"][0]["due_time"] = "spät"
    with pytest.raises(PlanningError, match="Vorlagenformat"):
        read_file(json.dumps(document).encode())
    with pytest.raises(PlanningError, match="keine Vorlage"):
        read_file(b'{"format": "etwas"}')
    with pytest.raises(PlanningError, match="JSON"):
        read_file(b"\xff")


def test_check_blueprint_refuses_unknown_keys() -> None:
    """A dependency on a key that does not exist is refused with its path."""
    plan = Blueprint(name="Fest", tasks=[TaskPlan(key="t1", title="A", depends_on=["t9"])])

    with pytest.raises(PlanningError) as error:
        check_blueprint(plan)

    assert error.value.field == "tasks.0.depends_on"


def test_people_of_lists_persons_once(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Every responsible person appears once, members with their key."""
    plan = read_project(db_session, festival(db_session, group, member))

    keys = [key for key, _, _ in people_of(plan)]

    assert keys == ["n:Erika", f"m:{member.id}"]


def test_describe_offset() -> None:
    """Offsets read as German text."""
    assert describe_offset(-42) == "42 Tage vorher"
    assert describe_offset(1) == "1 Tag danach"
    assert describe_offset(0) == "am Veranstaltungstag"
    assert describe_offset(None) == ""


def test_delete_template_keeps_projects(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Projects made from a template stay when it goes and forget their origin."""
    old = festival(db_session, group, member)
    template = save_as_template(db_session, group, old, "Fest", {})
    project = project_from_template(db_session, group, template, "Neu", DAY, Assignment())

    delete_template(db_session, template)
    db_session.expire_all()

    assert db_session.get(PlanningProject, project.id).origin_template_id is None


def test_save_as_template_leaves_the_project_alone_without_write_back(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Without ``write_back`` (no ``organisation.schreiben``) the project keeps its functions."""
    project = festival(db_session, group, member)
    template = save_as_template(
        db_session, group, project, "Sommerfest", {f"m:{member.id}": "Kassier"}, lead_role="Vorsitz"
    )

    assert read_template(db_session, template).tasks[0].role == "Kassier"
    assert project.lead_role is None
    roles = db_session.scalars(
        select(PlanningTask.assignee_role).where(PlanningTask.project_id == project.id)
    ).all()
    assert set(roles) == {None}


def test_a_long_chain_of_dependencies_is_checked_quickly() -> None:
    """The circle check visits every edge once: a chain of 1000 tasks takes far below a second."""
    import time as clock

    chain = [
        TaskPlan(
            key=f"t{index}", title=f"Schritt {index}", depends_on=[f"t{index - 1}"] if index else []
        )
        for index in range(1000)
    ]
    started = clock.process_time()
    check_blueprint(Blueprint(name="Kette", tasks=chain))
    assert clock.process_time() - started < 1.0
    chain[0] = replace(chain[0], depends_on=["t999"])
    with pytest.raises(PlanningError, match="im Kreis"):
        check_blueprint(Blueprint(name="Kreis", tasks=chain))


def test_too_many_entries_altogether_are_refused() -> None:
    """Every list may stay below its own limit, the template as a whole still has one."""
    lists = [
        ChecklistPlan(key=f"c{index}", name=f"Liste {index}", items=[ItemPlan(title="Punkt")] * 300)
        for index in range(7)
    ]
    with pytest.raises(PlanningError, match="höchstens 2000 Einträge"):
        check_blueprint(Blueprint(name="Zu viel", checklists=lists))


def test_a_file_too_big_is_refused() -> None:
    """The import reads no file beyond its limit."""
    with pytest.raises(PlanningError, match="zu groß"):
        read_file(b" " * (MAX_FILE_BYTES + 1))


def test_a_project_template_keeps_its_first_day_as_anchor() -> None:
    """A project without an event counts from its first day; another first day is refused."""
    with pytest.raises(PlanningError, match="leer oder 0") as error:
        check_blueprint(
            Blueprint(name="Kleidung", kind=ProjectKind.PROJECT, event_days=None, starts=-5)
        )
    assert error.value.field == "starts"
    check_blueprint(Blueprint(name="Kleidung", kind=ProjectKind.PROJECT, event_days=None, starts=0))


def test_an_event_without_event_day_is_not_saved_as_template(
    db_session: Session, group: Group
) -> None:
    """Days of an event that only has a first day of planning would wander; it asks for the day."""
    project = create_project(
        db_session, group, ProjectValues(name="Ständchen", kind=ProjectKind.EVENT, starts_on=DAY)
    )
    with pytest.raises(PlanningError, match="keinen Veranstaltungstag"):
        save_as_template(db_session, group, project, "Ständchen", {})
