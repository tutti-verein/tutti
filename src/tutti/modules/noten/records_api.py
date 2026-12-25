# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the history (#224) and the receipt (#228) of a score set.

Both need ``noten.schreiben``. The score set comes from the group check of the API, the history
from the shared helpers of ``tutti.history``, the receipt from the service of the module.
"""

from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response

from tutti.api.answers import UPLOADED, file_answer
from tutti.api.errors import refusal, refused_field
from tutti.api.paging import Paging
from tutti.db import DbSession
from tutti.history.service import add_correction, events_page, history_kind_for
from tutti.history.views import (
    CorrectionInput,
    EventOut,
    EventPageOut,
    event_out,
    event_page_out,
    may_see_recipients,
)
from tutti.i18n import N_, _
from tutti.modules.noten.access import ApiWriteAccess
from tutti.modules.noten.api import GroupScoreSet, PurchaseOut, purchase_of
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.scores.receipt import (
    PurchaseError,
    ReceiptMissingError,
    ScoreSetGoneError,
    receipt_response,
    remove_receipt,
    replace_receipt,
)
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/scores/{score_set_id}", tags=["noten"])

RECEIPT_MISSING = N_("Zu diesem Notensatz gibt es keinen Beleg.")


@router.get("/events")
def list_score_set_events(
    ctx: ApiWriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    paging: Paging,
    event: Annotated[str | None, Query(max_length=32, description="Only this event")] = None,
) -> EventPageOut:
    """Returns the history of a score set, newest first.

    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param paging: Wanted page.
    :param event: Only this event.
    :return: The page.
    """
    kind = history_kind_for(ctx, SCORE_SET_KIND)
    page_data = events_page(
        db,
        ctx.group.id,
        kind.key,
        score_set.id,
        event=event,
        page=paging.page,
        page_size=paging.per_page,
    )
    return event_page_out(page_data, paging, kind, may_see_recipients(ctx, kind))


@router.post("/events", status_code=status.HTTP_201_CREATED)
def add_score_set_correction(
    ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession, data: CorrectionInput
) -> EventOut:
    """Adds a correction to the history of a score set; earlier events stay unchanged.

    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param data: Text of the correction.
    :return: The new event.
    :raises HTTPException: 422 for a blank note.
    """
    kind = history_kind_for(ctx, SCORE_SET_KIND, write=True)
    note = data.note.strip()
    if not note:
        raise refused_field("note", _("Bitte eine Notiz angeben."))
    entry = add_correction(db, ctx, kind, score_set.id, note)
    db.commit()
    return event_out(kind, entry, may_see_recipients(ctx, kind))


@router.put("/receipt")
def upload_receipt(
    request: Request,
    ctx: ApiWriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    file: Annotated[UploadFile, File(description="Invoice as PDF, JPEG or PNG, at most 10 MB")],
) -> PurchaseOut:
    """Stores the receipt of a score set, replacing an earlier one.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param file: The receipt.
    :return: The purchase data with the new receipt.
    :raises HTTPException: 422 for a wrong file, 409 with code ``quota_exceeded`` when the
        storage of the account is full.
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
        raise api_error(error) from error
    except PurchaseError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except ScoreSetGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    purchase = purchase_of(score_set, ctx)
    # The route needs noten.schreiben, so the purchase data are always filled
    assert purchase is not None
    return purchase


@router.get("/receipt", response_class=Response, responses=file_answer(UPLOADED, ranges=True))
def download_receipt(request: Request, ctx: ApiWriteAccess, score_set: GroupScoreSet) -> Response:
    """Sends the receipt of a score set with its media type.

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


@router.delete("/receipt", status_code=status.HTTP_204_NO_CONTENT)
def delete_receipt(
    request: Request, ctx: ApiWriteAccess, score_set: GroupScoreSet, db: DbSession
) -> Response:
    """Deletes the receipt of a score set; the other purchase data stay.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 without receipt.
    """
    try:
        remove_receipt(db, request.app.state.settings, ctx.group.account_id, score_set)
    except ReceiptMissingError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(RECEIPT_MISSING)) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)
