# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages for the receipt of a score set: upload, download and delete, with ``noten.schreiben``."""

from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response

from tutti.db import DbSession
from tutti.flash import flash
from tutti.i18n import N_, _
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.catalog.routes import GroupScoreSet
from tutti.modules.noten.scores.receipt import (
    PurchaseError,
    ReceiptMissingError,
    ScoreSetGoneError,
    receipt_response,
    remove_receipt,
    replace_receipt,
)
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/scores/{score_set_id}/receipt", tags=["receipt"])

RECEIPT_MISSING = N_("Zu diesem Notensatz gibt es keinen Beleg.")


def back(slug: str, score_set_id: object) -> RedirectResponse:
    """Redirects to the purchase data on the page of the score set.

    :param slug: Slug of the group.
    :param score_set_id: Id of the score set.
    :return: Redirect with 303.
    """
    return RedirectResponse(f"/g/{slug}/scores/{score_set_id}#kauf", status.HTTP_303_SEE_OTHER)


@router.post("")
def upload_receipt(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> Response:
    """Stores a receipt for a score set, replacing an earlier one.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param file: The invoice as PDF, JPEG or PNG.
    :return: Redirect to the score set.
    :raises HTTPException: 400 for a wrong file, 409 when the storage is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        replace_receipt(
            db,
            request.app.state.settings,
            ctx.group.account_id,
            score_set,
            file.file,
            file.filename,
        )
    except QuotaExceededError as error:
        raise web_error(error) from error
    except PurchaseError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    except ScoreSetGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    flash(request, _("Beleg gespeichert."))
    return back(ctx.group.slug, score_set.id)


@router.get("")
def download_receipt(request: Request, ctx: WriteAccess, score_set: GroupScoreSet) -> Response:
    """Sends the receipt of a score set.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :return: The file.
    :raises HTTPException: 404 without receipt.
    """
    try:
        return receipt_response(request, request.app.state.settings, score_set)
    except ReceiptMissingError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(RECEIPT_MISSING)) from error


@router.post("/delete")
def delete_receipt(
    request: Request, ctx: WriteAccess, score_set: GroupScoreSet, db: DbSession
) -> Response:
    """Deletes the receipt of a score set.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the score set.
    :raises HTTPException: 404 without receipt.
    """
    try:
        remove_receipt(db, request.app.state.settings, ctx.group.account_id, score_set)
    except ReceiptMissingError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(RECEIPT_MISSING)) from error
    flash(request, _("Beleg gelöscht."))
    return back(ctx.group.slug, score_set.id)
