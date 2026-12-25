# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON API of the photos and documents of inventory items (#203).

Below ``/api/v1/g/{slug}/inventory/items/{item_id}/attachments``: list, upload, change, remove,
and the file and its preview (both answer ``Range``). The item comes from the path through
``item_for_group`` like every item route, so a shared item works in the group it is shared with.
Photos are for everyone who sees the item, documents only with write access to it (404 otherwise,
like an attachment of another item). Writing needs write access to the item; the link to a
maintenance record is set by the primary group only. The rules live in ``attachments.py``.
"""

import uuid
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
from tutti.api.models import Omittable, RequestModel
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.i18n import N_, _
from tutti.models import AttachmentKind, InventoryAttachment
from tutti.modules.inventar.access import ApiInventoryWriteAccess
from tutti.modules.inventar.attachment_storage import file_key, preview_key
from tutti.modules.inventar.attachments import (
    TITLE_LENGTH,
    add_attachment,
    attachment_of_item,
    delete_attachment,
    set_cover,
    set_maintenance,
    set_purchase_receipt,
    update_attachment,
)
from tutti.modules.inventar.items_api import (
    AttachmentOut,
    ItemByPath,
    attachment_out,
    item_attachments,
    require_write,
)
from tutti.modules.inventar.sharing import VisibleItem
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])

# Files of an attachment never change, a new upload is a new attachment; private because rights
# can be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}
ONLY_PRIMARY = N_("Den Wartungseintrag ordnet nur die Gruppe zu, der der Gegenstand gehört.")


def get_attachment(
    attachment_id: uuid.UUID, ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath
) -> InventoryAttachment:
    """Loads the attachment of the path, of the item of the path, as far as the member may see it.

    :param attachment_id: Id from the path.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path.
    :return: The attachment.
    :raises HTTPException: 404 for an attachment of another item or a hidden document.
    """
    try:
        return attachment_of_item(db, visible, attachment_id, ctx.permissions)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


AttachmentByPath = Annotated[InventoryAttachment, Depends(get_attachment)]


class AttachmentPatch(RequestModel):
    """Changes of an attachment; fields left out stay as they are."""

    title: str | None = Field(None, max_length=TITLE_LENGTH, description="Empty removes it")
    position: Omittable[int] = Field(None, ge=0, le=10_000)
    is_cover: Omittable[bool] = Field(
        None, description="`true` makes this photo the cover; the former cover loses it"
    )
    purchase_receipt: Omittable[bool] = Field(
        None, description="`true` marks this document as invoice of the purchase, `false` unmarks"
    )
    maintenance_id: uuid.UUID | None = Field(
        None, description="Maintenance record of the same item, null removes the link"
    )


def _out(
    db: DbSession, ctx: GroupContext, visible: VisibleItem, attachment_id: uuid.UUID
) -> AttachmentOut:
    """Reads one attachment again after a change, as the member sees it.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param visible: Its item.
    :param attachment_id: The attachment.
    :return: Response model.
    """
    attachment = attachment_of_item(db, visible, attachment_id, ctx.permissions)
    return attachment_out(ctx, visible, attachment)


@router.get("/items/{item_id}/attachments")
def list_attachments(
    ctx: ApiGroupAccess, db: DbSession, visible: ItemByPath
) -> list[AttachmentOut]:
    """Lists the photos of an item, and its documents for members who may change it.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared.
    :return: Photos first, then documents, each by position.
    """
    found = item_attachments(db, ctx, [visible]).get(visible.item.id, [])
    return [attachment_out(ctx, visible, attachment) for attachment in found]


@router.post("/items/{item_id}/attachments", status_code=status.HTTP_201_CREATED)
def upload_attachment(
    request: Request,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    visible: ItemByPath,
    file: Annotated[UploadFile, File()],
    kind: Annotated[AttachmentKind, Form()],
    title: Annotated[str | None, Form(max_length=TITLE_LENGTH)] = None,
    purchase_receipt: Annotated[bool, Form()] = False,
) -> AttachmentOut:
    """Stores a photo or document of an item.

    Photos are turned upright and written again without metadata (HEIC becomes JPEG), documents
    are PDFs or pictures.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared with level write.
    :param file: The upload, at most ``MAX_UPLOAD_MB``.
    :param kind: ``photo`` or ``document``.
    :param title: Title shown instead of the file name.
    :param purchase_receipt: Mark the document as invoice of the purchase.
    :return: The new attachment.
    :raises HTTPException: 403 without write access to the item, 404 when the item was deleted
        in the meantime, 422 for a wrong file or too many attachments, 409 (code
        ``quota_exceeded``) when the storage of the account is full.
    """
    require_write(ctx, visible)
    enforce(request, "upload", str(ctx.user.id))
    settings = request.app.state.settings
    try:
        content = read_upload(file.file, settings)
        attachment = add_attachment(
            db,
            settings,
            visible.item,
            kind,
            content,
            file.filename,
            title=title,
            user=ctx.user,
            purchase_receipt=purchase_receipt,
        )
    except QuotaExceededError as error:
        raise api_error(error) from error
    except AttachmentFileError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    db.commit()
    return _out(db, ctx, visible, attachment.id)


@router.patch("/items/{item_id}/attachments/{attachment_id}")
def change_attachment(
    data: AttachmentPatch,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    visible: ItemByPath,
    attachment: AttachmentByPath,
) -> AttachmentOut:
    """Changes title, order, cover, purchase receipt or maintenance record of an attachment.

    :param data: The fields to change.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Attachment from the path.
    :return: The changed attachment.
    :raises HTTPException: 403 without write access or for a maintenance record of a shared
        item, 404 for a record of another item or when the item or the attachment was deleted in
        the meantime, 422 for a cover that is no photo or a receipt
        that is no document.
    """
    require_write(ctx, visible)
    sent = data.model_fields_set
    if "maintenance_id" in sent and visible.shared:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY))
    try:
        update_attachment(
            db,
            attachment,
            title=(data.title or "") if "title" in sent else None,
            position=data.position,
        )
        if data.is_cover:
            set_cover(db, attachment)
        if data.purchase_receipt is not None:
            set_purchase_receipt(db, attachment, data.purchase_receipt)
        if "maintenance_id" in sent:
            set_maintenance(db, attachment, data.maintenance_id)
    except AttachmentFileError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    db.commit()
    return _out(db, ctx, visible, attachment.id)


@router.delete(
    "/items/{item_id}/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT
)
def remove_attachment(
    request: Request,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    visible: ItemByPath,
    attachment: AttachmentByPath,
) -> Response:
    """Removes an attachment; a removed cover hands over to the next photo.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Attachment from the path.
    :return: Empty answer.
    :raises HTTPException: 403 without write access to the item, 404 when the item or the
        attachment was deleted in the meantime.
    """
    require_write(ctx, visible)
    try:
        delete_attachment(db, request.app.state.settings, attachment)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/items/{item_id}/attachments/{attachment_id}/file",
    response_class=Response,
    responses=file_answer(UPLOADED, ranges=True),
)
def attachment_file(
    request: Request, ctx: ApiGroupAccess, visible: ItemByPath, attachment: AttachmentByPath
) -> Response:
    """Sends the file of an attachment, answering ``Range`` with ``206``.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param visible: Item from the path.
    :param attachment: Attachment from the path, a document only with write access.
    :return: The file with its name.
    """
    del ctx, visible  # checked by the dependencies
    store = file_store(request.app.state.settings)
    try:
        return store.response(
            request,
            file_key(attachment),
            attachment.content_type,
            FILE_HEADERS,
            filename=attachment.filename,
        )
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


@router.get(
    "/items/{item_id}/attachments/{attachment_id}/preview",
    response_class=Response,
    responses=file_answer(JPEG, ranges=True),
)
def attachment_preview(
    request: Request, ctx: ApiGroupAccess, visible: ItemByPath, attachment: AttachmentByPath
) -> Response:
    """Sends the JPEG preview of an attachment.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param visible: Item from the path.
    :param attachment: Attachment from the path, a document only with write access.
    :return: The preview, 404 when there is none.
    """
    del ctx, visible  # checked by the dependencies
    key = preview_key(attachment)
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    store = file_store(request.app.state.settings)
    try:
        return store.response(request, key, "image/jpeg", FILE_HEADERS, disposition="inline")
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
