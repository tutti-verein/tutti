# SPDX-License-Identifier: AGPL-3.0-or-later
"""PDF routes of the regulations of the club in the API (#752, part 3).

``GET /bylaws/{bylaw_id}/versions/{version_id}.pdf`` draws a version,
``GET /bylaws/{bylaw_id}/current.pdf`` the version in force (404 while none is), ``GET
/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf?to_version_id={id}`` the comparison of two
versions, both in the print design of the group (the comparison is meant as an attachment of the
invitation to the general assembly). The rights and the visibility are those of ``bylaws_api``:
reading needs ``ausschuss.satzung``, ``ausschuss.lesen`` or ``ausschuss.vorlagen``, a draft or an
adopted version exists for ``ausschuss.vorlagen`` only (404 for everybody else). This router comes
before the one of ``bylaws_api`` so ``…/{version_id}.pdf`` is not taken for a version id.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from tutti.db import DbSession
from tutti.groups.routes import not_found
from tutti.modules.ausschuss import bylaw_read
from tutti.modules.ausschuss.access import ApiBylawReadAccess
from tutti.modules.ausschuss.bylaw_pdf import draw_compare_answer, draw_version_answer
from tutti.modules.ausschuss.bylaws_api import BylawByPath, VersionByPath, get_version

router = APIRouter(prefix="/api/v1/g/{slug}/committee/bylaws", tags=["committee"])

_PDF = {200: {"content": {"application/pdf": {}}, "description": "The PDF file"}}


@router.get("/{bylaw_id}/current.pdf", response_class=Response, responses=_PDF)
def get_current_pdf(
    request: Request, ctx: ApiBylawReadAccess, db: DbSession, bylaw: BylawByPath
) -> Response:
    """Draws the version in force of a regulation as a PDF.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param bylaw: The regulation of the path.
    :return: The PDF (`application/pdf`); 404 while no version is in force.
    """
    try:
        version = bylaw_read.version_in_force(db, bylaw)
    except LookupError:
        raise not_found() from None
    return draw_version_answer(request, db, ctx, bylaw, version)


@router.get("/{bylaw_id}/versions/{version_id}.pdf", response_class=Response, responses=_PDF)
def get_version_pdf(
    request: Request,
    ctx: ApiBylawReadAccess,
    db: DbSession,
    bylaw: BylawByPath,
    version: VersionByPath,
) -> Response:
    """Draws a version of a regulation as a PDF.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param bylaw: The regulation of the path.
    :param version: The version of the path.
    :return: The PDF (`application/pdf`); 404 for a draft or adopted version without
        `ausschuss.vorlagen`.
    """
    return draw_version_answer(request, db, ctx, bylaw, version)


@router.get("/{bylaw_id}/versions/{version_id}/diff.pdf", response_class=Response, responses=_PDF)
def get_diff_pdf(
    request: Request,
    ctx: ApiBylawReadAccess,
    db: DbSession,
    bylaw: BylawByPath,
    version: VersionByPath,
    to_version_id: Annotated[
        uuid.UUID, Query(description="Id of the later version of the same regulation")
    ],
) -> Response:
    """Draws the comparison of two versions of a regulation as a PDF.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param bylaw: The regulation of the path.
    :param version: The earlier version of the path.
    :param to_version_id: The version to compare with.
    :return: The PDF (`application/pdf`); 404 when `to_version_id` is not a version of this
        regulation the caller may see.
    """
    return draw_compare_answer(
        request, db, ctx, bylaw, version, get_version(to_version_id, bylaw, ctx, db)
    )
