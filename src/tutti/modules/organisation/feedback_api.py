# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the feedback of an event (#620).

Below ``/api/v1/g/{slug}/organisation``:

- ``GET|POST …/projects/{project_id}/feedback`` list the entries of a project (filters as on the
  page: ``category``, ``author_id``, ``status``, ``q``, ``sort``) and note one. ``client_id`` makes
  noting idempotent for the app that captured entries offline: the first request answers 201, a
  repeat with the same id 200 with the entry made first, an id that names an entry of another
  project or author 409 with the code ``client_id_taken``. ``noted_at`` is the moment the app
  captured it; a moment in the future is cut to now.
- ``GET|PATCH|DELETE …/feedback/{feedback_id}`` read, change (only the fields sent) and delete one.
- ``GET …/feedback/{feedback_id}/photos/{photo_id}/file|preview`` sends a photo of an entry to
  whoever may see the entry, also without the read permission (the photo is a document of the
  project, but ``documents.visible_to`` hides it from everybody else).
- ``POST …/feedback/{feedback_id}/photo`` adds a photo (multipart ``file``), stored as a document
  of the project naming the entry.
- ``POST …/projects/{project_id}/feedback/merge`` merges entries that say the same into one.
- ``POST …/feedback/{feedback_id}/apply-to-template`` turns an entry marked ``adopt`` into a change
  of a template: with ``confirm: false`` it only answers what would change (nothing is written),
  with ``confirm: true`` it writes the change and marks the entry ``done``.

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the entrance lets
through the read permission or the own tasks (``ApiOrganisationFeedbackAccess``), the rules per
project live in ``feedback.py``. A project in which the caller may not note feedback answers 404
like a project of another group, so does an entry the caller may not see (another member's entry
without the right to evaluate) and an entry of another project than the one in the path. Status,
merging and the change of a template need the right to evaluate (``organisation.feedback`` or the
lead of the project), else 403; confirming the change of a template also ``organisation.vorlagen``
(403). A value that breaks a rule answers 422 with a German message, a refused photo 422 and a full
storage 409 with the code ``quota_exceeded``.
"""

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.api.answers import JPEG, UPLOADED, file_answer, repeated_answer
from tutti.api.errors import refusal
from tutti.api.models import ClockTime, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import (
    FeedbackCategory,
    FeedbackImportance,
    FeedbackPhase,
    FeedbackStatus,
    PlanningAttachment,
    PlanningFeedback,
    PlanningProject,
)
from tutti.modules.organisation import feedback as service
from tutti.modules.organisation.access import TEMPLATES, ApiOrganisationFeedbackAccess
from tutti.modules.organisation.api import unprocessable
from tutti.modules.organisation.blueprint import read_template
from tutti.modules.organisation.blueprint_doc import Offset, document_keys
from tutti.modules.organisation.document_api import FILE_HEADERS, DocumentOut, document_out
from tutti.modules.organisation.documents import file_key, preview_key
from tutti.modules.organisation.service import MAX_NAME, PlanningError, project_in_group
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

# Most entries one request merges, far more than an evaluation ever needs
MAX_MERGE = 500
# Fields of a change of a template by their name in the service and in the form
CHANGE_FIELDS = {
    "package": "package_id",
    "checklist": "checklist_id",
    "task": "task_id",
    "starts": "starts_offset",
    "due": "due_offset",
}
SortKey = Literal["newest", "oldest", "category", "status", "importance"]


class FeedbackMergedOut(ResponseModel):
    """An entry merged into another, shown at it with its author."""

    id: uuid.UUID
    text: str
    author_name: str | None = Field(description="Who noted it, kept when the account goes")
    own: bool = Field(description="Noted by the caller")
    noted_at: datetime


class FeedbackOut(ResponseModel):
    """A feedback entry of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    client_id: uuid.UUID | None = Field(description="Id the app chose when it captured the entry")
    text: str = Field(description="The entry as noted, plain text")
    category: FeedbackCategory | None = Field(
        description="`setup`, `technology`, `catering`, `staff`, `process`, `other` or `null`"
    )
    importance: FeedbackImportance | None = Field(description="`low`, `normal`, `high` or `null`")
    status: FeedbackStatus = Field(description="`new`, `adopt`, `later`, `rejected` or `done`")
    phase: FeedbackPhase | None = Field(
        description="`before`, `during` or `after` the event days, `null` without event days"
    )
    package_id: uuid.UUID | None = Field(description="Work package of the same project")
    task_id: uuid.UUID | None = Field(description="Task of the same project")
    shift_id: uuid.UUID | None = Field(description="Shift of the same project")
    merged_into_id: uuid.UUID | None = Field(
        description="Entry this one was merged into, `null` while it is listed on its own"
    )
    merged: list[FeedbackMergedOut] = Field(
        description="Entries merged into this one that the caller may see, oldest first"
    )
    author_name: str | None = Field(description="Who noted it, kept when the account goes")
    own: bool = Field(description="Noted by the caller")
    noted_at: datetime = Field(description="When it was noted, also offline in the app")
    can_evaluate: bool = Field(
        description="The caller evaluates the feedback of the project (`organisation.feedback` or "
        "its lead): sees all entries and sets the status; the same for every entry"
    )
    photos: list[DocumentOut] = Field(description="Photos of the entry, documents of the project")
    applied_template_id: uuid.UUID | None = Field(
        description="Template changed from this entry, `null` when none or when it is gone"
    )
    applied_at: datetime | None = Field(description="When the template was changed")
    applied_change_summary: str | None = Field(
        description="What changed in the template, one line in the language of the caller"
    )
    created_at: datetime
    updated_at: datetime


class FeedbackInput(RequestModel):
    """A new feedback entry; only the text is needed."""

    text: str = Field(min_length=1, max_length=service.MAX_TEXT)
    client_id: uuid.UUID | None = Field(
        None, description="Id chosen by the app; sending it again returns the entry made first"
    )
    noted_at: datetime | None = Field(
        None, description="When the app captured it, with a zone; later than now counts as now"
    )
    category: FeedbackCategory | None = None
    importance: FeedbackImportance | None = None
    package_id: uuid.UUID | None = Field(None, description="Work package of the same project")
    task_id: uuid.UUID | None = Field(None, description="Task of the same project")
    shift_id: uuid.UUID | None = Field(None, description="Shift of the same project")


class FeedbackPatch(RequestModel):
    """Changes to an entry; only the fields sent change, author and moment stay."""

    text: Omittable[str] = Field(None, min_length=1, max_length=service.MAX_TEXT)
    category: FeedbackCategory | None = Field(None, description="`null` removes it")
    importance: FeedbackImportance | None = Field(None, description="`null` removes it")
    status: Omittable[FeedbackStatus] = Field(
        None, description="Only with the right to evaluate the project, else 403"
    )
    package_id: uuid.UUID | None = Field(None, description="`null` removes the link")
    task_id: uuid.UUID | None = Field(None, description="`null` removes the link")
    shift_id: uuid.UUID | None = Field(None, description="`null` removes the link")


class FeedbackMergeInput(RequestModel):
    """Entries of the same project merged into one."""

    target_id: uuid.UUID = Field(description="Entry that stays in the list")
    ids: list[uuid.UUID] = Field(
        min_length=1, max_length=MAX_MERGE, description="Entries merged into the target"
    )


class ApplyToTemplateInput(RequestModel):
    """A change of a template made from an entry.

    ``package_id``, ``checklist_id`` and ``task_id`` take the short keys of the template document
    (``p1``, ``c1``, ``t1`` as ``GET …/templates/{id}`` returns them). Row ids are not accepted.
    """

    confirm: bool = Field(
        False, description="`false` only previews, `true` writes (needs `organisation.vorlagen`)"
    )
    kind: service.ChangeKind = Field(
        description="`task` (new task), `checklist_item` (new item) or `reschedule` (move a task)"
    )
    template_id: uuid.UUID | None = Field(
        None, description="Template to change; empty takes the one the project was made from"
    )
    title: str | None = Field(
        None, max_length=MAX_NAME, description="Empty takes the first line of the entry"
    )
    description: str | None = Field(
        None, max_length=service.MAX_TEXT, description="New task: empty takes the whole entry"
    )
    package_id: str | None = Field(
        None, max_length=64, description="New task: work package of the template (key such as `p1`)"
    )
    starts_offset: Offset | None = Field(
        None, description="First day, days from the event day, negative before it"
    )
    due_offset: Offset | None = Field(
        None, description="Due day, days from the event day, negative before it"
    )
    role: str | None = Field(
        None, max_length=MAX_NAME, description="Function responsible for the new task or item"
    )
    checklist_id: str | None = Field(
        None, max_length=64, description="New item: checklist of the template (key such as `c1`)"
    )
    checklist_name: str | None = Field(
        None, max_length=MAX_NAME, description="New item: name of a new checklist without one"
    )
    at_time: ClockTime | None = Field(None, description="New item: time of day on a quarter hour")
    task_id: str | None = Field(
        None, max_length=64, description="Reschedule: task of the template (key such as `t1`)"
    )


class TemplateChangeOut(ResponseModel):
    """What a change of a template does or did."""

    template_id: uuid.UUID
    template_name: str
    kind: service.ChangeKind
    summary: str = Field(description="One line naming the change, in the language of the caller")
    title: str = Field(description="Title of the new or moved task, or of the new item")
    before: OptionalText = Field(description="Days of a moved task before, `null` otherwise")
    after: str = Field(description="Days of the new or moved task, or the time of the item")
    target: OptionalText = Field(
        description="Checklist or work package it goes into, `null` for none"
    )
    origin: str = Field(description="Name of the project the template entry names as origin")
    applied: bool = Field(description="`true` when written, `false` for a preview")


# --- Loading --------------------------------------------------------------------------------


def _not_found() -> HTTPException:
    """Answers an object the caller may not reach like one that does not exist.

    :return: 404.
    """
    return HTTPException(status.HTTP_404_NOT_FOUND)


def get_capture_project(
    project_id: uuid.UUID, ctx: ApiOrganisationFeedbackAccess, db: DbSession
) -> PlanningProject:
    """Loads the project of the path in which the caller may note feedback.

    :param project_id: Id from the path.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :return: The project.
    :raises HTTPException: 404 for a project of another group or one the caller does not work in.
    """
    try:
        project = project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise _not_found() from None
    if not service.may_capture(db, ctx, project):
        raise _not_found()
    return project


CaptureProject = Annotated[PlanningProject, Depends(get_capture_project)]


def _visible(
    db: Session, ctx: GroupContext, feedback_id: uuid.UUID
) -> tuple[PlanningFeedback, PlanningProject]:
    """Loads an entry of the group the caller may see, with its project.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param feedback_id: Id of the entry.
    :return: Entry and project.
    :raises HTTPException: 404 for an entry of another group, of a project the caller may not
        note in, or another member's entry without the right to evaluate.
    """
    try:
        entry = service.feedback_in_group(db, ctx.group, feedback_id)
    except LookupError:
        raise _not_found() from None
    project = db.get(PlanningProject, entry.project_id)
    if project is None or not service.may_capture(db, ctx, project):
        raise _not_found()
    if not service.may_see(ctx, project, entry):
        raise _not_found()
    return entry, project


def _photo(db: Session, entry: PlanningFeedback, document_id: uuid.UUID) -> PlanningAttachment:
    """Loads a photo of an entry the caller may see.

    :param db: Database session.
    :param entry: The entry, already checked with ``may_see``.
    :param document_id: Id from the path.
    :return: The photo.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    try:
        return service.photo_of(db, entry, document_id)
    except LookupError:
        raise _not_found() from None


def get_feedback(
    feedback_id: uuid.UUID, ctx: ApiOrganisationFeedbackAccess, db: DbSession
) -> tuple[PlanningFeedback, PlanningProject]:
    """Loads the entry of the path the caller may see.

    :param feedback_id: Id from the path.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :return: Entry and its project.
    :raises HTTPException: 404 as ``_visible``.
    """
    return _visible(db, ctx, feedback_id)


FeedbackByPath = Annotated[tuple[PlanningFeedback, PlanningProject], Depends(get_feedback)]


# --- Converting -----------------------------------------------------------------------------


def _merged_out(ctx: GroupContext, entry: PlanningFeedback) -> FeedbackMergedOut:
    """Converts an entry merged into another.

    :param ctx: Group context of the request.
    :param entry: The merged entry.
    :return: The short answer.
    """
    return FeedbackMergedOut(
        id=entry.id,
        text=entry.body,
        author_name=entry.author_name,
        own=entry.author_id == ctx.user.id,
        noted_at=entry.noted_at,
    )


def photo_out(ctx: GroupContext, entry: PlanningFeedback, photo: PlanningAttachment) -> DocumentOut:
    """Converts a photo of an entry with the paths below the entry.

    The paths of the documents of the project (``…/documents/{id}/file``) need the read permission
    and show no photo of an entry the caller may not see; whoever may see the entry gets its photos
    from ``…/feedback/{id}/photos/{id}/file``, also with the own tasks alone.

    :param ctx: Group context of the request.
    :param entry: The entry the photo belongs to.
    :param photo: The photo.
    :return: The photo with ``file_path`` and ``preview_path`` of the entry.
    """
    base = f"/api/v1/g/{ctx.group.slug}/organisation/feedback/{entry.id}/photos/{photo.id}"
    return document_out(ctx, photo).model_copy(
        update={
            "file_path": f"{base}/file",
            "preview_path": f"{base}/preview" if photo.preview_stored_name else None,
        }
    )


def feedback_out(
    ctx: GroupContext, project: PlanningProject, row: service.FeedbackRow
) -> FeedbackOut:
    """Converts an entry with the entries merged into it and its photos.

    :param ctx: Group context of the request, for ``own`` and the paths of the photos.
    :param project: The project of the entry, for ``can_evaluate``.
    :param row: The entry as ``feedback_rows`` or ``_row`` gives it.
    :return: The answer.
    """
    entry = row.entry
    return FeedbackOut(
        id=entry.id,
        project_id=entry.project_id,
        client_id=entry.client_id,
        text=entry.body,
        category=entry.category,
        importance=entry.importance,
        status=entry.status,
        phase=entry.phase,
        package_id=entry.package_id,
        task_id=entry.task_id,
        shift_id=entry.shift_id,
        merged_into_id=entry.merged_into_id,
        merged=[_merged_out(ctx, each) for each in row.merged],
        author_name=entry.author_name,
        own=entry.author_id == ctx.user.id,
        noted_at=entry.noted_at,
        can_evaluate=service.may_evaluate(ctx, project),
        photos=[photo_out(ctx, row.entry, photo) for photo in row.photos],
        applied_template_id=entry.applied_template_id,
        applied_at=entry.applied_at,
        applied_change_summary=service.change_summary(entry.applied_change)
        if entry.applied_change
        else None,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


def _row(
    db: Session, ctx: GroupContext, project: PlanningProject, entry: PlanningFeedback
) -> service.FeedbackRow:
    """Collects one entry with the entries merged into it the caller may see and its photos.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project of the entry.
    :param entry: The entry.
    :return: The row.
    """
    merged = [
        each
        for each in db.scalars(
            select(PlanningFeedback)
            .where(PlanningFeedback.merged_into_id == entry.id)
            .order_by(PlanningFeedback.noted_at, PlanningFeedback.id)
        )
        if service.may_see(ctx, project, each)
    ]
    return service.FeedbackRow(entry=entry, merged=merged, photos=service.photos_of(db, entry))


def _evaluating(ctx: GroupContext, project: PlanningProject) -> None:
    """Refuses a caller who does not evaluate the feedback of the project.

    :param ctx: Group context of the request.
    :param project: The project.
    :raises HTTPException: 403 without ``organisation.feedback`` and not the lead.
    """
    if not service.may_evaluate(ctx, project):
        raise HTTPException(status.HTTP_403_FORBIDDEN)


# --- Routes ---------------------------------------------------------------------------------


@router.get("/projects/{project_id}/feedback")
def list_feedback(
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    project: CaptureProject,
    category: Annotated[
        FeedbackCategory | Literal["none"] | None,
        Query(description="Only this category, `none` for entries without one"),
    ] = None,
    author_id: Annotated[
        uuid.UUID | None, Query(description="Only entries of this account")
    ] = None,
    status_: Annotated[
        FeedbackStatus | None, Query(alias="status", description="Only this status")
    ] = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Words the text must contain")
    ] = None,
    sort: Annotated[SortKey, Query(description="Order of the list")] = "newest",
) -> list[FeedbackOut]:
    """Lists the entries of a project: all for whoever evaluates it, else the caller's own.

    Entries merged into another are not listed on their own, they come in ``merged`` of the
    entry they were merged into.

    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param project: Project from the path, one the caller may note feedback in.
    :param category: Only this category, ``none`` for entries without one.
    :param author_id: Only entries of this account.
    :param status_: Only this status.
    :param q: Words the text must contain, case does not matter.
    :param sort: ``newest``, ``oldest``, ``category``, ``status`` or ``importance``.
    :return: The entries.
    """
    own_only = None if service.may_evaluate(ctx, project) else ctx.user.id
    filters = service.FeedbackFilter(
        category=category, author_id=author_id, status=status_, query=q, sort=sort
    )
    rows = service.feedback_rows(db, project, author_id=own_only, filters=filters)
    return [feedback_out(ctx, project, row) for row in rows]


@router.post(
    "/projects/{project_id}/feedback",
    status_code=status.HTTP_201_CREATED,
    responses=repeated_answer(FeedbackOut),
)
def create_feedback_api(
    body: FeedbackInput,
    response: Response,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    project: CaptureProject,
) -> FeedbackOut:
    """Notes a feedback entry, written by the caller; idempotent with ``client_id``.

    :param body: Text and optional details, id and moment of the app.
    :param response: Answer, 200 instead of 201 for a repeated ``client_id``.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param project: Project from the path, one the caller may note feedback in.
    :return: The new entry, or the entry made first with the same ``client_id``.
    :raises HTTPException: 409 with code ``client_id_taken`` when the ``client_id`` names an entry
        of another project or author, 422 for a value that breaks a rule.
    """
    details = service.FeedbackChange(
        category=body.category,
        importance=body.importance,
        package_id=body.package_id,
        task_id=body.task_id,
        shift_id=body.shift_id,
    )
    try:
        service.check_links(db, ctx, project, details)
        entry, created = service.create_feedback(
            db,
            ctx.group,
            project,
            body.text,
            ctx.user,
            client_id=body.client_id,
            noted_at=body.noted_at,
            details=details,
        )
    except service.FeedbackConflictError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from None
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return feedback_out(ctx, project, _row(db, ctx, project, entry))


@router.get("/feedback/{feedback_id}")
def get_feedback_api(
    ctx: ApiOrganisationFeedbackAccess, db: DbSession, found: FeedbackByPath
) -> FeedbackOut:
    """Reads one entry with the entries merged into it and its photos.

    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path and its project.
    :return: The entry.
    """
    entry, project = found
    return feedback_out(ctx, project, _row(db, ctx, project, entry))


@router.patch("/feedback/{feedback_id}")
def update_feedback_api(
    body: FeedbackPatch, ctx: ApiOrganisationFeedbackAccess, db: DbSession, found: FeedbackByPath
) -> FeedbackOut:
    """Changes an entry; only the fields sent change, author and moment stay.

    The author changes text, category, importance and links of their own entries. A changed
    ``status`` needs the right to evaluate the project and answers 403 without it (sending the
    status it already has is accepted), like merging and the change of a template.

    :param body: Fields to change.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path and its project.
    :return: The changed entry.
    :raises HTTPException: 403 for a changed status without the right to evaluate, 422 for an
        emptied text or status or a value that breaks a rule.
    """
    entry, project = found
    sent = body.model_fields_set
    evaluate = service.may_evaluate(ctx, project)
    if "status" in sent and body.status != entry.status and not evaluate:
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    change = service.FeedbackChange(
        **{
            name: getattr(body, name)
            for name in (
                "text",
                "category",
                "importance",
                "status",
                "package_id",
                "task_id",
                "shift_id",
            )
            if name in sent
        }
    )
    try:
        service.check_links(db, ctx, project, change, entry)
        service.update_feedback(db, entry, change, evaluate=evaluate)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return feedback_out(ctx, project, _row(db, ctx, project, entry))


@router.delete("/feedback/{feedback_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_feedback_api(
    request: Request, ctx: ApiOrganisationFeedbackAccess, db: DbSession, found: FeedbackByPath
) -> Response:
    """Deletes an entry with its photos; merged entries are listed again.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path (the caller's own or one they evaluate).
    :return: Empty answer.
    """
    del ctx  # checked by the dependency
    entry, _project = found
    service.delete_feedback(db, request.app.state.settings, entry)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/feedback/{feedback_id}/photo", status_code=status.HTTP_201_CREATED)
def add_feedback_photo_api(
    request: Request,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    found: FeedbackByPath,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    """Adds a photo to an entry, stored as a photo of the project naming it.

    The photo is turned upright and written again without metadata (HEIC becomes JPEG).

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path (the caller's own or one they evaluate).
    :param file: The upload, at most ``MAX_UPLOAD_MB``.
    :return: The new photo.
    :raises HTTPException: 404 when the project was deleted in the meantime, 422 for a file that
        is no picture or too many documents, 409 (code ``quota_exceeded``) when the storage of the
        account is full.
    """
    entry, project = found
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    try:
        content = read_upload(file.file, settings)
        photo = service.add_feedback_photo(
            db, settings, project, entry, content, file.filename, ctx.user
        )
    except QuotaExceededError as error:
        # Frees the locks on group and project at once, as the document route does
        db.rollback()
        raise api_error(error) from error
    except AttachmentFileError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except LookupError:
        db.rollback()
        raise _not_found() from None
    db.commit()
    return photo_out(ctx, entry, photo)


@router.get(
    "/feedback/{feedback_id}/photos/{photo_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def feedback_photo_file(
    request: Request,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    found: FeedbackByPath,
    photo_id: uuid.UUID,
) -> Response:
    """Sends the file of a photo of an entry, answering ``Range`` with ``206``.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path, one the caller may see.
    :param photo_id: Id of the photo.
    :return: The file with its name.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    del ctx  # checked by the dependency
    photo = _photo(db, found[0], photo_id)
    try:
        return file_store(request.app.state.settings).response(
            request,
            file_key(photo),
            photo.content_type,
            FILE_HEADERS,
            filename=photo.filename,
        )
    except FileNotFoundError:
        raise _not_found() from None


@router.get(
    "/feedback/{feedback_id}/photos/{photo_id}/preview",
    response_class=Response,
    responses=file_answer(JPEG, ranges=True),
)
def feedback_photo_preview(
    request: Request,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    found: FeedbackByPath,
    photo_id: uuid.UUID,
) -> Response:
    """Sends the JPEG preview of a photo of an entry.

    :param request: Current request.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path, one the caller may see.
    :param photo_id: Id of the photo.
    :return: The preview, 404 without one.
    :raises HTTPException: 404 for a document that is no photo of this entry.
    """
    del ctx  # checked by the dependency
    key = preview_key(_photo(db, found[0], photo_id))
    if key is None:
        raise _not_found()
    try:
        return file_store(request.app.state.settings).response(
            request, key, "image/jpeg", FILE_HEADERS, disposition="inline"
        )
    except FileNotFoundError:
        raise _not_found() from None


@router.post("/projects/{project_id}/feedback/merge")
def merge_feedback_api(
    body: FeedbackMergeInput,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    project: CaptureProject,
) -> FeedbackOut:
    """Merges entries that say the same into one; their authors and texts stay at it.

    :param body: The entry that stays and the entries merged into it.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param project: Project from the path, one the caller may note feedback in.
    :return: The target with the entries merged into it.
    :raises HTTPException: 403 without the right to evaluate the project, 404 for an entry of
        another group or project, 422 when the target was merged itself or nothing is left.
    """
    _evaluating(ctx, project)

    def load(feedback_id: uuid.UUID) -> PlanningFeedback:
        """Loads an entry of the project of the path.

        :param feedback_id: Id from the body.
        :return: The entry.
        :raises HTTPException: 404 for an entry of another group or project.
        """
        try:
            entry = service.feedback_in_group(db, ctx.group, feedback_id)
        except LookupError:
            raise _not_found() from None
        if entry.project_id != project.id:
            raise _not_found()
        return entry

    target = load(body.target_id)
    others = [load(each) for each in dict.fromkeys(body.ids)]
    try:
        service.merge_feedback(db, target, others)
    except PlanningError as error:
        db.rollback()
        raise unprocessable(error) from None
    db.commit()
    return feedback_out(ctx, project, _row(db, ctx, project, target))


@router.post("/feedback/{feedback_id}/unmerge")
def unmerge_feedback_api(
    ctx: ApiOrganisationFeedbackAccess, db: DbSession, found: FeedbackByPath
) -> FeedbackOut:
    """Takes a merged entry out of its target, so it is listed on its own again.

    An entry that was not merged stays as it is.

    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path and its project.
    :return: The entry.
    :raises HTTPException: 403 without the right to evaluate the project, 404 for an entry of
        another group.
    """
    entry, project = found
    _evaluating(ctx, project)
    if entry.merged_into_id is not None:
        service.unmerge_feedback(db, entry)
        db.commit()
    return feedback_out(ctx, project, _row(db, ctx, project, entry))


def _translate_keys(
    db: Session,
    ctx: ApiOrganisationFeedbackAccess,
    project: PlanningProject,
    change: service.TemplateChange,
) -> service.TemplateChange:
    """Replaces the short keys of the template document in a change by the row ids of the template.

    Uses the mapping of ``to_document`` (``document_keys``), so a key means what ``GET
    …/templates/{id}`` shows. Row ids are not taken: they match no short key.

    :param db: Database session of the request.
    :param ctx: Group context.
    :param project: Project of the entry, whose origin template is the default target.
    :param change: The change with short keys.
    :return: The change with row ids in ``package``, ``checklist`` and ``task``.
    :raises PlanningError: naming the field when a key is not in the template, or when no template
        fits (as ``target_template``).
    """
    if not (change.package or change.checklist or change.task):
        return change
    template = service.target_template(db, ctx.group, project, change.template_id)
    keys = {short: row for row, short in document_keys(read_template(db, template)).items()}
    changed: dict[str, str] = {}
    for field, attribute, prefix in (
        ("package_id", "package", "p"),
        ("checklist_id", "checklist", "c"),
        ("task_id", "task", "t"),
    ):
        short = getattr(change, attribute)
        if not short:
            continue
        if not short.startswith(prefix) or short not in keys:
            raise PlanningError(
                _("Der Schlüssel {key} im Feld {field} gehört nicht zur Vorlage.").format(
                    key=short, field=field
                ),
                field,
            )
        changed[attribute] = keys[short]
    return replace(change, **changed)


@router.post("/feedback/{feedback_id}/apply-to-template")
def apply_to_template_api(
    body: ApplyToTemplateInput,
    ctx: ApiOrganisationFeedbackAccess,
    db: DbSession,
    found: FeedbackByPath,
) -> TemplateChangeOut:
    """Previews or writes the change of a template made from an entry marked ``adopt``.

    With ``confirm: false`` nothing is written: the answer says what would change, so a client can
    show it first. With ``confirm: true`` the change is written into the template, the template
    entry names the project as its origin, and the entry turns ``done`` with what changed.

    :param body: The change and whether to write it.
    :param ctx: Group context with the read permission or the own tasks.
    :param db: Database session of the request.
    :param found: Entry from the path and its project.
    :return: What changes or changed.
    :raises HTTPException: 403 without the right to evaluate the project, or for ``confirm``
        without ``organisation.vorlagen``; 422 when the entry is not ``adopt``, was merged, no
        template fits or the change breaks a rule of templates.
    """
    entry, project = found
    _evaluating(ctx, project)
    if body.confirm and not ctx.can(TEMPLATES):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    change = service.TemplateChange(
        kind=body.kind,
        template_id=body.template_id,
        title=body.title,
        description=body.description,
        package=body.package_id,
        starts=body.starts_offset,
        due=body.due_offset,
        role=(body.role or "").strip() or None,
        checklist=body.checklist_id,
        checklist_name=body.checklist_name,
        at_time=body.at_time,
        task=body.task_id,
    )
    try:
        change = _translate_keys(db, ctx, project, change)
        if body.confirm:
            preview = service.apply_template_change(db, ctx.group, project, entry, change, ctx.user)
        else:
            preview = service.preview_template_change(db, ctx.group, project, entry, change)
    except PlanningError as error:
        db.rollback()
        # A rule of the template names the changed entry in it (``tasks.4.due``)
        error.field = (error.field or "").rpartition(".")[2] or None
        raise unprocessable(error, CHANGE_FIELDS) from None
    if body.confirm:
        db.commit()
    return TemplateChangeOut(
        template_id=preview.template.id,
        template_name=preview.template.name,
        kind=preview.kind,
        summary=preview.summary,
        title=preview.title,
        before=preview.before,
        after=preview.after,
        target=preview.target,
        origin=preview.origin,
        applied=body.confirm,
    )
