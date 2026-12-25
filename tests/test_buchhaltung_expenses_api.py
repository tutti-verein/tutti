# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes and MCP tools of the expense claims (#699).

The rules are tested on the services (``test_buchhaltung_expenses.py`` and
``…_expense_payments.py``); here it is about statuses, who sees what, other members and clubs and
what an assistant can and cannot do. Names, IBANs and amounts are invented.
"""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books
from tests.api_helpers import API_SUBJECT, FakeIdp, api_member, bearer, use_fake_idp
from tests.bank_helpers import MEMBER_IBAN, SHOP_IBAN
from tests.cash_helpers import member_with
from tests.expense_helpers import (
    SPENT,
    TODAY,
    approve,
    approved,
    ask_twice_from,
    hand_in,
    join,
    make_expense_books,
)
from tests.test_buchhaltung_entries_api import Api
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.models import (
    AccountingEntry,
    AccountingExpenseClaim,
    EntryStatus,
    QuotaProfile,
    Role,
    User,
)
from tutti.modules.buchhaltung import expenses
from tutti.modules.buchhaltung.access import APPROVE

MINE = "/my-expenses"
CLUB = "/expenses"
PAYMENTS = "/expense-payments"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
WRITE = {"dry_run": False}


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books that can pay, on 20 May.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_expense_books(db_session, settings, monkeypatch)


@pytest.fixture
def anna(books: Books) -> User:
    """Creates a member.

    :param books: The books.
    :return: The member.
    """
    return join(books, "Anna Beispiel")


@pytest.fixture
def kim(books: Books) -> User:
    """Creates the treasurer.

    :param books: The books.
    :return: The treasurer.
    """
    return join(books, "Kim Kasse", "kassier")


def api_as(
    app: FastAPI, client: TestClient, books: Books, *roles: str, subject: str = API_SUBJECT
) -> Api:
    """Gives a client with the token of a new member.

    :param app: The app.
    :param client: Test client.
    :param books: The books.
    :param roles: Further standard roles.
    :param subject: Subject of the member, another one for a second member in the same test.
    :return: The client.
    """
    fake = FakeIdp()
    use_fake_idp(app, books.settings, fake)
    api_member(books.db, books.group, Role.MEMBER, extra_roles=roles, subject=subject)
    return Api(client, bearer(fake.token(sub=subject, email=f"{subject}@example.org")))


def send(api: Api, path: str, status: int = 201, content: bytes = PDF, **data: Any) -> Any:
    """Hands in a claim as a form with its receipt.

    :param api: The client.
    :param path: ``MINE`` or ``CLUB``.
    :param status: Expected status.
    :param content: The receipt.
    :param data: Other fields of the form.
    :return: The answer.
    """
    fields = {"amount": "25.00", "spent_on": SPENT.isoformat(), "purpose": "Kaffee", **data}
    files = {"file": ("bon.pdf", content, "application/pdf")}
    return api("POST", path, status=status, files=files, data=fields)


# ---- the member ----------------------------------------------------------------------------


def test_a_member_hands_in_and_answers(
    app: FastAPI, client: TestClient, books: Books, kim: User
) -> None:
    """From the receipt over a question to the answer, a new receipt and deleting it."""
    api = api_as(app, client, books)
    (center,) = [
        row
        for row in api("GET", f"{MINE}/cost-centers")["cost_centers"]
        if row["id"] == str(books.band.id)
    ]
    sent = send(api, MINE, iban=MEMBER_IBAN, cost_center_id=center["id"], remember="true")
    assert (sent["number"], sent["status"], sent["cost_center_name"]) == (
        "AL-00001",
        "submitted",
        center["name"],
    )
    assert sent["iban"] == MEMBER_IBAN and sent["account_holder"] == "Api User"
    assert "user_id" not in sent and sent["can_change"] and sent["can_delete"]
    kept = api("GET", f"{MINE}/payout-details")
    assert kept["iban_hint"] == sent["iban_hint"] and MEMBER_IBAN not in str(kept)

    treasurer = {"question": "Wofür?", "version": sent["version"]}
    path = f"{MINE}/{sent['id']}"
    api("POST", f"{CLUB}/{sent['id']}/ask", treasurer, status=403)
    expenses.ask(books.db, books.group.account_id, uuid.UUID(sent["id"]), "Wofür?", None)
    books.db.commit()
    asked = api("GET", path)
    assert (asked["status"], asked["question"]) == ("question", "Wofür?")
    # Whoever saw the claim before the question has to read it again
    api("PATCH", path, {"version": sent["version"], "answer": "Probe"}, 409)
    api("PATCH", path, {"amount": "26.00"}, 422)
    answered = api("PATCH", path, {"amount": "26.00", "answer": "Für die Probe"})
    assert (answered["status"], answered["amount"]) == ("submitted", "26.00")
    assert answered["purpose"] == "Kaffee" and answered["iban"] == MEMBER_IBAN

    files = {"file": ("foto.png", PNG, "image/png")}
    assert api("PUT", f"{path}/file", files=files)["content_type"] == "image/png"
    stale = {"version": str(answered["version"])}
    api("PUT", f"{path}/file", status=409, files=files, data=stale)
    receipt = client.get(f"/api/v1/g/beispiel/accounting{path}/file", headers=api.headers)
    assert receipt.content == PNG and "no-cache" in receipt.headers["cache-control"]

    listed = api("GET", MINE)
    assert (listed["total"], listed["items"][0]["id"]) == (1, sent["id"])
    api("DELETE", path, status=204)
    api("GET", path, status=404)
    api("DELETE", f"{MINE}/payout-details", status=204)
    assert api("GET", f"{MINE}/payout-details")["updated_at"] is None


def test_wrong_claims_are_refused(app: FastAPI, client: TestClient, books: Books) -> None:
    """Values, files and places a member cannot choose."""
    api = api_as(app, client, books)
    for wrong in (
        {"amount": "0"},
        {"amount": "1.005"},
        {"spent_on": "2026-05-21"},
        {"purpose": " "},
        {"iban": "DE00123"},
        {"cost_center_id": str(books.festival.id)},
        {"content": b"kein Beleg"},
    ):
        send(api, MINE, 422, **wrong)
    refused = send(api, MINE, 422, content=b"kein Beleg")
    # The form of the page calls the upload differently (#1260)
    assert [error["field"] for error in refused["detail"]["errors"]] == ["file"]
    send(api, MINE, 422, account_holder="x" * 71, iban=MEMBER_IBAN)
    assert api("GET", MINE)["total"] == 0


def test_a_full_storage_refuses_the_receipt(app: FastAPI, client: TestClient, books: Books) -> None:
    """The answer names the quota, as with every upload."""
    api = api_as(app, client, books)
    books.settings.quotas_enabled = True
    profile = QuotaProfile(name="Voll", max_storage_bytes=0)
    books.db.add(profile)
    books.db.flush()
    books.group.account.quota_profile_id = profile.id
    books.db.commit()
    assert send(api, MINE, 409)["detail"]["code"] == "quota_exceeded"


def test_nobody_reads_the_claims_of_others(
    app: FastAPI, client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """Not under "my expenses", not as a member under the claims of the club, not by an auditor
    with the IBAN."""
    claim = hand_in(books, anna)
    api = api_as(app, client, books)
    path = f"{MINE}/{claim.id}"
    api("GET", path, status=404)
    api("GET", f"{path}/file", status=404)
    api("PATCH", path, {"amount": "1.00"}, 404)
    api("DELETE", path, status=404)
    for method, there in (("GET", CLUB), ("GET", f"{CLUB}/{claim.id}"), ("GET", PAYMENTS)):
        api(method, there, status=403)
    api("GET", f"{CLUB}/{claim.id}/file", status=403)

    auditor = api_as(app, client, books, "kassenpruefer", subject="sub-auditor")
    seen = auditor("GET", f"{CLUB}/{claim.id}")
    assert seen["member_name"] == "Anna Beispiel" and seen["iban_hint"]
    assert (seen["iban"], seen["account_holder"], seen["has_iban"]) == (None, None, True)
    seen_version = {"version": seen["version"]}
    decision = {"ledger_account_id": str(books.ledger("68200").id), **seen_version}
    auditor("POST", f"{CLUB}/{claim.id}/approve", decision, 403)
    auditor("POST", f"{CLUB}/{claim.id}/reject", {"reason": "Nein", **seen_version}, 403)
    auditor("GET", f"{CLUB}/members", status=403)


# ---- the treasurer -------------------------------------------------------------------------


def test_the_treasurer_pays_with_a_file(
    app: FastAPI, client: TestClient, books: Books, anna: User
) -> None:
    """Entering one, asking, approving, taking back, the file, taking out, giving up, booking."""
    api = api_as(app, client, books, "kassier")
    people = api("GET", f"{CLUB}/members")["members"]
    assert {"id": str(anna.id), "name": "Anna Beispiel"} in people
    sent = send(api, CLUB, user_id=str(anna.id), iban=MEMBER_IBAN)
    assert (sent["member_name"], sent["created_by_name"]) == ("Anna Beispiel", "Api User")
    send(api, CLUB, 422, user_id=str(uuid.uuid4()))

    path = f"{CLUB}/{sent['id']}"

    def seen(**body: Any) -> dict[str, Any]:
        """Adds the change number the claim has now to a body."""
        return {**body, "version": api("GET", path)["version"]}

    assert api("PATCH", path, {"purpose": "Kaffee und Tee"})["purpose"] == "Kaffee und Tee"
    ledger = {"ledger_account_id": str(books.ledger("68200").id)}
    api("POST", f"{path}/approve", {**ledger, "version": sent["version"]}, 409)
    # A decision says what it is about
    api("POST", f"{path}/approve", ledger, 422)
    done = api("POST", f"{path}/approve", seen(**ledger))
    assert (done["status"], done["ledger_account_number"]) == ("approved", "68200")
    assert done["proposal_id"] and done["approved_by_name"] == "Api User"
    assert api("POST", f"{path}/take-back", {"version": done["version"]})["status"] == "submitted"
    api("POST", f"{path}/approve", seen(**ledger))

    body = {
        "expense_ids": [sent["id"]],
        "money_account_id": str(books.bank.id),
        "execute_on": TODAY.isoformat(),
    }
    payment = api("POST", PAYMENTS, body, 201)
    assert (payment["count"], payment["amount"]) == (1, "25.00")
    answer = client.get(
        f"/api/v1/g/beispiel/accounting{PAYMENTS}/{payment['id']}/file", headers=api.headers
    )
    assert answer.headers["content-type"].startswith("application/xml")
    assert answer.headers["cache-control"] == "no-store" and MEMBER_IBAN in answer.text
    assert api("GET", CLUB, None)["to_pay"] == 1
    assert api("POST", f"{path}/take-out", seen())["status"] == "approved"
    assert api("GET", PAYMENTS) == {"payments": []}

    second = api("POST", PAYMENTS, body, 201)
    api("DELETE", f"{PAYMENTS}/{second['id']}", status=204)
    third = api("POST", PAYMENTS, body, 201)
    booked = api("POST", f"{PAYMENTS}/{third['id']}/book", {"paid_on": TODAY.isoformat()})
    assert (booked["count"], booked["settled"]) == (0, 1)
    paid = api("GET", path)
    assert (paid["status"], paid["paid_on"]) == ("reimbursed", TODAY.isoformat())
    entry = books.db.get_one(AccountingEntry, uuid.UUID(paid["entry_id"]))
    assert entry.status == EntryStatus.DRAFT
    texts = str(api("GET", f"{path}/events"))
    assert MEMBER_IBAN not in texts and "reimbursed" in texts


def test_lists_are_filtered(
    app: FastAPI, client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """By tab and text; the counts are those of the club."""
    approved(books, anna, kim, "5.00")
    hand_in(books, anna, "7.00", purpose="Saiten")
    api = api_as(app, client, books, "kassier")
    every = api("GET", CLUB)
    assert (every["total"], every["amount"], every["open"], every["to_pay"]) == (2, "12.00", 1, 1)
    assert api("GET", f"{CLUB}?tab=pay")["amount"] == "5.00"
    assert [row["purpose"] for row in api("GET", f"{CLUB}?q=saiten")["items"]] == ["Saiten"]
    assert api("GET", f"{CLUB}?q=AL-00001")["total"] == 1
    assert len(api("GET", f"{CLUB}?per_page=1&page=2")["items"]) == 1


def test_the_second_person_sees_what_waits_for_them(
    app: FastAPI, client: TestClient, books: Books, anna: User, kim: User
) -> None:
    """Whoever only approves sees those claims without bank data, and may reject them."""
    ask_twice_from(books, "20.00")
    small, big, other = (hand_in(books, anna, each) for each in ("5.00", "20.00", "30.00"))
    fake = FakeIdp()
    use_fake_idp(app, books.settings, fake)
    membership = member_with(books.db, books.group, "Lea Zweite", APPROVE)
    membership.user.oidc_subject = API_SUBJECT
    books.db.commit()
    api = Api(client, bearer(fake.token()))

    assert api("GET", CLUB)["total"] == 0
    for claim in (small, big, other):
        approve(books, claim, kim)
    listed = api("GET", CLUB)
    assert (listed["total"], listed["open"], listed["to_pay"]) == (2, 2, 0)
    assert {row["iban"] for row in listed["items"]} == {None}
    assert {row["iban_hint"] for row in listed["items"]} == {None}
    seen = {row["id"]: {"version": row["version"]} for row in listed["items"]}
    of_big, of_other = seen[str(big.id)], seen[str(other.id)]
    api("GET", f"{CLUB}/{small.id}", status=404)
    api("POST", f"{CLUB}/{small.id}/reject", {"reason": "Nein", **of_big}, 404)
    assert api("POST", f"{CLUB}/{big.id}/approve-second", of_big)["status"] == "approved"
    no = {"reason": "Zu teuer", **of_other}
    assert api("POST", f"{CLUB}/{other.id}/reject", no)["status"] == "rejected"
    api("POST", f"{CLUB}/{other.id}/approve-second", of_other, 404)
    api("GET", PAYMENTS, status=403)


# ---- assistants ----------------------------------------------------------------------------


@pytest.fixture
def assistant(app: FastAPI, settings: Settings, books: Books, idp: FakeIdp) -> Any:  # noqa: F811
    """Starts the MCP server for a member who keeps the books.

    :param app: The app.
    :param settings: Settings of the app.
    :param books: The books.
    :param idp: The fake IdP.
    :return: The client.
    """
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    with mcp_client(app, settings, books.db, idp) as client:
        yield client


def refused(client: TestClient, fake: FakeIdp, name: str, **arguments: Any) -> str:
    """Calls a tool that has to fail.

    :param client: MCP client.
    :param fake: The fake IdP.
    :param name: Name of the tool.
    :param arguments: Its arguments.
    :return: The message.
    """
    return error_text(call_tool(client, token(fake), name, arguments))


def own_claim(books: Books) -> AccountingExpenseClaim:
    """Hands in a claim of the member behind the assistant.

    :param books: The books.
    :return: The claim.
    """
    user = books.db.query(User).filter(User.display_name.startswith("Mitglied ")).one()
    return hand_in(books, user, remember=True)


def test_an_assistant_helps_the_member(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
) -> None:
    """Reads and changes the own claims, never sees an IBAN, writes only when told to."""
    claim = own_claim(books)
    args = {"expense": claim.label.lower()}
    listed = run(assistant, idp, "list_my_expenses", {})
    seen = run(assistant, idp, "get_my_expense", args)
    kept = run(assistant, idp, "get_my_payout_details", {})
    assert listed["total"] == 1 and seen["iban"] is None and seen["iban_hint"]
    assert MEMBER_IBAN not in str((listed, seen, kept))

    change = {**args, "amount": "26.50", "cost_center": books.band.name}
    planned = run(assistant, idp, "update_my_expense", change)
    assert planned["written"] is False
    stored = run(assistant, idp, "update_my_expense", change | WRITE)
    assert stored["written"] and stored["expense"]["amount"] == "26.50"
    assert stored["expense"]["cost_center_name"] == books.band.name
    centers = run(assistant, idp, "list_my_expense_cost_centers", {})["cost_centers"]
    assert books.band.name in [row["name"] for row in centers]
    assert "404" in refused(assistant, idp, "get_my_expense", expense="AL-09999")

    run(assistant, idp, "forget_my_payout_details", WRITE)
    assert run(assistant, idp, "get_my_payout_details", {})["iban_hint"] is None
    assert run(assistant, idp, "delete_my_expense", args)["written"] is False
    assert run(assistant, idp, "delete_my_expense", args | WRITE)["written"]
    assert run(assistant, idp, "list_my_expenses", {})["total"] == 0


def test_an_assistant_helps_the_treasurer(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
    anna: User,
) -> None:
    """Everything up to the payment file, which only a person downloads."""
    first, second = hand_in(books, anna), hand_in(books, anna, "9.00")
    args = {"expense": first.label}
    listed = run(assistant, idp, "list_accounting_expenses", {"tab": "open"})
    assert listed["total"] == 2 and MEMBER_IBAN not in str(listed)
    people = run(assistant, idp, "list_accounting_expense_members", {})
    assert "Anna Beispiel" in str(people)

    question = args | {"question": "Wofür?"}
    assert run(assistant, idp, "ask_about_accounting_expense", question)["written"] is False
    asked = run(assistant, idp, "ask_about_accounting_expense", question | WRITE)
    assert asked["expense"]["status"] == "question"
    run(assistant, idp, "update_accounting_expense", args | {"purpose": "Saft"} | WRITE)
    decision = {"ledger_account": "68200", **WRITE}
    for each in (first, second):
        done = run(
            assistant, idp, "approve_accounting_expense", {"expense": each.label, **decision}
        )
        assert done["expense"]["status"] == "approved"
    run(assistant, idp, "take_back_accounting_expense", {"expense": second.label, **WRITE})
    reason = {"expense": second.label, "reason": "Doppelt", **WRITE}
    assert run(assistant, idp, "reject_accounting_expense", reason)["written"]

    body = {
        "expenses": [first.label],
        "money_account": books.bank.name,
        "execute_on": TODAY.isoformat(),
    }
    assert run(assistant, idp, "create_accounting_expense_payment", body)["written"] is False
    payment = run(assistant, idp, "create_accounting_expense_payment", body | WRITE)["payment"]
    path = f"/accounting/expense-payments/{payment['id']}/file"
    call = {"method": "GET", "path": path}
    assert "403" in refused(assistant, idp, "call_api", **call)
    path = f"/accounting/expenses/{first.id}"
    call = {"method": "PATCH", "path": path, "body": {"iban": SHOP_IBAN}}
    assert "Bankdaten" in refused(assistant, idp, "call_api", **call)
    # The app has a session per request, the test only this one
    books.db.expire_all()
    run(assistant, idp, "take_accounting_expense_out", args | WRITE)
    payment = run(assistant, idp, "create_accounting_expense_payment", body | WRITE)["payment"]
    named = {"payment": payment["id"]}
    run(assistant, idp, "cancel_accounting_expense_payment", named | WRITE)
    payment = run(assistant, idp, "create_accounting_expense_payment", body | WRITE)["payment"]
    named = {"payment": payment["id"], "paid_on": TODAY.isoformat()}
    assert run(assistant, idp, "book_accounting_expense_payment", named)["written"] is False
    run(assistant, idp, "book_accounting_expense_payment", named | WRITE)
    assert run(assistant, idp, "list_accounting_expense_payments", {}) == {"payments": []}
    told = run(assistant, idp, "get_accounting_expense", args | {"with_history": True})
    assert told["status"] == "reimbursed" and MEMBER_IBAN not in str(told)

    third = hand_in(books, anna, "3.00", iban=SHOP_IBAN)
    run(assistant, idp, "approve_accounting_expense", {"expense": third.label, **decision})
    by_hand = {
        "expense": third.label,
        "money_account": books.cash.name,
        "paid_on": TODAY.isoformat(),
    }
    assert run(assistant, idp, "pay_accounting_expense", by_hand)["written"] is False
    settled = run(assistant, idp, "pay_accounting_expense", by_hand | WRITE)
    assert settled["expense"]["status"] == "reimbursed"


def test_the_second_approval_is_for_a_person(
    assistant: TestClient,
    idp: FakeIdp,  # noqa: F811
    books: Books,
    anna: User,
    kim: User,
) -> None:
    """There is no tool, and the route refuses an assistant."""
    ask_twice_from(books, "20.00")
    claim = approve(books, hand_in(books, anna), kim)
    call = {
        "method": "POST",
        "path": f"/accounting/expenses/{claim.id}/approve-second",
        "body": {"version": claim.change_seq},
        **WRITE,
    }
    assert "403" in refused(assistant, idp, "call_api", **call)
    # Nor does it switch the second approval off
    call |= {
        "method": "PATCH",
        "path": "/accounting/setup/settings",
        "body": {"second_approval_from": None},
    }
    assert "zweite Freigabe" in refused(assistant, idp, "call_api", **call)
    books.db.refresh(claim)
    assert claim.second_approved_at is None
