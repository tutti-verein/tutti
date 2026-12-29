# SPDX-License-Identifier: AGPL-3.0-or-later
"""A club and its friends' association collect fees from one card index (#1391).

Each has fee kinds, a creditor identifier, an account and mandates of its own. What matters most is
that nobody is debited for the association on a mandate for the club or the other way round, and
that a club without a further legal entity sees nothing of all this. Names and amounts are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Two, make_two_books
from tests.factories import make_user
from tests.fee_run_helpers import (
    CLUB_IBAN,
    CREDITOR,
    IBAN,
    NS,
    Club,
    make_club,
    stop_clock,
)
from tests.helpers import count_queries, log_in
from tests.test_register_fee_charges import close_in_may
from tests.test_register_fee_runs import charges, refused
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti import data_crypto
from tutti.access import GroupContext
from tutti.accounting_sources import watch  # noqa: F401  (registers the session events)
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import BOARD_KEY
from tutti.models import (
    AccountingBooks,
    AccountingProposal,
    DebitSequence,
    FeeRunStatus,
    PaymentMethod,
    RegisterBankAccount,
    RegisterCreditor,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterMandate,
    RegisterPerson,
    RegisterPersonFee,
    RegisterSettings,
    StatusMeaning,
    User,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import books_admin
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.mitglieder import (
    disclosure,
    fee_charges,
    fee_runs,
    fees,
    own,
    people,
    reopened,
    start,
)
from tutti.modules.mitglieder.access import FEES, READ, SETUP
from tutti.modules.mitglieder.fee_preview import Blocker, Problem
from tutti.modules.mitglieder.fees import MandateState

NAME = "Förderverein Beispielstadt e.V."
OTHER_CREDITOR = "DE71ZZZ00000012345"
OTHER_IBAN = "DE21500500009876543210"
MOVED_IBAN = "AT611904300234573201"
BASE = "/api/v1/g/beispiel/register"
WEB = "/g/beispiel/register"
SIGNED = date(2026, 5, 4)


@pytest.fixture
def club(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Creates the club and stops the clock.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The club.
    """
    stop_clock(monkeypatch)
    return make_club(db_session, settings)


@pytest.fixture
def friends(club: Club) -> uuid.UUID:
    """Adds the friends' association with creditor data of its own.

    :param club: The club.
    :return: Id of its books.
    """
    return add_friends(club.db, club.settings, club.account_id)


@pytest.fixture
def served(env: Env, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Gives the group of the API tests creditor data, and its member all rights on fees.

    :param env: The test world.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: Shortcuts to store fees and bank data.
    """
    stop_clock(monkeypatch)
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    env.give(BOARD_KEY)
    fees.set_creditor_id(env.db, env.group.account_id, CREDITOR)
    fees.set_club_account(env.db, settings, env.group.account_id, {"iban": CLUB_IBAN})
    env.db.commit()
    ctx = GroupContext(
        env.group, env.membership.user, env.membership, frozenset({READ, FEES, SETUP})
    )
    return Club(env.db, settings, env.group, ctx)


def add_friends(
    db: Session, settings: Settings, account_id: uuid.UUID, *, complete: bool = True
) -> uuid.UUID:
    """Adds a friends' association to an account.

    :param db: Database session, committed.
    :param settings: Settings with a key.
    :param account_id: The club.
    :param complete: Whether it has what direct debits need.
    :return: Id of its books.
    """
    books = AccountingBooks(id=uuid.uuid4(), account_id=account_id, name=NAME)
    db.add(books)
    db.flush()
    if complete:
        fees.set_creditor_id(db, account_id, OTHER_CREDITOR, books.id)
        fees.set_club_account(db, settings, account_id, {"iban": OTHER_IBAN}, books.id)
    db.commit()
    return books.id


def fee_of(club: Club, books_id: uuid.UUID, name: str = "Förderbeitrag") -> RegisterFeeKind:
    """Stores a fee kind of the association.

    :param club: The club.
    :param books_id: Books of the association.
    :param name: Its name.
    :return: The kind, 24 euros due in February.
    """
    return club.kind(name, "24.00", accounting_books_id=books_id)


def sign(club: Club, person: RegisterPerson, books_id: uuid.UUID, **more: object) -> None:
    """Enters a mandate for the association.

    :param club: The club.
    :param person: Who signed it.
    :param books_id: Books of the association.
    :param more: Further fields of the mandate.
    """
    fees.set_mandate(
        club.db, club.settings, club.ctx, person, books_id, {"mandate_date": SIGNED, **more}
    )


def texts(club: Club, run: RegisterFeeRun, path: str) -> list[str | None]:
    """Reads texts of the file for the bank.

    :param club: The club.
    :param run: A closed run.
    :param path: Path below the root.
    :return: The texts.
    """
    return [each.text for each in club.xml(run).findall(f".//{path}", NS)]


# ---- runs ----------------------------------------------------------------------------------


def test_each_legal_entity_collects_with_its_own_data(club: Club, friends: uuid.UUID) -> None:
    """Two files: creditor, account and mandate are those of who the money is for."""
    yearly, support = club.kind(), fee_of(club, friends)
    anna = club.payer("Anna", yearly)
    club.assign(anna, support)
    sign(club, anna, friends, mandate_reference="FV-1")

    own_run, other = club.closed(yearly), club.closed(support, title="Förderbeiträge")

    assert (own_run.books_id, other.books_id) == (club.account_id, friends)
    for run, creditor, iban, reference, amount in (
        (own_run, CREDITOR, CLUB_IBAN, f"M-{anna.member_number}", "30.00"),
        (other, OTHER_CREDITOR, OTHER_IBAN, "FV-1", "24.00"),
    ):
        assert texts(club, run, "d:CdtrSchmeId//d:Othr/d:Id") == [creditor]
        assert texts(club, run, "d:CdtrAcct//d:IBAN") == [iban]
        assert texts(club, run, "d:MndtId") == [reference]
        assert texts(club, run, "d:InstdAmt") == [amount]
        assert texts(club, run, "d:DbtrAcct//d:IBAN") == [IBAN]
    # Without a holder the name of the association stands there
    assert NAME in texts(club, other, "d:Cdtr/d:Nm")
    assert {(each.books_id, each.amount) for each in charges(club)} == {
        (club.account_id, Decimal("30.00")),
        (friends, Decimal("24.00")),
    }


def test_a_mandate_for_the_club_is_none_for_the_association(club: Club, friends: uuid.UUID) -> None:
    """Nobody is debited on the mandate of the other, in both directions."""
    yearly, support = club.kind(), fee_of(club, friends)
    anna = club.payer("Anna", support)
    bernd = club.payer("Bernd", yearly, mandate_reference=None, mandate_date=None)
    sign(club, bernd, friends)

    for kind in (support, yearly):
        (position,) = club.preview(club.draft(kind, title=kind.name)).positions
        assert not position.debited and position.problems == (Problem.NO_MANDATE,)
    sign(club, anna, friends)
    (position,) = club.preview(club.draft(support, title="Noch einmal")).positions
    assert position.debited and position.sequence == DebitSequence.FIRST


def test_closing_uses_only_the_mandate_of_the_run(club: Club, friends: uuid.UUID) -> None:
    """The first debit for the association leaves the mandate for the club unused, and taking the
    run back sets only its own one back."""
    support = fee_of(club, friends)
    anna = club.payer("Anna", support)
    sign(club, anna, friends)
    run = club.closed(support)

    mandate = club.db.get_one(RegisterMandate, (anna.id, friends))
    bank = club.db.get_one(RegisterBankAccount, anna.id)
    assert mandate.mandate_last_used == run.collect_on and bank.mandate_last_used is None
    fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert mandate.mandate_last_used is None and mandate.mandate_date == SIGNED


def test_a_run_holds_kinds_of_one_legal_entity(club: Club, friends: uuid.UUID) -> None:
    """Both in one run would need two creditors in one sum."""
    yearly, support = club.kind(), fee_of(club, friends)
    club.db.commit()
    yearly_id = yearly.id
    with refused(422) as error:
        club.draft(yearly, support)
    assert error.value.field == "fee_kind_ids"
    club.db.rollback()
    run = club.draft(support)
    fee_runs.update_run(club.db, club.account_id, run.id, fee_runs.RunFields(kind_ids=[yearly_id]))
    assert run.books_id == club.account_id


def test_what_the_association_lacks_blocks_only_its_run(club: Club) -> None:
    """The data of the club do not stand in for those of the association."""
    books_id = add_friends(club.db, club.settings, club.account_id, complete=False)
    yearly, support = club.kind(), fee_of(club, books_id)
    anna = club.payer("Anna", yearly)
    club.assign(anna, support)
    sign(club, anna, books_id)

    assert club.preview(club.draft(yearly)).blockers == ()
    found = club.preview(club.draft(support, title="Förderbeiträge")).blockers
    assert set(found) == {Blocker.NO_CREDITOR_ID, Blocker.NO_BANK_ACCOUNT}


def test_open_charges_of_the_other_are_not_collected(club: Club, friends: uuid.UUID) -> None:
    """What somebody still owes the club does not end up in the file of the association."""
    yearly, support = club.kind(), fee_of(club, friends)
    anna = club.payer("Anna", yearly, iban="")
    club.closed(yearly)
    (owed,) = charges(club)
    assert owed.to_collect
    club.db.delete(club.db.get_one(RegisterBankAccount, anna.id))
    club.db.flush()
    club.bank(anna)
    club.assign(anna, support)
    sign(club, anna, friends)

    (position,) = club.preview(club.draft(support, title="Förderbeiträge")).positions
    assert position.amount == Decimal("24.00")
    (position,) = club.preview(club.draft(yearly, title="Rest")).positions
    assert position.amount == Decimal("30.00")


def test_a_fee_of_the_club_does_not_count_for_the_association(
    club: Club, friends: uuid.UUID
) -> None:
    """A fee that ended is only named in the run of the legal entity that charged it."""
    family, support = club.kind("Familienbeitrag"), fee_of(club, friends)
    anna = club.payer("Anna", family)
    club.closed(family)
    ended = club.db.scalars(
        select(RegisterPersonFee).where(RegisterPersonFee.fee_kind_id == family.id)
    ).one()
    ended.valid_to = ended.valid_from
    club.assign(anna, support)
    sign(club, anna, friends)
    adult = club.kind("Erwachsene")
    club.assign(anna, adult)
    club.db.flush()

    def shown(kind: RegisterFeeKind) -> str:
        """Previews a run with one kind."""
        return repr(club.preview(club.draft(kind, title=kind.name)).positions)

    assert "Familienbeitrag" in shown(adult)
    assert "Familienbeitrag" not in shown(support)


def test_the_run_of_the_association_goes_into_its_books(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The treasurer of the association gets the proposal, the club none."""
    two: Two = make_two_books(db_session, settings)
    group = two.club.group
    switch_modules(db_session, group, {*group.enabled_modules, "mitglieder"})
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    books_id = two.friends.group.books_id
    for books, creditor, iban in (
        (None, CREDITOR, CLUB_IBAN),
        (books_id, OTHER_CREDITOR, OTHER_IBAN),
    ):
        fees.set_creditor_id(db_session, group.account_id, creditor, books)
        fees.set_club_account(db_session, settings, group.account_id, {"iban": iban}, books)
    ctx = GroupContext(group, make_user(db_session, "Kassier"), None, frozenset({READ, FEES}))
    keeper = Club(db_session, settings, group, ctx)
    support = fee_of(keeper, books_id)
    anna = keeper.payer("Anna", support)
    sign(keeper, anna, books_id, mandate_date=date(2025, 5, 4))
    stop_clock(monkeypatch, date(2026, 5, 4))
    run = close_in_may(keeper, support)
    db_session.commit()

    (proposal,) = db_session.scalars(select(AccountingProposal)).all()
    assert (proposal.books_id, proposal.source_id) == (books_id, run.id)
    assert proposal.amount == Decimal("24.00")
    assert {line.ledger_account_id for line in proposal.lines} == {two.friends.ledger("40000").id}


def test_one_payment_does_not_settle_what_two_are_owed(club: Club, friends: uuid.UUID) -> None:
    """The money came to the account of one of them."""
    yearly, support = club.kind(), fee_of(club, friends)
    anna = club.person("Anna")
    for kind in (yearly, support):
        club.assign(anna, kind)
        club.closed(kind, title=kind.name)
    everything = charges(club)
    assert len(everything) == 2
    of_friends = fee_charges.list_charges(club.db, club.account_id, books_id=friends)[0]
    assert [each.title for each in of_friends] == ["Förderbeitrag"]
    with refused(422):
        fee_charges.record_payment(
            club.db,
            club.ctx,
            [each.id for each in everything],
            transaction_id=uuid.uuid4(),
        )


# ---- kinds, mandates and the legal entity itself -------------------------------------------


def test_a_kind_in_use_stays_with_its_legal_entity(club: Club, friends: uuid.UUID) -> None:
    """Who gave the club a mandate must not pay somebody else from one day to the next."""
    kind = club.kind()
    fees.update_kind(club.db, club.account_id, kind, {"books_id": friends})
    assert kind.books_id == friends
    club.assign(club.person("Anna"), kind)
    with refused() as error:
        fees.update_kind(club.db, club.account_id, kind, {"books_id": club.account_id})
    assert error.value.field == "books_id" and kind.books_id == friends
    # Everything else can change, also when the form sends the same one again
    fees.update_kind(club.db, club.account_id, kind, {"books_id": friends, "name": "Förderer"})
    assert kind.name == "Förderer"


def test_books_of_another_account_are_unknown(club: Club) -> None:
    """Neither a kind nor a mandate nor creditor data lead there."""
    account = create_account(club.db, "Brassband Musterhausen", [make_user(club.db, "Vorstand")])
    foreign = add_friends(club.db, club.settings, account.id)
    anna = club.payer("Anna", club.kind())
    for wanted in (foreign, account.id, uuid.uuid4(), "kaputt"):
        with refused(404):
            sign(club, anna, wanted)  # type: ignore[arg-type]
        with refused(404):
            fees.set_creditor_id(club.db, club.account_id, OTHER_CREDITOR, wanted)
        with refused(404):
            fees.update_kind(club.db, club.account_id, club.kind(str(wanted)), {"books_id": wanted})


def test_a_new_iban_ends_every_mandate(club: Club, friends: uuid.UUID) -> None:
    """All of them were signed for the former account; each is renewed on its own."""
    support = fee_of(club, friends)
    anna = club.payer("Anna", support)
    sign(club, anna, friends)
    club.give_iban(anna, MOVED_IBAN)
    mandate = club.db.get_one(RegisterMandate, (anna.id, friends))
    assert fees.mandate_state(mandate, today()) == MandateState.IBAN_CHANGED
    (position,) = club.preview(club.draft(support)).positions
    assert position.problems == (Problem.IBAN_CHANGED,)

    sign(club, anna, friends, mandate_date=date(2027, 2, 20))
    bank = club.db.get_one(RegisterBankAccount, anna.id)
    assert fees.mandate_state(mandate, today()) == MandateState.ACTIVE
    assert fees.mandate_state(bank, today()) == MandateState.IBAN_CHANGED


def test_references_are_made_and_unique_per_legal_entity(club: Club, friends: uuid.UUID) -> None:
    """The same reference may name one mandate for the club and another for the association."""
    anna, bernd = club.person("Anna"), club.person("Bernd")
    club.bank(anna, mandate_reference="R-1")
    sign(club, anna, friends, mandate_reference="R-1")
    sign(club, bernd, friends)
    made = club.db.get_one(RegisterMandate, (bernd.id, friends))
    assert made.mandate_reference
    # Whoever has a mandate has bank data, too
    assert club.db.get(RegisterBankAccount, bernd.id) is not None
    club.db.commit()
    with refused() as error:
        sign(club, bernd, friends, mandate_reference="R-1")
    assert error.value.field == "mandate_reference"


def test_deleting_the_bank_data_takes_every_mandate(club: Club, friends: uuid.UUID) -> None:
    """A mandate without an account means nothing."""
    anna = club.payer("Anna", club.kind())
    sign(club, anna, friends)
    assert fees.delete_bank(club.db, club.ctx, anna)
    assert club.db.scalars(select(RegisterMandate)).all() == []


def test_a_legal_entity_with_fees_is_not_deleted(club: Club, friends: uuid.UUID) -> None:
    """Fee kinds, mandates and creditor data would be left without the one they are for."""
    account = club.group.account
    books = club.db.get_one(AccountingBooks, friends)
    with pytest.raises(AccountingError) as error:
        books_admin.delete_books(club.db, club.settings, account, books)
    assert error.value.api_code == "in_use" and "Mitgliederkartei" in str(error.value)
    club.db.rollback()
    club.db.delete(club.db.get_one(RegisterCreditor, friends))
    club.db.commit()
    books_admin.delete_books(club.db, club.settings, account, books)
    club.db.commit()
    assert club.db.get(AccountingBooks, friends) is None


def test_another_key_takes_the_account_of_the_association_along(
    club: Club, friends: uuid.UUID
) -> None:
    """``rekey`` finds every IBAN."""
    club.settings.data_encryption_key_previous = club.settings.data_encryption_key
    club.settings.data_encryption_key = SecretStr(data_crypto.new_key())
    assert data_crypto.rekey(club.db, club.settings) == 2
    club.settings.data_encryption_key_previous = SecretStr("")
    club.db.expire_all()
    row = club.db.get_one(RegisterCreditor, friends)
    assert data_crypto.decrypt(club.settings, row.iban_token) == OTHER_IBAN


# ---- lists and what a member sees ----------------------------------------------------------


def test_who_lacks_a_mandate_is_found_by_who_they_pay(club: Club, friends: uuid.UUID) -> None:
    """Somebody who only pays the association owes the club no mandate."""
    yearly, support = club.kind(), fee_of(club, friends)
    club.payer("Anna", yearly)
    club.payer("Bernd", support)
    clara = club.payer("Clara", support, mandate_reference=None, mandate_date=None)
    sign(club, clara, friends)
    club.payer("Dora", yearly, mandate_reference=None, mandate_date=None)
    club.db.commit()

    page = people.list_people(
        club.db, club.account_id, people.PeopleFilter(incomplete=people.Incomplete.MANDATE)
    )
    assert {row.person.first_name for row in page.rows} == {"Bernd", "Dora"}


def test_a_mandate_that_expires_names_who_it_is_for(club: Club, friends: uuid.UUID) -> None:
    """The start page tells the two mandates of a person apart."""
    anna, day = club.payer("Anna", club.kind()), today()
    club.status(anna, StatusMeaning.ACTIVE, date(2020, 1, 1))
    soon = fees.add_months(day, -fees.MANDATE_EXPIRY_MONTHS)
    sign(club, anna, friends, mandate_date=soon, mandate_last_used=soon)
    club.db.commit()
    (due,) = start.mandates_expiring(club.db, club.account_id, day)
    assert (due.person_id, due.legal_entity) == (anna.id, NAME)


def test_the_disclosure_has_every_mandate(club: Club, friends: uuid.UUID) -> None:
    """Somebody who asks what is stored learns about both."""
    support = fee_of(club, friends)
    anna = club.payer("Anna", support)
    sign(club, anna, friends, mandate_reference="FV-1")
    club.closed(support)
    club.db.commit()
    _person, sections = disclosure.collect(
        club.db, club.group, anna.id, lambda permission: permission == FEES
    )
    data = disclosure.as_json(anna, sections)["sections"]
    (mandate,) = data["mandates"]
    assert mandate["legal_entity"] == NAME and "FV-1" in str(mandate)
    assert data["fees"][0]["legal_entity"] == NAME


def test_erasing_a_person_takes_the_mandates(club: Club, friends: uuid.UUID) -> None:
    """The erasure and the check for new data know the table."""
    assert RegisterMandate in reopened.PERSONAL_ROWS
    anna = club.payer("Anna", club.kind())
    sign(club, anna, friends)
    club.db.delete(anna)
    club.db.commit()
    assert club.db.scalars(select(RegisterMandate)).all() == []


def test_own_data_show_every_mandate(club: Club, friends: uuid.UUID) -> None:
    """Members see for whom they signed, and nothing of it while there is only the club."""
    anna, user = club.payer("Anna", club.kind()), make_user(club.db, "Anna")
    anna.user_id = user.id
    alone = own.own_bank(club.db, user, anna)
    assert alone is not None and (alone.club, list(alone.mandates)) == ("", [])
    sign(club, anna, friends)
    club.db.commit()
    bank = own.own_bank(club.db, user, anna)
    assert bank is not None and bank.club == club.group.account.name
    (mandate,) = bank.mandates
    assert (mandate.legal_entity, mandate.mandate_date) == (NAME, SIGNED)


# ---- API -----------------------------------------------------------------------------------


def test_the_api_names_the_legal_entity_everywhere(env: Env, served: Club) -> None:
    """Settings, kinds, mandates, runs and charges by the books; the old fields mean the club."""
    friends = str(add_friends(env.db, served.settings, served.account_id, complete=False))

    def send(method: str, path: str, status: int = 200, **more: object) -> dict:
        """Sends a request of the member and checks the status."""
        answer = env.client.request(method, f"{BASE}/{path}", headers=env.headers, **more)
        assert answer.status_code == status, answer.text
        assert OTHER_IBAN not in answer.text
        return answer.json()

    body = {"books_id": friends, "creditor_id": OTHER_CREDITOR, "iban": OTHER_IBAN}
    saved = send("PATCH", "fee-settings", json=body)
    assert saved["creditor_id"] == CREDITOR
    main, other = saved["legal_entities"]
    assert (main["main"], main["books_id"]) == (True, str(served.account_id))
    assert (other["name"], other["creditor_id"], other["has_iban"]) == (NAME, OTHER_CREDITOR, True)

    kind = send(
        "POST",
        "fee-kinds",
        201,
        json={"name": "Förderbeitrag", "amount": "24.00", "due_month": 2, "books_id": friends},
    )
    assert (kind["books_id"], kind["legal_entity"]) == (friends, NAME)
    plain = send("POST", "fee-kinds", 201, json={"name": "Aktiv", "amount": "30.00"})
    assert plain["books_id"] == str(served.account_id)
    send("PATCH", f"fee-kinds/{plain['id']}", 404, json={"books_id": str(uuid.uuid4())})

    anna = served.payer("Anna", env.db.get_one(RegisterFeeKind, uuid.UUID(kind["id"])))
    env.db.commit()
    bank = send("GET", f"people/{anna.id}/bank")
    assert [(m["books_id"], m["mandate_state"]) for m in bank["mandates"]] == [(friends, "none")]
    path = f"people/{anna.id}/bank/mandates/{friends}"
    bank = send("PATCH", path, json={"mandate_date": SIGNED.isoformat()})
    assert bank["mandates"][0]["mandate_state"] == "active"
    assert bank["mandate_reference"] == f"M-{anna.member_number}"
    send("PATCH", f"people/{anna.id}/bank/mandates/{uuid.uuid4()}", 404, json={})
    send("PATCH", f"people/{uuid.uuid4()}/bank/mandates/{friends}", 404, json={})

    draft = {"title": "Förderer", "ends_on": "2027-03-31", "collect_on": "2027-04-01"}
    run = send("POST", "fee-runs", 201, json=draft | {"fee_kind_ids": [kind["id"]]})
    assert (run["books_id"], run["legal_entity"]) == (friends, NAME)
    both = [kind["id"], plain["id"]]
    send("POST", "fee-runs", 422, json=draft | {"fee_kind_ids": both})
    served.close(env.db.get_one(RegisterFeeRun, uuid.UUID(run["id"])))
    env.db.commit()
    for books, found in ((friends, 1), (str(served.account_id), 0)):
        page = send("GET", "fee-charges", params={"books_id": books})
        assert page["total"] == found
        assert all(row["legal_entity"] == NAME for row in page["items"])


def test_the_names_are_read_once_for_a_whole_list(env: Env, served: Club) -> None:
    """Kinds and charges of several associations take as many queries as those of one."""
    account_id = served.account_id
    env.client.get(f"{BASE}/fee-kinds", headers=env.headers)  # the first request reads more
    counts = []
    for number in range(2):
        for each in range(1 + 2 * number):
            books = AccountingBooks(
                id=uuid.uuid4(), account_id=account_id, name=f"Verein {number}{each}"
            )
            env.db.add(books)
            env.db.flush()
            kind = served.kind(f"Beitrag {number}{each}", "5.00", accounting_books_id=books.id)
            served.assign(served.person(f"Person {number}{each}"), kind)
            served.closed(kind)
        env.db.commit()
        for path in ("fee-kinds", "fee-charges", "fee-runs"):
            env.db.expire_all()
            with count_queries(env.db.get_bind()) as statements:
                assert env.client.get(f"{BASE}/{path}", headers=env.headers).status_code == 200
            counts.append(len(statements))
    assert counts[:3] == counts[3:]


# ---- pages ---------------------------------------------------------------------------------


def sign_in(env: Env, settings: Settings) -> None:
    """Logs the member in.

    :param env: The test world.
    :param settings: Settings of the app.
    """
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)


def test_the_pages_say_nothing_while_the_club_is_alone(env: Env, served: Club) -> None:
    """A club without a further legal entity never reads the word."""
    kind = served.kind()
    anna = served.payer("Anna", kind)
    draft = served.draft(kind)
    env.db.commit()
    sign_in(env, served.settings)
    for path in ("fee-kinds", "fee-runs", f"fee-runs/{draft.id}", "fee-charges?status=all"):
        page = env.client.get(f"{WEB}/{path}")
        assert page.status_code == 200 and "Rechtsträger" not in page.text, path
    sheet = env.client.get(f"{WEB}/people/{anna.id}").text
    assert "Rechtsträger" not in sheet and "Weitere Mandate" not in sheet


def test_the_pages_work_for_both(env: Env, served: Club) -> None:
    """Creditor data, kind, mandate and run of the association through the forms."""
    friends = add_friends(env.db, served.settings, served.account_id, complete=False)
    yearly = served.kind()
    anna = served.payer("Anna", yearly)
    env.db.commit()
    sign_in(env, served.settings)

    def post(path: str, **data: object) -> None:
        """Sends a form that has to work."""
        answer = env.client.post(f"{WEB}/{path}", data=data, follow_redirects=False)
        assert answer.status_code == 303, answer.text

    post("fee-kinds/settings", books_id=str(friends), creditor_id=OTHER_CREDITOR, iban=OTHER_IBAN)
    env.db.expire_all()
    assert env.db.get_one(RegisterCreditor, friends).creditor_id == OTHER_CREDITOR
    assert env.db.get_one(RegisterSettings, served.account_id).creditor_id == CREDITOR

    values = {"rhythm": "yearly", "due_month": "2", "due_day": "1"}
    post("fee-kinds", name="Förderbeitrag", amount="24,00", books_id=str(friends), **values)
    support = env.db.scalars(
        select(RegisterFeeKind).where(RegisterFeeKind.name == "Förderbeitrag")
    ).one()
    assert support.books_id == friends
    # A form without the field leaves the legal entity
    post(f"fee-kinds/{support.id}", name="Förderer", amount="24,00", **values)
    env.db.expire_all()
    assert (support.name, support.books_id) == ("Förderer", friends)
    page = env.client.get(f"{WEB}/fee-kinds").text
    assert page.count(f'name="books_id" value="{friends}"') == 1 and OTHER_IBAN not in page
    assert NAME in page and 'id="creditor-id"' in page

    post(f"people/{anna.id}/bank/mandates/{friends}", mandate_date=SIGNED.isoformat())
    served.assign(anna, support)
    env.db.commit()
    sheet = env.client.get(f"{WEB}/people/{anna.id}").text
    assert "Weitere Mandate" in sheet and "04.05.2026" in sheet and NAME in sheet

    # Only the kinds of the club are ticked beforehand, as a run is for one of them
    runs = env.client.get(f"{WEB}/fee-runs").text
    assert f'value="{yearly.id}" checked' in runs and f'value="{support.id}" checked' not in runs
    run = served.closed(support, title="Förderbeiträge")
    env.db.commit()
    for path in ("fee-runs", f"fee-runs/{run.id}", "fee-charges?status=all"):
        page = env.client.get(f"{WEB}/{path}")
        assert page.status_code == 200 and NAME in page.text, path
    only_club = env.client.get(f"{WEB}/fee-charges?status=all&entity={served.account_id}").text
    assert "Förderer" not in only_club
    assert run.status == FeeRunStatus.CLOSED


def test_a_mandate_of_another_club_or_without_the_right_is_404(env: Env, served: Club) -> None:
    """Neither the page nor the API tell whether the person or the books exist."""
    friends = add_friends(env.db, served.settings, served.account_id)
    anna = served.payer("Anna", served.kind())
    account = create_account(env.db, "Brassband Musterhausen", [make_user(env.db, "Vorstand")])
    other = make_club(env.db, served.settings, "musterhausen", account)
    stranger = other.person("Berta")
    foreign = add_friends(env.db, served.settings, account.id)
    env.db.commit()
    sign_in(env, served.settings)
    for person, books in ((stranger.id, friends), (anna.id, foreign), (stranger.id, foreign)):
        path = f"people/{person}/bank/mandates/{books}"
        data = {"mandate_date": SIGNED.isoformat()}
        assert env.client.post(f"{WEB}/{path}", data=data).status_code == 404
        answer = env.client.patch(f"{BASE}/{path}", json=data, headers=env.headers)
        assert answer.status_code == 404
    for body in ({}, {"account_holder": "Verein"}):
        wanted = body | {"books_id": str(foreign)}
        answer = env.client.patch(f"{BASE}/fee-settings", json=wanted, headers=env.headers)
        assert answer.status_code == 404
    assert env.db.scalars(select(RegisterMandate)).all() == []
    bank = env.db.get_one(RegisterBankAccount, anna.id)
    assert bank.payment_method == PaymentMethod.DIRECT_DEBIT
