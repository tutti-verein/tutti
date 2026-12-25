# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for photos and documents of inventory items (#203).

Covers the checks and rewriting of uploads (``attachment_files``), the rules of
``attachments`` (cover, purchase receipt, limit), the files in the store through commit and
rollback (``tutti.file_cleanup``), the storage quota, deleting and moving an item with
attachments, and the round trip through the account export and import.
"""

import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_inventory_item, make_user
from tests.test_accounts import exported_archive
from tutti.attachment_files import (
    MAX_EDGE,
    AttachmentFileError,
    prepare_file,
    read_upload,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import create_account
from tutti.models import (
    Account,
    AttachmentKind,
    Group,
    InventoryAttachment,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    QuotaMetric,
)
from tutti.modules.inventar import attachments as att
from tutti.modules.inventar import stats as inventar_stats
from tutti.modules.inventar.attachment_storage import file_key, preview_key
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import delete_item
from tutti.modules.inventar.sharing import move_item
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current

PHOTO = AttachmentKind.PHOTO
DOCUMENT = AttachmentKind.DOCUMENT


# --- helpers


def image_bytes(
    fmt: str = "JPEG", size: tuple[int, int] = (80, 40), color: str = "red", **save: object
) -> bytes:
    """Draws a plain picture.

    :param fmt: Pillow format name.
    :param size: Width and height.
    :param color: Fill colour.
    :param save: Extra arguments for ``Image.save`` (e.g. ``exif``).
    :return: The encoded bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, fmt, **save)
    return buffer.getvalue()


def pdf_bytes(text: str = "Rechnung Beispielstadt") -> bytes:
    """Builds a one-page PDF with PyMuPDF.

    :param text: Text on the page.
    :return: The PDF bytes.
    """
    document = pymupdf.open()
    document.new_page(width=200, height=200).insert_text((20, 50), text)
    return document.tobytes()


def exif_with_orientation_and_gps(orientation: int) -> Image.Exif:
    """Builds EXIF data with an orientation and a GPS block.

    :param orientation: EXIF orientation value.
    :return: The EXIF object.
    """
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif.get_ifd(0x8825)[1] = "N"  # GPSLatitudeRef
    exif.get_ifd(0x8825)[2] = (52.0, 31.0, 12.0)
    return exif


def fresh_item(db: Session, name: str = "Tenorposaune") -> InventoryItem:
    """Creates an item in a group of an account of its own, so counters start at zero.

    :param db: Database session.
    :param name: Name of the item.
    :return: The item.
    """
    account = create_account(db, "Stadtkapelle Beispielstadt", [make_user(db)])
    db.commit()
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    return make_inventory_item(db, group, name)


def stored(settings: Settings, key: str | None) -> bool:
    """Tells whether a key exists in the file store.

    :param settings: Settings naming the store.
    :param key: The key.
    :return: ``True`` when the file exists.
    """
    return key is not None and file_store(settings).size(key) is not None


def rows(db: Session, item: InventoryItem) -> list[InventoryAttachment]:
    """Loads the attachments of an item fresh from the database.

    :param db: Database session.
    :param item: The item.
    :return: Attachments by position.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(InventoryAttachment)
            .where(InventoryAttachment.item_id == item.id)
            .order_by(InventoryAttachment.position)
        )
    )


def photo(db: Session, settings: Settings, item: InventoryItem, name: str = "a.jpg"):
    """Adds a small photo.

    :param db: Database session.
    :param settings: Settings.
    :param item: The item.
    :param name: File name of the upload.
    :return: The attachment.
    """
    return att.add_attachment(db, settings, item, PHOTO, image_bytes(), name)


# --- prepare_file


def test_jpeg_is_turned_upright_and_written_without_exif() -> None:
    """A JPEG with orientation 6 swaps width and height and loses EXIF and GPS data."""
    content = image_bytes("JPEG", (80, 40), exif=exif_with_orientation_and_gps(6))
    assert Image.open(io.BytesIO(content)).getexif().get_ifd(0x8825)

    prepared = prepare_file(content, PHOTO)

    result = Image.open(io.BytesIO(prepared.content))
    assert result.size == (40, 80)
    assert len(result.getexif()) == 0 and not result.getexif().get_ifd(0x8825)
    assert (prepared.content_type, prepared.suffix) == ("image/jpeg", ".jpg")
    assert prepared.preview is not None


def test_png_and_webp_keep_their_format() -> None:
    """PNG stays PNG and WebP stays WebP, with matching type and suffix."""
    png = prepare_file(image_bytes("PNG"), PHOTO)
    webp = prepare_file(image_bytes("WEBP"), PHOTO)

    assert (png.content_type, png.suffix) == ("image/png", ".png")
    assert Image.open(io.BytesIO(png.content)).format == "PNG"
    assert (webp.content_type, webp.suffix) == ("image/webp", ".webp")
    assert Image.open(io.BytesIO(webp.content)).format == "WEBP"


def test_large_picture_is_shrunk_to_the_maximum_edge() -> None:
    """A picture wider than ``MAX_EDGE`` is scaled down, keeping its proportions."""
    prepared = prepare_file(image_bytes("PNG", (MAX_EDGE + 1000, 100)), PHOTO)

    width, height = Image.open(io.BytesIO(prepared.content)).size
    assert width == MAX_EDGE and 0 < height < 100


def test_pdf_stays_unchanged_and_gets_a_jpeg_preview() -> None:
    """A PDF document is stored byte for byte, its first page becomes a JPEG preview."""
    content = pdf_bytes()

    prepared = prepare_file(content, DOCUMENT)

    assert prepared.content == content
    assert (prepared.content_type, prepared.suffix) == ("application/pdf", ".pdf")
    assert prepared.preview is not None
    assert Image.open(io.BytesIO(prepared.preview)).format == "JPEG"


def test_an_upload_is_read_up_to_the_limit(settings: Settings) -> None:
    """A file of exactly ``MAX_UPLOAD_MB`` passes, one byte more names the field (#1092)."""
    limit = settings.max_upload_mb * 1024 * 1024
    assert len(read_upload(io.BytesIO(b"x" * limit), settings)) == limit

    with pytest.raises(AttachmentFileError, match="höchstens 1 MB") as refused:
        read_upload(io.BytesIO(b"x" * (limit + 1)), settings)
    assert refused.value.field == "file"


def test_pdf_is_refused_as_photo() -> None:
    """A PDF uploaded as photo is rejected with a hint to use a document."""
    with pytest.raises(AttachmentFileError, match="Dokument"):
        prepare_file(pdf_bytes(), PHOTO)


@pytest.mark.parametrize("content", [b"", b"\x00\x01zufall" * 50])
def test_empty_file_and_random_bytes_are_refused(content: bytes) -> None:
    """An empty file and bytes that are no picture raise ``AttachmentFileError``."""
    with pytest.raises(AttachmentFileError):
        prepare_file(content, DOCUMENT)


@pytest.mark.parametrize("fmt", ["GIF", "TIFF", "AVIF"])
def test_formats_outside_the_allowed_list_are_refused(fmt: str) -> None:
    """GIF, TIFF and AVIF are readable by Pillow, but only JPEG, PNG, WebP and HEIF pass."""
    with pytest.raises(AttachmentFileError):
        prepare_file(image_bytes(fmt), PHOTO)


def test_mpo_photo_is_accepted_and_stored_as_jpeg() -> None:
    """A multi-picture JPEG (MPO, as some cameras write) is accepted and stored as plain JPEG."""
    content = image_bytes("MPO", save_all=True, append_images=[Image.new("RGB", (80, 40), "blue")])
    assert Image.open(io.BytesIO(content)).format == "MPO"

    prepared = prepare_file(content, PHOTO)

    assert (prepared.content_type, prepared.suffix) == ("image/jpeg", ".jpg")
    assert Image.open(io.BytesIO(prepared.content)).format == "JPEG"


def test_heif_photo_is_accepted_and_stored_as_jpeg() -> None:
    """A HEIF photo (iPhone) is accepted and stored as JPEG.

    Skipped when this pi_heif build has no HEIF encoder, as in the session container.
    """
    try:
        content = image_bytes("HEIF")
    except (KeyError, ValueError, OSError) as error:
        pytest.skip(f"this pi_heif build cannot encode HEIF: {error!r}")

    prepared = prepare_file(content, PHOTO)

    assert (prepared.content_type, prepared.suffix) == ("image/jpeg", ".jpg")
    assert Image.open(io.BytesIO(prepared.content)).format == "JPEG"


# --- add_attachment


def test_first_photo_becomes_cover_second_does_not(db_session: Session, settings: Settings) -> None:
    """The first photo is the cover by itself, the next one is not."""
    item = fresh_item(db_session)

    first = photo(db_session, settings, item)
    second = photo(db_session, settings, item, "b.jpg")

    assert first.is_cover is True
    assert second.is_cover is False
    assert att.covers_of(db_session, [item.id])[item.id].id == first.id


def test_document_is_never_the_cover(db_session: Session, settings: Settings) -> None:
    """A document does not become the cover, also when it is the first attachment."""
    item = fresh_item(db_session)

    document = att.add_attachment(db_session, settings, item, DOCUMENT, pdf_bytes(), "h.pdf")

    assert document.is_cover is False
    assert att.covers_of(db_session, [item.id]) == {}


def test_purchase_receipt_is_only_for_documents(db_session: Session, settings: Settings) -> None:
    """Marking a photo as receipt fails, both on upload and afterwards."""
    item = fresh_item(db_session)
    existing = photo(db_session, settings, item)

    with pytest.raises(att.AttachmentError):
        att.add_attachment(
            db_session, settings, item, PHOTO, image_bytes(), "x.jpg", purchase_receipt=True
        )
    with pytest.raises(att.AttachmentError):
        att.set_purchase_receipt(db_session, existing, True)

    assert att.receipts_of(db_session, [item.id]) == {}


def test_second_receipt_replaces_the_first(db_session: Session, settings: Settings) -> None:
    """Only one document is the receipt, a new one takes the mark from the old one."""
    item = fresh_item(db_session)
    first = att.add_attachment(
        db_session, settings, item, DOCUMENT, pdf_bytes("A"), "a.pdf", purchase_receipt=True
    )
    second = att.add_attachment(
        db_session, settings, item, DOCUMENT, pdf_bytes("B"), "b.pdf", purchase_receipt=True
    )

    db_session.refresh(first)
    assert first.purchase_receipt is False
    assert second.purchase_receipt is True
    assert att.receipts_of(db_session, [item.id])[item.id].id == second.id


def test_attachment_limit_is_enforced(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``MAX_ATTACHMENTS`` reached the next upload is refused and nothing is added."""
    monkeypatch.setattr(att, "MAX_ATTACHMENTS", 2)
    item = fresh_item(db_session)
    photo(db_session, settings, item)
    photo(db_session, settings, item, "b.jpg")

    with pytest.raises(att.AttachmentError, match="höchstens 2"):
        photo(db_session, settings, item, "c.jpg")

    assert len(rows(db_session, item)) == 2


def test_file_and_preview_are_in_the_store(db_session: Session, settings: Settings) -> None:
    """After adding, file and preview exist under their keys with the booked sizes."""
    item = fresh_item(db_session)

    attachment = photo(db_session, settings, item)

    store = file_store(settings)
    assert store.size(file_key(attachment)) == attachment.size_bytes
    assert store.size(preview_key(attachment)) == attachment.preview_size_bytes
    assert attachment.size_bytes > 0 and attachment.preview_size_bytes > 0


# --- cover


def test_set_cover_moves_the_cover(db_session: Session, settings: Settings) -> None:
    """Making another photo the cover leaves exactly one cover."""
    item = fresh_item(db_session)
    first = photo(db_session, settings, item)
    second = photo(db_session, settings, item, "b.jpg")

    att.set_cover(db_session, second)

    db_session.refresh(first)
    assert (first.is_cover, second.is_cover) == (False, True)
    assert [r.is_cover for r in rows(db_session, item)].count(True) == 1


def test_set_cover_refuses_a_document(db_session: Session, settings: Settings) -> None:
    """A document cannot be the cover."""
    item = fresh_item(db_session)
    document = att.add_attachment(db_session, settings, item, DOCUMENT, pdf_bytes(), "h.pdf")

    with pytest.raises(att.AttachmentError):
        att.set_cover(db_session, document)


def test_deleting_the_cover_promotes_the_next_photo(
    db_session: Session, settings: Settings
) -> None:
    """When the cover goes, the next photo by position becomes the cover."""
    item = fresh_item(db_session)
    first = photo(db_session, settings, item)
    second = photo(db_session, settings, item, "b.jpg")

    att.delete_attachment(db_session, settings, first)

    db_session.refresh(second)
    assert second.is_cover is True
    assert [r.id for r in rows(db_session, item)] == [second.id]


# --- parallel deletion (the row is gone when the lock is taken)


def remove_row(db: Session, model: type, row_id: object) -> None:
    """Deletes a row with a core statement, so the session still holds the stale object.

    This stands in for a parallel request that committed its delete between loading the
    object and taking the lock. The session runs in the test transaction, so a second session
    cannot be used. The row is gone for every statement of the session, and
    ``db.get(..., populate_existing=True)`` finds none, as it would after the other commit.

    :param db: Database session.
    :param model: The mapped class.
    :param row_id: Primary key of the row.
    """
    db.execute(delete(model).where(model.id == row_id).execution_options(synchronize_session=False))


def test_set_cover_raises_lookup_error_when_the_photo_is_gone(
    db_session: Session, settings: Settings
) -> None:
    """set_cover with a photo deleted in the meantime raises LookupError."""
    item = fresh_item(db_session)
    first = photo(db_session, settings, item)
    second = photo(db_session, settings, item, "b.jpg")
    remove_row(db_session, InventoryAttachment, second.id)

    with pytest.raises(LookupError):
        att.set_cover(db_session, second)

    assert [r.id for r in rows(db_session, item)] == [first.id]


def test_set_purchase_receipt_raises_lookup_error_when_the_document_is_gone(
    db_session: Session, settings: Settings
) -> None:
    """set_purchase_receipt with a document deleted in the meantime raises LookupError."""
    item = fresh_item(db_session)
    document = att.add_attachment(db_session, settings, item, DOCUMENT, pdf_bytes(), "r.pdf")
    remove_row(db_session, InventoryAttachment, document.id)

    with pytest.raises(LookupError):
        att.set_purchase_receipt(db_session, document, True)


def test_delete_attachment_raises_lookup_error_when_it_is_gone(
    db_session: Session, settings: Settings
) -> None:
    """delete_attachment of an attachment deleted in the meantime raises LookupError."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)
    remove_row(db_session, InventoryAttachment, attachment.id)

    with pytest.raises(LookupError):
        att.delete_attachment(db_session, settings, attachment)


def test_add_attachment_raises_lookup_error_when_the_item_is_gone(
    db_session: Session, settings: Settings
) -> None:
    """add_attachment to an item deleted in the meantime raises LookupError, no row is added."""
    item = fresh_item(db_session)
    remove_row(db_session, InventoryItem, item.id)

    with pytest.raises(LookupError):
        att.add_attachment(db_session, settings, item, PHOTO, image_bytes(), "a.jpg")

    assert db_session.scalar(select(func.count(InventoryAttachment.id))) == 0


def test_set_cover_raises_lookup_error_when_the_item_is_gone(
    db_session: Session, settings: Settings
) -> None:
    """set_cover on a photo whose item was deleted in the meantime raises LookupError."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)
    remove_row(db_session, InventoryItem, item.id)

    with pytest.raises(LookupError):
        att.set_cover(db_session, attachment)


# --- files with commit and rollback


def test_files_go_after_commit_of_a_delete(db_session: Session, settings: Settings) -> None:
    """The files of a deleted attachment stay until the commit and are gone after it."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)
    db_session.commit()
    keys = [file_key(attachment), preview_key(attachment)]

    att.delete_attachment(db_session, settings, attachment)
    assert all(stored(settings, key) for key in keys)
    db_session.commit()

    assert not any(stored(settings, key) for key in keys)


def test_files_stay_after_rollback_of_a_delete(db_session: Session, settings: Settings) -> None:
    """A rollback of the delete keeps file and preview, and the row is back."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)
    db_session.commit()
    keys = [file_key(attachment), preview_key(attachment)]

    att.delete_attachment(db_session, settings, attachment)
    db_session.rollback()

    assert all(stored(settings, key) for key in keys)
    assert len(rows(db_session, item)) == 1


def test_new_files_go_after_rollback_of_an_add(db_session: Session, settings: Settings) -> None:
    """A file written for a new attachment is removed when the transaction rolls back."""
    item = fresh_item(db_session)
    db_session.commit()

    attachment = photo(db_session, settings, item)
    keys = [file_key(attachment), preview_key(attachment)]
    assert all(stored(settings, key) for key in keys)
    db_session.rollback()

    assert not any(stored(settings, key) for key in keys)
    assert rows(db_session, item) == []


# --- quota


def test_storage_counter_follows_add_and_delete(db_session: Session, settings: Settings) -> None:
    """The storage counter rises by file plus preview and falls back on delete."""
    item = fresh_item(db_session)
    account_id = db_session.get(Group, item.group_id).account_id
    before = current(db_session, account_id, QuotaMetric.STORAGE)

    attachment = photo(db_session, settings, item)
    total = attachment.size_bytes + attachment.preview_size_bytes
    assert current(db_session, account_id, QuotaMetric.STORAGE) == before + total

    att.delete_attachment(db_session, settings, attachment)
    assert current(db_session, account_id, QuotaMetric.STORAGE) == before


def test_storage_total_counts_attachments(db_session: Session, settings: Settings) -> None:
    """``storage_total`` includes size and preview size of the attachments."""
    item = fresh_item(db_session)
    account_id = db_session.get(Group, item.group_id).account_id
    store = file_store(settings)
    empty = storage_total(db_session, store, account_id)

    attachment = photo(db_session, settings, item)

    assert storage_total(db_session, store, account_id) == (
        empty + attachment.size_bytes + attachment.preview_size_bytes
    )


# --- delete_item and move_item


def test_delete_item_with_store_removes_rows_and_files_after_commit(
    db_session: Session, settings: Settings
) -> None:
    """Deleting an item with a store removes its attachments, the files after the commit."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)
    db_session.commit()
    keys = [file_key(attachment), preview_key(attachment)]
    item_id = item.id

    delete_item(db_session, item, file_store(settings))
    db_session.commit()

    assert (
        db_session.scalars(
            select(InventoryAttachment).where(InventoryAttachment.item_id == item_id)
        ).all()
        == []
    )
    assert not any(stored(settings, key) for key in keys)


def test_delete_item_without_store_refuses_when_attachments_exist(
    db_session: Session, settings: Settings
) -> None:
    """Without a store, an item with attachments cannot be deleted and keeps everything."""
    item = fresh_item(db_session)
    attachment = photo(db_session, settings, item)

    with pytest.raises(ValueError):
        delete_item(db_session, item)

    assert stored(settings, file_key(attachment))
    assert db_session.get(InventoryItem, item.id) is not None


def test_delete_item_without_attachments_needs_no_store(db_session: Session) -> None:
    """An item without attachments is deleted without a store."""
    item = fresh_item(db_session)
    item_id = item.id

    delete_item(db_session, item)

    assert db_session.get(InventoryItem, item_id) is None


def two_groups(db: Session) -> tuple[Group, Group]:
    """Creates two groups of one account.

    :param db: Database session.
    :return: Stadtkapelle Beispielstadt and Brassband Musterhausen.
    """
    account = create_account(db, "Konto Beispielstadt", [make_user(db)])
    db.commit()
    return (
        make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account),
        make_group(db, "musterhausen", "Brassband Musterhausen", account),
    )


def test_move_item_moves_the_files_to_the_new_group(
    db_session: Session, settings: Settings
) -> None:
    """Moving copies files below the new group, the old keys go after the commit."""
    source, target = two_groups(db_session)
    item = make_inventory_item(db_session, source, "Tenorposaune")
    attachment = photo(db_session, settings, item)
    db_session.commit()
    old_keys = [file_key(attachment), preview_key(attachment)]

    move_item(db_session, source, item, target, store=file_store(settings))
    new_keys = [file_key(attachment), preview_key(attachment)]
    assert all(stored(settings, key) for key in new_keys + old_keys)
    db_session.commit()

    db_session.refresh(attachment)
    assert attachment.group_id == target.id
    assert old_keys != new_keys
    assert all(stored(settings, key) for key in new_keys)
    assert not any(stored(settings, key) for key in old_keys)


def test_move_item_with_attachments_needs_a_store(db_session: Session, settings: Settings) -> None:
    """Without a store, moving an item with attachments raises ``ValueError``."""
    source, target = two_groups(db_session)
    item = make_inventory_item(db_session, source, "Tenorposaune")
    attachment = photo(db_session, settings, item)

    with pytest.raises(ValueError):
        move_item(db_session, source, item, target)

    assert stored(settings, file_key(attachment))


# --- account export and import


def import_group_items(
    db: Session, settings: Settings, archive: Path
) -> tuple[Account, Group, list[str]]:
    """Imports an archive and returns the account, its only group and the notes.

    :param db: Database session.
    :param settings: Settings.
    :param archive: The ZIP.
    :return: New account, new group and notes.
    """
    new_account, notes = import_archive(db, settings, archive, [make_user(db, "Importeur")])
    db.commit()
    group = db.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    return new_account, group, notes


def build_exportable(db: Session, settings: Settings):
    """Builds an account with an item holding cover photo, receipt and maintenance link.

    :param db: Database session.
    :param settings: Settings.
    :return: Account, item, the three attachments and the maintenance record.
    """
    owner = make_user(db, "Besitzerin")
    account = create_account(db, "Stadtkapelle Beispielstadt", [owner])
    db.commit()
    group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    item = make_inventory_item(db, group, "Tenorposaune", number="IN-0100")
    cover = att.add_attachment(
        db, settings, item, PHOTO, image_bytes(), "front.jpg", title="Vorderseite"
    )
    receipt = att.add_attachment(
        db, settings, item, DOCUMENT, pdf_bytes("Kauf"), "kauf.pdf", purchase_receipt=True
    )
    bill = att.add_attachment(db, settings, item, DOCUMENT, pdf_bytes("Reparatur"), "rep.pdf")
    record = create_record(
        db,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR,
            status=MaintenanceStatus.DONE,
            description="Zug gerichtet",
            reported_on=date(2025, 1, 10),
            done_on=date(2025, 1, 20),
        ),
    )
    att.set_maintenance(db, bill, record.id)
    db.commit()
    return account, item, cover, receipt, bill


def test_account_round_trip_keeps_attachments_and_marks(
    db_session: Session, settings: Settings
) -> None:
    """Cover, receipt and maintenance link survive export and import, files under the new group."""
    account, _item, _cover, _receipt, _bill = build_exportable(db_session, settings)
    archive = exported_archive(db_session, settings, account)

    _new_account, new_group, notes = import_group_items(db_session, settings, archive)

    new_item = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == new_group.id)
    ).one()
    imported = {a.filename: a for a in rows(db_session, new_item)}
    assert notes == []
    assert set(imported) == {"front.jpg", "kauf.pdf", "rep.pdf"}
    assert imported["front.jpg"].is_cover is True
    assert imported["front.jpg"].title == "Vorderseite"
    assert imported["kauf.pdf"].purchase_receipt is True
    assert imported["rep.pdf"].purchase_receipt is False
    new_record = db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.item_id == new_item.id)
    ).one()
    assert imported["rep.pdf"].maintenance_id == new_record.id
    assert imported["front.jpg"].maintenance_id is None
    for attachment in imported.values():
        assert attachment.group_id == new_group.id
        assert stored(settings, file_key(attachment))
        assert stored(settings, preview_key(attachment))


def test_import_skips_an_attachment_with_a_wrong_checksum(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An entry whose checksum does not match is left out, a note names it, the rest arrives."""
    account, _item, _cover, _receipt, _bill = build_exportable(db_session, settings)
    archive = exported_archive(db_session, settings, account)
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(tampered, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "export.json":
                document = json.loads(data)
                entries = document["groups"][0]["modules"]["inventar"]["attachments"]
                next(e for e in entries if e["filename"] == "kauf.pdf")["sha256"] = "0" * 64
                data = json.dumps(document).encode()
            target.writestr(info.filename, data)

    _new_account, new_group, notes = import_group_items(db_session, settings, tampered)

    new_item = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == new_group.id)
    ).one()
    assert {a.filename for a in rows(db_session, new_item)} == {"front.jpg", "rep.pdf"}
    assert any("Prüfsumme" in note for note in notes)


def test_an_invoice_counts_as_purchase_data_on_the_start_page(
    db_session: Session, settings: Settings
) -> None:
    """An item whose only purchase data is a document marked as invoice is not "ohne Kaufdaten"."""
    item = fresh_item(db_session)
    group = db_session.get(Group, item.group_id)
    before = {f.key: f.value for f in inventar_stats.overview_figures(db_session, group)}
    att.add_attachment(
        db_session, settings, item, DOCUMENT, pdf_bytes(), "rechnung.pdf", purchase_receipt=True
    )

    after = {f.key: f.value for f in inventar_stats.overview_figures(db_session, group)}

    assert after["inventar.without_purchase"] == before["inventar.without_purchase"] - 1
