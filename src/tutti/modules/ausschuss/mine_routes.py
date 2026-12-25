# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Aufgaben aus Sitzungen" under "Für mich" (#597): the member's own committee tasks.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the group has the module on, every route needs ``ausschuss.eigene`` and no read permission,
so musicians outside the committee tick off what the minutes gave them without seeing the
minutes. The page shows title, due day, day of the meeting, status and note, never the text of
the agenda item. Status and note are the only things a member changes. A task of another person,
of another group or without membership answers 404 like an unknown one (an app admin without
membership has no own tasks). A task handed over to a project is done and stays done here.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.ausschuss.access import CommitteeOwnAccess
from tutti.modules.ausschuss.common import MAX_TEXT, CommitteeError
from tutti.modules.ausschuss.personal import (
    MINE_PATH,
    RECENTLY_DONE_DAYS,
    my_open_tasks,
    my_recently_done,
    my_signatures,
    sign_path,
)
from tutti.modules.ausschuss.tasks import OWN_STATUSES, TASK_STATUS_LABELS, update_own_task
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee/mine", tags=["committee"])


@router.get("", response_class=HTMLResponse)
def my_committee_tasks_page(
    request: Request, ctx: CommitteeOwnAccess, db: DbSession
) -> HTMLResponse:
    """Shows the open tasks of the member and those finished in the last days.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.eigene``.
    :param db: Database session of the request.
    :return: The page.
    :raises HTTPException: 404 without membership.
    """
    if not ctx.is_member:
        raise not_found()
    return templates.TemplateResponse(
        request,
        "ausschuss/mine.html",
        {
            "ctx": ctx,
            "open_tasks": my_open_tasks(db, ctx),
            "done_tasks": my_recently_done(db, ctx),
            "done_days": RECENTLY_DONE_DAYS,
            "signatures": my_signatures(db, ctx),
            "sign_path": sign_path,
            "status_labels": TASK_STATUS_LABELS,
            "own_statuses": OWN_STATUSES,
            "max_note": MAX_TEXT,
            "mine_path": f"/g/{ctx.group.slug}{MINE_PATH}",
        },
    )


@router.post("/{committee_task_id}", response_model=None)
def change_my_committee_task(
    request: Request,
    committee_task_id: uuid.UUID,
    ctx: CommitteeOwnAccess,
    db: DbSession,
    status: Annotated[str, Form(max_length=16)] = "",
    note: Annotated[str | None, Form(max_length=MAX_TEXT)] = None,
) -> RedirectResponse:
    """Sets the status and the note of the member's own task.

    :param request: Current request.
    :param committee_task_id: Id of the task from the path.
    :param ctx: Group context with ``ausschuss.eigene``.
    :param db: Database session of the request.
    :param status: New status (`open`, `in_progress`, `done`), empty to leave it.
    :param note: New note (empty clears it); without the field the note stays.
    :return: Redirect back to the page.
    :raises HTTPException: 404 for another person's task, one of another group or without
        membership.
    """
    if not ctx.is_member:
        raise not_found()
    wanted = {value.value: value for value in OWN_STATUSES}
    if status and status not in wanted:
        flash(request, _("Diesen Status setzt der Ausschuss."), "danger", field="status")
        return redirect_to(f"/g/{ctx.group.slug}{MINE_PATH}")
    try:
        update_own_task(
            db,
            ctx.membership,
            committee_task_id,
            ctx.user,
            status=wanted[status] if status else None,
            note=note,
            note_given=note is not None,
        )
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
    else:
        db.commit()
        flash(request, _("Gespeichert."))
    return redirect_to(f"/g/{ctx.group.slug}{MINE_PATH}")
