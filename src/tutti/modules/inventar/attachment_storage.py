# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where the files of inventory attachments lie, and what happens to them with their item (#203).

Kept apart from ``attachments.py`` so that ``service.delete_item`` and ``sharing.move_item`` can
use it without importing the sharing rules: files lie below the primary group of the item
(``storage.attachment_key``); deleting the item removes them after the commit, moving it copies
them below the new group (``tutti.file_cleanup`` takes care of commit and rollback).
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore
from tutti.models import InventoryAttachment, InventoryItem
from tutti.modules.inventar.events import mark_item_changed
from tutti.storage import attachment_key


def has_attachments(db: Session, item_ids: Iterable[uuid.UUID]) -> bool:
    """Tells whether any of the items has an attachment.

    :param db: Database session.
    :param item_ids: The items.
    :return: ``True`` when at least one attachment exists.
    """
    item_ids = list(item_ids)
    return (
        bool(item_ids)
        and db.scalar(
            select(InventoryAttachment.id).where(InventoryAttachment.item_id.in_(item_ids)).limit(1)
        )
        is not None
    )


def file_key(attachment: InventoryAttachment) -> str:
    """Key of the stored file of an attachment.

    :param attachment: The attachment.
    :return: The key below the primary group of its item.
    """
    return attachment_key(attachment.group_id, attachment.item_id, attachment.stored_name)


def archive_name(attachment: InventoryAttachment) -> str:
    """Name of the file of an attachment in the export archive, shared by JSON and tables.

    The id keeps equal file names apart, the original name stays readable. The result has at most
    80 characters (the limit of ``readable``) and keeps the extension, so the archive writer does
    not change it again.

    :param attachment: The attachment.
    :return: ``<id>-<name>``, without a folder.
    """
    from tutti.groups.account_export import readable  # lazy: the export imports the registry

    prefix = f"{attachment.id}-"
    name = readable(attachment.filename, "datei")
    room = 80 - len(prefix)
    if len(name) > room:
        stem, dot, suffix = name.rpartition(".")
        if not dot or len(suffix) >= room:
            name = name[:room]
        else:
            name = f"{stem[: room - len(suffix) - 1]}.{suffix}"
    return prefix + name


def preview_key(attachment: InventoryAttachment) -> str | None:
    """Key of the preview of an attachment.

    :param attachment: The attachment.
    :return: The key, ``None`` when there is no preview.
    """
    if attachment.preview_stored_name is None:
        return None
    return attachment_key(attachment.group_id, attachment.item_id, attachment.preview_stored_name)


def _lock_items(db: Session, item_ids: list[uuid.UUID]) -> None:
    """Locks the rows of items in a fixed order before their attachments are read.

    :param db: Database session, the locks hold until the commit.
    :param item_ids: The items.
    """
    db.execute(
        select(InventoryItem.id)
        .where(InventoryItem.id.in_(item_ids))
        .order_by(InventoryItem.id)
        .with_for_update()
    )


def forget_attachments(db: Session, store: FileStore, item_ids: Iterable[uuid.UUID]) -> None:
    """Removes the attachments of items that are about to be deleted.

    Through the session, so the quota gets the bytes back; the database cascade would skip the
    events. The files go after the commit.

    :param db: Database session, the caller commits.
    :param store: The file store.
    :param item_ids: The items.
    """
    item_ids = list(item_ids)
    if not item_ids:
        return
    # Locks the items first: an upload committing in between would otherwise be missed
    _lock_items(db, item_ids)
    for attachment in db.scalars(
        select(InventoryAttachment).where(InventoryAttachment.item_id.in_(item_ids))
    ):
        delete_after_commit(db, store, [file_key(attachment), preview_key(attachment)])
        db.delete(attachment)


def move_files(
    db: Session, store: FileStore, item_ids: Iterable[uuid.UUID], target_id: uuid.UUID
) -> None:
    """Copies the files of items that move to another primary group below that group.

    The copies are written now and removed on a rollback, the old files go after the commit.

    :param db: Database session, the caller commits.
    :param store: The file store.
    :param item_ids: The moving items.
    :param target_id: Their new primary group.
    """
    item_ids = list(item_ids)
    if not item_ids:
        return
    # Locks the items first: an upload committing in between would otherwise be missed
    _lock_items(db, item_ids)
    for attachment in db.scalars(
        select(InventoryAttachment).where(
            InventoryAttachment.item_id.in_(item_ids), InventoryAttachment.group_id != target_id
        )
    ):
        old_keys = [file_key(attachment), preview_key(attachment)]
        attachment.group_id = target_id
        new_keys = [file_key(attachment), preview_key(attachment)]
        delete_after_rollback(db, store, new_keys)
        for old, new in zip(old_keys, new_keys, strict=True):
            if old is None or new is None:
                continue
            with store.local_path(old) as path:
                store.write_bytes(new, path.read_bytes())
        delete_after_commit(db, store, old_keys)
    db.flush()


@event.listens_for(InventoryAttachment, "after_insert")
@event.listens_for(InventoryAttachment, "after_update")
@event.listens_for(InventoryAttachment, "after_delete")
def attachment_changes_item(mapper, connection, target: InventoryAttachment) -> None:  # noqa: ANN001
    """Gives the item of a changed attachment the next change number, for the offline sync.

    :param mapper: Mapper of the attachment (unused).
    :param connection: Connection of the flush.
    :param target: The attachment.
    """
    mark_item_changed(connection, target.item_id)
