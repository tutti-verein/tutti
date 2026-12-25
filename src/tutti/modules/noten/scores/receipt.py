# SPDX-License-Identifier: AGPL-3.0-or-later
"""The receipt of a score set (#228): upload, download, delete, for pages and API alike.

A receipt is an invoice as PDF or picture next to the parts of the score set
(``storage.receipt_key``). It is no part: it never shows up in "Meine Mappe", the offline sync of
parts or for members, only for roles with ``noten.schreiben``. It counts towards the storage of
the account like the parts; no row event sees it, so the counter is set with ``refresh_storage``.
"""

import uuid
from typing import BinaryIO

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import QuotaMetric, ScoreSet
from tutti.modules.noten.catalog.service import lock_score_set
from tutti.modules.noten.scores.service import ScoreSetGoneError
from tutti.purchase import PurchaseError, set_receipt, store_receipt
from tutti.quotas.reconcile import refresh_storage
from tutti.quotas.usage import ensure_room
from tutti.storage import receipt_key, receipt_prefix


class ReceiptMissingError(LookupError):
    """The score set has no receipt, or its file is gone from the store."""


def replace_receipt(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    score_set: ScoreSet,
    upload: BinaryIO,
    filename: str | None,
) -> None:
    """Stores a new receipt for a score set and removes the old one; commits.

    :param db: Database session of the request.
    :param settings: Settings naming the file store and the quotas.
    :param account_id: Account of the group, its storage counts the receipt.
    :param score_set: Score set of the group.
    :param upload: Readable stream of the upload.
    :param filename: Name of the upload.
    :raises QuotaExceededError: When the storage of the account is full.
    :raises PurchaseError: When the file is empty, too large or no PDF, JPEG or PNG.
    :raises ScoreSetGoneError: When somebody has deleted the score set in the meantime.
    """
    group_id, score_set_id = score_set.group_id, score_set.id
    ensure_room(db, settings, account_id, QuotaMetric.STORAGE, group_id)
    store = file_store(settings)
    # With a storage limit the group and the counter are locked by now, the uploads of the account
    # queue up. Without one nothing is, and a slow file store holds up nobody else in the group
    stored = store_receipt(upload, filename, settings, receipt_prefix(group_id, score_set_id))
    new_key = receipt_key(group_id, score_set_id, stored.stored_name)
    try:
        # Hold the row, so two uploads at once cannot both see the same old receipt and orphan
        # one; the group comes first, as in every change of a score set (#1083)
        if not lock_score_set(db, score_set_id):
            raise ScoreSetGoneError
        db.refresh(score_set)
        old_name = score_set.receipt_stored_name
        set_receipt(score_set, stored)
        db.commit()
    except Exception:
        db.rollback()
        store.delete(new_key)
        raise
    if old_name:
        store.delete(receipt_key(group_id, score_set_id, old_name))
    refresh_storage(db, store, account_id)
    db.commit()


def remove_receipt(
    db: Session, settings: Settings, account_id: uuid.UUID, score_set: ScoreSet
) -> None:
    """Deletes the receipt of a score set; commits.

    :param db: Database session of the request.
    :param settings: Settings naming the file store.
    :param account_id: Account of the group.
    :param score_set: Score set of the group.
    :raises ReceiptMissingError: When it has none, or the score set is gone by now.
    """
    # The same lock as for a new receipt: read without it, the name may be the one of a file that
    # was replaced a moment ago, and the new file would stay behind (#1085)
    gone = not lock_score_set(db, score_set.id)
    if not gone:
        db.refresh(score_set)
    name = None if gone else score_set.receipt_stored_name
    if not name:
        raise ReceiptMissingError
    set_receipt(score_set, None)
    db.commit()
    store = file_store(settings)
    store.delete(receipt_key(score_set.group_id, score_set.id, name))
    refresh_storage(db, store, account_id)
    db.commit()


def receipt_response(request: Request, settings: Settings, score_set: ScoreSet) -> Response:
    """Sends the receipt of a score set as download.

    :param request: Current request, for range requests.
    :param settings: Settings naming the file store.
    :param score_set: Score set of the group.
    :return: The file with its media type.
    :raises ReceiptMissingError: When it has none or the file is gone.
    """
    if not score_set.receipt_stored_name:
        raise ReceiptMissingError
    key = receipt_key(score_set.group_id, score_set.id, score_set.receipt_stored_name)
    try:
        return file_store(settings).response(
            request,
            key,
            score_set.receipt_content_type or "application/octet-stream",
            {"Cache-Control": "private, no-cache"},
            filename=score_set.receipt_filename or "beleg",
            disposition="attachment",
        )
    except FileNotFoundError as error:
        raise ReceiptMissingError from error


__all__ = [
    "PurchaseError",
    "ReceiptMissingError",
    "ScoreSetGoneError",
    "receipt_response",
    "remove_receipt",
    "replace_receipt",
]
