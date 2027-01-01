# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web route for entering the honorary membership from the page "Ehrungen" (#1441).

The page (``due_page`` in ``honour_routes.py``) lists who has the honour of the honorary membership
and not the status, each with a dialog; this route takes the dialog. The rules live in
``honorary.py``. A refused entry comes back as a red toast and opens the dialog again.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, format_day
from tutti.modules.mitglieder import honorary as service
from tutti.modules.mitglieder.access import RegisterWriteAccess, account_scope
from tutti.modules.mitglieder.honour_routes import (
    due_path,
    parse_day,
    parse_year_or_none,
    refuse,
)
from tutti.modules.mitglieder.honours import RegisterHonourError, display_name, find_entry
from tutti.modules.mitglieder.people import RegisterPersonError, find_person

router = APIRouter(prefix="/g/{slug}/register/people/{person_id}/honours", tags=["register"])


@router.post("/{honour_entry_id}/honorary-status", response_model=None)
def honorary_status_route(
    request: Request,
    ctx: RegisterWriteAccess,
    db: DbSession,
    person_id: uuid.UUID,
    honour_entry_id: uuid.UUID,
    on: Annotated[str, Form(max_length=20)] = "",
    value_id: Annotated[uuid.UUID | None, Form()] = None,
    end_period_ids: Annotated[list[uuid.UUID] | None, Form()] = None,
    year: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Starts the honorary membership of a person and ends the checked statuses.

    :param request: Current request.
    :param ctx: Group context with ``mitglieder.bearbeiten``.
    :param db: Database session of the request.
    :param person_id: The person.
    :param honour_entry_id: The honour of the person.
    :param on: First day of the status.
    :param value_id: The status.
    :param end_period_ids: Checked statuses; nothing checked ends none.
    :param year: The year of the page, to go back to it.
    :return: Redirect to the page with a toast.
    :raises HTTPException: 404 for a person or honour of another club.
    """
    try:
        person = find_person(db, account_scope(ctx), person_id)
        found = find_entry(db, person, honour_entry_id)
    except (RegisterPersonError, RegisterHonourError) as error:
        raise not_found() from error
    target = due_path(ctx, parse_year_or_none(year))
    try:
        day = parse_day(on, "on")
        if day is None:
            raise RegisterHonourError(_("Bitte ein gültiges Datum eingeben."), 422, "on")
        result = service.enter_honorary(
            db, ctx, person, found, day, value_id=value_id, end_period_ids=end_period_ids or []
        )
    except (RegisterHonourError, RegisterPersonError) as error:
        db.rollback()
        # The dialog has one box per status, a message about one of them stands at the boxes
        return refuse(request, error, target, (error.field or "").partition(".")[0] or None)
    db.commit()
    flash(
        request,
        _("%(person)s ist ab %(day)s als „%(status)s“ eingetragen.")
        % {
            "person": display_name(person),
            "day": format_day(day),
            "status": result.added.period.name,
        },
    )
    if result.added.period.valid_to is not None:
        flash(
            request,
            _("Der Status endet am %(day)s, danach ist die Person ausgetreten oder verstorben.")
            % {"day": format_day(result.added.period.valid_to)},
        )
    if result.kept:
        flash(
            request,
            _("Daneben gilt weiter: %(statuses)s.") % {"statuses": ", ".join(result.kept)},
        )
    for warning in result.added.warnings:
        flash(request, warning, "warning", refused=False)
    return redirect_to(target)
