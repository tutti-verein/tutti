# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes for taking over old minutes (#603), below ``/g/{slug}/committee/meetings``.

``POST /meetings/import`` is the dialog "Altes Protokoll übernehmen" of the list of meetings
(day, title, the original as a file, "Dokument vertraulich"): a taken-over meeting with the
original as its document. With ``ausschuss.freigeben`` it is closed at once, otherwise it stays a
taken-over draft. ``POST /meetings/{meeting_id}/import-close`` is the button "Übernahme
abschließen" of the page of a taken-over meeting (``ausschuss.freigeben``). Adding needs
``ausschuss.schreiben`` and, for a confidential original, ``ausschuss.vertraulich`` (403 without).
A meeting of another group answers 404. A refused entry comes back as a toast. The rules live in
``imports.py``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse

from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.models import AttachmentKind
from tutti.modules.ausschuss.access import (
    RELEASE,
    CommitteeReleaseAccess,
    CommitteeUploadAccess,
    hold_after_upload,
    require_confidential,
)
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.documents import store_file
from tutti.modules.ausschuss.imports import close_import, import_minutes
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path, meetings_page
from tutti.modules.ausschuss.meetings import MeetingValues, check_taken_over
from tutti.modules.ausschuss.setup_forms import parse_date, refuse
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


@router.post("/meetings/import", response_model=None)
def import_minutes_route(
    request: Request,
    ctx: CommitteeUploadAccess,
    db: DbSession,
    file: Annotated[UploadFile | None, File()] = None,
    day: Annotated[str, Form(max_length=20)] = "",
    title: Annotated[str, Form(max_length=200)] = "",
    confidential: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Takes over old minutes: a meeting with the original file as its document.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``; ``ausschuss.freigeben`` closes the
        meeting at once.
    :param db: Database session of the request.
    :param file: The original, a PDF or a picture, at most ``MAX_UPLOAD_MB``.
    :param day: Day of the meeting, today or earlier.
    :param title: Title of the meeting.
    :param confidential: ``1`` when the box "Dokument vertraulich" is ticked.
    :return: Redirect to the new meeting, or back to the list with a toast.
    :raises HTTPException: 403 for a confidential original without ``ausschuss.vertraulich``, 409
        when the storage of the account is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    wants_confidential = confidential == "1"
    require_confidential(ctx, wants_confidential)
    settings = request.app.state.settings
    try:
        parsed_day = parse_date(day, "day")
        if parsed_day is None:
            raise CommitteeError(_("Bitte einen Tag eingeben."), "day")
        if file is None or not file.filename:
            raise CommitteeError(_("Bitte die Datei des Protokolls auswählen."), "file")
        values = MeetingValues(day=parsed_day, title=title.strip() or None)
        check_taken_over(values)
        content = read_upload(file.file, settings)
        stored = store_file(
            db,
            settings,
            ctx.group.id,
            uuid.uuid4(),
            AttachmentKind.DOCUMENT,
            content,
            file.filename,
        )
        ctx = hold_after_upload(request, db, ctx)
        require_confidential(ctx, wants_confidential)
        meeting, _document = import_minutes(
            db,
            settings,
            ctx.group,
            ctx.user,
            values,
            stored,
            confidential=wants_confidential,
            close=ctx.can(RELEASE),
        )
    except QuotaExceededError as quota:
        db.rollback()
        raise web_error(quota) from quota
    except AttachmentFileError as refused_file:
        db.rollback()
        return refuse(request, CommitteeError(str(refused_file), "file"), meetings_page(ctx))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meetings_page(ctx))
    db.commit()
    flash(
        request,
        _("Protokoll „{title}“ übernommen.").format(title=meeting.title)
        if ctx.can(RELEASE)
        else _("Protokoll „{title}“ als Entwurf übernommen, bitte abschließen lassen.").format(
            title=meeting.title
        ),
    )
    return redirect_to(meeting_path(ctx, meeting))


@router.post("/meetings/{meeting_id}/import-close", response_model=None)
def import_close_route(
    request: Request,
    ctx: CommitteeReleaseAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> RedirectResponse:
    """Closes a taken-over meeting: straight to final, without signatures, mails or open tasks.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.freigeben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Redirect to the meeting with a toast, also for a refused closing.
    """
    try:
        close_import(db, meeting, ctx.user)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, meeting_path(ctx, meeting))
    db.commit()
    flash(request, _("Die Übernahme ist abgeschlossen."))
    return redirect_to(meeting_path(ctx, meeting))
