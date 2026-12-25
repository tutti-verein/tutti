# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the import assistant below ``/api/v1/g/{slug}/imports``, for editors only."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import Field
from sqlalchemy import func, select

from tutti.api.answers import PNG, file_answer
from tutti.api.errors import ApiError, refusal
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.paging import PageOut, Paging
from tutti.db import DbSession
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.i18n import _
from tutti.models import (
    ImportJob,
    ImportJobStatus,
    ImportPage,
    ImportPart,
    Instrument,
)
from tutti.modules.importer.access import ApiImportAccess
from tutti.modules.importer.confirm import (
    MAX_PAGES,
    MAX_PARTS,
    ConfirmError,
    ConfirmInput,
    ImportGoneError,
    PartInput,
    confirm_import,
)
from tutti.modules.importer.forscore import catalog_piece_id, checked_metadata
from tutti.modules.importer.forscore_upload import (
    BACKUP_REFUSED,
    NO_SETLISTS,
    SETLIST_PERMISSION,
    import_setlist_export,
    is_backup,
    is_setlist_export,
    read_upload,
)
from tutti.modules.importer.service import (
    create_job,
    delete_job,
    display_message,
    group_score_set,
    preview_png,
    queue_positions,
    review_target_sets,
)
from tutti.parts import MAX_PART_LENGTH, MAX_TUNING_LENGTH
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.storage import RejectedUploadError
from tutti.upload_limit import MAX_FORM_FILES

router = APIRouter(prefix="/api/v1/g/{slug}/imports", tags=["import"])


class ImportJobOut(ResponseModel):
    """A job of the import assistant."""

    id: uuid.UUID
    filename: str
    status: ImportJobStatus
    progress: int
    message: str | None
    page_count: int
    size_bytes: int
    created_at: datetime
    finished_at: datetime | None
    target_score_set_id: uuid.UUID | None = Field(
        default=None, description="Score set the parts should be added to, chosen at the upload"
    )
    queue_position: int | None = Field(
        default=None,
        description="Place among the waiting jobs of the own group (1 is next), `null` unless"
        " queued",
    )
    source: Literal["pdf", "forscore"] = Field(
        default="pdf",
        description="`forscore` for a PDF from a forScore setlist export (#390), `pdf` otherwise",
    )
    setlist_id: uuid.UUID | None = Field(
        default=None,
        description="Draft setlist of the forScore export; confirming puts the score set into it",
    )

    @classmethod
    def of(cls, job: ImportJob, positions: dict[uuid.UUID, int] | None = None) -> "ImportJobOut":
        """Builds the model from a job.

        :param job: The job.
        :param positions: Queue positions of the group from ``queue_positions``; left out for
            answers that need none.
        :return: The model.
        """
        return cls(
            id=job.id,
            filename=job.filename,
            status=job.status,
            progress=job.progress,
            message=display_message(job.message) if job.message else job.message,
            page_count=job.page_count,
            size_bytes=job.size_bytes,
            created_at=job.created_at,
            finished_at=job.finished_at,
            target_score_set_id=job.target_score_set_id,
            source="forscore" if job.source_metadata else "pdf",
            setlist_id=job.setlist_id,
            queue_position=(positions or {}).get(job.id),
        )


class ImportJobPage(PageOut[ImportJobOut]):
    """One page of the import jobs."""


def get_job(job_id: uuid.UUID, ctx: ApiImportAccess, db: DbSession) -> ImportJob:
    """Loads the job of the path, restricted to the group of the token's user.

    :param job_id: Id from the path.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: The job.
    :raises HTTPException: 404 when it belongs to another group.
    """
    job = db.scalar(
        select(ImportJob).where(ImportJob.id == job_id, ImportJob.group_id == ctx.group.id)
    )
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return job


@router.get("")
def list_imports(ctx: ApiImportAccess, db: DbSession, paging: Paging) -> ImportJobPage:
    """Lists the jobs of the group, newest first.

    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param paging: The page.
    :return: The jobs.
    """
    of_group = ImportJob.group_id == ctx.group.id
    total = db.scalar(select(func.count()).select_from(ImportJob).where(of_group)) or 0
    jobs = db.scalars(
        select(ImportJob)
        .where(of_group)
        .order_by(ImportJob.created_at.desc(), ImportJob.id.desc())
        .offset(paging.offset)
        .limit(paging.per_page)
    ).all()
    positions = queue_positions(db, ctx.group.id)
    return ImportJobPage(**paging.of(jobs, total, lambda job: ImportJobOut.of(job, positions)))


def refused_upload(place: int, message: str) -> ApiError:
    """Refuses one of the uploaded files.

    :param place: Its place among them, counted from 0.
    :param message: Text for the user with the name of the file.
    :return: The 422 to raise.
    """
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid",
        message,
        fields=[(f"files.{place}", message)],
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def upload_imports(
    request: Request,
    ctx: ApiImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File(), Shown(max_items=MAX_FORM_FILES)],
    target_score_set_id: Annotated[uuid.UUID | None, Form()] = None,
) -> list[ImportJobOut]:
    """Stores the uploaded PDFs and queues a job for each; a refused file stops the call.

    A forScore setlist export (``.4ss``, #390) becomes a draft setlist and one job per PDF in
    it (``setlist_id`` of the jobs); that needs ``noten.schreiben`` as well.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param files: One or more PDFs or forScore setlist exports.
    :param target_score_set_id: Optional score set of the group the parts should be added to;
        the PDFs of a forScore export ignore it.
    :return: The queued jobs.
    :raises HTTPException: 422 when a file is too large, no valid PDF or no setlist export
        (earlier files stay queued, a setlist stays with the jobs queued so far), 403 for a
        setlist export without ``noten.schreiben``, 404 when the target score set is not one of
        the group (nothing is queued), 409 when a quota is used up, 429 after too many uploads.
    """
    enforce(request, "upload", str(ctx.user.id))
    if (
        target_score_set_id is not None
        and group_score_set(db, ctx.group.id, target_score_set_id) is None
    ):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, _("Der Notensatz gehört nicht zu dieser Gruppe.")
        )
    jobs = []
    for place, upload in enumerate(files):
        name = upload.filename or ""
        try:
            if is_backup(name):
                raise RejectedUploadError(_(BACKUP_REFUSED))
            if is_setlist_export(name, upload.file.read(2)):
                if not ctx.can(SETLIST_PERMISSION):
                    raise HTTPException(status.HTTP_403_FORBIDDEN, _(NO_SETLISTS))
                upload.file.seek(0)
                outcome = import_setlist_export(
                    db,
                    request.app.state.settings,
                    ctx.group.id,
                    ctx.user.id,
                    read_upload(upload.file, name, request.app.state.settings),
                )
                jobs.extend(outcome.jobs)
                if isinstance(outcome.failure, QuotaExceededError):
                    raise outcome.failure
                if outcome.failure is not None:
                    raise refused_upload(place, f"{name}: {outcome.error}")
                continue
            upload.file.seek(0)
            job = create_job(
                db,
                request.app.state.settings,
                ctx.group.id,
                ctx.user.id,
                upload.filename or "",
                upload.file,
                target_score_set_id,
            )
        except RejectedUploadError as error:
            raise refused_upload(place, f"{name}: {error.message}") from error
        except QuotaExceededError as error:
            raise api_error(error) from error
        jobs.append(job)
    positions = queue_positions(db, ctx.group.id)
    return [ImportJobOut.of(job, positions) for job in jobs]


GroupJob = Annotated[ImportJob, Depends(get_job)]


@router.get("/{job_id}")
def get_import(ctx: ApiImportAccess, job: GroupJob, db: DbSession) -> ImportJobOut:
    """Returns one job with its progress and its place in the queue of the group, for polling.

    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param db: Database session of the request.
    :return: The job.
    """
    return ImportJobOut.of(job, queue_positions(db, ctx.group.id))


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import(request: Request, ctx: ApiImportAccess, job: GroupJob, db: DbSession) -> Response:
    """Deletes a job with its file, unless it is running right now.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 409 while the job is running.
    """
    if job.status == ImportJobStatus.RUNNING:
        raise ApiError(status.HTTP_409_CONFLICT, "running", _("Der Import läuft gerade."))
    delete_job(db, request.app.state.settings, job)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- the review ------------------------------------------------------------------------------


class ReviewPart(ResponseModel):
    """A part the assistant found, as the review shows it."""

    id: uuid.UUID
    position: int
    instrument_id: uuid.UUID | None
    tuning: str | None = Field(description="Recognized tuning, e.g. `B` (#282)")
    part: str | None = Field(description="Recognized part designation, e.g. `2` (#282)")
    pages: list[int]
    confidence: Decimal = Field(description="How sure the reading is, 0 to 1")
    uncertain: bool
    vision_suggested: bool = Field(
        description="The instrument was suggested by the vision fallback"
    )
    header_text: str = Field(description="Text read from the header of the first page")


class ReviewInstrument(ResponseModel):
    """An instrument to choose from."""

    id: uuid.UUID
    name: str
    is_score: bool


class ReviewTarget(ResponseModel):
    """A score set of the group the parts can be added to."""

    id: uuid.UUID
    title: str
    archive_number: str | None


class ForscoreFields(ResponseModel):
    """What forScore says about the PDF of a setlist export (#390)."""

    title: str | None = Field(description="Title in forScore, often with the part in it")
    composer: str | None
    arranger: str | None
    labels: list[str] = Field(description="Labels in forScore, usually the instrument")
    libraries: list[str] = Field(description="Libraries in forScore, only shown")
    genre: str | None = None
    tags: list[str] = Field(default_factory=list, description="Keywords")
    difficulty: str | None = Field(default=None, description="`leicht`, `mittel` or `schwer`")
    duration_seconds: int | None = None
    tempo_bpm: int | None = None
    time_signature: str | None = Field(default=None, description="e.g. `6/8`")
    musical_key: str | None = Field(
        default=None, description="Key as code, e.g. `Eb` or `F#m` (see the score set)"
    )


class Review(ResponseModel):
    """Everything the review of a finished import shows."""

    job: ImportJobOut
    suggested_title: str | None
    suggested_composer: str | None
    suggested_arranger: str | None
    suggestion_confidence: Decimal | None = Field(
        description="How sure the suggestion is, 0 to 1; `null` without one"
    )
    suggested_piece_id: uuid.UUID | None = Field(
        description="Catalog piece that probably is this one"
    )
    target_score_sets: list[ReviewTarget]
    parts: list[ReviewPart]
    instruments: list[ReviewInstrument]
    forscore: ForscoreFields | None = Field(
        default=None,
        description="Fields from forScore, `null` for a plain PDF; confirming copies those of"
        " the piece into it, into an existing piece only where they are empty",
    )


class PartBody(RequestModel):
    """A part as the client leaves it after the review."""

    instrument_id: uuid.UUID | None = None
    part: str | None = Field(default=None, max_length=MAX_PART_LENGTH)
    tuning: str | None = Field(default=None, max_length=MAX_TUNING_LENGTH)
    pages: Annotated[
        list[Annotated[int, Shown(minimum=1, maximum=MAX_PAGES)]], Shown(max_items=MAX_PAGES)
    ] = Field(description="Pages of the PDF, none beyond its last one")
    discard: bool = False
    learn_synonym: str | None = Field(default=None, max_length=60)


# A text of a new piece or score set, checked when it is saved
PieceText = Annotated[str, Shown(max_length=MAX_TEXT_LENGTH)]


class ConfirmBody(RequestModel):
    """What the client confirms: the piece and the parts to save."""

    title: PieceText = ""
    composer: PieceText | None = None
    arranger: PieceText | None = None
    archive_number: PieceText | None = None
    piece_id: uuid.UUID | None = None
    target_score_set_id: uuid.UUID | None = None
    parts: Annotated[list[PartBody], Shown(max_items=MAX_PARTS)]


class Confirmed(ResponseModel):
    """Result of a confirmation."""

    score_set_id: uuid.UUID


def finished(job: GroupJob) -> ImportJob:
    """Lets only finished jobs through.

    :param job: Job from the path, already checked against the group.
    :return: The job.
    :raises HTTPException: 409 while the job is queued, running or failed.
    """
    if job.status == ImportJobStatus.FAILED:
        raise ApiError(status.HTTP_409_CONFLICT, "failed", _("Der Import ist gescheitert."))
    if job.status != ImportJobStatus.DONE:
        raise ApiError(status.HTTP_409_CONFLICT, "running", _("Der Import ist noch nicht fertig."))
    return job


FinishedJob = Annotated[ImportJob, Depends(finished)]


def _share(value: float | None) -> Decimal | None:
    """Writes how sure the assistant is as decimal text with at most three places.

    :param value: 0 to 1 as stored, ``None`` without a suggestion.
    :return: The same share without the noise of a binary number.
    """
    return None if value is None else Decimal(str(round(value, 3)))


@router.get("/{job_id}/review")
def get_review(ctx: ApiImportAccess, job: FinishedJob, db: DbSession) -> Review:
    """Returns the found parts, the suggestions and the choices for the review.

    :param ctx: Group context, editor role.
    :param job: Finished job from the path.
    :param db: Database session of the request.
    :return: The review data.
    """
    parts = db.scalars(
        select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
    ).all()
    headers = {
        p.page_number: p.header_text
        for p in db.scalars(select(ImportPage).where(ImportPage.job_id == job.id))
    }
    piece_id = catalog_piece_id(db, job, ctx.group.account_id)
    targets = review_target_sets(db, job, piece_id)
    fields = checked_metadata(job.source_metadata)
    return Review(
        job=ImportJobOut.of(job),
        suggested_title=job.suggested_title,
        suggested_composer=job.suggested_composer,
        suggested_arranger=job.suggested_arranger,
        suggestion_confidence=_share(job.suggestion_confidence),
        suggested_piece_id=piece_id,
        target_score_sets=[
            ReviewTarget(id=s.id, title=s.piece.title, archive_number=s.archive_number)
            for s in targets
        ],
        parts=[
            ReviewPart(
                id=p.id,
                position=p.position,
                instrument_id=p.instrument_id,
                tuning=p.tuning,
                part=p.part,
                pages=p.pages,
                confidence=_share(p.confidence),
                uncertain=p.uncertain,
                vision_suggested=p.vision_suggested,
                header_text=headers.get(p.pages[0], ""),
            )
            for p in parts
        ],
        instruments=[
            ReviewInstrument(id=i.id, name=i.name, is_score=i.is_score)
            for i in db.scalars(select(Instrument).order_by(Instrument.sort_order))
        ],
        forscore=ForscoreFields(**fields) if fields else None,
    )


@router.get(
    "/{job_id}/pages/{page}/preview.png", response_class=Response, responses=file_answer(PNG)
)
def get_page_preview(request: Request, ctx: ApiImportAccess, job: GroupJob, page: int) -> Response:
    """Sends a small picture of a page of the uploaded PDF.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param page: 1-based page number.
    :return: PNG.
    :raises HTTPException: 404 for a page the PDF does not have.
    """
    try:
        png = preview_png(request.app.state.settings, job, page)
    except (IndexError, OSError, ValueError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/{job_id}/confirm", status_code=status.HTTP_201_CREATED)
def confirm_review(
    request: Request, ctx: ApiImportAccess, job: FinishedJob, db: DbSession, body: ConfirmBody
) -> Confirmed:
    """Saves the reviewed import as a score set with its parts; nothing is saved on an error.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Finished job from the path.
    :param db: Database session of the request.
    :param body: The confirmed piece and parts.
    :return: The id of the score set that got the parts.
    :raises HTTPException: 422 for invalid input, 409 for a taken archive number, 404 when the
        import was confirmed or deleted meanwhile, or its score set was deleted right away.
    """
    data = ConfirmInput(
        title=body.title,
        composer=body.composer,
        arranger=body.arranger,
        archive_number=body.archive_number,
        piece_id=body.piece_id,
        target_score_set_id=body.target_score_set_id,
        parts=[
            PartInput(
                instrument_id=part.instrument_id,
                part=part.part,
                tuning=part.tuning,
                pages=part.pages,
                discard=part.discard,
                learn_synonym=part.learn_synonym,
            )
            for part in body.parts
        ],
    )
    try:
        score_set = confirm_import(db, request.app.state.settings, job, data)
    except ImportGoneError as error:
        raise refusal(status.HTTP_404_NOT_FOUND, error) from error
    except ConfirmError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    return Confirmed(score_set_id=score_set.id)
