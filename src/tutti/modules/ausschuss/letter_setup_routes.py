# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page with the setup of the letters of the committee (#1433): templates, sender, footer.

``/committee/letter-templates`` belongs to the administration and needs ``ausschuss.vorlagen``. One
dialog serves all rows (``static/js/dialog-fill.js``). A template of another group answers 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import CommitteeLetterTemplate
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.letter_setup import (
    MAX_FOOTER,
    LetterSettings,
    TemplateValues,
    create_letter_template,
    delete_letter_template,
    letter_settings,
    list_letter_templates,
    store_letter_settings,
    template_values,
    update_letter_template,
)
from tutti.modules.ausschuss.letter_texts import PLACEHOLDERS
from tutti.modules.ausschuss.loading import letter_template_in_group
from tutti.modules.ausschuss.setup_forms import committee_path, refuse
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class LetterTemplateForm(BaseModel):
    """Fields of a template of a letter."""

    name: str = ""
    subject: str = ""
    salutation: str = ""
    body: str = ""
    closing: str = ""


class LetterSettingsForm(BaseModel):
    """Sender and footer of the letters."""

    sender: str = ""
    footer: str = ""


def letter_templates_page(ctx: GroupContext) -> str:
    """Builds the path of the setup of the letters.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/letter-templates``.
    """
    return committee_path(ctx, "/letter-templates")


def get_letter_template(
    letter_template_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession
) -> CommitteeLetterTemplate:
    """Loads the template of the path from the group.

    :param letter_template_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return letter_template_in_group(db, ctx.group, letter_template_id)
    except LookupError:
        raise not_found() from None


LetterTemplateByPath = Annotated[CommitteeLetterTemplate, Depends(get_letter_template)]


@router.get("/letter-templates", response_class=HTMLResponse)
def list_letter_templates_page(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession
) -> HTMLResponse:
    """Shows the templates of letters with sender and footer.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/letter_templates.html",
        {
            "ctx": ctx,
            "rows": [
                (each, {name: value or "" for name, value in vars(template_values(each)).items()})
                for each in list_letter_templates(db, ctx.group)
            ],
            "letter_settings": letter_settings(db, ctx.group),
            "placeholders": PLACEHOLDERS,
            "max_name": MAX_NAME,
            "max_text": MAX_TEXT,
            "max_footer": MAX_FOOTER,
            "base": letter_templates_page(ctx),
        },
    )


@router.post("/letter-templates", response_model=None)
def create_letter_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[LetterTemplateForm, Form()],
) -> RedirectResponse:
    """Adds a template of a letter.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        create_letter_template(db, ctx.group, TemplateValues(**form.model_dump()))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letter_templates_page(ctx))
    db.commit()
    flash(request, _("Vorlage angelegt."))
    return redirect_to(letter_templates_page(ctx))


# Before the route of one template: "settings" must not be read as an id
@router.post("/letter-templates/settings", response_model=None)
def store_letter_settings_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[LetterSettingsForm, Form()],
) -> RedirectResponse:
    """Sets sender and footer of the letters.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        store_letter_settings(db, ctx.group, LetterSettings(**form.model_dump()))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letter_templates_page(ctx))
    db.commit()
    flash(request, _("Absender und Fußzeile gespeichert."))
    return redirect_to(letter_templates_page(ctx))


@router.post("/letter-templates/{letter_template_id}", response_model=None)
def update_letter_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: LetterTemplateByPath,
    form: Annotated[LetterTemplateForm, Form()],
) -> RedirectResponse:
    """Changes a template; letters written from it stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The sent form.
    :return: Redirect to the page, with a toast.
    """
    try:
        update_letter_template(db, template, TemplateValues(**form.model_dump()))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, letter_templates_page(ctx))
    db.commit()
    flash(request, _("Vorlage gespeichert."))
    return redirect_to(letter_templates_page(ctx))


@router.post("/letter-templates/{letter_template_id}/delete", response_model=None)
def delete_letter_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: LetterTemplateByPath,
) -> RedirectResponse:
    """Deletes a template; letters written from it stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the page, with a toast.
    """
    delete_letter_template(db, template)
    db.commit()
    flash(request, _("Vorlage gelöscht."))
    return redirect_to(letter_templates_page(ctx))
