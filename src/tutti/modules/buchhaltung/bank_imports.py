# SPDX-License-Identifier: AGPL-3.0-or-later
"""Uploading a statement of the bank: file, transactions, duplicates, balances (#696).

A statement belongs to one money account that is no cash box. Its file is kept as a receipt of
kind ``bank_statement``. Statements overlap and the same days come as CAMT and as CSV, so every
transaction is compared with the ones that are there: each known one is taken at most once, so two
equal payments of the same day stay two. What the new file knows better (reference, name) is added
to the known row.

**The IBAN** of the other side is stored encrypted, only with ``DATA_ENCRYPTION_KEY``; without the
key the import works and only keeps the hint of country and last digits. Nothing of a file is
logged. The functions flush but never commit.
"""

import hashlib
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from tutti import data_crypto
from tutti.config import Settings
from tutti.db import read_again
from tutti.error_codes import coded
from tutti.filestore import file_store
from tutti.i18n import _, format_day
from tutti.iban import iban_hint
from tutti.models import (
    AccountingBankImport,
    AccountingBankLink,
    AccountingBankTransaction,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntryDocument,
    AccountingMoneyAccount,
    AccountingProposal,
    BankFileFormat,
    BankTransactionStatus,
    Group,
    MoneyAccountKind,
    User,
)
from tutti.modules.buchhaltung import documents
from tutti.modules.buchhaltung.bank_camt import read_camt
from tutti.modules.buchhaltung.bank_csv import CsvMapping, check_mapping, read_csv
from tutti.modules.buchhaltung.bank_files import (
    MAX_FILE_BYTES,
    BankTransaction,
    Statement,
    comparable,
    file_error,
    fingerprint,
)
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.money_accounts import find_money_account
from tutti.modules.buchhaltung.setup import MAX_AMOUNT, lock_books
from tutti.modules.buchhaltung.tax import ZERO

PAGE_SIZE = 50
# A reference may come back years later; the day of the same transaction differs a little at most
REFERENCE_DAYS = 5


# ---- the file ------------------------------------------------------------------------------


def file_suffix(content: bytes) -> str:
    """Finds out what a file is from its first bytes.

    :param content: The file.
    :return: ``xml``, ``zip`` or ``csv``.
    :raises AccountingError: When it is empty, too large or surely something else.
    """
    if not content:
        raise file_error(_("Die Datei ist leer."))
    if len(content) > MAX_FILE_BYTES:
        raise file_error(_("Die Datei ist zu groß (höchstens 10 MB)."))
    if content.startswith(b"%PDF"):
        raise file_error(
            _(
                "Ein PDF lässt sich nicht einlesen. Lade den Auszug bei der Bank als CAMT.053 "
                "(XML oder ZIP) oder als CSV herunter."
            )
        )
    if content.startswith(b"PK"):
        return "zip"
    if content.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        return "xml"
    if b"\x00" in content[:1000] and not content.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise file_error(_("Tutti liest Kontoauszüge als CAMT.053 (XML oder ZIP) und als CSV."))
    return "csv"


def _own_iban(settings: Settings, money: AccountingMoneyAccount) -> str:
    """Reads the IBAN of a money account, to notice the statement of another one.

    :param settings: Settings of the app with the key for the bank data.
    :param money: The money account.
    :return: The IBAN, empty when there is none or the server has no fitting key.
    """
    if not money.iban_token:
        return ""
    try:
        return data_crypto.decrypt(settings, money.iban_token)
    except data_crypto.DataLockedError:
        return ""


def importable(money: AccountingMoneyAccount) -> bool:
    """Tells whether a money account has statements.

    :param money: The money account.
    :return: ``False`` for a cash box, which is counted instead.
    """
    return money.kind != MoneyAccountKind.CASH


def _read(
    settings: Settings, money: AccountingMoneyAccount, content: bytes, mapping: CsvMapping | None
) -> Statement:
    """Reads the file of a money account.

    :param settings: Settings of the app.
    :param money: The money account.
    :param content: The file.
    :param mapping: Columns of a CSV file, ``None`` takes those of the money account.
    :return: The statement.
    :raises AccountingError: When it cannot be read.
    """
    own_iban = _own_iban(settings, money)
    if file_suffix(content) == "csv":
        return read_csv(content, mapping or CsvMapping.from_json(money.csv_mapping), own_iban)
    return read_camt(content, own_iban)


def store_file(
    db: Session,
    settings: Settings,
    group: Group,
    content: bytes,
    filename: str | None,
    user: User | None = None,
) -> AccountingDocument:
    """Keeps an uploaded statement whose columns have to be explained first.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Leading group.
    :param content: The file.
    :param filename: Its name.
    :param user: Who uploaded it.
    :return: The receipt; it stays in the inbox when nobody goes on.
    :raises QuotaExceededError: When the storage of the account is full.
    :raises AccountingError: When it is no statement.
    """
    suffix = file_suffix(content)
    kept = documents.waiting_statement(db, group.account_id, hashlib.sha256(content).hexdigest())
    if kept is not None:
        # Uploaded once more because the question about its columns was left
        return kept
    values = documents.DocumentValues(AccountingDocumentKind.BANK_STATEMENT)
    return documents.store_statement(db, settings, group, content, filename, suffix, values, user)


def stored_content(
    db: Session, settings: Settings, account_id: uuid.UUID, document_id: uuid.UUID
) -> tuple[AccountingDocument, bytes]:
    """Reads a statement that was kept by ``store_file``.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param document_id: Id of the receipt.
    :return: The receipt and its file.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is no statement or its file is gone.
    """
    document = documents.find_document(db, account_id, document_id).document
    if document.content_type not in documents.STATEMENT_TYPES.values():
        raise UnknownObjectError
    store = file_store(settings)
    try:
        with store.local_path(documents.document_file_key(document)) as path:
            return document, path.read_bytes()
    except FileNotFoundError as error:
        raise AccountingError(
            _("Die Datei des Belegs gibt es nicht mehr."), 409, api_code="file_damaged"
        ) from error


# ---- duplicates ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Known:
    """A transaction that is there already.

    :param row: The row.
    :param file_format: Format of the file it came from.
    """

    row: AccountingBankTransaction
    file_format: BankFileFormat


def _same_side(row: AccountingBankTransaction, new: BankTransaction) -> bool | None:
    """Compares who is on the other side.

    :param row: Known transaction.
    :param new: Transaction of the file.
    :return: Whether it is the same one, ``None`` when one of the two does not say.
    """
    if row.iban_hint and new.iban:
        return row.iban_hint == iban_hint(new.iban)
    old_name, new_name = comparable(row.counterparty), comparable(new.counterparty)
    if old_name and new_name:
        # Some files cut the name off
        return old_name.startswith(new_name) or new_name.startswith(old_name)
    return None


def _by_reference(known: _Known, new: BankTransaction, _file_format: BankFileFormat) -> bool:
    """Recognises a transaction by the reference of the bank.

    Not every bank gives a reference only once, so somebody else on the other side is another
    transaction.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param _file_format: Format of the file.
    :return: Whether it is the same.
    """
    near = abs((known.row.booked_on - new.booked_on).days) <= REFERENCE_DAYS
    if not new.reference or known.row.reference != new.reference or not near:
        return False
    return _same_side(known.row, new) is not False


def _by_content(known: _Known, new: BankTransaction, file_format: BankFileFormat) -> bool:
    """Recognises a transaction by day, amount, purpose and other side.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param file_format: Format of the file.
    :return: Whether it is the same.
    """
    row = known.row
    if row.fingerprint != new.fingerprint:
        return False
    if known.file_format == file_format and row.reference and new.reference:
        # Both were compared by reference and differ
        return False
    return _same_side(row, new) is not False


def _in_other_format(known: _Known, new: BankTransaction, file_format: BankFileFormat) -> bool:
    """Checks that two transactions of the same day come from different formats.

    The other format writes the purpose differently, so these need the softer tests below.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param file_format: Format of the file.
    :return: Whether they may be compared softly.
    """
    return known.file_format != file_format and known.row.booked_on == new.booked_on


def _by_other_side(known: _Known, new: BankTransaction, file_format: BankFileFormat) -> bool:
    """Recognises a transaction in the other format by who is on the other side.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param file_format: Format of the file.
    :return: Whether it is the same.
    """
    return _in_other_format(known, new, file_format) and _same_side(known.row, new) is True


def _by_part_of_purpose(known: _Known, new: BankTransaction, file_format: BankFileFormat) -> bool:
    """Recognises a transaction in the other format by a purpose that contains the other one.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param file_format: Format of the file.
    :return: Whether it is the same.
    """
    if not _in_other_format(known, new, file_format) or _same_side(known.row, new) is not None:
        return False
    old, fresh = comparable(known.row.purpose), comparable(new.purpose)
    return bool(old and fresh) and (old in fresh or fresh in old)


def _by_silence(known: _Known, new: BankTransaction, file_format: BankFileFormat) -> bool:
    """Recognises a transaction in the other format because one of the two says too little.

    :param known: Known transaction of the same amount.
    :param new: Transaction of the file.
    :param file_format: Format of the file.
    :return: Whether it is the same.
    """
    row = known.row
    if not _in_other_format(known, new, file_format) or _same_side(row, new) is not None:
        return False
    named = (row.counterparty or row.iban_hint) and (new.counterparty or new.iban)
    return not (named and row.purpose and new.purpose)


# From sure to likely: a later test only sees what the earlier ones left over
_TESTS: tuple[Callable[[_Known, BankTransaction, BankFileFormat], bool], ...] = (
    _by_reference,
    _by_content,
    _by_other_side,
    _by_part_of_purpose,
    _by_silence,
)


def _find_known(
    db: Session, money: AccountingMoneyAccount, statement: Statement
) -> dict[int, AccountingBankTransaction]:
    """Finds which transactions of a file are there already.

    :param db: Database session with the books locked.
    :param money: The money account.
    :param statement: The file.
    :return: Known row by position in the file.
    """
    row, margin = AccountingBankTransaction, timedelta(days=REFERENCE_DAYS)
    buckets: dict[Decimal, list[_Known]] = {}
    for found, file_format in db.execute(
        select(row, AccountingBankImport.file_format)
        .join(AccountingBankImport, AccountingBankImport.id == row.import_id)
        .where(
            row.money_account_id == money.id,
            row.booked_on.between(statement.starts_on - margin, statement.ends_on + margin),
        )
        .order_by(row.booked_on, row.created_at, row.position)
    ):
        buckets.setdefault(found.amount, []).append(_Known(found, file_format))
    result: dict[int, AccountingBankTransaction] = {}
    for test in _TESTS:
        for position, new in enumerate(statement.transactions):
            if position in result:
                continue
            bucket = buckets.get(new.amount, [])
            for index, known in enumerate(bucket):
                if test(known, new, statement.file_format):
                    result[position] = bucket.pop(index).row
                    break
    return result


def _other_side(settings: Settings, new: BankTransaction) -> dict[str, str]:
    """Prepares the IBAN of the other side for the database.

    :param settings: Settings of the app with the key for the bank data.
    :param new: Transaction of the file.
    :return: Values of the columns, both empty without an IBAN.
    """
    if not new.iban:
        return {"iban_token": "", "iban_hint": ""}
    token = data_crypto.encrypt(settings, new.iban) if data_crypto.available(settings) else ""
    return {"iban_token": token, "iban_hint": iban_hint(new.iban)}


def _complete(settings: Settings, row: AccountingBankTransaction, new: BankTransaction) -> None:
    """Adds to a known transaction what only the new file says.

    :param settings: Settings of the app.
    :param row: The known one.
    :param new: The same transaction in the file.
    """
    for name in ("reference", "payment_reference", "counterparty", "booking_text"):
        if not getattr(row, name) and getattr(new, name):
            setattr(row, name, getattr(new, name))
    if not row.purpose and new.purpose:
        row.purpose = new.purpose
        row.fingerprint = fingerprint(row.booked_on, row.amount, row.purpose)
    row.value_date = row.value_date or new.value_date
    row.fee = row.fee or new.fee
    if new.iban and not row.iban_token:
        for name, value in _other_side(settings, new).items():
            setattr(row, name, value)


# ---- import --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportRow:
    """An import with what depends on its transactions.

    :param bank_import: The import.
    :param open_count: Transactions first seen in it that are in no entry yet.
    :param assigned_count: Transactions first seen in it that are assigned; then it stays.
    :param expense_count: Expense claims of members that its transactions have reimbursed.
    """

    bank_import: AccountingBankImport
    open_count: int
    assigned_count: int
    expense_count: int = 0

    @property
    def gap(self) -> Decimal | None:
        """Compares the balances of the file with its own transactions.

        :return: What is missing between opening and closing balance, ``None`` when the file names
            none; anything but zero means that the file is not complete.
        """
        row = self.bank_import
        if row.opening_balance is None or row.closing_balance is None:
            return None
        return row.closing_balance - row.opening_balance - row.turnover


def _check_money(
    db: Session, account_id: uuid.UUID, money_account_id: uuid.UUID
) -> AccountingMoneyAccount:
    """Loads the money account a statement is for.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: Its id.
    :return: The money account.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a cash box or an archived one.
    """
    money = find_money_account(db, account_id, money_account_id).money
    # Checked a second time once the books are locked, and by then it may have been archived
    read_again(db, money)
    if not importable(money):
        raise AccountingError(_("Eine Barkasse hat keinen Kontoauszug."), field="money_account_id")
    if money.archived:
        raise coded(
            AccountingError(
                _("Das Geldkonto „%(name)s“ ist archiviert.") % {"name": money.name},
                field="money_account_id",
            ),
            "archived",
        )
    return money


def import_statement(
    db: Session,
    settings: Settings,
    group: Group,
    money_account_id: uuid.UUID,
    content: bytes,
    filename: str | None = None,
    user: User | None = None,
    document: AccountingDocument | None = None,
) -> AccountingBankImport:
    """Imports a statement into a money account.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Leading group.
    :param money_account_id: The money account.
    :param content: The file.
    :param filename: Its name.
    :param user: Who uploads it.
    :param document: The receipt when the file is kept already, see ``store_file``.
    :return: The import, flushed.
    :raises UnknownObjectError: When the club has no such money account.
    :raises UnknownColumnsError: For a CSV file whose columns nobody has explained.
    :raises QuotaExceededError: When the storage of the account is full.
    :raises AccountingError: When the file cannot be read, belongs to another account or was
        imported already.
    """
    account_id = group.account_id
    # Before the lock: reading a year of statements takes a moment
    statement = _read(settings, _check_money(db, account_id, money_account_id), content, None)
    lock_books(db, account_id)
    money = _check_money(db, account_id, money_account_id)
    sha256 = hashlib.sha256(content).hexdigest()
    same = and_(
        AccountingBankImport.money_account_id == money.id, AccountingDocument.sha256 == sha256
    )
    if document is not None:
        # Somebody else may have explained the kept file meanwhile, also for another account
        same = or_(same, AccountingBankImport.document_id == document.id)
    earlier = db.scalar(
        select(AccountingBankImport.id)
        .join(AccountingDocument, AccountingDocument.id == AccountingBankImport.document_id)
        .where(same)
        .limit(1)
    )
    if earlier is not None:
        raise AccountingError(
            _("Diese Datei wurde schon eingelesen."), 409, "file", api_code="already_exists"
        )
    turnover = sum((row.amount for row in statement.transactions), ZERO)
    if any(
        abs(value or ZERO) > MAX_AMOUNT
        for value in (turnover, statement.opening, statement.closing)
    ):
        raise file_error(_("Ein Betrag in der Datei ist ungültig oder zu groß."))
    if document is None:
        values = documents.DocumentValues(
            AccountingDocumentKind.BANK_STATEMENT, statement.ends_on, None, money.name
        )
        document = documents.store_statement(
            db, settings, group, content, filename, file_suffix(content), values, user
        )
    elif not documents.is_locked(db, document):
        document.document_date, document.issuer = statement.ends_on, money.name
    known = _find_known(db, money, statement)
    row = AccountingBankImport(
        id=uuid.uuid4(),
        account_id=account_id,
        money_account_id=money.id,
        document_id=document.id,
        file_format=statement.file_format,
        starts_on=statement.starts_on,
        ends_on=statement.ends_on,
        opening_balance=statement.opening,
        closing_balance=statement.closing,
        turnover=turnover,
        transaction_count=len(statement.transactions),
        duplicate_count=len(known),
        ignored_count=statement.ignored,
        created_by_id=user.id if user else None,
    )
    db.add(row)
    db.flush()
    added, named = [], []
    for position, new in enumerate(statement.transactions):
        if position in known:
            nameless = not known[position].payment_reference
            _complete(settings, known[position], new)
            if nameless and known[position].payment_reference:
                # Only now it says which payment file it was
                named.append(known[position])
            continue
        added.append(
            AccountingBankTransaction(
                account_id=account_id,
                money_account_id=money.id,
                import_id=row.id,
                position=position,
                booked_on=new.booked_on,
                value_date=new.value_date,
                amount=new.amount,
                fee=new.fee,
                counterparty=new.counterparty,
                purpose=new.purpose,
                booking_text=new.booking_text,
                reference=new.reference,
                payment_reference=new.payment_reference,
                fingerprint=new.fingerprint,
                status=BankTransactionStatus.OPEN,
                **_other_side(settings, new),
            )
        )
    db.add_all(added)
    db.flush()
    # Here, because the claims are booked by what builds on this file
    from tutti.modules.buchhaltung.expense_payments import settle

    settle(db, settings, group, money.id, [*added, *named], user)
    return row


def import_stored(
    db: Session,
    settings: Settings,
    group: Group,
    money_account_id: uuid.UUID,
    document_id: uuid.UUID,
    mapping: CsvMapping,
    user: User | None = None,
) -> AccountingBankImport:
    """Imports a kept file after somebody has explained its columns, and remembers them.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Leading group.
    :param money_account_id: The money account.
    :param document_id: Receipt of ``store_file``.
    :param mapping: What the columns mean.
    :param user: Who imports it.
    :return: The import, flushed.
    :raises UnknownObjectError: When the club has no such money account or statement.
    :raises AccountingError: When mapping or file do not work.
    """
    document, content = stored_content(db, settings, group.account_id, document_id)
    set_csv_mapping(db, group.account_id, money_account_id, mapping)
    return import_statement(
        db, settings, group, money_account_id, content, user=user, document=document
    )


def set_csv_mapping(
    db: Session, account_id: uuid.UUID, money_account_id: uuid.UUID, mapping: CsvMapping | None
) -> AccountingMoneyAccount:
    """Remembers what the columns of the CSV files of a money account mean.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: The money account.
    :param mapping: The mapping, ``None`` forgets it.
    :return: The money account, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When a needed column is missing.
    """
    lock_books(db, account_id)
    money = find_money_account(db, account_id, money_account_id).money
    money.csv_mapping = check_mapping(mapping).to_json() if mapping else None
    db.flush()
    return money


# ---- list, delete --------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportPage:
    """One page of the imports.

    :param rows: Imports, the newest first.
    :param total: Number of all.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[ImportRow]
    total: int
    page: int
    pages: int


def _import_rows(db: Session, imports: Sequence[AccountingBankImport]) -> list[ImportRow]:
    """Counts the transactions of imports and the expense claims they paid, a query each.

    :param db: Database session.
    :param imports: The imports.
    :return: The rows in the same order.
    """
    row = AccountingBankTransaction
    is_open = row.status == BankTransactionStatus.OPEN
    counts = {
        import_id: (waiting, assigned)
        for import_id, waiting, assigned in db.execute(
            select(row.import_id, func.count().filter(is_open), func.count().filter(~is_open))
            .where(row.import_id.in_([each.id for each in imports]))
            .group_by(row.import_id)
        )
    }
    link, proposal = AccountingBankLink, AccountingProposal
    claims = dict(
        db.execute(
            select(row.import_id, func.count(proposal.id.distinct()))
            .join(link, link.transaction_id == row.id)
            .join(proposal, proposal.entry_id == link.entry_id)
            .where(
                row.import_id.in_([each.id for each in imports]),
                proposal.source_kind == EXPENSE_KIND,
            )
            .group_by(row.import_id)
        )
        .tuples()
        .all()
    )
    return [
        ImportRow(each, *counts.get(each.id, (0, 0)), claims.get(each.id, 0)) for each in imports
    ]


def list_imports(
    db: Session,
    account_id: uuid.UUID,
    money_account_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> ImportPage:
    """Lists the statements that were imported.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: Only of this money account.
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Imports per page.
    :return: The page.
    """
    model = AccountingBankImport
    conditions = [model.account_id == account_id]
    if money_account_id is not None:
        conditions.append(model.money_account_id == money_account_id)
    total = db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(model)
        .where(*conditions)
        .options(joinedload(model.money_account), joinedload(model.document))
        .order_by(model.ends_on.desc(), model.created_at.desc(), model.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return ImportPage(_import_rows(db, rows), total, page, pages)


def find_import(db: Session, account_id: uuid.UUID, import_id: uuid.UUID) -> ImportRow:
    """Loads an import of the club.

    :param db: Database session.
    :param account_id: The account.
    :param import_id: Its id.
    :return: The import.
    :raises UnknownObjectError: When the club has none with this id.
    """
    row = db.get(AccountingBankImport, import_id)
    if row is None or row.account_id != account_id:
        raise UnknownObjectError
    return _import_rows(db, [row])[0]


def _later_import(db: Session, row: AccountingBankImport) -> date | None:
    """Finds a later file that left out transactions because they came with this one.

    A reference is also recognised a few days off, so the periods need not touch.

    :param db: Database session with the books locked.
    :param row: The import.
    :return: Last day of the later file, ``None`` for none.
    """
    other, margin = AccountingBankImport, timedelta(days=REFERENCE_DAYS)
    return db.scalar(
        select(other.ends_on)
        .where(
            other.money_account_id == row.money_account_id,
            other.created_at > row.created_at,
            other.duplicate_count > 0,
            other.starts_on <= row.ends_on + margin,
            other.ends_on >= row.starts_on - margin,
        )
        .order_by(other.created_at.desc())
        .limit(1)
    )


def delete_import(db: Session, settings: Settings, group: Group, import_id: uuid.UUID) -> None:
    """Deletes an import with its transactions and its file, e.g. after choosing the wrong account.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param import_id: The import.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When a transaction is assigned already or a later file relies on it.
    """
    lock_books(db, group.account_id)
    found = find_import(db, group.account_id, import_id)
    row = found.bank_import
    if found.assigned_count:
        raise AccountingError(
            _("Von diesem Auszug sind schon Umsätze zugeordnet. Löse zuerst die Zuordnungen."),
            409,
            api_code="in_use",
        )
    if later := _later_import(db, row):
        raise AccountingError(
            _(
                "Ein später eingelesener Auszug (bis %(day)s) überschneidet sich mit diesem. "
                "Lösche zuerst den späteren."
            )
            % {"day": format_day(later)},
            409,
        )
    document = db.get(AccountingDocument, row.document_id)
    db.delete(row)
    db.flush()
    used = exists().where(AccountingEntryDocument.document_id == document.id)
    if not db.scalar(select(used)):
        documents.delete_document(db, settings, group, document)


def count_open(db: Session, account_id: uuid.UUID) -> int:
    """Counts the transactions that are in no entry yet.

    :param db: Database session.
    :param account_id: The account.
    :return: Their number.
    """
    row = AccountingBankTransaction
    return (
        db.scalar(
            select(func.count())
            .select_from(row)
            .where(row.account_id == account_id, row.status == BankTransactionStatus.OPEN)
        )
        or 0
    )
