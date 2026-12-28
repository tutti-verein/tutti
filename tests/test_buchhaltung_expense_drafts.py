# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the drafts of expense claims (#707): service, pages, API and MCP tools.

A draft may miss anything and only its member reaches it. It becomes a claim once, never without a
receipt, and neither its file nor its bytes on the storage counter get lost on the way.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, Books
from tests.api_helpers import FakeIdp
from tests.expense_helpers import SPENT, TODAY, join, make_expense_books, upload
from tests.factories import make_user
from tests.helpers import log_in
from tests.test_buchhaltung_expense_pages import FILE, MINE, SPACED, typed
from tests.test_buchhaltung_expenses_api import api_as
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import (  # noqa: F401
    all_tools,
    call_tool,
    error_text,
    idp,
    mcp_client,
    member,
    rpc,
    token,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    AccountingExpenseClaim,
    AccountingExpenseDraft,
    QuotaMetric,
    QuotaProfile,
    Role,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import expense_drafts, expenses
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_drafts import BankData, DraftValues
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current

DRAFTS = "/my-expenses/drafts"
WRITE = {"dry_run": False}
FULL = DraftValues(Decimal("25.00"), SPENT, "Kaffee")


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


def begin(
    books: Books,
    user: User,
    values: DraftValues = FULL,
    receipt: expenses.Upload | None = None,
) -> AccountingExpenseDraft:
    """Keeps a draft and commits.

    :param books: The books.
    :param user: The member.
    :param values: What is known.
    :param receipt: The receipt.
    :return: The draft.
    """
    draft = expense_drafts.create_draft(
        books.db, books.settings, books.group.account_id, user, values, receipt
    )
    books.db.commit()
    return draft


def submit(books: Books, user: User, draft_id: uuid.UUID, **bank: Any) -> AccountingExpenseClaim:
    """Hands a draft in and commits.

    :param books: The books.
    :param user: The member.
    :param draft_id: The draft.
    :param bank: Values of ``BankData``.
    :return: The claim.
    """
    claim = expense_drafts.submit_draft(
        books.db, books.settings, books.group.account_id, draft_id, user, BankData(**bank)
    )
    books.db.commit()
    return claim


def counted(books: Books) -> tuple[int, int]:
    """Reads the bytes of the account.

    :param books: The books.
    :return: The counter and what the rows add up to.
    """
    account_id = books.group.account_id
    counter = current(books.db, account_id, QuotaMetric.STORAGE)
    return counter, storage_total(books.db, file_store(books.settings), account_id)


def keys(books: Books) -> list[AccountingExpenseDraft]:
    """Loads all drafts, as the last request left them.

    :param books: The books.
    :return: The drafts.
    """
    books.db.expire_all()
    return list(books.db.scalars(select(AccountingExpenseDraft)))


# ---- service -------------------------------------------------------------------------------


def test_a_draft_becomes_a_claim_once_and_keeps_its_file(books: Books, anna: User) -> None:
    """Its receipt moves along, the counter stays, and a second try gets the same claim."""
    draft = begin(books, anna, FULL, upload())
    draft_id, key = draft.id, draft.storage_key
    assert expense_drafts.missing(draft) == []
    before = counted(books)
    assert before[0] == before[1] == len(PDF)

    claim = submit(books, anna, draft_id)

    assert (claim.storage_key, claim.client_id, claim.number) == (key, draft_id, 1)
    assert (claim.amount, claim.spent_on, claim.purpose) == (Decimal("25.00"), SPENT, "Kaffee")
    assert file_store(books.settings).size(str(key)) == len(PDF)
    assert keys(books) == [] and counted(books) == before
    assert submit(books, anna, draft_id).id == claim.id
    with pytest.raises(UnknownObjectError):
        submit(books, join(books, "Ben Muster"), draft_id)


def test_a_draft_with_an_old_slip_in_the_day_is_handed_in(books: Books, anna: User) -> None:
    """The day was kept before the rule for days (#1183), nobody enters it when handing in."""
    draft = begin(books, anna, FULL, upload())
    draft.spent_on = date(26, 5, 4)
    books.db.commit()

    assert submit(books, anna, draft.id).spent_on == date(26, 5, 4)


@pytest.mark.parametrize(
    ("values", "receipt", "field"),
    [
        (FULL, False, "receipt"),
        (DraftValues(None, SPENT, "Kaffee"), True, "amount"),
        (DraftValues(Decimal("5.00"), None, "Kaffee"), True, "spent_on"),
        (DraftValues(Decimal("5.00"), SPENT), True, "purpose"),
    ],
)
def test_an_incomplete_draft_is_not_handed_in(
    books: Books, anna: User, values: DraftValues, receipt: bool, field: str
) -> None:
    """The refusal names what is missing, and the draft stays with its file."""
    draft = begin(books, anna, values, upload() if receipt else None)
    assert expense_drafts.missing(draft) == [field]
    with pytest.raises(AccountingError) as caught:
        submit(books, anna, draft.id)
    assert (caught.value.field, caught.value.status) == (field, 422)
    books.db.rollback()
    (left,) = keys(books)
    assert bool(left.storage_key) is receipt
    if receipt:
        assert file_store(books.settings).size(str(left.storage_key)) == len(PDF)


@pytest.mark.parametrize(
    ("values", "field"),
    [
        (DraftValues(amount=Decimal("0.00")), "amount"),
        (DraftValues(spent_on=TODAY + timedelta(days=1)), "spent_on"),
        (DraftValues(purpose="x" * 201), "purpose"),
        (DraftValues(cost_center_id=uuid.UUID(int=1)), "cost_center_id"),
    ],
)
def test_what_is_there_has_to_be_right(
    books: Books, anna: User, values: DraftValues, field: str
) -> None:
    """A draft may miss values, not hold wrong ones."""
    with pytest.raises(AccountingError) as caught:
        begin(books, anna, values)
    assert caught.value.field == field


def test_another_receipt_and_deleting_free_the_storage(books: Books, anna: User) -> None:
    """The former file goes with the commit, the last one with the draft."""
    account_id, store = books.group.account_id, file_store(books.settings)
    draft = begin(books, anna, FULL, upload())
    first = str(draft.storage_key)
    larger = upload(content=PDF + b"%" * 100)
    changed = expense_drafts.change_draft(
        books.db, books.settings, account_id, draft.id, anna, None, upload=larger, version=1
    )
    books.db.commit()
    assert (changed.version, changed.size) == (2, len(PDF) + 100)
    assert counted(books) == (changed.size, changed.size)
    assert store.size(first) is None
    with pytest.raises(AccountingError) as caught:
        expense_drafts.change_draft(
            books.db, books.settings, account_id, draft.id, anna, FULL, version=1
        )
    assert caught.value.status == 409
    books.db.rollback()
    second = str(changed.storage_key)
    expense_drafts.delete_draft(books.db, books.settings, account_id, draft.id, anna)
    books.db.commit()
    assert counted(books) == (0, 0)
    assert store.size(second) is None


def test_old_drafts_go_at_night(books: Books, anna: User) -> None:
    """A year after the last change, with the file; a younger one stays."""
    old, young = begin(books, anna, FULL, upload()), begin(books, anna)
    key = str(old.storage_key)
    for draft, days in ((old, 366), (young, 364)):
        books.db.execute(
            update(AccountingExpenseDraft)
            .where(AccountingExpenseDraft.id == draft.id)
            .values(updated_at=utc_now() - timedelta(days=days))
        )
    books.db.commit()
    assert expense_drafts.delete_old_drafts(books.db, books.settings) == 1
    books.db.commit()
    assert [row.id for row in keys(books)] == [young.id]
    assert file_store(books.settings).size(key) is None


def test_the_number_of_drafts_is_bounded(
    books: Books, anna: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bound counts for every member on their own."""
    monkeypatch.setattr(expense_drafts, "MAX_DRAFTS", 1)
    begin(books, anna)
    with pytest.raises(AccountingError) as caught:
        begin(books, anna)
    assert caught.value.status == 409
    books.db.rollback()
    begin(books, join(books, "Ben Muster"))


# ---- pages ---------------------------------------------------------------------------------


def test_a_member_begins_at_the_till_and_finishes_at_home(
    client: TestClient, books: Books, anna: User
) -> None:
    """The form is saved half empty, completed later and handed in with the bank data."""
    log_in(client, anna, books.settings)
    assert f'formaction="{MINE}/drafts"' in client.get(f"{MINE}/new").text
    empty = {"amount": "", "spent_on": "", "purpose": "Saiten", "iban": SPACED}
    answer = client.post(f"{MINE}/drafts", data=empty, follow_redirects=False)
    (draft,) = keys(books)
    path = f"{MINE}/drafts/{draft.id}"
    assert answer.headers["location"] == path
    page = client.get(path).text
    assert 'value="Saiten"' in page and SPACED not in page
    assert "Der Beleg fehlt noch." in page
    listed = client.get(MINE).text
    assert "Saiten" in listed and "Beleg fehlt" in listed and "Noch keine Auslagen." not in listed

    # Handing in what is not complete keeps the form and the draft
    answer = client.post(f"{path}/submit", data=typed(version="1"))
    assert answer.status_code == 422 and "fehlt noch der Beleg" in answer.text
    assert "Die Datei musst du noch einmal auswählen.</p>" not in answer.text
    answer = client.post(f"{path}/submit", data=typed("x", version="1"), files={"receipt": FILE})
    assert (
        answer.status_code == 422 and "Die Datei musst du noch einmal auswählen.</p>" in answer.text
    )

    client.post(path, data=typed("7,50", version="1"), files={"receipt": FILE})
    assert client.get(f"{path}/file").content == PDF
    assert "Bereit zum Einreichen" in client.get(MINE).text
    answer = client.post(path, data=typed("8,00", version="1"))
    assert answer.status_code == 409 and "inzwischen geändert" in answer.text
    assert f'href="{path}" target="_blank"' in answer.text

    answer = client.post(f"{path}/submit", data=typed("9,00", version="2"), follow_redirects=False)
    claim = books.db.scalars(select(AccountingExpenseClaim)).one()
    assert answer.headers["location"] == f"{MINE}/{claim.id}"
    assert claim.amount == Decimal("9.00") and claim.iban_token and keys(books) == []
    # A double click leads to the same claim
    again = client.post(f"{path}/submit", data=typed(version="2"), follow_redirects=False)
    assert again.headers["location"] == f"{MINE}/{claim.id}"
    assert client.get(path).status_code == 404


def test_a_draft_is_deleted_and_the_start_page_names_it(
    client: TestClient, books: Books, anna: User
) -> None:
    """The start page of the group reminds the member as long as there is one."""
    draft = begin(books, anna, FULL, upload())
    log_in(client, anna, books.settings)
    home = client.get("/g/beispiel").text
    assert "<strong>Kaffee</strong>" in home and "Entwurf, noch nicht eingereicht" in home
    assert f'href="{MINE}/drafts/{draft.id}"' in home
    answer = client.post(f"{MINE}/drafts/{draft.id}/delete")
    assert "Entwurf gelöscht." in answer.text and keys(books) == []
    assert "noch nicht eingereicht" not in client.get("/g/beispiel").text


@pytest.mark.parametrize("roles", [(), ("kassier",), ("board",), ("app-admin",)])
def test_nobody_else_sees_a_draft(
    client: TestClient, books: Books, anna: User, roles: tuple[str, ...]
) -> None:
    """Neither another member nor the treasurer, and no list of the club has it."""
    draft = begin(books, anna, FULL, upload())
    if roles == ("app-admin",):
        other = make_user(books.db, "Ada Admin", is_admin=True)
    else:
        other = join(books, "Ben Muster", *roles)
    log_in(client, other, books.settings)
    path = f"{MINE}/drafts/{draft.id}"
    assert client.get(path).status_code == client.get(f"{path}/file").status_code == 404
    for action in ("", "/submit", "/delete"):
        assert client.post(path + action, data=typed(version="1")).status_code == 404
    assert "Kaffee" not in client.get(MINE).text
    if roles == ("kassier",):
        assert "Kaffee" not in client.get("/g/beispiel/accounting/expenses?tab=all").text
    assert len(keys(books)) == 1


# ---- API -----------------------------------------------------------------------------------


def test_the_life_of_a_draft_over_the_api(app: FastAPI, client: TestClient, books: Books) -> None:
    """Begun with an amount, completed, given a receipt and handed in twice."""
    api = api_as(app, client, books)
    draft = api("POST", DRAFTS, {"amount": "12.50"}, 201)
    assert draft["missing"] == ["receipt", "spent_on", "purpose"]
    assert (draft["amount"], draft["filename"], draft["version"]) == ("12.50", None, 1)
    path = f"{DRAFTS}/{draft['id']}"
    api("GET", f"{path}/file", status=404)
    api("POST", f"{path}/submit", {}, 422)

    center = api("GET", "/my-expenses/cost-centers")["cost_centers"][0]
    body = {"version": 1, "spent_on": SPENT.isoformat(), "purpose": "Kaffee"}
    changed = api("PATCH", path, {**body, "cost_center_id": center["id"]})
    assert changed["cost_center_name"] == center["name"] and changed["amount"] == "12.50"
    api("PATCH", path, {"version": 1, "purpose": "Tee"}, 409)
    assert api("PATCH", path, {"cost_center_id": None})["cost_center_id"] is None
    files = {"file": ("bon.pdf", PDF, "application/pdf")}
    api("PUT", f"{path}/file", files={"file": ("bon.txt", b"Text", "text/plain")}, status=422)
    ready = api("PUT", f"{path}/file", files=files, data={"version": "3"})
    assert ready["missing"] == [] and ready["size_bytes"] == len(PDF)
    assert api("GET", DRAFTS)["drafts"] == [ready] == [api("GET", path)]

    claim = api("POST", f"{path}/submit", {"version": 4, "iban": "DE12"}, 422)
    claim = api("POST", f"{path}/submit", {"version": 4}, 201)
    assert (claim["status"], claim["client_id"]) == ("submitted", draft["id"])
    assert api("POST", f"{path}/submit", {})["id"] == claim["id"]
    assert api("GET", DRAFTS)["drafts"] == []
    api("GET", path, status=404)

    other = api("POST", DRAFTS, {}, 201)
    api("DELETE", f"{DRAFTS}/{other['id']}", status=204)
    api("DELETE", f"{DRAFTS}/{other['id']}", status=404)


@pytest.mark.parametrize("roles", [(), ("kassier",), ("board",)])
def test_the_api_hides_the_drafts_of_others(
    app: FastAPI, client: TestClient, books: Books, anna: User, roles: tuple[str, ...]
) -> None:
    """Every route answers as if there were none, and the draft stays as it was."""
    draft = begin(books, anna, FULL, upload())
    api = api_as(app, client, books, *roles)
    path = f"{DRAFTS}/{draft.id}"
    assert api("GET", DRAFTS)["drafts"] == []
    api("GET", path, status=404)
    api("GET", f"{path}/file", status=404)
    api("PATCH", path, {"purpose": "Tee"}, 404)
    api("PUT", f"{path}/file", files={"file": ("bon.pdf", PDF, "application/pdf")}, status=404)
    api("POST", f"{path}/submit", {}, 404)
    api("DELETE", path, status=404)
    [left] = keys(books)
    assert (left.purpose, left.version) == ("Kaffee", 1)


def test_a_full_storage_takes_no_receipt(app: FastAPI, client: TestClient, books: Books) -> None:
    """The draft itself is still kept, a file is refused like everywhere."""
    api = api_as(app, client, books)
    draft = api("POST", DRAFTS, {"purpose": "Kaffee"}, 201)
    books.settings.quotas_enabled = True
    profile = QuotaProfile(name="Leer", max_storage_bytes=0)
    books.db.add(profile)
    books.db.flush()
    books.group.account.quota_profile_id = profile.id
    books.db.commit()
    files = {"file": ("bon.pdf", PDF, "application/pdf")}
    answer = api("PUT", f"{DRAFTS}/{draft['id']}/file", files=files, status=409)
    assert answer["detail"]["code"] == "quota_exceeded"


# ---- assistants ----------------------------------------------------------------------------


def test_an_assistant_prepares_and_the_member_adds_the_receipt(
    app: FastAPI,
    settings: Settings,
    books: Books,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """Without the receipt nothing is handed in; every tool plans first."""
    user = member(books.db, books.group, Role.MEMBER).user
    with mcp_client(app, settings, books.db, idp) as client:
        values = {"amount": "12.50", "purpose": "Kaffee", "spent_on": SPENT.isoformat()}
        planned = run(client, idp, "create_my_expense_draft", values)
        assert planned["would_create"] == {**values, "donate": False} and keys(books) == []
        draft = run(client, idp, "create_my_expense_draft", values | WRITE)["draft"]
        this = {"draft": draft["id"]}
        assert draft["missing"] == ["receipt"]
        assert run(client, idp, "list_my_expense_drafts", {})["drafts"] == [draft]
        assert run(client, idp, "get_my_expense_draft", this) == draft

        change = this | {"amount": "13.00", "cost_center": "none"}
        planned = run(client, idp, "update_my_expense_draft", change)
        assert planned["would_change"] == {"amount": "13.00", "cost_center_id": None}
        assert run(client, idp, "update_my_expense_draft", change | WRITE)["draft"]["version"] == 2

        planned = run(client, idp, "submit_my_expense_draft", this)
        assert planned["would_submit"]["missing"] == ["receipt"]
        assert "Beleg" in refused(client, idp, "submit_my_expense_draft", **this, **WRITE)

        expense_drafts.change_draft(
            books.db,
            settings,
            books.group.account_id,
            uuid.UUID(draft["id"]),
            user,
            None,
            upload=upload(),
        )
        books.db.commit()
        # Where the money goes is entered by the member alone
        path = f"/accounting/my-expenses/drafts/{draft['id']}/submit"
        for bank in (
            {"iban": "DE89370400440532013000"},
            {"account_holder": "X"},
            {"remember": True},
        ):
            asked = {"method": "POST", "path": path, "body": bank}
            assert "Bankdaten" in refused(client, idp, "call_api", **asked)
        claim = run(client, idp, "submit_my_expense_draft", this | WRITE)["expense"]
        assert (claim["status"], claim["amount"]) == ("submitted", "13.00")
        path = f"/accounting/my-expenses/{claim['id']}"
        asked = {"method": "PATCH", "path": path, "body": {"iban": "DE89370400440532013000"}}
        assert "Bankdaten" in refused(client, idp, "call_api", **asked)
        asked["body"] = {"purpose": "Kaffee und Kuchen"}
        run(client, idp, "call_api", asked)
        # Donating is fine; taking that back needs bank data again
        chosen = {"expense": claim["id"], **WRITE}
        run(client, idp, "update_my_expense", chosen | {"donate": True})
        assert "Bankdaten" in refused(client, idp, "update_my_expense", **chosen, donate=False)

        other = {"draft": run(client, idp, "create_my_expense_draft", WRITE)["draft"]["id"]}
        assert run(client, idp, "delete_my_expense_draft", other)["would_delete"]
        run(client, idp, "delete_my_expense_draft", other | WRITE)
        assert keys(books) == []


def test_every_writing_tool_of_the_books_plans_first(
    app: FastAPI,
    settings: Settings,
    books: Books,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """And none of them locks, reverses, exports or issues a donation receipt."""
    member(books.db, books.group, Role.MEMBER)
    with mcp_client(app, settings, books.db, idp) as client:
        tools = all_tools(client, books.db, idp)
    ours = [tool for tool in tools if "accounting" in tool["name"] or "my_expense" in tool["name"]]
    writing = [tool for tool in ours if not tool["annotations"].get("readOnlyHint")]
    assert len(writing) > 50 and len(ours) - len(writing) > 30
    for tool in writing:
        planned = tool["inputSchema"]["properties"].get("dry_run")
        assert planned and planned["default"] is True, tool["name"]
    forbidden = ("lock_", "reverse_", "close_", "export_", "issue_", "download_", "send_")
    assert [tool["name"] for tool in ours if tool["name"].startswith(forbidden)] == []


def test_an_assistant_never_books_without_a_draft(
    app: FastAPI,
    settings: Settings,
    books: Books,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """``book`` is refused and leaves nothing behind; the draft is booked in a second step."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    body = {
        "booked_on": SPENT.isoformat(),
        "direction": "out",
        "amount": "5.00",
        "money_account_id": str(books.bank.id),
        "no_document_reason": "Automat",
        "lines": [{"ledger_account_id": str(books.ledger("68200").id), "amount": "5.00"}],
    }
    asked = {"method": "POST", "path": "/accounting/entries"}
    with mcp_client(app, settings, books.db, idp) as client:
        booked = asked | {"body": body | {"book": True}}
        assert "ohne Entwurf" in refused(client, idp, "call_api", **booked)
        assert run(client, idp, "list_accounting_entries", {})["total"] == 0
        run(client, idp, "call_api", asked | {"body": body})
        [entry] = run(client, idp, "list_accounting_entries", {})["items"]
        assert entry["status"] == "draft"
        done = run(client, idp, "book_accounting_entry", {"entry": entry["id"]} | WRITE)
        assert done["entry"]["status"] == "booked"


def test_an_auditor_reads_through_the_assistant_but_adds_nothing(
    app: FastAPI,
    settings: Settings,
    books: Books,
    idp: FakeIdp,  # noqa: F811
) -> None:
    """The rights are those of the member, as in the app (acceptance of #707)."""
    entry = books.booked("25.00")
    books.db.commit()
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassenpruefer",))
    with mcp_client(app, settings, books.db, idp) as client:
        assert run(client, idp, "get_accounting_overview", {})
        assert run(client, idp, "get_accounting_annual_report", {})
        assert run(client, idp, "list_accounting_entries", {})["total"] == 1
        assert run(client, idp, "search_accounting", {"search": "25,00"})
        new = {
            "booked_on": SPENT.isoformat(),
            "direction": "out",
            "amount": "5.00",
            "money_account": books.bank.name,
        }
        for tool, arguments in (
            ("create_accounting_entry", new),
            ("create_accounting_cost_center", {"name": "Neu", "code": "N1"}),
            ("create_accounting_donor", {"name": "Neu"}),
            (
                "catch_up_accounting_proposals",
                {"starts_on": SPENT.isoformat(), "ends_on": SPENT.isoformat()},
            ),
        ):
            answer = call_tool(client, token(idp), tool, arguments | WRITE)
            assert "403" in error_text(answer), tool
        path = f"/accounting/entries/{entry.id}/reverse"
        body = {"booked_on": SPENT.isoformat(), "reason": "x"}
        assert "403" in refused(client, idp, "call_api", method="POST", path=path, body=body)
