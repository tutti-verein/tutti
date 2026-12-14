# SPDX-License-Identifier: AGPL-3.0-or-later
"""Admin page of the setlist types of a group (#853), below ``/g/{slug}/admin/setlist-types``.

Lists the types ("Konzert", "Probe", ...) in their order with the number of setlists that use
each, and lets whoever may write in the archive (``noten.schreiben``) add, rename, move and
delete them. The page is part of the administration (``admin_nav`` of the module). The forms are
modals; a refused entry comes back as a toast and opens the modal again (``modal-retry.js``). A
type of another group answers 404. The rules live in ``setlists.types``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import SetlistType
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.setlists.types import (
    SetlistTypeError,
    create_type,
    delete_type,
    move_type,
    rename_type,
    setlist_count,
    setlist_types,
    type_for_group,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/setlist-types")


def base_path(ctx: WriteAccess) -> str:
    """Builds the path of the page.

    :param ctx: Group context.
    :return: ``/g/<slug>/admin/setlist-types``.
    """
    return f"/g/{ctx.group.slug}/admin/setlist-types"


def get_type(setlist_type_id: uuid.UUID, ctx: WriteAccess, db: DbSession) -> SetlistType:
    """Loads the type of the path from the group.

    :param setlist_type_id: Id from the path.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :return: The type.
    :raises HTTPException: 404 for a type of another group.
    """
    setlist_type = type_for_group(db, ctx.group, setlist_type_id)
    if setlist_type is None:
        raise not_found()
    return setlist_type


TypeByPath = Annotated[SetlistType, Depends(get_type)]


def refuse(
    request: Request, error: SetlistTypeError, target: str, field: str | None
) -> RedirectResponse:
    """Answers an entry the service refused: a red toast and back to the page.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path of the page.
    :param field: Form field the message belongs to, so the modal shows it there.
    :return: Redirect with 303.
    """
    flash(request, str(error), "danger", field=field)
    return redirect_to(target)


@router.get("", response_class=HTMLResponse)
def list_types(request: Request, ctx: WriteAccess, db: DbSession) -> HTMLResponse:
    """Shows the types with the number of setlists that use them.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :return: The page.
    """
    types = setlist_types(db, ctx.group)
    # The defaults of a group without types are created on the first visit
    db.commit()
    rows = [(item, setlist_count(db, item)) for item in types]
    return templates.TemplateResponse(
        request,
        "setlist_types/list.html",
        {"ctx": ctx, "rows": rows, "base": base_path(ctx)},
    )


@router.post("", response_model=None)
def create_type_route(
    request: Request, ctx: WriteAccess, db: DbSession, name: Annotated[str, Form()] = ""
) -> RedirectResponse:
    """Adds a type at the end of the list.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param name: Name as entered.
    :return: Redirect to the page, with a toast.
    """
    try:
        setlist_type = create_type(db, ctx.group, name)
    except SetlistTypeError as error:
        db.rollback()
        return refuse(request, error, base_path(ctx), "name")
    db.commit()
    flash(request, _("Typ „%(name)s“ angelegt.") % {"name": setlist_type.name})
    return redirect_to(base_path(ctx))


@router.post("/{setlist_type_id}", response_model=None)
def rename_type_route(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    setlist_type: TypeByPath,
    name: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Renames a type.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param setlist_type: Type from the path.
    :param name: New name as entered.
    :return: Redirect to the page, with a toast.
    """
    try:
        rename_type(db, setlist_type, name)
    except SetlistTypeError as error:
        db.rollback()
        return refuse(request, error, base_path(ctx), "name")
    db.commit()
    flash(request, _("Typ gespeichert."))
    return redirect_to(f"{base_path(ctx)}#type-{setlist_type.id}")


@router.post("/{setlist_type_id}/move", response_model=None)
def move_type_route(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    setlist_type: TypeByPath,
    direction: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Moves a type one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param setlist_type: Type from the path.
    :param direction: ``up`` or ``down``.
    :return: Redirect to the page.
    """
    try:
        move_type(db, setlist_type, direction)
    except SetlistTypeError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
        return redirect_to(base_path(ctx))
    db.commit()
    return redirect_to(f"{base_path(ctx)}#type-{setlist_type.id}")


@router.post("/{setlist_type_id}/delete", response_model=None)
def delete_type_route(
    request: Request, ctx: WriteAccess, db: DbSession, setlist_type: TypeByPath
) -> RedirectResponse:
    """Deletes a type that no setlist uses and that is not the last one.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param setlist_type: Type from the path.
    :return: Redirect to the page, with a toast.
    """
    name = setlist_type.name
    try:
        delete_type(db, setlist_type)
    except SetlistTypeError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
        return redirect_to(base_path(ctx))
    db.commit()
    flash(request, _("Typ „%(name)s“ gelöscht.") % {"name": name})
    return redirect_to(base_path(ctx))
