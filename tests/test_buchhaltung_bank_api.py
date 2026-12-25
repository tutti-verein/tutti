# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the JSON routes of the bank statements (#696).

The rules are tested on the services (``test_buchhaltung_bank.py``); here it is about statuses,
rights, other clubs and what the answers contain. Names, IBANs and amounts are invented.
"""

# ruff: noqa: F811
import io
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.accounting_helpers import Books, make_books
from tests.bank_helpers import OTHER_IBAN, OWN_IBAN, SHOP_IBAN, Move, camt
from tests.factories import make_user
from tests.test_buchhaltung_bank import DAY, FEE, NEXT, STRINGS, books, load, only, rows  # noqa: F401
from tests.test_buchhaltung_entries_api import Api, expense
from tests.test_buchhaltung_locking_api import api_as
from tutti.groups.accounts import create_account
from tutti.models import EntryDirection
from tutti.modules.buchhaltung import bank_rules
from tutti.modules.buchhaltung.proposals import ProposalValues, propose

RULES = "/setup/bank-rules"


@pytest.fixture
def api(app: FastAPI, client: TestClient, books: Books) -> Api:
    """Gives a client with the token of the treasurer.

    :param app: The app.
    :param client: Test client.
    :param books: The books with an IBAN and an opening balance.
    :return: The client.
    """
    return api_as(app, client, books, "kassier")


def send(
    api: Api, money_account_id: object, content: bytes, name: str = "auszug.xml", status: int = 201
) -> Any:
    """Uploads a statement.

    :param api: The client.
    :param money_account_id: Money account.
    :param content: The file.
    :param name: Its name.
    :param status: Expected status.
    :return: The answer.
    """
    return api(
        "POST",
        "/bank-imports",
        status=status,
        files={"file": (name, io.BytesIO(content), "application/octet-stream")},
        data={"money_account_id": str(money_account_id)},
    )


def test_a_statement_is_imported_read_and_deleted(api: Api, books: Books) -> None:
    """The answer counts, the file is a receipt, the transactions show no full IBAN."""
    made = send(api, books.bank.id, camt([FEE, STRINGS]))
    assert (made["file_format"], made["filename"], made["starts_on"]) == (
        "camt",
        "auszug.xml",
        str(DAY),
    )
    assert (made["transaction_count"], made["duplicate_count"], made["open_count"]) == (2, 0, 2)
    assert (made["closing_balance"], made["balance_gap"]) == ("130.10", "0.00")
    path = f"/bank-imports/{made['id']}"
    assert api("GET", path) == made
    listed = api("GET", f"/bank-imports?money_account_id={books.bank.id}")
    assert (listed["items"], listed["total"], listed["per_page"]) == ([made], 1, 50)
    receipt = api("GET", f"/documents/{made['document_id']}")
    assert receipt["bank_import_id"] == made["id"]
    api("DELETE", f"/documents/{made['document_id']}", status=409)

    found = api("GET", f"/bank-transactions?import_id={made['id']}")
    newest = found["items"][0]
    assert (newest["amount"], newest["counterparty"]) == ("-19.90", "Musikhaus Muster")
    assert (newest["status"], newest["suggestions"], newest["entries"]) == ("open", [], [])
    assert newest["iban_hint"].endswith("6199")
    assert SHOP_IBAN not in str(found)
    tasks = {row["kind"]: row["count"] for row in api("GET", "/overview")["tasks"]}
    assert tasks["open_bank_transactions"] == 2
    send(api, books.bank.id, camt([FEE, STRINGS]), status=409)

    api("DELETE", path, status=204)
    api("GET", path, status=404)
    assert api("GET", "/bank-transactions")["total"] == 0


@pytest.mark.parametrize("content", [b"", b"Hallo", b"<Document/>", b"a;b\n1;2\n"])
def test_other_files_are_refused(api: Api, books: Books, content: bytes) -> None:
    """Nothing is stored of a file nobody can read or whose columns are unknown."""
    send(api, books.bank.id, content, "auszug.csv", 422)
    assert api("GET", "/bank-imports")["total"] == 0
    assert api("GET", "/documents")["total"] == 0


def test_a_cash_box_and_an_unknown_account_have_no_statement(api: Api, books: Books) -> None:
    """The money account has to be one of the bank and of the club."""
    send(api, books.cash.id, camt([FEE]), status=422)
    send(api, books.group.id, camt([FEE]), status=404)


def test_a_transaction_is_matched_and_released(api: Api, books: Books) -> None:
    """The suggestion names the entry, the detail its candidates; both sides show the pair."""
    entry = books.booked("19.90", booked_on=NEXT, counterparty="Musikhaus Muster")
    other = books.booked("7.00", booked_on=NEXT)
    books.db.commit()
    paid = only(books, STRINGS)
    path = f"/bank-transactions/{paid.id}"
    row = api("GET", path)
    best = row["suggestions"][0]
    assert (best["level"], best["entry"]["id"], best["proposal"]) == ("sure", str(entry.id), None)
    assert best["entry"]["amount"] == "-19.90"
    offered = api("GET", f"{path}/candidates")
    assert {each["id"] for each in offered["entries"]} == {str(entry.id), str(other.id)}

    api("POST", f"{path}/match", {"entry_ids": [str(other.id)]}, 422)
    api("POST", f"{path}/match", {"entry_ids": []}, 422)
    done = api("POST", f"{path}/match", {"entry_ids": [str(entry.id)]})
    assert (done["status"], done["entries"][0]["id"]) == ("matched", str(entry.id))
    assert (done["suggestions"], done["rule"]) == ([], None)
    api("POST", f"{path}/match", {"entry_ids": [str(entry.id)]}, 409)
    assert api("GET", f"{path}/candidates") == {"entries": [], "transactions": []}
    linked = api("GET", f"/entries/{entry.id}")["bank_transactions"]
    assert [each["id"] for each in linked] == [str(paid.id)]
    assert api("GET", "/bank-transactions?status=open")["total"] == 0
    assert api("GET", "/bank-transactions?status=matched&q=muster")["total"] == 1

    assert api("DELETE", f"{path}/match")["status"] == "open"
    api("DELETE", f"{path}/match", status=409)


def test_an_entry_is_made_from_a_transaction(api: Api, books: Books) -> None:
    """With the proposal it pays; a wrong amount creates nothing."""
    values = ProposalValues(EntryDirection.OUT, -only(books, STRINGS).amount, NEXT, "Noten")
    proposal = propose(books.db, books.group, "noten.receipt", books.group.id, values)
    books.db.commit()
    row = api("GET", "/bank-transactions")["items"][0]
    assert row["suggestions"][0]["proposal"]["id"] == str(proposal.id)
    more = {"bank_transaction_ids": [row["id"]], "proposal_id": str(proposal.id)}
    api("POST", "/entries", expense(books, "19.00", **more), 422)
    assert api("GET", "/entries")["total"] == 0
    entry = api("POST", "/entries", expense(books, "19.90", **more), 201)
    assert entry["bank_transactions"][0]["counterparty"] == "Musikhaus Muster"
    assert api("GET", f"/bank-transactions/{row['id']}")["status"] == "booked"
    api("POST", "/entries", expense(books, "19.90", **more), 409)
    unknown = {"bank_transaction_ids": [str(books.group.id)]}
    api("POST", "/entries", expense(books, "19.90", **unknown), 404)


def test_the_overview_compares_bank_and_books(api: Api, books: Books) -> None:
    """Cash boxes are left out."""
    assert api("GET", "/bank") == [
        {
            "money_account_id": str(books.bank.id),
            "name": "Vereinskonto",
            "last_import_on": None,
            "open_count": 0,
            "open_sum": "0.00",
            "balance": None,
            "balance_on": None,
            "booked_balance": None,
            "difference": None,
            "open_until": "0.00",
            "assigned_rest": "0.00",
            "unmatched_count": 0,
            "unmatched_sum": "0.00",
            "unexplained": None,
        }
    ]
    send(api, books.bank.id, camt([FEE]))
    only_row = api("GET", "/bank")[0]
    assert (only_row["balance"], only_row["booked_balance"], only_row["difference"]) == (
        "150.00",
        "100.00",
        "50.00",
    )
    assert (only_row["open_until"], only_row["unexplained"]) == ("50.00", "0.00")


def test_the_columns_of_a_bank_are_explained(api: Api, books: Books) -> None:
    """With the mapping the file is read; without it the known layouts count again."""
    path = f"/setup/money-accounts/{books.bank.id}/csv-mapping"
    assert api("GET", path) is None
    content = b"Tag;Wert;Wer;Art\n04.05.2026;12,50;Max Muster;Umsatz\n05.05.2026;0,00;;Info\n"
    send(api, books.bank.id, content, "bank.csv", 422)
    api("PUT", path, {"booked_on": "Tag"}, 422)
    body = {
        "booked_on": "Tag",
        "amount": "Wert",
        "counterparty": "Wer",
        "skip": [{"column": "Art", "text": "Info"}],
    }
    saved = api("PUT", path, body)
    assert (saved["amount"], saved["skip"], saved["iban"]) == ("Wert", body["skip"], None)
    assert api("GET", path) == saved
    made = send(api, books.bank.id, content, "bank.csv")
    assert (made["file_format"], made["transaction_count"], made["ignored_count"]) == ("csv", 1, 1)
    api("DELETE", path, status=204)
    assert api("GET", path) is None
    api("GET", f"/setup/money-accounts/{books.group.id}/csv-mapping", status=404)
    api("PUT", f"/setup/money-accounts/{books.group.id}/csv-mapping", body, 404)


def test_rules_fill_in_the_next_transaction(api: Api, books: Books) -> None:
    """From a transaction or by hand; an IBAN is only shown as a hint."""
    paid = only(books, STRINGS)
    ledger = {"ledger_account_id": str(books.ledger("68200").id)}
    api("POST", RULES, ledger, 422)
    both = {"transaction_id": str(paid.id), "iban": OTHER_IBAN}
    api("POST", RULES, ledger | both, 422)
    made = api("POST", RULES, ledger | {"transaction_id": str(paid.id)}, 201)
    assert (made["direction"], made["counterparty"], made["search_text"]) == (
        "out",
        "Musikhaus Muster",
        None,
    )
    assert made["iban_hint"].endswith("6199")
    assert made["ledger_account_number"] == "68200"
    assert api("GET", f"/bank-transactions/{paid.id}")["rule"] == made

    path = f"{RULES}/{made['id']}"
    change = {"cost_center_id": str(books.festival.id), "search_text": "Rechnung"}
    api("PATCH", path, {"direction": None}, 422)
    changed = api("PATCH", path, change)
    assert (changed["cost_center_name"], changed["direction"]) == ("Sommerfest", "out")
    assert api("PATCH", path, {"cost_center_id": None})["cost_center_name"] is None
    assert api("PATCH", path, {"iban": None})["iban_hint"] is None
    api("PATCH", path, {"search_text": ""}, 422)
    api("PATCH", path, {"iban": "DE00"}, 422)

    text = {"direction": "in", "search_text": "Beitrag"}
    api("POST", RULES, ledger | text | {"iban": OWN_IBAN}, 201)
    listed = api("GET", RULES)
    assert len(listed) == 2
    assert OWN_IBAN not in str(listed)
    api("DELETE", path, status=204)
    api("DELETE", path, status=404)


def test_an_auditor_only_reads(app: FastAPI, client: TestClient, books: Books) -> None:
    """Everything can be read, nothing changed."""
    row = load(books, camt([FEE]))
    paid = rows(books)[0]
    ledger = books.ledger("68200").id
    rule = bank_rules.remember(books.db, books.settings, paid, ledger, None)
    books.db.commit()
    api = api_as(app, client, books, "kassenpruefer")
    mapping = f"/setup/money-accounts/{books.bank.id}/csv-mapping"
    for path in ("/bank", "/bank-imports", f"/bank-transactions/{paid.id}", RULES, mapping):
        api("GET", path)
    send(api, books.bank.id, camt([STRINGS]), status=403)
    api("DELETE", f"/bank-imports/{row.id}", status=403)
    api("POST", f"/bank-transactions/{paid.id}/match", {"entry_ids": [str(row.id)]}, 403)
    api("DELETE", f"/bank-transactions/{paid.id}/match", status=403)
    api("PUT", mapping, {"booked_on": "Tag", "amount": "Wert"}, 403)
    api("DELETE", mapping, status=403)
    api("POST", RULES, {"ledger_account_id": str(ledger), "direction": "in"}, 403)
    api("PATCH", f"{RULES}/{rule.id}", {"search_text": "x"}, 403)
    api("DELETE", f"{RULES}/{rule.id}", status=403)


def test_nothing_of_another_club_can_be_reached(api: Api, books: Books) -> None:
    """Foreign objects answer 404, also inside a body."""
    account = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", account)
    entry = other.booked("19.90", booked_on=NEXT)
    foreign = only(other, Move(NEXT, "-19.90", "Fremde", SHOP_IBAN))
    ledger = other.ledger("68200").id
    rule = bank_rules.remember(books.db, books.settings, foreign, ledger, None)
    books.db.commit()
    paid = only(books, STRINGS)

    path = f"/bank-transactions/{foreign.id}"
    api("GET", path, status=404)
    api("GET", f"{path}/candidates", status=404)
    api("POST", f"{path}/match", {"entry_ids": [str(entry.id)]}, 404)
    api("DELETE", f"{path}/match", status=404)
    api("GET", f"/bank-imports/{foreign.import_id}", status=404)
    api("DELETE", f"/bank-imports/{foreign.import_id}", status=404)
    send(api, other.bank.id, camt([FEE]), status=404)
    mapping = f"/setup/money-accounts/{other.bank.id}/csv-mapping"
    api("GET", mapping, status=404)
    api("PUT", mapping, {"booked_on": "Tag", "amount": "Wert"}, 404)
    api("DELETE", mapping, status=404)
    api("PATCH", f"{RULES}/{rule.id}", {"search_text": "x"}, 404)
    api("DELETE", f"{RULES}/{rule.id}", status=404)

    own = f"/bank-transactions/{paid.id}"
    api("POST", f"{own}/match", {"entry_ids": [str(entry.id)]}, 404)
    mine = books.booked("19.90", booked_on=NEXT)
    books.db.commit()
    both = {"entry_ids": [str(mine.id)], "transaction_ids": [str(foreign.id)]}
    api("POST", f"{own}/match", both, 404)
    api("POST", RULES, {"transaction_id": str(paid.id), "ledger_account_id": str(ledger)}, 422)
    api("POST", RULES, {"transaction_id": str(foreign.id), "ledger_account_id": str(ledger)}, 404)
    assert [each["id"] for each in api("GET", "/bank-transactions")["items"]] == [str(paid.id)]
    assert api("GET", RULES) == []
