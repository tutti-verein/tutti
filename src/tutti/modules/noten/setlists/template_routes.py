# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of setlist and folder templates and of copies (#854).

Two routers: the buttons on the detail page of a setlist or folder ("Als Vorlage speichern",
"Kopieren", both in modals of ``setlists/detail.html``) and the admin page of the templates below
``/g/{slug}/admin/setlist-templates`` (list, rename, delete; part of the administration like the
setlist types). Whoever may write in the archive (``noten.schreiben``) uses all of them; a
template or setlist of another group answers 404. A refused name comes back as a toast and opens
the modal again (``modal-retry.js``). The rules live in ``setlists.templates``.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import SetlistKind, SetlistTemplate
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.setlists.routes import GroupSetlist, setlist_path
from tutti.modules.noten.setlists.service import (
    InvalidEntryError,
    SetlistDayError,
    is_repertoire,
)
from tutti.modules.noten.setlists.templates import (
    TemplateError,
    copy_setlist,
    delete_template,
    list_templates,
    rename_template,
    save_as_template,
    template_for_group,
)
from tutti.templating import templates

setlist_router = APIRouter(prefix="/g/{slug}/setlists/{setlist_id}")
admin_router = APIRouter(prefix="/g/{slug}/admin/setlist-templates")


def base_path(ctx: WriteAccess) -> str:
    """Builds the path of the admin page.

    :param ctx: Group context.
    :return: ``/g/<slug>/admin/setlist-templates``.
    """
    return f"/g/{ctx.group.slug}/admin/setlist-templates"


def get_template(
    setlist_template_id: uuid.UUID, ctx: WriteAccess, db: DbSession
) -> SetlistTemplate:
    """Loads the template of the path from the group.

    :param setlist_template_id: Id from the path.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    template = template_for_group(db, ctx.group, setlist_template_id)
    if template is None:
        raise not_found()
    return template


TemplateByPath = Annotated[SetlistTemplate, Depends(get_template)]


@setlist_router.post("/save-template", response_model=None)
def save_template_route(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    setlist: GroupSetlist,
    name: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Saves the entries of a setlist or folder (also a played one) as a template.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param name: Name of the template as entered.
    :return: Redirect back to the setlist, with a toast.
    """
    try:
        template = save_as_template(db, setlist, name)
    except TemplateError as error:
        db.rollback()
        flash(request, str(error), "danger", field="name")
        return redirect_to(setlist_path(ctx, setlist))
    db.commit()
    flash(request, _("Vorlage „%(name)s“ gespeichert.") % {"name": template.name})
    return redirect_to(setlist_path(ctx, setlist))


@setlist_router.post("/copy", response_model=None)
def copy_route(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    setlist: GroupSetlist,
    name: Annotated[str, Form()] = "",
    event_date: Annotated[date | None, Form()] = None,
    location: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Copies a setlist (also a played one) or folder as a new planned one.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param name: Name of the copy; "Kopie von ..." when empty.
    :param event_date: Date of the copy, ignored for a folder.
    :param location: Place of the copy, ignored for a folder.
    :return: Redirect to the new setlist, with a toast.
    """
    try:
        copy = copy_setlist(db, setlist, name, event_date, location.strip() or None)
    except TemplateError as error:
        db.rollback()
        flash(request, str(error), "danger", field="name")
        return redirect_to(setlist_path(ctx, setlist))
    except SetlistDayError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(setlist_path(ctx, setlist))
    except InvalidEntryError as error:
        # A piece was deleted a moment ago
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(setlist_path(ctx, setlist))
    flash(request, _("Mappe kopiert.") if is_repertoire(copy) else _("Setlist kopiert."))
    return redirect_to(setlist_path(ctx, copy))


@admin_router.get("", response_class=HTMLResponse)
def list_templates_page(request: Request, ctx: WriteAccess, db: DbSession) -> HTMLResponse:
    """Lists the setlist templates and the folder templates with their number of entries.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "setlist_templates/list.html",
        {
            "ctx": ctx,
            "base": base_path(ctx),
            "setlist_templates": list_templates(db, ctx.group, SetlistKind.EVENT),
            "folder_templates": list_templates(db, ctx.group, SetlistKind.REPERTOIRE),
        },
    )


@admin_router.post("/{setlist_template_id}", response_model=None)
def rename_template_route(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    template: TemplateByPath,
    name: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Renames a template.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param name: New name as entered.
    :return: Redirect to the page, with a toast.
    """
    try:
        rename_template(db, template, name)
    except TemplateError as error:
        db.rollback()
        flash(request, str(error), "danger", field="name")
        return redirect_to(base_path(ctx))
    db.commit()
    flash(request, _("Vorlage gespeichert."))
    return redirect_to(f"{base_path(ctx)}#template-{template.id}")


@admin_router.post("/{setlist_template_id}/delete", response_model=None)
def delete_template_route(
    request: Request, ctx: WriteAccess, db: DbSession, template: TemplateByPath
) -> RedirectResponse:
    """Deletes a template; setlists made from it stay as they are.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the page, with a toast.
    """
    name = template.name
    delete_template(db, template)
    db.commit()
    flash(request, _("Vorlage „%(name)s“ gelöscht.") % {"name": name})
    return redirect_to(base_path(ctx))
