# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the documents of meetings and the sending to the committee (#599).

Below ``/api/v1/g/{slug}/committee``: ``GET|POST /meetings/{meeting_id}/documents`` list the
documents, photos and links of a meeting and add one (multipart: ``file`` and ``kind``, or ``url``;
optional ``title`` and ``item_id``), ``GET|DELETE /documents/{committee_document_id}`` read and
remove one, ``GET /documents/{committee_document_id}/file`` and ``/preview`` send the file and its
JPEG preview (both answer ``Range``), ``GET /meetings/{meeting_id}/recipients`` and
``POST /meetings/{meeting_id}/send`` send the agenda or the minutes by email. Reading needs the
read permission of the module (checked by the registry), the rest ``ausschuss.schreiben`` (403
without). A meeting, item or document of another group and a document of a confidential item
without ``ausschuss.vertraulich`` answer 404, a refused file or link 422, closed minutes and a full
storage 409. Sending answers 409 with the code ``mail_not_configured`` while no relay is set up;
confidential items never go by email. The rules live in ``documents.py`` and ``send.py``.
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
from tutti.api.errors import ApiError, refusal
from tutti.api.models import OptionalText, RequestModel, ResponseModel, Shown
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.input_limits import MAX_IDS
from tutti.mail import mail_enabled
from tutti.models import AttachmentKind, CommitteeDocument
from tutti.modules.ausschuss.access import (
    CONFIDENTIAL,
    ApiCommitteeSendAccess,
    ApiCommitteeUploadAccess,
    ApiCommitteeWriteAccess,
    hold_after_upload,
    refuse_assistant,
)
from tutti.modules.ausschuss.api import not_found, refused
from tutti.modules.ausschuss.common import MAX_NAME, CommitteeError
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
from tutti.modules.ausschuss.meetings_api import MeetingByPath
from tutti.modules.ausschuss.send import (
    MailOff,
    SendFailed,
    committee_recipients,
    send_to_committee,
    what_to_send,
)
from tutti.modules.ausschuss.visibility import visible_documents
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])

# Files of a document never change, a new upload is a new document; private because rights can
# be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}


class CommitteeDocumentOut(ResponseModel):
    """A document, photo or link of a meeting or one of its items."""

    id: uuid.UUID
    meeting_id: uuid.UUID
    item_id: uuid.UUID | None = Field(
        description="Agenda item the document belongs to, `null` for the meeting itself"
    )
    kind: AttachmentKind = Field(description="`photo` or `document`; a link is a `document`")
    title: str | None
    filename: str = Field(description="Name offered on download; the title or address of a link")
    url: str | None = Field(description="Address of a link, `null` for a file")
    confidential: bool = Field(
        description="Needs `ausschuss.vertraulich` to be seen; set for the original of a "
        "taken-over minute. A document of a confidential item is confidential without it"
    )
    content_type: str = Field(
        description="Media type of the stored file, `text/uri-list` for a link"
    )
    size_bytes: int = Field(description="`0` for a link")
    sha256: OptionalText = Field(description="Checksum of the stored file, hex; `null` for a link")
    file_path: str | None = Field(description="Path of the file, answers Range; `null` for a link")
    preview_path: str | None = Field(description="Path of a JPEG preview, `null` without one")
    created_at: datetime
    updated_at: datetime


class CommitteeRecipientOut(ResponseModel):
    """A person the agenda or minutes can be sent to."""

    membership_id: uuid.UUID
    name: str = Field(description="Name as the line-up shows it")
    in_committee: bool = Field(
        description="Whether the person belongs to the committee on that day; `false` for "
        "example for auditors, whom the web app offers but does not preselect",
    )


class CommitteeRecipientsOut(ResponseModel):
    """What a sending would do and who can get it."""

    what: str = Field(description="`agenda` before and during the meeting, else `minutes`")
    recipients: list[CommitteeRecipientOut] = Field(
        description="People of the current line-up with an email address who may read the minutes"
    )


class CommitteeSendInput(RequestModel):
    """The people to send the agenda or minutes to."""

    member_ids: Annotated[list[uuid.UUID], Shown(max_items=MAX_IDS)] = Field(
        min_length=1, description="Memberships from `recipients`; each person gets one mail"
    )
    attach_pdf: bool = Field(
        False, description="Attach the PDF without confidential items; off sends a link only"
    )


class CommitteeSendOut(ResponseModel):
    """The result of a sending."""

    what: str = Field(description="`agenda` or `minutes`")
    sent: list[str] = Field(description="Names of the people the mail went to")
    failed: list[str] = Field(description="Names of the people the relay did not take it for")
    attached: bool = Field(description="Whether the PDF was attached")


def document_out(ctx: GroupContext, document: CommitteeDocument) -> CommitteeDocumentOut:
    """Converts a document, with paths below the group of the request.

    :param ctx: Group context of the request.
    :param document: The document.
    :return: The answer.
    """
    base = f"/api/v1/g/{ctx.group.slug}/committee/documents/{document.id}"
    link = is_link(document)
    return CommitteeDocumentOut(
        id=document.id,
        meeting_id=document.meeting_id,
        item_id=document.item_id,
        kind=document.kind,
        title=document.title,
        filename=document.filename,
        url=document.url,
        confidential=document.confidential,
        content_type=document.content_type,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        file_path=None if link else f"{base}/file",
        preview_path=f"{base}/preview" if document.preview_stored_name else None,
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def get_document(
    committee_document_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession
) -> CommitteeDocument:
    """Loads the document of the path from the group.

    :param committee_document_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The document.
    :raises HTTPException: 404 for a document of another group or of a confidential item the
        caller may not see.
    """
    try:
        return document_in_group(
            db, ctx.group, committee_document_id, can_confidential=ctx.can(CONFIDENTIAL)
        )
    except LookupError:
        raise not_found() from None


DocumentByPath = Annotated[CommitteeDocument, Depends(get_document)]


def _mail_off() -> HTTPException:
    """Builds the answer for a sending without a relay.

    :return: 409 with the code ``mail_not_configured``.
    """
    return ApiError(status.HTTP_409_CONFLICT, "mail_not_configured", str(MailOff()))


@router.get("/meetings/{meeting_id}/documents")
def list_documents(
    ctx: ApiGroupAccess, db: DbSession, meeting: MeetingByPath
) -> list[CommitteeDocumentOut]:
    """Lists the documents, photos and links of a meeting and its items.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: The documents by creation; those of confidential items are missing without
        ``ausschuss.vertraulich``.
    """
    return [
        document_out(ctx, document)
        for document in visible_documents(db, meeting, ctx.can(CONFIDENTIAL))
    ]


@router.post("/meetings/{meeting_id}/documents", status_code=status.HTTP_201_CREATED)
def add_document_api(
    request: Request,
    ctx: ApiCommitteeUploadAccess,
    db: DbSession,
    meeting: MeetingByPath,
    file: Annotated[UploadFile | None, File()] = None,
    kind: Annotated[AttachmentKind, Form()] = AttachmentKind.DOCUMENT,
    url: Annotated[str | None, Form(max_length=MAX_URL)] = None,
    title: Annotated[str | None, Form(max_length=MAX_NAME)] = None,
    item_id: Annotated[uuid.UUID | None, Form()] = None,
) -> CommitteeDocumentOut:
    """Stores a document, photo or link at a meeting or one of its items.

    Send either ``file`` or ``url``. Photos are turned upright and written again without
    metadata (HEIC becomes JPEG), documents are PDFs or pictures.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :param file: The upload, at most ``MAX_UPLOAD_MB``.
    :param kind: ``photo`` or ``document`` for a file.
    :param url: Address of a link, ``http`` or ``https``.
    :param title: Title shown instead of the file name or address.
    :param item_id: Agenda item of the meeting the document belongs to.
    :return: The new document.
    :raises HTTPException: 404 for an item of another group or a confidential one the caller may
        not see, 409 for closed minutes or a full storage (code ``quota_exceeded``), 422 for a
        wrong file or link, an item of another meeting, too many documents, or both or neither
        of ``file`` and ``url``.
    """
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    try:
        item = (
            item_in_group(db, ctx.group, item_id, can_confidential=ctx.can(CONFIDENTIAL))
            if item_id is not None
            else None
        )
        if (file is None) == (not url):
            raise CommitteeError(_("Bitte genau eines von Datei und Link angeben."))
        stored = None
        if file is not None:
            content = read_upload(file.file, settings)
            stored = store_file(
                db, settings, ctx.group.id, meeting.id, kind, content, file.filename
            )
        ctx = hold_after_upload(request, db, ctx)
        item = item_again(db, ctx.group, item, can_confidential=ctx.can(CONFIDENTIAL))
        if stored is not None:
            document = attach_file(
                db, settings, meeting, stored, item=item, title=title, user=ctx.user
            )
        else:
            document = add_link(db, meeting, url, item=item, title=title, user=ctx.user)
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except LookupError:
        db.rollback()
        raise not_found() from None
    except AttachmentFileError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except CommitteeError as error:
        db.rollback()
        raise refused(error, {"item": "item_id"}) from error
    db.commit()
    return document_out(ctx, document)


@router.get("/documents/{committee_document_id}")
def get_document_api(ctx: ApiGroupAccess, document: DocumentByPath) -> CommitteeDocumentOut:
    """Reads one document.

    :param ctx: Group context of the request.
    :param document: Document from the path.
    :return: The document.
    """
    return document_out(ctx, document)


@router.delete("/documents/{committee_document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document_api(
    request: Request, ctx: ApiCommitteeWriteAccess, db: DbSession, document: DocumentByPath
) -> Response:
    """Removes a document or link; its files go after the commit.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param document: Document from the path.
    :return: Empty answer.
    :raises HTTPException: 409 for closed minutes.
    """
    try:
        delete_document(db, request.app.state.settings, document)
    except LookupError:
        db.rollback()
        raise not_found() from None
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/documents/{committee_document_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def document_file(request: Request, ctx: ApiGroupAccess, document: DocumentByPath) -> Response:
    """Sends the file of a document, answering ``Range`` with ``206``.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param document: Document from the path.
    :return: The file with its name; a link has none and answers 404.
    """
    del ctx  # checked by the dependency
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
        )
    except FileNotFoundError:
        raise not_found() from None


@router.get(
    "/documents/{committee_document_id}/preview",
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
        raise not_found()
    store = file_store(request.app.state.settings)
    try:
        return store.response(request, key, "image/jpeg", FILE_HEADERS, disposition="inline")
    except FileNotFoundError:
        raise not_found() from None


@router.get("/meetings/{meeting_id}/recipients")
def list_recipients(
    request: Request, ctx: ApiCommitteeWriteAccess, db: DbSession, meeting: MeetingByPath
) -> CommitteeRecipientsOut:
    """Lists who the agenda or minutes of a meeting can be sent to.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: What would be sent and the people of the line-up with an address who may read the
        minutes: for the agenda those in office on the day of the meeting, for minutes today.
    :raises HTTPException: 409 with the code ``mail_not_configured`` while no relay is set up.
    """
    if not mail_enabled(request.app.state.settings):
        raise _mail_off()
    return CommitteeRecipientsOut(
        what=what_to_send(meeting),
        recipients=[
            CommitteeRecipientOut(
                membership_id=person.membership_id,
                name=person.name,
                in_committee=person.in_committee,
            )
            for person in committee_recipients(db, ctx.group, meeting)
        ],
    )


@router.post("/meetings/{meeting_id}/send")
def send_api(
    request: Request,
    data: CommitteeSendInput,
    ctx: ApiCommitteeSendAccess,
    db: DbSession,
    meeting: MeetingByPath,
) -> CommitteeSendOut:
    """Sends the agenda (before and during the meeting) or the minutes by email.

    Confidential items are never part of the mail or of its PDF, whatever the caller holds. The
    history of the meeting records who sent it, when and to whom.

    :param request: Current request.
    :param data: The people and whether to attach the PDF.
    :param ctx: Group context with ``ausschuss.schreiben``.
    :param db: Database session of the request.
    :param meeting: Meeting from the path.
    :return: Who got it and who did not.
    :raises HTTPException: 403 always for a call through the MCP server (an assistant never sends
        mail), 409 with the code ``mail_not_configured`` while no relay is set up, 422 for a
        person who is no recipient or a cancelled meeting, 502 when the relay took none of the
        mails, 429 above the limit ``committee_mail``.
    """
    refuse_assistant(ctx, _("Das Senden an den Ausschuss"))
    enforce(request, "committee_mail", str(ctx.user.id))
    try:
        result = send_to_committee(
            db,
            ctx,
            request.app.state.settings,
            meeting,
            data.member_ids,
            attach_pdf=data.attach_pdf,
        )
    except MailOff:
        db.rollback()
        raise _mail_off() from None
    except SendFailed as error:
        db.rollback()
        raise refusal(status.HTTP_502_BAD_GATEWAY, error) from error
    except CommitteeError as error:
        db.rollback()
        raise refused(error) from error
    db.commit()
    return CommitteeSendOut(
        what=result.what, sent=result.sent, failed=result.failed, attached=result.attached
    )
