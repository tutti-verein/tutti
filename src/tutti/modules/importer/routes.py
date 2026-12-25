# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the import assistant below ``/g/{slug}/admin/imports``, for editors only.

The list shows every job with its progress and refreshes itself with htmx while a job is queued or
running. Uploads take one or more PDFs, each becomes a job.
"""

import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select

from tutti.clock import to_local
from tutti.db import DbSession
from tutti.flash import flash
from tutti.form_limits import ManyFieldsRoute
from tutti.forms import SubmittedForm, errors_at, text_fields
from tutti.i18n import N_, _
from tutti.models import (
    ImportJob,
    ImportJobStatus,
    ImportPage,
    ImportPart,
    Instrument,
    ScoreSet,
)
from tutti.modules.importer.access import ImportAccess
from tutti.modules.importer.assignment import CONFIDENCE_THRESHOLD
from tutti.modules.importer.confirm import (
    ConfirmError,
    ConfirmInput,
    ImportGoneError,
    PartInput,
    confirm_import,
)
from tutti.modules.importer.forscore import catalog_piece_id, review_details
from tutti.modules.importer.forscore_upload import (
    BACKUP_REFUSED,
    NO_SETLISTS,
    SETLIST_PERMISSION,
    forscore_message,
    import_setlist_export,
    is_backup,
    is_setlist_export,
    read_upload,
)
from tutti.modules.importer.service import (
    create_job,
    delete_job,
    deletion_due,
    display_message,
    group_score_set,
    preview_png,
    queue_positions,
    review_target_sets,
)
from tutti.modules.noten.catalog.service import ScoreFilters, piece_for_group, search_score_sets
from tutti.parts import short_number
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.storage import RejectedUploadError
from tutti.templating import templates

# The review sends one field per page and four per part, a long score has over 1000 (#1083)
router = APIRouter(prefix="/g/{slug}/admin/imports", route_class=ManyFieldsRoute)

IMPORT_JOB_LABELS = {
    ImportJobStatus.QUEUED: N_("Wartet"),
    ImportJobStatus.RUNNING: N_("Läuft"),
    ImportJobStatus.DONE: N_("Fertig"),
    ImportJobStatus.FAILED: N_("Fehlgeschlagen"),
}
ACTIVE = (ImportJobStatus.QUEUED, ImportJobStatus.RUNNING)
# Score sets the "Wohin?" search of the review shows at most
SEARCH_HITS = 10


def parse_uuid(value: str | None) -> uuid.UUID | None:
    """Reads an id from a form or query value.

    :param value: Text or ``None``.
    :return: The id, ``None`` for blank or invalid text.
    """
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def get_job(job_id: uuid.UUID, ctx: ImportAccess, db: DbSession) -> ImportJob:
    """Loads the job of the path, restricted to the group of the context.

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


GroupJob = Annotated[ImportJob, Depends(get_job)]


def jobs_of(db: DbSession, group_id: uuid.UUID) -> list[ImportJob]:
    """Lists the jobs of a group, newest first.

    :param db: Database session.
    :param group_id: The group.
    :return: Its jobs.
    """
    return list(
        db.scalars(
            select(ImportJob)
            .where(ImportJob.group_id == group_id)
            .order_by(ImportJob.created_at.desc(), ImportJob.id.desc())
        )
    )


def render_list(
    request: Request,
    ctx: ImportAccess,
    db: DbSession,
    template: str,
    target: ScoreSet | None = None,
    **extra: object,
) -> HTMLResponse:
    """Renders the job list, as full page or as the part htmx refreshes.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param template: ``importer/list.html`` or ``importer/_jobs.html``.
    :param target: Score set the next upload should go to, shown above the upload form.
    :param extra: Further template values.
    :return: The rendered page.
    """
    jobs = jobs_of(db, ctx.group.id)
    settings = request.app.state.settings
    # Day the nightly run deletes a finished job nobody confirmed (#357), shown in the list
    deleted_on = {
        job.id: to_local(due).date()
        for job in jobs
        if (due := deletion_due(settings, job)) is not None
    }
    return templates.TemplateResponse(
        request,
        template,
        {
            "ctx": ctx,
            "jobs": jobs,
            "target": target,
            "active": any(job.status in ACTIVE for job in jobs),
            # Place in the queue of the own group, other groups are none of its business
            "positions": queue_positions(db, ctx.group.id),
            "deleted_on": deleted_on,
            "IMPORT_JOB_LABELS": {status: _(label) for status, label in IMPORT_JOB_LABELS.items()},
            # Messages of the worker are stored in German; they are translated for the list
            "messages": {job.id: display_message(job.message or "") for job in jobs},
            "base": f"/g/{ctx.group.slug}/admin/imports",
            **extra,
        },
    )


@router.get("", response_class=HTMLResponse)
def import_list(
    request: Request,
    ctx: ImportAccess,
    db: DbSession,
    target: Annotated[str, Query()] = "",
) -> HTMLResponse:
    """Shows the upload form and the jobs of the group.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param target: Optional score set id; uploads from this page then add parts to that set.
        An unknown id or one of another group is ignored.
    :return: The page.
    """
    chosen = group_score_set(db, ctx.group.id, parse_uuid(target))
    return render_list(request, ctx, db, "importer/list.html", target=chosen)


@router.get("/jobs", response_class=HTMLResponse)
def import_jobs(request: Request, ctx: ImportAccess, db: DbSession) -> HTMLResponse:
    """Returns only the job list, which htmx polls while a job is active.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :return: The list without the page frame.
    """
    return render_list(request, ctx, db, "importer/_jobs.html")


@router.post("", response_model=None)
def upload_pdfs(
    request: Request,
    ctx: ImportAccess,
    db: DbSession,
    files: Annotated[list[UploadFile], File()],
    target_score_set_id: Annotated[str, Form()] = "",
) -> Response:
    """Stores the uploaded PDFs and queues a job for each.

    A forScore setlist export (``.4ss``, #390) becomes a draft setlist and one job per PDF in
    it; that needs the right to write setlists as well.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param db: Database session of the request.
    :param files: One or more PDFs, single parts or a complete set, or forScore setlist exports.
    :param target_score_set_id: Optional score set of the group the parts go to; unknown ids are
        ignored. forScore exports ignore it, their PDFs find their piece themselves.
    :return: Redirect to the list, or the list with an error (400, 403 or 409) when a file was
        refused.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    target = group_score_set(db, ctx.group.id, parse_uuid(target_score_set_id))
    # Jobs queued so far, how many of them came as plain PDFs, and forScore exports read
    created = pdfs = exports = 0
    for upload in files:
        name = upload.filename or ""
        try:
            if is_backup(name):
                raise RejectedUploadError(_(BACKUP_REFUSED))
            if is_setlist_export(name, upload.file.read(2)):
                if not ctx.can(SETLIST_PERMISSION):
                    response = render_list(
                        request, ctx, db, "importer/list.html", target=target, error=_(NO_SETLISTS)
                    )
                    response.status_code = status.HTTP_403_FORBIDDEN
                    return response
                upload.file.seek(0)
                outcome = import_setlist_export(
                    db,
                    settings,
                    ctx.group.id,
                    ctx.user.id,
                    read_upload(upload.file, name, settings),
                )
                flash(request, forscore_message(outcome))
                exports += 1
                created += len(outcome.jobs)
                continue
            upload.file.seek(0)
            create_job(
                db,
                settings,
                ctx.group.id,
                ctx.user.id,
                upload.filename or "",
                upload.file,
                target.id if target else None,
            )
        except RejectedUploadError as error:
            name = name or _("Datei")
            response = render_list(
                request,
                ctx,
                db,
                "importer/list.html",
                target=target,
                error=f"{name}: {error.message}",
            )
            response.status_code = status.HTTP_400_BAD_REQUEST
            if created:
                flash(
                    request, _("{count} Datei(en) vor dem Fehler angenommen.").format(count=created)
                )
            return response
        except QuotaExceededError as error:
            response = render_list(
                request, ctx, db, "importer/list.html", target=target, error=error.message
            )
            response.status_code = status.HTTP_409_CONFLICT
            if created:
                flash(
                    request, _("{count} Datei(en) vor dem Fehler angenommen.").format(count=created)
                )
            return response
        created += 1
        pdfs += 1
    # A forScore export has its own message; the count is for plain PDFs only
    if pdfs or not exports:
        flash(
            request,
            _("{count} Datei(en) angenommen, sie werden verarbeitet.").format(count=pdfs),
        )
    return RedirectResponse(f"/g/{ctx.group.slug}/admin/imports", status.HTTP_303_SEE_OTHER)


@router.post("/{job_id}/delete")
def delete_import(request: Request, ctx: ImportAccess, job: GroupJob, db: DbSession) -> Response:
    """Deletes a job with its file, unless it is running right now.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param db: Database session of the request.
    :return: Redirect to the list.
    :raises HTTPException: 409 while the job is running.
    """
    if job.status == ImportJobStatus.RUNNING:
        raise HTTPException(status.HTTP_409_CONFLICT, _("Der Import läuft gerade."))
    delete_job(db, request.app.state.settings, job)
    flash(request, _("Import gelöscht."))
    return RedirectResponse(f"/g/{ctx.group.slug}/admin/imports", status.HTTP_303_SEE_OTHER)


# --- the review ------------------------------------------------------------------------------


def review_context(db: DbSession, ctx: ImportAccess, job: ImportJob) -> dict[str, object]:
    """Collects what the review page shows: parts, pages, instruments and where it can be saved.

    :param db: Database session.
    :param ctx: Group context, editor role.
    :param job: A finished job of the group.
    :return: Template values.
    """
    parts = list(
        db.scalars(
            select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
        )
    )
    pages = {
        p.page_number: p for p in db.scalars(select(ImportPage).where(ImportPage.job_id == job.id))
    }
    piece_id = catalog_piece_id(db, job, ctx.group.account_id)
    sets = review_target_sets(db, job, piece_id)
    return {
        "ctx": ctx,
        "job": job,
        "parts": parts,
        "pages": pages,
        "instruments": list(db.scalars(select(Instrument).order_by(Instrument.sort_order))),
        "suggested_piece": piece_for_group(db, ctx.group, piece_id),
        "forscore_details": review_details(job.source_metadata),
        "target_sets": sets,
        "chosen_target": f"set:{sets[0].id}" if sets else None,
        "CONFIDENCE_THRESHOLD": CONFIDENCE_THRESHOLD,
        "base": f"/g/{ctx.group.slug}/admin/imports",
    }


def finished_job(job: GroupJob) -> ImportJob:
    """Lets only finished jobs into the review.

    :param job: Job from the path, already checked against the group.
    :return: The job.
    :raises HTTPException: 409 while the job is queued, running or failed.
    """
    if job.status != ImportJobStatus.DONE:
        raise HTTPException(status.HTTP_409_CONFLICT, _("Der Import ist noch nicht fertig."))
    return job


FinishedJob = Annotated[ImportJob, Depends(finished_job)]


@router.get("/{job_id}", response_class=HTMLResponse)
def review_page(
    request: Request, ctx: ImportAccess, job: FinishedJob, db: DbSession
) -> HTMLResponse:
    """Shows the review: every found part with previews, to correct before saving.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Finished job from the path.
    :param db: Database session of the request.
    :return: The review page.
    """
    return templates.TemplateResponse(request, "importer/review.html", review_context(db, ctx, job))


@router.get("/{job_id}/pages/{page}/preview.png")
def page_preview(request: Request, ctx: ImportAccess, job: GroupJob, page: int) -> Response:
    """Sends a small picture of a page of the uploaded PDF.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param page: 1-based page number.
    :return: PNG, cached privately because the page of a job never changes.
    :raises HTTPException: 404 for a page the PDF does not have or a missing file.
    """
    try:
        png = preview_png(request.app.state.settings, job, page)
    except (IndexError, OSError, ValueError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def parse_review_form(form: dict[str, str], parts: list[ImportPart]) -> ConfirmInput:
    """Turns the review form into the confirmation the service works on.

    :param form: Submitted fields: ``title`` and co., ``target``, ``part_<id>_…`` per part (also
        ``_merge``, which joins the part to the one before) and
        ``page_<n>_part`` per page.
    :param parts: The parts of the job, they define which fields exist.
    :return: The confirmation; invalid ids simply stay empty and are rejected by the service.
    """

    pages_of: dict[str, list[int]] = {str(part.id): [] for part in parts}
    for key, value in form.items():
        if key.startswith("page_") and key.endswith("_part") and value in pages_of:
            number = short_number(key.removeprefix("page_").removesuffix("_part"))
            if number is not None:
                pages_of[value].append(number)
    # "Mit vorheriger Stimme verbinden" moves the pages of a part to the part before it
    merged: set[str] = set()
    anchor = str(parts[0].id) if parts else ""
    for part in parts[1:]:
        if f"part_{part.id}_merge" in form:
            pages_of[anchor].extend(pages_of[str(part.id)])
            pages_of[str(part.id)] = []
            merged.add(str(part.id))
        else:
            anchor = str(part.id)
    target = form.get("target", "")
    inputs = []
    for part in parts:
        prefix = f"part_{part.id}_"
        inputs.append(
            PartInput(
                instrument_id=parse_uuid(form.get(prefix + "instrument")),
                part=form.get(prefix + "part", "").strip() or None,
                tuning=form.get(prefix + "tuning", "").strip() or None,
                pages=sorted(pages_of[str(part.id)]),
                discard=prefix + "discard" in form or str(part.id) in merged,
                learn_synonym=form.get(prefix + "synonym") if prefix + "learn" in form else None,
            )
        )
    return ConfirmInput(
        title=form.get("title", ""),
        composer=form.get("composer"),
        arranger=form.get("arranger"),
        archive_number=form.get("archive_number"),
        piece_id=parse_uuid(target.removeprefix("piece:")) if target.startswith("piece:") else None,
        target_score_set_id=parse_uuid(target.removeprefix("set:"))
        if target.startswith("set:")
        else None,
        parts=inputs,
    )


def review_fields(parts: list[ImportPart]) -> dict[str, str]:
    """Names the fields of the review form by what the service calls them in a refusal.

    :param parts: The parts of the job in the order they were sent.
    :return: Name in the form by the name of the service. ``parts.0.pages`` has none, the pages
        are chosen one by one.
    """
    fields = {"piece_id": "target", "target_score_set_id": "target"}
    for place, part in enumerate(parts):
        for name in ("instrument_id", "part", "tuning"):
            fields[f"parts.{place}.{name}"] = f"part_{part.id}_{name.removesuffix('_id')}"
    return fields


@router.post("/{job_id}/confirm", response_model=None)
def confirm_review(
    request: Request,
    ctx: ImportAccess,
    job: FinishedJob,
    db: DbSession,
    submitted: SubmittedForm,
) -> Response:
    """Saves the reviewed import as a score set with its parts.

    :param request: Current request with the review form.
    :param ctx: Group context, editor role.
    :param job: Finished job from the path.
    :param db: Database session of the request.
    :param submitted: The review form.
    :return: Redirect to the score set, or to the imports when the form says ``after=imports`` or
        the import is gone, e.g. after a double click, or its score set is; the review
        with the error (400) and the input kept.
    """
    form = text_fields(submitted)
    parts = list(
        db.scalars(
            select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
        )
    )
    try:
        score_set = confirm_import(
            db, request.app.state.settings, job, parse_review_form(form, parts)
        )
    except ImportGoneError as error:
        flash(request, str(error), "warning")
        return RedirectResponse(f"/g/{ctx.group.slug}/admin/imports", status.HTTP_303_SEE_OTHER)
    except ConfirmError as error:
        context = review_context(db, ctx, job)
        context.update(errors=errors_at(error, review_fields(parts)), form=form)
        return templates.TemplateResponse(
            request, "importer/review.html", context, status_code=status.HTTP_400_BAD_REQUEST
        )
    flash(request, _("Notensatz aus dem Import angelegt."))
    if form.get("after") == "imports":
        # Back to the list, for the next file of a set imported file by file
        return RedirectResponse(f"/g/{ctx.group.slug}/admin/imports", status.HTTP_303_SEE_OTHER)
    return RedirectResponse(
        f"/g/{ctx.group.slug}/scores/{score_set.id}?voices=all", status.HTTP_303_SEE_OTHER
    )


@router.get("/{job_id}/targets", response_class=HTMLResponse)
def search_targets(
    request: Request,
    ctx: ImportAccess,
    job: GroupJob,
    db: DbSession,
    q: Annotated[str, Query(max_length=100)] = "",
) -> HTMLResponse:
    """Returns the "Wohin?" selection with the score sets that match a search, htmx fills it.

    The hits come first and the first one is preselected; the chosen target of the job, the
    sets of the suggested piece and the options for a new score set stay available.

    :param request: Current request.
    :param ctx: Group context, editor role.
    :param job: Job from the path, already checked against the group.
    :param db: Database session of the request.
    :param q: Search term for title, composer or arranger; blank gives the plain selection.
    :return: The select element without the page frame.
    """
    hits: list[ScoreSet] = []
    if q.strip():
        found, _total = search_score_sets(
            db, ctx.group.id, ScoreFilters(query=q.strip(), per_page=SEARCH_HITS)
        )
        hits = list(found)
    piece_id = catalog_piece_id(db, job, ctx.group.account_id)
    sets = hits + [s for s in review_target_sets(db, job, piece_id) if s not in hits]
    return templates.TemplateResponse(
        request,
        "importer/_target_select.html",
        {
            "job": job,
            "target_sets": sets,
            "suggested_piece": piece_for_group(db, ctx.group, piece_id),
            "chosen": f"set:{sets[0].id}" if sets else "",
            "searched": bool(q.strip()),
        },
    )
