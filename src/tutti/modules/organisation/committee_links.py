# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the organisation gives the minutes of the committee, and what it asks back (#772).

``PROJECT_LINKS`` lets the committee link an agenda item or a decision to a project and read the
state of the project: progress of the checklists, tasks, milestones and the newest notes. It is
announced in the ``ModuleSpec`` so the committee imports nothing of this module. The state holds
nothing of third persons: no helpers, shift plan or contacts, and no names of the people in charge
of a task or an item (the card index and the shifts are for those who maintain them). Whoever asks
needs ``organisation.lesen``. "Seit der letzten Sitzung" is a moment the committee passes in: ticked
items and done tasks after it, milestones reached on or after its day (a milestone has a day, not a
moment). ``committee_of`` is the way back, for "Besprochen im Ausschuss" on the page of a project.
"""

import uuid
from collections.abc import Collection, Mapping
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import to_local
from tutti.display_text import shown
from tutti.i18n import format_day
from tutti.markdown_text import plain_text
from tutti.models import (
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningMilestone,
    PlanningNote,
    PlanningProject,
    PlanningTask,
    ProjectKind,
    ProjectStatus,
    TaskStatus,
)
from tutti.modules.organisation.access import READ
from tutti.modules.organisation.service import (
    PROJECT_KIND_LABELS,
    PROJECT_STATUS_LABELS,
)
from tutti.project_links.kinds import (
    PROJECT_KIND,
    ChecklistStand,
    LinkableProject,
    MilestoneEntry,
    NoteEntry,
    ProjectDiscussion,
    ProjectLetter,
    ProjectLinkProvider,
    ProjectStand,
    TaskEntry,
)

# Entries of one list in a state: the minutes take the beginning, the count tells the rest
MAX_TICKED = 20
MAX_DONE_TASKS = 20
MAX_OPEN_TASKS = 15
MAX_REACHED = 10
NEXT_MILESTONES = 3
NEWEST_NOTES = 3
# Characters of a note the minutes take over
NOTE_EXCERPT = 200
# Open projects come before finished ones in the search; running before planned before draft
_STATUS_RANK = {
    ProjectStatus.RUNNING: 0,
    ProjectStatus.PLANNING: 1,
    ProjectStatus.DRAFT: 2,
    ProjectStatus.DONE: 3,
    ProjectStatus.CANCELLED: 4,
}


def _describe_project(project: PlanningProject) -> LinkableProject:
    """Names a project the way the minutes show it.

    :param project: The project.
    :return: Name, status and a line with the kind and the day of the event.
    """
    detail = shown(PROJECT_KIND_LABELS[project.kind])
    day = project.event_starts_on if project.kind == ProjectKind.EVENT else project.starts_on
    if day is not None:
        detail = f"{detail} · {format_day(day)}"
    return LinkableProject(
        id=project.id,
        name=project.name,
        status=project.status.value,
        status_label=shown(PROJECT_STATUS_LABELS[project.status]),
        detail=detail,
        path=f"/organisation/projects/{project.id}",
    )


def _search(db: Session, ctx: GroupContext, text: str, limit: int) -> list[LinkableProject]:
    """Finds projects of the group by a typed text, running ones first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Part of the name, any case; empty for all.
    :param limit: Most results.
    :return: Projects, open ones before finished ones and the next event first inside each.
    """
    query = select(PlanningProject).where(PlanningProject.group_id == ctx.group.id)
    if text.strip():
        query = query.where(PlanningProject.name.icontains(text.strip(), autoescape=True))
    rows = db.scalars(query).all()
    ordered = sorted(
        rows,
        key=lambda p: (
            _STATUS_RANK[p.status],
            (p.event_starts_on or p.starts_on) is None,
            p.event_starts_on or p.starts_on or date.min,
            p.name.lower(),
        ),
    )
    return [_describe_project(project) for project in ordered[:limit]]


def _describe(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, LinkableProject]:
    """Looks up projects of a group by id.

    :param db: Database session.
    :param group_id: Group of the minutes; a project of another group is never returned.
    :param ids: Ids of the projects.
    :return: Projects by id; one that is gone is missing.
    """
    if not ids:
        return {}
    rows = db.scalars(
        select(PlanningProject).where(
            PlanningProject.group_id == group_id, PlanningProject.id.in_(list(ids))
        )
    )
    return {project.id: _describe_project(project) for project in rows}


def _excerpt(text: str | None) -> str:
    """Cuts a note short for the minutes.

    :param text: Text of the note, Markdown source.
    :return: The first characters on one line without the signs of Markdown (headings, list
        points, emphasis), ``…`` after a cut; empty without text.
    """
    flat = " ".join(plain_text(text or "").split())
    if len(flat) <= NOTE_EXCERPT:
        return flat
    return flat[: NOTE_EXCERPT - 1].rstrip() + "…"


def _checklists(
    db: Session, project: PlanningProject, since: datetime | None
) -> tuple[ChecklistStand, ...]:
    """Reads the progress of the checklists and what was ticked off since a moment.

    :param db: Database session.
    :param project: The project.
    :param since: Moment to look back to, ``None`` for none.
    :return: Lists that have items, in their order.
    """
    lists = list(
        db.scalars(
            select(PlanningChecklist)
            .where(PlanningChecklist.project_id == project.id)
            .order_by(PlanningChecklist.position, PlanningChecklist.name)
        )
    )
    if not lists:
        return ()
    items: dict[uuid.UUID, list[PlanningChecklistItem]] = {}
    for item in db.scalars(
        select(PlanningChecklistItem)
        .where(PlanningChecklistItem.checklist_id.in_([c.id for c in lists]))
        .order_by(PlanningChecklistItem.position, PlanningChecklistItem.title)
    ):
        items.setdefault(item.checklist_id, []).append(item)
    stands = []
    for checklist in lists:
        entries = items.get(checklist.id, [])
        if not entries:
            continue
        ticked = (
            sorted(
                (e for e in entries if e.checked_at is not None and e.checked_at > since),
                key=lambda e: (e.checked_at, e.title),
            )
            if since is not None
            else []
        )
        stands.append(
            ChecklistStand(
                name=checklist.name,
                checked=sum(1 for e in entries if e.checked_at is not None),
                total=len(entries),
                newly_checked=tuple(e.title for e in ticked[:MAX_TICKED]),
            )
        )
    return tuple(stands)


def _tasks(
    db: Session, project: PlanningProject, since: datetime | None
) -> tuple[int, int, tuple[TaskEntry, ...], tuple[TaskEntry, ...], int]:
    """Reads the tasks: counts, those done since a moment and the open ones with their due day.

    :param db: Database session.
    :param project: The project.
    :param since: Moment to look back to, ``None`` for none.
    :return: Done count, count of tasks that count (dropped ones do not), done since, open ones
        (the next due first, the most ``MAX_OPEN_TASKS``) and the count of all open ones.
    """
    tasks = [
        task
        for task in db.scalars(select(PlanningTask).where(PlanningTask.project_id == project.id))
        if task.status != TaskStatus.DROPPED
    ]
    done = [task for task in tasks if task.status == TaskStatus.DONE]
    open_tasks = sorted(
        (task for task in tasks if task.status != TaskStatus.DONE),
        key=lambda t: (t.due_on is None, t.due_on or date.max, t.position, t.title),
    )
    done_since = (
        sorted(
            (t for t in done if t.completed_at is not None and t.completed_at > since),
            key=lambda t: (t.completed_at, t.title),
        )
        if since is not None
        else []
    )
    return (
        len(done),
        len(tasks),
        tuple(
            TaskEntry(
                t.title,
                t.due_on,
                to_local(t.completed_at).date() if t.completed_at else None,
            )
            for t in done_since[:MAX_DONE_TASKS]
        ),
        tuple(TaskEntry(t.title, t.due_on) for t in open_tasks[:MAX_OPEN_TASKS]),
        len(open_tasks),
    )


def _milestones(
    db: Session, project: PlanningProject, since: datetime | None
) -> tuple[tuple[MilestoneEntry, ...], tuple[MilestoneEntry, ...]]:
    """Reads the milestones reached since a moment and the next open ones.

    :param db: Database session.
    :param project: The project.
    :param since: Moment to look back to, ``None`` for none.
    :return: Reached since (oldest first, on or after the day of ``since``) and the next open ones.
    """
    rows = list(
        db.scalars(
            select(PlanningMilestone)
            .where(PlanningMilestone.project_id == project.id)
            .order_by(PlanningMilestone.due_on, PlanningMilestone.name)
        )
    )
    since_day = to_local(since).date() if since is not None else None
    reached = (
        sorted(
            (m for m in rows if m.reached_on is not None and m.reached_on >= since_day),
            key=lambda m: (m.reached_on, m.name),
        )
        if since_day is not None
        else []
    )
    upcoming = [m for m in rows if m.reached_on is None]
    return (
        tuple(MilestoneEntry(m.name, m.due_on, m.reached_on) for m in reached[:MAX_REACHED]),
        tuple(MilestoneEntry(m.name, m.due_on) for m in upcoming[:NEXT_MILESTONES]),
    )


def _notes(db: Session, project: PlanningProject) -> tuple[NoteEntry, ...]:
    """Reads the newest notes, cut short.

    :param db: Database session.
    :param project: The project.
    :return: The newest ``NEWEST_NOTES`` notes, the newest first.
    """
    rows = db.scalars(
        select(PlanningNote)
        .where(PlanningNote.project_id == project.id)
        .order_by(
            PlanningNote.noted_on.desc(), PlanningNote.created_at.desc(), PlanningNote.id.desc()
        )
        .limit(NEWEST_NOTES)
    )
    return tuple(NoteEntry(n.title, n.noted_on, _excerpt(n.body)) for n in rows)


def _stand(
    db: Session, ctx: GroupContext, project_id: uuid.UUID, since: datetime | None
) -> ProjectStand | None:
    """Reads the state of a project for the minutes.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project_id: The project.
    :param since: Moment of the previous meeting that linked the project, ``None`` for none.
    :return: The state; ``None`` for a project that is gone or belongs to another group.
    """
    project = db.get(PlanningProject, project_id)
    if project is None or project.group_id != ctx.group.id:
        return None
    done_count, task_count, done_tasks, open_tasks, open_total = _tasks(db, project, since)
    reached, upcoming = _milestones(db, project, since)
    return ProjectStand(
        project_id=project.id,
        name=project.name,
        status=project.status.value,
        status_label=shown(PROJECT_STATUS_LABELS[project.status]),
        since=since,
        checklists=_checklists(db, project, since),
        tasks_done=done_count,
        tasks_total=task_count,
        done_tasks=done_tasks,
        open_tasks=open_tasks,
        open_tasks_total=open_total,
        reached_milestones=reached,
        next_milestones=upcoming,
        notes=_notes(db, project),
    )


PROJECT_LINKS = ProjectLinkProvider(
    kind=PROJECT_KIND,
    permission=READ,
    search=_search,
    describe=_describe,
    stand=_stand,
)


def committee_of(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> list[ProjectDiscussion]:
    """Lists where the minutes of the committee dealt with a project.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, of the group.
    :return: The places, the newest meeting first; empty while the committee is off or the member
        may not read it. Confidential items are never in it.
    """
    # Imported here: the service needs the module registry, which imports this module first
    from tutti.project_links.service import discussions

    return discussions(db, ctx, project.id)


def committee_places(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> list[ProjectDiscussion] | None:
    """Lists where the committee dealt with a project, for the page of the project.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, of the group.
    :return: The places like ``committee_of``; ``None`` while the committee is off or the member
        may not read it, so the page leaves the section out.
    """
    from tutti.project_links.service import discussions_visible

    if not discussions_visible(ctx):
        return None
    return committee_of(db, ctx, project)


def committee_letters(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> list[ProjectLetter] | None:
    """Lists the letters of the committee for a project, for its documents (#1433).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, of the group.
    :return: The letters, drafts first; ``None`` while the committee is off or the member may not
        read it.
    """
    from tutti.project_links.service import letters_of

    return letters_of(db, ctx, project.id)
