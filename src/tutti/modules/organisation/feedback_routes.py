# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the feedback of an event (#620) below ``/g/{slug}/organisation``.

During the event an entry must be saved in seconds on a phone: the page of a project opens with
one text field that has the focus, Enter saves (Shift+Enter starts a new line), htmx puts the new
entry on top of the list and empties the field without leaving the page; without JavaScript the
form is a plain POST with a redirect back. Category, importance, links to a work package, task or
shift, photos and deleting are on the page "Ergänzen" of an entry.

Whoever evaluates the project (``feedback.may_evaluate``: ``organisation.feedback`` or its lead)
sees all entries with filters, search and order, sets the status in the row, merges entries that
say the same, exports the list as CSV and PDF and turns an entry marked "übernehmen" into a change
of its template, previewed first and written only by somebody with ``organisation.vorlagen``.
Everybody else sees and changes only their own entries.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the module is on, ``OrganisationFeedbackAccess`` lets through the read permission or the own
tasks, and every route then loads the project (``project_in_group``) and checks
``feedback.may_capture``; without it, for another group's project and for an entry the member may
not see the answer is 404 like an unknown id. Evaluating without the right answers 403.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi import status as http_status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from tutti.access import GroupContext
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.clock import today
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.account_export import csv_bytes
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import (
    FeedbackCategory,
    FeedbackImportance,
    FeedbackStatus,
    PlanningAttachment,
    PlanningFeedback,
    PlanningProject,
    PlanningTemplate,
)
from tutti.modules.organisation.access import READ, TEMPLATES, OrganisationFeedbackAccess
from tutti.modules.organisation.blueprint import Blueprint, describe_offset, read_template
from tutti.modules.organisation.document_routes import FILE_HEADERS
from tutti.modules.organisation.documents import file_key, preview_key
from tutti.modules.organisation.feedback import (
    CATEGORY_LABELS,
    CHANGE_KIND_LABELS,
    IMPORTANCE_LABELS,
    MAX_TEXT,
    PHASE_LABELS,
    SORTS,
    STATUS_LABELS,
    UNSET,
    ChangeKind,
    ChangePreview,
    ExportRow,
    FeedbackChange,
    FeedbackFilter,
    FeedbackRow,
    TemplateChange,
    add_feedback_photo,
    apply_template_change,
    authors,
    change_summary,
    check_links,
    create_feedback,
    delete_feedback,
    export_rows,
    feedback_in_group,
    feedback_rows,
    link_choices,
    link_names,
    may_capture,
    may_change,
    may_evaluate,
    may_see,
    merge_feedback,
    photo_of,
    photos_of,
    preview_template_change,
    target_template,
    template_choices,
    unmerge_feedback,
    update_feedback,
)
from tutti.modules.organisation.feedback_pdf import FeedbackPrint, render_feedback
from tutti.modules.organisation.list_filter import FilterOption, FilterSelect, ListFilter
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError, project_in_group
from tutti.modules.organisation.task_routes import _time, _uuid, is_htmx
from tutti.modules.organisation.template_routes import OFFSET_HINT, _int
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Order choices of the list, in the order of ``feedback.SORTS``
SORT_LABELS = {
    "newest": _l("Neueste zuerst"),
    "oldest": _l("Älteste zuerst"),
    "category": _l("Nach Kategorie"),
    "status": _l("Nach Status"),
    "importance": _l("Nach Wichtigkeit"),
}
# Columns of the CSV export; like every export they stay German whatever the page language
CSV_HEADERS = [
    "Zeitpunkt",
    "Phase",
    "Verfasser",
    "Kategorie",
    "Wichtigkeit",
    "Status",
    "Text",
    "Verknüpfung",
    "In Vorlage übernommen",
]
# Badge colour per status
STATUS_CLASSES = {
    FeedbackStatus.NEW: "nw-badge-accent",
    FeedbackStatus.ADOPT: "nw-badge-warn",
    FeedbackStatus.LATER: "nw-badge-muted",
    FeedbackStatus.REJECTED: "nw-badge-muted",
    FeedbackStatus.DONE: "nw-badge-ok",
}


@dataclass(frozen=True)
class EntryInProject:
    """A feedback entry of the path with its project.

    :param entry: The entry.
    :param project: Its project.
    """

    entry: PlanningFeedback
    project: PlanningProject


def get_feedback_project(
    project_id: uuid.UUID, ctx: OrganisationFeedbackAccess, db: DbSession
) -> PlanningProject:
    """Loads the project of the path if the member may note feedback in it.

    :param project_id: Id from the path.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :return: The project.
    :raises HTTPException: 404 for a project of another group or one the member does not work in.
    """
    try:
        project = project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise not_found() from None
    if not may_capture(db, ctx, project):
        raise not_found()
    return project


def get_entry(
    feedback_id: uuid.UUID, ctx: OrganisationFeedbackAccess, db: DbSession
) -> EntryInProject:
    """Loads the entry of the path if the member may see it.

    :param feedback_id: Id from the path.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :return: The entry with its project.
    :raises HTTPException: 404 for an entry of another group, of a project the member may not note
        feedback in, or of another author for a member who does not evaluate.
    """
    try:
        entry = feedback_in_group(db, ctx.group, feedback_id)
        project = project_in_group(db, ctx.group, entry.project_id)
    except LookupError:
        raise not_found() from None
    if not may_capture(db, ctx, project) or not may_see(ctx, project, entry):
        raise not_found()
    return EntryInProject(entry, project)


FeedbackProjectByPath = Annotated[PlanningProject, Depends(get_feedback_project)]
EntryByPath = Annotated[EntryInProject, Depends(get_entry)]


def require_evaluate(ctx: GroupContext, project: PlanningProject) -> None:
    """Refuses members who do not evaluate the feedback of the project.

    :param ctx: Group context of the request.
    :param project: The project.
    :raises HTTPException: 403 without ``organisation.feedback`` and not lead of the project.
    """
    if not may_evaluate(ctx, project):
        raise HTTPException(http_status.HTTP_403_FORBIDDEN)


def feedback_path(ctx: GroupContext, project: PlanningProject) -> str:
    """Builds the path of the feedback page of a project.

    :param ctx: Group context.
    :param project: The project.
    :return: ``/g/<slug>/organisation/projects/<id>/feedback``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project.id}/feedback"


def entry_anchor(ctx: GroupContext, project: PlanningProject, entry: PlanningFeedback) -> str:
    """Builds the path of an entry in the list of its project.

    :param ctx: Group context.
    :param project: The project.
    :param entry: The entry; a merged one points to the entry it hangs at.
    :return: Path with the anchor of the row.
    """
    shown = entry.merged_into_id or entry.id
    return f"{feedback_path(ctx, project)}#feedback-{shown}"


def _labels() -> dict[str, object]:
    """Gives the names of categories, statuses, phases and importances for the templates.

    :return: Labels by enum value.
    """
    return {
        "category_labels": {key.value: label for key, label in CATEGORY_LABELS.items()},
        "status_labels": {key.value: label for key, label in STATUS_LABELS.items()},
        "phase_labels": {key.value: label for key, label in PHASE_LABELS.items()},
        "importance_labels": {key.value: label for key, label in IMPORTANCE_LABELS.items()},
        "status_classes": {key.value: value for key, value in STATUS_CLASSES.items()},
    }


def row_context(db: DbSession, ctx: GroupContext, project: PlanningProject) -> dict[str, object]:
    """Gives what the partial of an entry needs besides the row.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project.
    :return: Labels, rights, names of the links and paths.
    """
    return {
        "ctx": ctx,
        "project": project,
        "can_evaluate": may_evaluate(ctx, project),
        "link_names": link_names(db, project),
        "org_base": f"/g/{ctx.group.slug}/organisation",
        "base": feedback_path(ctx, project),
        "statuses": [value.value for value in FeedbackStatus],
        "change_summary": change_summary,
        **_labels(),
    }


def _form_context(text: str = "", error: str | None = None) -> dict[str, object]:
    """Gives the values of the quick entry form: text, error and a fresh id for a double send.

    :param text: Text to show again after an error.
    :param error: Message at the field.
    :return: Values for ``_feedback_form.html``.
    """
    return {
        "text": text,
        "error": error,
        "client_id": str(uuid.uuid4()),
        "max_text": MAX_TEXT,
    }


def _filters(
    category: str, author: str, status: str, q: str, sort: str
) -> tuple[FeedbackFilter, dict[str, str]]:
    """Reads the filter of the list from the query; unknown values are left out.

    :param category: Category value or ``none``.
    :param author: Account id.
    :param status: Status value.
    :param q: Words of the search.
    :param sort: One of ``SORTS``.
    :return: The filter and the applied values as text (for the form).
    """
    chosen_category: FeedbackCategory | str | None = None
    if category == "none":
        chosen_category = "none"
    elif category in {each.value for each in FeedbackCategory}:
        chosen_category = FeedbackCategory(category)
    try:
        author_id = uuid.UUID(author) if author else None
    except ValueError:
        author_id = None
    chosen_status = (
        FeedbackStatus(status) if status in {each.value for each in FeedbackStatus} else None
    )
    chosen_sort = sort if sort in SORTS else "newest"
    applied = {
        "category": str(chosen_category or ""),
        "author": str(author_id or ""),
        "status": chosen_status.value if chosen_status else "",
        "sort": chosen_sort,
    }
    return (
        FeedbackFilter(
            category=chosen_category,
            author_id=author_id,
            status=chosen_status,
            query=q.strip() or None,
            sort=chosen_sort,
        ),
        applied,
    )


def _visible_rows(
    db: DbSession, ctx: GroupContext, project: PlanningProject, filters: FeedbackFilter
) -> list[FeedbackRow]:
    """Lists the entries the member sees: all for evaluators, else their own.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project.
    :param filters: The filter of the list.
    :return: The rows.
    """
    if may_evaluate(ctx, project):
        return feedback_rows(db, project, filters=filters)
    return feedback_rows(db, project, author_id=ctx.user.id, filters=filters)


def render_page(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    *,
    category: str = "",
    author: str = "",
    status: str = "",
    q: str = "",
    sort: str = "",
    form: dict[str, object] | None = None,
    status_code: int = http_status.HTTP_200_OK,
) -> HTMLResponse:
    """Renders the feedback page of a project: quick entry on top, the list below.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: The project.
    :param category: Filter by category (``none`` for entries without one).
    :param author: Filter by author.
    :param status: Filter by status.
    :param q: Search words.
    :param sort: Order of the list.
    :param form: Values of the quick entry form, empty by default.
    :param status_code: HTTP status, 400 after a refused entry.
    :return: The page.
    """
    evaluate = may_evaluate(ctx, project)
    filters, applied = _filters(category, author, status, q, sort)
    if not evaluate:
        # Members see their own entries, newest first, without the tools of the evaluation
        filters, applied = _filters("", "", "", "", "")
    rows = _visible_rows(db, ctx, project, filters)
    base = feedback_path(ctx, project)
    list_filter = None
    if evaluate:
        total = len(feedback_rows(db, project))
        list_filter = ListFilter(
            key="feedback",
            action=base,
            search_label=_("Im Text suchen"),
            search_chip=_("Suche"),
            query=q.strip(),
            selects=(
                FilterSelect(
                    "category",
                    _("Kategorie"),
                    (
                        FilterOption("none", _("ohne Kategorie")),
                        *(
                            FilterOption(key.value, str(label))
                            for key, label in CATEGORY_LABELS.items()
                        ),
                    ),
                    applied["category"],
                ),
                FilterSelect(
                    "author",
                    _("Verfasser"),
                    tuple(FilterOption(str(key), name) for key, name in authors(db, project)),
                    applied["author"],
                ),
                FilterSelect(
                    "status",
                    _("Status"),
                    tuple(
                        FilterOption(key.value, str(label)) for key, label in STATUS_LABELS.items()
                    ),
                    applied["status"],
                ),
            ),
            keep={"sort": applied["sort"]} if applied["sort"] != "newest" else {},
            shown=len(rows),
            total=total,
        )
    export_query = "&".join(
        f"{name}={quote(value)}" for name, value in (list_filter.params if list_filter else [])
    )
    if list_filter and applied["sort"] != "newest":
        export_query = "&".join(filter(None, [export_query, f"sort={applied['sort']}"]))
    return templates.TemplateResponse(
        request,
        "organisation/feedback.html",
        {
            **row_context(db, ctx, project),
            "rows": rows,
            "list_filter": list_filter,
            "applied": applied,
            "sort_labels": SORT_LABELS,
            "project_path": f"/g/{ctx.group.slug}/organisation/projects/{project.id}",
            "can_open_project": ctx.can(READ),
            "export_query": f"?{export_query}" if export_query else "",
            **(form or _form_context()),
        },
        status_code=status_code,
    )


@router.get("/projects/{project_id}/feedback", response_class=HTMLResponse)
def feedback_page(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    project: FeedbackProjectByPath,
    category: Annotated[str, Query(max_length=40)] = "",
    author: Annotated[str, Query(max_length=40)] = "",
    status: Annotated[str, Query(max_length=16)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
    sort: Annotated[str, Query(max_length=16)] = "",
) -> HTMLResponse:
    """Shows the quick entry and the list of a project's feedback.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param project: Project from the path, the member may note feedback in it.
    :param category: Filter by category, evaluators only.
    :param author: Filter by author, evaluators only.
    :param status: Filter by status, evaluators only.
    :param q: Search words, evaluators only.
    :param sort: Order of the list, evaluators only.
    :return: The page.
    """
    return render_page(
        request, ctx, db, project, category=category, author=author, status=status, q=q, sort=sort
    )


@router.post("/projects/{project_id}/feedback", response_model=None)
def create_feedback_route(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    project: FeedbackProjectByPath,
    text: Annotated[str, Form(max_length=MAX_TEXT * 2)] = "",
    client_id: Annotated[str, Form(max_length=40)] = "",
) -> Response:
    """Notes a new entry; htmx gets the empty form and the new row on top of the list.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param project: Project from the path, the member may note feedback in it.
    :param text: The entry.
    :param client_id: Id the form was rendered with, so a double send saves one entry.
    :return: Form and row for htmx, else a redirect to the list; an error at the field.
    """
    try:
        sent_id = uuid.UUID(client_id) if client_id else None
    except ValueError:
        sent_id = None
    try:
        entry, _created = create_feedback(db, ctx.group, project, text, ctx.user, client_id=sent_id)
    except PlanningError as error:
        db.rollback()
        project = db.get(PlanningProject, project.id)
        form = _form_context(text, str(error))
        if is_htmx(request):
            # htmx swaps only answers below 400; the form comes back with its message
            return templates.TemplateResponse(
                request,
                "organisation/_feedback_form.html",
                {**row_context(db, ctx, project), **form},
            )
        return render_page(
            request, ctx, db, project, form=form, status_code=http_status.HTTP_400_BAD_REQUEST
        )
    db.commit()
    if is_htmx(request):
        row = next(each for each in feedback_rows(db, project) if each.entry.id == entry.id)
        return templates.TemplateResponse(
            request,
            "organisation/_feedback_created.html",
            {**row_context(db, ctx, project), **_form_context(), "row": row},
        )
    flash(request, _("Feedback gespeichert."))
    return redirect_to(feedback_path(ctx, project))


class EntryForm(SeenForm):
    """Fields of the page "Ergänzen", as text."""

    QUICK = ("status",)

    text: str = ""
    category: str = ""
    importance: str = ""
    package_id: str = ""
    task_id: str = ""
    shift_id: str = ""
    status: str = ""


def _enum_or_none[T: (FeedbackCategory, FeedbackImportance)](
    kind: type[T], value: str, field: str
) -> T | None:
    """Reads a choice that may be empty.

    :param kind: The enum.
    :param value: Sent value, empty for none.
    :param field: Form field for the message.
    :return: The value, ``None`` for none.
    :raises PlanningError: for a value that is not one of the choices.
    """
    if not value:
        return None
    try:
        return kind(value)
    except ValueError:
        raise PlanningError(_("Bitte einen Wert der Liste wählen."), field) from None


def _change_of(form: EntryForm, evaluate: bool) -> FeedbackChange:
    """Turns the sent page "Ergänzen" into a change of the entry.

    :param form: The sent form.
    :param evaluate: Whether the member evaluates; only then the status is read.
    :return: The change.
    :raises PlanningError: for a field that cannot be read.
    """
    message = _("Diese Auswahl gehört nicht zum Projekt.")
    status = UNSET
    if evaluate and form.status:
        try:
            status = FeedbackStatus(form.status)
        except ValueError:
            raise PlanningError(_("Bitte einen Wert der Liste wählen."), "status") from None
    return FeedbackChange(
        text=form.text,
        category=_enum_or_none(FeedbackCategory, form.category, "category"),
        importance=_enum_or_none(FeedbackImportance, form.importance, "importance"),
        status=status,
        package_id=_uuid(form.package_id, "package_id", message),
        task_id=_uuid(form.task_id, "task_id", message),
        shift_id=_uuid(form.shift_id, "shift_id", message),
    )


def render_edit(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    found: EntryInProject,
    form: EntryForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page "Ergänzen" of an entry.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param found: The entry with its project.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    packages, tasks, shifts = link_choices(db, found.project, ctx, found.entry)
    photos = photos_of(db, found.entry)
    return templates.TemplateResponse(
        request,
        "organisation/feedback_edit.html",
        {
            **row_context(db, ctx, found.project),
            "entry": found.entry,
            "values": form,
            "errors": errors or {},
            "packages": packages,
            "tasks": tasks,
            "shifts": shifts,
            "photos": photos,
            "max_text": MAX_TEXT,
            "back": entry_anchor(ctx, found.project, found.entry),
        },
        status_code=http_status.HTTP_400_BAD_REQUEST if errors else http_status.HTTP_200_OK,
    )


def _form_of(entry: PlanningFeedback, evaluate: bool) -> EntryForm:
    """Fills the page "Ergänzen" with the values of an entry.

    :param entry: The entry.
    :param evaluate: Whether the member evaluates; without it the page has no status.
    :return: The form values.
    """
    return EntryForm(
        text=entry.body,
        category=entry.category.value if entry.category else "",
        importance=entry.importance.value if entry.importance else "",
        package_id=str(entry.package_id or ""),
        task_id=str(entry.task_id or ""),
        shift_id=str(entry.shift_id or ""),
        status=entry.status.value if evaluate else "",
    )


def _require_change(ctx: GroupContext, found: EntryInProject) -> None:
    """Refuses changing an entry the member may only see.

    :param ctx: Group context.
    :param found: The entry with its project.
    :raises HTTPException: 404, since only own entries are seen without evaluating.
    """
    if not may_change(ctx, found.project, found.entry):
        raise not_found()


@router.get("/feedback/{feedback_id}/edit", response_class=HTMLResponse)
def edit_feedback(
    request: Request, ctx: OrganisationFeedbackAccess, db: DbSession, found: EntryByPath
) -> HTMLResponse:
    """Shows the page "Ergänzen" of an entry.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :return: The page.
    """
    _require_change(ctx, found)
    form = _form_of(found.entry, may_evaluate(ctx, found.project)).stamped()
    return render_edit(request, ctx, db, found, form)


@router.post("/feedback/{feedback_id}/edit", response_model=None)
def update_feedback_route(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    form: Annotated[EntryForm, Form()],
) -> Response:
    """Saves the page "Ergänzen": text, category, importance, links and for evaluators the status.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :param form: The sent form.
    :return: Redirect to the entry in the list, or the page with the error.
    """
    _require_change(ctx, found)
    evaluate = may_evaluate(ctx, found.project)
    try:
        refuse_stale(db, ctx.group.id, form, lambda: _form_of(found.entry, evaluate))
        change = _change_of(form, evaluate)
        check_links(db, ctx, found.project, change, found.entry)
        update_feedback(db, found.entry, change, evaluate=evaluate)
    except PlanningError as error:
        db.rollback()
        reloaded = EntryInProject(
            db.get(PlanningFeedback, found.entry.id), db.get(PlanningProject, found.project.id)
        )
        return render_edit(
            request, ctx, db, reloaded, form, errors={error.field or "text": str(error)}
        )
    db.commit()
    flash(request, _("Feedback gespeichert."))
    return redirect_to(entry_anchor(ctx, found.project, found.entry))


@router.post("/feedback/{feedback_id}/delete", response_model=None)
def delete_feedback_route(
    request: Request, ctx: OrganisationFeedbackAccess, db: DbSession, found: EntryByPath
) -> Response:
    """Deletes an entry with its photos; entries merged into it are listed again.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :return: Redirect to the list.
    """
    _require_change(ctx, found)
    back = feedback_path(ctx, found.project)
    delete_feedback(db, request.app.state.settings, found.entry)
    db.commit()
    flash(request, _("Feedback gelöscht."))
    return redirect_to(back)


def _photo(db: DbSession, found: EntryInProject, document_id: uuid.UUID) -> PlanningAttachment:
    """Loads a photo of the entry of the path.

    :param db: Database session.
    :param found: The entry with its project, already checked with ``may_see``.
    :param document_id: Id from the path.
    :return: The photo.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    try:
        return photo_of(db, found.entry, document_id)
    except LookupError:
        raise not_found() from None


@router.get("/feedback/{feedback_id}/photos/{photo_id}/file", response_model=None)
def feedback_photo_file(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    photo_id: uuid.UUID,
    download: bool = False,
) -> Response:
    """Sends the file of a photo of an entry, for whoever may see the entry (also without reading).

    The photo is a document of the project, but the routes of the documents need the read permission
    and hide it from all who may not see the entry (``documents.visible_to``).

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :param photo_id: Id of the photo.
    :param download: Save instead of showing in the browser.
    :return: The file, answering ``Range``.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    del ctx  # checked by the dependency
    photo = _photo(db, found, photo_id)
    try:
        return file_store(request.app.state.settings).response(
            request,
            file_key(photo),
            photo.content_type,
            FILE_HEADERS,
            filename=photo.filename,
            disposition="attachment" if download else "inline",
        )
    except FileNotFoundError:
        raise not_found() from None


@router.get("/feedback/{feedback_id}/photos/{photo_id}/preview", response_model=None)
def feedback_photo_preview(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    photo_id: uuid.UUID,
) -> Response:
    """Sends the JPEG preview of a photo of an entry, for whoever may see the entry.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :param photo_id: Id of the photo.
    :return: The preview, 404 without one.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    del ctx  # checked by the dependency
    key = preview_key(_photo(db, found, photo_id))
    if key is None:
        raise not_found()
    try:
        return file_store(request.app.state.settings).response(
            request, key, "image/jpeg", FILE_HEADERS, disposition="inline"
        )
    except FileNotFoundError:
        raise not_found() from None


@router.post("/feedback/{feedback_id}/photo", response_model=None)
def feedback_photo(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    file: Annotated[UploadFile | None, File()] = None,
) -> Response:
    """Adds a photo to an entry, as a photo of the project naming it.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path, own or evaluated.
    :param file: The picture.
    :return: Redirect to the page "Ergänzen"; a refused file comes as a message.
    :raises HTTPException: 409 when the storage of the account is full.
    """
    _require_change(ctx, found)
    enforce(request, "upload", str(ctx.user.id))
    back = f"/g/{ctx.group.slug}/organisation/feedback/{found.entry.id}/edit"
    if file is None or not file.filename:
        flash(request, _("Bitte eine Datei auswählen."), "danger", field="file")
        return redirect_to(back)
    settings = request.app.state.settings
    try:
        add_feedback_photo(
            db,
            settings,
            found.project,
            found.entry,
            read_upload(file.file, settings),
            file.filename,
            ctx.user,
        )
    except QuotaExceededError as quota:
        db.rollback()
        raise web_error(quota) from quota
    except AttachmentFileError as refused:
        db.rollback()
        flash(request, str(refused), "danger", field=refused.field)
        return redirect_to(back)
    db.commit()
    flash(request, _("Foto gespeichert."))
    return redirect_to(back)


@router.post("/feedback/{feedback_id}/status", response_model=None)
def feedback_status(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    status: Annotated[str, Form(max_length=16)] = "",
) -> Response:
    """Sets the status of an entry from its row; only whoever evaluates the project.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path.
    :param status: The new status.
    :return: The row again for htmx, else a redirect to the entry in the list.
    :raises HTTPException: 403 without evaluating the project.
    """
    require_evaluate(ctx, found.project)
    back = entry_anchor(ctx, found.project, found.entry)
    try:
        chosen = FeedbackStatus(status)
    except ValueError:
        flash(request, _("Bitte einen Wert der Liste wählen."), "danger")
        if is_htmx(request):
            return Response(headers={"HX-Redirect": back})
        return redirect_to(back)
    update_feedback(db, found.entry, FeedbackChange(status=chosen), evaluate=True)
    db.commit()
    if is_htmx(request) and found.entry.merged_into_id is None:
        row = next(
            each for each in feedback_rows(db, found.project) if each.entry.id == found.entry.id
        )
        return templates.TemplateResponse(
            request,
            "organisation/_feedback_row.html",
            {**row_context(db, ctx, found.project), "row": row},
        )
    flash(request, _("Status: {status}.").format(status=STATUS_LABELS[chosen]))
    return redirect_to(back)


@router.post("/projects/{project_id}/feedback/merge", response_model=None)
def merge_feedback_route(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    project: FeedbackProjectByPath,
    ids: Annotated[list[str] | None, Form()] = None,
    target: Annotated[str, Form(max_length=40)] = "",
) -> Response:
    """Merges the chosen entries into one: the chosen target, else the first of the list.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param project: Project from the path.
    :param ids: Chosen entries, in the order of the list.
    :param target: The entry that stays, empty for the first chosen one.
    :return: Redirect to the list with a message.
    :raises HTTPException: 403 without evaluating the project, 404 for an entry of another
        project or group.
    """
    require_evaluate(ctx, project)
    back = feedback_path(ctx, project)
    chosen: list[PlanningFeedback] = []
    for value in [*(ids or []), *([target] if target else [])][:500]:
        try:
            entry = feedback_in_group(db, ctx.group, uuid.UUID(value))
        except (ValueError, LookupError):
            raise not_found() from None
        if entry.project_id != project.id:
            raise not_found()
        if entry not in chosen:
            chosen.append(entry)
    if len(chosen) < 2:
        flash(request, _("Bitte mindestens zwei Einträge wählen."), "danger")
        return redirect_to(back)
    kept = next((each for each in chosen if str(each.id) == target), chosen[0])
    try:
        merge_feedback(db, kept, chosen)
    except PlanningError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(back)
    db.commit()
    flash(request, _("Einträge zusammengeführt."))
    return redirect_to(entry_anchor(ctx, project, kept))


@router.post("/feedback/{feedback_id}/unmerge", response_model=None)
def unmerge_feedback_route(
    request: Request, ctx: OrganisationFeedbackAccess, db: DbSession, found: EntryByPath
) -> Response:
    """Takes a merged entry out again, so it is listed on its own.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path.
    :return: Redirect to the entry in the list.
    :raises HTTPException: 403 without evaluating the project.
    """
    require_evaluate(ctx, found.project)
    if found.entry.merged_into_id is not None:
        unmerge_feedback(db, found.entry)
        db.commit()
        flash(request, _("Eintrag getrennt."))
    return redirect_to(entry_anchor(ctx, found.project, found.entry))


def _export(
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    category: str,
    author: str,
    status: str,
    q: str,
    sort: str,
) -> list[ExportRow]:
    """Lists the lines of the export with the filter of the list.

    :param ctx: Group context.
    :param db: Database session.
    :param project: The project.
    :param category: Filter by category.
    :param author: Filter by author.
    :param status: Filter by status.
    :param q: Search words.
    :param sort: Order.
    :return: Lines of ``feedback.export_rows``.
    :raises HTTPException: 403 without evaluating the project.
    """
    require_evaluate(ctx, project)
    filters, _applied = _filters(category, author, status, q, sort)
    return export_rows(db, project, feedback_rows(db, project, filters=filters))


def _download(content: bytes, media_type: str, name: str) -> Response:
    """Sends a file as download.

    :param content: File content.
    :param media_type: Media type.
    :param name: File name, may hold any character.
    :return: The response.
    """
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(name)}",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/projects/{project_id}/feedback/export.csv")
def feedback_csv(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    project: FeedbackProjectByPath,
    category: Annotated[str, Query(max_length=40)] = "",
    author: Annotated[str, Query(max_length=40)] = "",
    status: Annotated[str, Query(max_length=16)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
    sort: Annotated[str, Query(max_length=16)] = "",
) -> Response:
    """Sends the feedback of a project as CSV (semicolon, UTF-8 with BOM), with the list's filter.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param project: Project from the path.
    :param category: Filter by category.
    :param author: Filter by author.
    :param status: Filter by status.
    :param q: Search words.
    :param sort: Order.
    :return: The file.
    :raises HTTPException: 403 without evaluating the project, 429 above the limit ``export``.
    """
    lines = _export(ctx, db, project, category, author, status, q, sort)
    enforce(request, "export", str(ctx.user.id))
    rows = [
        [
            line.noted_at.strftime("%d.%m.%Y %H:%M"),
            line.phase,
            line.author,
            line.category,
            line.importance,
            line.status,
            line.text,
            line.link,
            line.applied,
        ]
        for line in lines
    ]
    name = _("Feedback {name}").format(name=project.name) + ".csv"
    return _download(csv_bytes(rows, CSV_HEADERS), "text/csv; charset=utf-8", name)


@router.get("/projects/{project_id}/feedback/export.pdf")
def feedback_pdf(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    project: FeedbackProjectByPath,
    category: Annotated[str, Query(max_length=40)] = "",
    author: Annotated[str, Query(max_length=40)] = "",
    status: Annotated[str, Query(max_length=16)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
    sort: Annotated[str, Query(max_length=16)] = "",
) -> Response:
    """Sends the feedback of a project as PDF in A4 portrait, with the list's filter.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param project: Project from the path.
    :param category: Filter by category.
    :param author: Filter by author.
    :param status: Filter by status.
    :param q: Search words.
    :param sort: Order.
    :return: The file.
    :raises HTTPException: 403 without evaluating the project, 429 above the limit ``export``.
    """
    lines = _export(ctx, db, project, category, author, status, q, sort)
    enforce(request, "export", str(ctx.user.id))
    sheet = FeedbackPrint(
        project_name=project.name, group_name=ctx.group.name, drawn_on=today(), rows=lines
    )
    name = _("Feedback {name}").format(name=project.name) + ".pdf"
    return _download(render_feedback(sheet), "application/pdf", name)


class ApplyForm(BaseModel):
    """Fields of the page "In Vorlage übernehmen", as text."""

    kind: str = ChangeKind.TASK.value
    template_id: str = ""
    title: str = ""
    description: str = ""
    package: str = ""
    starts: str = ""
    due: str = ""
    role: str = ""
    checklist: str = ""
    checklist_name: str = ""
    at_time: str = ""
    task: str = ""
    action: str = "preview"


def _apply_errors(error: PlanningError) -> dict[str, str]:
    """Turns a refused change into the message at its field of the page.

    :param error: The error of the service. A rule of the template names the changed entry in it
        (``tasks.4.due``, ``checklists.0.items.2.title``).
    :return: Message by field, ``kind`` at the top for what the page has no field for.
    """
    path = (error.field or "").split(".")
    field = "checklist_name" if path[0] == "checklists" and path[-1] == "name" else path[-1]
    shown = field in ApplyForm.model_fields and field != "action"
    return {field if shown else "kind": str(error)}


def _change_from(form: ApplyForm) -> TemplateChange:
    """Turns the sent page into a change of the template.

    :param form: The sent form.
    :return: The change.
    :raises PlanningError: for a field that cannot be read.
    """
    try:
        kind = ChangeKind(form.kind)
    except ValueError:
        raise PlanningError(_("Bitte einen Wert der Liste wählen."), "kind") from None
    return TemplateChange(
        kind=kind,
        template_id=_uuid(
            form.template_id, "template_id", _("Bitte eine Vorlage der Liste wählen.")
        ),
        title=form.title.strip() or None,
        description=form.description.strip() or None,
        package=form.package or None,
        starts=_int(form.starts, "starts"),
        due=_int(form.due, "due"),
        role=form.role.strip() or None,
        checklist=form.checklist or None,
        checklist_name=form.checklist_name.strip() or None,
        at_time=_time(form.at_time, "at_time"),
        task=form.task or None,
    )


def _plan_for(
    db: DbSession, ctx: GroupContext, project: PlanningProject, template_id: str
) -> tuple[PlanningTemplate | None, Blueprint | None]:
    """Loads the template the change would go into, for the choices of the form.

    :param db: Database session.
    :param ctx: Group context.
    :param project: The project of the entry.
    :param template_id: Template chosen in the form, empty for the project's origin.
    :return: The template and its blueprint, ``None`` twice when none fits.
    """
    try:
        chosen = uuid.UUID(template_id) if template_id else None
    except ValueError:
        chosen = None
    try:
        template = target_template(db, ctx.group, project, chosen)
    except PlanningError:
        return None, None
    return template, read_template(db, template)


def render_apply(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    found: EntryInProject,
    form: ApplyForm,
    *,
    preview: ChangePreview | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page that turns an entry into a change of its template.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param found: The entry with its project.
    :param form: Values to show.
    :param preview: What the change does, after "Vorschau".
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    template, plan = _plan_for(db, ctx, found.project, form.template_id)
    kind = template.kind if template is not None else found.project.kind  # type: ignore[attr-defined]
    return templates.TemplateResponse(
        request,
        "organisation/feedback_apply.html",
        {
            **row_context(db, ctx, found.project),
            "entry": found.entry,
            "values": form,
            "errors": errors or {},
            "preview": preview,
            "template": template,
            "plan": plan,
            "describe": lambda offset: describe_offset(offset, kind),
            "template_choices": template_choices(db, ctx.group),
            "change_kinds": {key.value: label for key, label in CHANGE_KIND_LABELS.items()},
            "can_templates": ctx.can(TEMPLATES),
            "ready": found.entry.status == FeedbackStatus.ADOPT
            and found.entry.merged_into_id is None,
            "applied": change_summary(found.entry.applied_change)
            if found.entry.applied_change
            else "",
            "offset_hint": OFFSET_HINT,
            "back": entry_anchor(ctx, found.project, found.entry),
        },
        status_code=http_status.HTTP_400_BAD_REQUEST if errors else http_status.HTTP_200_OK,
    )


@router.get("/feedback/{feedback_id}/apply", response_class=HTMLResponse)
def apply_form(
    request: Request, ctx: OrganisationFeedbackAccess, db: DbSession, found: EntryByPath
) -> HTMLResponse:
    """Shows the form that turns an entry into a change of its template.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path.
    :return: The page; the template of the project is chosen when it has one.
    :raises HTTPException: 403 without evaluating the project.
    """
    require_evaluate(ctx, found.project)
    origin = found.project.origin_template_id
    return render_apply(request, ctx, db, found, ApplyForm(template_id=str(origin or "")))


@router.post("/feedback/{feedback_id}/apply", response_model=None)
def apply_route(
    request: Request,
    ctx: OrganisationFeedbackAccess,
    db: DbSession,
    found: EntryByPath,
    form: Annotated[ApplyForm, Form()],
) -> Response:
    """Previews the change of the template (``action=preview``) or writes it (``action=confirm``).

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session.
    :param found: Entry of the path.
    :param form: The sent form.
    :return: The page with the preview or the error; after writing a redirect to the list.
    :raises HTTPException: 403 without evaluating the project, and for writing without
        ``organisation.vorlagen``.
    """
    require_evaluate(ctx, found.project)
    confirm = form.action == "confirm"
    if confirm and not ctx.can(TEMPLATES):
        raise HTTPException(http_status.HTTP_403_FORBIDDEN)
    try:
        change = _change_from(form)
        if confirm:
            done = apply_template_change(
                db, ctx.group, found.project, found.entry, change, ctx.user
            )
        else:
            preview = preview_template_change(db, ctx.group, found.project, found.entry, change)
    except PlanningError as error:
        db.rollback()
        reloaded = EntryInProject(
            db.get(PlanningFeedback, found.entry.id), db.get(PlanningProject, found.project.id)
        )
        return render_apply(
            request,
            ctx,
            db,
            reloaded,
            form,
            errors=_apply_errors(error),
        )
    if not confirm:
        # A preview writes nothing; the session is left as it was
        db.rollback()
        reloaded = EntryInProject(
            db.get(PlanningFeedback, found.entry.id), db.get(PlanningProject, found.project.id)
        )
        return render_apply(request, ctx, db, reloaded, form, preview=preview)
    db.commit()
    flash(
        request,
        _("Vorlage „{template}“ geändert: {change}").format(
            template=done.template.name, change=done.summary
        ),
    )
    return redirect_to(entry_anchor(ctx, found.project, found.entry))
