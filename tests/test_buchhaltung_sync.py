# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the offline sync of the books for the apps (#706).

The app of the treasurer gets the books, the one of a member the own expense claims and nothing of
anybody else. Changes go through the services as the routes make them. Names, IBANs and amounts are
invented.
"""

import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.accounting_helpers import PDF, Books, make_books
from tests.api_helpers import API_SUBJECT
from tests.bank_helpers import MEMBER_IBAN, OWN_IBAN, Move, camt
from tests.donation_helpers import give, make_donor
from tests.expense_helpers import SPENT, approve, hand_in
from tests.factories import make_group, make_user
from tests.test_buchhaltung_entries_api import BASE, Api
from tests.test_buchhaltung_expenses_api import (  # noqa: F401
    MINE,
    anna,
    api_as,
    books,
    kim,
    send,
)
from tutti.change_sync import CHANGES_RETENTION, DELTA, Cursor
from tutti.groups.accounts import create_account
from tutti.iban import iban_hint
from tutti.models import (
    Account,
    AccountingExpenseClaim,
    AccountingProposal,
    AccountingSyncDeletion,
    DonationKind,
    EntryDirection,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import (
    bank_imports,
    budget,
    cost_centers,
    donations,
    entries,
    expenses,
    ledger_groups,
    years,
)
from tutti.modules.buchhaltung.bank_csv import CsvMapping
from tutti.modules.buchhaltung.documents import link_document, unlink_document
from tutti.modules.buchhaltung.ledgers import update_ledger
from tutti.modules.buchhaltung.sync import Scope
from tutti.sync_view import condensed

SYNC = "/sync"
OWN = f"{MINE}/sync"
LISTS = (
    *("fiscal_years", "ledger_groups", "ledger_accounts", "money_accounts", "cost_centers"),
    *("documents", "entries", "proposals", "expenses"),
)


@pytest.fixture
def keeper(app: FastAPI, client: TestClient, books: Books) -> Api:  # noqa: F811
    """Gives the app of a treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def full(api: Api, path: str = SYNC, limit: int = 1000) -> tuple[dict[str, list], str]:
    """Runs a full sync over all its pages.

    :param api: The client.
    :param path: Path of the sync.
    :param limit: Entries per page.
    :return: Lists by name and the cursor for the deltas.
    """
    found: dict[str, list] = {}
    page = api("GET", f"{path}?limit={limit}")
    while True:
        assert page["full"] is True
        for name, rows in page.items():
            if isinstance(rows, list):
                found.setdefault(name, []).extend(rows)
        if not page["has_more"]:
            return found, page["cursor"]
        page = api("GET", f"{path}?limit={limit}&since={page['cursor']}")


def delta(api: Api, cursor: str, path: str = SYNC) -> dict[str, Any]:
    """Asks for what changed, all of it on one page.

    :param api: The client.
    :param cursor: Cursor of the previous answer.
    :param path: Path of the sync.
    :return: The lists that are not empty, and the cursor.
    """
    page = api("GET", f"{path}?limit=1000&since={cursor}")
    assert (page["full"], page["has_more"]) == (False, False)
    return {name: value for name, value in page.items() if value}


def test_the_treasurer_gets_the_whole_books(keeper: Api, books: Books, anna: User) -> None:  # noqa: F811
    """Everything comes once, over many small pages, and names each other by id."""
    receipt = books.document()
    entry = books.booked("30.00", document_ids=(receipt.id,), no_document_reason="")
    books.draft("12.00")
    claim = hand_in(books, anna, "18.00")
    books.db.commit()

    found, cursor = full(keeper, limit=17)

    assert set(found) == {*LISTS, "deleted"} and not found["deleted"]
    for rows in (found[name] for name in LISTS):
        assert len({row["id"] for row in rows}) == len(rows)
    assert len(found["ledger_accounts"]) > 50
    assert [year["name"] for year in found["fiscal_years"]] == [books.year.name]
    shown = next(row for row in found["entries"] if row["id"] == str(entry.id))
    assert (shown["number"], shown["status"]) == (entry.display_number, "booked")
    assert shown["document_ids"] == [str(receipt.id)]
    assert shown["lines"][0]["ledger_account_id"] == str(books.ledger("68200").id)
    assert shown["money_account_id"] in {row["id"] for row in found["money_accounts"]}
    assert {row["number"] for row in found["entries"]} == {entry.display_number, None}
    mine = found["expenses"][0]
    assert (mine["number"], mine["member_name"]) == (claim.label, "Anna Beispiel")
    assert mine["version"] == claim.change_seq
    assert set(delta(keeper, cursor)) == {"cursor"}


def test_no_bank_data_travels(keeper: Api, books: Books, anna: User) -> None:  # noqa: F811
    """Neither an IBAN nor its last digits nor the holder, for the treasurer and for the member."""
    hand_in(books, anna, account_holder="Oma Beispiel")
    hand_in(books, books.db.scalars(select(User).where(User.oidc_subject == API_SUBJECT)).one())
    for path in (SYNC, OWN):
        text = keeper.client.get(BASE + path, headers=keeper.headers).text
        assert "Kaffee" in text and "Oma" not in text and "iban" not in text
        for iban in (MEMBER_IBAN, OWN_IBAN):
            assert iban not in text and iban_hint(iban) not in text


def test_a_statement_does_not_give_its_account_away(keeper: Api, books: Books) -> None:  # noqa: F811
    """Banks name the file after the account number."""
    content = camt([Move(SPENT, "-4.90")], opening=None, iban=OWN_IBAN)
    bank_imports.import_statement(
        books.db, books.settings, books.group, books.bank.id, content, f"{OWN_IBAN}_2027.xml"
    )
    books.db.commit()
    page = keeper("GET", f"{SYNC}?limit=1000")
    assert [row["filename"] for row in page["documents"]] == ["Kontoauszug.xml"]
    assert OWN_IBAN not in str(page)


def test_a_delta_brings_changes_and_deletions(keeper: Api, books: Books) -> None:  # noqa: F811
    """A new, a changed and a deleted draft, a renamed cost center, a receipt that is added."""
    books_id = books.group.books_id
    kept, gone = books.draft("10.00"), books.draft("11.00")
    books.db.commit()
    _found, cursor = full(keeper)
    gone_id = gone.id

    entries.delete_draft(books.db, books.group, gone)
    cost_centers.update_cost_center(books.db, books_id, books.festival.id, {"name": "Herbstfest"})
    new = books.draft("13.00")
    books.db.commit()
    page = delta(keeper, cursor)

    assert [row["id"] for row in page["entries"]] == [str(new.id)]
    assert [row["name"] for row in page["cost_centers"]] == ["Herbstfest"]
    assert page["deleted"] == [{"kind": "entry", "id": str(gone_id)}]

    entries.book_entry(books.db, books.group, kept)
    books.db.commit()
    page = delta(keeper, page["cursor"])
    # Its fiscal year counts the numbers
    assert set(page) == {"entries", "fiscal_years", "cursor"}
    assert page["entries"][0]["number"] == kept.display_number


def test_opening_balances_and_budget_come_with_their_year(keeper: Api, books: Books) -> None:  # noqa: F811
    """Setting, changing and deleting them brings the year again (#1064)."""
    db, year, bank = books.db, books.year, books.bank
    db.commit()
    _found, cursor = full(keeper)

    years.set_opening_balances(db, year, {bank.id: Decimal("250.00")})
    line = budget.create_line(
        db,
        books.group.books_id,
        year.id,
        amount=Decimal("90.00"),
        ledger_account_id=books.ledger("68200").id,
        note="Noten",
    )
    db.commit()
    page = delta(keeper, cursor)

    assert set(page) == {"fiscal_years", "cursor"}
    shown = page["fiscal_years"][0]
    assert {"money_account_id": str(bank.id), "amount": "250.00"} in shown["opening_balances"]
    assert shown["budget_lines"] == [
        {
            "id": str(line.id),
            "ledger_account_id": str(line.ledger_account_id),
            "ledger_group_id": None,
            "cost_center_id": None,
            "amount": "90.00",
            "note": "Noten",
        }
    ]
    assert delta(keeper, page["cursor"]) == {"cursor": page["cursor"]}

    db.delete(line)
    db.commit()
    db.expire_all()  # The test and the app share a session, a request has its own
    assert delta(keeper, page["cursor"])["fiscal_years"][0]["budget_lines"] == []


def test_references_the_database_empties_reach_the_app(keeper: Api, books: Books) -> None:  # noqa: F811
    """A deleted group of ledger accounts and a deleted group of the club."""
    db, books_id = books.db, books.group.books_id
    group = ledger_groups.create_group(db, books_id, name="Noten", direction=EntryDirection.OUT)
    ledger = books.ledger("68200")
    update_ledger(db, books_id, ledger.id, {"ledger_group_id": group.id})
    youth = make_group(db, "jugend", "Jugendkapelle", db.get_one(Account, books.group.account_id))
    proposal = AccountingProposal(
        books_id=books_id,
        source_kind="noten.score_set",
        source_id=uuid.uuid4(),
        group_id=youth.id,
        direction=EntryDirection.OUT,
        amount=20,
    )
    db.add(proposal)
    db.commit()
    _found, cursor = full(keeper)

    ledger_groups.delete_group(db, books_id, group.id)
    db.delete(youth)
    db.commit()
    # The requests of the test share this session, the database emptied the references past it
    db.expire_all()
    page = delta(keeper, cursor)

    changed = {row["id"]: row["ledger_group_id"] for row in page["ledger_accounts"]}
    assert changed == {str(ledger.id): None}
    assert [row["group_id"] for row in page["proposals"]] == [None]
    centers = [row for row in page["cost_centers"] if row["name"] == "Jugendkapelle"]
    assert [(row["group_id"], row["archived"]) for row in centers] == [(None, True)]
    assert page["deleted"] == [{"kind": "ledger_group", "id": str(group.id)}]


def test_a_receipt_says_whether_it_waits(keeper: Api, books: Books, anna: User) -> None:  # noqa: F811
    """It comes again when a donation, an entry or a proposal starts or stops naming it (#1461)."""
    db, group = books.db, books.group
    first, second = books.document("erste.pdf"), books.document("zweite.pdf")
    db.commit()
    found, cursor = full(keeper)
    assert [row["waiting"] for row in found["documents"]] == [True, True]
    changed_at = {row["id"]: row["updated_at"] for row in found["documents"]}

    def told() -> dict[str, bool]:
        """Reads the receipts of the next delta, their own time of change stays.

        :return: Whether each waits, by file name.
        """
        nonlocal cursor
        db.commit()
        page = delta(keeper, cursor)
        cursor = page["cursor"]
        rows = page.get("documents", [])
        assert all(row["updated_at"] == changed_at[row["id"]] for row in rows)
        inbox = keeper("GET", "/documents?unlinked=true")["items"]
        assert {row["filename"] for row in rows if row["waiting"]} <= {
            row["filename"] for row in inbox
        }
        return {row["filename"]: row["waiting"] for row in rows}

    donor = make_donor(books, anna)
    gift = give(books, donor, "750.00", DonationKind.IN_KIND, document_id=first.id)
    assert told() == {"erste.pdf": False}
    values = donations.DonationValues(
        donor.id,
        DonationKind.IN_KIND,
        gift.amount,
        gift.donated_on,
        description=gift.description,
        condition=gift.condition,
        origin=gift.origin,
        valuation=gift.valuation,
        purchase_price=gift.purchase_price,
    )
    donations.update_donation(db, group, gift.id, replace(values, document_id=second.id))
    assert told() == {"erste.pdf": True, "zweite.pdf": False}
    donations.update_donation(
        db, group, gift.id, replace(values, document_id=second.id, purpose="Jugend")
    )
    assert told() == {}
    donations.delete_donation(db, group, gift.id)
    assert told() == {"zweite.pdf": True}

    draft = books.draft("10.00", document_ids=(first.id,))
    assert told() == {"erste.pdf": False}
    unlink_document(db, group, draft, first)
    assert told() == {"erste.pdf": True}
    link_document(db, group, draft, first)
    assert told() == {"erste.pdf": False}
    entries.delete_draft(db, group, draft)
    assert told() == {"erste.pdf": True}

    proposal = AccountingProposal(
        books_id=group.books_id,
        source_kind="noten.score_set",
        source_id=uuid.uuid4(),
        direction=EntryDirection.OUT,
        amount=20,
        document_id=first.id,
    )
    db.add(proposal)
    assert told() == {"erste.pdf": False}
    # Written without having read the proposal in this session before
    db.expire_all()
    db.get_one(AccountingProposal, proposal.id).document_id = None
    assert told() == {"erste.pdf": True}
    proposal.document_id = first.id
    assert told() == {"erste.pdf": False}
    db.delete(proposal)
    assert told() == {"erste.pdf": True}


def test_a_statement_does_not_wait(keeper: Api, books: Books) -> None:  # noqa: F811
    """The file of the bank waits only until it is read, in one step or after its columns."""
    content = camt([Move(SPENT, "-4.90")], opening=None, iban=OWN_IBAN)
    bank_imports.import_statement(
        books.db, books.settings, books.group, books.bank.id, content, "auszug.xml"
    )
    books.db.commit()
    found, cursor = full(keeper)
    assert [row["waiting"] for row in found["documents"]] == [False]

    content = b"Tag;Wer;Wert\n04.05.2026;Eva;5,00\n"
    kept = bank_imports.store_file(books.db, books.settings, books.group, content, "bank.csv")
    books.db.commit()
    page = delta(keeper, cursor)
    assert [(row["id"], row["waiting"]) for row in page["documents"]] == [(str(kept.id), True)]
    mapping = CsvMapping(booked_on="Tag", amount="Wert", counterparty="Wer")
    bank_imports.import_stored(
        books.db, books.settings, books.group, books.bank.id, kept.id, mapping
    )
    books.db.commit()
    page = delta(keeper, page["cursor"])
    assert [(row["id"], row["waiting"]) for row in page["documents"]] == [(str(kept.id), False)]


def test_a_member_gets_the_own_claims_only(
    app: FastAPI,
    client: TestClient,
    books: Books,  # noqa: F811
    anna: User,  # noqa: F811
    kim: User,  # noqa: F811
) -> None:
    """Neither the claims of others nor their deletion, and nothing of the books."""
    api = api_as(app, client, books)
    me = books.db.scalars(select(User).where(User.oidc_subject == API_SUBJECT)).one()
    mine = hand_in(books, me, "20.00", cost_center_id=books.band.id)
    other = hand_in(books, anna, "99.00")
    found, cursor = full(api, OWN)
    assert set(found) == {"expenses", "deleted"}
    assert [row["id"] for row in found["expenses"]] == [str(mine.id)]
    assert found["expenses"][0]["cost_center_name"] == books.band.name
    assert "member_name" not in found["expenses"][0]
    api("GET", SYNC, status=403)

    books_id = books.group.books_id
    expenses.delete_claim(books.db, books.settings, books_id, other.id, anna)
    books.booked("5.00")
    books.db.commit()
    assert set(delta(api, cursor, OWN)) == {"cursor"}

    approve(books, mine, kim)
    page = delta(api, cursor, OWN)
    assert [row["status"] for row in page["expenses"]] == ["approved"]


def test_a_member_hears_of_the_own_deletion(app: FastAPI, client: TestClient, books: Books) -> None:  # noqa: F811
    """A claim deleted on the website goes from the phone as well."""
    api = api_as(app, client, books)
    me = books.db.scalars(select(User).where(User.oidc_subject == API_SUBJECT)).one()
    mine = hand_in(books, me)
    _found, cursor = full(api, OWN)
    expenses.delete_claim(books.db, books.settings, books.group.books_id, mine.id, me)
    books.db.commit()
    assert delta(api, cursor, OWN)["deleted"] == [{"kind": "expense", "id": str(mine.id)}]


def test_another_club_never_appears(keeper: Api, books: Books) -> None:  # noqa: F811
    """Neither its books nor what was deleted there."""
    club = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", club)
    draft = other.draft("77.00")
    other.db.commit()
    found, cursor = full(keeper)
    assert not found["entries"] and len(found["money_accounts"]) == 2
    entries.delete_draft(other.db, other.group, draft)
    other.db.commit()
    assert set(delta(keeper, cursor)) == {"cursor"}


@pytest.mark.parametrize("cursor", ["!!", "e30", "WyJhIiwgImZ1bGwiLCAxLCAwLCAwLCBbXSwgIiJd"])
def test_a_damaged_cursor_is_gone(keeper: Api, cursor: str) -> None:
    """Garbage, a wrong shape and a kind that is none answer 410 with the code."""
    answer = keeper("GET", f"{SYNC}?since={cursor}", status=410)
    assert answer["detail"]["code"] == "cursor_expired"


def _of_member(books: Books, cursor: Cursor) -> Cursor:  # noqa: F811
    """Gives the cursor another scope."""
    scope = Scope(books.group.books_id, uuid.uuid4())
    rights = cursor.view.removeprefix(f"{books.group.books_id}:")
    return Cursor(DELTA, 0, cursor.seq, f"{scope.name}{rights}")


def _ahead(books: Books, cursor: Cursor) -> Cursor:  # noqa: F811
    """Moves the cursor past the counter."""
    return Cursor(DELTA, 0, cursor.seq + 1000, cursor.view)


def _after_rights(books: Books, cursor: Cursor) -> Cursor:  # noqa: F811
    """Moves the cursor to a view with other rights."""
    scope = cursor.view.rpartition(":")[0]
    return replace(cursor, view=f"{scope}:{condensed('other rights')}")


def _after_months(books: Books, cursor: Cursor) -> Cursor:  # noqa: F811
    """Lets the record of a deletion expire."""
    draft = books.draft("3.00")
    books.db.commit()
    entries.delete_draft(books.db, books.group, draft)
    books.db.execute(
        update(AccountingSyncDeletion).values(
            deleted_at=utc_now() - CHANGES_RETENTION - timedelta(days=1)
        )
    )
    return cursor


@pytest.mark.parametrize("change", [_of_member, _ahead, _after_rights, _after_months])
def test_a_cursor_that_cannot_go_on_is_gone(
    keeper: Api,
    books: Books,  # noqa: F811
    change: Callable[[Books, Cursor], Cursor],
) -> None:
    """The app syncs in full then, and that works."""
    _found, text = full(keeper)
    cursor = change(books, Cursor.decode(text))
    books.db.commit()
    keeper("GET", f"{SYNC}?since={cursor.encode()}", status=410)
    _found, text = full(keeper)
    assert set(delta(keeper, text)) == {"cursor"}
    assert not books.db.scalars(select(AccountingSyncDeletion)).all()


def test_a_member_who_syncs_often_never_falls_behind(
    keeper: Api,
    books: Books,  # noqa: F811
    anna: User,  # noqa: F811
) -> None:
    """Changes of others are not told, but they count as seen, so their expiry costs nothing."""
    _found, cursor = full(keeper, OWN)
    claim = hand_in(books, anna)
    books.db.commit()
    expenses.delete_claim(books.db, books.settings, books.group.books_id, claim.id, anna)
    books.db.commit()
    page = delta(keeper, cursor, OWN)
    assert set(page) == {"cursor"} and page["cursor"] != cursor
    books.db.execute(
        update(AccountingSyncDeletion).values(
            deleted_at=utc_now() - CHANGES_RETENTION - timedelta(days=1)
        )
    )
    books.db.commit()
    assert set(delta(keeper, page["cursor"], OWN)) == {"cursor"}
    keeper("GET", f"{OWN}?since={cursor}", status=410)


def test_an_empty_cursor_starts_in_full(keeper: Api) -> None:
    """An app may send the parameter without a value."""
    assert keeper("GET", f"{SYNC}?since=")["full"] is True


def test_sending_a_claim_again_changes_nothing(
    app: FastAPI,
    client: TestClient,
    books: Books,  # noqa: F811
) -> None:
    """The answer got lost: 200 with the first claim; the id of somebody else is refused."""
    me = api_as(app, client, books)
    sent = {"client_id": str(uuid.uuid4()), "iban": MEMBER_IBAN}
    first = send(me, MINE, 201, **sent)
    assert first["client_id"] == sent["client_id"]
    again = send(me, MINE, 200, amount="99.00", **sent)
    assert (again["id"], again["amount"]) == (first["id"], "25.00")
    assert len(books.db.scalars(select(AccountingExpenseClaim)).all()) == 1

    somebody = api_as(app, client, books, subject="sub-somebody")
    fields = {"amount": "1", "spent_on": SPENT.isoformat(), "purpose": "Tee", **sent}
    answer = somebody.client.post(
        BASE + MINE,
        data=fields,
        files={"file": ("bon.pdf", PDF, "application/pdf")},
        headers=somebody.headers,
    )
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "client_id_taken"
