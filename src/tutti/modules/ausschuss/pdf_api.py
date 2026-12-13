# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the PDF of the agenda and the minutes (#599), below ``/api/v1/g/{slug}/committee``.

``GET /meetings/{meeting_id}/agenda.pdf`` and ``GET /meetings/{meeting_id}/minutes.pdf`` answer the
file (``application/pdf``, name in ``Content-Disposition``) instead of JSON. The query parameters
are those of the pages: ``confidential`` (403 without ``ausschuss.vertraulich``), ``hide_empty``,
``omit_preparation`` and ``signature_lines``. Reading is the read permission of the module; a
meeting of another group is 404.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from tutti.access import ApiGroupAccess
from tutti.db import DbSession
from tutti.modules.ausschuss.meetings_api import MeetingByPath
from tutti.modules.ausschuss.pdf import PdfOptions, pdf_response
from tutti.modules.ausschuss.pdf_render import AGENDA, MINUTES

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])

_PDF = {200: {"content": {"application/pdf": {}}, "description": "The PDF file"}}


@router.get("/meetings/{meeting_id}/agenda.pdf", response_class=Response, responses=_PDF)
def get_agenda_pdf(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    confidential: Annotated[
        bool,
        Query(description="The version with confidential items; needs `ausschuss.vertraulich`"),
    ] = False,
    hide_empty: Annotated[bool, Query(description="Leave out rubrics without content")] = False,
    omit_preparation: Annotated[bool, Query(description="Leave out the preparation")] = False,
    signature_lines: Annotated[bool, Query(description="Ignored for the agenda")] = False,
) -> Response:
    """Prints the agenda of a meeting as a PDF.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param confidential: The version with the confidential items (needs the right).
    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Not used by the agenda.
    :return: The PDF; 403 for the full version without the right.
    """
    options = PdfOptions(hide_empty, omit_preparation, signature_lines)
    return pdf_response(
        request, db, ctx, meeting, what=AGENDA, confidential=confidential, options=options
    )


@router.get("/meetings/{meeting_id}/minutes.pdf", response_class=Response, responses=_PDF)
def get_minutes_pdf(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    meeting: MeetingByPath,
    confidential: Annotated[
        bool,
        Query(description="The version with confidential items; needs `ausschuss.vertraulich`"),
    ] = False,
    hide_empty: Annotated[bool, Query(description="Leave out rubrics without content")] = False,
    omit_preparation: Annotated[bool, Query(description="Leave out the preparation")] = False,
    signature_lines: Annotated[
        bool, Query(description="Add lines to sign for chair and minute taker")
    ] = False,
) -> Response:
    """Prints the minutes of a meeting as a PDF, with the watermark until they are closed.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param confidential: The version with the confidential items (needs the right).
    :param hide_empty: Leave out rubrics without content.
    :param omit_preparation: Leave out the preparation of the items.
    :param signature_lines: Add lines to sign.
    :return: The PDF; 403 for the full version without the right.
    """
    options = PdfOptions(hide_empty, omit_preparation, signature_lines)
    return pdf_response(
        request, db, ctx, meeting, what=MINUTES, confidential=confidential, options=options
    )
