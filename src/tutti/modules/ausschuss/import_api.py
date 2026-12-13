# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for taking over old minutes (#603) below ``/api/v1/g/{slug}/committee``.

``POST /meetings/import`` is the simple way without an assistant (multipart: ``day``, ``title``,
``file``, optional ``confidential``): a taken-over meeting with the original as its document,
closed at once for a caller with ``ausschuss.freigeben`` and left as a draft otherwise.
``POST /meetings/{meeting_id}/import-close`` closes a taken-over meeting that was created with
``imported`` (``POST /meetings``) and written with the usual routes. Both need
``ausschuss.schreiben``; closing needs ``ausschuss.freigeben`` as well and is never possible for
an AI assistant (decision of #602): the original is only kept, a person closes. A confidential
original needs ``ausschuss.vertraulich``, so an assistant cannot set it either. The rules live in
``imports.py``.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.i18n import _
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    RELEASE,
    ApiCommitteeReleaseAccess,
    ApiCommitteeWriteAccess,
    refuse_assistant,
)
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import MAX_NAME, CommitteeError
from tutti.modules.ausschuss.documents import read_upload
from tutti.modules.ausschuss.imports import close_import, import_minutes
from tutti.modules.ausschuss.meetings import MeetingValues
from tutti.modules.ausschuss.meetings_api import CommitteeMeetingOut, MeetingByPath, meeting_out
from tutti.modules.inventar.attachment_files import AttachmentFileError
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


def require_confidential(ctx: ApiGroupAccess, confidential: bool) -> None:
    """Checks that only a caller with the right marks the original confidential.

    :param ctx: Group context of the request.
    :param confidential: The flag as sent.
    :raises HTTPException: 403 when it is set without ``ausschuss.vertraulich``.
    """
    if confidential and not ctx.can(CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, _("Für vertrauliche Dokumente fehlt das Recht.")
        )


@router.post("/meetings/import", status_code=status.HTTP_201_CREATED)
def import_minutes_api(
    request: Request,
    ctx: ApiCommitteeWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    day: Annotated[date, Form()],
    title: Annotated[str, Form(min_length=1, max_length=MAX_NAME)],
    confidential: Annotated[bool, Form()] = False,
) -> CommitteeMeetingOut:
    """Takes over old minutes: a taken-over meeting with the original file as its document.

    A caller with ``ausschuss.freigeben`` (not an assistant) gets the meeting closed at once,
    otherwise it stays a draft (status `review`) that somebody with the right closes with
    `import-close`. The meeting has the sections of the default template (if any), no line-up
    and no tasks.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param file: The original, a PDF or a picture, at most ``MAX_UPLOAD_MB``.
    :param day: Day of the meeting, today or earlier.
    :param title: Title of the meeting.
    :param confidential: The original needs ``ausschuss.vertraulich`` to be seen.
    :return: The new meeting.
    :raises HTTPException: 403 for ``confidential`` without ``ausschuss.vertraulich``, 409 for a
        full storage (code ``quota_exceeded``), 422 for a day ahead, a wrong file or a title
        that breaks a rule.
    """
    enforce(request, "upload", str(ctx.user.id))
    require_confidential(ctx, confidential)
    settings = request.app.state.settings
    try:
        meeting, _document = import_minutes(
            db,
            settings,
            ctx.group,
            ctx.user,
            MeetingValues(day=day, title=title),
            read_upload(file.file, settings),
            file.filename,
            confidential=confidential,
            close=ctx.can(RELEASE) and not ctx.assistant,
        )
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except AttachmentFileError as error:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return meeting_out(db, meeting, ctx)


@router.post("/meetings/{meeting_id}/import-close")
def import_close_api(
    ctx: ApiCommitteeReleaseAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeMeetingOut:
    """Closes a taken-over meeting ("Übernahme abschließen").

    The meeting goes straight to `final` from `review`, where taken-over meetings start: no
    signatures, no mail, no notification. Its open tasks are set to done and its decisions get
    the numbers of the year of the meeting (the next free ones, in the order of closing).

    :param ctx: Group context with ``ausschuss.freigeben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The closed meeting.
    :raises HTTPException: 403 always for a call through the MCP server (an assistant never
        closes minutes), 404 for a meeting of another group, 422 when the meeting was not taken
        over or is closed or cancelled already.
    """
    refuse_assistant(ctx, _("Das Abschließen einer Übernahme"))
    try:
        close_import(db, meeting, ctx.user)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    db.refresh(meeting)
    return meeting_out(db, meeting, ctx)
