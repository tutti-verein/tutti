# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks and stores uploaded PDF files in the file store (see ``tutti.filestore``).

An upload is written to the staging directory first and handed to the store only once it has
passed all checks, so a cancelled upload never leaves a half file behind.
"""

import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from pypdf import PdfReader

from tutti.config import Settings
from tutti.filestore import file_store, staging_path
from tutti.i18n import _

PDF_MAGIC = b"%PDF-"
CHUNK_BYTES = 1024 * 1024


class RejectedUploadError(Exception):
    """Upload that cannot be stored, with a message meant for the user."""

    def __init__(self, message: str) -> None:
        """Keeps the message so routes can show it.

        :param message: German explanation for the user.
        """
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class StoredPdf:
    """Result of a successful upload: stored file name, checksum, size and pages."""

    stored_name: str
    sha256: str
    size_bytes: int
    page_count: int


def score_set_key(group_id: uuid.UUID, score_set_id: uuid.UUID) -> str:
    """Builds the key prefix of the files of one score set.

    :param group_id: Group the score set belongs to.
    :param score_set_id: Score set the files belong to.
    :return: Key ``<group_id>/<score_set_id>``.
    """
    return f"{group_id}/{score_set_id}"


def score_set_directory(data_dir: Path, group_id: uuid.UUID, score_set_id: uuid.UUID) -> Path:
    """Returns where the local backend keeps the files of one score set.

    :param data_dir: Root directory for uploaded files.
    :param group_id: Group the score set belongs to.
    :param score_set_id: Score set the files belong to.
    :return: Path ``data_dir/<group_id>/<score_set_id>``.
    """
    return data_dir / score_set_key(group_id, score_set_id)


def score_file_key(group_id: uuid.UUID, score_set_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of one stored part.

    :param group_id: Group the score set belongs to.
    :param score_set_id: Score set of the file.
    :param stored_name: Generated name of the file.
    :return: Key ``<group_id>/<score_set_id>/<stored_name>``.
    """
    return f"{score_set_key(group_id, score_set_id)}/{stored_name}"


def count_pdf_pages(path: Path) -> int:
    """Checks that a file is a readable, unencrypted PDF and counts its pages.

    :param path: File to check.
    :return: Number of pages, at least 1.
    :raises RejectedUploadError: For non-PDF, damaged, encrypted or empty files.
    """
    with path.open("rb") as pdf_file:
        if pdf_file.read(len(PDF_MAGIC)) != PDF_MAGIC:
            raise RejectedUploadError(_("Das ist keine PDF-Datei."))

    try:
        reader = PdfReader(path)
        is_encrypted = reader.is_encrypted
        page_count = 0 if is_encrypted else len(reader.pages)
    except Exception as error:
        # pypdf raises many different errors on damaged input, none of them may reach the user
        raise RejectedUploadError(_("Die PDF-Datei ist beschädigt.")) from error

    if is_encrypted:
        raise RejectedUploadError(_("Verschlüsselte PDF-Dateien werden nicht unterstützt."))
    if page_count == 0:
        raise RejectedUploadError(_("Die PDF-Datei hat keine Seiten."))
    return page_count


def store_pdf(upload: BinaryIO, settings: Settings, prefix: str, max_bytes: int) -> StoredPdf:
    """Streams an upload to the staging directory and stores it only if it is a valid PDF.

    :param upload: Readable binary stream of the upload.
    :param settings: Settings naming the file store.
    :param prefix: Key prefix the file goes below, e.g. from ``score_set_key``.
    :param max_bytes: Largest allowed file size.
    :return: Metadata of the stored file, its key is ``<prefix>/<stored_name>``.
    :raises RejectedUploadError: When the file is too large or not a valid PDF.
    """
    stored_name = f"{uuid.uuid4()}.pdf"
    partial_path = staging_path(settings, ".pdf.partial")

    digest = hashlib.sha256()
    size_bytes = 0
    try:
        with partial_path.open("wb") as partial_file:
            while chunk := upload.read(CHUNK_BYTES):
                size_bytes += len(chunk)
                if size_bytes > max_bytes:
                    raise RejectedUploadError(_("Die Datei ist zu groß."))
                digest.update(chunk)
                partial_file.write(chunk)

        page_count = count_pdf_pages(partial_path)
        file_store(settings).save(f"{prefix}/{stored_name}", partial_path)
    finally:
        partial_path.unlink(missing_ok=True)

    return StoredPdf(stored_name, digest.hexdigest(), size_bytes, page_count)


def receipt_key(group_id: uuid.UUID, score_set_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of the receipt of a score set, next to its parts.

    Deleting the score set removes it with the parts (``score_set_key`` is its prefix).

    :param group_id: Group the score set belongs to.
    :param score_set_id: The score set.
    :param stored_name: Generated name of the receipt.
    :return: Key ``<group_id>/<score_set_id>/receipts/<stored_name>``.
    """
    return f"{receipt_prefix(group_id, score_set_id)}/{stored_name}"


def receipt_prefix(group_id: uuid.UUID, score_set_id: uuid.UUID) -> str:
    """Builds the key prefix of the receipt of a score set.

    :param group_id: Group the score set belongs to.
    :param score_set_id: The score set.
    :return: Key prefix ``<group_id>/<score_set_id>/receipts``.
    """
    return f"{score_set_key(group_id, score_set_id)}/receipts"


def inventory_item_prefix(group_id: uuid.UUID, item_id: uuid.UUID) -> str:
    """Builds the key prefix of the attachments of an inventory item (#203).

    :param group_id: Primary group of the item; the files move when the item does.
    :param item_id: The item.
    :return: Key prefix ``<group_id>/inventory/<item_id>``.
    """
    return f"{group_id}/inventory/{item_id}"


def attachment_key(group_id: uuid.UUID, item_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of one file of an inventory attachment, original or preview.

    :param group_id: Primary group of the item.
    :param item_id: The item.
    :param stored_name: Generated name of the file.
    :return: Key ``<group_id>/inventory/<item_id>/<stored_name>``.
    """
    return f"{inventory_item_prefix(group_id, item_id)}/{stored_name}"


def planning_project_prefix(group_id: uuid.UUID, project_id: uuid.UUID) -> str:
    """Builds the key prefix of the documents and photos of a project (#449).

    :param group_id: Group of the project.
    :param project_id: The project.
    :return: Key prefix ``<group_id>/organisation/<project_id>``; below the group prefix, so
        deleting an account removes the files with the group.
    """
    return f"{group_id}/organisation/{project_id}"


def planning_file_key(group_id: uuid.UUID, project_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of one file of a project document, original or preview (#449).

    :param group_id: Group of the project.
    :param project_id: The project.
    :param stored_name: Generated name of the file.
    :return: Key ``<group_id>/organisation/<project_id>/<stored_name>``.
    """
    return f"{planning_project_prefix(group_id, project_id)}/{stored_name}"


def committee_meeting_prefix(group_id: uuid.UUID, meeting_id: uuid.UUID) -> str:
    """Builds the key prefix of the documents and photos of a committee meeting (#592).

    :param group_id: Group of the meeting.
    :param meeting_id: The meeting.
    :return: Key prefix ``<group_id>/ausschuss/<meeting_id>``; below the group prefix, so
        deleting an account removes the files with the group.
    """
    return f"{group_id}/ausschuss/{meeting_id}"


def committee_file_key(group_id: uuid.UUID, meeting_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of one file of a committee document, original or preview (#592).

    :param group_id: Group of the meeting.
    :param meeting_id: The meeting.
    :param stored_name: Generated name of the file.
    :return: Key ``<group_id>/ausschuss/<meeting_id>/<stored_name>``.
    """
    return f"{committee_meeting_prefix(group_id, meeting_id)}/{stored_name}"


def committee_letter_file_key(group_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of the PDF of a sent letter (#1433).

    :param group_id: Group of the letter.
    :param stored_name: Generated name of the file.
    :return: Key ``<group_id>/ausschuss/letters/<stored_name>``.
    """
    return f"{group_id}/ausschuss/letters/{stored_name}"


def accounting_document_prefix(account_id: uuid.UUID, year: int) -> str:
    """Builds the key prefix of the receipts of the books of an account (#692).

    Below the directory of the account like its exports, the books belong to no group.

    :param account_id: Account that owns the books.
    :param year: Calendar year the receipt is filed under.
    :return: Key ``accounts/<account_id>/accounting/<year>``.
    """
    return f"accounts/{account_id}/accounting/{year}"


def accounting_document_key(account_id: uuid.UUID, year: int, stored_name: str) -> str:
    """Builds the key of one receipt of the books (#692).

    :param account_id: Account that owns the books.
    :param year: Calendar year the receipt is filed under.
    :param stored_name: Generated name of the file.
    :return: Key of the file.
    """
    return f"{accounting_document_prefix(account_id, year)}/{stored_name}"


def accounting_signature_key(account_id: uuid.UUID, stored_name: str) -> str:
    """Builds the key of the signature printed on donation receipts (#700).

    :param account_id: Account that owns the books.
    :param stored_name: Generated name of the file.
    :return: Key ``accounts/<account_id>/accounting/signature/<name>``.
    """
    return f"accounts/{account_id}/accounting/signature/{stored_name}"
