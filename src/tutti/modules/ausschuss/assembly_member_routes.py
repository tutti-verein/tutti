# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages through which a member reads the general meetings of the club (#755, part 2).

Below ``/g/{slug}/committee/assemblies``. ``GET ""`` lists the general meetings the reader may
see, ``GET /{meeting_id}`` shows one: the agenda once the invitation was published and, once the
minutes are closed, the minutes without confidential parts. It is a personal router of the module
like the regulations (``bylaw_read_routes``): the registry checks the module switch only, every
route needs ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen`` (403 without), so
a member with ``ausschuss.satzung`` alone reads these pages and nothing else of the module. What is
visible is decided by the same functions as the JSON API (``assembly_member_api``), so both show
the same. A sitting of the committee, an unpublished meeting and one of another group answer 404.
"""

import uuid

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.models import CommitteeMeeting, MeetingStatus
from tutti.modules.ausschuss.access import READ, BylawReadAccess
from tutti.modules.ausschuss.assembly_document_routes import pdf_answer, text_answer
from tutti.modules.ausschuss.assembly_member_api import (
    listed_assemblies,
    member_agenda,
    member_minutes,
)
from tutti.modules.ausschuss.assembly_rules import may_see_agenda, visible_to_member
from tutti.modules.ausschuss.loading import meeting_in_group
from tutti.modules.ausschuss.pdf import PdfOptions, pdf_response
from tutti.modules.ausschuss.pdf_render import MINUTES
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee/assemblies", tags=["committee"])


@router.get("", response_class=HTMLResponse)
def list_assemblies_page(request: Request, ctx: BylawReadAccess, db: DbSession) -> HTMLResponse:
    """Lists the general meetings the reader may see, the latest first.

    :param request: Current request.
    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "ausschuss/assembly_list.html",
        {
            "ctx": ctx,
            "meetings": listed_assemblies(db, ctx.group.id, ctx.can(READ)),
            "base": f"/g/{ctx.group.slug}/committee/assemblies",
        },
    )


def _readable(db: DbSession, ctx: BylawReadAccess, meeting_id: uuid.UUID) -> CommitteeMeeting:
    """Loads a general meeting the reader may see.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting_id: Id from the path.
    :return: The meeting.
    :raises HTTPException: 404 for another group, a sitting of the committee, a cancelled one or
        one that is not published for this reader.
    """
    try:
        meeting = meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None
    if not visible_to_member(meeting, ctx.can(READ)):
        raise not_found()
    return meeting


@router.get("/{meeting_id}/invitation.pdf", response_class=Response)
def invitation_pdf_member(
    request: Request, ctx: BylawReadAccess, db: DbSession, meeting_id: uuid.UUID
) -> Response:
    """Prints the invitation once the agenda is open to the reader.

    :param request: Current request.
    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :param meeting_id: Id from the path.
    :return: The PDF.
    :raises HTTPException: 404 as for the agenda.
    """
    meeting = _readable(db, ctx, meeting_id)
    if not may_see_agenda(meeting, ctx.can(READ)):
        raise not_found()
    return pdf_answer(request, db, ctx, meeting)


@router.get("/{meeting_id}/invitation.txt", response_class=Response)
def invitation_text_member(ctx: BylawReadAccess, db: DbSession, meeting_id: uuid.UUID) -> Response:
    """Serves the text of the invitation once the agenda is open to the reader.

    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :param meeting_id: Id from the path.
    :return: The text file.
    :raises HTTPException: 404 as for the agenda.
    """
    meeting = _readable(db, ctx, meeting_id)
    if not may_see_agenda(meeting, ctx.can(READ)):
        raise not_found()
    return text_answer(db, ctx, meeting)


@router.get("/{meeting_id}/minutes.pdf", response_class=Response)
def minutes_pdf_member(
    request: Request, ctx: BylawReadAccess, db: DbSession, meeting_id: uuid.UUID
) -> Response:
    """Prints the closed minutes without confidential points and without the work of the committee.

    :param request: Current request.
    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :param meeting_id: Id from the path.
    :return: The PDF with the lines to sign.
    :raises HTTPException: 404 until the minutes are closed.
    """
    meeting = _readable(db, ctx, meeting_id)
    if meeting.status != MeetingStatus.FINAL:
        raise not_found()
    return pdf_response(
        request,
        db,
        ctx,
        meeting,
        what=MINUTES,
        confidential=False,
        options=PdfOptions(signature_lines=True, for_members=True),
    )


@router.get("/{meeting_id}", response_class=HTMLResponse)
def show_assembly_page(
    request: Request, ctx: BylawReadAccess, db: DbSession, meeting_id: uuid.UUID
) -> HTMLResponse:
    """Shows the agenda and the closed minutes of one general meeting.

    :param request: Current request.
    :param ctx: Group context with one of the rights to read the regulations.
    :param db: Database session of the request.
    :param meeting_id: Id from the path.
    :return: The page.
    :raises HTTPException: 404 for a meeting of another group, a sitting of the committee, a
        cancelled one or one whose invitation is not published yet.
    """
    try:
        meeting = meeting_in_group(db, ctx.group, meeting_id)
    except LookupError:
        raise not_found() from None
    can_read = ctx.can(READ)
    if not visible_to_member(meeting, can_read):
        raise not_found()
    return templates.TemplateResponse(
        request,
        "ausschuss/assembly_read.html",
        {
            "ctx": ctx,
            "meeting": meeting,
            "agenda": member_agenda(db, meeting) if may_see_agenda(meeting, can_read) else None,
            "minutes": member_minutes(db, meeting, can_read),
            "base": f"/g/{ctx.group.slug}/committee/assemblies",
        },
    )
