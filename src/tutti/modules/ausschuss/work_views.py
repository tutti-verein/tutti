# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages of tasks and decisions of the committee (#597).

``task_routes`` and ``decision_routes`` keep the routes and forms, this file collects what the
templates show: the tasks and decisions below the agenda items of a meeting, the list "Offen aus
früheren Sitzungen", the page "Aufgaben" and the decision book. Everything a reader sees comes
from the services (``tasks.list_tasks``, ``decisions.list_decisions`` and friends) and so from
``visibility``: the tasks and decisions of confidential items are missing without
``ausschuss.vertraulich``, in the lists, the counts and the people to choose from. The rows carry
a ``payload``, the values of the shared dialogs ("Aufgabe", "Beschluss") as JSON, so one dialog per
page serves every row (``static/js/committee-work.js``).
"""

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import _
from tutti.models import (
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeTask,
    CommitteeTaskAssignee,
    CommitteeTaskStatus,
    DecisionResult,
    Group,
    MeetingStatus,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, TEMPLATES, WRITE
from tutti.modules.ausschuss.common import LOCKED_STATUSES, seat_label
from tutti.modules.ausschuss.decisions import (
    DecisionRow,
    decision_number,
    list_decisions,
    replaces_of,
    visible_decision,
)
from tutti.modules.ausschuss.handover import (
    HandoverForbidden,
    HandoverUnavailable,
    references_of,
    target_projects,
)
from tutti.modules.ausschuss.seat_routes import member_options
from tutti.modules.ausschuss.seats import is_current, seats_of
from tutti.modules.ausschuss.tasks import (
    ACTIVE_STATUSES,
    AssigneeView,
    TaskCounts,
    assignees_of,
    list_tasks,
    open_from_earlier,
    suggested_due,
    task_counts,
)
from tutti.modules.ausschuss.visibility import task_query
from tutti.personal_tasks.kinds import TaskProject, TaskReference

# Statuses in which tasks and decisions are added and changed in the pages of a meeting
WORK_STATUSES = (MeetingStatus.PLANNED, MeetingStatus.RUNNING, MeetingStatus.REVIEW)
# Most rows the list of tasks and the lists of earlier decisions show; the filters narrow it down
MAX_ROWS = 200
# Most open tasks of earlier meetings the page of a meeting lists before it points to the page
MAX_EARLIER = 50
# Most earlier decisions a new decision can replace in the dialog
MAX_CANDIDATES = 150
# Free-text names after which the dialog stops listing them
MAX_NAMES = 100


@dataclass(frozen=True)
class TaskRow:
    """A task as a list shows it.

    :param task: The task.
    :param assignees: The people responsible, in the order they were added.
    :param meeting_day: Day of the meeting it came out of.
    :param meeting_title: Title of that meeting.
    :param item_title: Title of the agenda item, ``None`` without one.
    :param overdue: Whether it is not done and the due day has passed.
    :param locked: Whether its minutes are closed (title and item no longer change).
    :param confidential: Whether the item it hangs at is confidential.
    :param reference: Where it lives after a handover, ``None`` without one or when the reader
        may not follow it.
    :param payload: Values of the dialog "Aufgabe ändern".
    """

    task: CommitteeTask
    assignees: list[AssigneeView]
    meeting_day: date
    meeting_title: str
    item_title: str | None
    overdue: bool
    locked: bool
    confidential: bool
    reference: TaskReference | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class DecisionView:
    """A decision as a list shows it.

    :param decision: The decision.
    :param number: ``2026-007`` or ``None`` while the minutes are open.
    :param meeting_id: Its meeting.
    :param meeting_day: Day of the meeting.
    :param meeting_title: Title of the meeting.
    :param rubric_name: Name of the section of its item.
    :param item_title: Title of its item.
    :param replaced_by: The decision that replaces it, ``None`` when none or not visible.
    :param replaces: The earlier decisions it replaces that the reader may see.
    :param replaced_by_label: Number (or start of the text) of the replacing decision.
    :param replaces_labels: The same for each of the earlier decisions.
    :param locked: Whether its minutes are closed (only the replacement changes).
    :param payload: Values of the dialog "Beschluss ändern".
    """

    decision: CommitteeDecision
    number: str | None
    meeting_id: uuid.UUID
    meeting_day: date
    meeting_title: str
    rubric_name: str | None
    item_title: str | None
    replaced_by: CommitteeDecision | None
    replaces: list[CommitteeDecision]
    replaced_by_label: str
    replaces_labels: list[str]
    locked: bool
    payload: dict[str, Any]


@dataclass(frozen=True)
class EarlierDecision:
    """An earlier decision a new one may replace, as the dialog lists it.

    :param id: The decision.
    :param label: Number and the start of the text.
    :param replaced_by_id: The decision that replaces it already, if any.
    """

    id: uuid.UUID
    label: str
    replaced_by_id: uuid.UUID | None


@dataclass
class MeetingWork:
    """Tasks and decisions of a meeting for its pages.

    :param can_add: Whether the reader may add and change them now.
    :param tasks: Tasks by the id of their item; the key ``None`` holds those without an item.
    :param decisions: Decisions by the id of their item, ``None`` for those without one.
    :param open_earlier: Open tasks of earlier meetings, to tick off before the first item.
    :param open_earlier_total: How many there are, also those not listed.
    :param members: Members to choose from for a task.
    :param seats: Seats of the line-up to choose from, id and label.
    :param due_hint: Day of the next meeting, the suggested due day of a new task.
    :param earlier: Earlier decisions a new decision may replace.
    :param total_tasks: Number of tasks of the meeting the reader sees.
    :param total_decisions: Number of decisions of the meeting the reader sees.
    """

    can_add: bool
    tasks: dict[uuid.UUID | None, list[TaskRow]] = field(default_factory=dict)
    decisions: dict[uuid.UUID | None, list[DecisionView]] = field(default_factory=dict)
    open_earlier: list[TaskRow] = field(default_factory=list)
    open_earlier_total: int = 0
    members: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    seats: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    due_hint: date | None = None
    earlier: list[EarlierDecision] = field(default_factory=list)
    total_tasks: int = 0
    total_decisions: int = 0


def _names_text(rows: list[AssigneeView]) -> str:
    """Writes the free-text people of a task one per line, ``?`` behind an unsure one.

    :param rows: The people responsible.
    :return: The text for the field "Weitere Namen".
    """
    return "\n".join(f"{row.name}{'?' if row.tentative else ''}" for row in rows if row.name)


def task_payload(task: CommitteeTask, people: list[AssigneeView], action: str) -> dict[str, Any]:
    """Collects the values of the dialog "Aufgabe ändern" for a task.

    :param task: The task.
    :param people: Its people responsible.
    :param action: Path the dialog posts to.
    :return: JSON-compatible values; ``tentative`` is set when any member or seat is unsure.
    """
    return {
        "action": action,
        "title": task.title,
        "note": task.note or "",
        "due_on": task.due_on.isoformat() if task.due_on else "",
        "member": [str(row.membership_id) for row in people if row.membership_id],
        "seat": [str(row.seat_id) for row in people if row.seat_id],
        "names": _names_text(people),
        "tentative": any(row.tentative for row in people if row.membership_id or row.seat_id),
        "status": task.status.value,
        "item": str(task.item_id) if task.item_id else "",
    }


def task_rows(
    db: Session, ctx: GroupContext, tasks: list[CommitteeTask], *, with_references: bool = True
) -> list[TaskRow]:
    """Builds the rows of a list of tasks with a few queries for all of them.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param tasks: Tasks the reader may see, loaded through the services.
    :param with_references: Whether to look up the tasks the handed-over ones became.
    :return: One row per task in the same order.
    """
    if not tasks:
        return []
    people = assignees_of(db, tasks)
    meetings = {
        meeting.id: meeting
        for meeting in db.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.id.in_({task.meeting_id for task in tasks})
            )
        )
    }
    item_ids = {task.item_id for task in tasks if task.item_id}
    items = (
        {
            item.id: item
            for item in db.scalars(select(CommitteeItem).where(CommitteeItem.id.in_(item_ids)))
        }
        if item_ids
        else {}
    )
    references = references_of(db, ctx, tasks) if with_references else {}
    base = f"/g/{ctx.group.slug}/committee"
    day = today()
    rows = []
    for task in tasks:
        meeting = meetings[task.meeting_id]
        item = items.get(task.item_id) if task.item_id else None
        rows.append(
            TaskRow(
                task=task,
                assignees=people[task.id],
                meeting_day=meeting.day,
                meeting_title=meeting.title,
                item_title=item.title if item else None,
                overdue=(
                    task.status in ACTIVE_STATUSES and task.due_on is not None and task.due_on < day
                ),
                locked=meeting.status in LOCKED_STATUSES,
                confidential=bool(item and item.confidential),
                reference=references.get(task.id),
                payload=task_payload(task, people[task.id], f"{base}/tasks/{task.id}")
                | {"locked": meeting.status in LOCKED_STATUSES},
            )
        )
    return rows


def decision_payload(
    decision: CommitteeDecision,
    replaces: list[CommitteeDecision],
    action: str,
    *,
    can_drafts: bool = True,
) -> dict[str, Any]:
    """Collects the values of the dialog "Beschluss ändern" for a decision.

    :param decision: The decision.
    :param replaces: The earlier decisions it replaces.
    :param action: Path the dialog posts to.
    :param can_drafts: Whether the viewer sees drafts (``ausschuss.vorlagen``); the id of the draft
        stays out of the page without it.
    :return: JSON-compatible values.
    """

    def text(value: object) -> str:
        return "" if value is None else str(value)

    return {
        "action": action,
        "id": str(decision.id),
        "text": decision.text,
        "result": decision.result.value,
        "majority": decision.majority.value,
        "casting_vote": decision.casting_vote_for.value
        if decision.casting_vote_used and decision.casting_vote_for
        else "",
        "votes_yes": text(decision.votes_yes),
        "votes_no": text(decision.votes_no),
        "votes_abstain": text(decision.votes_abstain),
        "amount": "" if decision.amount is None else f"{decision.amount:.2f}".replace(".", ","),
        "condition": decision.condition or "",
        "replaces": [str(each.id) for each in replaces],
        "item": str(decision.item_id) if decision.item_id else "",
        "kind": decision.kind.value,
        "discharge_body": decision.discharge_body or "",
        "bylaw_version": str(decision.bylaw_version_id)
        if decision.bylaw_version_id and can_drafts
        else "",
        "announced": decision.announced,
    }


def decision_label(decision: CommitteeDecision) -> str:
    """Names a decision for a link to it: its number, else the start of its text.

    :param decision: The decision.
    :return: ``2026-007``, or while it has no number the start of its text (up to 40 characters,
        ``…`` when cut).
    """
    number = decision_number(decision)
    if number is not None:
        return number
    text = decision.text.strip()
    return f"{text[:40].rstrip()}…" if len(text) > 40 else text


def decision_views(
    db: Session, ctx: GroupContext, rows: list[DecisionRow], *, base: str | None = None
) -> list[DecisionView]:
    """Builds the rows of a list of decisions with the links to replaced and replacing ones.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param rows: What ``decisions.list_decisions`` found.
    :param base: Committee path the dialog posts to; defaults to the one of the group.
    :return: One view per row in the same order; links to confidential decisions are left out.
    """
    if not rows:
        return []
    can_confidential = ctx.can(CONFIDENTIAL)
    base = base or f"/g/{ctx.group.slug}/committee"
    decisions = [row.decision for row in rows]
    earlier = replaces_of(db, decisions)
    meetings = {
        meeting.id: meeting
        for meeting in db.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.id.in_({decision.meeting_id for decision in decisions})
            )
        )
    }
    views = []
    for row in rows:
        decision = row.decision
        replaces = [
            each
            for each in earlier.get(decision.id, [])
            if visible_decision(db, each.id, can_confidential) is not None
        ]
        meeting = meetings[decision.meeting_id]
        replaced_by = visible_decision(db, decision.replaced_by_id, can_confidential)
        views.append(
            DecisionView(
                decision=decision,
                number=decision_number(decision),
                meeting_id=decision.meeting_id,
                meeting_day=row.meeting_day,
                meeting_title=meeting.title,
                rubric_name=row.rubric_name,
                item_title=row.item_title,
                replaced_by=replaced_by,
                replaces=replaces,
                replaced_by_label=decision_label(replaced_by) if replaced_by else "",
                replaces_labels=[decision_label(each) for each in replaces],
                locked=meeting.status in LOCKED_STATUSES,
                payload=decision_payload(
                    decision,
                    replaces,
                    f"{base}/decisions/{decision.id}",
                    can_drafts=ctx.can(TEMPLATES),
                ),
            )
        )
    return views


def earlier_decisions(db: Session, ctx: GroupContext) -> list[EarlierDecision]:
    """Lists the decisions a new decision can replace: those with a number, the newest first.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :return: At most ``MAX_CANDIDATES`` of them; confidential ones only with the right.
    """
    rows = list_decisions(db, ctx.group, ctx.can(CONFIDENTIAL), numbered_only=True)
    return [
        EarlierDecision(
            row.decision.id,
            f"{decision_number(row.decision)}: {row.decision.text.strip()[:80]}",
            row.decision.replaced_by_id,
        )
        for row in rows[:MAX_CANDIDATES]
    ]


def seat_options(
    db: Session, group: Group, assigned: Collection[uuid.UUID] = ()
) -> list[tuple[uuid.UUID, str]]:
    """Lists the seats of the line-up to choose for a task: the current ones and the given ones.

    A seat whose period has ended is still listed when a task on the page has it, otherwise
    saving that task would silently drop its person.

    :param db: Database session.
    :param group: The group.
    :param assigned: Seats the tasks of the page are assigned to, ended or not.
    :return: Id and label by their order in the line-up; an ended seat is marked as such.
    """
    options = []
    for seat in seats_of(db, group):
        if is_current(seat):
            options.append((seat.id, seat_label(db, seat)))
        elif seat.id in assigned:
            options.append((seat.id, _("{seat} (beendet)").format(seat=seat_label(db, seat))))
    return options


def seats_of_rows(rows: Iterable[TaskRow]) -> set[uuid.UUID]:
    """Collects the seats the given task rows are assigned to.

    :param rows: Task rows of a page.
    :return: The seat ids.
    """
    return {who.seat_id for row in rows for who in row.assignees if who.seat_id is not None}


def meeting_work(
    db: Session, ctx: GroupContext, meeting: CommitteeMeeting, *, with_earlier: bool = False
) -> MeetingWork:
    """Collects tasks and decisions of a meeting for its page.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param with_earlier: Whether to add the open tasks of earlier meetings (only before the
        minutes are closed).
    :return: The data; the tasks and decisions of confidential items are left out without the
        right, and the lists of people and earlier decisions are only loaded for a writer.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    can_add = ctx.can(WRITE) and meeting.status in WORK_STATUSES
    work = MeetingWork(can_add=can_add)
    tasks = task_rows(
        db,
        ctx,
        list_tasks(db, ctx.group, can_confidential, meeting_id=meeting.id),
        with_references=True,
    )
    # By creation, so the order on the page stays the one the minutes were written in
    for row in sorted(tasks, key=lambda each: (each.task.created_at, each.task.id)):
        work.tasks.setdefault(row.task.item_id, []).append(row)
    work.total_tasks = len(tasks)
    decisions = decision_views(
        db, ctx, list_decisions(db, ctx.group, can_confidential, meeting_id=meeting.id)
    )
    for view in sorted(decisions, key=lambda each: (each.decision.created_at, each.decision.id)):
        work.decisions.setdefault(view.decision.item_id, []).append(view)
    work.total_decisions = len(decisions)
    if with_earlier and meeting.status not in LOCKED_STATUSES:
        earlier = open_from_earlier(db, meeting, can_confidential)
        work.open_earlier_total = len(earlier)
        work.open_earlier = task_rows(db, ctx, earlier[:MAX_EARLIER])
    if can_add:
        work.members = member_options(db, ctx.group)
        work.seats = seat_options(
            db,
            ctx.group,
            seats_of_rows(
                [*(row for rows in work.tasks.values() for row in rows), *work.open_earlier]
            ),
        )
        work.due_hint = suggested_due(db, meeting)
        work.earlier = earlier_decisions(db, ctx)
    return work


# --- Page "Aufgaben" --------------------------------------------------------------------------

STATUS_FILTERS = ("open", "overdue", "done", "all")
_CLOSED = (CommitteeTaskStatus.DONE, CommitteeTaskStatus.DROPPED)


@dataclass
class TasksPage:
    """What the page "Aufgaben" shows.

    :param rows: The tasks found, at most ``MAX_ROWS``.
    :param found: How many tasks matched the filter.
    :param counts: Open and overdue tasks of all the reader sees, regardless of the filter.
    :param status: The chosen status filter.
    :param person: The chosen person: a membership id, ``name:<text>`` or empty.
    :param meeting: The chosen meeting id or empty.
    :param members: Members to filter by and to choose for a task.
    :param names: Free-text names of people with tasks.
    :param meetings: Meetings to filter by: id, title and day, the newest first.
    :param seats: Seats of the line-up to choose for a task.
    :param projects: Projects a task can be handed to; ``None`` when the reader may not hand over.
    """

    rows: list[TaskRow]
    found: int
    counts: TaskCounts
    status: str
    person: str
    meeting: str
    members: list[tuple[uuid.UUID, str]]
    names: list[str]
    meetings: list[tuple[uuid.UUID, str, date]]
    seats: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    projects: list[TaskProject] | None = None


def free_names(db: Session, group: Group, can_confidential: bool) -> list[str]:
    """Lists the free-text names of people who have tasks, for the filter and the dialog.

    Only names of tasks the reader may see: a name that occurs only at a task of a confidential
    item stays out without the right.

    :param db: Database session.
    :param group: The group.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :return: Names by spelling, at most ``MAX_NAMES``; the case of the first spelling is kept.
    """
    visible = task_query(group, can_confidential).with_only_columns(CommitteeTask.id)
    rows = db.scalars(
        select(distinct(CommitteeTaskAssignee.name))
        .where(
            CommitteeTaskAssignee.group_id == group.id,
            CommitteeTaskAssignee.name.is_not(None),
            CommitteeTaskAssignee.task_id.in_(visible),
        )
        .order_by(CommitteeTaskAssignee.name)
        .limit(MAX_NAMES * 2)
    )
    seen: dict[str, str] = {}
    for name in rows:
        seen.setdefault(name.lower(), name)
    return sorted(seen.values(), key=str.lower)[:MAX_NAMES]


def tasks_page(
    db: Session, ctx: GroupContext, *, status: str, person: str, meeting: str
) -> TasksPage:
    """Collects the page "Aufgaben" for a reader and a filter.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param status: ``open``, ``overdue``, ``done`` or ``all``; anything else counts as ``open``.
    :param person: A membership id, ``name:<text>`` for a free-text name, or empty.
    :param meeting: A meeting id or empty; an id that is no id is ignored.
    :return: The page data.
    """
    can_confidential = ctx.can(CONFIDENTIAL)
    chosen = status if status in STATUS_FILTERS else "open"
    membership_id: uuid.UUID | None = None
    name: str | None = None
    if person.startswith("name:"):
        name = person[5:]
    elif person:
        try:
            membership_id = uuid.UUID(person)
        except ValueError:
            person = ""
    meeting_id: uuid.UUID | None = None
    if meeting:
        try:
            meeting_id = uuid.UUID(meeting)
        except ValueError:
            meeting = ""
    tasks = list_tasks(
        db,
        ctx.group,
        can_confidential,
        statuses=(
            ACTIVE_STATUSES
            if chosen in ("open", "overdue")
            else _CLOSED
            if chosen == "done"
            else None
        ),
        overdue=chosen == "overdue",
        membership_id=membership_id,
        name=name,
        meeting_id=meeting_id,
    )
    # Closed ones the newest first; open ones keep the order of the due day
    if chosen in ("done", "all"):
        tasks.sort(key=lambda each: each.completed_at or each.updated_at, reverse=True)
    shown = task_rows(db, ctx, tasks[:MAX_ROWS])
    meetings = db.execute(
        select(CommitteeMeeting.id, CommitteeMeeting.title, CommitteeMeeting.day)
        .where(CommitteeMeeting.group_id == ctx.group.id)
        .order_by(CommitteeMeeting.day.desc(), CommitteeMeeting.id)
        .limit(60)
    ).all()
    page = TasksPage(
        rows=shown,
        found=len(tasks),
        counts=task_counts(db, ctx.group, can_confidential),
        status=chosen,
        person=person,
        meeting=meeting,
        members=member_options(db, ctx.group),
        names=free_names(db, ctx.group, can_confidential),
        meetings=[(row[0], row[1], row[2]) for row in meetings],
    )
    if ctx.can(WRITE):
        page.seats = seat_options(db, ctx.group, seats_of_rows(shown))
        try:
            page.projects = target_projects(db, ctx)
        except (HandoverUnavailable, HandoverForbidden):
            page.projects = None
    return page


# --- Decision book ----------------------------------------------------------------------------


@dataclass
class DecisionBook:
    """What the page "Beschlüsse" shows.

    :param views: The decisions found, at most ``MAX_ROWS``.
    :param found: How many decisions matched the filter.
    :param years: Years that have decisions, the newest first.
    :param rubrics: Rubrics to filter by: id and name.
    :param total_amount: Sum of the amounts of the accepted decisions found, ``None`` without any.
    """

    views: list[DecisionView]
    found: int
    years: list[int]
    rubrics: list[tuple[uuid.UUID, str]]
    total_amount: Decimal | None


def decision_years(db: Session, group: Group) -> list[int]:
    """Lists the years in which the group has decisions.

    :param db: Database session.
    :param group: The group.
    :return: The years, the newest first.
    """
    return list(
        db.scalars(
            select(CommitteeDecision.year)
            .where(CommitteeDecision.group_id == group.id)
            .group_by(CommitteeDecision.year)
            .order_by(CommitteeDecision.year.desc())
        )
    )


def decision_book(
    db: Session,
    ctx: GroupContext,
    rows: list[DecisionRow],
    rubrics: list[tuple[uuid.UUID, str]],
) -> DecisionBook:
    """Collects the decision book from what ``list_decisions`` found.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param rows: The decisions found.
    :param rubrics: Rubrics to filter by.
    :return: The page data.
    """
    amounts = [
        row.decision.amount
        for row in rows
        if row.decision.amount is not None and row.decision.result == DecisionResult.ACCEPTED
    ]
    return DecisionBook(
        views=decision_views(db, ctx, rows[:MAX_ROWS]),
        found=len(rows),
        years=decision_years(db, ctx.group),
        rubrics=rubrics,
        total_amount=sum(amounts, Decimal("0")) if amounts else None,
    )
