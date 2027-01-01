# SPDX-License-Identifier: AGPL-3.0-or-later
"""Receipts of the books (#692): store, refer to a file of another module, link, protect.

An upload is stored below ``accounts/<account>/accounting/<year>/`` and counts in the storage of
the account. A receipt that already lies in another module (the invoice of a score set, of an item)
is not copied: the row names the key of that file (``source_storage_key``, decision of 22.12.2026).

**A receipt of a booked entry is never lost.** It cannot be deleted here, and a module that removes
its own file is noticed before the commit (``sources.py``, #697): ``keep_sources`` then copies the
file into the store of the books, and
only the reference in the other module disappears. Receipts of drafts are kept the same way, the
draft may be booked tomorrow, and so is the proof of a gift in kind (#1059); only a receipt without
any entry or donation goes with its source.

Nothing here commits. A stored file is removed again when the transaction fails.
"""

import hashlib
import logging
import mimetypes
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import BinaryIO

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.db import read_again
from tutti.error_codes import coded
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore, file_store
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    AccountingBankImport,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingDonation,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingProposal,
    EntryStatus,
    Group,
    QuotaMetric,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import (  # events registers the change numbers
    audit,
    events,  # noqa: F401
)
from tutti.modules.buchhaltung.amount_search import amount_conditions
from tutti.modules.buchhaltung.entries import (
    MAX_DOCUMENTS,
    check_document,
    check_not_reversed,
    check_open,
    lock_entry,
    record,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.history import DOCUMENT_KIND
from tutti.modules.buchhaltung.labels import DOCUMENT_KINDS
from tutti.modules.buchhaltung.setup import clean_amount, lock_books, lock_several
from tutti.purchase import PurchaseError, clean_filename, store_receipt
from tutti.quotas.usage import ensure_room
from tutti.storage import accounting_document_key, accounting_document_prefix

CHUNK_BYTES = 1024 * 1024
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocumentValues:
    """What a user enters for a receipt; the names are those of ``AccountingDocument``."""

    kind: AccountingDocumentKind = AccountingDocumentKind.INVOICE
    document_date: date | None = None
    amount: Decimal | None = None
    issuer: str = ""


def document_file_key(document: AccountingDocument) -> str:
    """Names the file of a receipt, wherever it lies.

    :param document: The receipt.
    :return: Key in the file store.
    """
    return document.storage_key or document.source_storage_key or ""


def _digest(store: FileStore, key: str) -> tuple[str, int]:
    """Computes checksum and size of a stored file.

    :param store: The file store.
    :param key: Key of the file.
    :return: SHA-256 as hex and size in bytes.
    """
    digest, size = hashlib.sha256(), 0
    with store.local_path(key) as path, path.open("rb") as stream:
        while chunk := stream.read(CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _add(
    db: Session, group: Group, document: AccountingDocument, values: DocumentValues
) -> AccountingDocument:
    """Completes a new receipt, saves it and records it.

    :param db: Database session.
    :param group: Leading group.
    :param document: The receipt with its file.
    :param values: What the user entered.
    :return: The receipt, flushed.
    """
    document.kind = values.kind
    document.document_date = values.document_date
    document.amount, document.issuer = _check_values(values)
    db.add(document)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=DOCUMENT_KIND,
        object_id=document.id,
        event="created",
        data={"filename": document.filename},
    )
    db.flush()
    return document


def store_document(
    db: Session,
    settings: Settings,
    group: Group,
    upload: BinaryIO,
    filename: str | None,
    values: DocumentValues,
    user: User | None = None,
) -> AccountingDocument:
    """Stores an upload as a receipt of the books.

    :param db: Database session.
    :param settings: Settings naming the file store and the quotas.
    :param group: Leading group.
    :param upload: Readable stream of the upload.
    :param filename: Name of the upload.
    :param values: What the user entered.
    :param user: Who uploads it.
    :return: The receipt, flushed.
    :raises QuotaExceededError: When the storage of the account is full.
    :raises AccountingError: When the file is empty, too large or no PDF, JPEG or PNG, or a value
        is not allowed.
    """
    check_days(field_error, document_date=values.document_date)
    books_id = group.books_id
    lock_books(db, books_id)
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    year = (values.document_date or today()).year
    try:
        stored = store_receipt(
            upload, filename, settings, accounting_document_prefix(group.account_id, year)
        )
    except PurchaseError as error:
        raise AccountingError(str(error), field=error.field) from error
    store = file_store(settings)
    key = accounting_document_key(group.account_id, year, stored.stored_name)
    delete_after_rollback(db, store, [key])
    sha256, size = _digest(store, key)
    return _add(
        db,
        group,
        AccountingDocument(
            books_id=books_id,
            storage_key=key,
            filename=stored.filename,
            content_type=stored.content_type,
            size=size,
            sha256=sha256,
            uploaded_by_id=user.id if user else None,
        ),
        values,
    )


# Media type and file name ending of a statement; the browser never shows one of them
STATEMENT_TYPES = {
    "xml": "application/xml",
    "zip": "application/zip",
    "csv": "text/csv",
}


def store_statement(
    db: Session,
    settings: Settings,
    group: Group,
    content: bytes,
    filename: str | None,
    suffix: str,
    values: DocumentValues,
    user: User | None = None,
) -> AccountingDocument:
    """Stores a statement of the bank as a receipt (#696).

    :param db: Database session.
    :param settings: Settings naming the file store and the quotas.
    :param group: Leading group.
    :param content: The file, its size is checked by the caller.
    :param filename: Name of the upload.
    :param suffix: Key of ``STATEMENT_TYPES``, from the content.
    :param values: What is known about it.
    :param user: Who uploads it.
    :return: The receipt, flushed.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    books_id = group.books_id
    lock_books(db, books_id)
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    year, store = (values.document_date or today()).year, file_store(settings)
    key = accounting_document_key(group.account_id, year, f"{uuid.uuid4()}.{suffix}")
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, content)
    return _add(
        db,
        group,
        AccountingDocument(
            books_id=books_id,
            storage_key=key,
            filename=clean_filename(filename, f".{suffix}"),
            content_type=STATEMENT_TYPES[suffix],
            size=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            uploaded_by_id=user.id if user else None,
        ),
        values,
    )


def refer_to_document(
    db: Session,
    settings: Settings,
    group: Group,
    source_key: str,
    filename: str,
    values: DocumentValues,
    content_type: str | None = None,
    *,
    books_id: uuid.UUID | None = None,
) -> AccountingDocument:
    """Takes a file of another module into the books without copying it.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param source_key: Key of the file in the store of its module.
    :param filename: Name to show.
    :param values: What is known about the receipt.
    :param content_type: Media type, guessed from the name when left out.
    :param books_id: The books, those of the group when left out.
    :return: The receipt; an existing one for the same file is returned as it is.
    :raises AccountingError: When the file is gone.
    """
    books_id = books_id or group.books_id
    lock_books(db, books_id)
    known = db.scalar(
        select(AccountingDocument).where(
            AccountingDocument.books_id == books_id,
            AccountingDocument.source_storage_key == source_key,
        )
    )
    if known is not None:
        return known
    store = file_store(settings)
    if store.size(source_key) is None:
        raise AccountingError(
            _("Die Datei des Belegs gibt es nicht mehr."), 409, api_code="file_damaged"
        )
    sha256, size = _digest(store, source_key)
    guessed = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return _add(
        db,
        group,
        AccountingDocument(
            books_id=books_id,
            source_storage_key=source_key,
            filename=filename,
            content_type=content_type or guessed,
            size=size,
            sha256=sha256,
        ),
        values,
    )


# ---- list, find, change --------------------------------------------------------------------

PAGE_SIZE = 50
MAX_ISSUER = 200


@dataclass(frozen=True)
class DocumentRow:
    """A receipt with the entries it belongs to.

    :param document: The receipt.
    :param entries: Entries, the oldest first.
    :param bank_import_id: Import of the statement of the bank it is. Without that and without an
        entry it waits in the inbox.
    """

    document: AccountingDocument
    entries: Sequence[AccountingEntry] = ()
    bank_import_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DocumentPage:
    """One page of the receipts.

    :param rows: Receipts, the newest first.
    :param total: Number of matching receipts.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[DocumentRow]
    total: int
    page: int
    pages: int


def _linked() -> ColumnElement[bool]:
    """Builds the condition that a receipt waits for nothing.

    :return: Whether it belongs to an entry, booked or not, or to a proposal of another module, is
        an imported statement or belongs to a thing somebody gave (#700); condition on
        ``AccountingDocument``.
    """
    document = AccountingDocument
    return or_(
        *(
            exists().where(user.document_id == document.id).correlate(document)
            for user in (
                AccountingEntryDocument,
                AccountingBankImport,
                AccountingProposal,
                AccountingDonation,
            )
        )
    )


def with_entries(db: Session, documents: Sequence[AccountingDocument]) -> list[DocumentRow]:
    """Adds the entries and imports to receipts with a query each.

    :param db: Database session.
    :param documents: The receipts.
    :return: The rows in the same order.
    """
    link = AccountingEntryDocument
    found: dict[uuid.UUID, list[AccountingEntry]] = {}
    for document_id, entry in db.execute(
        select(link.document_id, AccountingEntry)
        .join(AccountingEntry, AccountingEntry.id == link.entry_id)
        .where(link.document_id.in_([document.id for document in documents]))
        .options(joinedload(AccountingEntry.fiscal_year))
        .order_by(AccountingEntry.booked_on, AccountingEntry.number, AccountingEntry.id)
    ):
        found.setdefault(document_id, []).append(entry)
    statement = AccountingBankImport
    imports: dict[uuid.UUID, uuid.UUID] = {
        document_id: import_id
        for document_id, import_id in db.execute(
            select(statement.document_id, statement.id).where(
                statement.document_id.in_([document.id for document in documents])
            )
        )
    }
    return [
        DocumentRow(document, found.get(document.id, ()), imports.get(document.id))
        for document in documents
    ]


def list_documents(
    db: Session,
    books_id: uuid.UUID,
    *,
    text: str = "",
    kind: AccountingDocumentKind | None = None,
    unlinked: bool = False,
    damaged: bool = False,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> DocumentPage:
    """Lists the receipts of the club.

    :param db: Database session.
    :param books_id: The books.
    :param text: Part of file name or issuer, or an amount.
    :param kind: Only this kind.
    :param unlinked: Only receipts without an entry, the inbox.
    :param damaged: Only receipts whose file a check found missing or changed.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Receipts per page.
    :return: The page.
    """
    document = AccountingDocument
    conditions = [document.books_id == books_id]
    if text := text.strip():
        found = [
            document.filename.icontains(text, autoescape=True),
            document.issuer.icontains(text, autoescape=True),
        ]
        conditions.append(or_(*found, *amount_conditions(text, document.amount)))
    if kind is not None:
        conditions.append(document.kind == kind)
    if unlinked:
        conditions.append(~_linked())
    if damaged:
        conditions.append(document.file_error_at.is_not(None))
    total = db.scalar(select(func.count()).select_from(document).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(document)
        .where(*conditions)
        .order_by(document.created_at.desc(), document.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return DocumentPage(with_entries(db, rows), total, page, pages)


def count_unlinked(db: Session, books_id: uuid.UUID) -> int:
    """Counts the receipts that wait for an entry.

    :param db: Database session.
    :param books_id: The books.
    :return: Their number.
    """
    return (
        db.scalar(
            select(func.count())
            .select_from(AccountingDocument)
            .where(AccountingDocument.books_id == books_id, ~_linked())
        )
        or 0
    )


def waiting_ids(db: Session, ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Tells which of some receipts wait for an entry, by the rule of the inbox.

    :param db: Database session.
    :param ids: Ids of receipts.
    :return: Those that wait.
    """
    if not ids:
        return set()
    document = AccountingDocument
    return set(db.scalars(select(document.id).where(document.id.in_(ids), ~_linked())))


def find_document(db: Session, books_id: uuid.UUID, document_id: uuid.UUID) -> DocumentRow:
    """Loads a receipt of the club with its entries.

    :param db: Database session.
    :param books_id: The books.
    :param document_id: Its id.
    :return: The receipt.
    :raises UnknownObjectError: When the club has none with this id.
    """
    document = db.get(AccountingDocument, document_id)
    if document is None or document.books_id != books_id:
        raise UnknownObjectError
    return with_entries(db, [document])[0]


def same_file(db: Session, document: AccountingDocument) -> AccountingDocument | None:
    """Finds another receipt with exactly the same file, uploaded twice by mistake.

    :param db: Database session.
    :param document: The receipt.
    :return: The oldest other one, ``None`` for none.
    """
    other = AccountingDocument
    return db.scalar(
        select(other)
        .where(
            other.books_id == document.books_id,
            other.sha256 == document.sha256,
            other.id != document.id,
        )
        .order_by(other.created_at, other.id)
        .limit(1)
    )


def waiting_statement(db: Session, books_id: uuid.UUID, sha256: str) -> AccountingDocument | None:
    """Finds a statement that was uploaded before but never imported.

    :param db: Database session.
    :param books_id: The books.
    :param sha256: Checksum of the file.
    :return: The receipt, ``None`` for none.
    """
    document = AccountingDocument
    return db.scalar(
        select(document)
        .where(
            document.books_id == books_id,
            document.sha256 == sha256,
            document.content_type.in_(STATEMENT_TYPES.values()),
            ~_linked(),
        )
        .limit(1)
    )


def _documents_of(entries: ColumnElement[bool]) -> ColumnElement[bool]:
    """Selects the receipts of some entries.

    :param entries: Condition on ``AccountingEntry``.
    :return: Condition on ``AccountingDocument``.
    """
    link = AccountingEntryDocument
    linked = select(link.document_id).join(AccountingEntry, AccountingEntry.id == link.entry_id)
    return AccountingDocument.id.in_(linked.where(entries))


def read_files(db: Session, settings: Settings, entries: ColumnElement[bool]) -> dict[str, str]:
    """Computes the checksums of receipts before the books are locked, for ``check_files``.

    A year of receipts takes a while to read, and as long as the books are locked nobody of the
    club can enter anything.

    :param db: Database session, only read.
    :param settings: Settings naming the file store.
    :param entries: Condition on ``AccountingEntry``: receipts of which entries.
    :return: Checksum by key of the file; one that is missing is left out.
    """
    document, store = AccountingDocument, file_store(settings)
    # Only the keys: a receipt loaded here would still look the same when the books are locked
    keys = db.scalars(
        select(func.coalesce(document.storage_key, document.source_storage_key))
        .where(_documents_of(entries))
        .distinct()
    ).all()
    found: dict[str, str] = {}
    for key in keys:
        if key:
            with suppress(FileNotFoundError):
                found[key] = _digest(store, key)[0]
    return found


def check_files(
    db: Session,
    settings: Settings,
    entries: ColumnElement[bool],
    read: Mapping[str, str] | None = None,
) -> int:
    """Compares the files of receipts with their checksums and marks the ones that differ.

    :param db: Database session, the caller commits the marks.
    :param settings: Settings naming the file store.
    :param entries: Condition on ``AccountingEntry``: receipts of which entries.
    :param read: Checksums of ``read_files``. Only what is not right by them is read here: a
        receipt that came since, whose file moved or that is damaged.
    :return: How many files are missing or changed.
    """
    store, damaged, known = file_store(settings), 0, read or {}
    for document in db.scalars(
        select(AccountingDocument)
        .where(_documents_of(entries))
        .order_by(AccountingDocument.id)
        .execution_options(populate_existing=True)
    ).all():
        key = document_file_key(document)
        try:
            intact = known.get(key) == document.sha256 or (
                _digest(store, key)[0] == document.sha256
            )
        except FileNotFoundError:
            intact = False
        if not intact:
            damaged += 1
            logger.error("File of the accounting document %s is missing or changed", document.id)
        if intact == (document.file_error_at is not None):
            document.file_error_at = None if intact else utc_now()
    db.flush()
    return damaged


def _check_values(values: DocumentValues) -> tuple[Decimal | None, str]:
    """Checks amount and issuer of a receipt.

    :param values: What the user entered.
    :return: Both cleaned.
    :raises AccountingError: For a bad amount or a name that is too long.
    """
    issuer = values.issuer.strip()
    if len(issuer) > MAX_ISSUER:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": MAX_ISSUER},
            field="issuer",
        )
    amount = None if values.amount is None else clean_amount(values.amount, field="amount")
    return amount, issuer


def update_document(
    db: Session, group: Group, document: AccountingDocument, values: DocumentValues
) -> AccountingDocument:
    """Changes what is known about a receipt; its file never changes.

    :param db: Database session.
    :param group: Leading group.
    :param document: Receipt of the books.
    :param values: All values, also the unchanged ones.
    :return: The receipt, flushed.
    :raises AccountingError: For a bad value or when an entry of the receipt is locked.
    :raises ObjectDeletedError: When somebody else deleted the receipt meanwhile.
    """
    lock_books(db, group.books_id)
    read_again(db, document)
    if is_locked(db, document):
        raise AccountingError(
            _("Dieser Beleg gehört zu einer festgeschriebenen Buchung und bleibt, wie er ist."),
            409,
            api_code="closed",
        )
    amount, issuer = _check_values(values)
    check_days(field_error, document, document_date=values.document_date)
    new = {
        "kind": values.kind,
        "document_date": values.document_date,
        "amount": amount,
        "issuer": issuer,
    }
    changes = {}
    for name, value in new.items():
        old = getattr(document, name)
        if old != value:
            changes[name] = [_shown(name, old), _shown(name, value)]
            setattr(document, name, value)
    db.flush()
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=DOCUMENT_KIND,
            object_id=document.id,
            event="updated",
            data={"changes": changes},
        )
        if db.scalar(select(_entry_of(document.id, AccountingEntry.status == EntryStatus.BOOKED))):
            audit.log(
                db,
                group.books_id,
                "updated",
                DOCUMENT_KIND,
                document.id,
                document.filename,
                {"changes": changes},
            )
        db.flush()
    return document


def _shown(name: str, value: object) -> object:
    """Turns a value into what the history shows.

    :param name: Name of the field.
    :param value: Its value.
    :return: The name of a kind, everything else as it is.
    """
    return str(DOCUMENT_KINDS[value]) if name == "kind" else value


# ---- links to entries ----------------------------------------------------------------------


def link_document(
    db: Session, group: Group, entry: AccountingEntry, document: AccountingDocument
) -> None:
    """Links a receipt to an entry; linking twice changes nothing.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Entry of the books.
    :param document: Receipt of the same account.
    :raises EntryConflictError: When the entry is gone.
    :raises AccountingError: For a receipt of another account, one too many, a locked or reversed
        entry, a reversal or a closed year.
    """
    if document.books_id != group.books_id:
        raise AccountingError(_("Diesen Beleg gibt es nicht."))
    entry = lock_entry(db, group, entry)
    check_open(db, entry)
    check_not_reversed(db, entry)
    if db.get(AccountingEntryDocument, (entry.id, document.id)) is not None:
        return
    link = AccountingEntryDocument
    count = select(func.count()).select_from(link).where(link.entry_id == entry.id)
    if (db.scalar(count) or 0) >= MAX_DOCUMENTS:
        raise coded(
            AccountingError(
                _("Eine Buchung hat höchstens %(max)s Belege.") % {"max": MAX_DOCUMENTS}
            ),
            "limit_reached",
        )
    db.add(
        AccountingEntryDocument(entry_id=entry.id, document_id=document.id, books_id=entry.books_id)
    )
    entry.version += 1
    record(db, group, entry, "updated", {"changes": {"documents": [None, document.filename]}})
    db.flush()


def unlink_document(
    db: Session, group: Group, entry: AccountingEntry, document: AccountingDocument
) -> None:
    """Removes a receipt from an entry; the receipt itself stays.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Entry of the books.
    :param document: The receipt.
    :raises EntryConflictError: When the entry is gone.
    :raises AccountingError: When the entry is locked, reversed or a reversal, its year is closed or
        it is booked and would have neither a receipt nor a reason.
    """
    entry = lock_entry(db, group, entry)
    check_open(db, entry)
    check_not_reversed(db, entry)
    link = db.get(AccountingEntryDocument, (entry.id, document.id))
    if link is None:
        return
    db.delete(link)
    db.flush()
    if entry.status == EntryStatus.BOOKED:
        check_document(db, entry)
    entry.version += 1
    record(db, group, entry, "updated", {"changes": {"documents": [document.filename, None]}})
    db.flush()


def _entry_of(document_id: uuid.UUID, condition: ColumnElement[bool]) -> ColumnElement[bool]:
    """Builds the condition that a receipt belongs to an entry of some kind.

    :param document_id: Id of the receipt.
    :param condition: What the entry has to be.
    :return: ``EXISTS`` clause.
    """
    return exists().where(
        AccountingEntryDocument.document_id == document_id,
        AccountingEntryDocument.entry_id == AccountingEntry.id,
        condition,
    )


def is_locked(db: Session, document: AccountingDocument) -> bool:
    """Checks whether a receipt belongs to a locked entry, then the database refuses any change.

    :param db: Database session with the books locked.
    :param document: The receipt.
    :return: Whether it stays as it is.
    """
    locked = AccountingEntry.locked_at.is_not(None)
    return bool(db.scalar(select(_entry_of(document.id, locked))))


def delete_document(
    db: Session, settings: Settings, group: Group, document: AccountingDocument
) -> None:
    """Deletes a receipt no booked entry needs, with its own file.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param document: Receipt of the books.
    :raises AccountingError: When a booked entry or a donation refers to it or it is an imported
        statement.
    """
    # Locked, so nobody books or links an entry between the check and the deletion
    lock_books(db, group.books_id)
    if db.scalar(select(_entry_of(document.id, AccountingEntry.status == EntryStatus.BOOKED))):
        raise AccountingError(
            _("Dieser Beleg gehört zu einer gebuchten Buchung und bleibt erhalten."),
            409,
            api_code="in_use",
        )
    if db.scalar(select(exists().where(AccountingBankImport.document_id == document.id))):
        raise AccountingError(
            _("Dieser Beleg ist ein eingelesener Kontoauszug. Lösche den Auszug im Bankabgleich."),
            409,
        )
    if db.scalar(select(exists().where(AccountingDonation.document_id == document.id))):
        raise AccountingError(
            _("Dieser Beleg gehört zu einer Sachspende. Entferne ihn zuerst dort."), 409
        )
    for link in db.scalars(
        select(AccountingEntryDocument).where(AccountingEntryDocument.document_id == document.id)
    ):
        db.delete(link)
    for proposal in db.scalars(
        select(AccountingProposal).where(AccountingProposal.document_id == document.id)
    ):
        proposal.document_id = None
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=DOCUMENT_KIND,
        object_id=document.id,
        event="deleted",
        data={"filename": document.filename},
    )
    if document.storage_key:
        delete_after_commit(db, file_store(settings), [document.storage_key])
    db.delete(document)
    db.flush()


# ---- files of other modules ----------------------------------------------------------------


def keep_sources(db: Session, settings: Settings, keys: Iterable[str]) -> int:
    """Saves the receipts another module is about to delete; call it before removing the files.

    A receipt with an entry or a donation in kind it proves gets a copy of the file in the store of
    the books. Any other is deleted, its file goes with the source. A file that is missing already
    is only logged, the other module must be able to clean up.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param keys: Keys of the files that go.
    :return: How many files were copied.
    """
    keys = [key for key in keys if key]
    if not keys:
        return 0
    books = select(AccountingDocument.books_id).where(
        AccountingDocument.source_storage_key.in_(keys)
    )
    lock_several(db, set(db.scalars(books)))
    store, copied = file_store(settings), 0
    for document in db.scalars(
        select(AccountingDocument)
        .where(AccountingDocument.source_storage_key.in_(keys))
        .execution_options(populate_existing=True)
    ).all():
        source = document.source_storage_key
        used = db.scalar(
            select(
                or_(
                    exists().where(AccountingEntryDocument.document_id == document.id),
                    exists().where(AccountingDonation.document_id == document.id),
                )
            )
        )
        if not used:
            for proposal in db.scalars(
                select(AccountingProposal).where(AccountingProposal.document_id == document.id)
            ):
                proposal.document_id = None
            db.flush()
            db.delete(document)
            continue
        suffix = f".{source.rpartition('.')[2]}" if "." in source.rpartition("/")[2] else ""
        year = (document.document_date or document.created_at.date()).year
        key = accounting_document_key(document.account_id, year, f"{uuid.uuid4()}{suffix}")
        delete_after_rollback(db, store, [key])
        try:
            with store.local_path(source) as path:
                store.write_bytes(key, path.read_bytes())
        except FileNotFoundError:
            logger.warning("File of the accounting document %s is missing", document.id)
            continue
        document.storage_key, document.source_storage_key = key, None
        copied += 1
    db.flush()
    return copied


def move_sources(db: Session, moved: dict[str, str]) -> None:
    """Follows files another module stores under a new key, e.g. an item in a new primary group.

    :param db: Database session, the caller commits.
    :param moved: New key by old key.
    """
    for document in db.scalars(
        select(AccountingDocument).where(AccountingDocument.source_storage_key.in_(moved))
    ).all():
        document.source_storage_key = moved[document.source_storage_key or ""]
    db.flush()
