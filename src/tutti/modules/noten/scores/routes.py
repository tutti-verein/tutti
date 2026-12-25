# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes for uploading, downloading and deleting the PDF files of a score set."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.i18n import _
from tutti.models import Instrument, ScoreFile, ScoreSet
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.catalog.routes import GroupScoreSet
from tutti.modules.noten.delivery import FILE_MISSING, part_response
from tutti.modules.noten.scores.files import UnknownInstrumentError, change_file, remove_file
from tutti.modules.noten.scores.lineup import refresh_status
from tutti.modules.noten.scores.service import (
    DuplicateFileError,
    ScoreSetGoneError,
    add_score_file,
)
from tutti.parts import MAX_PART_LENGTH, MAX_TUNING_LENGTH, clean_part, clean_tuning
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download
from tutti.storage import RejectedUploadError, score_file_key

router = APIRouter(prefix="/g/{slug}/scores/{score_set_id}/files")


def file_key(score_set: ScoreSet, stored_name: str) -> str:
    """Returns the storage key of a file of a score set.

    :param score_set: Score set the file belongs to.
    :param stored_name: Generated name of the file.
    :return: Key in the file store.
    """
    return score_file_key(score_set.group_id, score_set.id, stored_name)


def get_score_file(file_id: uuid.UUID, score_set: GroupScoreSet, db: DbSession) -> ScoreFile:
    """Loads the file of the path, restricted to the score set of the path.

    :param file_id: Id from the path.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The file.
    :raises HTTPException: 404 when it does not belong to the score set.
    """
    score_file = db.get(ScoreFile, file_id)
    if score_file is None or score_file.score_set_id != score_set.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return score_file


GroupScoreFile = Annotated[ScoreFile, Depends(get_score_file)]


def is_first_request(request: Request) -> bool:
    """Tells whether a request starts a file transfer, not continues one.

    :param request: Current request.
    :return: ``False`` for a range request that does not start at byte 0.
    """
    header = request.headers.get("range", "")
    if not header.startswith("bytes="):
        return True
    start = header.removeprefix("bytes=").split("-", 1)[0]
    return start in ("", "0")


@router.post("")
def upload_file(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    instrument_id: Annotated[uuid.UUID | None, Form()] = None,
    part: Annotated[str | None, Form(max_length=MAX_PART_LENGTH)] = None,
    tuning: Annotated[str | None, Form(max_length=MAX_TUNING_LENGTH)] = None,
) -> Response:
    """Stores an uploaded PDF and adds it to the score set.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param db: Database session of the request.
    :param file: Uploaded PDF.
    :param instrument_id: Instrument of the part, empty for other material.
    :param part: Part designation ("2", "Solo", "1+2"), ignored for scores.
    :param tuning: Tuning of the part ("B", "Es"), ignored for scores.
    :return: Redirect to the score set showing all parts.
    :raises HTTPException: 400 for invalid or duplicate files, 404 for unknown instruments.
    """
    instrument = db.get(Instrument, instrument_id) if instrument_id else None
    if instrument_id and instrument is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    enforce(request, "upload", str(ctx.user.id))
    try:
        add_score_file(
            db,
            request.app.state.settings,
            ctx.group,
            score_set,
            ctx.user,
            file.file,
            instrument,
            clean_part(part),
            clean_tuning(tuning),
        )
    except QuotaExceededError as error:
        raise web_error(error) from error
    except RejectedUploadError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, error.message) from error
    except DuplicateFileError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error
    except ScoreSetGoneError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    refresh_status(db, score_set)
    flash(request, _("Datei hochgeladen."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}?voices=all", status.HTTP_303_SEE_OTHER
    )


@router.get("/{file_id}")
def download_file(
    request: Request,
    ctx: GroupAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
    disposition: Literal["attachment", "inline"] = "attachment",
) -> Response:
    """Sends a PDF file with its metadata, as download or for viewing in the browser.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request, the access is counted.
    :param disposition: ``attachment`` to download, ``inline`` to view.
    :return: The PDF.
    :raises HTTPException: 404 when the file is missing in the storage.
    """
    store = file_store(request.app.state.settings)
    if store.size(file_key(score_set, score_file.stored_name)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING))
    # Only real downloads count: viewing in the browser and the follow-up range requests of a
    # PDF viewer would inflate the list of the most downloaded score sets
    if disposition == "attachment" and is_first_request(request):
        count_download(db, ctx.group, score_set.id)
        db.commit()
    return part_response(request, score_set, score_file, disposition)


@router.post("/{file_id}/edit")
def edit_file(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
    instrument_id: Annotated[uuid.UUID | None, Form()] = None,
    part: Annotated[str | None, Form(max_length=MAX_PART_LENGTH)] = None,
    tuning: Annotated[str | None, Form(max_length=MAX_TUNING_LENGTH)] = None,
) -> Response:
    """Changes instrument, tuning and part of a stored file, without uploading it again (#284).

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request.
    :param instrument_id: New instrument, empty for other material.
    :param part: Part designation ("2", "Solo", "1+2"), ignored for scores.
    :param tuning: Tuning of the part ("B", "Es"), ignored for scores.
    :return: Redirect to the score set showing all parts, the file's group unfolded (``open``).
    :raises HTTPException: 404 for an unknown instrument.
    """
    try:
        changed = change_file(db, score_set, score_file, instrument_id, tuning, part)
    except UnknownInstrumentError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    if changed:
        flash(request, _("Stimme gespeichert: {label}.").format(label=score_file.label))
    else:
        flash(request, _("Keine Änderung."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}?voices=all&open={score_file.id}#file-{score_file.id}",
        status.HTTP_303_SEE_OTHER,
    )


@router.post("/{file_id}/delete")
def delete_file(
    request: Request,
    ctx: WriteAccess,
    score_set: GroupScoreSet,
    score_file: GroupScoreFile,
    db: DbSession,
) -> Response:
    """Deletes a PDF file from the database and the storage.

    :param request: Current request.
    :param ctx: Group context, editor role or higher.
    :param score_set: Score set from the path, already checked against the group.
    :param score_file: File from the path.
    :param db: Database session of the request.
    :return: Redirect to the score set showing all parts.
    """
    remove_file(db, request.app.state.settings, score_set, score_file)
    flash(request, _("Datei gelöscht."))
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}?voices=all", status.HTTP_303_SEE_OTHER
    )
