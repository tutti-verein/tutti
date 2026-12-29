# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for receipts and proposals of the books, their export and deletion (#692)."""

import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books, make_books
from tests.factories import make_user
from tests.helpers import count_queries
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_deletion import ACCOUNTING_MODELS, delete_account
from tutti.groups.accounts import create_account
from tutti.groups.retention import set_lifted
from tutti.groups.table_export import ExportTable
from tutti.models import (
    AccountingDocument,
    AccountingProposal,
    AccountState,
    EntryDirection,
    FiscalYearStatus,
    ProposalStatus,
    QuotaMetric,
)
from tutti.models.base import Base
from tutti.modules.buchhaltung.documents import (
    DocumentValues,
    delete_document,
    document_file_key,
    keep_sources,
    link_document,
    list_documents,
    move_sources,
    refer_to_document,
    store_document,
    unlink_document,
)
from tutti.modules.buchhaltung.entries import delete_draft
from tutti.modules.buchhaltung.errors import AccountingError, EntryConflictError
from tutti.modules.buchhaltung.proposals import ProposalLine, ProposalValues, propose, withdraw
from tutti.modules.buchhaltung.table_export import TABLE_SCHEMAS, accounting_tables
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current

SOURCE = "other/receipt.pdf"


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates the books of a club that has an account of its own.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The books.
    """
    owner = make_user(db_session, "Olivia")
    account = create_account(db_session, "Musikverein", [owner])
    return make_books(db_session, settings, account=account)


def used(books: Books) -> int:
    """Reads the storage counter of the club and checks it against what really exists.

    :param books: The books.
    :return: Bytes.
    """
    books.db.flush()
    books_id = books.group.books_id
    counted = current(books.db, books_id, QuotaMetric.STORAGE)
    assert counted == storage_total(books.db, file_store(books.settings), books_id)
    return counted


def source_document(books: Books) -> AccountingDocument:
    """Writes a file of another module and takes it into the books.

    :param books: The books.
    :return: The receipt that refers to the file.
    """
    file_store(books.settings).write_bytes(SOURCE, PDF)
    return refer_to_document(
        books.db, books.settings, books.group, SOURCE, "rechnung.pdf", DocumentValues()
    )


# --- receipts


def test_a_receipt_is_stored_below_the_account_and_counted(books: Books) -> None:
    """Key, checksum and the storage counter; an unused receipt can be deleted with its file."""
    document = books.document(document_date=date(2026, 5, 4), amount=Decimal("25.00"))
    books_id = books.group.books_id
    assert document.storage_key.startswith(f"accounts/{books_id}/accounting/2026/")
    assert (document.size, len(document.sha256)) == (len(PDF), 64)
    assert used(books) == len(PDF)
    books.db.commit()
    key = document.storage_key

    delete_document(books.db, books.settings, books.group, document)
    assert file_store(books.settings).size(key) == len(PDF)  # only gone after the commit
    books.db.commit()

    assert file_store(books.settings).size(key) is None
    assert used(books) == 0


def test_only_pdf_and_pictures_are_receipts(books: Books) -> None:
    """The content decides, not the name."""
    with pytest.raises(AccountingError, match="PDF, JPEG und PNG"):
        store_document(
            books.db,
            books.settings,
            books.group,
            io.BytesIO(b"<script>"),
            "rechnung.pdf",
            DocumentValues(),
        )


def test_a_receipt_of_a_booked_entry_cannot_be_deleted(books: Books) -> None:
    """One of a draft can; the entry then has no receipt."""
    document, other = books.document(), books.document("zweite.pdf")
    entry, draft = books.booked(), books.draft()
    link_document(books.db, books.group, entry, document)
    link_document(books.db, books.group, entry, document)  # twice changes nothing
    link_document(books.db, books.group, draft, other)
    books.db.commit()

    with pytest.raises(AccountingError, match="bleibt erhalten") as error:
        delete_document(books.db, books.settings, books.group, document)
    assert error.value.status == 409
    delete_document(books.db, books.settings, books.group, other)
    books.db.commit()
    books.db.expire_all()
    assert [row.id for row in entry.documents] == [document.id]
    assert draft.documents == []

    unlink_document(books.db, books.group, entry, document)
    delete_document(books.db, books.settings, books.group, document)
    books.db.commit()


def test_one_receipt_may_cover_two_entries_and_outlives_a_draft(books: Books) -> None:
    """Deleting a draft removes the link, not the receipt."""
    document = books.document()
    entry, draft = books.booked("10.00"), books.draft("15.00")
    for target in (entry, draft):
        link_document(books.db, books.group, target, document)
    delete_draft(books.db, books.group, draft)
    books.db.commit()

    assert books.db.get(AccountingDocument, document.id) is not None


def test_an_entry_has_only_so_many_receipts(books: Books, monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit of the form holds for receipts linked one by one as well."""
    monkeypatch.setattr("tutti.modules.buchhaltung.documents.MAX_DOCUMENTS", 1)
    first, second, entry = books.document(), books.document("zweite.pdf"), books.draft()
    link_document(books.db, books.group, entry, first)
    link_document(books.db, books.group, entry, first)
    with pytest.raises(AccountingError, match="höchstens"):
        link_document(books.db, books.group, entry, second)


def test_huge_numbers_find_no_receipt(books: Books) -> None:
    """More than the column can hold is no amount, but no error either."""
    books.document()
    assert list_documents(books.db, books.group.books_id, text="1e200000").rows == []


def test_the_receipts_of_a_closed_year_stay_as_they_are(books: Books) -> None:
    """Neither adding nor removing one is possible once the year is closed."""
    document, late = books.document(), books.document("spaet.pdf")
    entry = books.booked()
    version = entry.version
    link_document(books.db, books.group, entry, document)
    assert entry.version == version + 1
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()

    with pytest.raises(AccountingError, match="abgeschlossen"):
        unlink_document(books.db, books.group, entry, document)
    with pytest.raises(AccountingError, match="abgeschlossen"):
        link_document(books.db, books.group, entry, late)


def test_nobody_changes_the_books_of_another_club(
    books: Books, db_session: Session, settings: Settings
) -> None:
    """An entry of another club counts as gone, its receipts as unknown."""
    other = make_books(
        db_session,
        settings,
        "fremd",
        create_account(db_session, "Fremd", [make_user(db_session, "Frida")]),
    )
    entry, document = other.booked(), other.document()

    with pytest.raises(EntryConflictError):
        link_document(books.db, books.group, entry, books.document())
    with pytest.raises(AccountingError, match="gibt es nicht"):
        link_document(books.db, books.group, books.booked(), document)


def test_a_missing_file_does_not_stop_the_other_module(books: Books) -> None:
    """The module can still delete its object, the receipt keeps its data."""
    document = source_document(books)
    link_document(books.db, books.group, books.booked(), document)
    file_store(books.settings).delete(SOURCE)

    assert keep_sources(books.db, books.settings, [SOURCE]) == 0
    assert document.sha256


def test_a_file_of_another_module_is_named_not_copied(books: Books) -> None:
    """It is not counted twice, and naming it again gives the same receipt."""
    document = source_document(books)

    assert (document.storage_key, document_file_key(document)) == (None, SOURCE)
    assert source_document(books).id == document.id
    assert used(books) == 0
    with pytest.raises(AccountingError, match="nicht mehr"):
        refer_to_document(
            books.db, books.settings, books.group, "other/gone.pdf", "x.pdf", DocumentValues()
        )


def test_the_books_keep_a_used_file_when_its_module_deletes_it(books: Books) -> None:
    """The file moves into the store of the books and counts there."""
    document = source_document(books)
    link_document(books.db, books.group, books.booked(), document)

    assert keep_sources(books.db, books.settings, [SOURCE]) == 1
    books.db.commit()
    file_store(books.settings).delete(SOURCE)

    assert document.source_storage_key is None
    assert document.storage_key.endswith(".pdf")
    assert file_store(books.settings).size(document.storage_key) == len(PDF)
    assert used(books) == len(PDF)


def test_an_unused_file_goes_with_its_module(books: Books) -> None:
    """Only a proposal knew the receipt, so nothing is kept."""
    document = source_document(books)
    proposal = propose(
        books.db,
        books.group,
        "noten.score_set",
        uuid.uuid4(),
        ProposalValues(EntryDirection.OUT, Decimal("5.00"), document=document),
    )

    assert keep_sources(books.db, books.settings, [SOURCE, ""]) == 0
    books.db.commit()

    assert proposal.document_id is None
    assert books.db.scalar(select(func.count()).select_from(AccountingDocument)) == 0


def test_a_moved_file_is_followed(books: Books) -> None:
    """The other module stores the file under a new key."""
    document = source_document(books)

    move_sources(books.db, {SOURCE: "other/new.pdf"})
    books.db.refresh(document)

    assert document_file_key(document) == "other/new.pdf"


# --- proposals


def test_a_proposal_follows_its_source_until_it_is_accepted(books: Books) -> None:
    """Afterwards a change only marks it; a rejected one stays rejected."""
    source_id = uuid.uuid4()

    def send(amount: str) -> AccountingProposal:
        """Proposes the purchase again with another amount.

        :param amount: Amount.
        :return: The proposal.
        """
        return propose(
            books.db,
            books.group,
            "noten.score_set",
            source_id,
            ProposalValues(EntryDirection.OUT, Decimal(amount)),
        )

    first = send("50.00")
    assert send("60.00").id == first.id
    assert (first.status, first.amount) == (ProposalStatus.OPEN, Decimal("60.00"))

    first.status = ProposalStatus.ACCEPTED
    assert send("60.00").status == ProposalStatus.ACCEPTED
    assert send("61.00").status == ProposalStatus.CHANGED

    first.status = ProposalStatus.REJECTED
    assert send("62.00").status == ProposalStatus.REJECTED


def test_a_proposal_is_split_like_a_cash_desk(books: Books) -> None:
    """Food and drinks of a festival arrive as two lines that must add up."""
    lines = (
        ProposalLine(Decimal("70.00"), "Speisen", books.ledger("42051").id),
        ProposalLine(Decimal("30.00"), "Getränke", books.ledger("42052").id),
    )
    values = ProposalValues(EntryDirection.IN, Decimal("100.00"), lines=lines)
    proposal = propose(books.db, books.group, "buchhaltung.desk", uuid.uuid4(), values)

    assert [line.text for line in proposal.lines] == ["Speisen", "Getränke"]
    with pytest.raises(AccountingError, match="Aufteilung"):
        propose(
            books.db,
            books.group,
            "buchhaltung.desk",
            uuid.uuid4(),
            ProposalValues(EntryDirection.IN, Decimal("99.00"), lines=lines),
        )


def test_a_proposal_only_names_accounts_of_its_club(
    books: Books, db_session: Session, settings: Settings
) -> None:
    """A ledger account or cost center of another club is refused."""
    other = make_books(
        db_session,
        settings,
        "fremd",
        create_account(db_session, "Fremd", [make_user(db_session, "Frida")]),
    )
    for line in (
        ProposalLine(Decimal("5.00"), ledger_account_id=other.ledger("68200").id),
        ProposalLine(Decimal("5.00"), cost_center_id=other.festival.id),
    ):
        with pytest.raises(AccountingError, match="gibt es nicht"):
            propose(
                books.db,
                books.group,
                "noten.score_set",
                uuid.uuid4(),
                ProposalValues(EntryDirection.OUT, Decimal("5.00"), lines=(line,)),
            )


def test_the_proposal_of_a_deleted_draft_is_open_again(books: Books) -> None:
    """Otherwise the purchase would never be booked."""
    draft = books.draft()
    values = ProposalValues(EntryDirection.OUT, Decimal("5.00"))
    proposal = propose(books.db, books.group, "test.source", uuid.uuid4(), values)
    proposal.status, proposal.entry_id = ProposalStatus.ACCEPTED, draft.id
    books.db.flush()

    delete_draft(books.db, books.group, draft)

    assert (proposal.status, proposal.entry_id) == (ProposalStatus.OPEN, None)


def test_a_withdrawn_proposal_goes_unless_it_was_accepted(books: Books) -> None:
    """The books stay as they are when the source of an entry is deleted."""
    kind, group = "noten.score_set", books.group
    values = ProposalValues(EntryDirection.OUT, Decimal("5.00"))
    open_id, accepted_id = uuid.uuid4(), uuid.uuid4()
    propose(books.db, group, kind, open_id, values)
    accepted = propose(books.db, group, kind, accepted_id, values)
    accepted.status = ProposalStatus.ACCEPTED

    for source_id in (open_id, accepted_id, uuid.uuid4()):
        withdraw(books.db, group.books_id, kind, source_id)

    left = books.db.scalars(select(AccountingProposal)).all()
    assert [(row.source_id, row.status) for row in left] == [(accepted_id, ProposalStatus.CHANGED)]


# --- export and deletion


def filled(books: Books) -> None:
    """Adds an entry with a receipt and a proposal to the books.

    :param books: The books.
    """
    document = books.document("trachten.pdf")
    entry = books.booked(
        "25.00", books.line("68501", "25.00", cost_center_id=books.festival.id), text="Hemden"
    )
    link_document(books.db, books.group, entry, document)
    propose(
        books.db,
        books.group,
        "noten.score_set",
        uuid.uuid4(),
        ProposalValues(
            EntryDirection.OUT,
            Decimal("5.00"),
            document=document,
            lines=(ProposalLine(Decimal("5.00"), "Noten", books.ledger("68200").id),),
        ),
    )
    books.db.commit()


def by_name(books: Books) -> dict[str, ExportTable]:
    """Exports the books.

    :param books: The books.
    :return: Tables by name.
    """
    return {table.name: table for table in accounting_tables(books.db, books.group).tables}


def test_the_export_holds_every_table_of_the_books(books: Books) -> None:
    """Every model has a schema and every readable column of it is exported or left out by name."""
    exported = {schema.name: {column.key for column in schema.columns} for schema in TABLE_SCHEMAS}
    # Sync numbers, the keys in the file store, the encrypted IBAN and a checksum of other columns,
    # see the head of the module
    left_out = {
        "account_id",
        "books_id",
        "change_seq",
        "storage_key",
        "source_storage_key",
        "iban_token",
    }
    left_out |= {"fingerprint", "signature_key"}

    tables = {t.name: t for t in Base.metadata.sorted_tables if t.name.startswith("accounting_")}
    # What the apps have to forget is no data of the club (#706)
    # The main books of a club are its account, they have nothing of their own (#1388)
    del tables["accounting_books"]
    del tables["accounting_sync_deletions"]
    # Only its member sees a draft, so it is none of the club's data either (#707)
    del tables["accounting_expense_drafts"]
    assert set(exported) == set(tables)
    for name, table in tables.items():
        assert {column.name for column in table.columns} - left_out <= exported[name], name


def test_the_export_names_what_the_ids_refer_to(books: Books) -> None:
    """Numbers and names stand beside the ids, the receipt is in the archive under its path."""
    filled(books)
    tables = by_name(books)

    line = tables["accounting_entry_lines"].rows[0]
    assert (line["entry_number"], line["ledger_account_name"], line["cost_center_code"]) == (
        "2026-0001",
        "Uniformen und Kleidung",
        "FEST",
    )
    document = tables["accounting_documents"].rows[0]
    files = accounting_tables(books.db, books.group).files
    assert [file.path for file in files] == [document["file"]]
    assert files[0].path.endswith("trachten.pdf")
    assert tables["accounting_proposal_lines"].rows[0]["ledger_account_number"] == "68200"


def test_the_export_does_not_ask_more_for_more_entries(books: Books) -> None:
    """The number of queries stays the same with ten times the entries."""
    filled(books)
    books.db.expunge_all()
    books.group = books.db.merge(books.group)
    with count_queries(books.db.connection()) as few:
        by_name(books)
    books.year = books.db.merge(books.year)
    books.bank = books.db.merge(books.bank)
    for _index in range(10):
        books.booked()
    books.db.commit()
    books.db.expunge_all()
    books.group = books.db.merge(books.group)
    with count_queries(books.db.connection()) as many:
        by_name(books)

    assert len(many) == len(few)


def test_deleting_an_account_removes_only_its_books(
    books: Books, db_session: Session, settings: Settings
) -> None:
    """All rows and receipts go, the books of another club stay."""
    filled(books)
    entry = books.booked()
    reversal = books.booked()
    reversal.reversal_of_id = entry.id
    other = make_books(
        db_session,
        settings,
        "bleibt",
        create_account(db_session, "Bleibt", [make_user(db_session, "Bea")]),
    )
    filled(other)
    books_id, other_id = books.group.books_id, other.group.books_id
    account = db_session.get_one(type(books.group.account), books_id)
    account.state = AccountState.DELETION
    set_lifted(db_session, account, True, account.name)
    db_session.commit()

    delete_account(db_session, settings, account, "Musikverein")

    for model in ACCOUNTING_MODELS:
        counts = [
            db_session.scalar(
                select(func.count()).select_from(model).where(model.account_id == owner)
            )
            for owner in (books_id, other_id)
        ]
        assert counts[0] == 0, model
    store = file_store(settings)
    left = db_session.scalars(select(AccountingDocument.storage_key)).all()
    assert [store.size(key) for key in left] == [len(PDF)]


def test_every_table_of_the_books_is_deleted_with_the_account() -> None:
    """The tables have no cascade, so a new one must be named in ``ACCOUNTING_MODELS``."""
    tables = {t.name for t in Base.metadata.sorted_tables if t.name.startswith("accounting_")}

    assert {model.__tablename__ for model in ACCOUNTING_MODELS} == tables
