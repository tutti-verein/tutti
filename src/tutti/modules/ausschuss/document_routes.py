# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web routes for the documents and the sending of a meeting (#599), below ``/g/{slug}/committee``.

Adding (files and links, several files at once, all or none), removing, sending the file and its
preview, and the form "An Ausschuss senden". Reading needs the read permission of the module (the
registry), adding, removing and sending ``ausschuss.schreiben``. A meeting, item or document of
another group, and every document of a confidential item without ``ausschuss.vertraulich``, answer
404. Closed minutes (``signing``, ``final``) refuse changes with a toast. The forms are the dialogs
of the pages of the meeting (#760); the rules live in ``documents.py`` and ``send.py``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import AttachmentKind, CommitteeDocument, CommitteeMeeting
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    CommitteeSendAccess,
    CommitteeUploadAccess,
    CommitteeWriteAccess,
    hold_after_upload,
)
from tutti.modules.ausschuss.appointment_routes import back_to
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.documents import (
    MAX_URL,
    add_link,
    attach_file,
    delete_document,
    file_key,
    is_link,
    item_again,
    preview_key,
    store_file,
)
from tutti.modules.ausschuss.loading import document_in_group, item_in_group
from tutti.modules.ausschuss.meeting_routes import MeetingByPath, meeting_path
from tutti.modules.ausschuss.send import MailOff, send_to_committee
from tutti.modules.ausschuss.setup_forms import parse_uuid, refuse
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Files of a document never change, a new upload is a new document; private because rights can
# be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}
# Files chosen at once in the dialog
MAX_FILES_AT_ONCE = 20


class SendForm(BaseModel):
    """Fields of the dialog "An Ausschuss senden"."""

    members: list[str] = []
    attach_pdf: str = ""
    return_to: str = ""


def get_document(
    committee_document_id: uuid.UUID, ctx: GroupAccess, db: DbSession
) -> CommitteeDocument:
    """Loads the document of the path from the group.

    :param committee_document_id: Id from the path.
    :param ctx: Group context; the registry has checked module and read permission.
    :param db: Database session of the request.
    :return: The document.
    :raises HTTPException: 404 for a document of another group or of a confidential item the
        reader may not see.
    """
    try:
        return document_in_group(
            db, ctx.group, committee_document_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None


DocumentByPath = Annotated[CommitteeDocument, Depends(get_document)]


def _documents_path(ctx: GroupContext, meeting: CommitteeMeeting, return_to: str) -> str:
    """Chooses the page the form returns to.

    :param ctx: Group context.
    :param meeting: The meeting.
    :param return_to: Path sent by the form.
    :return: The sent path when it is local and below the committee, else the section
        "Dokumente" of the meeting page.
    """
    return back_to(ctx, return_to, meeting_path(ctx, meeting, "#dokumente"))


@router.post("/meetings/{meeting_id}/documents", response_model=None)
def add_documents_route(
    request: Request,
    ctx: CommitteeUploadAccess,
    db: DbSession,
    meeting: MeetingByPath,
    files: Annotated[list[UploadFile] | None, File()] = None,
    kind: Annotated[AttachmentKind, Form()] = AttachmentKind.DOCUMENT,
    url: Annotated[str, Form(max_length=MAX_URL)] = "",
    title: Annotated[str, Form(max_length=200)] = "",
    item: Annotated[str, Form(max_length=40)] = "",
    return_to: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    """Stores files or a link at a meeting or one of its items, all or none.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param files: The uploads, each at most ``MAX_UPLOAD_MB``.
    :param kind: Photo or document for the uploads.
    :param url: Address of a link; files and a link are not mixed.
    :param title: Title for a single file or the link.
    :param item: Item of the meeting, empty for the meeting itself.
    :param return_to: Page to return to.
    :return: Redirect back; a refused entry comes as a toast.
    :raises HTTPException: 404 for an item of another group or meeting or a confidential one the
        caller may not see, 409 when the storage of the account is full.
    """
    enforce(request, "upload", str(ctx.user.id))
    back = _documents_path(ctx, meeting, return_to)
    uploads = [upload for upload in files or [] if upload.filename]
    settings = request.app.state.settings
    try:
        item_id = parse_uuid(item, "item", _("Bitte einen Punkt der Liste wählen."))
        target = None
        if item_id is not None:
            target = item_in_group(db, ctx.group, item_id, can_confidential=ctx.can(CONFIDENTIAL))
        if uploads and url.strip():
            raise CommitteeError(_("Bitte entweder Dateien oder einen Link angeben."))
        if not uploads and not url.strip():
            raise CommitteeError(_("Bitte eine Datei auswählen oder einen Link eingeben."))
        if len(uploads) > MAX_FILES_AT_ONCE:
            raise CommitteeError(
                _("Bitte höchstens {limit} Dateien auf einmal hochladen.").format(
                    limit=MAX_FILES_AT_ONCE
                )
            )
        stored = []
        for upload in uploads:
            try:
                content = read_upload(upload.file, settings)
            except AttachmentFileError as refused:
                # Names the field of the upload, unlike a file of the wrong kind below
                raise CommitteeError(str(refused), refused.field) from refused
            try:
                stored.append(
                    store_file(
                        db, settings, ctx.group.id, meeting.id, kind, content, upload.filename
                    )
                )
            except AttachmentFileError as refused:
                prefix = f"{upload.filename}: " if len(uploads) > 1 else ""
                raise CommitteeError(f"{prefix}{refused}") from refused
        ctx = hold_after_upload(request, db, ctx)
        target = item_again(db, ctx.group, target, can_confidential=ctx.can(CONFIDENTIAL))
        if url.strip():
            add_link(db, meeting, url, item=target, title=title, user=ctx.user)
        for file in stored:
            attach_file(
                db,
                settings,
                meeting,
                file,
                item=target,
                title=title if len(stored) == 1 else None,
                user=ctx.user,
            )
    except QuotaExceededError as quota:
        db.rollback()
        raise web_error(quota) from quota
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, back)
    db.commit()
    flash(
        request,
        ngettext(
            "{num} Dokument gespeichert.", "{num} Dokumente gespeichert.", max(len(uploads), 1)
        ).format(num=max(len(uploads), 1)),
    )
    return redirect_to(back)


@router.post("/documents/{committee_document_id}/delete", response_model=None)
def delete_document_route(
    request: Request,
    ctx: CommitteeWriteAccess,
    db: DbSession,
    document: DocumentByPath,
    return_to: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    """Removes a document or link; its files go after the commit.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :param return_to: Page to return to.
    :return: Redirect back; closed minutes come as a toast.
    """
    meeting = db.get(CommitteeMeeting, document.meeting_id)
    back = _documents_path(ctx, meeting, return_to)
    try:
        delete_document(db, request.app.state.settings, document)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, back)
    db.commit()
    flash(request, _("Dokument gelöscht."))
    return redirect_to(back)


@router.get("/documents/{committee_document_id}/file", response_model=None)
def document_file(request: Request, document: DocumentByPath, download: bool = False) -> Response:
    """Sends the file of a document, answering ``Range`` with ``206``.

    :param request: Current request.
    :param document: Document from the path; the registry checked the read permission.
    :param download: Save instead of showing in the browser.
    :return: The file; a link has none and answers 404.
    """
    if is_link(document):
        raise not_found()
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


@router.get("/documents/{committee_document_id}/preview", response_model=None)
def document_preview(request: Request, document: DocumentByPath) -> Response:
    """Sends the JPEG preview of a document.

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


@router.post("/meetings/{meeting_id}/send", response_model=None)
def send_route(
    request: Request,
    ctx: CommitteeSendAccess,
    db: DbSession,
    meeting: MeetingByPath,
    form: Annotated[SendForm, Form()],
) -> Response:
    """Sends the agenda or the minutes, without confidential items, to the chosen people.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param form: The chosen people and whether to attach the PDF.
    :return: Redirect back; the result or a refusal comes as a toast. Without a relay the answer
        is 404, as the button is missing then.
    :raises HTTPException: 404 when email is not set up, 429 above the limit ``committee_mail``.
    """
    enforce(request, "committee_mail", str(ctx.user.id))
    back = _documents_path(ctx, meeting, form.return_to)
    try:
        ids = [
            parse_uuid(value, "members", _("Bitte Personen der Liste wählen."))
            for value in form.members
            if value.strip()
        ]
        result = send_to_committee(
            db,
            ctx,
            request.app.state.settings,
            meeting,
            [each for each in ids if each is not None],
            attach_pdf=form.attach_pdf == "1",
        )
    except CommitteeError as error:
        db.rollback()
        if isinstance(error, MailOff):
            raise HTTPException(status.HTTP_404_NOT_FOUND) from None
        return refuse(request, error, back, {"member_ids": "members"})
    db.commit()
    flash(
        request,
        ngettext(
            "An {num} Person gesendet.", "An {num} Personen gesendet.", len(result.sent)
        ).format(num=len(result.sent)),
    )
    if result.failed:
        flash(
            request,
            _("Nicht erreicht: {names}").format(names=", ".join(result.failed)),
            "warning",
        )
    return redirect_to(back)
