# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the way of a cash register into the books (#698): one proposal per register with its
kinds of income, the project as cost center and the sheet as receipt, and what follows when the
register is opened again or its project goes."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_books, move_clock
from tests.cash_helpers import FEST, Festival, make_festival, money
from tests.helpers import log_in
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    AccountingCostCenter,
    AccountingDocument,
    AccountingDocumentKind,
    AccountingEntry,
    AccountingProposal,
    CashCountKind,
    EntryDirection,
    LedgerKind,
    ProposalStatus,
    Sphere,
    TaxKey,
)
from tutti.modules.buchhaltung import entries, entry_form
from tutti.modules.buchhaltung.bank_matching import create_entry
from tutti.modules.buchhaltung.entries import book_entry
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.ledgers import create_ledger_account, delete_ledger
from tutti.modules.buchhaltung.money_accounts import delete_money_account
from tutti.modules.organisation import cash
from tutti.modules.organisation.service import PlanningError, delete_project


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates the books of the club.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :param monkeypatch: Moves the clock behind the festival.
    :return: The books.
    """
    move_clock(monkeypatch, FEST)
    return make_books(db_session, settings)


@pytest.fixture
def fest(books: Books) -> Festival:
    """Creates a festival of the group that leads the books.

    :param books: The books.
    :return: The festival.
    """
    return make_festival(books.db, books.settings, books.group)


def proposal_of(books: Books, register_id: object) -> AccountingProposal | None:
    """Reads the proposal of a register.

    :param books: The books.
    :param register_id: The register.
    :return: The proposal, ``None`` without one.
    """
    return books.db.scalar(
        select(AccountingProposal)
        .where(AccountingProposal.source_id == register_id)
        .execution_options(populate_existing=True)
    )


def closed(books: Books, fest: Festival, *lines: cash.LineValues, shares: tuple[str, ...] = ()):  # noqa: ANN201
    """Closes a register with 100 € change, 500 € at the end and no expenses.

    :param books: The books.
    :param fest: The festival.
    :param lines: Kinds of income.
    :param shares: Their shares of the 400 €.
    :return: The register.
    """
    register = fest.register("Kasse Zelt", *lines, money_account_id=books.cash.id)
    fest.count(register, CashCountKind.FLOAT, {5000: 2})
    fest.count(register)
    if shares:
        split = {line.id: money(share) for line, share in zip(register.lines, shares, strict=True)}
        cash.split_income(fest.db, register, split, "Strichliste")
        fest.db.commit()
    assert fest.confirm(register)
    return register


def test_register_with_food_and_drinks_becomes_one_proposal(books: Books, fest: Festival) -> None:
    """Two lines with their accounts and tax keys, the project as cost center, the sheet as
    receipt."""
    register = closed(
        books,
        fest,
        cash.LineValues(
            "Speisen", books.ledger("42051").id, Sphere.COMMERCIAL, TaxKey.SMALL_BUSINESS
        ),
        cash.LineValues("Getränke", books.ledger("42052").id, Sphere.COMMERCIAL),
        shares=("300", "100"),
    )

    proposal = proposal_of(books, register.id)

    assert proposal is not None
    assert (proposal.status, proposal.direction) == (ProposalStatus.OPEN, EntryDirection.IN)
    assert (proposal.amount, proposal.occurred_on) == (money("400.00"), FEST)
    assert proposal.money_account_id == books.cash.id
    center = books.db.scalars(
        select(AccountingCostCenter).where(
            AccountingCostCenter.planning_project_id == fest.project.id
        )
    ).one()
    food, drinks = proposal.lines
    assert (food.text, food.amount, food.tax_key) == (
        "Speisen",
        money("300.00"),
        TaxKey.SMALL_BUSINESS,
    )
    assert (drinks.text, drinks.amount, drinks.tax_key) == ("Getränke", money("100.00"), None)
    assert food.ledger_account_id == books.ledger("42051").id
    assert food.sphere == drinks.sphere == Sphere.COMMERCIAL
    assert food.cost_center_id == drinks.cost_center_id == center.id
    document = books.db.get_one(AccountingDocument, proposal.document_id)
    assert document.kind == AccountingDocumentKind.CASH_COUNT
    with file_store(books.settings).local_path(document.source_storage_key) as path:
        assert path.read_bytes().startswith(b"%PDF")


def test_expenses_run_against_the_income(books: Books, fest: Festival) -> None:
    """The entry shows what came in and what was paid out; the sum is what lies in the register."""
    register = fest.register("Kasse Zelt")
    fest.count(register, CashCountKind.FLOAT, {5000: 2})
    fest.count(register)
    cash.save_expense(
        fest.db, fest.context(fest.counter), fest.settings, register, "Eis", money("20")
    )
    fest.db.commit()
    fest.confirm(register)

    proposal = proposal_of(books, register.id)

    assert proposal is not None
    assert proposal.amount == money("400.00")
    assert [(line.text, line.amount) for line in proposal.lines] == [
        ("Kasse Zelt", money("420.00")),
        ("Eis", money("-20.00")),
    ]
    assert proposal.lines[1].ledger_account_id is None


def test_register_that_cost_money_proposes_an_expense(books: Books, fest: Festival) -> None:
    """More paid out than taken in turns the direction."""
    register = fest.register("Kasse Zelt")
    fest.count(register, CashCountKind.FLOAT, {5000: 11})
    fest.count(register)
    cash.save_expense(
        fest.db, fest.context(fest.counter), fest.settings, register, "Eis", money("60")
    )
    fest.db.commit()
    fest.confirm(register)

    proposal = proposal_of(books, register.id)

    assert proposal is not None
    assert (proposal.direction, proposal.amount) == (EntryDirection.OUT, money("50.00"))
    assert sorted(line.amount for line in proposal.lines) == [money("-10.00"), money("60.00")]


def test_open_register_proposes_nothing(books: Books, fest: Festival) -> None:
    """Before two people confirmed nothing reaches the treasurer."""
    register = fest.register()
    fest.count(register)
    fest.confirm(register, fest.counter)

    assert proposal_of(books, register.id) is None


def test_reopening_takes_an_open_proposal_back(books: Books, fest: Festival) -> None:
    """The next closing proposes the new figures."""
    register = closed(books, fest)
    cash.reopen(fest.db, fest.settings, register, "Vertauscht")
    fest.db.commit()
    assert proposal_of(books, register.id) is None

    fest.count(register, CashCountKind.SKIM, {5000: 1})
    fest.confirm(register)
    proposal = proposal_of(books, register.id)
    assert proposal is not None
    assert proposal.amount == money("450.00")


def test_reopening_a_booked_register_marks_the_entry(books: Books, fest: Festival) -> None:
    """The entry stays with its receipt; the treasurer sees that something changed."""
    register = closed(books, fest)
    proposal = proposal_of(books, register.id)
    form = entry_form.proposal_form(books.db, proposal)
    entry = create_entry(books.db, books.group, entry_form.read_entry(form), None, [], proposal.id)
    books.db.commit()
    entry_id = entry.id

    cash.reopen(fest.db, fest.settings, register, "Vertauscht")
    fest.db.commit()

    proposal = proposal_of(books, register.id)
    assert (proposal.status, proposal.withdrawn) == (ProposalStatus.CHANGED, True)
    assert books.db.get_one(AccountingEntry, entry_id).amount == money("400.00")

    fest.confirm(register)
    proposal = proposal_of(books, register.id)
    assert not proposal.withdrawn


def test_deleting_the_project_keeps_the_booked_receipt(books: Books, fest: Festival) -> None:
    """What was booked keeps its sheet, whatever happens to the project."""
    register = closed(books, fest)
    proposal = proposal_of(books, register.id)
    form = entry_form.proposal_form(books.db, proposal)
    entry = create_entry(books.db, books.group, entry_form.read_entry(form), None, [], proposal.id)
    entry = book_entry(books.db, books.group, entry)
    books.db.commit()
    entry_id, document_id = entry.id, proposal.document_id

    delete_project(books.db, fest.project, file_store(books.settings), with_cash=True)
    books.db.commit()

    assert books.db.get_one(AccountingEntry, entry_id).amount == Decimal("400.00")
    document = books.db.get_one(
        AccountingDocument, document_id, execution_options={"populate_existing": True}
    )
    assert document.storage_key is not None
    with file_store(books.settings).local_path(document.storage_key) as path:
        assert path.read_bytes().startswith(b"%PDF")


def test_account_of_another_club_is_refused(books: Books, fest: Festival) -> None:
    """A register names accounts of its own books only."""
    from tutti.groups.accounts import create_account

    other = make_books(
        books.db,
        books.settings,
        "anders",
        create_account(books.db, "Brassband Musterhausen", [fest.manager.user]),
    )
    for values, field in (
        (cash.RegisterValues("Kasse", money_account_id=other.cash.id), "money_account_id"),
        (
            cash.RegisterValues(
                "Kasse", lines=[cash.LineValues("Speisen", other.ledger("42051").id)]
            ),
            "lines.0.ledger_account_id",
        ),
    ):
        with pytest.raises(PlanningError) as error:
            cash.create_register(fest.db, fest.group, fest.project, values)
        assert error.value.field == field


def test_pages_show_the_state_and_the_choices(
    client: TestClient, books: Books, fest: Festival
) -> None:
    """The form offers the accounts, the closed register says that a proposal waits."""
    register = closed(books, fest)
    log_in(client, fest.manager.user, fest.settings)
    base = "/g/beispiel/organisation"

    form = client.get(f"{base}/projects/{fest.project.id}/cash/new")
    page = client.get(f"{base}/cash-registers/{register.id}")

    assert form.status_code == page.status_code == 200
    assert "Barkasse" in form.text
    assert "Buchhaltung" in page.text
    assert "noch nicht gebucht" in page.text


def test_what_a_register_uses_stays_in_the_books(books: Books, fest: Festival) -> None:
    """Otherwise the register would lose it without a word; archiving works."""
    account_id = books.group.account_id
    ledger = create_ledger_account(
        books.db, account_id, number="42099", name="Zelt", kind=LedgerKind.INCOME
    )
    line = cash.LineValues("Speisen", ledger.id)
    fest.register("Kasse Zelt", line, money_account_id=books.cash.id)
    with pytest.raises(AccountingError, match="Kasse einer Veranstaltung"):
        delete_money_account(books.db, account_id, books.cash.id)
    with pytest.raises(AccountingError, match="schon benutzt"):
        delete_ledger(books.db, account_id, ledger.id)


def test_register_changes_after_the_books_are_switched_off(books: Books, fest: Festival) -> None:
    """What was chosen from the books stays, nothing new comes from them."""
    register = fest.register(
        "Kasse Zelt",
        cash.LineValues("Speisen", books.ledger("42051").id, tax_key=TaxKey.SMALL_BUSINESS),
        money_account_id=books.cash.id,
    )
    books.group.enabled_modules = [
        each for each in books.group.enabled_modules if each != "buchhaltung"
    ]
    books.db.commit()
    [line] = register.lines
    kept = cash.LineValues("Essen", line.ledger_account_id, None, line.tax_key, id=line.id)

    cash.update_register(
        fest.db,
        fest.group,
        register,
        cash.RegisterValues("Kasse Zelt", lines=[kept], money_account_id=register.money_account_id),
    )
    assert (register.lines[0].text, register.lines[0].tax_key) == ("Essen", TaxKey.SMALL_BUSINESS)

    # An id that fits in another place is no choice
    with pytest.raises(PlanningError) as error:
        cash.update_register(
            fest.db,
            fest.group,
            register,
            cash.RegisterValues("Kasse Zelt", money_account_id=line.ledger_account_id),
        )
    assert error.value.field == "money_account_id"


def test_tax_key_goes_with_the_usual_account(books: Books, fest: Festival) -> None:
    """A line without a ledger account gets the usual one and keeps its tax key."""
    register = closed(books, fest, cash.LineValues("Speisen", tax_key=TaxKey.SMALL_BUSINESS))

    proposal = proposal_of(books, register.id)

    assert proposal is not None
    assert proposal.lines[0].ledger_account_id is not None
    assert proposal.lines[0].tax_key == TaxKey.SMALL_BUSINESS


def test_full_register_fits_one_entry() -> None:
    """Every kind of income and expense is a line of the one entry."""
    assert cash.MAX_LINES + cash.MAX_EXPENSES <= entries.MAX_LINES
