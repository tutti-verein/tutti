# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the short links for the app: resolve a scanned code, fetch its QR code.

The app scans a code of a server it knows, calls ``GET /api/v1/links/{code}`` and then loads the
object from the returned API path (or from its offline folder). Same rules as ``/l/{code}``:
membership via the Bearer token, 404 for everything an outsider must not learn.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import Field

from tutti.access import ApiUser
from tutti.api.answers import PNG, SVG, file_answer
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.display_text import shown
from tutti.links.qr import MAX_PNG_SIZE, MIN_PNG_SIZE, qr_png, qr_svg
from tutti.links.routes import QR_CACHE
from tutti.links.service import count_open, link_url, resolve_code
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/links", tags=["links"])


class LinkOut(ResponseModel):
    """What a short link leads to."""

    code: str = Field(description="The code in stored form, upper case")
    url: str = Field(description="Full address of the short link, as in the QR code")
    kind: str = Field(description="Kind of the object, <module>.<object>, e.g. noten.score_set")
    kind_label: str = Field(description="German name of the kind, e.g. Notensatz")
    group: str = Field(description="Slug of the group the object belongs to")
    group_name: str
    object_id: uuid.UUID
    label: str = Field(description="Name of the object")
    number: str | None = Field(description="Archive or inventory number")
    web_path: str = Field(description="Path of the page of the object, e.g. /g/<slug>/scores/<id>")
    api_path: str = Field(description="Path of the object in the API, e.g. /api/v1/g/<slug>/…")


@router.get("/{code}")
def resolve_link(request: Request, user: ApiUser, db: DbSession, code: str) -> LinkOut:
    """Resolves a scanned code to its object; counts as an opened short link.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param code: The code, case and dashes do not matter.
    :return: Kind, group and paths of the object.
    :raises HTTPException: 404 for unknown codes, outsiders, switched off modules and deleted
        objects, 403 without the permission of the kind, 429 when codes are tried too fast.
    """
    enforce(request, "links", str(user.id))
    resolved = resolve_code(db, request, user, code)
    count_open(db, resolved)
    db.commit()
    group = resolved.ctx.group
    target = resolved.target
    return LinkOut(
        code=resolved.link.code,
        url=link_url(request.app.state.settings, resolved.link.code),
        kind=resolved.kind.key,
        kind_label=shown(resolved.kind.label),
        group=group.slug,
        group_name=group.name,
        object_id=resolved.link.object_id,
        label=target.label,
        number=target.number or None,
        web_path=f"/g/{group.slug}{target.path}",
        api_path=f"/api/v1/g/{group.slug}{target.api_path}",
    )


@router.get("/{code}/qr", response_class=Response, responses=file_answer(PNG, SVG))
def link_qr(
    request: Request,
    user: ApiUser,
    db: DbSession,
    code: str,
    format: Annotated[Literal["svg", "png"], Query(description="svg or png")] = "svg",
    size: Annotated[
        int, Query(ge=MIN_PNG_SIZE, le=MAX_PNG_SIZE, description="Edge length of the PNG")
    ] = 512,
    sign: Annotated[
        bool,
        Query(
            description="Put the Tutti sign in the middle, for large codes on screen; without it "
            "the code is plain and reads best when small"
        ),
    ] = False,
) -> Response:
    """Draws the QR code of a short link; does not count as opened.

    :param request: Current request.
    :param user: User of the Bearer token.
    :param db: Database session of the request.
    :param code: The code.
    :param format: ``svg`` (default) or ``png``.
    :param size: Edge length of the PNG in pixels.
    :param sign: Draw the Tutti sign in the middle, off by default (#1342).
    :return: The picture.
    :raises HTTPException: As ``resolve_link``.
    """
    enforce(request, "links", str(user.id))
    resolved = resolve_code(db, request, user, code)
    url = link_url(request.app.state.settings, resolved.link.code)
    headers = {"Cache-Control": QR_CACHE}
    if format == "png":
        return Response(qr_png(url, size, sign=sign), media_type="image/png", headers=headers)
    return Response(qr_svg(url, sign=sign), media_type="image/svg+xml", headers=headers)
