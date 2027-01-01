# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the organisation offers the minutes and what the committee tells a project (#772).

A project is named by kind and id only (``PROJECT_KIND``), as ``planning_references`` do. The
organisation answers three questions through ``ProjectLinkProvider``: which projects can be linked
(``search``), what a stored link is called today (``describe``) and what the project looks like
now (``stand``). The ``ProjectStand`` holds checklists, tasks, milestones and notes and nothing
that belongs to a third person: no helpers, no shift plan, no contacts, no names of people in
charge. It is built to be stored as JSON in the minutes (``to_json``, ``from_json``), so a closed
meeting keeps the state it took over whatever happens to the project later. The committee answers
"where was this project discussed" through ``ProjectDiscussionSource`` and "which letters went out
for it" through ``ProjectLetterSource`` (#1433), the bookkeeping says whether a project has a cost
center through ``ProjectCosts`` (#693). This file imports nothing
of the modules, so the module registry can use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.models import PlanningProject

# Kind of a project of the organisation, as links of other modules store it
PROJECT_KIND = "organisation.project"
# Parts of a state the minutes can take over, in the order they are written
PART_CHECKLISTS = "checklists"
PART_TASKS = "tasks"
PART_MILESTONES = "milestones"
PART_NOTES = "notes"
PARTS = (PART_CHECKLISTS, PART_TASKS, PART_MILESTONES, PART_NOTES)
# Version of the layout of ``ProjectStand.to_json``, for readers of old snapshots
STAND_VERSION = 1


@dataclass(frozen=True)
class LinkableProject:
    """A project as the minutes name it.

    :param id: Id of the project.
    :param name: Name of the project.
    :param status: Stored status (``planning``, ``running``, ...), for clients.
    :param status_label: Translated name of the status.
    :param detail: Short translated line below the name (kind and event day), empty without one.
    :param path: Page of the project below ``/g/{slug}``, starting with a slash.
    """

    id: uuid.UUID
    name: str
    status: str
    status_label: str
    detail: str
    path: str


@dataclass(frozen=True)
class ChecklistStand:
    """How far a checklist is, and what was ticked off since the last meeting.

    :param name: Name of the checklist.
    :param checked: Items ticked off.
    :param total: All items.
    :param newly_checked: Titles ticked off since the moment asked for, oldest first; empty
        without such a moment.
    """

    name: str
    checked: int
    total: int
    newly_checked: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskEntry:
    """A task of the project, without the person in charge.

    :param title: Title.
    :param due_on: Day it is due, ``None`` without one.
    :param done_on: Local day it was done, ``None`` for an open task.
    """

    title: str
    due_on: date | None = None
    done_on: date | None = None


@dataclass(frozen=True)
class MilestoneEntry:
    """A milestone of the project.

    :param name: Name.
    :param due_on: Planned day.
    :param reached_on: Day it was reached, ``None`` while it is open.
    """

    name: str
    due_on: date
    reached_on: date | None = None


@dataclass(frozen=True)
class NoteEntry:
    """A note of the project, cut short.

    :param title: Title.
    :param noted_on: Day the note is about.
    :param excerpt: The beginning of the text, ``""`` for a note without text.
    """

    title: str
    noted_on: date
    excerpt: str = ""


@dataclass(frozen=True)
class ProjectStand:
    """The state of a project at one moment, as far as the minutes take it over.

    :param project_id: Id of the project.
    :param name: Name of the project at that moment.
    :param status: Stored status of the project.
    :param status_label: Translated name of the status.
    :param since: The moment the "since" parts reach back to (the previous meeting that linked the
        project), ``None`` for none; then ``done_tasks``, ``reached_milestones`` and the ticked
        items of the checklists are left out.
    :param checklists: Checklists with items, in their order.
    :param tasks_done: Number of tasks done, dropped ones not counted.
    :param tasks_total: Number of tasks that count.
    :param done_tasks: Tasks done since ``since``, oldest first.
    :param open_tasks: Open tasks, the next due first, the most the provider lists.
    :param open_tasks_total: All open tasks, also those not listed.
    :param reached_milestones: Milestones reached since ``since``.
    :param next_milestones: The next open milestones.
    :param notes: The newest notes, cut short.
    """

    project_id: uuid.UUID
    name: str
    status: str
    status_label: str
    since: datetime | None = None
    checklists: tuple[ChecklistStand, ...] = ()
    tasks_done: int = 0
    tasks_total: int = 0
    done_tasks: tuple[TaskEntry, ...] = ()
    open_tasks: tuple[TaskEntry, ...] = ()
    open_tasks_total: int = 0
    reached_milestones: tuple[MilestoneEntry, ...] = ()
    next_milestones: tuple[MilestoneEntry, ...] = ()
    notes: tuple[NoteEntry, ...] = field(default=())

    def only(self, parts: Collection[str]) -> "ProjectStand":
        """Keeps the chosen parts and empties the others.

        :param parts: Names from ``PARTS``; unknown names are ignored.
        :return: A copy that holds only what the committee takes over.
        """
        return ProjectStand(
            project_id=self.project_id,
            name=self.name,
            status=self.status,
            status_label=self.status_label,
            since=self.since,
            checklists=self.checklists if PART_CHECKLISTS in parts else (),
            tasks_done=self.tasks_done if PART_TASKS in parts else 0,
            tasks_total=self.tasks_total if PART_TASKS in parts else 0,
            done_tasks=self.done_tasks if PART_TASKS in parts else (),
            open_tasks=self.open_tasks if PART_TASKS in parts else (),
            open_tasks_total=self.open_tasks_total if PART_TASKS in parts else 0,
            reached_milestones=self.reached_milestones if PART_MILESTONES in parts else (),
            next_milestones=self.next_milestones if PART_MILESTONES in parts else (),
            notes=self.notes if PART_NOTES in parts else (),
        )

    @property
    def empty(self) -> bool:
        """Tells whether the state holds nothing to write down.

        :return: ``True`` when no part has an entry.
        """
        return not (
            self.checklists
            or self.tasks_total
            or self.done_tasks
            or self.open_tasks
            or self.reached_milestones
            or self.next_milestones
            or self.notes
        )

    def to_json(self) -> dict[str, Any]:
        """Writes the state as plain JSON for the snapshot and the API.

        :return: Dates and the moment as ISO text, lists as lists; ``from_json`` reads it back.
        """
        return {
            "version": STAND_VERSION,
            "project_id": str(self.project_id),
            "name": self.name,
            "status": self.status,
            "status_label": self.status_label,
            "since": self.since.isoformat() if self.since else None,
            "checklists": [
                {
                    "name": c.name,
                    "checked": c.checked,
                    "total": c.total,
                    "newly_checked": list(c.newly_checked),
                }
                for c in self.checklists
            ],
            "tasks_done": self.tasks_done,
            "tasks_total": self.tasks_total,
            "done_tasks": [_task_json(t) for t in self.done_tasks],
            "open_tasks": [_task_json(t) for t in self.open_tasks],
            "open_tasks_total": self.open_tasks_total,
            "reached_milestones": [_milestone_json(m) for m in self.reached_milestones],
            "next_milestones": [_milestone_json(m) for m in self.next_milestones],
            "notes": [
                {"title": n.title, "noted_on": n.noted_on.isoformat(), "excerpt": n.excerpt}
                for n in self.notes
            ],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "ProjectStand":
        """Reads a state written by ``to_json``.

        :param data: The stored JSON.
        :return: The state; fields an older layout lacks are empty.
        """
        since = data.get("since")
        return cls(
            project_id=uuid.UUID(str(data["project_id"])),
            name=str(data.get("name", "")),
            status=str(data.get("status", "")),
            status_label=str(data.get("status_label", "")),
            since=datetime.fromisoformat(since) if since else None,
            checklists=tuple(
                ChecklistStand(
                    name=str(c["name"]),
                    checked=int(c["checked"]),
                    total=int(c["total"]),
                    newly_checked=tuple(c.get("newly_checked", ())),
                )
                for c in data.get("checklists", ())
            ),
            tasks_done=int(data.get("tasks_done", 0)),
            tasks_total=int(data.get("tasks_total", 0)),
            done_tasks=tuple(_task_from(t) for t in data.get("done_tasks", ())),
            open_tasks=tuple(_task_from(t) for t in data.get("open_tasks", ())),
            open_tasks_total=int(data.get("open_tasks_total", 0)),
            reached_milestones=tuple(
                _milestone_from(m) for m in data.get("reached_milestones", ())
            ),
            next_milestones=tuple(_milestone_from(m) for m in data.get("next_milestones", ())),
            notes=tuple(
                NoteEntry(
                    title=str(n["title"]),
                    noted_on=date.fromisoformat(n["noted_on"]),
                    excerpt=str(n.get("excerpt", "")),
                )
                for n in data.get("notes", ())
            ),
        )


def _task_json(task: TaskEntry) -> dict[str, Any]:
    """Writes a task entry as JSON.

    :param task: The entry.
    :return: Title and the two days as ISO text or ``None``.
    """
    return {
        "title": task.title,
        "due_on": task.due_on.isoformat() if task.due_on else None,
        "done_on": task.done_on.isoformat() if task.done_on else None,
    }


def _task_from(data: Mapping[str, Any]) -> TaskEntry:
    """Reads a task entry written by ``_task_json``.

    :param data: The stored JSON.
    :return: The entry.
    """
    return TaskEntry(
        title=str(data["title"]),
        due_on=date.fromisoformat(data["due_on"]) if data.get("due_on") else None,
        done_on=date.fromisoformat(data["done_on"]) if data.get("done_on") else None,
    )


def _milestone_json(milestone: MilestoneEntry) -> dict[str, Any]:
    """Writes a milestone entry as JSON.

    :param milestone: The entry.
    :return: Name and the two days as ISO text or ``None``.
    """
    return {
        "name": milestone.name,
        "due_on": milestone.due_on.isoformat(),
        "reached_on": milestone.reached_on.isoformat() if milestone.reached_on else None,
    }


def _milestone_from(data: Mapping[str, Any]) -> MilestoneEntry:
    """Reads a milestone entry written by ``_milestone_json``.

    :param data: The stored JSON.
    :return: The entry.
    """
    return MilestoneEntry(
        name=str(data["name"]),
        due_on=date.fromisoformat(data["due_on"]),
        reached_on=date.fromisoformat(data["reached_on"]) if data.get("reached_on") else None,
    )


@dataclass(frozen=True)
class ProjectLinkProvider:
    """The projects of a module, as the minutes can link and read them.

    :param kind: Kind of the objects, ``<module>.<object>`` (``organisation.project``).
    :param permission: Permission needed to see and link projects (``organisation.lesen``).
    :param search: Finds projects of a group by a typed text, running ones first; an empty text
        gives the open ones. Called with the context, the text and the most results.
    :param describe: Looks up projects of a group by id; an id missing from the result is gone or
        belongs to another group.
    :param stand: Reads the state of a project of the group at this moment; the third argument is
        the moment the "since" parts reach back to (``None`` for none). ``None`` for a project that
        is gone or belongs to another group.
    """

    kind: str
    permission: str
    search: Callable[[Session, GroupContext, str, int], list[LinkableProject]]
    describe: Callable[
        [Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, LinkableProject]
    ]
    stand: Callable[[Session, GroupContext, uuid.UUID, datetime | None], ProjectStand | None]


@dataclass(frozen=True)
class DiscussedDecision:
    """A decision linked to a project, as the project shows it.

    :param id: Id of the decision.
    :param number: Number like ``2026-007``, ``None`` while the minutes are open.
    :param text: The beginning of the decision.
    :param result: ``accepted`` or ``rejected``.
    """

    id: uuid.UUID
    number: str | None
    text: str
    result: str


@dataclass(frozen=True)
class ProjectDiscussion:
    """One place in the minutes where a project was dealt with.

    :param meeting_id: The meeting.
    :param day: Day of the meeting.
    :param meeting_title: Title of the meeting.
    :param item_id: The agenda item linked to the project, ``None`` when only a decision is.
    :param item_title: Title of that item, ``None`` without one.
    :param path: Page of the item (or the meeting) below ``/g/{slug}``, starting with a slash.
    :param decisions: Decisions of the item or linked directly, without those of confidential
        items.
    """

    meeting_id: uuid.UUID
    day: date
    meeting_title: str
    item_id: uuid.UUID | None
    item_title: str | None
    path: str
    decisions: tuple[DiscussedDecision, ...] = ()


@dataclass(frozen=True)
class ProjectDiscussionSource:
    """Where the minutes dealt with a project, for the page of the project.

    :param permission: Permission needed to see it (the read permission of the committee).
    :param discussed: Lists the places of a project of the group, the newest meeting first; never
        confidential items.
    """

    permission: str
    discussed: Callable[[Session, GroupContext, uuid.UUID], list[ProjectDiscussion]]


@dataclass(frozen=True)
class ProjectLetter:
    """A letter of the committee that belongs to a project.

    :param id: Id of the letter.
    :param subject: Its subject.
    :param day: Day it was marked as sent, for a draft the day above the subject.
    :param sent: Whether it was sent.
    :param path: Page of the letter below ``/g/{slug}``, starting with a slash; its PDF is at
        ``<path>/pdf``.
    """

    id: uuid.UUID
    subject: str
    day: date
    sent: bool
    path: str


@dataclass(frozen=True)
class ProjectLetterSource:
    """Which letters belong to a project, for its page (#1433).

    :param permission: Permission needed to see them (the read permission of the committee).
    :param letters: Lists the letters of a project of the group, drafts first, then the newest.
    """

    permission: str
    letters: Callable[[Session, GroupContext, uuid.UUID], list[ProjectLetter]]


@dataclass(frozen=True)
class ProjectBudget:
    """What a project was planned to bring and to cost and what it did so far (#701).

    Sums only, never an entry of the books, over all fiscal years.

    :param planned_income: Planned income, ``None`` when nothing is planned.
    :param planned_expenses: Planned expenses, ``None`` when nothing is planned.
    :param income: Booked income.
    :param expenses: Booked expenses.
    :param open_income: Income known but not booked yet, e.g. of a cash register just closed.
    :param open_expenses: Expenses known but not booked yet.
    """

    planned_income: Decimal | None
    planned_expenses: Decimal | None
    income: Decimal
    expenses: Decimal
    open_income: Decimal
    open_expenses: Decimal

    @property
    def planned_result(self) -> Decimal | None:
        """Computes what is planned to be left.

        :return: Planned income minus planned expenses, ``None`` when nothing is planned.
        """
        if self.planned_income is None and self.planned_expenses is None:
            return None
        return (self.planned_income or Decimal(0)) - (self.planned_expenses or Decimal(0))

    @property
    def result(self) -> Decimal:
        """Computes what is left so far.

        :return: Booked income minus booked expenses.
        """
        return self.income - self.expenses


@dataclass(frozen=True)
class ProjectCosts:
    """The bookkeeping of the club as a project sees it: whether the project is a cost center.

    The books may be led by another group of the club than the one the project belongs to, so
    no function asks for the rights there; the page of the project checks its own, and
    ``service.project_budget`` those for the budget.

    :param code: Reads the code of the cost center of a project, ``None`` when it has none or it is
        archived.
    :param switch: Switches the cost center of a project on or off. The caller commits.
    :param budget: Adds up plan and actual of a project, ``None`` when it is no cost center.
    :param budget_permissions: Any of them in the leading group lets a member see the budget.
    :param plan_permission: Permission in the leading group to plan the budget.
    :param plan_path: Page to plan it on, below ``/g/{slug}`` of the leading group.
    """

    code: Callable[[Session, PlanningProject], str | None]
    switch: Callable[[Session, PlanningProject, bool], None]
    budget: Callable[[Session, PlanningProject], ProjectBudget | None]
    budget_permissions: tuple[str, ...]
    plan_permission: str
    plan_path: str
