# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the documents and photos of a project (#449).

Below ``/api/v1/g/{slug}/organisation``: ``GET|POST …/projects/{project_id}/documents`` list the
documents of a project and upload one (multipart: ``file``, ``kind``, optional ``title`` and
``task_id``), ``GET|PATCH|DELETE …/documents/{document_id}`` read, change (title, task) and remove
one, ``GET …/documents/{document_id}/file`` and ``…/preview`` send the file and its JPEG preview
(both answer ``Range``). Reading needs the read permission of the module (checked by the
registry), the rest ``organisation.schreiben``. A project, task or document of another group
answers 404, a refused file 422, a full storage 409 with the code ``quota_exceeded``. The rules
live in ``documents.py``.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.answers import JPEG, UPLOADED, file_answer
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.models import AttachmentKind, PlanningAttachment
from tutti.modules.organisation.access import ApiOrganisationWriteAccess
from tutti.modules.organisation.api import ProjectByPath
from tutti.modules.organisation.documents import (
    TITLE_LENGTH,
    add_document,
    delete_document,
    document_in_group,
    documents,
    file_key,
    preview_key,
    update_document,
)
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/organisation", tags=["organisation"])

# Files of a document never change, a new upload is a new document; private because rights can
# be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}


class DocumentOut(ResponseModel):
    """A document or photo of a project."""

    id: uuid.UUID
    project_id: uuid.UUID
    task_id: uuid.UUID | None = Field(description="Task of the same project, `null` for none")
    feedback_id: uuid.UUID | None = Field(
        description="Feedback entry the photo belongs to (#620), `null` for none; such a photo "
        "is seen only by the author and those who evaluate the entry"
    )
    kind: AttachmentKind = Field(description="`photo` or `document`")
    title: str | None
    filename: str = Field(description="Name offered on download")
    content_type: str = Field(description="Media type of the stored file")
    size_bytes: int
    sha256: str = Field(description="Checksum of the stored file, hex")
    file_path: str = Field(description="Path of the file, answers Range")
    preview_path: str | None = Field(description="Path of a JPEG preview, `null` without one")
    created_at: datetime
    updated_at: datetime


class DocumentPatch(RequestModel):
    """Changes to a document; only the fields sent change."""

    title: str | None = Field(None, max_length=TITLE_LENGTH, description="Empty removes it")
    task_id: uuid.UUID | None = Field(None, description="Task of the project, `null` for none")


def document_out(ctx: GroupContext, document: PlanningAttachment) -> DocumentOut:
    """Converts a document, with paths below the group of the request.

    :param ctx: Group context of the request.
    :param document: The document.
    :return: The answer.
    """
    base = f"/api/v1/g/{ctx.group.slug}/organisation/documents/{document.id}"
    return DocumentOut(
        id=document.id,
        project_id=document.project_id,
        task_id=document.task_id,
        feedback_id=document.feedback_id,
        kind=document.kind,
        title=document.title,
        filename=document.filename,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        file_path=f"{base}/file",
        preview_path=f"{base}/preview" if document.preview_stored_name else None,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def get_document(document_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession) -> PlanningAttachment:
    """Loads the document of the path from the group.

    :param document_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The document.
    :raises HTTPException: 404 for a document of another group or a feedback photo the member
        may not see.
    """
    try:
        return document_in_group(db, ctx, document_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


DocumentByPath = Annotated[PlanningAttachment, Depends(get_document)]


@router.get("/projects/{project_id}/documents")
def list_documents(ctx: ApiGroupAccess, db: DbSession, project: ProjectByPath) -> list[DocumentOut]:
    """Lists the documents of a project, then its photos, each newest first.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param project: Project from the path.
    :return: The documents.
    """
    return [document_out(ctx, document) for document in documents(db, project, ctx)]


@router.post("/projects/{project_id}/documents", status_code=status.HTTP_201_CREATED)
def upload_document(
    request: Request,
    ctx: ApiOrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    file: Annotated[UploadFile, File()],
    kind: Annotated[AttachmentKind, Form()],
    title: Annotated[str | None, Form(max_length=TITLE_LENGTH)] = None,
    task_id: Annotated[uuid.UUID | None, Form()] = None,
) -> DocumentOut:
    """Stores a document or photo of a project.

    Photos are turned upright and written again without metadata (HEIC becomes JPEG), documents
    are PDFs or pictures.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param file: The upload, at most ``MAX_UPLOAD_MB``.
    :param kind: ``photo`` or ``document``.
    :param title: Title shown instead of the file name.
    :param task_id: Task of the same project the document belongs to.
    :return: The new document.
    :raises HTTPException: 404 when the project was deleted in the meantime, 422 for a wrong
        file, a task of another project or too many documents, 409 (code ``quota_exceeded``)
        when the storage of the account is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    try:
        content = read_upload(file.file, settings)
        document = add_document(
            db,
            settings,
            project,
            kind,
            content,
            file.filename,
            title=title,
            task_id=task_id,
            user=ctx.user,
        )
    except QuotaExceededError as error:
        # Frees the locks on group and project at once, as the web route does
        db.rollback()
        raise api_error(error) from error
    except AttachmentFileError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    db.commit()
    return document_out(ctx, document)


@router.get("/documents/{document_id}")
def get_document_api(ctx: ApiGroupAccess, document: DocumentByPath) -> DocumentOut:
    """Reads one document.

    :param ctx: Group context of the request.
    :param document: Document from the path.
    :return: The document.
    """
    return document_out(ctx, document)


@router.patch("/documents/{document_id}")
def change_document(
    data: DocumentPatch, ctx: ApiOrganisationWriteAccess, db: DbSession, document: DocumentByPath
) -> DocumentOut:
    """Changes title or task of a document; only the fields sent change.

    :param data: Fields to change.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :return: The changed document.
    :raises HTTPException: 422 for a task of another project.
    """
    sent = data.model_fields_set
    try:
        update_document(
            db,
            document,
            title=(data.title or "") if "title" in sent else None,
            task_id=data.task_id,
            change_task="task_id" in sent,
        )
    except AttachmentFileError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return document_out(ctx, document)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_document(
    request: Request, ctx: ApiOrganisationWriteAccess, db: DbSession, document: DocumentByPath
) -> Response:
    """Removes a document; its files go after the commit.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :return: Empty answer.
    """
    delete_document(db, request.app.state.settings, document)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/documents/{document_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def document_file(request: Request, ctx: ApiGroupAccess, document: DocumentByPath) -> Response:
    """Sends the file of a document, answering ``Range`` with ``206``.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param document: Document from the path.
    :return: The file with its name.
    """
    del ctx  # checked by the dependency
    store = file_store(request.app.state.settings)
    try:
        return store.response(
            request,
            file_key(document),
            document.content_type,
            FILE_HEADERS,
            filename=document.filename,
        )
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


@router.get(
    "/documents/{document_id}/preview",
    response_class=Response,
    responses=file_answer(JPEG, ranges=True),
)
def document_preview(request: Request, ctx: ApiGroupAccess, document: DocumentByPath) -> Response:
    """Sends the JPEG preview of a document.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param document: Document from the path.
    :return: The preview, 404 without one.
    """
    del ctx  # checked by the dependency
    key = preview_key(document)
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    store = file_store(request.app.state.settings)
    try:
        return store.response(request, key, "image/jpeg", FILE_HEADERS, disposition="inline")
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
