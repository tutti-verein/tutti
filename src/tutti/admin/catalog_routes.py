# SPDX-License-Identifier: AGPL-3.0-or-later
"""The reference catalog below ``/admin/catalog`` for app admins.

Reference pieces have no account (``Piece.account_id`` empty): every group may use them and none
may change them, editing one in a group makes a copy for its account. Only the operator maintains
them here. Every route depends on ``AdminUser``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response

from tutti.access import AdminUser
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import Piece
from tutti.modules.noten.catalog import reference
from tutti.templating import templates

router = APIRouter(prefix="/admin/catalog")

# The list shows at most this many pieces; the search narrows it down
LIST_LIMIT = 200


def get_reference_piece(piece_id: uuid.UUID, user: AdminUser, db: DbSession) -> Piece:
    """Loads a reference piece of the path.

    :param piece_id: Id from the path.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: The piece.
    :raises HTTPException: 404 for an unknown id or a piece that belongs to an account.
    """
    piece = reference.get_reference_piece(db, piece_id)
    if piece is None:
        raise not_found()
    return piece


ReferencePiece = Annotated[Piece, Depends(get_reference_piece)]


def render_list(
    request: Request, user: AdminUser, db: DbSession, q: str = "", error: str | None = None
) -> HTMLResponse:
    """Renders the list of reference pieces with the form for a new one.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param q: Search text, empty for all.
    :param error: Message shown above the form, the status is then 400.
    :return: Rendered page.
    """
    pieces, total = reference.list_reference_pieces(db, q, LIST_LIMIT)
    return templates.TemplateResponse(
        request,
        "admin/catalog.html",
        {"user": user, "pieces": pieces, "total": total, "q": q, "error": error},
        status_code=400 if error else 200,
    )


@router.get("", response_class=HTMLResponse)
def catalog_page(request: Request, user: AdminUser, db: DbSession, q: str = "") -> HTMLResponse:
    """Lists the reference pieces.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param q: Search text.
    :return: Rendered list.
    """
    return render_list(request, user, db, q)


@router.post("")
def add_piece(
    request: Request,
    user: AdminUser,
    db: DbSession,
    title: Annotated[str, Form()],
    composer: Annotated[str, Form()] = "",
    arranger: Annotated[str, Form()] = "",
    publisher: Annotated[str, Form()] = "",
    genre: Annotated[str, Form()] = "",
    gema_work_number: Annotated[str, Form()] = "",
) -> Response:
    """Adds a reference piece.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param title: Title of the piece.
    :param composer: Composer.
    :param arranger: Arranger.
    :param publisher: Publisher.
    :param genre: Genre.
    :param gema_work_number: GEMA work number.
    :return: Redirect to the list, or the list with an error.
    """
    try:
        reference.save_reference_piece(
            db,
            None,
            title,
            {
                "composer": composer,
                "arranger": arranger,
                "publisher": publisher,
                "genre": genre,
                "gema_work_number": gema_work_number,
            },
        )
    except reference.ReferencePieceError as error:
        return render_list(request, user, db, error=str(error))
    db.commit()
    flash(request, _("Stück aufgenommen."))
    return redirect_to("/admin/catalog")


@router.get("/{piece_id}", response_class=HTMLResponse)
def piece_page(request: Request, user: AdminUser, piece: ReferencePiece) -> HTMLResponse:
    """Shows the form of a reference piece.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param piece: Piece from the path.
    :return: Rendered form.
    """
    return templates.TemplateResponse(
        request, "admin/catalog_edit.html", {"user": user, "piece": piece, "error": None}
    )


@router.post("/{piece_id}")
def save_piece(
    request: Request,
    user: AdminUser,
    piece: ReferencePiece,
    db: DbSession,
    title: Annotated[str, Form()],
    composer: Annotated[str, Form()] = "",
    arranger: Annotated[str, Form()] = "",
    publisher: Annotated[str, Form()] = "",
    genre: Annotated[str, Form()] = "",
    gema_work_number: Annotated[str, Form()] = "",
) -> Response:
    """Saves a reference piece; copies already made for accounts stay as they are.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param piece: Piece from the path.
    :param db: Database session of the request.
    :param title: Title of the piece.
    :param composer: Composer.
    :param arranger: Arranger.
    :param publisher: Publisher.
    :param genre: Genre.
    :param gema_work_number: GEMA work number.
    :return: Redirect to the list, or the form with an error.
    """
    try:
        reference.save_reference_piece(
            db,
            piece,
            title,
            {
                "composer": composer,
                "arranger": arranger,
                "publisher": publisher,
                "genre": genre,
                "gema_work_number": gema_work_number,
            },
        )
    except reference.ReferencePieceError as error:
        return templates.TemplateResponse(
            request,
            "admin/catalog_edit.html",
            {"user": user, "piece": piece, "error": str(error)},
            status_code=400,
        )
    db.commit()
    flash(request, _("Stück gespeichert."))
    return redirect_to("/admin/catalog")


@router.post("/{piece_id}/delete")
def delete_piece(
    request: Request, user: AdminUser, piece: ReferencePiece, db: DbSession
) -> Response:
    """Deletes a reference piece that no score set uses.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param piece: Piece from the path.
    :param db: Database session of the request.
    :return: Redirect to the list, or the form with an error.
    """
    try:
        reference.delete_reference_piece(db, piece)
    except reference.ReferencePieceError as error:
        return templates.TemplateResponse(
            request,
            "admin/catalog_edit.html",
            {"user": user, "piece": piece, "error": str(error)},
            status_code=400,
        )
    db.commit()
    flash(request, _("Stück gelöscht."))
    return redirect_to("/admin/catalog")
