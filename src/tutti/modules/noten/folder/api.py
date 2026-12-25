# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of Meine Mappe below ``/api/v1/g/{slug}/folder``, the offline folder of the app.

The app asks which parts belong to the member for a setlist, then loads each part (or the merged
PDF or ZIP, or a forScore setlist, #392) before the gig. Rights and the pieces are the same as
in the web pages, including the choice of another part for a Notenwart (``part``); the parts are
fetched with the existing download route of the score sets.

Large downloads (#408): with ``background=true`` a merged PDF, ZIP or forScore export that is too
large for the request and not in the cache yet answers ``202`` with a job (``FolderExportOut``);
the client polls ``…/exports/{export_id}`` and fetches ``…/exports/{export_id}/file`` once the job
is done. Without the parameter the endpoints behave as before, so older clients keep working.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from tutti.access import ApiGroupAccess, ApiMemberAccess, GroupContext
from tutti.api.answers import PDF, ZIP, file_answer
from tutti.api.models import RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.input_limits import MAX_QUERY_LENGTH
from tutti.models import FolderExport, FolderExportFormat, FolderExportStatus
from tutti.modules.noten.api import GroupSetlist
from tutti.modules.noten.folder.forscore import part_choices
from tutti.modules.noten.folder.jobs import export_ready
from tutti.modules.noten.folder.routes import (
    CHOOSE_PART_PERMISSION,
    FORSCORE_MEDIA_TYPE,
    PART_NOT_ALLOWED,
    build_download,
    build_forscore,
    chosen_parts,
    download_plan,
    export_download,
    load_export,
    queue_or_none,
)
from tutti.modules.noten.folder.service import FolderItem, plan_folder, store_show_recordings
from tutti.modules.noten.scores.service import download_filename
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download

# Key of a part from ``…/parts``
PartKey = Annotated[str | None, Query(max_length=MAX_QUERY_LENGTH)]

router = APIRouter(prefix="/api/v1/g/{slug}/folder", tags=["noten"])


class ShowRecordingsIn(RequestModel):
    """Whether "Meine Mappe" shows the recording link of each piece."""

    show: bool = Field(description="`true` shows the links, `false` hides them")


@router.put("/recordings")
def set_show_recordings(
    body: ShowRecordingsIn, ctx: ApiMemberAccess, db: DbSession
) -> ShowRecordingsIn:
    """Shows or hides the recording links in Meine Mappe, stored for the user (#530, #922).

    The choice belongs to the user, not to a group or setlist, so it holds in every folder and on
    every device; `GET /api/v1/me` returns it as `show_recordings`.

    :param body: The choice.
    :param ctx: Group context of the Bearer token's user, a member.
    :param db: Database session of the request.
    :return: The stored choice.
    """
    shown = store_show_recordings(ctx.user, body.show)
    db.commit()
    return ShowRecordingsIn(show=shown)


class FolderFile(ResponseModel):
    """A part of the member for one piece."""

    id: uuid.UUID
    score_set_id: uuid.UUID
    label: str
    filename: str
    page_count: int
    size_bytes: int
    sha256: str = Field(description="SHA-256 of the content, hex; equal checksum, equal file")
    download_path: str = Field(description="Path of the PDF, called with the same token")


class FolderExportOut(ResponseModel):
    """A large download that the worker builds in the background (#408)."""

    id: uuid.UUID
    format: FolderExportFormat
    part: str | None = Field(description="Part a Notenwart chose, empty for the own instruments")
    status: FolderExportStatus
    done_files: int = Field(description="Files written so far")
    total_files: int = Field(description="Files in all, the table of contents counts as one")
    message: str | None = Field(description="Reason of a failure, German")
    created_at: datetime
    finished_at: datetime | None
    status_path: str = Field(description="Path to poll, called with the same token")
    file_path: str | None = Field(description="Path of the file, set once it can be fetched")


def export_out(ctx: GroupContext, request: Request, job: FolderExport) -> FolderExportOut:
    """Describes a job for the API.

    :param ctx: Group context of the request.
    :param request: Current request, its app holds the settings.
    :param job: The job.
    :return: The description.
    """
    base = f"/api/v1/g/{ctx.group.slug}/folder/{job.setlist_id}/exports/{job.id}"
    ready = export_ready(request.app.state.settings, job)
    return FolderExportOut(
        id=job.id,
        format=job.format,
        part=job.part,
        status=job.status,
        done_files=job.done_files,
        total_files=job.total_files,
        message=_(job.message) if job.message else job.message,
        created_at=job.created_at,
        finished_at=job.finished_at,
        status_path=base,
        file_path=f"{base}/file" if ready else None,
    )


# Besides the file: with ``background=true`` a large download answers with its job
QUEUED: dict[int | str, dict[str, Any]] = {
    202: {"model": FolderExportOut, "description": "The worker builds the file, ask for this job"}
}


def accepted(ctx: GroupContext, request: Request, job: FolderExport) -> JSONResponse:
    """Answers a download that went to the worker.

    :param ctx: Group context of the request.
    :param request: Current request.
    :param job: The queued, running or finished job.
    :return: ``202`` with the job and its address in ``Location``.
    """
    out = export_out(ctx, request, job)
    return JSONResponse(
        out.model_dump(mode="json"),
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Location": out.status_path},
    )


class FolderPart(ResponseModel):
    """A part of the setlist a Notenwart can load the folder for."""

    key: str = Field(description="Value of the query parameter part")
    instrument_id: uuid.UUID
    tuning: str | None
    part: str | None
    label: str = Field(description="Instrument with tuning and part, e.g. Horn in F 2")


class FolderPiece(ResponseModel):
    """A piece of the setlist with the member's parts."""

    number: int
    score_set_id: uuid.UUID
    title: str
    files: list[FolderFile] = Field(description="Empty when the piece has no part for the member")


class Folder(ResponseModel):
    """The folder of the member for a setlist."""

    setlist_id: uuid.UUID
    setlist_name: str
    has_instruments: bool = Field(description="Whether the member entered instruments")
    part: str | None = Field(
        default=None, description="Key of the chosen part, null for the member's own instruments"
    )
    since: date | None = Field(
        default=None, description="Only pieces added on or after this day, null for all"
    )
    pieces: list[FolderPiece]
    missing: list[int] = Field(description="Numbers of the pieces without a part for the member")
    page_count: int


def piece_of(item: FolderItem, slug: str) -> FolderPiece:
    """Describes one piece of the folder.

    :param item: Item of the plan.
    :param slug: Slug of the group, for the download paths.
    :return: The model.
    """
    return FolderPiece(
        number=item.number,
        score_set_id=item.score_set.id,
        title=item.title,
        files=[
            FolderFile(
                id=f.id,
                score_set_id=item.score_set.id,
                label=f.label,
                filename=download_filename(item.score_set, f),
                page_count=f.page_count,
                size_bytes=f.size_bytes,
                sha256=f.sha256,
                download_path=f"/api/v1/g/{slug}/scores/{item.score_set.id}/files/{f.id}",
            )
            for f in item.files
        ],
    )


@router.get("/{setlist_id}")
def get_folder(
    ctx: ApiGroupAccess,
    setlist: GroupSetlist,
    part: PartKey = None,
    since: date | None = None,
) -> Folder:
    """Lists the parts of the member's instruments for a setlist, in setlist order.

    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param part: Part a Notenwart chose (``key`` from ``…/parts``), empty for the own instruments.
    :param since: Only pieces added on or after this day (#408); the numbers stay those of the
        whole setlist.
    :return: The folder with the missing pieces named.
    :raises HTTPException: 403 for ``part`` without ``noten.schreiben``, 404 for an unknown part.
    """
    own, choice = chosen_parts(ctx, setlist, part)
    plan = plan_folder(setlist, own, since=since)
    return Folder(
        setlist_id=setlist.id,
        setlist_name=setlist.name,
        has_instruments=plan.has_instruments,
        part=choice.key if choice else None,
        since=since,
        pieces=[piece_of(item, ctx.group.slug) for item in plan.items],
        missing=[item.number for item in plan.missing],
        page_count=plan.page_count,
    )


@router.get("/{setlist_id}/parts")
def list_folder_parts(ctx: ApiGroupAccess, setlist: GroupSetlist) -> list[FolderPart]:
    """Lists the parts of a setlist, for a Notenwart who loads the folder of another part.

    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :return: Each instrument, tuning and part of the pieces once, in the order of a score.
    :raises HTTPException: 403 without ``noten.schreiben``.
    """
    if not ctx.can(CHOOSE_PART_PERMISSION):
        raise HTTPException(status.HTTP_403_FORBIDDEN, PART_NOT_ALLOWED)
    return [
        FolderPart(
            key=c.key, instrument_id=c.instrument_id, tuning=c.tuning, part=c.part, label=c.label
        )
        for c in part_choices(setlist)
    ]


@router.get(
    "/{setlist_id}/download",
    response_class=Response,
    responses={
        **file_answer(PDF, ZIP, ranges=True),
        **QUEUED,
    },
)
def download_folder(
    request: Request,
    ctx: ApiGroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    format: Literal["pdf", "zip"] = "pdf",  # noqa: A002 - the name of the query parameter
    metadata: bool = False,
    part: PartKey = None,
    background: bool = False,
    since: date | None = None,
) -> Response:
    """Sends the parts as one merged PDF or as a ZIP of single files.

    With ``metadata=true`` the merged PDF names the setlist and every PDF in the ZIP carries
    title, composer, genre, part and tags (#345); by default the parts are sent as stored.
    With ``background=true`` a large download that is not built yet answers ``202`` with a job
    instead (#408); then the files always carry the metadata, like the ones of the worker.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request, the download is counted.
    :param format: ``pdf`` (default) or ``zip``.
    :param metadata: Whether to write PDF metadata.
    :param part: Part a Notenwart chose, empty for the own instruments.
    :param background: Whether the client can wait for a job instead of the file.
    :param since: Only pieces added to the setlist on or after this day (#408), a small update
        of a folder the client already has.
    :return: The download, or ``202`` with the job.
    :raises HTTPException: 409 when the member has no part or the parts are too large even for
        the worker, 404 when a file is missing.
    """
    own, _ = chosen_parts(ctx, setlist, part)
    plan = download_plan(request, ctx, setlist, own, since)
    if background:
        # The worker and its cache always write the metadata; asking for the file without them
        # would build a second, uncached variant in the request after all
        metadata = True
        job = queue_or_none(request, ctx, db, plan, FolderExportFormat(format), part)
        if job is not None:
            return accepted(ctx, request, job)
    response = build_download(request, plan, format, metadata)
    count_download(db, ctx.group, None)
    db.commit()
    return response


@router.get(
    "/{setlist_id}/forscore",
    response_class=Response,
    responses={
        **file_answer(FORSCORE_MEDIA_TYPE, ranges=True),
        **QUEUED,
    },
)
def download_folder_forscore(
    request: Request,
    ctx: ApiGroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    pdfs: bool = True,
    part: PartKey = None,
    background: bool = False,
    since: date | None = None,
) -> Response:
    """Sends the folder as forScore setlist (``.4ss``), with the PDFs of the parts or without.

    Every part is a line "<piece> – <part>" with title, composer, genre, keywords, difficulty,
    duration, tempo, time signature and key; a piece without a part is a separator. Without
    PDFs forScore links the lines to PDFs it already has under the same file names. With PDFs and
    ``background=true`` a large export that is not built yet answers ``202`` with a job (#408).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request; a download with PDFs is counted.
    :param pdfs: Whether the PDFs go into the file (default).
    :param part: Part a Notenwart chose, empty for the own instruments.
    :param background: Whether the client can wait for a job instead of the file.
    :param since: Only pieces added to the setlist on or after this day (#408), a small update
        of a folder the client already has.
    :return: The ``.4ss``, or ``202`` with the job.
    :raises HTTPException: 409 without any part or when the PDFs are too large, 404 when a file
        is missing, 403 for ``part`` without ``noten.schreiben``, 429 over the limit ``forscore``.
    """
    own, choice = chosen_parts(ctx, setlist, part)
    plan = download_plan(request, ctx, setlist, own, since)
    if pdfs and plan.available:
        # Before queueing, so a job counts like a download; a folder without parts gets its 409
        enforce(request, "forscore", str(ctx.user.id))
        if background:
            job = queue_or_none(request, ctx, db, plan, FolderExportFormat.FORSCORE, part)
            if job is not None:
                return accepted(ctx, request, job)
    response = build_forscore(request, ctx, plan, choice, pdfs)
    if pdfs:
        count_download(db, ctx.group, None)
        db.commit()
    return response


@router.get("/{setlist_id}/exports/{export_id}")
def folder_export_status(
    request: Request,
    ctx: ApiGroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    export_id: uuid.UUID,
) -> FolderExportOut:
    """Tells how far the worker is with a large download (#408).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param export_id: Id of the job.
    :return: The job; ``file_path`` is set once the file can be fetched.
    :raises HTTPException: 404 for a job of another member, setlist or group.
    """
    return export_out(ctx, request, load_export(ctx, db, setlist, export_id))


@router.get(
    "/{setlist_id}/exports/{export_id}/file",
    response_class=Response,
    responses=file_answer(PDF, ZIP, FORSCORE_MEDIA_TYPE, ranges=True),
)
def folder_export_file(
    request: Request,
    ctx: ApiGroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    export_id: uuid.UUID,
) -> Response:
    """Sends the file of a finished job; counted as a download.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param export_id: Id of the job.
    :return: The merged PDF, ZIP or ``.4ss``.
    :raises HTTPException: 404 for a job of someone else, one that is not done or whose file
        left the cache (ask for the download again).
    """
    return export_download(request, ctx, setlist, db, export_id)
