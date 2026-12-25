# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the notes and the review of a project in the organisation module (#449).

The project page shows the notes (section "Notizen") and, once the project is finished or
cancelled or has one, the review (section "Rückblick", ``routes.show_project``). Here are the
forms to write, change and delete notes and to write the review. Both texts are plain with
headings and paragraphs and are drawn with the macro ``terms_text``, never as HTML. Reading needs
the read permission of the module (checked by the registry), every form here
``organisation.schreiben``. A note or project of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import PlanningNote, PlanningProject
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.notes import (
    MAX_TEXT,
    NoteValues,
    create_note,
    delete_note,
    note_in_group,
    set_review,
    update_note,
)
from tutti.modules.organisation.routes import ProjectByPath, _day, project_path
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import PlanningError, packages
from tutti.modules.organisation.task_routes import _uuid
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])


class NoteForm(SeenForm):
    """Fields of the form of a note, as text."""

    title: str = ""
    body: str = ""
    noted_on: str = ""
    package_id: str = ""


class ReviewForm(SeenForm):
    """The review of a project, as text."""

    review: str = ""


def note_values(form: NoteForm) -> NoteValues:
    """Turns the sent form of a note into values for the service.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: for a field that cannot be read.
    """
    return NoteValues(
        title=form.title,
        body=form.body,
        noted_on=_day(form.noted_on, "noted_on"),
        package_id=_uuid(
            form.package_id, "package_id", _("Bitte ein Arbeitspaket der Liste wählen.")
        ),
    )


def get_note(note_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningNote:
    """Loads the note of the path from the group.

    :param note_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The note.
    :raises HTTPException: 404 for a note of another group.
    """
    try:
        return note_in_group(db, ctx.group, note_id)
    except LookupError:
        raise not_found() from None


NoteByPath = Annotated[PlanningNote, Depends(get_note)]


def notes_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the note section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#notizen``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#notizen"


def render_note_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: NoteForm,
    note: PlanningNote | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form to write or change a note.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project of the note.
    :param form: Values to show.
    :param note: The note being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    org = f"/g/{ctx.group.slug}/organisation"
    return templates.TemplateResponse(
        request,
        "organisation/note_form.html",
        {
            "ctx": ctx,
            "project": project,
            "note": note,
            "values": form,
            "errors": errors or {},
            "packages": packages(db, project),
            "max_text": MAX_TEXT,
            "action": f"{org}/notes/{note.id}" if note else f"{project_path(ctx, project)}/notes",
            "back": notes_anchor(ctx, project.id),
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/notes/new", response_class=HTMLResponse)
def new_note(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    package: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows the empty form for a new note, optionally for a work package.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param package: Id of the work package to preselect.
    :return: The page.
    """
    return render_note_form(request, ctx, db, project, NoteForm(package_id=package))


@router.post("/projects/{project_id}/notes", response_model=None)
def create_note_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[NoteForm, Form()],
) -> Response:
    """Adds a note to the project, written by the member.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent form.
    :return: Redirect to the notes of the project, or the form with the error.
    """
    try:
        note = create_note(db, ctx.group, project, note_values(form), ctx.user)
    except PlanningError as error:
        db.rollback()
        project = db.get(PlanningProject, project.id)
        return render_note_form(
            request, ctx, db, project, form, errors={error.field or "title": str(error)}
        )
    db.commit()
    flash(request, _("Notiz „{title}“ gespeichert.").format(title=note.title))
    return redirect_to(notes_anchor(ctx, project.id))


def note_form_of(note: PlanningNote) -> NoteForm:
    """Fills the form with the values of a note.

    :param note: The object.
    :return: The form.
    """
    return NoteForm(
        title=note.title,
        body=note.body or "",
        noted_on=note.noted_on.isoformat(),
        package_id=str(note.package_id or ""),
    )


@router.get("/notes/{note_id}/edit", response_class=HTMLResponse)
def edit_note(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, note: NoteByPath
) -> HTMLResponse:
    """Shows the form of a note with its values.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param note: Note from the path.
    :return: The page.
    """
    project = db.get(PlanningProject, note.project_id)
    form = note_form_of(note).stamped()
    return render_note_form(request, ctx, db, project, form, note)


@router.post("/notes/{note_id}", response_model=None)
def update_note_route(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    note: NoteByPath,
    form: Annotated[NoteForm, Form()],
) -> Response:
    """Saves the changed form of a note.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param note: Note from the path.
    :param form: The sent form.
    :return: Redirect to the notes of the project, or the form with the error.
    """
    project_id = note.project_id
    try:
        refuse_stale(db, ctx.group.id, form, lambda: note_form_of(note))
        update_note(db, note, note_values(form))
    except PlanningError as error:
        db.rollback()
        note = get_note(note.id, ctx, db)
        project = db.get(PlanningProject, project_id)
        return render_note_form(
            request, ctx, db, project, form, note, errors={error.field or "title": str(error)}
        )
    db.commit()
    flash(request, _("Notiz gespeichert."))
    return redirect_to(notes_anchor(ctx, project_id))


@router.post("/notes/{note_id}/delete", response_model=None)
def delete_note_route(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, note: NoteByPath
) -> Response:
    """Deletes a note; the page asks before (``data-confirm``).

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param note: Note from the path.
    :return: Redirect to the notes of the project.
    """
    project_id, title = note.project_id, note.title
    delete_note(db, note)
    db.commit()
    flash(request, _("Notiz „{title}“ gelöscht.").format(title=title))
    return redirect_to(notes_anchor(ctx, project_id))


# --- Review ---------------------------------------------------------------------------------


def review_form_of(project: PlanningProject) -> ReviewForm:
    """Fills the form with the review written so far.

    :param project: The project.
    :return: The form.
    """
    return ReviewForm(review=project.review or "")


def render_review_form(
    request: Request,
    ctx: GroupContext,
    project: PlanningProject,
    form: ReviewForm,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form of the review of a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param project: The project.
    :param form: Values to show.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = project_path(ctx, project)
    return templates.TemplateResponse(
        request,
        "organisation/review_form.html",
        {
            "ctx": ctx,
            "project": project,
            "values": form,
            "errors": errors or {},
            "max_text": MAX_TEXT,
            "action": f"{base}/review",
            "back": f"{base}#rueckblick",
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/projects/{project_id}/review", response_class=HTMLResponse)
def edit_review(
    request: Request, ctx: OrganisationWriteAccess, project: ProjectByPath
) -> HTMLResponse:
    """Shows the form of the review with the text written so far.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param project: Project from the path.
    :return: The page.
    """
    return render_review_form(request, ctx, project, review_form_of(project).stamped())


@router.post("/projects/{project_id}/review", response_model=None)
def save_review(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    form: Annotated[ReviewForm, Form()],
) -> Response:
    """Saves the review of a project; an empty text removes it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session.
    :param project: Project from the path.
    :param form: The sent review.
    :return: Redirect to the review on the project page, or the form with the error.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: review_form_of(project))
        set_review(db, project, form.review, ctx.user)
    except PlanningError as error:
        db.rollback()
        project = db.get(PlanningProject, project.id)
        return render_review_form(
            request, ctx, project, form, errors={error.field or "review": str(error)}
        )
    db.commit()
    flash(request, _("Rückblick gespeichert.") if project.review else _("Rückblick entfernt."))
    return redirect_to(f"{project_path(ctx, project)}#rueckblick")
