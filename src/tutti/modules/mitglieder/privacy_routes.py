# SPDX-License-Identifier: AGPL-3.0-or-later
"""Admin page "Datenschutz" of the member records (#724): retention periods and erasure.

``/g/{slug}/register/privacy`` shows the retention settings and the people whose period is over,
each with a button that opens a modal to erase their personal data (``erasure.py``). All routes
need ``mitglieder.einrichten`` (403 without); a person of another club answers 404. A refused
entry comes back as a red toast. The page is part of the administration (``admin_nav``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.access import GroupContext, RequirePermission
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.mitglieder import bank_log, erasure
from tutti.modules.mitglieder.access import PROTOCOL, RegisterSetupAccess, account_scope
from tutti.modules.mitglieder.people import RegisterPersonError, display_name, find_person
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/register/privacy", tags=["register"])
# The log of the access to bank data is read with its own right (the board has it, #724)
bank_log_router = APIRouter(prefix="/g/{slug}/register/bank-log", tags=["register"])
RegisterProtocolAccess = Annotated[GroupContext, Depends(RequirePermission(PROTOCOL))]


def base_path(ctx: RegisterSetupAccess) -> str:
    """Builds the path of the page.

    :param ctx: Group context.
    :return: ``/g/<slug>/register/privacy``.
    """
    return f"/g/{ctx.group.slug}/register/privacy"


@router.get("", response_class=HTMLResponse)
def privacy_page(request: Request, ctx: RegisterSetupAccess, db: DbSession) -> HTMLResponse:
    """Shows the retention settings and the people due for erasure.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :return: The page.
    """
    account_id = account_scope(ctx)
    return templates.TemplateResponse(
        request,
        "mitglieder/privacy.html",
        {
            "ctx": ctx,
            "base": base_path(ctx),
            "retention": erasure.retention(db, account_id),
            "due": [
                (entry, display_name(entry.person)) for entry in erasure.due_people(db, account_id)
            ],
        },
    )


def _months(text: str) -> int | None:
    """Reads a number of months from a form field.

    :param text: As entered.
    :return: The number, ``None`` for an empty field.
    :raises RegisterPersonError: 422 for text that is no whole number.
    """
    text = text.strip()
    if not text:
        return None
    if not text.isdigit():
        raise RegisterPersonError(_("Gib die Frist in ganzen Monaten an."), 422)
    return int(text)


@router.post("/settings", response_model=None)
def save_settings_route(
    request: Request,
    ctx: RegisterSetupAccess,
    db: DbSession,
    left_months: Annotated[str, Form(max_length=6)] = "",
    deceased_months: Annotated[str, Form(max_length=6)] = "",
    keep_chronicle: Annotated[str, Form(max_length=1)] = "",
) -> RedirectResponse:
    """Saves the retention settings of the club.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param left_months: Months after leaving.
    :param deceased_months: Months after death, empty for never.
    :param keep_chronicle: ``1`` to keep name, number, honours and periods after an erasure.
    :return: Redirect to the page with a toast.
    """
    target = base_path(ctx)
    try:
        months = _months(left_months)
        if months is None:
            raise RegisterPersonError(_("Gib die Frist nach dem Austritt an."), 422)
        erasure.set_retention(
            db, account_scope(ctx), months, _months(deceased_months), keep_chronicle == "1"
        )
    except RegisterPersonError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(target)
    db.commit()
    flash(request, _("Gespeichert."))
    return redirect_to(target)


@router.post("/{person_id}/erase", response_model=None)
def erase_route(
    request: Request, ctx: RegisterSetupAccess, db: DbSession, person_id: uuid.UUID
) -> RedirectResponse:
    """Erases the personal data of a person whose retention period is over.

    :param request: Current request, its settings name the file store.
    :param ctx: Group context with ``mitglieder.einrichten``.
    :param db: Database session of the request.
    :param person_id: Id from the path.
    :return: Redirect to the page with a toast.
    :raises HTTPException: 404 for a person of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
    except RegisterPersonError as error:
        raise not_found() from error
    target = base_path(ctx)
    try:
        erasure.erase_person(db, ctx, person, request.app.state.settings)
    except RegisterPersonError as error:
        db.rollback()
        flash(request, str(error), "danger")
        return redirect_to(target)
    db.commit()
    flash(request, _("Die Daten wurden gelöscht."))
    return redirect_to(target)


@bank_log_router.get("", response_class=HTMLResponse)
def bank_log_page(
    request: Request,
    ctx: RegisterProtocolAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
) -> HTMLResponse:
    """Shows who looked at or changed bank data, newest first.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.protokoll``.
    :param db: Database session of the request.
    :param page: Page number from 1.
    :return: The page; it shows no bank value.
    """
    return templates.TemplateResponse(
        request,
        "mitglieder/bank_log.html",
        {
            "ctx": ctx,
            "base": f"/g/{ctx.group.slug}/register/bank-log",
            "log": bank_log.list_log(db, account_scope(ctx), page),
        },
    )
