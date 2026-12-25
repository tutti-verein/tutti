# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages for the documents and photos of a project in the organisation module (#449).

The project page shows them with their previews and holds the upload form (section "Dokumente
und Fotos", ``routes.show_project``). Here are uploading (several files at once, all or none),
changing title and task, removing, and sending file and preview with ``Range``. Reading needs the
read permission of the module (checked by the registry), the rest ``organisation.schreiben``. A
project or document of another group answers 404. The rules live in ``documents.py``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from tutti.access import GroupAccess, GroupContext
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.models import AttachmentKind, PlanningAttachment
from tutti.modules.organisation.access import OrganisationWriteAccess
from tutti.modules.organisation.documents import (
    KIND_LABELS,
    TITLE_LENGTH,
    add_document,
    delete_document,
    document_in_group,
    file_key,
    preview_key,
    update_document,
)
from tutti.modules.organisation.routes import ProjectByPath
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Files of a document never change, a new upload is a new document; private because rights can
# be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}
# Files chosen at once in the upload form
MAX_FILES_AT_ONCE = 20


def get_document(document_id: uuid.UUID, ctx: GroupAccess, db: DbSession) -> PlanningAttachment:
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
        raise not_found() from None


DocumentByPath = Annotated[PlanningAttachment, Depends(get_document)]


def documents_anchor(ctx: GroupContext, project_id: uuid.UUID) -> str:
    """Builds the path of the document section of a project page.

    :param ctx: Group context.
    :param project_id: Id of the project.
    :return: ``/g/<slug>/organisation/projects/<id>#dokumente``.
    """
    return f"/g/{ctx.group.slug}/organisation/projects/{project_id}#dokumente"


def _task_id(value: str) -> uuid.UUID | None:
    """Reads the task chosen in a form.

    :param value: Id as text, empty for none.
    :return: The id, ``None`` for none.
    :raises AttachmentFileError: for a text that is no id.
    """
    if not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        raise AttachmentFileError(_("Bitte eine Aufgabe der Liste wählen."), "task_id") from None


@router.post("/projects/{project_id}/documents", response_model=None)
def upload_documents(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    project: ProjectByPath,
    files: Annotated[list[UploadFile], File()],
    kind: Annotated[AttachmentKind, Form()],
    title: Annotated[str, Form(max_length=TITLE_LENGTH)] = "",
    task_id: Annotated[str, Form(max_length=40)] = "",
) -> Response:
    """Stores one or more documents or photos of a project, all or none.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param project: Project from the path.
    :param files: The uploads, each at most ``MAX_UPLOAD_MB``.
    :param kind: Photo or document.
    :param title: Title for a single file.
    :param task_id: Task of the project the files belong to, empty for none.
    :return: Redirect to the documents of the project; a refused file comes as a message.
    :raises HTTPException: 404 when the project was deleted in the meantime, 409 when the
        storage of the account is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    back = documents_anchor(ctx, project.id)
    files = [upload for upload in files if upload.filename]
    error: str | None = None
    field: str | None = "files"
    if not files:
        error = _("Bitte eine Datei auswählen.")
    elif len(files) > MAX_FILES_AT_ONCE:
        error = _("Bitte höchstens {limit} Dateien auf einmal hochladen.").format(
            limit=MAX_FILES_AT_ONCE
        )
    if error is None:
        settings = request.app.state.settings
        single = len(files) == 1
        upload = files[0]
        try:
            task = _task_id(task_id)
            for upload in files:
                add_document(
                    db,
                    settings,
                    project,
                    kind,
                    read_upload(upload.file, settings),
                    upload.filename,
                    title=title if single else None,
                    task_id=task,
                    user=ctx.user,
                )
        except QuotaExceededError as quota:
            db.rollback()
            raise web_error(quota) from quota
        except LookupError:
            db.rollback()
            raise not_found() from None
        except AttachmentFileError as refused:
            name = f"{upload.filename}: " if not single else ""
            error = f"{name}{refused}"
            field = "files" if refused.field == "file" else refused.field
    if error is not None:
        db.rollback()
        flash(request, error, "danger", field=field)
        return redirect_to(back)
    db.commit()
    flash(
        request,
        _("{kind} gespeichert.").format(kind=KIND_LABELS[kind])
        if len(files) == 1
        else _("{count} Dateien gespeichert.").format(count=len(files)),
    )
    return redirect_to(back)


@router.post("/documents/{document_id}", response_model=None)
def change_document(
    request: Request,
    ctx: OrganisationWriteAccess,
    db: DbSession,
    document: DocumentByPath,
    title: Annotated[str, Form(max_length=TITLE_LENGTH)] = "",
    task_id: Annotated[str, Form(max_length=40)] = "",
) -> Response:
    """Changes title and task of a document.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :param title: New title, empty removes it.
    :param task_id: Task of the project, empty for none.
    :return: Redirect to the documents of the project; an error comes as a message.
    """
    back = documents_anchor(ctx, document.project_id)
    try:
        update_document(db, document, title=title, task_id=_task_id(task_id), change_task=True)
    except AttachmentFileError as error:
        db.rollback()
        flash(request, str(error), "danger", field=error.field)
        return redirect_to(back)
    db.commit()
    flash(request, _("{kind} gespeichert.").format(kind=KIND_LABELS[document.kind]))
    return redirect_to(back)


@router.post("/documents/{document_id}/delete", response_model=None)
def remove_document(
    request: Request, ctx: OrganisationWriteAccess, db: DbSession, document: DocumentByPath
) -> Response:
    """Removes a document; its files go after the commit. The page asks before.

    :param request: Current request.
    :param ctx: Group context with ``organisation.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :return: Redirect to the documents of the project.
    """
    back = documents_anchor(ctx, document.project_id)
    label = KIND_LABELS[document.kind]
    delete_document(db, request.app.state.settings, document)
    db.commit()
    flash(request, _("{kind} gelöscht.").format(kind=label))
    return redirect_to(back)


@router.get("/documents/{document_id}/file", response_model=None)
def document_file(request: Request, document: DocumentByPath, download: bool = False) -> Response:
    """Sends the file of a document, answering ``Range`` with ``206``.

    :param request: Current request.
    :param document: Document from the path; the registry checked the read permission.
    :param download: Save instead of showing in the browser.
    :return: The file.
    """
    store = file_store(request.app.state.settings)
    try:
        return store.response(
            request,
            file_key(document),
            document.content_type,
            FILE_HEADERS,
            filename=document.filename,
            disposition="attachment" if download else "inline",
        )
    except FileNotFoundError:
        raise not_found() from None


@router.get("/documents/{document_id}/preview", response_model=None)
def document_preview(request: Request, document: DocumentByPath) -> Response:
    """Sends the JPEG preview of a document, for the project page.

    :param request: Current request.
    :param document: Document from the path; the registry checked the read permission.
    :return: The preview, 404 without one.
    """
    key = preview_key(document)
    if key is None:
        raise not_found()
    store = file_store(request.app.state.settings)
    try:
        return store.response(request, key, "image/jpeg", FILE_HEADERS, disposition="inline")
    except FileNotFoundError:
        raise not_found() from None
