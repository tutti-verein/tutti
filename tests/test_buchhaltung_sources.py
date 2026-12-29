# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for proposals from purchases and repairs of other modules (#697): when one is made, how it
follows its source, what happens to the receipt and what catching up does."""

import io
import threading
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Engine, delete, event, select, update
from sqlalchemy.orm import Session, sessionmaker

from tests.accounting_helpers import DAY, YEAR, Books, make_books, make_lockable_books
from tests.factories import (
    make_committee_meeting,
    make_group,
    make_inventory_item,
    make_project,
    make_score_set,
    make_user,
)
from tests.race_helpers import wait_for_locks
from tests.test_inventar_attachments import DOCUMENT, pdf_bytes
from tutti.accounting_sources.kinds import SourceStatus
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.filestore import file_store
from tutti.groups.account_deletion import ACCOUNTING_MODELS
from tutti.groups.accounts import create_account, move_group
from tutti.groups.retention import allow_deletion
from tutti.models import (
    Account,
    AccountingDocument,
    AccountingEntry,
    AccountingProposal,
    AccountState,
    FiscalYearStatus,
    Group,
    InventoryItem,
    MaintenanceKind,
    MaintenanceStatus,
    Piece,
    PlanningCashLine,
    PlanningCashRegister,
    ProposalStatus,
    ScoreSet,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.ausschuss import documents as meeting_documents
from tutti.modules.buchhaltung import entry_form, locking, proposals, sources, tax
from tutti.modules.buchhaltung import setup as setup_books
from tutti.modules.buchhaltung.bank_matching import create_entry
from tutti.modules.buchhaltung.documents import list_documents
from tutti.modules.buchhaltung.entries import book_entry, delete_draft, documents_of
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.table_export import accounting_tables
from tutti.modules.inventar import attachments as att
from tutti.modules.inventar.maintenance import (
    MaintenanceValues,
    create_record,
    delete_record,
    update_record,
)
from tutti.modules.inventar.service import delete_item
from tutti.modules.inventar.sharing import move_item
from tutti.modules.noten.catalog.service import delete_score_set
from tutti.modules.noten.scores.receipt import remove_receipt, replace_receipt
from tutti.modules.organisation import documents as project_documents

PDF = b"%PDF-1.4\n%%EOF\n"


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books led by the group of the purchases.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The books.
    """
    return make_books(db_session, settings)


def buy(books: Books, group: Group | None = None, cost: str = "120.50") -> ScoreSet:
    """Buys a score set with a receipt.

    :param books: The books.
    :param group: Group that buys it, the leading one when left out.
    :param cost: What it cost.
    :return: The score set, committed.
    """
    score_set = make_score_set(books.db, group or books.group, "Böhmischer Traum")
    score_set.purchase_cost, score_set.purchase_date = Decimal(cost), DAY
    score_set.purchase_shop, score_set.invoice_number = "Musikhaus Beispiel", "RE-4711"
    books.db.commit()
    receive(books, score_set)
    return score_set


def receive(books: Books, score_set: ScoreSet, content: bytes = PDF) -> None:
    """Uploads the receipt of a score set.

    :param books: The books.
    :param score_set: The score set.
    :param content: The file.
    """
    replace_receipt(
        books.db,
        books.settings,
        books.group.books_id,
        score_set,
        io.BytesIO(content),
        "rechnung.pdf",
    )


def proposal_of(books: Books, source: object) -> AccountingProposal | None:
    """Reads the proposal of a source.

    :param books: The books.
    :param source: The source object.
    :return: The proposal, ``None`` without one.
    """
    return books.db.scalar(
        select(AccountingProposal)
        .where(AccountingProposal.source_id == source.id)  # type: ignore[attr-defined]
        .execution_options(populate_existing=True)
    )


def take_over(books: Books, proposal: AccountingProposal, book: bool = True) -> AccountingEntry:
    """Books a proposal the way the page does.

    :param books: The books.
    :param proposal: The proposal.
    :param book: Whether the draft is booked.
    :return: The entry, committed.
    """
    form = entry_form.proposal_form(books.db, proposal)
    form = entry_form.replace(form, money_account_id=str(books.bank.id))
    values = entry_form.read_entry(form)
    entry = create_entry(books.db, books.group, values, None, [], proposal.id)
    if book:
        entry = book_entry(books.db, books.group, entry)
    books.db.commit()
    return entry


def stored(books: Books, document: AccountingDocument) -> bytes:
    """Reads the file of a receipt.

    :param books: The books.
    :param document: The receipt.
    :return: Its content.
    """
    key = document.storage_key or document.source_storage_key
    assert key is not None
    with file_store(books.settings).local_path(key) as path:
        return path.read_bytes()


# ---- when a proposal is made ---------------------------------------------------------------


def test_a_bought_score_set_becomes_a_proposal_with_its_receipt(books: Books) -> None:
    """Saving a purchase proposes an entry with account, cost center, invoice number and receipt."""
    proposal = proposal_of(books, buy(books))
    assert proposal is not None
    assert (proposal.status, proposal.source_kind) == (ProposalStatus.OPEN, "noten.score_set")
    assert (proposal.amount, proposal.occurred_on) == (Decimal("120.50"), DAY)
    assert (proposal.text, proposal.counterparty) == ("Böhmischer Traum", "Musikhaus Beispiel")
    assert proposal.external_reference == "RE-4711"
    [line] = proposal.lines
    assert line.ledger_account_id == books.ledger("68200").id
    assert line.cost_center_id == books.band.id
    document = books.db.get_one(AccountingDocument, proposal.document_id)
    assert document.storage_key is None
    assert stored(books, document) == PDF
    # It waits as a proposal, not a second time in the inbox of the receipts
    assert list_documents(books.db, books.group.books_id, unlinked=True).total == 0


def test_booking_a_proposal_fills_in_everything(books: Books) -> None:
    """The entry has the values of the purchase and the source knows that it is booked."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    assert (entry.text, entry.external_reference) == ("Böhmischer Traum", "RE-4711")
    assert (entry.document_date, entry.booked_on) == (DAY, DAY)
    assert [row.filename for row in documents_of(books.db, entry)] == ["rechnung.pdf"]
    state = sources.states(books.db, books.group.books_id, "noten.score_set", [score_set.id])[
        score_set.id
    ]
    assert state.status == SourceStatus.BOOKED
    assert (state.booked_on, state.number) == (DAY, "2026-0001")


def test_another_group_proposes_with_its_own_cost_center(books: Books) -> None:
    """The purchase of a group that does not lead the books carries that group's cost center."""
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    proposal = proposal_of(books, buy(books, youth))
    assert proposal is not None
    assert proposal.group_id == youth.id
    assert proposal.lines[0].cost_center_id not in (None, books.band.id)


def test_a_club_without_books_gets_no_proposal(db_session: Session, settings: Settings) -> None:
    """Without the bookkeeping saving a purchase does nothing more than before."""
    group = make_group(db_session, "ohne", "Brassband Musterhausen")
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.purchase_cost, score_set.purchase_date = Decimal("10.00"), DAY
    db_session.commit()
    assert db_session.scalar(select(AccountingProposal.id)) is None


@pytest.mark.parametrize(
    ("cost", "day"),
    [("0.00", DAY), ("10.00", None), ("10.00", date(YEAR - 1, 12, 31))],
)
def test_no_proposal_without_amount_or_open_year(books: Books, cost: str, day: date | None) -> None:
    """A purchase that cost nothing, has no day or is older than the books proposes nothing."""
    score_set = make_score_set(books.db, books.group, "Marsch")
    score_set.purchase_cost, score_set.purchase_date = Decimal(cost), day
    books.db.commit()
    assert proposal_of(books, score_set) is None


def test_no_proposal_in_a_closed_year(books: Books) -> None:
    """A purchase in a closed fiscal year can no longer be booked."""
    books.year.status = FiscalYearStatus.CLOSED
    books.db.commit()
    assert proposal_of(books, buy(books)) is None


@pytest.mark.parametrize("reason", ["module", "account"])
def test_no_new_proposal_while_the_books_rest(books: Books, reason: str) -> None:
    """Switched off or read only, the books take no new proposals."""
    if reason == "module":
        rest = [key for key in books.group.enabled_modules if key != "buchhaltung"]
        switch_modules(books.db, books.group, rest)
    else:
        books.group.account.state = AccountState.READ_ONLY
    books.db.commit()
    assert proposal_of(books, buy(books)) is None


def test_an_error_of_the_books_does_not_stop_the_purchase(
    books: Books, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The score set is saved although its proposal fails, the log names the kind."""

    def fail(*_args: object, **_values: object) -> None:
        """Fails as a bug in the bookkeeping would.

        :raises RuntimeError: Always.
        """
        raise RuntimeError("broken")

    monkeypatch.setattr(proposals, "propose", fail)
    score_set = make_score_set(books.db, books.group, "Marsch")
    score_set.purchase_cost, score_set.purchase_date = Decimal("10.00"), DAY
    books.db.commit()
    books.db.expire_all()
    assert books.db.get_one(ScoreSet, score_set.id).purchase_cost == Decimal("10.00")
    assert proposal_of(books, score_set) is None
    assert "noten.score_set" in caplog.text


# ---- following the source ------------------------------------------------------------------


def test_an_open_proposal_follows_its_source(books: Books) -> None:
    """Amount, shop and receipt change with the score set as long as nothing is booked."""
    score_set = buy(books)
    old = proposal_of(books, score_set).document_id
    score_set.purchase_cost, score_set.purchase_shop = Decimal("99.00"), "Verlag Beispiel"
    books.db.commit()
    receive(books, score_set, PDF + b"2")
    proposal = proposal_of(books, score_set)
    assert (proposal.status, proposal.amount) == (ProposalStatus.OPEN, Decimal("99.00"))
    assert proposal.lines[0].amount == Decimal("99.00")
    assert proposal.counterparty == "Verlag Beispiel"
    document = books.db.get_one(AccountingDocument, proposal.document_id)
    assert (document.amount, document.issuer) == (Decimal("99.00"), "Verlag Beispiel")
    assert stored(books, document) == PDF + b"2"
    # Nobody needs the first receipt any more
    assert books.db.scalar(select(AccountingDocument).where(AccountingDocument.id == old)) is None


def test_a_change_after_booking_is_a_hint_only(books: Books) -> None:
    """The entry keeps amount and receipt, the proposal is marked until somebody has looked."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    score_set.purchase_cost = Decimal("150.00")
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert (proposal.status, proposal.amount) == (ProposalStatus.CHANGED, Decimal("150.00"))
    assert books.db.get_one(AccountingEntry, entry.id).amount == Decimal("120.50")
    proposals.confirm(books.db, books.group, proposal.id)
    assert proposal_of(books, score_set).status == ProposalStatus.ACCEPTED


def test_an_amount_taken_away_takes_the_proposal_back(books: Books) -> None:
    """Without a cost there is nothing to book, the receipt leaves the books too."""
    score_set = buy(books)
    score_set.purchase_cost = None
    books.db.commit()
    assert proposal_of(books, score_set) is None
    assert books.db.scalar(select(AccountingDocument.id)) is None
    assert file_store(books.settings).size(
        f"{books.group.id}/{score_set.id}/receipts/{score_set.receipt_stored_name}"
    )


def test_a_rejected_proposal_stays_rejected(books: Books) -> None:
    """A change of the source does not bring it back, only ``reopen`` does."""
    score_set = buy(books)
    books_id, proposal = books.group.books_id, proposal_of(books, score_set)
    with pytest.raises(AccountingError, match="warum"):
        proposals.reject(books.db, books_id, proposal.id, " ")
    proposals.reject(books.db, books_id, proposal.id, "Privat bezahlt")
    score_set.purchase_cost = Decimal("99.00")
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert (proposal.status, proposal.reason) == (ProposalStatus.REJECTED, "Privat bezahlt")
    with pytest.raises(AccountingError, match="schon erledigt"):
        proposals.reject(books.db, books_id, proposal.id, "Doppelt")
    assert proposals.reopen(books.db, books_id, proposal.id).status == ProposalStatus.OPEN
    assert (proposal.reason, proposal.amount) == ("", Decimal("99.00"))


# ---- receipts ------------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["replaced", "removed", "deleted"])
@pytest.mark.parametrize("module_on", [True, False])
def test_the_receipt_of_an_entry_outlives_its_source(
    books: Books, change: str, module_on: bool
) -> None:
    """Whatever happens to the file at the score set, the entry keeps the receipt it was booked
    with, also while the bookkeeping is switched off."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    if not module_on:
        rest = [key for key in books.group.enabled_modules if key != "buchhaltung"]
        switch_modules(books.db, books.group, rest)
        books.db.commit()
    if change == "replaced":
        receive(books, score_set, PDF + b"2")
    elif change == "removed":
        remove_receipt(books.db, books.settings, books.group.books_id, score_set)
    else:
        delete_score_set(books.db, score_set)
        books.db.commit()
    [document] = documents_of(books.db, entry)
    assert document.storage_key is not None
    assert stored(books, document) == PDF
    # A receipt that is gone is no change of the purchase, a new one or a deleted source is
    expected = ProposalStatus.ACCEPTED if change == "removed" else ProposalStatus.CHANGED
    assert books.db.scalar(select(AccountingProposal.status)) == expected


def test_the_receipt_of_a_locked_entry_can_still_be_kept(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The database lets the file of a locked receipt move, nothing else."""
    books = make_lockable_books(db_session, settings, monkeypatch)
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    locking.lock_until(books.db, books.settings, books.group, date(YEAR, 12, 31))
    books.db.commit()
    receive(books, score_set, PDF + b"2")
    [document] = documents_of(books.db, entry)
    assert stored(books, document) == PDF
    proposal = proposal_of(books, score_set)
    with pytest.raises(AccountingError):
        proposals.confirm(books.db, books.group, proposal.id, attach=True)


def test_a_receipt_that_comes_later_can_be_added(books: Books) -> None:
    """A receipt uploaded after booking is a hint and joins the entry when asked for."""
    score_set = make_score_set(books.db, books.group, "Marsch")
    score_set.purchase_cost, score_set.purchase_date = Decimal("10.00"), DAY
    books.db.commit()
    form = entry_form.proposal_form(books.db, proposal_of(books, score_set))
    form = entry_form.replace(
        form, money_account_id=str(books.bank.id), no_document_reason="Beleg folgt"
    )
    entry = create_entry(
        books.db,
        books.group,
        entry_form.read_entry(form),
        None,
        [],
        proposal_of(books, score_set).id,
    )
    book_entry(books.db, books.group, entry)
    books.db.commit()
    receive(books, score_set)
    proposal = proposal_of(books, score_set)
    assert proposal.status == ProposalStatus.CHANGED
    proposals.confirm(books.db, books.group, proposal.id, attach=True)
    assert [row.filename for row in documents_of(books.db, entry)] == ["rechnung.pdf"]


# ---- entries -------------------------------------------------------------------------------


def test_a_deleted_draft_opens_the_proposal_again(books: Books) -> None:
    """A draft is not booked yet for the source, and without it the proposal waits again."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set), book=False)
    states = sources.states(books.db, books.group.books_id, "noten.score_set", [score_set.id])
    assert states[score_set.id].status == SourceStatus.OPEN
    delete_draft(books.db, books.group, entry)
    assert proposal_of(books, score_set).status == ProposalStatus.OPEN


def test_a_reversed_entry_opens_the_proposal_for_the_correction(books: Books) -> None:
    """After a reversal the correction carries the proposal on."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    reverse_entry(books.db, books.group, entry, DAY, "Falsches Konto")
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert proposal.status == ProposalStatus.OPEN
    form = entry_form.correction_of(books.db, entry)
    assert form.proposal_id == str(proposal.id)
    values = entry_form.read_entry(form)
    right = create_entry(books.db, books.group, values, None, [], proposal.id)
    assert proposal_of(books, score_set).entry_id == right.id


def test_the_correction_shows_what_the_purchase_costs_now(books: Books) -> None:
    """Reversed because of a change: the form names the version it was filled from."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set))
    score_set.purchase_cost = Decimal("150.00")
    books.db.commit()
    assert proposal_of(books, score_set).status == ProposalStatus.CHANGED
    reverse_entry(books.db, books.group, entry, DAY, "Betrag geändert")
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert (proposal.status, proposal.amount) == (ProposalStatus.OPEN, Decimal("150.00"))
    form = entry_form.correction_of(books.db, entry)
    assert (form.amount, form.proposal_version) == ("120,50", str(proposal.change_seq))


@pytest.mark.parametrize("booked", [True, False])
def test_a_purchase_that_is_gone_does_not_wait_again(books: Books, booked: bool) -> None:
    """Without its source nobody could book the proposal, so it goes with the entry."""
    score_set = buy(books)
    entry = take_over(books, proposal_of(books, score_set), book=booked)
    delete_score_set(books.db, score_set)
    books.db.commit()
    assert proposal_of(books, score_set).status == ProposalStatus.CHANGED
    if booked:
        reverse_entry(books.db, books.group, entry, DAY, "Nie gekauft")
    else:
        delete_draft(books.db, books.group, entry)
    books.db.commit()
    assert proposal_of(books, score_set) is None


def test_several_purchases_can_belong_to_one_entry(books: Books) -> None:
    """Score sets of one invoice are linked with the entry that is there already."""
    first, second = buy(books), buy(books, cost="30.00")
    entry = take_over(books, proposal_of(books, first))
    proposals.link(books.db, books.group, proposal_of(books, second).id, entry)
    books.db.commit()
    assert proposal_of(books, second).entry_id == entry.id
    assert len(documents_of(books.db, entry)) == 2
    reverse_entry(books.db, books.group, entry, DAY, "Falsch")
    form = entry_form.correction_of(books.db, entry)
    waiting = {str(proposal_of(books, each).id) for each in (first, second)}
    assert {form.proposal_id, *form.also_id} == waiting
    with pytest.raises(AccountingError, match="storniert"):
        proposals.link(books.db, books.group, proposal_of(books, second).id, entry)


def test_a_proposal_of_another_club_does_not_exist(books: Books, settings: Settings) -> None:
    """No decision reaches the proposal of another account."""
    other = make_books(
        books.db,
        settings,
        "andere",
        create_account(books.db, "Andere", [make_user(books.db, "andere-owner")]),
    )
    theirs = proposal_of(other, buy(other))
    for decide in (
        lambda: proposals.reject(books.db, books.group.books_id, theirs.id, "Nein"),
        lambda: proposals.reopen(books.db, books.group.books_id, theirs.id),
        lambda: proposals.confirm(books.db, books.group, theirs.id),
    ):
        with pytest.raises(UnknownObjectError):
            decide()


# ---- inventory -----------------------------------------------------------------------------


def invoice(books: Books, item: InventoryItem, **values: object):  # noqa: ANN201
    """Adds a document to an item.

    :param books: The books.
    :param item: The item.
    :param values: Further arguments of ``add_attachment``.
    :return: The attachment, committed.
    """
    attachment = att.add_attachment(
        books.db, books.settings, item, DOCUMENT, pdf_bytes(), "rechnung.pdf", **values
    )
    books.db.commit()
    return attachment


def buy_item(books: Books, group: Group | None = None, number: str = "NS-1") -> InventoryItem:
    """Buys an item.

    :param books: The books.
    :param group: Group that buys it.
    :param number: Its inventory number.
    :return: The item, committed.
    """
    item = make_inventory_item(books.db, group or books.group, "Notenständer", number=number)
    item.purchase_cost, item.purchase_date = Decimal("45.00"), DAY
    books.db.commit()
    return item


def test_the_document_marked_as_invoice_is_the_receipt(books: Books) -> None:
    """Marking and unmarking a document of an item changes the receipt of its proposal."""
    item = buy_item(books)
    attachment = invoice(books, item)
    proposal = proposal_of(books, item)
    assert (proposal.text, proposal.document_id) == ("Notenständer (NS-1)", None)
    assert proposal.lines[0].ledger_account_id == books.ledger("68450").id
    att.set_purchase_receipt(books.db, attachment, True)
    books.db.commit()
    assert proposal_of(books, item).document_id is not None
    att.set_purchase_receipt(books.db, attachment, False)
    books.db.commit()
    assert proposal_of(books, item).document_id is None


def test_an_item_moves_with_its_receipt(books: Books) -> None:
    """In another group of the club the proposal gets its cost center, the entry its file."""
    item = buy_item(books)
    invoice(books, item, purchase_receipt=True)
    entry = take_over(books, proposal_of(books, item))
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    move_item(books.db, books.group, item, youth, store=file_store(books.settings))
    books.db.commit()
    [document] = documents_of(books.db, entry)
    assert document.source_storage_key.startswith(str(youth.id))
    assert stored(books, document)
    assert proposal_of(books, item).status == ProposalStatus.ACCEPTED


def test_a_repair_moves_with_its_item(books: Books) -> None:
    """The records follow the item without an event of their own, their proposal still follows."""
    item = make_inventory_item(books.db, books.group, "Trompete", number="IN-1")
    done = MaintenanceValues(
        MaintenanceKind.REPAIR,
        MaintenanceStatus.DONE,
        "Gelötet",
        reported_on=DAY,
        done_on=DAY,
        cost=Decimal("12.00"),
    )
    record = create_record(books.db, item, done)
    books.db.commit()
    before = proposal_of(books, record).lines[0].cost_center_id
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    move_item(books.db, books.group, item, youth, store=file_store(books.settings))
    books.db.commit()
    proposal = proposal_of(books, record)
    assert proposal.group_id == youth.id
    assert proposal.lines[0].cost_center_id != before


def test_a_repair_is_proposed_once_it_is_done(books: Books) -> None:
    """A finished record with a cost proposes an entry, its first document is the receipt."""
    item = make_inventory_item(books.db, books.group, "Trompete", number="IN-1")
    values = MaintenanceValues(
        MaintenanceKind.REPAIR,
        MaintenanceStatus.IN_PROGRESS,
        "Ventile überholt",
        reported_on=DAY,
        provider="Werkstatt Beispiel",
        cost=Decimal("80.00"),
    )
    record = create_record(books.db, item, values)
    books.db.commit()
    assert proposal_of(books, record) is None
    done = {"status": MaintenanceStatus.DONE, "done_on": DAY}
    update_record(books.db, record, entry_form.replace(values, **done))
    books.db.commit()
    invoice(books, item, maintenance=record)
    proposal = proposal_of(books, record)
    assert proposal.text == "Trompete (IN-1): Ventile überholt"
    assert proposal.lines[0].ledger_account_id == books.ledger("64700").id
    assert proposal.document_id is not None
    delete_record(books.db, record)
    books.db.commit()
    assert proposal_of(books, record) is None


def test_deleting_an_item_takes_its_repairs_back(books: Books) -> None:
    """The database deletes the records of an item, their proposals must not stay behind."""
    item = buy_item(books)
    record = create_record(
        books.db,
        item,
        MaintenanceValues(
            MaintenanceKind.REPAIR,
            MaintenanceStatus.DONE,
            "Gelötet",
            reported_on=DAY,
            done_on=DAY,
            cost=Decimal("12.00"),
        ),
    )
    books.db.commit()
    assert proposal_of(books, item) and proposal_of(books, record)
    delete_item(books.db, item, file_store(books.settings))
    books.db.commit()
    assert books.db.scalar(select(AccountingProposal.id)) is None


# ---- catching up, moving -------------------------------------------------------------------


def test_catching_up_proposes_what_was_bought_before(books: Books) -> None:
    """Purchases of the period without a proposal get one, those of other years are counted."""
    rest = [key for key in books.group.enabled_modules if key != "buchhaltung"]
    switch_modules(books.db, books.group, rest)
    old, older = buy(books), buy(books)
    older.purchase_date = date(YEAR - 1, 12, 1)
    switch_modules(books.db, books.group, [*rest, "buchhaltung"])
    books.db.commit()
    first, last = date(YEAR - 1, 1, 1), date(YEAR, 12, 31)
    done = sources.catch_up(books.db, books.settings, books.group, first, last)
    assert done == sources.CaughtUp(created=1, skipped=1)
    assert proposal_of(books, old).document_id is not None
    again = sources.catch_up(books.db, books.settings, books.group, first, last)
    assert again == sources.CaughtUp(created=0, skipped=1)
    with pytest.raises(AccountingError):
        sources.catch_up(books.db, books.settings, books.group, last, first)


def test_catching_up_repairs_what_an_error_left_behind(
    books: Books, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The purchase is saved without the books, the others get theirs, later everything fits."""
    broken, gone, fine = buy(books), buy(books), make_score_set(books.db, books.group, "Marsch")
    real = sources._sync_one

    def fail(*args: object) -> None:
        """Fails for two of the sources.

        :param args: Arguments of ``_sync_one``.
        """
        if args[3] is None or args[3].id == broken.id:
            raise OSError("no file store")
        real(*args)

    monkeypatch.setattr(sources, "_sync_one", fail)
    broken.purchase_cost = Decimal("99.00")
    fine.purchase_cost, fine.purchase_date = Decimal("5.00"), DAY
    delete_score_set(books.db, gone)
    books.db.commit()
    assert "failed" in caplog.text
    assert proposal_of(books, broken).amount == Decimal("120.50")
    assert proposal_of(books, fine) and proposal_of(books, gone)
    period = (date(YEAR, 1, 1), date(YEAR, 12, 31))
    assert sources.catch_up(books.db, books.settings, books.group, *period).failed == 2
    monkeypatch.undo()
    done = sources.catch_up(books.db, books.settings, books.group, *period)
    assert done == sources.CaughtUp()
    assert proposal_of(books, broken).amount == Decimal("99.00")
    assert proposal_of(books, gone) is None
    # A look at what fits already is no change
    seen = proposal_of(books, broken).change_seq
    sources.catch_up(books.db, books.settings, books.group, *period)
    assert proposal_of(books, broken).change_seq == seen


@pytest.mark.parametrize("gone", [True, False])
def test_what_was_confirmed_once_is_not_asked_again(books: Books, gone: bool) -> None:
    """Without its source or its amount a proposal differs for good, the treasurer knows it."""
    score_set = buy(books)
    take_over(books, proposal_of(books, score_set))
    if gone:
        delete_score_set(books.db, score_set)
    else:
        score_set.purchase_cost = None
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert proposal.status == ProposalStatus.CHANGED
    proposals.confirm(books.db, books.group, proposal.id)
    period = (date(YEAR, 1, 1), date(YEAR, 12, 31))
    assert sources.catch_up(books.db, books.settings, books.group, *period) == sources.CaughtUp()
    assert proposal_of(books, score_set).status == ProposalStatus.ACCEPTED
    if not gone:
        score_set.purchase_cost = Decimal("99.00")
        books.db.commit()
        assert proposal_of(books, score_set).status == ProposalStatus.CHANGED


def test_the_proposal_takes_what_is_stored_and_not_what_was_read(books: Books) -> None:
    """Somebody else changed the price after this request had read the score set."""
    score_set = buy(books)
    books.db.connection().execute(
        update(ScoreSet).where(ScoreSet.id == score_set.id).values(purchase_cost=Decimal("99.00"))
    )
    assert score_set.purchase_cost == Decimal("120.50")
    score_set.invoice_number = "RE-2"
    books.db.commit()
    proposal = proposal_of(books, score_set)
    assert (proposal.amount, proposal.external_reference) == (Decimal("99.00"), "RE-2")


@pytest.mark.parametrize("module", ["organisation", "ausschuss"])
def test_uploads_keep_nobody_from_naming_their_group(books: Books, module: str) -> None:
    """They wait for the storage counter next, and whoever books holds it and names the group."""
    if module == "organisation":
        project = make_project(books.db, books.group)
    else:
        meeting = make_committee_meeting(books.db, books.group)
    locks: list[str] = []

    def note(_conn: object, _cursor: object, statement: str, *_more: object) -> None:
        """Remembers how groups are locked.

        :param statement: The SQL.
        """
        if "FROM groups" in statement and " FOR " in statement:
            locks.append(statement[statement.rindex(" FOR ") :].strip())

    connection = books.db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        if module == "organisation":
            project_documents._lock_project(books.db, project.id)
        else:
            meeting_documents._lock_for_new_document(books.db, meeting, None)
    finally:
        event.remove(connection, "before_cursor_execute", note)
    assert locks == ["FOR NO KEY UPDATE"]


def test_catching_up_takes_the_oldest_first(books: Books, monkeypatch: pytest.MonkeyPatch) -> None:
    """More than one call can take stay for the next one."""
    bought = [buy(books) for _count in range(3)]
    bought[2].purchase_date = date(YEAR, 1, 2)
    books.db.commit()
    for each in bought:
        books.db.delete(proposal_of(books, each))
    books.db.commit()
    monkeypatch.setattr(sources, "MAX_CAUGHT_UP", 2)
    period = (date(YEAR, 1, 1), date(YEAR, 12, 31))
    done = sources.catch_up(books.db, books.settings, books.group, *period)
    assert (done.created, done.left) == (2, 1)
    assert proposal_of(books, bought[2]) is not None
    assert sources.catch_up(books.db, books.settings, books.group, *period).created == 1


@pytest.mark.parametrize("amount", ["800.01", "850.00"])
def test_a_purchase_without_tax_may_be_an_asset_too(amount: str) -> None:
    """An invoice of a private person holds no tax, so its whole amount is above the limit."""
    assert tax.may_be_asset(Decimal(amount), DAY)
    assert not tax.may_be_asset(Decimal("800.00"), DAY)


def test_purchases_and_bookings_never_block_each_other(
    migrated_engine: Engine, settings: Settings
) -> None:
    """Each waits for the other once, whatever module it comes from.

    An item takes the row of its group first, a score set gets its number from it at the end, and
    an uploaded receipt holds the storage counter the treasurer needs too. Uses real commits on
    several connections, so it cleans up after itself.
    """
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False)
    with factory() as setup:
        setup.info.update({SETTINGS: settings})
        owner = make_user(setup, "Olivia Sperre")
        account = create_account(setup, "Musikverein", [owner])
        group = make_books(setup, settings, "sperre-buchung", account).group
        score_set = make_score_set(setup, group, "Marsch")
        item = make_inventory_item(setup, group, "Trompete", number="IN-1")
        setup.commit()
        ids = (score_set.id, item.id)
        books_id, group_id, owner_id = account.id, group.id, owner.id
    errors: list[Exception] = []

    def run(work: Callable[[Session], None]) -> threading.Thread:
        """Starts something in a session of its own.

        :param work: What to do before the commit.
        :return: The running thread.
        """

        def body() -> None:
            """Works and commits, an error is kept for the test."""
            try:
                with factory() as db:
                    db.info.update({SETTINGS: settings})
                    work(db)
                    db.commit()
            except Exception as error:  # noqa: BLE001  (the test looks at it)
                errors.append(error)

        thread = threading.Thread(target=body)
        thread.start()
        return thread

    def save_score_set(db: Session) -> None:
        """Buys the score set.

        :param db: Session of the thread.
        """
        row = db.get_one(ScoreSet, ids[0])
        row.purchase_cost, row.purchase_date = Decimal("10.00"), DAY
        db.flush()

    try:
        with factory() as first:
            first.info.update({SETTINGS: settings})
            # As the inventory does: group, then the file with its counter, at last the books
            item = first.get_one(InventoryItem, ids[1])
            attachment = att.add_attachment(first, settings, item, DOCUMENT, pdf_bytes(), "re.pdf")
            threads = [run(save_score_set), run(lambda db: setup_books.lock_books(db, books_id))]
            wait_for_locks(factory, *threads)
            item.purchase_cost, item.purchase_date = Decimal("20.00"), DAY
            att.set_purchase_receipt(first, attachment, True)
            first.commit()
        for thread in threads:
            thread.join(timeout=15)
        assert errors == []
        with factory() as check:
            found = check.scalars(
                select(AccountingProposal.amount).where(AccountingProposal.books_id == books_id)
            )
            assert sorted(found) == [Decimal("10.00"), Decimal("20.00")]
    finally:
        with factory() as cleanup:
            cleanup.info.update({SETTINGS: settings})
            allow_deletion(cleanup)
            for model in ACCOUNTING_MODELS:
                for row in cleanup.scalars(select(model).where(model.account_id == books_id)):
                    cleanup.delete(row)
                cleanup.flush()
            cleanup.delete(cleanup.get_one(Group, group_id))
            cleanup.flush()
            cleanup.execute(delete(Piece).where(Piece.account_id == books_id))
            cleanup.delete(cleanup.get_one(Account, books_id))
            cleanup.delete(cleanup.get_one(User, owner_id))
            cleanup.commit()


def test_a_group_that_leaves_the_club_leaves_its_entries(books: Books) -> None:
    """The old account keeps entry and receipt, the proposals of the group are gone."""
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    entry = take_over(books, proposal_of(books, buy(books, youth)))
    waiting = buy(books, youth)
    move_group(books.db, youth, create_account(books.db, "Neu", [make_user(books.db, "neu-owner")]))
    books.db.commit()
    assert books.db.scalar(select(AccountingProposal.id)) is None
    [document] = documents_of(books.db, entry)
    assert document.storage_key is not None
    waiting.purchase_cost = Decimal("1.00")
    books.db.commit()
    assert proposal_of(books, waiting) is None


def test_nothing_of_the_books_shows_in_the_group_that_left(books: Books) -> None:
    """Its cash registers forget the accounts, and the old club no longer reads its present name."""
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    project = make_project(books.db, youth)
    register = PlanningCashRegister(
        group_id=youth.id,
        project_id=project.id,
        name="Getränke",
        money_account_id=books.bank.id,
        lines=[
            PlanningCashLine(
                group_id=youth.id,
                position=1,
                text="Einnahmen",
                ledger_account_id=books.bank.ledger_account_id,
            )
        ],
    )
    books.db.add(register)
    books.db.commit()

    def center_names() -> set[str]:
        """Reads which groups the export of the books names for the cost centers.

        :return: The names, empty ones left out.
        """
        tables = {each.name: each for each in accounting_tables(books.db, books.group).tables}
        return {row["group_name"] for row in tables["accounting_cost_centers"].rows} - {"", None}

    assert "Jugendkapelle" in center_names()
    move_group(books.db, youth, create_account(books.db, "Neu", [make_user(books.db, "neu-owner")]))
    youth.name = "Neuer Name"
    books.db.commit()
    books.db.expire_all()

    assert register.money_account_id is None
    assert [line.ledger_account_id for line in register.lines] == [None]
    assert not center_names() & {"Jugendkapelle", "Neuer Name"}
