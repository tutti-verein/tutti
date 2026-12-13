# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes of the PDF of the agenda and the minutes (#599), below ``/g/{slug}/committee``.

``GET /meetings/{id}/agenda.pdf`` and ``GET /meetings/{id}/minutes.pdf`` with the choices as query
parameters: ``confidential`` (the full version, 403 without ``ausschuss.vertraulich``),
``hide_empty``, ``omit_preparation`` and ``signature_lines``. Reading needs the read permission of
the module (the registry); a meeting of another group is 404. The page opens them from the dialog
"PDF" with a plain GET form.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.modules.ausschuss.meeting_routes import MeetingByPath
from tutti.modules.ausschuss.pdf import PdfOptions, pdf_response
from tutti.modules.ausschuss.pdf_render import AGENDA, MINUTES

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


def _answer(
    what: str,
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    confidential: bool,
    options: PdfOptions,
) -> Response:
    """Draws one of the two PDFs.

    :param what: ``agenda`` or ``minutes``.
    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param confidential: Whether the full version is asked for.
    :param options: Layout choices.
    :return: The PDF.
    """
    return pdf_response(
        request, db, ctx, meeting, what=what, confidential=confidential, options=options
    )


@router.get("/meetings/{meeting_id}/agenda.pdf", response_class=Response)
def agenda_pdf_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    confidential: Annotated[bool, Query()] = False,
    hide_empty: Annotated[bool, Query()] = False,
    omit_preparation: Annotated[bool, Query()] = False,
    signature_lines: Annotated[bool, Query()] = False,
) -> Response:
    """Prints the agenda of a meeting.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param confidential: The version with the confidential items (needs the right).
    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Lines to sign (minutes only, ignored here).
    :return: The PDF, 403 for the full version without the right.
    """
    options = PdfOptions(hide_empty, omit_preparation, signature_lines)
    return _answer(AGENDA, request, ctx, db, meeting, confidential, options)


@router.get("/meetings/{meeting_id}/minutes.pdf", response_class=Response)
def minutes_pdf_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    confidential: Annotated[bool, Query()] = False,
    hide_empty: Annotated[bool, Query()] = False,
    omit_preparation: Annotated[bool, Query()] = False,
    signature_lines: Annotated[bool, Query()] = False,
) -> Response:
    """Prints the minutes of a meeting; a draft carries the watermark until they are closed.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param confidential: The version with the confidential items (needs the right).
    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Add lines to sign for the chair and who keeps the minutes.
    :return: The PDF, 403 for the full version without the right.
    """
    options = PdfOptions(hide_empty, omit_preparation, signature_lines)
    return _answer(MINUTES, request, ctx, db, meeting, confidential, options)
