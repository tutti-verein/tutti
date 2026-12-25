# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the API and the MCP tools of the proposals and of the state at a purchase (#697).

When a proposal is made and what happens to its receipt is tested on the services in
``test_buchhaltung_sources.py``; here it is about answers, rights and statuses.
"""

# ruff: noqa: F811
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, Books, make_books
from tests.api_helpers import api_member, bearer, use_fake_idp
from tests.bank_helpers import SHOP_IBAN, Move
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.test_buchhaltung_bank import only
from tests.test_buchhaltung_entries_api import Api
from tests.test_buchhaltung_locking_api import api_as
from tests.test_buchhaltung_sources import books, buy, buy_item, proposal_of, take_over  # noqa: F401
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import FakeIdp, idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import AccountingProposal, Membership, ProposalStatus, Role, ScoreSet
from tutti.modules import switch_modules
from tutti.modules.inventar.loans import path_of
from tutti.modules.noten.catalog.service import delete_score_set

LIST = "/proposals"
# Answer of catching up when every purchase of the period has its proposal
NOTHING = {
    "created": 0,
    "skipped": 0,
    "left": 0,
    "failed": 0,
    "proposals": [],
    "updated": [],
    "removed": [],
}


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books) -> Api:
    """Gives a client with the token of the treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def waiting(api: Api) -> dict[str, int]:
    """Gives the tasks of the start page that come from proposals.

    :param api: The client.
    :return: Number per kind.
    """
    tasks = api("GET", "/overview")["tasks"]
    return {row["kind"]: row["count"] for row in tasks if row["kind"].endswith("_proposals")}


def entry_of(books: Books, proposal: dict[str, Any], **more: Any) -> dict[str, Any]:
    """Takes the values of a proposal over into a new entry, as an app does.

    :param books: The books.
    :param proposal: The proposal of the API.
    :param more: Further or other fields.
    :return: The body.
    """
    line = proposal["lines"][0]
    names = ("ledger_account_id", "cost_center_id", "amount")
    return {
        "booked_on": DAY.isoformat(),
        "direction": proposal["direction"],
        "amount": proposal["amount"],
        "money_account_id": str(books.bank.id),
        "lines": [{name: line[name] for name in names}],
        "text": proposal["text"],
        "counterparty": proposal["counterparty"],
        "document_ids": [proposal["document"]["id"]] if proposal["document"] else [],
        "proposal_id": proposal["id"],
        "proposal_version": proposal["version"],
        **more,
    }


def with_inventory(books: Books) -> None:
    """Switches the inventory on, which the books of the tests do without.

    :param books: The books.
    """
    switch_modules(books.db, books.group, [*books.group.enabled_modules, "inventar"])
    books.db.commit()


# ---- proposals -----------------------------------------------------------------------------


def test_a_purchase_is_listed_booked_and_changed(api: Api, books: Books) -> None:
    """The treasurer books it; a later change is a hint that waits to be confirmed."""
    score_set = buy(books)
    [row] = api("GET", f"{LIST}?status=open")["items"]
    assert row["source"] == {
        "kind": "noten.score_set",
        "topic": "score_purchase",
        "id": str(score_set.id),
        "group_id": str(books.group.id),
        "group_name": books.group.name,
        "exists": True,
        # The treasurer reads the score sets as every member does
        "path": f"/g/beispiel/scores/{score_set.id}",
    }
    assert (row["amount"], row["occurred_on"]) == ("120.50", DAY.isoformat())
    assert (row["counterparty"], row["external_reference"]) == ("Musikhaus Beispiel", "RE-4711")
    assert row["document"]["filename"] == "rechnung.pdf"
    assert row["lines"][0]["cost_center_id"] == str(books.band.id)
    assert not row["may_be_asset"]
    assert waiting(api) == {"open_proposals": 1}

    entry = api("POST", "/entries", entry_of(books, row), 201)
    assert [each["id"] for each in entry["proposals"]] == [row["id"]]
    assert api("GET", f"{LIST}?status=open")["total"] == 0
    taken = api("GET", f"{LIST}/{row['id']}")
    assert (taken["status"], taken["entry"]["id"]) == ("accepted", entry["id"])
    assert api("GET", f"{LIST}/{row['id']}/candidates") == []

    score_set.purchase_cost = Decimal("99")
    books.db.commit()
    assert api("GET", f"{LIST}?status=open")["total"] == 0
    [changed] = api("GET", f"{LIST}?status=changed")["items"]
    assert (changed["status"], changed["amount"]) == ("changed", "99.00")
    assert waiting(api) == {"changed_proposals": 1}
    assert api("GET", f"/entries/{entry['id']}")["amount"] == "120.50"
    seen = {"version": changed["version"]}
    api("POST", f"{LIST}/{row['id']}/confirm", {"version": row["version"]}, 409)
    assert api("POST", f"{LIST}/{row['id']}/confirm", seen)["status"] == "accepted"
    assert waiting(api) == {}


def test_a_change_while_the_form_was_open_is_not_lost(api: Api, books: Books) -> None:
    """The entry keeps the values that were seen, the proposal says that they are old."""
    score_set = buy(books)
    [row] = api("GET", LIST)["items"]
    score_set.purchase_cost = Decimal("99")
    books.db.commit()
    entry = api("POST", "/entries", entry_of(books, row), 201)
    after = api("GET", f"{LIST}/{row['id']}")
    assert (after["status"], after["amount"]) == ("changed", "99.00")
    assert after["entry"]["id"] == entry["id"]


def test_a_proposal_is_rejected_and_opened_again(api: Api, books: Books) -> None:
    """With a reason; a version that is old by now is refused."""
    buy(books)
    [row] = api("GET", LIST)["items"]
    path = f"{LIST}/{row['id']}"
    api("POST", f"{path}/reject", {"reason": ""}, 422)
    api("POST", f"{path}/reject", {"reason": "Privat", "version": row["version"] - 1}, 409)
    done = api("POST", f"{path}/reject", {"reason": "Privat", "version": row["version"]})
    assert (done["status"], done["reason"]) == ("rejected", "Privat")
    assert done["decided_by_name"] and done["decided_at"]
    assert api("GET", f"{LIST}?status=rejected")["total"] == 1
    api("POST", f"{path}/reject", {"reason": "Nochmal"}, 409)
    api("POST", f"{path}/confirm", {}, 409)
    assert api("POST", f"{path}/reopen")["status"] == "open"
    api("POST", f"{path}/reopen", status=409)


def test_a_proposal_joins_an_entry_that_is_there(api: Api, books: Books) -> None:
    """The entry stays and gets the receipt; the same amount is offered first."""
    books.booked("40.00", booked_on=DAY)
    entry = books.booked("120.50", booked_on=DAY)
    books.db.commit()
    buy(books)
    [row] = api("GET", LIST)["items"]
    path = f"{LIST}/{row['id']}"
    assert [each["amount"] for each in api("GET", f"{path}/candidates")] == ["120.50", "40.00"]
    body = {"entry_id": str(entry.id), "version": row["version"]}
    assert api("POST", f"{path}/link", body)["entry"]["number"] == entry.display_number
    linked = api("GET", f"/entries/{entry.id}")
    assert row["document"]["id"] in [each["id"] for each in linked["documents"]]
    api("POST", f"{path}/link", body, 409)


def test_a_proposal_shows_the_payment_that_fits(api: Api, books: Books) -> None:
    """Both go into one entry."""
    paid = only(books, Move(DAY, "-120.50", "Musikhaus Beispiel", SHOP_IBAN, "RE-4711"))
    buy(books)
    [row] = api("GET", LIST)["items"]
    assert [each["bank_transaction_id"] for each in row["payments"]] == [str(paid.id)]
    both = entry_of(books, row, bank_transaction_ids=[str(paid.id)])
    entry = api("POST", "/entries", both, 201)
    assert entry["proposals"] and entry["bank_transactions"]


def test_a_dear_item_is_marked_and_older_ones_are_caught_up(api: Api, books: Books) -> None:
    """Catching up says how many there are and refuses a period the wrong way round."""
    with_inventory(books)
    item = buy_item(books)
    item.purchase_cost = Decimal("1200")
    books.db.commit()
    [row] = api("GET", LIST)["items"]
    assert row["may_be_asset"]
    books.db.query(AccountingProposal).delete()
    books.db.commit()
    period = {"starts_on": "2026-01-01", "ends_on": "2026-12-31"}
    planned = api("POST", f"{LIST}/catch-up", {**period, "dry_run": True})
    [new] = planned["proposals"]
    assert new["status"] == "open"
    assert (planned["created"], new["amount"], new["direction"]) == (1, "1200.00", "out")
    assert api("GET", LIST)["total"] == 0
    assert api("POST", f"{LIST}/catch-up", period) == planned
    assert api("POST", f"{LIST}/catch-up", period) == NOTHING
    turned = {"starts_on": "2026-12-31", "ends_on": "2026-01-01"}
    api("POST", f"{LIST}/catch-up", turned, 422)


def test_catching_up_names_what_changes_in_old_proposals(api: Api, books: Books) -> None:
    """The dry run tells of a proposal that missed a change, and of one whose purchase is gone."""
    sold = buy(books)
    missed, gone = proposal_of(books, buy(books)), proposal_of(books, sold)
    assert missed is not None and gone is not None
    right = missed.amount
    books.db.execute(
        update(AccountingProposal)
        .where(AccountingProposal.id == missed.id)
        .values(amount=right + 1, change_seq=0)
    )
    books.db.execute(
        update(AccountingProposal).where(AccountingProposal.id == gone.id).values(text="Verkauft")
    )
    # Past the session, so the proposal misses it. The purchase really has to go: if only the
    # proposal named another source, two proposals would share its receipt (#1072)
    books.db.execute(delete(ScoreSet).where(ScoreSet.id == sold.id))
    books.db.commit()
    period = {"starts_on": "2026-01-01", "ends_on": "2026-12-31"}
    planned = api("POST", f"{LIST}/catch-up", {**period, "dry_run": True})
    assert [row["amount"] for row in planned["updated"]] == [f"{right:.2f}"]
    assert [row["text"] for row in planned["removed"]] == ["Verkauft"]
    assert api("GET", f"{LIST}/{missed.id}")["amount"] == f"{right + 1:.2f}"
    assert api("POST", f"{LIST}/catch-up", period) == planned
    assert api("GET", f"{LIST}/{missed.id}")["amount"] == f"{right:.2f}"
    assert api("POST", f"{LIST}/catch-up", period) == NOTHING


def test_an_auditor_only_reads_proposals(app: FastAPI, client: TestClient, books: Books) -> None:
    """Every decision answers 403."""
    proposal = proposal_of(books, buy(books))
    assert proposal is not None
    api = api_as(app, client, books, "kassenpruefer")
    path = f"{LIST}/{proposal.id}"
    for readable in (LIST, path, f"{path}/candidates"):
        api("GET", readable)
    period = {"starts_on": "2026-01-01", "ends_on": "2026-12-31"}
    for target, body in (
        (f"{path}/reject", {"reason": "x"}),
        (f"{path}/reopen", None),
        (f"{path}/confirm", {}),
        (f"{path}/link", {"entry_id": str(proposal.id)}),
        (f"{LIST}/catch-up", period),
    ):
        api("POST", target, body, 403)


def test_proposals_of_another_club_do_not_exist(api: Api, books: Books) -> None:
    """On every path and in every body."""
    account = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", account)
    foreign = proposal_of(other, buy(other))
    assert foreign is not None
    path = f"{LIST}/{foreign.id}"
    api("GET", path, status=404)
    api("GET", f"{path}/candidates", status=404)
    mine = books.booked("120.50", booked_on=DAY)
    books.db.commit()
    for action, body in (
        ("reject", {"reason": "x"}),
        ("reopen", None),
        ("confirm", {}),
        ("link", {"entry_id": str(mine.id)}),
    ):
        api("POST", f"{path}/{action}", body, 404)
    assert api("GET", LIST)["total"] == 0
    buy(books)
    [row] = api("GET", LIST)["items"]
    api("POST", "/entries", entry_of(books, row, proposal_id=str(foreign.id)), 404)
    theirs = other.booked("120.50", booked_on=DAY)
    books.db.commit()
    api("POST", f"{LIST}/{row['id']}/link", {"entry_id": str(theirs.id)}, 404)


# ---- state at the purchase -----------------------------------------------------------------


def ask(
    app: FastAPI, client: TestClient, books: Books, role: str, status: int = 200, **query: Any
) -> Any:
    """Asks for the state of purchases as a member with a role.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :param role: Role of the member.
    :param status: Expected status.
    :param query: Parameters.
    :return: The answer.
    """
    fake = FakeIdp()
    use_fake_idp(app, books.settings, fake)
    level = Role.EDITOR if role == "editor" else Role.MEMBER
    subject, more = str(uuid.uuid4()), () if role == "editor" else (role,)
    api_member(books.db, books.group, level, subject=subject, extra_roles=more)
    headers = bearer(fake.token(sub=subject))
    answer = client.get("/api/v1/g/beispiel/accounting-status", params=query, headers=headers)
    assert answer.status_code == status, answer.text
    return answer.json()


def test_who_edits_a_purchase_sees_its_state_only(
    app: FastAPI, client: TestClient, books: Books
) -> None:
    """Number, link and reason are for readers of the books."""
    score_set, plain = buy(books), buy(books, cost="0.00")
    proposal = proposal_of(books, score_set)
    assert proposal is not None
    proposal.status, proposal.reason = ProposalStatus.REJECTED, "Privat bezahlt"
    books.db.commit()
    query = {"kind": "noten.score_set", "source_ids": [str(score_set.id), str(plain.id)]}
    rejected, nothing = ask(app, client, books, "editor", **query)["sources"]
    assert (rejected["status"], rejected["reason"], rejected["path"]) == ("rejected", None, None)
    assert (rejected["proposal_id"], rejected["missing"]) == (None, None)
    assert (nothing["status"], nothing["missing"]) == ("none", "amount")
    ask(app, client, books, "kassier", 403, **query)
    with_inventory(books)
    ask(app, client, books, "editor", 403, kind="inventar.item", source_ids=str(score_set.id))
    ask(app, client, books, "editor", 422, kind="noten.piece", source_ids=str(score_set.id))
    ask(app, client, books, "editor", 422, kind="noten.score_set")
    # The name before #1285 is an unknown parameter, so the ids are missing
    old_name = {"kind": "noten.score_set", "source_id": str(score_set.id)}
    ask(app, client, books, "editor", 422, **old_name)


def test_the_state_is_silent_without_books_and_module(
    app: FastAPI, client: TestClient, books: Books
) -> None:
    """A club without books, a module that is off and the purchase of another group."""
    elsewhere = make_group(books.db, "jugend", account=books.group.account)
    foreign = buy(books, elsewhere)
    query = {"kind": "noten.score_set", "source_ids": str(foreign.id)}
    assert ask(app, client, books, "editor", **query) == {"keeps_books": True, "sources": []}
    switch_modules(books.db, books.group, {"noten"})
    books.db.commit()
    assert ask(app, client, books, "editor", **query) == {"keeps_books": False, "sources": []}
    switch_modules(books.db, books.group, {"inventar"})
    books.db.commit()
    ask(app, client, books, "editor", 404, **query)


def show(client: TestClient, books: Books, path: str, *roles: str) -> str:
    """Opens a page as a new member.

    :param client: Test client.
    :param books: The books.
    :param path: Path below the group.
    :param roles: Their roles.
    :return: The page with single spaces.
    """
    user = make_user(books.db, "Kim")
    level = Role.EDITOR if "editor" in roles else Role.MEMBER
    more = tuple(role for role in roles if role != "editor")
    add_member(books.db, books.group, user, level, extra_roles=more)
    log_in(client, user, books.settings)
    return " ".join(client.get(f"/g/beispiel{path}").text.split())


def test_the_score_set_shows_when_it_was_booked(
    client: TestClient, books: Books, db_session: Session
) -> None:
    """To who may edit it; the number only with the right to read the books."""
    score_set = buy(books)
    path = f"/scores/{score_set.id}"
    assert "noch nicht gebucht" in show(client, books, path, "editor")
    assert "noch nicht gebucht" not in show(client, books, path)
    proposal = proposal_of(books, score_set)
    assert proposal is not None
    entry = take_over(books, proposal)
    page = show(client, books, path, "editor")
    assert "gebucht am" in page and entry.display_number not in page
    page = show(client, books, path, "editor", "kassenpruefer")
    assert f'href="/g/beispiel/accounting/entries/{entry.id}">{entry.display_number}<' in page


def test_the_item_shows_its_state_and_what_is_missing(client: TestClient, books: Books) -> None:
    """Without a day there is no proposal, the page says so."""
    with_inventory(books)
    item = buy_item(books)
    path = path_of(item)
    page = show(client, books, path, "inventar")
    assert "noch nicht gebucht" in page
    books.db.query(AccountingProposal).delete()
    item.purchase_date = None
    books.db.commit()
    page = show(client, books, path, "inventar")
    assert "Ohne Datum entsteht kein Vorschlag" in page


# ---- MCP -----------------------------------------------------------------------------------


def test_the_assistant_works_through_proposals(
    app: FastAPI, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """Every tool plans first; a decision takes the version it has just read."""
    member(books.db, books.group, Role.EDITOR, extra_roles=("kassier",))
    score_set = buy(books)
    write = {"dry_run": False}
    with mcp_client(app, settings, books.db, idp) as client:

        def tool(name: str, **arguments: Any) -> Any:
            """Calls a tool.

            :param name: Its name.
            :param arguments: Arguments.
            :return: The answer.
            """
            return run(client, idp, name, arguments)

        [row] = tool("list_accounting_proposals")["items"]
        chosen = {"proposal": row["id"]}
        assert tool("get_accounting_proposal", **chosen, with_candidates=True)["amount"] == "120.50"
        planned = tool("reject_accounting_proposal", **chosen, reason="Privat")
        assert planned["would_reject"]["status"] == "open"
        done = tool("reject_accounting_proposal", **chosen, reason="Privat", **write)
        assert done["proposal"]["status"] == "rejected"
        assert tool("reopen_accounting_proposal", **chosen)["would_reopen"]["reason"] == "Privat"
        assert tool("reopen_accounting_proposal", **chosen, **write)["proposal"]["reason"] is None

        entry = books.booked("120.50", booked_on=DAY)
        books.db.commit()
        pair = chosen | {"entry": entry.display_number}
        assert tool("link_accounting_proposal", **pair)["would_link"]["id"] == row["id"]
        done = tool("link_accounting_proposal", **pair, **write)
        assert done["proposal"]["entry"]["id"] == str(entry.id)
        asked = {"kind": "noten.score_set", "sources": [str(score_set.id)]}
        [state] = tool("get_accounting_status", **asked)["sources"]
        assert (state["status"], state["number"]) == ("booked", entry.display_number)

        delete_score_set(books.db, score_set)
        books.db.commit()
        assert tool("confirm_accounting_proposal", **chosen)["would_confirm"]["status"] == "changed"
        done = tool("confirm_accounting_proposal", **chosen, **write)
        assert done["proposal"]["status"] == "accepted"
        assert "409" in refused(client, idp, "confirm_accounting_proposal", **chosen, **write)

        period = {"starts_on": "2026-01-01", "ends_on": date(2026, 12, 31).isoformat()}
        assert tool("catch_up_accounting_proposals", **period)["would_catch_up"] == NOTHING
        done = tool("catch_up_accounting_proposals", **period, **write)
        assert done["result"] == NOTHING


def test_looking_at_a_state_is_no_visit_to_the_leading_group(
    app: FastAPI, client: TestClient, books: Books
) -> None:
    """The right there is only read, the membership is not marked as used today."""
    youth = make_group(books.db, "jugend", "Jugendkapelle")
    score_set = buy(books, youth)
    fake = FakeIdp()
    use_fake_idp(app, books.settings, fake)
    subject = str(uuid.uuid4())
    for group, level, more in (
        (books.group, Role.MEMBER, ("kassier",)),
        (youth, Role.EDITOR, ()),
    ):
        user = member(books.db, group, level, subject=subject, extra_roles=more).user
    answer = client.get(
        "/api/v1/g/jugend/accounting-status",
        params={"kind": "noten.score_set", "source_ids": str(score_set.id)},
        headers=bearer(fake.token(sub=subject)),
    )
    assert answer.json()["sources"][0]["proposal_id"], answer.text
    seen = {
        row.group_id: row.last_seen_on
        for row in books.db.scalars(
            select(Membership)
            .where(Membership.user_id == user.id)
            .execution_options(populate_existing=True)
        )
    }
    assert seen[youth.id] is not None and seen[books.group.id] is None
