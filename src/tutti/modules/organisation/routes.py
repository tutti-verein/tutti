# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the organisation module below ``/g/{slug}/organisation``.

The start page shows the projects that are not over yet (#441, #443). The list of projects
searches and filters by kind and status; the project page shows head, progress and the next
milestone, the milestones with their state and open tasks (#445, routes in
``milestone_routes``) and the tasks by work package with their filters (#444; the task routes live
in ``task_routes``) and the checklists with their progress (#447, routes in ``checklist_routes``).
Notes, the review, documents and contacts (#449, routes in ``note_routes``, ``document_routes``
and ``contact_routes``) close the page with a link to the schedule (#446, ``timeline_routes``).
Material reserved in the inventory and the setlists of the concert (#453, routes in
``link_routes``) show only while those modules are on and the user may read them.
The start page shows the projects that are not over yet as a Gantt chart too, one row each, and
above them the figures, the member's own open tasks and below them the charts of the module (#450).
Reading needs the read permission of the module (checked by the registry), creating, changing,
finishing, cancelling, deleting and the history need ``organisation.schreiben``.
A project of another group answers 404.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.forms import read_optional_day
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import (
    FeedbackStatus,
    PlanningProject,
    PlanningTemplate,
    ProjectKind,
    ProjectStatus,
)
from tutti.modules.organisation.access import (
    CASH,
    HELPERS,
    OWN,
    SHIFTS,
    TEMPLATES,
    WRITE,
    OrganisationWriteAccess,
)
from tutti.modules.organisation.bring import bring_summary
from tutti.modules.organisation.cash import registers_of
from tutti.modules.organisation.checklists import checklists
from tutti.modules.organisation.checklists import progress_of as checklist_progress
from tutti.modules.organisation.committee_links import committee_letters, committee_places
from tutti.modules.organisation.contacts import contacts, may_see_details, project_links
from tutti.modules.organisation.documents import KIND_LABELS, documents, task_titles
from tutti.modules.organisation.drink_copies import articles_of
from tutti.modules.organisation.feedback import count_feedback, may_evaluate
from tutti.modules.organisation.gantt import gantt, legend
from tutti.modules.organisation.helpers import request_figures
from tutti.modules.organisation.history import project_history_kind
from tutti.modules.organisation.milestones import MILESTONE_STATE_LABELS, project_milestones
from tutti.modules.organisation.mine import MINE_PATH, my_open_tasks
from tutti.modules.organisation.module_links import (
    reference_kinds,
    reference_rows,
    reservable_kinds,
    reservation_rows,
)
from tutti.modules.organisation.notes import notes, review_of
from tutti.modules.organisation.plan_templates import template_in_group
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import (
    CLOSED_STATUSES,
    MAX_NOTE,
    OWN_TASK_STATUSES,
    PROJECT_KIND,
    PROJECT_KIND_LABELS,
    PROJECT_STATUS_LABELS,
    STATUS_FILTERS,
    TASK_PRIORITY_LABELS,
    TASK_STATUS_FILTERS,
    TASK_STATUS_LABELS,
    Person,
    PlanningError,
    ProjectValues,
    create_project,
    delete_project,
    member_choices,
    next_milestones,
    packages,
    progress_of,
    project_in_group,
    project_rows,
    set_project_status,
    update_project,
)
from tutti.modules.organisation.shifts import DAY_KIND_LABELS, shift_summary
from tutti.modules.organisation.tasks import task_board, task_filter
from tutti.modules.organisation.timeline import TimelineRow, overview
from tutti.project_links.service import budget_access, project_costs
from tutti.stats.overview import overview_charts, overview_figures
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Projects the start page shows at most
START_PAGE_PROJECTS = 5
# Own open tasks the start page shows at most (#450), the rest is under "Meine Aufgaben"
START_PAGE_TASKS = 5


class ProjectForm(SeenForm):
    """Fields of the form of a project, as text; ``to_values`` checks and converts them."""

    QUICK = ("status", "closed_on")

    name: str = ""
    kind: str = ProjectKind.EVENT.value
    description: str = ""
    location: str = ""
    starts_on: str = ""
    ends_on: str = ""
    event_starts_on: str = ""
    event_ends_on: str = ""
    status: str = ProjectStatus.DRAFT.value
    closed_on: str = ""
    lead_membership_id: str = ""
    lead_name: str = ""


class StatusForm(BaseModel):
    """A new status, with the day of finishing or cancelling."""

    status: str = ""
    closed_on: str = ""


def _day(value: str, field: str) -> date | None:
    """Reads a day of a date input.

    :param value: Text of the input, ``YYYY-MM-DD`` or empty.
    :param field: Name of the field, for the message.
    :return: The day, ``None`` for an empty input.
    :raises PlanningError: for a text that is no day.
    """
    return read_optional_day(value, PlanningError(_("Bitte ein gültiges Datum eingeben."), field))


def _choice[T: (ProjectKind, ProjectStatus)](kind: type[T], value: str, field: str) -> T:
    """Reads a value of a selection.

    :param kind: The enum of the selection.
    :param value: Value sent.
    :param field: Name of the field, for the message.
    :return: The member of the enum.
    :raises PlanningError: for a value the selection does not offer.
    """
    try:
        return kind(value)
    except ValueError:
        raise PlanningError(_("Bitte einen Eintrag der Liste wählen."), field) from None


def _membership_id(value: str) -> uuid.UUID | None:
    """Reads the chosen member of the lead.

    :param value: Id of the membership or empty.
    :return: The id, ``None`` for none.
    :raises PlanningError: for a text that is no id.
    """
    if not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        raise PlanningError(_("Bitte ein Mitglied der Liste wählen."), "lead") from None


def to_values(form: ProjectForm) -> ProjectValues:
    """Turns the sent form into values for the service.

    :param form: The sent form.
    :return: The values; the service checks the rules.
    :raises PlanningError: for a field that cannot be read.
    """
    status = _choice(ProjectStatus, form.status, "status")
    return ProjectValues(
        name=form.name,
        kind=_choice(ProjectKind, form.kind, "kind"),
        description=form.description,
        location=form.location,
        starts_on=_day(form.starts_on, "starts_on"),
        ends_on=_day(form.ends_on, "ends_on"),
        event_starts_on=_day(form.event_starts_on, "event_starts_on"),
        event_ends_on=_day(form.event_ends_on, "event_ends_on"),
        status=status,
        # The form keeps the day of a closed project; reopening it there drops the day
        closed_on=_day(form.closed_on, "closed_on") if status in CLOSED_STATUSES else None,
        lead=Person(membership_id=_membership_id(form.lead_membership_id), name=form.lead_name),
    )


def project_path(ctx: GroupAccess, project: PlanningProject) -> str:
    """Builds the path of a project page.

    :param ctx: Group context.
    :param project: The project.
    :return: ``/g/<slug>/organisation/projects/<id>``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project.id}"


def get_project(project_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningProject:
    """Loads the project of the path from the group.

    :param project_id: Id from the path.
    :param ctx: Group context; the registry checked the read permission.
    :param db: Database session of the request.
    :return: The project.
    :raises HTTPException: 404 for a project of another group.
    """
    try:
        return project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise not_found() from None


ProjectByPath = Annotated[PlanningProject, Depends(get_project)]


def row_context(ctx: GroupContext) -> dict[str, object]:
    """Gives what the partial of a task row needs besides the task (#444).

    :param ctx: Group context of the request.
    :return: Labels, permissions, the member's own membership and the statuses they may set.
    """
    return {
        "task_status_labels": {key.value: label for key, label in TASK_STATUS_LABELS.items()},
        "task_priority_labels": {key.value: label for key, label in TASK_PRIORITY_LABELS.items()},
        "can_write": ctx.can(WRITE),
        # Ticking off one's own tasks needs a membership, an app admin without one has none
        "own_membership_id": ctx.membership.id if ctx.is_member and ctx.can(OWN) else None,
        "org_base": f"/g/{ctx.group.slug}/organisation",
        "max_note": MAX_NOTE,
        "own_statuses": [value.value for value in OWN_TASK_STATUSES],
    }


def _labels() -> dict[str, object]:
    """Gives the German names of kinds and statuses for the templates.

    :return: Labels by enum value.
    """
    return {
        "kind_labels": {kind.value: label for kind, label in PROJECT_KIND_LABELS.items()},
        "status_labels": {key.value: label for key, label in PROJECT_STATUS_LABELS.items()},
        "closed_statuses": [status.value for status in CLOSED_STATUSES],
    }


def render_form(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    form: ProjectForm,
    project: PlanningProject | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to create or change a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param form: Values to show.
    :param project: The project being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = f"/g/{ctx.group.slug}/organisation/projects"
    return templates.TemplateResponse(
        request,
        "organisation/project_form.html",
        {
            "ctx": ctx,
            "project": project,
            "values": form,
            "errors": errors or {},
            "members": member_choices(db, ctx.group),
            "action": project_path(ctx, project) if project else base,
            "back": project_path(ctx, project) if project else base,
            **_labels(),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


def form_of(project: PlanningProject) -> ProjectForm:
    """Fills the form with the values of a project.

    :param project: The project.
    :return: The form.
    """

    def text(day: date | None) -> str:
        """Writes a day for a date input.

        :param day: The day or ``None``.
        :return: ``YYYY-MM-DD`` or empty.
        """
        return day.isoformat() if day else ""

    return ProjectForm(
        name=project.name,
        kind=project.kind.value,
        description=project.description or "",
        location=project.location or "",
        starts_on=text(project.starts_on),
        ends_on=text(project.ends_on),
        event_starts_on=text(project.event_starts_on),
        event_ends_on=text(project.event_ends_on),
        status=project.status.value,
        closed_on=text(project.closed_on),
        lead_membership_id=str(project.lead_membership_id or ""),
        lead_name="" if project.lead_membership_id else project.lead_name or "",
    )


@router.get("", response_class=HTMLResponse)
def organisation_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the start page of the organisation module: what is coming and what is overdue.

    On top the current figures of the module (#450), then the member's own open tasks (only with
    ``organisation.eigene`` and a membership), the cards of the next projects with progress and
    next milestone, the overview of all of them as a Gantt chart, one row per project (#446),
    once one of them has a day, and the charts of due and finished tasks.

    :param request: Current request.
    :param ctx: Group context; the registry has checked the module switch and the read permission.
    :param db: Database session of the request.
    :return: Rendered page, an empty state until projects exist.
    """
    mine = my_open_tasks(db, ctx) if ctx.can(OWN) else []
    rows = project_rows(db, ctx.group)
    paths = {row.project.id: project_path(ctx, row.project) for row in rows}
    projects_overview = overview(rows)

    def overview_href(row: TimelineRow) -> str | None:
        """Gives the page of a project in the overview.

        :param row: The row of the project.
        :return: Path of the project page.
        """
        return paths.get(row.id)

    return templates.TemplateResponse(
        request,
        "organisation/index.html",
        {
            "ctx": ctx,
            "rows": rows[:START_PAGE_PROJECTS],
            "more": max(len(rows) - START_PAGE_PROJECTS, 0),
            "list_path": f"/g/{ctx.group.slug}/organisation/projects",
            "paths": paths,
            "overview": projects_overview,
            "overview_chart": gantt(
                projects_overview,
                overview_href,
                prefix="overview",
                label=_("Laufende und geplante Projekte über der Zeit"),
            ),
            "overview_legend": legend("overview", overview=True),
            "overview_href": overview_href,
            "figures": overview_figures(db, ctx, "organisation"),
            "charts": overview_charts(db, ctx, "organisation"),
            "my_tasks": mine[:START_PAGE_TASKS],
            "my_tasks_more": max(len(mine) - START_PAGE_TASKS, 0),
            "mine_path": f"/g/{ctx.group.slug}{MINE_PATH}",
            **_labels(),
        },
    )


@router.get("/projects", response_class=HTMLResponse)
def list_projects(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    q: Annotated[str, Query(max_length=200)] = "",
    kind: Annotated[str, Query(max_length=16)] = "",
    show: Annotated[str, Query(max_length=16)] = "",
) -> HTMLResponse:
    """Lists the projects of the group, searched and filtered.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param q: Search in name, place and description.
    :param kind: ``event``, ``project`` or empty for both; anything else counts as empty.
    :param show: Status filter, a key of ``STATUS_FILTERS``; anything else shows current ones.
    :return: The page.
    """
    chosen_kind = kind if kind in {value.value for value in ProjectKind} else ""
    shown = show if show in STATUS_FILTERS else ""
    rows = project_rows(
        db, ctx.group, text=q, kind=ProjectKind(chosen_kind) if chosen_kind else None, show=shown
    )
    return templates.TemplateResponse(
        request,
        "organisation/projects.html",
        {
            "ctx": ctx,
            "rows": rows,
            "paths": {row.project.id: project_path(ctx, row.project) for row in rows},
            "q": q,
            "kind": chosen_kind,
            "show": shown,
            "status_filters": STATUS_FILTERS,
            "can_write": ctx.can(WRITE),
            # Planning from a template (#448) needs both rights
            "can_use_templates": ctx.can(WRITE) and ctx.can(TEMPLATES),
            **_labels(),
        },
    )


@router.get("/projects/new", response_class=HTMLResponse)
def new_project(request: Request, ctx: OrganisationWriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the empty form for a new project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :return: The page.
    """
    return render_form(request, ctx, db, ProjectForm())


@router.post("/projects", response_model=None)
def create_project_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    form: Annotated[ProjectForm, Form()],
) -> Response:
    """Creates a project and opens its page.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the project page, or the form with the error at its field.
    """
    try:
        project = create_project(db, ctx.group, to_values(form))
    except PlanningError as error:
        db.rollback()
        return render_form(request, ctx, db, form, errors={error.field or "name": str(error)})
    db.commit()
    flash(request, _("Projekt „{name}“ angelegt.").format(name=project.name))
    return redirect_to(project_path(ctx, project))


@router.get("/projects/{project_id}", response_class=HTMLResponse)
def show_project(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    project: ProjectByPath,
    person: Annotated[str, Query(max_length=250)] = "",
    task_status: Annotated[str, Query(alias="status", max_length=16)] = "",
    overdue: Annotated[bool, Query()] = False,
) -> HTMLResponse:
    """Shows the page of a project: head, progress, milestones (#445), tasks and checklists (#447).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param person: Only the tasks of this person (``tasks.person_key``).
    :param task_status: Only tasks of this status filter (``TASK_STATUS_FILTERS``).
    :param overdue: Only tasks past their due day.
    :return: The page.
    """
    base = project_path(ctx, project)
    can_write = ctx.can(WRITE)
    chosen = task_filter(person, task_status, overdue)
    project_checklists = checklists(db, project)
    package_names = {each.id: each.name for each in packages(db, project)}
    project_documents = documents(db, project, ctx)
    return templates.TemplateResponse(
        request,
        "organisation/project.html",
        {
            "ctx": ctx,
            "project": project,
            "progress": progress_of(db, [project.id]).get(project.id),
            "next_milestone": next_milestones(db, [project.id]).get(project.id),
            "origin": _origin(db, ctx, project),
            # Template the project was planned from (#448), only while it exists
            "origin_template": _origin_template(db, ctx, project),
            "base": base,
            "list_path": f"/g/{ctx.group.slug}/organisation/projects",
            "can_write": can_write,
            "can_templates": ctx.can(TEMPLATES),
            # Feedback of the event (#620): every reader notes entries, evaluators see the new ones
            "feedback_new": (
                count_feedback(db, project)[FeedbackStatus.NEW]
                if may_evaluate(ctx, project)
                else None
            ),
            "history_url": f"{base}/history" if can_write else None,
            "statuses": [value.value for value in ProjectStatus],
            "board": task_board(db, ctx.group, project, chosen),
            "milestones": project_milestones(db, project),
            # Checklists with their progress (#447)
            "checklists": project_checklists,
            "checklist_progress": checklist_progress(db, [each.id for each in project_checklists]),
            "package_names": package_names,
            # Notes, documents, contacts and the review (#449)
            "notes": notes(db, project),
            "documents": project_documents,
            "document_kind_labels": {kind.value: label for kind, label in KIND_LABELS.items()},
            "task_names": dict(task_titles(db, project)),
            "contact_links": project_links(db, project),
            "contact_choices": contacts(db, ctx.group) if can_write else [],
            "show_contact_details": may_see_details(ctx.permissions),
            "review": review_of(db, project),
            # Figures of the requests of helpers (#542), only for those who maintain the card index
            "helper_figures": request_figures(db, project) if ctx.can(HELPERS) else None,
            # Figures of the shift plan (#541) for every reader, None without a plan
            "shift_summary": shift_summary(db, ctx.group, project),
            "can_shifts": ctx.can(SHIFTS),
            "shift_day_kinds": {key.value: label for key, label in DAY_KIND_LABELS.items()},
            # List to bring (#544): days with categories and their figures, None without any
            "bring_summary": bring_summary(db, ctx.group, project),
            "can_helpers": ctx.can(HELPERS),
            # Material reserved in the inventory and setlists of the score archive (#453); None
            # while that module is off or not readable, the section is left out then
            "reservations": reservation_rows(db, ctx, project) if reservable_kinds(ctx) else None,
            "references": reference_rows(db, ctx, project) if reference_kinds(ctx) else None,
            # Where the committee dealt with the project (#772); None while the committee is off or
            # not readable for the member, the section is left out then
            "committee_places": committee_places(db, ctx, project),
            # Its letters for the project (#1433), None in the same cases
            "committee_letters": committee_letters(db, ctx, project),
            # Cash registers (#698): all with organisation.kasse, else those the member works at
            "cash_registers": registers_of(db, ctx, project),
            "can_cash": ctx.can(CASH),
            # Articles of the drinks (#1005), shown with the same right
            "drink_articles": len(articles_of(db, project)) if ctx.can(CASH) else 0,
            # Whether the project is a cost center (#693); None while no group keeps the books
            "costs": _cost_center(db, ctx, project),
            **_budget(db, ctx, project),
            "milestone_state_labels": {
                key.value: label for key, label in MILESTONE_STATE_LABELS.items()
            },
            "task_filter": chosen,
            "task_status_filters": TASK_STATUS_FILTERS,
            "view": "project",
            **_labels(),
            **row_context(ctx),
        },
    )


def _cost_center(
    db: DbSession, ctx: GroupAccess, project: PlanningProject
) -> dict[str, str | None] | None:
    """Reads whether the project is a cost center of the bookkeeping (#693).

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: ``code`` of the cost center, ``None`` in it without one; ``None`` instead of the whole
        while no group of the club has the bookkeeping on.
    """
    costs = project_costs(db, ctx.group)
    return {"code": costs.code(db, project)} if costs is not None else None


def _budget(db: DbSession, ctx: GroupAccess, project: PlanningProject) -> dict[str, object]:
    """Reads what the project was planned to cost and what it costs (#701).

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: ``budget`` with the sums and ``budget_url`` with the page to plan them; ``None`` as
        the budget while the member may not see it or the project is no cost center.
    """
    access = budget_access(db, ctx)
    if access is None:
        return {"budget": None, "budget_url": ""}
    return {"budget": access.costs.budget(db, project), "budget_url": access.plan_url}


def _origin(db: DbSession, ctx: GroupAccess, project: PlanningProject) -> PlanningProject | None:
    """Loads the project this one was copied from, only from the same group.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: The origin, ``None`` without one or when it is gone.
    """
    if project.origin_project_id is None:
        return None
    try:
        return project_in_group(db, ctx.group, project.origin_project_id)
    except LookupError:
        return None


def _origin_template(
    db: DbSession, ctx: GroupAccess, project: PlanningProject
) -> PlanningTemplate | None:
    """Loads the template a project was planned from (#448), only from the same group.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :return: The template, ``None`` without one or when it is gone.
    """
    if project.origin_template_id is None:
        return None
    try:
        return template_in_group(db, ctx.group, project.origin_template_id)
    except LookupError:
        return None


@router.get("/projects/{project_id}/edit", response_class=HTMLResponse)
def edit_project(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form of a project with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The page.
    """
    return render_form(request, ctx, db, form_of(project).stamped(), project)


@router.post("/projects/{project_id}", response_model=None)
def update_project_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ProjectForm, Form()],
) -> Response:
    """Saves the changed form of a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the project page, or the form with the error at its field.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: form_of(project))
        update_project(db, ctx.group, project, to_values(form))
    except PlanningError as error:
        db.rollback()
        project = get_project(project.id, ctx, db)
        return render_form(
            request, ctx, db, form, project, errors={error.field or "name": str(error)}
        )
    db.commit()
    flash(request, _("Projekt gespeichert."))
    return redirect_to(project_path(ctx, project))


@router.post("/projects/{project_id}/status", response_model=None)
def project_status_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[StatusForm, Form()],
) -> Response:
    """Finishes, cancels or reopens a project, or moves it to another status.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param form: The new status and, for finishing and cancelling, the day.
    :return: Redirect to the project page, after finishing or cancelling to its review (#449);
        an error comes as a message.
    """
    try:
        set_project_status(
            db,
            project,
            _choice(ProjectStatus, form.status, "status"),
            _day(form.closed_on, "closed_on"),
        )
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(project_path(ctx, project))
    db.commit()
    flash(request, _("Status: {status}.").format(status=PROJECT_STATUS_LABELS[project.status]))
    # A finished or cancelled project asks for its review next (#449)
    anchor = "#rueckblick" if project.status in CLOSED_STATUSES else ""
    return redirect_to(f"{project_path(ctx, project)}{anchor}")


@router.post("/projects/{project_id}/delete", response_model=None)
def delete_project_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, project: ProjectByPath
) -> Response:
    """Deletes a project entered by mistake, with everything in it and its history.

    The page asks before it sends the form (``data-confirm``).

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: Redirect to the list, back to the project when it has cash registers and the member
        may not delete them (#698).
    """
    name = project.name
    store = file_store(request.app.state.settings)
    try:
        delete_project(db, project, store, with_cash=ctx.can(CASH))
    except PermissionError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(project_path(ctx, project))
    db.commit()
    flash(request, _("Projekt „{name}“ gelöscht.").format(name=name))
    return redirect_to(f"/g/{ctx.group.slug}/organisation/projects")


@router.get("/projects/{project_id}/history", response_class=HTMLResponse)
def project_history(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a project, newest first.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        project_history_kind(db, ctx, project),
        project.id,
        url=f"{project_path(ctx, project)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/projects/{project_id}/history", response_model=None)
def add_project_correction(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> Response:
    """Adds a correction to the history of a project; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param note: Text of the correction.
    :return: Redirect to the project page.
    """
    kind = history_kind_for(ctx, PROJECT_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, project.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{project_path(ctx, project)}#verlauf")
