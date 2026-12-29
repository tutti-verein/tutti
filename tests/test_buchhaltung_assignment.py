# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for groups with books of another legal entity (#1389).

A group belongs to the main books of its account until it is assigned to others. Which group leads
the books, where purchases are proposed and what its members see follows from that.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, Two, make_two_books, move_clock
from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.cash_helpers import FEST, make_festival
from tests.factories import add_member, make_group, make_user
from tests.register_link_helpers import make_person
from tests.test_buchhaltung_sources import buy, buy_item, invoice, proposal_of, take_over
from tests.test_organisation_cash_books import closed
from tests.test_register_disclosure import collected, give_donation
from tests.transfer_helpers import export_and_forget
from tutti.access import GroupContext
from tutti.accounting_sources.service import states_of
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import AccountError, create_account, move_group
from tutti.models import (
    AccountingBooks,
    AccountingCostCenter,
    AccountingEntry,
    AccountingProposal,
    AccountModuleGroup,
    FeeRunStatus,
    Group,
    ObjectEvent,
    ProposalStatus,
    RegisterFeeRun,
    Role,
)
from tutti.models.base import utc_now
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import sources
from tutti.modules.buchhaltung.assignment import assign_group
from tutti.modules.buchhaltung.donors import register_people
from tutti.modules.buchhaltung.entries import documents_of
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.inventar.attachments import set_purchase_receipt
from tutti.modules.inventar.sharing import move_item
from tutti.modules.leading import ModuleTakenError, leading_group, leading_groups

KEY = "buchhaltung"


@pytest.fixture
def two(db_session: Session, settings: Settings) -> Two:
    """Fills the books of a club and of its friends' association.

    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :return: Both books.
    """
    return make_two_books(db_session, settings)


@pytest.fixture
def band(two: Two) -> Group:
    """Adds a group that books with the club.

    :param two: Both books.
    :return: The group.
    """
    return make_group(two.club.db, "jugend", "Jugendkapelle", two.club.group.account)


def books_row(books: Books) -> AccountingBooks:
    """Loads the row of some books.

    :param books: The books.
    :return: The row.
    """
    return books.db.get_one(AccountingBooks, books.group.books_id)


# --- leading group


def test_every_set_of_books_has_a_leading_group(two: Two, band: Group) -> None:
    """A further group is refused with the name of the one that leads its own books."""
    club, friends = two
    db = club.db
    assert leading_group(db, band, KEY) == club.group
    assert leading_group(db, friends.group, KEY) == friends.group
    with pytest.raises(ModuleTakenError, match="Stadtkapelle Beispielstadt"):
        switch_modules(db, band, [KEY])

    assign_group(db, club.settings, band, books_row(friends))

    assert leading_group(db, band, KEY) == friends.group
    with pytest.raises(ModuleTakenError, match="Förderverein"):
        switch_modules(db, band, [KEY])
    # The page and the API of the account go on naming the group of the main books only
    listed = {spec.key: group for spec, group in leading_groups(db, club.group.account)}
    assert listed[KEY] == club.group


def test_the_leading_group_gives_its_books_free(two: Two, band: Group) -> None:
    """It switches the module off, and another group of its former books may take them on."""
    club, friends = two
    db = club.db

    assign_group(db, club.settings, club.group, books_row(friends))

    assert KEY not in club.group.enabled_modules
    assert leading_group(db, band, KEY) is None
    switch_modules(db, band, [KEY])
    assert leading_group(db, band, KEY) == band
    assert leading_group(db, club.group, KEY) == friends.group


def test_books_somebody_keeps_do_not_lose_their_last_group(two: Two, band: Group) -> None:
    """Otherwise nobody would reach them any more."""
    club, friends = two
    with pytest.raises(AccountError, match="Förderverein Beispielstadt"):
        assign_group(club.db, club.settings, friends.group, books_row(club))
    club.db.rollback()
    assert friends.group.books_id != club.group.books_id

    assign_group(club.db, club.settings, band, books_row(friends))
    assign_group(club.db, club.settings, friends.group, books_row(club))
    assert friends.group.accounting_books_id is None
    assert friends.group.books_id == club.group.account_id


def test_books_of_another_account_are_refused(two: Two, band: Group) -> None:
    """By the service, and by the database for anybody who goes around it."""
    db = two.club.db
    foreign = create_account(db, "Brassband Musterhausen", [make_user(db, "Bea")])
    db.commit()
    with pytest.raises(AccountError):
        assign_group(db, two.club.settings, band, db.get_one(AccountingBooks, foreign.id))
    db.rollback()
    band.accounting_books_id = foreign.id
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# --- purchases


def test_open_proposals_follow_the_group_and_done_ones_stay(two: Two, band: Group) -> None:
    """What is booked belongs to the books it was booked in and goes on following its purchase."""
    club, friends = two
    db = club.db
    booked, waiting = buy(club, band, "80.00"), buy(club, band, "45.00")
    done = proposal_of(club, booked)
    assert done is not None
    entry = take_over(club, done)
    db.commit()

    assign_group(db, club.settings, band, books_row(friends))
    db.commit()

    done, moved = proposal_of(club, booked), proposal_of(club, waiting)
    assert done is not None
    assert moved is not None
    assert (done.books_id, done.status) == (club.group.books_id, ProposalStatus.ACCEPTED)
    assert (moved.books_id, moved.status) == (friends.group.books_id, ProposalStatus.OPEN)
    assert moved.amount == Decimal("45.00")
    assert db.get_one(AccountingEntry, entry.id).books_id == club.group.books_id
    # The next purchase goes to the new books right away
    later = proposal_of(club, buy(club, band, "12.00"))
    assert later is not None
    assert later.books_id == friends.group.books_id
    assert db.scalar(select(func.count()).select_from(AccountingProposal)) == 3


def test_an_item_takes_its_open_proposal_to_other_books(two: Two, band: Group) -> None:
    """Nobody has done anything with it; what is booked stays where it was booked."""
    club, friends = two
    db = club.db
    assign_group(db, club.settings, band, books_row(friends))
    item, booked = buy_item(club), buy_item(club, number="NS-2")
    set_purchase_receipt(db, invoice(club, booked), True)
    db.commit()
    done = proposal_of(club, booked)
    assert done is not None
    take_over(club, done)

    for each in (item, booked):
        move_item(db, club.group, each, band, store=file_store(club.settings))
    db.commit()

    moved, stayed = proposal_of(club, item), proposal_of(club, booked)
    assert moved is not None
    assert stayed is not None
    assert (moved.books_id, moved.group_id) == (friends.group.books_id, band.id)
    assert stayed.books_id == club.group.books_id


def test_a_reversed_purchase_waits_until_the_new_books_ask(two: Two, band: Group) -> None:
    """The correction finds it in the former books, catching up in the new ones takes it over."""
    club, friends = two
    db = club.db
    purchase, kept = buy(club, band, "80.00"), buy(club, band, "30.00")
    first, second = proposal_of(club, purchase), proposal_of(club, kept)
    assert first is not None
    assert second is not None
    entry = take_over(club, first)
    take_over(club, second)
    assign_group(db, club.settings, band, books_row(friends))
    reverse_entry(db, club.group, entry, DAY, "Falscher Verein")
    db.commit()
    waiting = proposal_of(club, purchase)
    assert waiting is not None
    assert (waiting.books_id, waiting.status) == (club.group.books_id, ProposalStatus.OPEN)

    period = (date(YEAR, 1, 1), date(YEAR, 12, 31))
    done = sources.catch_up(db, club.settings, friends.group, *period)
    db.commit()

    assert (done.created, done.skipped, done.failed) == (1, 0, 0)
    moved, stayed = proposal_of(club, purchase), proposal_of(club, kept)
    assert moved is not None
    assert stayed is not None
    assert (moved.books_id, moved.entry_id) == (friends.group.books_id, None)
    assert stayed.books_id == club.group.books_id
    # The former books have nothing left to catch up on
    assert sources.catch_up(db, club.settings, club.group, *period).created == 0


def test_catching_up_proposes_nothing_of_the_other_books(two: Two, band: Group) -> None:
    """A source that finds what belongs to the whole club gives each its own only."""
    club, friends = two
    db = club.db
    switch_modules(db, friends.group, [*friends.group.enabled_modules, "mitglieder"])
    run = RegisterFeeRun(
        id=uuid.uuid4(),
        account_id=club.group.account_id,
        group_id=club.group.id,
        title="Beiträge",
        reference="BL-1",
        due_from=DAY,
        due_to=DAY,
        collect_on=DAY,
        status=FeeRunStatus.CLOSED,
        closed_at=utc_now(),
        debit_total=Decimal("50.00"),
    )
    db.add(run)
    db.commit()
    for proposal in db.scalars(select(AccountingProposal)):
        db.delete(proposal)
    db.commit()

    period = (date(YEAR, 1, 1), date(YEAR, 12, 31))
    done = sources.catch_up(db, club.settings, friends.group, *period)

    assert (done.created, done.skipped) == (0, 0)
    assert proposal_of(club, run) is None


def test_a_booked_register_keeps_its_accounts(
    two: Two, band: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its proposal goes on comparing with them; an open one forgets those of the old books."""
    club, friends = two
    db = club.db
    move_clock(monkeypatch, FEST)
    fest = make_festival(db, club.settings, band)
    booked, waiting = closed(club, fest), closed(club, fest)
    done = proposal_of(club, booked)
    assert done is not None
    take_over(club, done)

    assign_group(db, club.settings, band, books_row(friends))
    db.commit()

    db.refresh(booked)
    db.refresh(waiting)
    assert booked.money_account_id == club.cash.id
    assert waiting.money_account_id is None
    kept = proposal_of(club, booked)
    assert kept is not None
    assert (kept.books_id, kept.status) == (club.group.books_id, ProposalStatus.ACCEPTED)


def test_a_purchase_in_the_former_books_shows_no_number(two: Two, band: Group) -> None:
    """The group sees that it is booked, the number is for the readers of the other books."""
    club, friends = two
    db = club.db
    purchase = buy(club, band)
    proposal = proposal_of(club, purchase)
    assert proposal is not None
    number = take_over(club, proposal).display_number
    assign_group(db, club.settings, band, books_row(friends))
    db.commit()

    reader = make_user(db, "Bea")
    membership = add_member(db, band, reader, Role.MEMBER)
    ctx = GroupContext(
        band, reader, membership, frozenset({"noten.schreiben", "buchhaltung.lesen"})
    )
    found = states_of(db, ctx, "noten.score_set", [purchase.id])

    assert found is not None
    shown = found[purchase.id]
    assert (shown.state.status.value, shown.state.number, shown.url) == ("booked", "", "")
    assert number


def test_the_cost_center_of_the_group_changes_with_its_books(two: Two, band: Group) -> None:
    """The former one is archived, in the new books there is one of its own."""
    club, friends = two
    db = club.db
    centers = select(AccountingCostCenter).where(AccountingCostCenter.group_id == band.id)
    buy(club, band)

    assign_group(db, club.settings, band, books_row(friends))
    db.commit()
    db.expire_all()

    found = {center.books_id: center.archived for center in db.scalars(centers)}
    assert found.get(club.group.books_id, True)
    assert found[friends.group.books_id] is False


def test_the_history_of_the_books_stays_with_them(two: Two, band: Group) -> None:
    """A group that led the books leaves their history to the next one that shares them."""
    club, friends = two
    db = club.db
    event = ObjectEvent(
        group_id=club.group.id,
        kind=ENTRY_KIND,
        object_id=uuid.uuid4(),
        event="created",
        actor_name="Kim",
    )
    db.add(event)
    db.flush()

    assign_group(db, club.settings, club.group, books_row(friends))

    db.refresh(event)
    assert event.group_id == band.id


# --- leaving the account


def test_a_group_leaves_the_further_books_with_the_account(two: Two, band: Group) -> None:
    """It gets the main books of the new account; the last one of kept books must stay."""
    club, friends = two
    db = club.db
    target = create_account(db, "Brassband Musterhausen", [make_user(db, "Bea")])
    db.commit()
    with pytest.raises(AccountError):
        move_group(db, friends.group, target)
    db.rollback()

    assign_group(db, club.settings, band, books_row(friends))
    move_group(db, band, target)
    db.commit()

    assert (band.accounting_books_id, band.books_id) == (None, target.id)


def test_a_group_leaves_nothing_in_its_former_books(two: Two, band: Group) -> None:
    """The books of the old account must not follow a purchase that belongs to another club."""
    club, friends = two
    db = club.db
    purchase = buy(club, band, "80.00")
    proposal = proposal_of(club, purchase)
    assert proposal is not None
    entry = take_over(club, proposal)
    assign_group(db, club.settings, band, books_row(friends))
    target = create_account(db, "Brassband Musterhausen", [make_user(db, "Bea")])
    move_group(db, band, target)
    db.commit()

    assert proposal_of(club, purchase) is None
    [document] = documents_of(db, entry)
    assert document.storage_key is not None
    purchase.purchase_cost = Decimal("1.00")
    db.commit()
    reverse_entry(db, club.group, entry, DAY, "Falsch gebucht")
    db.commit()
    assert proposal_of(club, purchase) is None
    assert db.get_one(AccountingEntry, entry.id).amount == Decimal("80.00")


def test_two_books_survive_a_move_to_another_installation(two: Two) -> None:
    """The archive carries both, each group finds its own again."""
    club, friends = two
    db = club.db
    club.booked("25.00")
    friends.booked("7.00")
    db.commit()
    path = export_and_forget(db, club.settings, club.group.account_id)

    account, notes = import_archive(db, club.settings, path, [make_user(db, "Neu")])
    db.commit()
    db.expire_all()

    assert not [note for note in notes if "Buchhaltung" in note]
    further = db.scalars(
        select(AccountingBooks).where(
            AccountingBooks.account_id == account.id, AccountingBooks.id != account.id
        )
    ).one()
    assert further.name == "Förderverein Beispielstadt"
    amounts = {
        books_id: db.scalars(
            select(AccountingEntry.amount).where(AccountingEntry.books_id == books_id)
        ).all()
        for books_id in (account.id, further.id)
    }
    assert amounts == {account.id: [Decimal("25.00")], further.id: [Decimal("7.00")]}
    # Both share the counter of the account, or an app would miss changes
    numbers = db.scalars(select(AccountingEntry.change_seq)).all()
    assert len(set(numbers)) == 2
    assert account.accounting_change_seq >= max(numbers)
    leaders = {
        row.books_id: db.get_one(Group, row.group_id).name
        for row in db.scalars(
            select(AccountModuleGroup).where(AccountModuleGroup.account_id == account.id)
        )
    }
    assert leaders == {account.id: "Stadtkapelle Beispielstadt", further.id: "Förderverein"}


# --- people of the shared card index


def test_a_person_can_be_a_donor_of_both(two: Two) -> None:
    """Each legal entity keeps its donors, being one of the club takes nobody off the list."""
    club, friends = two
    db, account = club.db, club.group.account
    switch_modules(db, club.group, [*club.group.enabled_modules, "mitglieder"])
    person = make_person(db, account, "5", "Muster")
    give_donation(db, club.group, person)
    reader = account.owners[0]
    assert person not in register_people(db, club.group.books_id, reader)
    give_donation(db, friends.group, person)

    data, missing = collected(db, club.group, person, "buchhaltung.lesen")

    assert len(data["donations"]) == 1
    assert missing["Buchhaltung von „Förderverein Beispielstadt“"].startswith("Sie wird getrennt")


# --- rights


def test_a_treasurer_of_one_reads_nothing_of_the_other(
    app: FastAPI, client: TestClient, two: Two
) -> None:
    """Neither lists nor single objects, reports or the log lead into the other books."""
    club, friends = two
    entry = club.booked("25.00")
    document = club.document()
    own = friends.booked("7.00")
    friends.db.commit()
    idp = FakeIdp()
    use_fake_idp(app, club.settings, idp)
    api_member(friends.db, friends.group, Role.MEMBER, extra_roles=("kassier",))
    client.headers.update(bearer(idp.token()))
    base = f"/api/v1/g/{friends.group.slug}/accounting"

    listed = client.get(f"{base}/entries").json()
    assert [row["id"] for row in listed["items"]] == [str(own.id)]
    assert client.get(f"{base}/entries/{entry.id}").status_code == 404
    assert client.get(f"{base}/documents/{document.id}").status_code == 404
    assert client.get(f"{base}/money-accounts/{club.bank.id}/ledger").status_code == 404
    for path in (
        "documents",
        "setup/money-accounts",
        "setup/cost-centers",
        "audit-log",
        "setup/fiscal-years",
    ):
        answer = client.get(f"{base}/{path}")
        assert answer.status_code == 200, path
        for foreign in (entry.id, document.id, club.bank.id, club.year.id, club.band.id):
            assert str(foreign) not in answer.text, path
    assert client.get(f"/api/v1/g/{club.group.slug}/accounting/entries").status_code == 404
    assert own.booked_on.year == YEAR
