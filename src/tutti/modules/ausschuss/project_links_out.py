# SPDX-License-Identifier: AGPL-3.0-or-later
"""Answers of the API for the projects linked to agenda items and decisions (#772).

Kept apart from the routes (``project_links_api``) because the agenda item of a meeting carries its
links (``meetings_api``), and the routes in turn use the item. ``link_out`` turns a link as the
reader may see it (``project_links.views``) into the answer: without ``organisation.lesen`` it has
no title, no project and no kept state.
"""

import uuid
from datetime import date, datetime

from pydantic import Field, ValidationError

from tutti.api.models import OptionalText, ResponseModel
from tutti.models import ProjectStatus
from tutti.modules.ausschuss.project_links import LinkView


class LinkableProjectOut(ResponseModel):
    """A project of the organisation the minutes can link."""

    id: uuid.UUID
    name: str
    status: ProjectStatus = Field(
        description="`draft`, `planning`, `running`, `done` or `cancelled`"
    )
    status_label: str = Field(description="Translated name of the status")
    detail: str = Field(description="Kind and day of the event, e.g. `Veranstaltung · 12.06.2027`")
    path: str = Field(description="Page of the project below `/g/{slug}` of the web app")


class ChecklistStandOut(ResponseModel):
    """How far a checklist of the project is."""

    name: str
    checked: int = Field(description="Items ticked off")
    total: int = Field(description="All items")
    newly_checked: list[str] = Field(
        description="Titles ticked off since the previous meeting that linked the project"
    )


class TaskEntryOut(ResponseModel):
    """A task of the project, without the person in charge."""

    title: str
    due_on: date | None
    done_on: date | None = Field(description="Local day it was done, `null` for an open task")


class MilestoneEntryOut(ResponseModel):
    """A milestone of the project."""

    name: str
    due_on: date
    reached_on: date | None


class NoteEntryOut(ResponseModel):
    """A note of the project, cut short."""

    title: str
    noted_on: date
    excerpt: OptionalText = Field(
        description="The first characters of the text, `null` without text"
    )


class ProjectStandOut(ResponseModel):
    """The state of a project as the minutes take it over; never helpers, shifts or contacts."""

    project_id: uuid.UUID
    name: str
    status: ProjectStatus
    status_label: str
    since: datetime | None = Field(
        description="Moment of the previous meeting that linked the project; `null` without one, "
        'then the parts "since" are empty'
    )
    checklists: list[ChecklistStandOut]
    tasks_done: int = Field(description="Tasks done; dropped tasks do not count")
    tasks_total: int = Field(description="Tasks that count")
    done_tasks: list[TaskEntryOut] = Field(description="Tasks done since `since`")
    open_tasks: list[TaskEntryOut] = Field(description="Open tasks, the next due first, at most 15")
    open_tasks_total: int = Field(description="All open tasks, also those not listed")
    reached_milestones: list[MilestoneEntryOut] = Field(
        description="Milestones reached on or after the day of `since`"
    )
    next_milestones: list[MilestoneEntryOut] = Field(description="The next three open milestones")
    notes: list[NoteEntryOut] = Field(description="The newest three notes")


class CommitteeProjectLinkOut(ResponseModel):
    """A project an agenda item or a decision is linked to."""

    id: uuid.UUID = Field(description="Id of the link (for `…/links/{link_id}`)")
    kind: str = Field(description="`organisation.project`")
    project_id: uuid.UUID | None = Field(
        description="Id of the project; `null` for a reader without `organisation.lesen`"
    )
    label: str = Field(
        description="Name of the project now, the name kept when it was linked for a deleted "
        "project, `Verknüpftes Projekt` for a reader without `organisation.lesen`"
    )
    visible: bool = Field(description="`false` when the reader may not see into the organisation")
    gone: bool = Field(description="The project was deleted; the link stays")
    status: ProjectStatus | None = Field(
        description="Status of the project; `null` when not `visible`/gone"
    )
    status_label: str | None
    detail: str | None
    path: str | None = Field(
        description="Page of the project below `/g/{slug}`, `null` like `status`"
    )
    taken_at: datetime | None = Field(description="When the state was taken over, `null` if never")
    adopted: ProjectStandOut | None = Field(
        description="The state taken over (the parts chosen), kept with the minutes; `null` if "
        "never or for a reader without `organisation.lesen`"
    )
    created_at: datetime


def _adopted_of(snapshot: dict | None) -> ProjectStandOut | None:
    """Reads the state kept with a link, as far as it can be read.

    :param snapshot: ``status_snapshot`` of the link; may come from an import and have any layout.
    :return: The state; ``None`` without one or for a layout that cannot be read, so one broken
        entry never fails the answer that lists it.
    """
    if not snapshot:
        return None
    try:
        return ProjectStandOut.model_validate(snapshot)
    except ValidationError:
        return None


def link_out(view: LinkView) -> CommitteeProjectLinkOut:
    """Converts a link as the reader may see it.

    :param view: The link with what the reader may know of the project.
    :return: The answer; without the right to see into the organisation it carries no title,
        project or kept state.
    """
    link = view.link
    shown = view.shown
    project = view.project
    adopted = _adopted_of(getattr(link, "status_snapshot", None)) if shown else None
    return CommitteeProjectLinkOut(
        id=link.id,
        kind=link.kind,
        project_id=link.ref_id if shown else None,
        label=view.label,
        visible=shown,
        gone=view.gone,
        status=project.status if project else None,
        status_label=project.status_label if project else None,
        detail=project.detail if project else None,
        path=project.path if project else None,
        taken_at=getattr(link, "taken_at", None) if shown else None,
        adopted=adopted,
        created_at=link.created_at,
    )
