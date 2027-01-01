# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of Meine Mappe below ``/g/{slug}/folder``: choose a setlist, see parts, download.

Besides the merged PDF and the ZIP the folder goes out as forScore setlist (``.4ss``, #392), with
the PDFs or without. A Notenwart (``noten.schreiben``) may pick any part of the setlist instead of
their own instruments (query parameter ``part``, ``PartChoice.key``), for the page, the downloads
and the export alike, e.g. to hand a substitute the folder of the second horn.

A download above ``jobs.SYNC_MAX_BYTES`` that is not in the cache yet is built by the worker
(#408): the request queues a job and sends the member to ``…/exports/{export_id}``, a page that
polls the progress and offers the file when it is done.
"""

import uuid
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import nulls_last, select

from tutti.access import GroupAccess, GroupContext
from tutti.api.errors import ApiError
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.forms import day_or_none
from tutti.i18n import N_, _
from tutti.models import (
    FolderExport,
    FolderExportFormat,
    FolderExportStatus,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistKind,
)
from tutti.modules.noten.folder.forscore import (
    ForscoreTooLargeError,
    PartChoice,
    cached_forscore,
    choice_for,
    export_bytes,
    forscore_cache_directory,
    forscore_filename,
    part_choices,
    plan_forscore,
)
from tutti.modules.noten.folder.jobs import (
    ExportFailedError,
    export_of_user,
    export_ready,
    export_response,
    needs_background,
    plan_download,
    queue_export,
    store_paths,
)
from tutti.modules.noten.folder.service import (
    FolderFileMissingError,
    FolderPlan,
    cached_folder,
    folder_cache_directory,
    folder_filename,
    plan_folder,
    store_show_recordings,
)
from tutti.modules.noten.part_requests.routes import piece_context
from tutti.modules.noten.setlists.routes import GroupSetlist
from tutti.parts import OwnPart
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/folder")

MEDIA_TYPES = {"pdf": "application/pdf", "zip": "application/zip"}
# forScore opens the file by its extension; there is no registered type
FORSCORE_MEDIA_TYPE = "application/octet-stream"
# Who may export the folder of any part instead of their own
CHOOSE_PART_PERMISSION = "noten.schreiben"
NOTHING_TO_DOWNLOAD = N_("Für diese Setlist gibt es keine Stimmen deiner Instrumente.")
FILE_MISSING = N_("Eine Datei fehlt im Speicher. Bitte melde das deinem Notenwart.")
PART_NOT_ALLOWED = N_("Nur Notenwarte können die Mappe einer anderen Stimme laden.")
PART_UNKNOWN = N_("Diese Stimme gibt es in der Setlist nicht.")
FORSCORE_TOO_LARGE = N_(
    "Die Stimmen sind zusammen zu groß für eine forScore-Setlist. "
    "Lade die Setlist ohne PDFs oder teile sie auf."
)


def chosen_parts(
    ctx: GroupContext, setlist: Setlist, part: str | None
) -> tuple[list[OwnPart], PartChoice | None]:
    """Decides whose parts the folder holds: the member's own or the part a Notenwart chose.

    :param ctx: Group context of the request.
    :param setlist: The setlist, loaded through the group.
    :param part: Value of the query parameter ``part``, empty for the own instruments.
    :return: The parts for ``plan_folder`` and the chosen part, ``None`` for the own ones.
    :raises HTTPException: 403 without ``noten.schreiben``, 404 for a part the setlist lacks.
    """
    if not part:
        return list(ctx.membership.instruments), None
    if not ctx.can(CHOOSE_PART_PERMISSION):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(PART_NOT_ALLOWED))
    choice = choice_for(setlist, part)
    if choice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(PART_UNKNOWN))
    return [choice], choice


def _store_paths(request: Request, files: ExitStack) -> Callable[[ScoreSet, ScoreFile], Path]:
    """Builds the function that maps a part to a local file with its content.

    :param request: Current request, its app holds the settings.
    :param files: Holds the local copies of the parts (S3) until the download is written.
    :return: Function of score set and file to a local path (``jobs.store_paths``).
    """
    return store_paths(file_store(request.app.state.settings), files)


def _disposition(filename: str) -> str:
    """Builds the header that names a download.

    :param filename: Name of the file, any characters.
    :return: Value of ``Content-Disposition``.
    """
    return f"attachment; filename*=utf-8''{quote(filename)}"


def since_day(since: str | None = None) -> date | None:
    """Reads the query parameter ``since``; an empty value means the whole folder.

    The form "Nur neue Stücke seit" sends ``since=`` when its date field is cleared, and
    FastAPI would reject the empty string as a date.

    :param since: The day as ``YYYY-MM-DD``, empty or missing for the whole folder.
    :return: The day, ``None`` for the whole folder.
    :raises RequestValidationError: For a value that is not a date (422).
    """
    if not since or not since.strip():
        return None
    try:
        return datetime.strptime(since.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise RequestValidationError(
            [
                {
                    "type": "date_parsing",
                    "loc": ("query", "since"),
                    "msg": "Input should be a valid date",
                    "input": since,
                }
            ]
        ) from None


SinceDay = Annotated[date | None, Depends(since_day)]
"""Day from ``?since=``, empty counts as missing (#408)."""


def download_plan(
    request: Request,
    ctx: GroupContext,
    setlist: Setlist,
    own: Sequence[OwnPart],
    since: date | None = None,
) -> FolderPlan:
    """Plans a download of a folder; a repertoire folder starts with its table of contents.

    :param request: Current request, its app holds the settings of the storage.
    :param ctx: Group context of the request, its group gives logo, font and colour.
    :param setlist: Setlist from the path with entries loaded.
    :param own: Parts that go into the folder.
    :param since: Only pieces added on or after this day, ``None`` for all (#408).
    :return: The plan.
    """
    return plan_download(file_store(request.app.state.settings), ctx.group, setlist, own, since)


def queue_or_none(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    plan: FolderPlan,
    fmt: FolderExportFormat,
    part: str | None,
) -> FolderExport | None:
    """Hands a large download to the worker instead of building it in the request (#408).

    :param request: Current request, its app holds the settings.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param plan: Plan of the folder.
    :param fmt: What is asked for.
    :param part: Part a Notenwart chose, empty for the own instruments.
    :return: The job of the member, ``None`` when the request builds or sends it itself.
    :raises HTTPException: 409 without any part or when the parts are too large even for the
        worker.
    """
    if not plan.available:
        raise ApiError(status.HTTP_409_CONFLICT, "nothing_to_download", _(NOTHING_TO_DOWNLOAD))
    # A read-only account may queue a job: reading and exports keep working there (``Account``),
    # the job is only the way a large download gets built
    settings = request.app.state.settings
    if not needs_background(settings, ctx.group, plan, fmt):
        return None
    try:
        return queue_export(db, settings, ctx.group, ctx.user, plan, fmt, part)
    except ExportFailedError as error:
        raise ApiError(status.HTTP_409_CONFLICT, "limit_reached", str(error)) from error


def export_page_url(ctx: GroupContext, job: FolderExport) -> str:
    """Builds the address of the progress page of a job.

    :param ctx: Group context of the request.
    :param job: The job.
    :return: Path below the folder of the setlist.
    """
    return f"/g/{ctx.group.slug}/folder/{job.setlist_id}/exports/{job.id}"


def build_forscore(
    request: Request, ctx: GroupContext, plan: FolderPlan, choice: PartChoice | None, pdfs: bool
) -> Response:
    """Builds the forScore setlist of a folder and wraps it as a download.

    :param request: Current request, its app holds settings and the rate limits.
    :param ctx: Group context of the request; its group names the library.
    :param plan: Plan of the folder.
    :param choice: The part a Notenwart chose, ``None`` for the own instruments.
    :param pdfs: Whether the PDFs of the parts go into the file.
    :return: The download.
    :raises HTTPException: 409 without any part or when the PDFs are too large, 404 when a file
        is missing. The caller checks the limit ``forscore`` before, so that a queued job counts
        as well.
    """
    if not plan.available:
        raise ApiError(status.HTTP_409_CONFLICT, "nothing_to_download", _(NOTHING_TO_DOWNLOAD))
    export = plan_forscore(plan, ctx.group.name)
    headers = {
        "Content-Disposition": _disposition(forscore_filename(plan.setlist, choice, plan.since)),
        "Cache-Control": "private, no-store",
    }
    if not pdfs:
        # Only the lines, a few KB; forScore finds the PDFs it already has by their names
        return Response(export_bytes(export), media_type=FORSCORE_MEDIA_TYPE, headers=headers)
    settings = request.app.state.settings
    files = ExitStack()
    cache_dir = forscore_cache_directory(settings.data_dir, plan.setlist.group_id)
    try:
        with files:
            built = cached_forscore(export, cache_dir, _store_paths(request, files))
    except ForscoreTooLargeError as error:
        raise ApiError(status.HTTP_409_CONFLICT, "limit_reached", _(FORSCORE_TOO_LARGE)) from error
    except FolderFileMissingError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING)) from error
    return FileResponse(
        built, media_type=FORSCORE_MEDIA_TYPE, headers={**headers, "ETag": f'"{built.stem}"'}
    )


def build_download(
    request: Request, plan: FolderPlan, fmt: Literal["pdf", "zip"], metadata: bool = True
) -> Response:
    """Builds the merged PDF or the ZIP of a plan and wraps it as a download.

    :param request: Current request, its app holds the data directory.
    :param plan: Plan of the folder.
    :param fmt: ``pdf`` or ``zip``.
    :param metadata: Whether the files carry the metadata of setlist and parts (#345).
    :return: The download.
    :raises HTTPException: 409 when the member has no part, 404 when a file is missing.
    """
    if not plan.available:
        raise ApiError(status.HTTP_409_CONFLICT, "nothing_to_download", _(NOTHING_TO_DOWNLOAD))
    settings = request.app.state.settings
    # Holds the local copies of the parts (S3) until the folder is written
    files = ExitStack()
    path_of = _store_paths(request, files)
    # The folder cache belongs to this instance, it stays on the local disk with every backend
    cache_dir = folder_cache_directory(settings.data_dir, plan.setlist.group_id)
    try:
        with files:
            built = cached_folder(plan, fmt, cache_dir, path_of, metadata)
    except FolderFileMissingError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _(FILE_MISSING)) from error
    disposition = _disposition(folder_filename(plan, fmt))
    # Streamed from the file in chunks; the cache just refreshed its time stamp, so the expiry
    # cannot remove it before it is sent
    return FileResponse(
        built,
        media_type=MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "private, no-store",
            # The cache key names the content, a resumed download stays on the same file
            "ETag": f'"{built.stem}"',
        },
    )


@router.get("", response_class=HTMLResponse)
def folder_index(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Lists the setlists to choose from: repertoire folders, then planned, then played ones.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    setlists = db.scalars(
        select(Setlist)
        .where(Setlist.group_id == ctx.group.id)
        .order_by(
            # The folders hold what is played all season, so they come before single events
            (Setlist.kind == SetlistKind.REPERTOIRE).desc(),
            Setlist.status.desc(),
            nulls_last(Setlist.event_date.desc()),
            Setlist.created_at.desc(),
            Setlist.id.desc(),
        )
    ).all()
    return templates.TemplateResponse(
        request,
        "folder/index.html",
        {
            "ctx": ctx,
            "setlists": setlists,
            "has_instruments": bool(ctx.membership.instruments),
        },
    )


@router.get("/{setlist_id}", response_class=HTMLResponse)
def folder_page(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    part: str | None = None,
    since: SinceDay = None,
) -> HTMLResponse:
    """Shows which parts the folder holds, and which are missing.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param part: Part a Notenwart chose (``PartChoice.key``), empty for the own instruments.
    :param since: Only pieces added on or after this day, for a small update (#408).
    :return: Rendered page.
    :raises HTTPException: 403 for ``part`` without ``noten.schreiben``, 404 for an unknown part.
    """
    own, choice = chosen_parts(ctx, setlist, part)
    may_choose = ctx.can(CHOOSE_PART_PERMISSION)
    plan = plan_folder(setlist, own, since=since)
    return templates.TemplateResponse(
        request,
        "folder/setlist.html",
        {
            "ctx": ctx,
            "setlist": setlist,
            "plan": plan,
            "since": since,
            "choice": choice,
            "choices": part_choices(setlist) if may_choose else [],
            **piece_context(ctx, db, {item.score_set.id for item in plan.items}),
        },
    )


@router.post("/{setlist_id}/recordings")
def set_show_recordings(
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    show: Annotated[str, Form()] = "",
    part: Annotated[str, Form()] = "",
    since: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Shows or hides the recording links in Meine Mappe, stored for the user (#530).

    The choice belongs to the user, not to the group or setlist, so it holds in every folder and
    on every device.

    :param ctx: Group context of the request, only its user is changed.
    :param setlist: Setlist the folder page showed, already checked against the group.
    :param db: Database session of the request.
    :param show: ``1`` to show the links, anything else hides them.
    :param part: Part the page showed, kept for the way back.
    :param since: Day the page was narrowed to, kept for the way back when it is a date.
    :return: Redirect to the same folder page.
    """
    store_show_recordings(ctx.user, show == "1")
    db.commit()
    query = {"part": part} if part else {}
    # A broken day only loses the narrowing, not the setting
    if day := day_or_none(since):
        query["since"] = day.isoformat()
    target = f"/g/{ctx.group.slug}/folder/{setlist.id}"
    if query:
        target += "?" + urlencode(query)
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{setlist_id}/download")
def folder_download(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    format: Literal["pdf", "zip"] = "pdf",  # noqa: A002 - the name of the query parameter
    part: str | None = None,
    since: SinceDay = None,
) -> Response:
    """Sends the parts as one merged PDF or as a ZIP of single files.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request, the download is counted.
    :param format: ``pdf`` (default) or ``zip``.
    :param part: Part a Notenwart chose, empty for the own instruments.
    :param since: Only pieces added on or after this day (#408).
    :return: The download.
    """
    own, _ = chosen_parts(ctx, setlist, part)
    plan = download_plan(request, ctx, setlist, own, since)
    job = queue_or_none(request, ctx, db, plan, FolderExportFormat(format), part)
    if job is not None:
        return RedirectResponse(export_page_url(ctx, job), status.HTTP_303_SEE_OTHER)
    response = build_download(request, plan, format)
    count_download(db, ctx.group, None)
    db.commit()
    return response


@router.get("/{setlist_id}/forscore.4ss")
def folder_forscore(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    pdfs: bool = True,
    part: str | None = None,
    since: SinceDay = None,
) -> Response:
    """Sends the folder as forScore setlist, with the PDFs of the parts or without (#392).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request; a download with PDFs is counted.
    :param pdfs: Whether the PDFs go into the file; without, forScore links its own PDFs by name.
    :param part: Part a Notenwart chose, empty for the own instruments.
    :param since: Only pieces added on or after this day (#408); forScore gets it as a setlist
        of its own, next to the one of the whole folder.
    :return: The ``.4ss``.
    :raises HTTPException: 403 for ``part`` without ``noten.schreiben``, 404 for an unknown part
        or a missing file, 409 without any part or when the PDFs are too large, 429 over the
        limit ``forscore``.
    """
    own, choice = chosen_parts(ctx, setlist, part)
    plan = download_plan(request, ctx, setlist, own, since)
    if pdfs and plan.available:
        # Before queueing, so a job counts like a download; a folder without parts gets its 409
        enforce(request, "forscore", str(ctx.user.id))
        job = queue_or_none(request, ctx, db, plan, FolderExportFormat.FORSCORE, part)
        if job is not None:
            return RedirectResponse(export_page_url(ctx, job), status.HTTP_303_SEE_OTHER)
    response = build_forscore(request, ctx, plan, choice, pdfs)
    if pdfs:
        count_download(db, ctx.group, None)
        db.commit()
    return response


def load_export(
    ctx: GroupContext, db: DbSession, setlist: Setlist, export_id: uuid.UUID
) -> FolderExport:
    """Loads a job of the member for the setlist of the path.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param export_id: Id from the path.
    :return: The job.
    :raises HTTPException: 404 for a job of another member, setlist or group; 403 for a chosen
        part when the member lost ``noten.schreiben`` meanwhile.
    """
    job = export_of_user(db, ctx.group, ctx.user, export_id)
    if job is None or job.setlist_id != setlist.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if job.part and not ctx.can(CHOOSE_PART_PERMISSION):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(PART_NOT_ALLOWED))
    return job


@router.get("/{setlist_id}/exports/{export_id}", response_class=HTMLResponse)
def export_page(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    export_id: uuid.UUID,
) -> HTMLResponse:
    """Shows how far the worker is with a large download, and the link once it is done (#408).

    htmx polls the same address; it then gets only the status block.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param export_id: Id of the job from the path.
    :return: Rendered page, or the status block for htmx.
    :raises HTTPException: 404 for a job of someone else.
    """
    job = load_export(ctx, db, setlist, export_id)
    ready = export_ready(request.app.state.settings, job)
    htmx = request.headers.get("HX-Request") == "true"
    template = "folder/_export_status.html" if htmx else "folder/export.html"
    return templates.TemplateResponse(
        request,
        template,
        {
            "ctx": ctx,
            "setlist": setlist,
            "job": job,
            "ready": ready,
            "htmx": htmx,
            # A done job whose file left the cache has to be asked for again
            "expired": job.status == FolderExportStatus.DONE and not ready,
            "page_url": export_page_url(ctx, job),
            "file_name": export_download_name(setlist, job),
        },
    )


def export_download_name(setlist: Setlist, job: FolderExport) -> str:
    """Names the file of a job like the download in the request would.

    :param setlist: Setlist of the job.
    :param job: The job.
    :return: File name for ``Content-Disposition``.
    """
    choice = choice_for(setlist, job.part) if job.part else None
    if job.format == FolderExportFormat.FORSCORE:
        return forscore_filename(setlist, choice, job.since)
    return folder_filename(FolderPlan(setlist, True, since=job.since), job.format.value)


@router.get("/{setlist_id}/exports/{export_id}/file")
def export_download(
    request: Request,
    ctx: GroupAccess,
    setlist: GroupSetlist,
    db: DbSession,
    export_id: uuid.UUID,
) -> Response:
    """Sends the file a worker built; counted as a download like the one in the request.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param setlist: Setlist from the path, already checked against the group.
    :param db: Database session of the request.
    :param export_id: Id of the job from the path.
    :return: The file.
    :raises HTTPException: 404 for a job of someone else, one that is not done or whose file
        left the cache.
    """
    job = load_export(ctx, db, setlist, export_id)
    media_type = (
        FORSCORE_MEDIA_TYPE
        if job.format == FolderExportFormat.FORSCORE
        else MEDIA_TYPES[job.format.value]
    )
    settings = request.app.state.settings
    try:
        response = export_response(
            request, settings, job, media_type, export_download_name(setlist, job)
        )
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    count_download(db, ctx.group, None)
    db.commit()
    return response
