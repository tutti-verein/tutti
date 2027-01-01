# SPDX-License-Identifier: AGPL-3.0-or-later
"""Admin page "Beitrittserklärung" and the form on paper itself (#1429).

``/g/{slug}/register/joining-forms`` (``mitglieder.einrichten``) holds the texts of the form of
every legal entity of the club; a refused entry comes back with everything that was entered. The
PDF at ``…/joining-forms/{books_id}/form.pdf`` is for whoever reads the card index, the lists page
links it too. Books of another club answer 404. The API does the same (``joining_form_api.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.filestore import content_disposition
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.mitglieder import joining_form
from tutti.modules.mitglieder.access import RegisterSetupAccess, account_scope
from tutti.modules.mitglieder.fee_entities import Entity
from tutti.modules.mitglieder.joining_form import JoiningForm, JoiningFormError
from tutti.modules.mitglieder.joining_form_pdf import file_name, load_sheet, render_joining_form
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/joining-forms", tags=["register"])

# Longer than any text may be, the service names the limit of each
Text = Annotated[str, Field(max_length=20000)]


class JoiningFormForm(BaseModel):
    """The form of the texts; the names are the keys of ``joining_form.TEXTS``."""

    intro: Text = ""
    note: Text = ""
    privacy: Text = ""
    link: Text = ""
    fee: Text = ""
    mandate_note: Text = ""
    address: Text = ""
    footer: Text = ""
    as_of: Text = ""
    mandate: Annotated[str, Field(max_length=4)] = ""


def base_path(ctx: GroupContext) -> str:
    """Builds the path of the page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/joining-forms``.
    """
    return f"/g/{ctx.group.slug}/register/joining-forms"


def load_entity(ctx: GroupContext, db: Session, books_id: uuid.UUID) -> Entity:
    """Finds the legal entity of the path.

    :param ctx: Group context.
    :param db: Database session.
    :param books_id: Id from the path.
    :return: The entity.
    :raises HTTPException: 404 for books of another club.
    """
    try:
        return joining_form.find_form_entity(db, account_scope(ctx), books_id)
    except JoiningFormError as error:
        raise not_found() from error


def _page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    refused: JoiningForm | None = None,
    error: JoiningFormError | None = None,
) -> HTMLResponse:
    """Renders the page.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param refused: What was entered for one entity and refused.
    :param error: Why.
    :return: The page, with the status of ``error``.
    """
    forms = joining_form.read_forms(db, account_scope(ctx))
    if refused is not None:
        forms = [refused if form.entity == refused.entity else form for form in forms]
    return templates.TemplateResponse(
        request,
        "mitglieder/joining_forms.html",
        {
            "ctx": ctx,
            "base": base_path(ctx),
            "forms": forms,
            "texts": joining_form.TEXTS,
            "placeholders": joining_form.PLACEHOLDERS,
            "refused": refused,
            "errors": errors_at(error),
        },
        status_code=error.status if error else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def joining_forms_page(request: Request, ctx: RegisterSetupAccess, db: DbSession) -> HTMLResponse:
    """Shows the texts of the form of each legal entity.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The page.
    """
    return _page(request, ctx, db)


@router.post("/{books_id}", response_model=None)
def save_joining_form(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    books_id: uuid.UUID,
    form: Annotated[JoiningFormForm, Form()],
) -> Response:
    """Saves the texts of a form.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param books_id: Books of the legal entity.
    :param form: The texts.
    :return: Redirect to the page with a toast, or the page with what was entered and why it was
        refused.
    """
    entity = load_entity(ctx, db, books_id)
    texts = form.model_dump(exclude={"mandate"})
    try:
        joining_form.change_form(
            db, account_scope(ctx), entity, {**texts, "mandate": bool(form.mandate)}
        )
    except JoiningFormError as error:
        db.rollback()
        entered = JoiningForm(entity, texts, bool(form.mandate), frozenset())
        return _page(request, ctx, db, entered, error)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(f"{base_path(ctx)}#form-{entity.id}")


@router.post("/{books_id}/reset", response_model=None)
def reset_joining_form(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, books_id: uuid.UUID
) -> RedirectResponse:
    """Brings the built-in texts of a form back.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param books_id: Books of the legal entity.
    :return: Redirect to the page with a toast.
    """
    entity = load_entity(ctx, db, books_id)
    joining_form.reset_form(db, account_scope(ctx), entity)
    db.commit()
    flash(request, _("Standardtexte wiederhergestellt."))
    return redirect_to(f"{base_path(ctx)}#form-{entity.id}")


@router.get("/{books_id}/form.pdf", response_class=Response)
def joining_form_pdf(
    request: Request, ctx: GroupAccess, db: DbSession, books_id: uuid.UUID
) -> Response:
    """Draws the blank form to print.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.lesen``.
    :param db: Database session of the request.
    :param books_id: Books of the legal entity.
    :return: The PDF, shown in the browser.
    """
    return pdf_answer(request, ctx, db, books_id)


def pdf_answer(request: Request, ctx: GroupContext, db: Session, books_id: uuid.UUID) -> Response:
    """Answers with the form as PDF, for the page and the API.

    :param request: Current request, for the settings and the rate limit.
    :param ctx: Group context.
    :param db: Database session.
    :param books_id: Books of the legal entity.
    :return: The PDF.
    :raises HTTPException: 404 for books of another club, 429 above the limit.
    """
    enforce(request, "slips", str(ctx.user.id))
    entity = load_entity(ctx, db, books_id)
    form = joining_form.read_form(db, account_scope(ctx), entity)
    sheet = load_sheet(db, request.app.state.settings, ctx.group, form)
    return Response(
        render_joining_form(sheet),
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", file_name(entity)),
            "Cache-Control": "private, no-store",
        },
    )
