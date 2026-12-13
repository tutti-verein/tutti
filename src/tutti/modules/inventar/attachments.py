# SPDX-License-Identifier: AGPL-3.0-or-later
"""Photos and documents of inventory items: store, list, change and remove them (#203).

Every write goes through these functions, the web pages (``attachment_routes.py``) and the API
(``attachments_api.py``) only check rights and call them. Rules:

- Photos are seen by everyone who sees the item, also through a grant. Documents (manuals,
  invoices, inspection reports) only by those who may change the item, like purchase data
  (``may_see_documents``). Uploading, changing and removing need write access to the item.
- At most one photo is the cover (the first photo becomes it by itself, the next one takes over
  when it is removed), at most one document is the invoice of the purchase. A photo linked to a
  member's damage report (#425) is never the cover: it shows the damage, not the item. A link to a
  maintenance record is set by the primary group only, its record must belong to the item.
- Files lie under the primary group (``storage.attachment_key``). New files are written before
  the commit and removed again on a rollback, the files of removed rows go only after the commit
  (``tutti.file_cleanup``). Moving an item copies them below the new group (``move_files``).
- Rows change through the session only: mapper events book the storage quota
  (``quotas/events.py``) and give the item a new change number for the offline sync
  (``events.py``).
"""

import uuid
from collections.abc import Collection
from typing import BinaryIO

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import _, _l
from tutti.models import (
    AttachmentKind,
    Group,
    InventoryAttachment,
    InventoryItem,
    InventoryMaintenance,
    QuotaMetric,
    User,
)
from tutti.modules.inventar.access import WRITE
from tutti.modules.inventar.attachment_files import AttachmentFileError, prepare_file
from tutti.modules.inventar.attachment_storage import file_key, preview_key
from tutti.modules.inventar.sharing import VisibleItem, allowed_permissions
from tutti.purchase import clean_filename
from tutti.quotas.usage import ensure_room

# Attachments per item; a type plate, a few views and the papers fit easily
MAX_ATTACHMENTS = 50
TITLE_LENGTH = 200
CHUNK_BYTES = 1024 * 1024
KIND_LABELS = {AttachmentKind.PHOTO: _l("Foto"), AttachmentKind.DOCUMENT: _l("Dokument")}


class AttachmentError(AttachmentFileError):
    """An attachment that cannot be stored or changed, with a German message."""


def may_see_documents(visible: VisibleItem, permissions: frozenset[str]) -> bool:
    """Tells whether a member sees the documents of an item: only with write access to it.

    :param visible: The item as the group sees it.
    :param permissions: Permissions of the member in their group.
    :return: ``True`` with ``inventar.schreiben`` through the level of the grant.
    """
    return WRITE in allowed_permissions(visible, permissions)


def read_upload(upload: BinaryIO, settings: Settings) -> bytes:
    """Reads an upload into memory up to ``MAX_UPLOAD_MB``.

    Pictures are decoded in memory anyway; the limit keeps one upload from taking more.

    :param upload: Readable binary stream.
    :param settings: Settings with the limit.
    :return: The bytes.
    :raises AttachmentError: When the file is larger than the limit.
    """
    limit = settings.max_upload_mb * 1024 * 1024
    chunks: list[bytes] = []
    size = 0
    while chunk := upload.read(CHUNK_BYTES):
        size += len(chunk)
        if size > limit:
            raise AttachmentError(
                _("Die Datei ist zu groß (höchstens {size} MB).").format(
                    size=settings.max_upload_mb
                )
            )
        chunks.append(chunk)
    return b"".join(chunks)


def clean_title(title: str | None) -> str | None:
    """Trims a title, empty becomes ``None``.

    :param title: Title as typed.
    :return: The title or ``None``.
    :raises AttachmentError: When it is longer than ``TITLE_LENGTH``.
    """
    title = (title or "").strip()
    if len(title) > TITLE_LENGTH:
        raise AttachmentError(
            _("Der Titel darf höchstens {limit} Zeichen haben.").format(limit=TITLE_LENGTH)
        )
    return title or None


def attachments_of(
    db: Session, item_ids: Collection[uuid.UUID], *, documents: bool | Collection[uuid.UUID]
) -> dict[uuid.UUID, list[InventoryAttachment]]:
    """Lists the attachments of items in their order, photos first.

    :param db: Database session.
    :param item_ids: Items, already loaded through ``visible_items`` or ``item_for_group``.
    :param documents: ``True`` with documents for all items, ``False`` for none, or the items
        whose documents may be shown (``may_see_documents``).
    :return: Attachments per item; items without any are missing.
    """
    if not item_ids:
        return {}
    rows = db.scalars(
        select(InventoryAttachment)
        .where(InventoryAttachment.item_id.in_(list(item_ids)))
        .order_by(
            InventoryAttachment.item_id,
            InventoryAttachment.kind.desc(),
            InventoryAttachment.position,
            InventoryAttachment.created_at,
            InventoryAttachment.id,
        )
    )
    result: dict[uuid.UUID, list[InventoryAttachment]] = {}
    for row in rows:
        if row.kind is AttachmentKind.DOCUMENT and (
            documents is False or (documents is not True and row.item_id not in documents)
        ):
            continue
        result.setdefault(row.item_id, []).append(row)
    return result


def covers_of(db: Session, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, InventoryAttachment]:
    """Finds the cover photos of items, for the thumbnails of a list.

    :param db: Database session.
    :param item_ids: Items, already loaded through ``visible_items`` or ``search_items``.
    :return: Cover per item; items without one are missing.
    """
    if not item_ids:
        return {}
    rows = db.scalars(
        select(InventoryAttachment).where(
            InventoryAttachment.item_id.in_(list(item_ids)), InventoryAttachment.is_cover
        )
    )
    return {row.item_id: row for row in rows}


def receipts_of(
    db: Session, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, InventoryAttachment]:
    """Finds the documents marked as invoice of the purchase.

    :param db: Database session.
    :param item_ids: Items whose purchase data the member may see.
    :return: Receipt per item; items without one are missing.
    """
    if not item_ids:
        return {}
    rows = db.scalars(
        select(InventoryAttachment).where(
            InventoryAttachment.item_id.in_(list(item_ids)), InventoryAttachment.purchase_receipt
        )
    )
    return {row.item_id: row for row in rows}


def attachment_of_item(
    db: Session, visible: VisibleItem, attachment_id: uuid.UUID, permissions: frozenset[str]
) -> InventoryAttachment:
    """Loads an attachment of an item the group sees, as far as the member may see it.

    :param db: Database session.
    :param visible: The item from the path, loaded through ``item_for_group``.
    :param attachment_id: Id from the path.
    :param permissions: Permissions of the member in their group.
    :return: The attachment.
    :raises LookupError: For an attachment of another item, or a document the member may not see.
    """
    attachment = db.scalar(
        select(InventoryAttachment).where(
            InventoryAttachment.id == attachment_id,
            InventoryAttachment.item_id == visible.item.id,
        )
    )
    if attachment is None or (
        attachment.kind is AttachmentKind.DOCUMENT and not may_see_documents(visible, permissions)
    ):
        raise LookupError(attachment_id)
    return attachment


def lock_item(db: Session, item_id: uuid.UUID) -> None:
    """Locks the row of an item before its attachments are counted or their marks change.

    Parallel uploads then count one after the other, and two requests never move the cover or the
    receipt mark at the same time (the partial unique indexes would answer with an error).

    The row of the item's group is locked first. The flush raises ``groups.change_seq`` anyway
    (``tutti.change_seq``), and moving items or changing sets lock group before item too, so all
    of them take the locks in the same order and cannot deadlock.

    :param db: Database session, the locks hold until the commit.
    :param item_id: The item.
    :raises LookupError: When the item was deleted in the meantime.
    """
    group_id = db.scalar(select(InventoryItem.group_id).where(InventoryItem.id == item_id))
    if group_id is None:
        raise LookupError(item_id)
    db.execute(select(Group.id).where(Group.id == group_id).with_for_update())
    found = db.execute(
        select(InventoryItem.id).where(InventoryItem.id == item_id).with_for_update()
    ).first()
    if found is None:
        raise LookupError(item_id)


def _reload(db: Session, attachment: InventoryAttachment) -> None:
    """Reads an attachment again once its item is locked, a parallel request may have changed it.

    :param db: Database session.
    :param attachment: The attachment, loaded before the lock.
    :raises LookupError: When a parallel request deleted it in the meantime.
    """
    if db.get(InventoryAttachment, attachment.id, populate_existing=True) is None:
        raise LookupError(attachment.id)


def add_attachment(
    db: Session,
    settings: Settings,
    item: InventoryItem,
    kind: AttachmentKind,
    content: bytes,
    filename: str | None,
    *,
    title: str | None = None,
    user: User | None = None,
    purchase_receipt: bool = False,
    check_quota: bool = True,
    cover: bool = True,
    maintenance: InventoryMaintenance | None = None,
) -> InventoryAttachment:
    """Checks and stores a new photo or document of an item.

    The caller has checked write access to the item, or, for the photo of a damage report
    (#425), that the item is issued to the member. The first photo becomes the cover.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param item: The item.
    :param kind: Photo or document.
    :param content: Uploaded bytes (``read_upload``).
    :param filename: Name of the upload.
    :param title: Title shown instead of the file name.
    :param user: Who uploads it.
    :param purchase_receipt: Mark a document as the invoice of the purchase, replacing another.
    :param check_quota: Refuse when the storage of the account is full; the account import
        leaves this out, like all its writes.
    :param cover: ``False`` keeps the photo from becoming the cover, for a photo of damage.
    :param maintenance: Record of the same item the attachment belongs to, e.g. the report it
        came with.
    :return: The new attachment, flushed.
    :raises AttachmentError: For too many attachments, a bad file or title, or a receipt that is
        no document.
    :raises QuotaExceededError: When the account has used up its storage.
    :raises LookupError: When the item was deleted in the meantime.
    """
    title = clean_title(title)
    if purchase_receipt and kind is not AttachmentKind.DOCUMENT:
        raise AttachmentError(_("Nur ein Dokument kann die Rechnung des Kaufs sein."))
    lock_item(db, item.id)
    count, last, has_cover = db.execute(
        select(
            func.count(InventoryAttachment.id),
            func.max(InventoryAttachment.position),
            func.bool_or(InventoryAttachment.is_cover),
        ).where(InventoryAttachment.item_id == item.id)
    ).one()
    if count >= MAX_ATTACHMENTS:
        raise AttachmentError(
            _("Ein Gegenstand hat höchstens {limit} Anhänge.").format(limit=MAX_ATTACHMENTS)
        )
    if check_quota:
        group = db.get(Group, item.group_id)
        ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    prepared = prepare_file(content, kind)
    store = file_store(settings)
    attachment = InventoryAttachment(
        group_id=item.group_id,
        item_id=item.id,
        kind=kind,
        title=title,
        filename=clean_filename(filename, prepared.suffix),
        stored_name=f"{uuid.uuid4().hex}{prepared.suffix}",
        preview_stored_name=f"{uuid.uuid4().hex}.jpg" if prepared.preview else None,
        content_type=prepared.content_type,
        size_bytes=len(prepared.content),
        preview_size_bytes=len(prepared.preview or b""),
        sha256=prepared.sha256,
        position=(last or 0) + 1,
        is_cover=cover and kind is AttachmentKind.PHOTO and not has_cover,
        maintenance_id=maintenance.id if maintenance is not None else None,
        created_by_id=user.id if user else None,
    )
    keys = [file_key(attachment), preview_key(attachment)]
    delete_after_rollback(db, store, keys)
    store.write_bytes(keys[0], prepared.content)
    if prepared.preview is not None:
        store.write_bytes(keys[1], prepared.preview)
    db.add(attachment)
    db.flush()
    if purchase_receipt:
        set_purchase_receipt(db, attachment, True)
    return attachment


def _not_from_report() -> ColumnElement[bool]:
    """Matches attachments that are not linked to a member's damage report (#425).

    :return: Condition for a query of ``InventoryAttachment``; an attachment without record
        matches too.
    """
    reports = select(InventoryMaintenance.id).where(InventoryMaintenance.report_kind.is_not(None))
    return or_(
        InventoryAttachment.maintenance_id.is_(None),
        InventoryAttachment.maintenance_id.not_in(reports),
    )


def _is_report_photo(db: Session, attachment: InventoryAttachment) -> bool:
    """Tells whether an attachment belongs to a member's damage report (#425).

    :param db: Database session.
    :param attachment: The attachment.
    :return: ``True`` when it is linked to a record a member reported.
    """
    if attachment.maintenance_id is None:
        return False
    kind = db.scalar(
        select(InventoryMaintenance.report_kind).where(
            InventoryMaintenance.id == attachment.maintenance_id
        )
    )
    return kind is not None


def _pick_cover(db: Session, item_id: uuid.UUID) -> None:
    """Makes the first photo of an item the cover, skipping photos of damage reports.

    :param db: Database session, the item is locked and has no cover now.
    :param item_id: The item.
    """
    successor = db.scalar(
        select(InventoryAttachment)
        .where(
            InventoryAttachment.item_id == item_id,
            InventoryAttachment.kind == AttachmentKind.PHOTO,
            _not_from_report(),
        )
        .order_by(
            InventoryAttachment.position, InventoryAttachment.created_at, InventoryAttachment.id
        )
        .limit(1)
    )
    if successor is not None:
        successor.is_cover = True
        db.flush()


def set_cover(db: Session, attachment: InventoryAttachment) -> None:
    """Makes a photo the cover of its item, the former cover becomes a normal photo.

    :param db: Database session, the caller commits.
    :param attachment: The photo.
    :raises AttachmentError: For a document or a photo of a member's damage report.
    :raises LookupError: When the item or the photo was deleted in the meantime.
    """
    if attachment.kind is not AttachmentKind.PHOTO:
        raise AttachmentError(_("Nur ein Foto kann das Titelbild sein."))
    lock_item(db, attachment.item_id)
    _reload(db, attachment)
    if _is_report_photo(db, attachment):
        raise AttachmentError(_("Ein Foto aus einer Schadensmeldung wird nicht Titelbild."))
    if attachment.is_cover:
        return
    _clear(db, attachment.item_id, InventoryAttachment.is_cover, "is_cover")
    attachment.is_cover = True
    db.flush()


def set_purchase_receipt(db: Session, attachment: InventoryAttachment, value: bool) -> None:
    """Marks a document as the invoice of the purchase of its item, or takes the mark away.

    :param db: Database session, the caller commits.
    :param attachment: The document.
    :param value: ``True`` to mark it, replacing another receipt of the item.
    :raises AttachmentError: For a photo.
    :raises LookupError: When the item or the document was deleted in the meantime.
    """
    if value and attachment.kind is not AttachmentKind.DOCUMENT:
        raise AttachmentError(_("Nur ein Dokument kann die Rechnung des Kaufs sein."))
    lock_item(db, attachment.item_id)
    _reload(db, attachment)
    if attachment.purchase_receipt == value:
        return
    if value:
        _clear(db, attachment.item_id, InventoryAttachment.purchase_receipt, "purchase_receipt")
    attachment.purchase_receipt = value
    db.flush()


def _clear(db: Session, item_id: uuid.UUID, column, name: str) -> None:  # noqa: ANN001
    """Takes a mark that only one attachment of an item may carry from the others.

    Flushed before the new one is set, so the partial unique index never sees two.

    :param db: Database session.
    :param item_id: The item.
    :param column: Column of the mark.
    :param name: Attribute of the mark.
    """
    for other in db.scalars(
        select(InventoryAttachment).where(InventoryAttachment.item_id == item_id, column)
    ):
        setattr(other, name, False)
    db.flush()


def set_maintenance(
    db: Session, attachment: InventoryAttachment, maintenance_id: uuid.UUID | None
) -> None:
    """Links an attachment to a maintenance record of its item, e.g. the bill of a repair.

    The caller lets only the primary group do this.

    :param db: Database session, the caller commits.
    :param attachment: The attachment.
    :param maintenance_id: Record of the same item, ``None`` removes the link. A cover linked to a
        member's damage report stops being the cover, the next photo takes over.
    :raises LookupError: For a record of another item.
    """
    if maintenance_id is not None:
        found = db.scalar(
            select(InventoryMaintenance.id).where(
                InventoryMaintenance.id == maintenance_id,
                InventoryMaintenance.item_id == attachment.item_id,
            )
        )
        if found is None:
            raise LookupError(maintenance_id)
    attachment.maintenance_id = maintenance_id
    db.flush()
    if attachment.is_cover and _is_report_photo(db, attachment):
        lock_item(db, attachment.item_id)
        attachment.is_cover = False
        db.flush()
        _pick_cover(db, attachment.item_id)


def update_attachment(
    db: Session,
    attachment: InventoryAttachment,
    *,
    title: str | None = None,
    position: int | None = None,
) -> None:
    """Changes title and place of an attachment.

    :param db: Database session, the caller commits.
    :param attachment: The attachment.
    :param title: New title, empty removes it; ``None`` keeps it.
    :param position: New place among the attachments of its kind; ``None`` keeps it.
    :raises AttachmentError: For a title that is too long.
    """
    if title is not None:
        attachment.title = clean_title(title)
    if position is not None:
        attachment.position = max(0, position)
    db.flush()


def delete_attachment(db: Session, settings: Settings, attachment: InventoryAttachment) -> None:
    """Removes an attachment; its files go after the commit. A new cover is picked if needed.

    The new cover is the first photo that is not linked to a member's damage report.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param attachment: The attachment.
    :raises LookupError: When the item or the attachment was deleted in the meantime.
    """
    item_id = attachment.item_id
    lock_item(db, item_id)
    _reload(db, attachment)
    was_cover = attachment.is_cover
    delete_after_commit(db, file_store(settings), [file_key(attachment), preview_key(attachment)])
    db.delete(attachment)
    db.flush()
    if was_cover:
        _pick_cover(db, item_id)
