# SPDX-License-Identifier: AGPL-3.0-or-later
"""Documents, photos and links of meetings and their items (#592, #599): the one writer.

Built after the documents of projects in the module Organisation (#449) with the same file checks
(``inventar.attachment_files.prepare_file``): uploads are judged by their content, photos are turned
upright and written again without EXIF, documents are PDFs or pictures, every file gets a JPEG
preview. A link is a row with an address and no file (``stored_name`` empty, sizes 0), so lists,
the confidentiality filter and the removal with a meeting treat both alike.

- Reading follows the read permission of the module; a document of a confidential item or one
  flagged confidential itself (the original of a taken-over minute, #603) needs the right for
  confidential items (``visibility.visible_documents``, ``loading.document_in_group``).
- Changing needs ``ausschuss.schreiben`` (checked by the routes) and a meeting that is not closed
  (``signing`` and ``final`` refuse with ``MeetingLocked``).
- Files lie below the group in the file store (``storage.committee_file_key``). New files are
  written before the commit and removed again on a rollback, the files of removed rows go only
  after the commit (``tutti.file_cleanup``). The storage quota books them through the mapper
  events of ``quotas/events.py``, so documents are removed through the session, never with the
  database cascade; an upload is refused when the account is full.
"""

import uuid
from collections.abc import Iterable
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore, file_store
from tutti.i18n import _
from tutti.markdown_text import is_web_link
from tutti.models import (
    AttachmentKind,
    CommitteeDocument,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    Group,
    QuotaMetric,
    User,
)
from tutti.modules.ausschuss.common import (
    MAX_NAME,
    CommitteeError,
    text_or_none,
    writable_meeting,
)
from tutti.modules.inventar.attachment_files import prepare_file
from tutti.purchase import clean_filename
from tutti.quotas.usage import ensure_room
from tutti.storage import committee_file_key

# Documents, photos and links per meeting; offers, lists and photos of a day fit easily
MAX_DOCUMENTS = 200
# Longest address of a link, as in the column
MAX_URL = 2000
# Read size of an upload
CHUNK_BYTES = 1024 * 1024


def file_key(document: CommitteeDocument) -> str:
    """Key of the stored file of a document.

    :param document: The document.
    :return: The key below its group and meeting.
    """
    return committee_file_key(document.group_id, document.meeting_id, document.stored_name)


def preview_key(document: CommitteeDocument) -> str | None:
    """Key of the preview of a document.

    :param document: The document.
    :return: The key, ``None`` without a preview.
    """
    if document.preview_stored_name is None:
        return None
    return committee_file_key(document.group_id, document.meeting_id, document.preview_stored_name)


def forget_meeting_documents(
    db: Session, store: FileStore, meeting_ids: Iterable[uuid.UUID]
) -> None:
    """Removes the documents of meetings about to be deleted, through the session.

    The database cascade would skip the events, so the quota would not get the bytes back. The
    meetings are locked first, an upload committing in between would otherwise be missed. The
    files go after the commit.

    :param db: Database session, the caller commits.
    :param store: The file store.
    :param meeting_ids: The meetings.
    """
    meeting_ids = sorted(set(meeting_ids))
    if not meeting_ids:
        return
    db.execute(
        select(CommitteeMeeting.id)
        .where(CommitteeMeeting.id.in_(meeting_ids))
        .order_by(CommitteeMeeting.id)
        .with_for_update()
    )
    for document in db.scalars(
        select(CommitteeDocument).where(CommitteeDocument.meeting_id.in_(meeting_ids))
    ):
        if not is_link(document):
            delete_after_commit(db, store, [file_key(document), preview_key(document)])
        db.delete(document)
    db.flush()


def read_upload(upload: BinaryIO, settings: Settings) -> bytes:
    """Reads an upload into memory up to ``MAX_UPLOAD_MB``.

    :param upload: Readable binary stream.
    :param settings: Settings with the limit.
    :return: The bytes.
    :raises CommitteeError: when the file is larger than the limit.
    """
    limit = settings.max_upload_mb * 1024 * 1024
    chunks: list[bytes] = []
    size = 0
    while chunk := upload.read(CHUNK_BYTES):
        size += len(chunk)
        if size > limit:
            raise CommitteeError(
                _("Die Datei ist zu groß (höchstens {size} MB).").format(
                    size=settings.max_upload_mb
                ),
                "file",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def is_link(document: CommitteeDocument) -> bool:
    """Tells whether a document is a link without a file.

    :param document: The document.
    :return: ``True`` for a link.
    """
    return document.url is not None


def _lock_for_new_document(
    db: Session, meeting: CommitteeMeeting, item: CommitteeItem | None
) -> CommitteeMeeting:
    """Locks the meeting for a new document and checks the item and the count.

    The group row is locked first, as the flush raises its change number anyway, so parallel
    uploads count one after the other.

    :param db: Database session, the locks hold until the commit.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param item: The item the document belongs to, ``None`` for the meeting itself.
    :return: The locked meeting.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for an item of another meeting or too many documents.
    :raises LookupError: when the meeting was deleted in the meantime.
    """
    db.execute(select(Group.id).where(Group.id == meeting.group_id).with_for_update())
    try:
        locked = writable_meeting(db, meeting.id)
    except NoResultFound:
        raise LookupError(meeting.id) from None
    if item is not None:
        section = db.get(CommitteeSection, item.section_id)
        if section is None or section.meeting_id != locked.id:
            raise CommitteeError(_("Dieser Punkt gehört nicht zur Sitzung."), "item")
    count = db.scalar(
        select(func.count(CommitteeDocument.id)).where(CommitteeDocument.meeting_id == locked.id)
    )
    if count >= MAX_DOCUMENTS:
        raise CommitteeError(
            _("Eine Sitzung hat höchstens {limit} Dokumente, Fotos und Links.").format(
                limit=MAX_DOCUMENTS
            )
        )
    return locked


def add_document(
    db: Session,
    settings: Settings,
    meeting: CommitteeMeeting,
    kind: AttachmentKind,
    content: bytes,
    filename: str | None,
    *,
    item: CommitteeItem | None = None,
    title: str | None = None,
    user: User | None = None,
    check_quota: bool = True,
    confidential: bool = False,
) -> CommitteeDocument:
    """Checks and stores a new document or photo of a meeting or one of its items.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param meeting: The meeting.
    :param kind: Photo (pictures only) or document (PDF or picture).
    :param content: Uploaded bytes (``read_upload``).
    :param filename: Name of the upload.
    :param item: Item of the meeting, loaded with ``loading.item_in_group`` (so a confidential
        item is checked by the caller), ``None`` for a document of the meeting.
    :param title: Title shown instead of the file name.
    :param user: Who uploads it.
    :param check_quota: Refuse when the storage of the account is full.
    :param confidential: Needs ``ausschuss.vertraulich`` to be seen (the caller checks that the
        user holds it); a document of a confidential item is confidential anyway.
    :return: The new document, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for an item of another meeting, too many documents or a long title.
    :raises AttachmentFileError: for a file of the wrong kind or a broken one.
    :raises QuotaExceededError: when the account has used up its storage.
    :raises LookupError: when the meeting was deleted in the meantime.
    """
    clean = text_or_none(title, "title", _("Der Titel"), MAX_NAME)
    locked = _lock_for_new_document(db, meeting, item)
    if check_quota:
        group = db.get(Group, locked.group_id)
        ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    prepared = prepare_file(content, kind)
    store = file_store(settings)
    document = CommitteeDocument(
        id=uuid.uuid4(),
        group_id=locked.group_id,
        meeting_id=locked.id,
        item_id=item.id if item is not None else None,
        kind=kind,
        title=clean,
        filename=clean_filename(filename, prepared.suffix),
        stored_name=f"{uuid.uuid4().hex}{prepared.suffix}",
        preview_stored_name=f"{uuid.uuid4().hex}.jpg" if prepared.preview else None,
        content_type=prepared.content_type,
        size_bytes=len(prepared.content),
        preview_size_bytes=len(prepared.preview or b""),
        sha256=prepared.sha256,
        confidential=confidential,
        created_by_id=user.id if user else None,
    )
    keys = [file_key(document), preview_key(document)]
    delete_after_rollback(db, store, keys)
    store.write_bytes(keys[0], prepared.content)
    if prepared.preview is not None:
        store.write_bytes(keys[1], prepared.preview)
    db.add(document)
    db.flush()
    return document


def add_link(
    db: Session,
    meeting: CommitteeMeeting,
    url: str | None,
    *,
    item: CommitteeItem | None = None,
    title: str | None = None,
    user: User | None = None,
) -> CommitteeDocument:
    """Adds a link to a meeting or one of its items, for lists kept elsewhere (cloud storage).

    :param db: Database session, the caller commits.
    :param meeting: The meeting.
    :param url: Address, ``http`` or ``https`` only.
    :param item: Item of the meeting, ``None`` for the meeting itself.
    :param title: Title shown instead of the address.
    :param user: Who adds it.
    :return: The new link, flushed.
    :raises MeetingLocked: when the minutes are closed.
    :raises CommitteeError: for an empty or unusable address, an item of another meeting or too
        many documents.
    :raises LookupError: when the meeting was deleted in the meantime.
    """
    address = text_or_none(url, "url", _("Der Link"), MAX_URL)
    if address is None:
        raise CommitteeError(_("Bitte einen Link eingeben."), "url")
    if not is_web_link(address):
        raise CommitteeError(_("Der Link muss mit http:// oder https:// beginnen."), "url")
    clean = text_or_none(title, "title", _("Der Titel"), MAX_NAME)
    locked = _lock_for_new_document(db, meeting, item)
    document = CommitteeDocument(
        id=uuid.uuid4(),
        group_id=locked.group_id,
        meeting_id=locked.id,
        item_id=item.id if item is not None else None,
        kind=AttachmentKind.DOCUMENT,
        title=clean,
        url=address,
        filename=clean or address[:255],
        stored_name="",
        content_type="text/uri-list",
        size_bytes=0,
        preview_size_bytes=0,
        sha256="",
        created_by_id=user.id if user else None,
    )
    db.add(document)
    db.flush()
    return document


def delete_document(db: Session, settings: Settings, document: CommitteeDocument) -> None:
    """Removes a document or link; its files go after the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param document: The document, loaded with ``loading.document_in_group``.
    :raises MeetingLocked: when the minutes are closed.
    :raises LookupError: when the meeting was deleted in the meantime.
    """
    try:
        writable_meeting(db, document.meeting_id)
    except NoResultFound:
        raise LookupError(document.meeting_id) from None
    if not is_link(document):
        delete_after_commit(db, file_store(settings), [file_key(document), preview_key(document)])
    db.delete(document)
    db.flush()
