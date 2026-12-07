# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages for the photos and documents of inventory items (#203).

Below ``/g/{slug}/inventory/{type_path}/{item_id}/attachments``. Uploading, changing and
removing are forms on the item page (``inventory/detail.html``, section "Fotos und Dokumente")
that lead back to it; the file and its preview are sent with ``Range``. Item and attachment
come from the path through ``item_for_group`` and ``attachment_of_item``, so a shared item works
in the group it is shared with, a document stays hidden without write access (404). The rules
live in ``attachments.py``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _
from tutti.models import AttachmentKind, InventoryAttachment
from tutti.modules.inventar.access import InventoryWriteAccess
from tutti.modules.inventar.attachment_files import AttachmentFileError
from tutti.modules.inventar.attachment_storage import file_key, preview_key
from tutti.modules.inventar.attachments import (
    KIND_LABELS,
    TITLE_LENGTH,
    add_attachment,
    attachment_of_item,
    delete_attachment,
    read_upload,
    set_cover,
    set_maintenance,
    set_purchase_receipt,
    update_attachment,
)
from tutti.modules.inventar.item_routes import (
    AreaByPath,
    ItemByPath,
    item_path,
    render_detail,
    require_write,
)
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])

# Files of an attachment never change, a new upload is a new attachment; private because rights
# can be taken away
FILE_HEADERS = {"Cache-Control": "private, max-age=86400"}
# Files chosen at once in the upload form
MAX_FILES_AT_ONCE = 20
ONLY_PRIMARY = N_("Den Wartungseintrag ordnet nur die Gruppe zu, der der Gegenstand gehört.")


def get_attachment(
    attachment_id: uuid.UUID, ctx: GroupAccess, db: DbSession, visible: ItemByPath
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
        raise not_found() from None


AttachmentByPath = Annotated[InventoryAttachment, Depends(get_attachment)]


def _back(ctx: GroupAccess, area: AreaByPath, visible: ItemByPath) -> Response:
    """Leads back to the attachment section of the item page.

    :param ctx: Group context of the request.
    :param area: Area from the path.
    :param visible: Item from the path.
    :return: Redirect.
    """
    return redirect_to(f"{item_path(ctx, area, visible.item.id)}#anhaenge")


@router.post("/{type_path}/{item_id}/attachments", response_model=None)
def upload_attachments(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    files: Annotated[list[UploadFile], File()],
    kind: Annotated[AttachmentKind, Form()],
    title: Annotated[str, Form(max_length=TITLE_LENGTH)] = "",
    purchase_receipt: Annotated[bool, Form()] = False,
) -> Response | HTMLResponse:
    """Stores one or more photos or documents of an item, all or none.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared with level write.
    :param files: The uploads, each at most ``MAX_UPLOAD_MB``.
    :param kind: Photo or document.
    :param title: Title for a single file.
    :param purchase_receipt: Mark a single document as invoice of the purchase.
    :return: Redirect to the item page, or the page with the message at the upload (422).
    :raises HTTPException: 403 without write access to the item, 404 when the item was deleted
        in the meantime, 409 when the storage of the account is full.
    """
    require_write(ctx, visible)
    enforce(request, "upload", str(ctx.user.id))
    files = [upload for upload in files if upload.filename]
    error: str | None = None
    if not files:
        error = _("Bitte eine Datei auswählen.")
    elif len(files) > MAX_FILES_AT_ONCE:
        error = _("Bitte höchstens {limit} Dateien auf einmal hochladen.").format(
            limit=MAX_FILES_AT_ONCE
        )
    if error is None:
        settings = request.app.state.settings
        single = len(files) == 1
        try:
            for upload in files:
                add_attachment(
                    db,
                    settings,
                    visible.item,
                    kind,
                    read_upload(upload.file, settings),
                    upload.filename,
                    title=title if single else None,
                    user=ctx.user,
                    purchase_receipt=purchase_receipt and single,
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
    if error is not None:
        db.rollback()
        return render_detail(request, ctx, db, area, visible, attachment_error=error)
    db.commit()
    label = KIND_LABELS[kind]
    flash(
        request,
        _("{label} gespeichert.").format(label=label)
        if len(files) == 1
        else _("{count} Dateien gespeichert.").format(count=len(files)),
    )
    return _back(ctx, area, visible)


@router.post("/{type_path}/{item_id}/attachments/{attachment_id}", response_model=None)
def change_attachment(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    attachment: AttachmentByPath,
    title: Annotated[str, Form(max_length=TITLE_LENGTH)] = "",
    maintenance_id: Annotated[str, Form(max_length=36)] = "",
) -> Response:
    """Changes the title of an attachment and, in the primary group, its maintenance record.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Attachment from the path.
    :param title: New title, empty removes it.
    :param maintenance_id: Record of the item, empty for none; ignored for a shared item.
    :return: Redirect to the item page.
    :raises HTTPException: 403 without write access or for a record sent for a shared item,
        404 for a record of another item.
    """
    require_write(ctx, visible)
    if visible.shared and maintenance_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(ONLY_PRIMARY))
    try:
        update_attachment(db, attachment, title=title)
        if not visible.shared:
            record = uuid.UUID(maintenance_id) if maintenance_id else None
            set_maintenance(db, attachment, record)
    except (ValueError, LookupError):
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Anhang gespeichert."))
    return _back(ctx, area, visible)


@router.post("/{type_path}/{item_id}/attachments/{attachment_id}/cover", response_model=None)
def make_cover(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    attachment: AttachmentByPath,
) -> Response:
    """Makes a photo the cover of its item.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Photo from the path.
    :return: Redirect to the item page.
    :raises HTTPException: 403 without write access, 404 when the item or the photo was deleted
        in the meantime, 422 for a document.
    """
    require_write(ctx, visible)
    try:
        set_cover(db, attachment)
    except AttachmentFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except LookupError:
        raise not_found() from None
    db.commit()
    flash(request, _("Titelbild geändert."))
    return _back(ctx, area, visible)


@router.post("/{type_path}/{item_id}/attachments/{attachment_id}/receipt", response_model=None)
def mark_receipt(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    attachment: AttachmentByPath,
    value: Annotated[bool, Form()] = True,
) -> Response:
    """Marks a document as invoice of the purchase, or takes the mark away.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Document from the path.
    :param value: ``True`` to mark, ``False`` to unmark.
    :return: Redirect to the item page.
    :raises HTTPException: 403 without write access, 404 when the item or the document was
        deleted in the meantime, 422 for a photo.
    """
    require_write(ctx, visible)
    try:
        set_purchase_receipt(db, attachment, value)
    except AttachmentFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except LookupError:
        raise not_found() from None
    db.commit()
    flash(request, _("Als Rechnung des Kaufs markiert.") if value else _("Markierung entfernt."))
    return _back(ctx, area, visible)


@router.post("/{type_path}/{item_id}/attachments/{attachment_id}/delete", response_model=None)
def remove_attachment(
    request: Request,
    ctx: InventoryWriteAccess,
    db: DbSession,
    area: AreaByPath,
    visible: ItemByPath,
    attachment: AttachmentByPath,
) -> Response:
    """Removes an attachment; a removed cover hands over to the next photo.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param area: Area from the path.
    :param visible: Item from the path, own or shared with level write.
    :param attachment: Attachment from the path.
    :return: Redirect to the item page.
    :raises HTTPException: 403 without write access to the item, 404 when the item or the
        attachment was deleted in the meantime.
    """
    require_write(ctx, visible)
    label = KIND_LABELS[attachment.kind]
    try:
        delete_attachment(db, request.app.state.settings, attachment)
    except LookupError:
        raise not_found() from None
    db.commit()
    flash(request, _("{label} gelöscht.").format(label=label))
    return _back(ctx, area, visible)


@router.get("/{type_path}/{item_id}/attachments/{attachment_id}/file", response_model=None)
def attachment_file(
    request: Request,
    area: AreaByPath,
    visible: ItemByPath,
    attachment: AttachmentByPath,
    download: bool = False,
) -> Response:
    """Sends the file of an attachment, answering ``Range`` with ``206``.

    :param request: Current request.
    :param area: Area from the path (checked by the item dependency).
    :param visible: Item from the path.
    :param attachment: Attachment from the path, a document only with write access.
    :param download: Save instead of showing in the browser.
    :return: The file.
    """
    del area, visible  # checked by the dependencies
    store = file_store(request.app.state.settings)
    try:
        return store.response(
            request,
            file_key(attachment),
            attachment.content_type,
            FILE_HEADERS,
            filename=attachment.filename,
            disposition="attachment" if download else "inline",
        )
    except FileNotFoundError:
        raise not_found() from None


@router.get("/{type_path}/{item_id}/attachments/{attachment_id}/preview", response_model=None)
def attachment_preview(
    request: Request, area: AreaByPath, visible: ItemByPath, attachment: AttachmentByPath
) -> Response:
    """Sends the JPEG preview of an attachment, for lists and the item page.

    :param request: Current request.
    :param area: Area from the path (checked by the item dependency).
    :param visible: Item from the path.
    :param attachment: Attachment from the path, a document only with write access.
    :return: The preview.
    """
    del area, visible  # checked by the dependencies
    key = preview_key(attachment)
    if key is None:
        raise not_found()
    store = file_store(request.app.state.settings)
    try:
        return store.response(request, key, "image/jpeg", FILE_HEADERS, disposition="inline")
    except FileNotFoundError:
        raise not_found() from None
