# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the short links: ``/l/{code}`` leads to the object, ``qr.svg``/``qr.png`` draw its code.

The routes lie outside ``/g/{slug}`` on purpose: a printed code must not depend on the slug of
the group. Without login the user goes to the login and comes back; after that every check of the
object's page applies (``links.service.resolve_code``). Opening counts in the statistics,
drawing the QR code does not.
"""

from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import RedirectResponse, Response

from tutti.auth.session import CurrentUser
from tutti.db import DbSession
from tutti.links.qr import MAX_PNG_SIZE, MIN_PNG_SIZE, qr_png, qr_svg
from tutti.links.service import count_open, link_url, resolve_code
from tutti.ratelimit import enforce

router = APIRouter(prefix="/l", tags=["links"])

# What a QR code leads to never changes; private, because the answer needs a login
QR_CACHE = "private, max-age=86400"


@router.get("/{code}")
def open_link(request: Request, user: CurrentUser, db: DbSession, code: str) -> RedirectResponse:
    """Leads from a scanned code to the page of the object.

    :param request: Current request.
    :param user: The logged-in user; without login the user goes to the login and back here.
    :param db: Database session of the request.
    :param code: The code, case and dashes do not matter.
    :return: Redirect to the page of the object in its group.
    :raises HTTPException: 404 for unknown codes, outsiders, switched off modules and deleted
        objects, 403 without the permission of the kind, 429 when codes are tried too fast.
    """
    enforce(request, "links", str(user.id))
    resolved = resolve_code(db, request, user, code)
    count_open(db, resolved)
    db.commit()
    return RedirectResponse(
        f"/g/{resolved.ctx.group.slug}{resolved.target.path}", status.HTTP_303_SEE_OTHER
    )


@router.get("/{code}/qr.svg", response_class=Response)
def qr_code_svg(request: Request, user: CurrentUser, db: DbSession, code: str) -> Response:
    """Draws the QR code of a short link as SVG with the Tutti sign, for the page of the object.

    :param request: Current request.
    :param user: The logged-in user.
    :param db: Database session of the request.
    :param code: The code.
    :return: The SVG.
    :raises HTTPException: As ``open_link``.
    """
    enforce(request, "links", str(user.id))
    resolved = resolve_code(db, request, user, code)
    return Response(
        qr_svg(link_url(request.app.state.settings, resolved.link.code), sign=True),
        media_type="image/svg+xml",
        headers={"Cache-Control": QR_CACHE},
    )


@router.get("/{code}/qr.png", response_class=Response)
def qr_code_png(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    code: str,
    size: Annotated[int, Query(ge=MIN_PNG_SIZE, le=MAX_PNG_SIZE)] = 512,
    download: bool = False,
) -> Response:
    """Draws the QR code of a short link as PNG with the Tutti sign, for sharing or a large print.

    :param request: Current request.
    :param user: The logged-in user.
    :param db: Database session of the request.
    :param code: The code.
    :param size: Edge length in pixels.
    :param download: Send as attachment named after the code.
    :return: The PNG.
    :raises HTTPException: As ``open_link``.
    """
    enforce(request, "links", str(user.id))
    resolved = resolve_code(db, request, user, code)
    headers = {"Cache-Control": QR_CACHE}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="qr-{resolved.link.code}.png"'
    return Response(
        qr_png(link_url(request.app.state.settings, resolved.link.code), size, sign=True),
        media_type="image/png",
        headers=headers,
    )
