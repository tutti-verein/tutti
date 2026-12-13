# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the invitation to a general meeting (#755, part 3), below ``/g/{slug}/committee``.

``GET /meetings/{id}/invitation`` shows the text for the gazette or the website in a field to copy,
``…/invitation.txt`` serves it as a file and ``…/invitation.pdf`` as a PDF on the letterhead. They
need the read permission of the module (the registry); a sitting of the committee and a meeting of
another group answer 404. The invitation holds the points of the agenda that are not confidential,
never anything else. The members read the same through ``assembly_member_routes``.
"""

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import content_disposition
from tutti.groups.routes import not_found
from tutti.modules.ausschuss.assembly_invitation import (
    invitation_filename,
    invitation_of,
    invitation_pdf,
    invitation_text,
)
from tutti.modules.ausschuss.assembly_views import is_assembly
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


def pdf_answer(request: Request, db: DbSession, ctx: GroupAccess, meeting) -> Response:  # noqa: ANN001
    """Draws the invitation as PDF and answers with it.

    :param request: Current request, for the settings and the rate limit.
    :param db: Database session.
    :param ctx: Group context of the caller.
    :param meeting: The general meeting.
    :return: The PDF, shown in the browser and never cached.
    """
    enforce(request, "committee_pdf", str(ctx.user.id))
    content, filename = invitation_pdf(db, ctx, meeting, request.app.state.settings)
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", filename),
            "Cache-Control": "private, no-store",
        },
    )


def text_answer(db: DbSession, ctx: GroupAccess, meeting) -> Response:  # noqa: ANN001
    """Writes the invitation as a text file.

    :param db: Database session.
    :param ctx: Group context of the caller.
    :param meeting: The general meeting.
    :return: The text as a download, UTF-8.
    """
    text = invitation_text(invitation_of(db, ctx.group.name, meeting))
    return Response(
        text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(
                "attachment", invitation_filename(meeting, "txt")
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/meetings/{meeting_id}/invitation", response_class=HTMLResponse)
def invitation_page(
    request: Request, ctx: GroupAccess, db: DbSession, meeting: MeetingByPath
) -> HTMLResponse:
    """Shows the invitation as text to copy, with the links to the PDF and the text file.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The page.
    :raises HTTPException: 404 for a sitting of the committee.
    """
    if not is_assembly(meeting):
        raise not_found()
    base = meeting_path(ctx, meeting)
    return templates.TemplateResponse(
        request,
        "ausschuss/assembly_invitation.html",
        {
            "ctx": ctx,
            "meeting": meeting,
            "text": invitation_text(invitation_of(db, ctx.group.name, meeting)),
            "base": base,
            "pdf_url": f"{base}/invitation.pdf",
            "txt_url": f"{base}/invitation.txt",
        },
    )


@router.get("/meetings/{meeting_id}/invitation.pdf", response_class=Response)
def invitation_pdf_page(
    request: Request, ctx: GroupAccess, db: DbSession, meeting: MeetingByPath
) -> Response:
    """Prints the invitation.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The PDF.
    :raises HTTPException: 404 for a sitting of the committee.
    """
    if not is_assembly(meeting):
        raise not_found()
    return pdf_answer(request, db, ctx, meeting)


@router.get("/meetings/{meeting_id}/invitation.txt", response_class=Response)
def invitation_text_page(ctx: GroupAccess, db: DbSession, meeting: MeetingByPath) -> Response:
    """Serves the text of the invitation as a file.

    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The text file.
    :raises HTTPException: 404 for a sitting of the committee.
    """
    if not is_assembly(meeting):
        raise not_found()
    return text_answer(db, ctx, meeting)
