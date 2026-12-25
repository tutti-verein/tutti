# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the invitation and the minutes PDF of a general meeting (#971).

The pages ``assembly_document_routes`` and ``assembly_member_routes`` show the invitation as text
and PDF and the closed minutes as PDF. This file gives the same through the API, from the same
functions (``assembly_invitation``, ``pdf``), so page and API say the same:

* ``router`` below ``/api/v1/g/{slug}/committee``: ``GET /meetings/{id}/invitation`` (JSON with the
  text) and ``…/invitation.pdf`` for holders of ``ausschuss.lesen``. A sitting of the committee
  and a meeting of another group answer 404.
* ``member_router`` below ``/api/v1/g/{slug}/committee/assemblies``: the same two routes and
  ``GET /{id}/minutes.pdf`` for holders of ``ausschuss.satzung``, ``ausschuss.lesen`` or
  ``ausschuss.vorlagen``. The invitation is open to them from the announcement on, the minutes
  once they are closed, without confidential points and without the work of the committee.

Nothing confidential is ever in the invitation, whoever asks. The registry checks the module switch
and the read permission for ``router``; ``member_router`` is a personal router and names its right
itself.
"""

from datetime import date

from fastapi import APIRouter, Request, Response
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import ClockTime, ResponseModel
from tutti.db import DbSession
from tutti.models import CommitteeMeeting, MeetingStatus
from tutti.modules.ausschuss.access import READ, ApiBylawReadAccess
from tutti.modules.ausschuss.api import not_found
from tutti.modules.ausschuss.assembly_document_routes import pdf_answer
from tutti.modules.ausschuss.assembly_invitation import (
    Invitation,
    invitation_filename,
    invitation_of,
    invitation_text,
)
from tutti.modules.ausschuss.assembly_member_api import AssemblyByPath
from tutti.modules.ausschuss.assembly_rules import may_see_agenda
from tutti.modules.ausschuss.assembly_views import is_assembly
from tutti.modules.ausschuss.meetings_api import MeetingByPath
from tutti.modules.ausschuss.pdf import PdfOptions, pdf_response
from tutti.modules.ausschuss.pdf_render import MINUTES

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])
member_router = APIRouter(prefix="/api/v1/g/{slug}/committee/assemblies", tags=["committee"])

_PDF = {200: {"content": {"application/pdf": {}}, "description": "The PDF file"}}


class AssemblyInvitationSectionOut(ResponseModel):
    """A heading of the agenda with the titles of its points."""

    name: str
    points: list[str] = Field(description="Titles of the points that are not confidential")


class AssemblyInvitationAnnouncementOut(ResponseModel):
    """A change of the statute the agenda announces."""

    statute: str = Field(description="Title of the regulations")
    version: str = Field(description="Name of the new version; `Entwurf` or its translation")


class AssemblyInvitationOut(ResponseModel):
    """The invitation to a general meeting: its facts and the text for the gazette."""

    group_name: str
    title: str
    extraordinary: bool
    day: date
    starts_at: ClockTime | None = Field(serialization_alias="start_time")
    ends_at: ClockTime | None = Field(serialization_alias="end_time")
    location: str | None
    online_url: str | None
    notice_form: str | None = Field(description="How it is published, e.g. `Amtsblatt`")
    published_on: date | None = Field(description="Day it was published, `null` before")
    motion_deadline: date | None = Field(description="Last day for motions, `null` without one")
    sections: list[AssemblyInvitationSectionOut]
    announcements: list[AssemblyInvitationAnnouncementOut]
    text: str = Field(
        description="The invitation as plain text for the gazette or the website, UTF-8, the same "
        "as the page and the text file"
    )
    filename: str = Field(description="Name the PDF of the invitation is saved under")


def invitation_out(invitation: Invitation, meeting: CommitteeMeeting) -> AssemblyInvitationOut:
    """Converts an invitation.

    :param invitation: What the invitation says (``assembly_invitation.invitation_of``).
    :param meeting: The general meeting, for the file name.
    :return: The answer with the facts, the agenda and the finished text.
    """
    return AssemblyInvitationOut(
        group_name=invitation.group_name,
        title=invitation.title,
        extraordinary=invitation.extraordinary,
        day=invitation.day,
        starts_at=invitation.starts_at,
        ends_at=invitation.ends_at,
        location=invitation.location,
        online_url=invitation.online_url,
        notice_form=invitation.notice_form,
        published_on=invitation.published_on,
        motion_deadline=invitation.motion_deadline,
        sections=[
            AssemblyInvitationSectionOut(name=name, points=list(points))
            for name, points in invitation.sections
        ],
        announcements=[
            AssemblyInvitationAnnouncementOut(statute=each.statute, version=each.version)
            for each in invitation.announcements
        ],
        text=invitation_text(invitation),
        filename=invitation_filename(meeting, "pdf"),
    )


@router.get("/meetings/{meeting_id}/invitation")
def get_invitation(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> AssemblyInvitationOut:
    """Gives the invitation to a general meeting as data and as text.

    :param ctx: Group context of the request; the registry has checked the read permission.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The invitation; the agenda holds no confidential point and no preparation text.
    :raises HTTPException: 404 for a sitting of the committee.
    """
    if not is_assembly(meeting):
        raise not_found()
    return invitation_out(invitation_of(db, ctx.group.name, meeting), meeting)


@router.get("/meetings/{meeting_id}/invitation.pdf", response_class=Response, responses=_PDF)
def get_invitation_pdf(
    request: Request, ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> Response:
    """Prints the invitation to a general meeting on the letterhead of the group.

    :param request: Current request.
    :param ctx: Group context of the request; the registry has checked the read permission.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The PDF.
    :raises HTTPException: 404 for a sitting of the committee, 429 above the limit.
    """
    if not is_assembly(meeting):
        raise not_found()
    return pdf_answer(request, db, ctx, meeting)


@member_router.get("/{meeting_id}/invitation")
def get_member_invitation(
    ctx: ApiBylawReadAccess, db: DbSession, meeting: AssemblyByPath
) -> AssemblyInvitationOut:
    """Gives the invitation to a reader of the regulations once the agenda is open to them.

    :param ctx: Group context; ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path (404 when it is not visible to this reader).
    :return: The invitation, never with confidential points.
    :raises HTTPException: 404 while the invitation is not published for a reader without
        ``ausschuss.lesen``.
    """
    if not may_see_agenda(meeting, ctx.can(READ)):
        raise not_found()
    return invitation_out(invitation_of(db, ctx.group.name, meeting), meeting)


@member_router.get("/{meeting_id}/invitation.pdf", response_class=Response, responses=_PDF)
def get_member_invitation_pdf(
    request: Request, ctx: ApiBylawReadAccess, db: DbSession, meeting: AssemblyByPath
) -> Response:
    """Prints the invitation once the agenda is open to the reader.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The PDF.
    :raises HTTPException: 404 as for the invitation as data.
    """
    if not may_see_agenda(meeting, ctx.can(READ)):
        raise not_found()
    return pdf_answer(request, db, ctx, meeting)


@member_router.get("/{meeting_id}/minutes.pdf", response_class=Response, responses=_PDF)
def get_member_minutes_pdf(
    request: Request, ctx: ApiBylawReadAccess, db: DbSession, meeting: AssemblyByPath
) -> Response:
    """Prints the closed minutes without confidential points and without the work of the committee.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The PDF with the lines to sign.
    :raises HTTPException: 404 until the minutes are closed.
    """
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
