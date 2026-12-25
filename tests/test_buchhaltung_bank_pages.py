# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the bank reconciliation and of its MCP tools (#696).

The rules are tested on the services, the statuses on the API; here it is about the ways through
the pages: import, one tap, a new entry, unknown columns, rules. Everything is invented.
"""

# ruff: noqa: F811
import re
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import FakeIdp
from tests.bank_helpers import SHOP_IBAN, Move, camt, paypal
from tests.factories import make_user
from tests.test_buchhaltung_bank import DAY, FEE, NEXT, STRINGS, books, only, rows  # noqa: F401
from tests.test_buchhaltung_entry_pages import form, log_in_as, only_entry
from tests.test_mcp_accounting_entries import refused
from tests.test_mcp_committee_tools import run
from tests.test_mcp_server import idp, mcp_client, member  # noqa: F401
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingDocument,
    BankTransactionStatus,
    EntryDirection,
    EntryStatus,
    MoneyAccountKind,
    Role,
)
from tutti.modules.buchhaltung import bank_matching, bank_rules
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.proposals import ProposalValues, propose

BASE = "/g/beispiel/accounting"
BANK = f"{BASE}/bank"
RULES = f"{BASE}/setup/bank-rules"


@pytest.fixture
def treasurer(client: TestClient, books: Books) -> TestClient:
    """Logs the treasurer in.

    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    log_in_as(client, books, "kassier")
    return client


def upload(client: TestClient, books: Books, content: bytes, name: str = "auszug.xml") -> Any:
    """Sends the dialog of the import.

    :param client: Test client.
    :param books: The books.
    :param content: The file.
    :param name: Its name.
    :return: The page it leads to.
    """
    return client.post(
        f"{BANK}/imports",
        data={"money_account_id": str(books.bank.id)},
        files={"file": (name, content, "application/octet-stream")},
    )


def main(text: str) -> str:
    """Cuts the content out of a page.

    :param text: The page.
    :return: What stands in ``main``, see ``flat``.
    """
    return flat(text.split("<main", 1)[1])


def flat(text: str) -> str:
    """Joins the lines of a page; toasts stand outside of ``main``.

    :param text: The page.
    :return: The text with single blanks.
    """
    return re.sub(r"\s+", " ", text)


def test_a_statement_is_imported_and_assigned_with_one_tap(
    treasurer: TestClient, books: Books
) -> None:
    """The start page asks for it, the list offers the entry, the counter goes down."""
    assert "Noch kein Auszug eingelesen." in main(treasurer.get(BANK).text)
    entry = books.booked("19.90", booked_on=NEXT, text="Saiten", counterparty="Musikhaus Muster")
    books.db.commit()
    page = flat(upload(treasurer, books, camt([FEE, STRINGS])).text)
    assert "2 neue Umsätze eingelesen." in page
    assert "Saiten" in page
    assert SHOP_IBAN not in page
    assert "Offene Kontoumsätze" in main(treasurer.get(BASE).text)

    paid = rows(books)[1]
    assert f"{BANK}/transactions/{paid.id}/match" in page
    data = {"entry_id": str(entry.id), "back": "list"}
    page = flat(treasurer.post(f"{BANK}/transactions/{paid.id}/match", data=data).text)
    assert "Zugeordnet." in page
    assert "1 Umsatz offen" in page
    done = main(treasurer.get(f"{BANK}?status=done").text)
    assert entry.display_number in done
    assert "Erika Beispiel" not in done
    detail = main(treasurer.get(f"{BANK}/transactions/{paid.id}").text)
    assert "Zuordnung lösen" in detail
    assert f"{BANK}/transactions/{paid.id}" in treasurer.get(f"{BASE}/entries/{entry.id}").text
    page = flat(treasurer.post(f"{BANK}/transactions/{paid.id}/release").text)
    assert "Zuordnung gelöst." in page
    assert "Selbst auswählen" in page


def test_several_entries_are_ticked_for_one_transaction(
    treasurer: TestClient, books: Books
) -> None:
    """A selection that does not add up is refused with a toast."""
    one = books.booked("12.00", booked_on=DAY)
    two = books.booked("7.90", booked_on=NEXT)
    books.db.commit()
    paid = only(books, STRINGS)
    path = f"{BANK}/transactions/{paid.id}"
    page = treasurer.get(path).text
    assert f'data-booked="{bank_matching.effect(one, books.bank.id)}"' in page
    refused = flat(treasurer.post(f"{path}/match", data={"entry_id": [str(one.id)]}).text)
    assert "muss" in refused
    assert "Selbst auswählen" in refused
    done = main(treasurer.post(f"{path}/match", data={"entry_id": [str(one.id), str(two.id)]}).text)
    assert one.display_number in done
    assert two.display_number in done


def test_a_new_entry_from_a_transaction_is_remembered(treasurer: TestClient, books: Books) -> None:
    """Name, day and amount are filled in; the next one brings the ledger account along."""
    paid = only(books, STRINGS)
    link = f"{BASE}/entries/new?transaction={paid.id}"
    assert link in treasurer.get(BANK).text
    page = treasurer.get(link).text
    assert 'value="Musikhaus Muster"' in page
    assert 'value="2026-05-05"' in page
    assert 'value="19,90"' in page
    assert f'name="transaction_id" value="{paid.id}"' in page
    # A receipt over the same amount stands first, the statement itself last
    fitting = books.document("saiten.pdf", amount=Decimal("19.90"))
    books.document("anderes.pdf", amount=Decimal("5.00"))
    books.db.commit()
    page = treasurer.get(link).text
    assert page.index("saiten.pdf") < page.index("anderes.pdf") < page.index("auszug.xml")
    assert f'value="{fitting.id}" checked' not in page

    typed = form(
        books,
        "19,90",
        booked_on="2026-05-05",
        transaction_id=str(paid.id),
        remember="iban",
        text="Saiten",
        no_document_reason="Beleg verloren",
        book="1",
    )
    wrong = treasurer.post(f"{BASE}/entries", data=typed | {"amount": "18,00"})
    assert wrong.status_code == 422
    assert f'name="transaction_id" value="{paid.id}"' in wrong.text
    assert books.db.scalars(select(AccountingBankRule)).all() == []
    answer = treasurer.post(f"{BASE}/entries", data=typed, follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (303, BANK)
    entry = only_entry(books)
    assert (entry.status, len(entry.bank_transactions)) == (EntryStatus.BOOKED, 1)
    assert paid.status == BankTransactionStatus.BOOKED
    # The page of a transaction that is done leads to it
    assert "schon zugeordnet" in flat(treasurer.get(link).text)

    later = only(books, Move(DAY, "-7.00", "Musikhaus Muster", SHOP_IBAN, "RE-4712"))
    page = treasurer.get(f"{BASE}/entries/new?transaction={later.id}").text
    ledger = books.ledger("68200").id
    assert re.search(rf'<option value="{ledger}"[^>]*selected', page)


def test_a_text_rule_from_the_form_needs_its_text(treasurer: TestClient, books: Books) -> None:
    """Without one nothing is saved at all."""
    paid = only(books, STRINGS)
    typed = form(books, "19,90", transaction_id=str(paid.id), remember="text", remember_text=" ")
    answer = treasurer.post(f"{BASE}/entries", data=typed)
    assert answer.status_code == 422
    assert "Suchtext" in answer.text
    books.db.expire_all()
    assert paid.status == BankTransactionStatus.OPEN
    treasurer.post(f"{BASE}/entries", data=typed | {"remember_text": "Rechnung"})
    rule = books.db.scalars(select(AccountingBankRule)).one()
    assert (rule.search_text, rule.iban_hint) == ("Rechnung", "")


def test_a_fee_of_the_payment_service_becomes_a_line(treasurer: TestClient, books: Books) -> None:
    """The books show the full ticket and what it cost."""
    service = create_money_account(
        books.db,
        books.settings,
        books.group.account_id,
        name="Bezahldienst",
        kind=MoneyAccountKind.PAYPAL,
        ledger_account_id=books.ledger("18100").id,
    )
    books.db.commit()
    row = (
        '"05.05.2026","10:00","CET","Max Muster","Zahlung","Abgeschlossen","EUR","20,00",'
        '"-0,85","19,15","x@example.org","T2","Karte","119,15","Haben"'
    )
    files = {"file": ("bericht.csv", paypal([row]), "text/csv")}
    treasurer.post(f"{BANK}/imports", data={"money_account_id": str(service.id)}, files=files)
    paid = rows(books, money_account_id=service.id)[0]
    page = treasurer.get(f"{BASE}/entries/new?transaction={paid.id}").text
    assert 'value="19,15"' in page
    amounts = re.findall(r'name="line_amount"[^>]*value="([^"]*)"', page)
    assert amounts[:2] == ["20,00", "-0,85"]
    detail = main(treasurer.get(f"{BANK}/transactions/{paid.id}").text)
    assert "Darin Gebühr" in detail
    assert "x@example.org" not in detail


def test_a_proposal_fills_in_the_form(treasurer: TestClient, books: Books) -> None:
    """Of a club's own module; a wrong id does not break the page."""
    paid = only(books, STRINGS)
    values = ProposalValues(EntryDirection.OUT, Decimal("19.90"), NEXT, "Noten Marsch")
    proposal = propose(books.db, books.group, "noten.receipt", books.group.id, values)
    books.db.commit()
    link = f"{BASE}/entries/new?transaction={paid.id}"
    page = treasurer.get(BANK).text
    assert f"proposal={proposal.id}" in page
    page = treasurer.get(f"{link}&proposal={proposal.id}").text
    assert "Noten Marsch" in page
    typed = form(books, "19,90", transaction_id=str(paid.id), proposal_id=str(proposal.id))
    treasurer.post(f"{BASE}/entries", data=typed)
    books.db.refresh(proposal)
    assert proposal.entry_id == only_entry(books).id


CSV = b"Tag;Betrag;Name;Hinweis\n04.05.2026;12,50;Max Muster;\n05.05.2026;-3,00;Bank;Info\n"


def test_unknown_columns_are_asked_for_once(treasurer: TestClient, books: Books) -> None:
    """The file is kept while the question is open; the next file is read at once."""
    page = upload(treasurer, books, CSV, "bank.csv")
    assert "/bank/mapping?" in str(page.url)
    assert "Max Muster" in page.text
    # What can be told from the names is filled in
    for column in ("Tag", "Betrag", "Name"):
        assert f'<option value="{column}" selected' in page.text
    document = books.db.scalars(select(AccountingDocument)).one()
    fields = {"money": str(books.bank.id), "document": str(document.id)}
    wrong = treasurer.post(f"{BANK}/mapping", data=fields | {"booked_on": "Tag"})
    assert wrong.status_code == 422
    assert re.search(r'<option value="Tag"[^>]*selected', wrong.text)
    chosen = {
        "booked_on": "Tag",
        "amount": "Betrag",
        "counterparty": "Name",
        "skip_column": "Hinweis",
        "skip_text": "Info",
    }
    done = treasurer.post(f"{BANK}/mapping", data=fields | chosen)
    assert "1 neuer Umsatz eingelesen." in flat(done.text)
    assert [str(row.amount) for row in rows(books)] == ["12.50"]
    again = upload(treasurer, books, CSV + b"06.05.2026;1,00;Eva;\n", "bank.csv")
    assert "1 neuer Umsatz eingelesen. 1 war schon da." in flat(again.text)


def test_an_upload_that_fails_leads_back(treasurer: TestClient, books: Books) -> None:
    """With the reason; a statement can be deleted again while nothing is assigned."""
    page = upload(treasurer, books, b"Hallo", "brief.pdf")
    assert str(page.url).endswith("/accounting/bank")
    assert "kein Kontoauszug" in page.text
    assert treasurer.post(f"{BANK}/imports").status_code == 200
    upload(treasurer, books, camt([FEE]))
    listed = treasurer.get(f"{BANK}/imports").text
    assert "auszug.xml" in listed
    found = re.search(rf'data-action="({BANK}/imports/[^"]+/delete)"', listed)
    assert found
    assert "Kontoauszug gelöscht." in flat(treasurer.post(found[1]).text)
    assert books.db.scalars(select(AccountingBankTransaction)).all() == []


def test_rules_are_kept_on_their_page(treasurer: TestClient, books: Books) -> None:
    """Add, change and delete; the IBAN stays when its field is left empty."""
    data = {
        "direction": "out",
        "ledger_account_id": str(books.ledger("68200").id),
        "iban": SHOP_IBAN,
        "counterparty": "Musikhaus Muster",
    }
    page = treasurer.post(RULES, data=data).text
    assert "Musikhaus Muster" in main(page)
    assert SHOP_IBAN not in page
    rule = books.db.scalars(select(AccountingBankRule)).one()
    path = f"{RULES}/{rule.id}"
    change = data | {"iban": "", "search_text": "Rechnung", "cost_center_id": str(books.band.id)}
    treasurer.post(path, data=change)
    books.db.refresh(rule)
    assert (rule.search_text, rule.cost_center_id) == ("Rechnung", books.band.id)
    assert rule.iban_hint.endswith("6199")
    treasurer.post(path, data=change | {"clear_iban": "1", "cost_center_id": ""})
    books.db.refresh(rule)
    assert (rule.iban_hint, rule.cost_center_id) == ("", None)
    treasurer.post(f"{path}/delete")
    assert books.db.scalars(select(AccountingBankRule)).all() == []


def test_an_auditor_sees_everything_without_actions(client: TestClient, books: Books) -> None:
    """No buttons and no change; objects of another club do not exist."""
    entry = books.booked("19.90", booked_on=NEXT)
    paid = only(books, STRINGS)
    log_in_as(client, books, "kassenpruefer")
    page = client.get(BANK).text
    assert "Musikhaus Muster" in page
    assert "/match" not in page
    assert 'id="bank-import"' not in page
    path = f"{BANK}/transactions/{paid.id}"
    assert "/match" not in client.get(path).text
    assert client.get(f"{BANK}/imports").status_code == 200
    assert "data-bs-target" not in main(client.get(RULES).text)
    assert client.post(f"{path}/match", data={"entry_id": str(entry.id)}).status_code == 403
    assert client.post(f"{path}/release").status_code == 403
    assert upload(client, books, camt([FEE])).status_code == 403
    assert client.post(RULES, data={"direction": "in"}).status_code == 403
    query = f"money={books.bank.id}&document={paid.bank_import.document_id}"
    assert client.get(f"{BANK}/mapping?{query}").status_code == 403


def test_objects_of_another_club_do_not_exist(treasurer: TestClient, books: Books) -> None:
    """On every path and in every form."""
    account = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", account)
    foreign = only(other, Move(NEXT, "-19.90", "Fremde", SHOP_IBAN))
    ledger = other.ledger("68200").id
    rule = bank_rules.remember(books.db, books.settings, foreign, ledger, None)
    books.db.commit()
    path = f"{BANK}/transactions/{foreign.id}"
    document = foreign.bank_import.document_id
    fields = {"money": str(books.bank.id), "document": str(document)}
    new = form(books, "19,90", transaction_id=str(foreign.id))
    assert treasurer.get(path).status_code == 404
    assert treasurer.get(f"{BASE}/entries/new?transaction={foreign.id}").status_code == 404
    assert treasurer.get(f"{BANK}/mapping", params=fields).status_code == 404
    for target, data in (
        (f"{path}/match", {"entry_id": str(foreign.id)}),
        (f"{path}/release", {}),
        (f"{BANK}/imports/{foreign.import_id}/delete", {}),
        (f"{BANK}/mapping", fields | {"booked_on": "Tag", "amount": "Wert"}),
        (f"{BASE}/entries", new),
        (f"{RULES}/{rule.id}", {"direction": "in", "ledger_account_id": str(ledger)}),
        (f"{RULES}/{rule.id}/delete", {}),
    ):
        assert treasurer.post(target, data=data).status_code == 404, target


# ---- MCP -----------------------------------------------------------------------------------


def test_the_assistant_plans_before_it_writes(
    app: FastAPI, settings: Settings, books: Books, idp: FakeIdp
) -> None:
    """Every tool with names instead of ids; a dry run changes nothing."""
    member(books.db, books.group, Role.MEMBER, extra_roles=("kassier",))
    write = {"dry_run": False}
    entry = books.booked("19.90", booked_on=NEXT, counterparty="Musikhaus Muster")
    books.db.commit()
    paid = only(books, STRINGS)
    chosen = {"bank_transaction": str(paid.id)}
    with mcp_client(app, settings, books.db, idp) as client:

        def tool(name: str, **arguments: Any) -> Any:
            """Calls a tool of the bank statements.

            :param name: Name after ``accounting_``, with its verb in front.
            :param arguments: Arguments.
            :return: The answer.
            """
            return run(client, idp, name, arguments)

        assert tool("get_accounting_bank_status")["open_count"] == 1
        listed = tool("list_accounting_bank_transactions", money_account="vereinskonto")
        assert listed["items"][0]["suggestions"][0]["entry"]["id"] == str(entry.id)
        read = tool("get_accounting_bank_transaction", **chosen, with_candidates=True)
        assert read["candidates"]["entries"][0]["number"] == entry.display_number

        pair = chosen | {"entries": [entry.display_number]}
        planned = tool("match_accounting_bank_transaction", **pair)
        assert planned["would_match"]["entry_ids"] == [str(entry.id)]
        assert tool("list_accounting_bank_transactions")["total"] == 1
        done = tool("match_accounting_bank_transaction", **pair, **write)
        assert done["bank_transaction"]["status"] == "matched"
        assert tool("release_accounting_bank_transaction", **chosen)["would_release"]["entries"]
        done = tool("release_accounting_bank_transaction", **chosen, **write)
        assert done["bank_transaction"]["status"] == "open"

        rule = {"ledger_account": "68200", "cost_center": "fest"}
        planned = tool("create_accounting_bank_rule", **chosen, **rule)
        assert planned["would_create"]["cost_center_id"] == str(books.festival.id)
        made = tool("create_accounting_bank_rule", **chosen, **rule, **write)["bank_rule"]
        named = {"bank_rule": made["id"]}
        change = named | {"cost_center": "none", "search_text": "Rechnung"}
        assert tool("update_accounting_bank_rule", **change)["would_change"] == made
        after = tool("update_accounting_bank_rule", **change, **write)["bank_rule"]
        assert (after["cost_center_id"], after["search_text"]) == (None, "Rechnung")
        assert tool("list_accounting_bank_rules")["id"] == made["id"]
        assert tool("delete_accounting_bank_rule", **named)["would_delete"]["id"] == made["id"]
        tool("delete_accounting_bank_rule", **named, **write)
        assert "404" in refused(client, idp, "delete_accounting_bank_rule", **named)

        money = {"money_account": "Vereinskonto"}
        columns = money | {"booked_on": "Tag", "amount": "Wert", "purpose": ["Zweck"]}
        assert tool("set_accounting_csv_mapping", **columns)["now"] is None
        done = tool("set_accounting_csv_mapping", **columns, **write)
        assert done["csv_mapping"]["purpose"] == ["Zweck"]
        assert tool("get_accounting_csv_mapping", **money)["csv_mapping"]["amount"] == "Wert"
        assert tool("delete_accounting_csv_mapping", **money)["would_delete"]
        tool("delete_accounting_csv_mapping", **money, **write)

        new = {
            "booked_on": "2026-05-05",
            "direction": "out",
            "amount": "19.90",
            "money_account": "Vereinskonto",
            "lines": [{"ledger_account": "68200"}],
            "bank_transactions": [str(paid.id)],
        }
        made = tool("create_accounting_entry", **new, **write)["entry"]
        assert made["bank_transactions"][0]["id"] == str(paid.id)
        statement = {"bank_import": str(paid.import_id)}
        assert tool("list_accounting_bank_imports", **money)["total"] == 1
        assert tool("delete_accounting_bank_import", **statement)["would_delete"]
        message = refused(client, idp, "delete_accounting_bank_import", **statement, **write)
        assert "409" in message
        tool("release_accounting_bank_transaction", **chosen, **write)
        tool("delete_accounting_bank_import", **statement, **write)
        assert tool("list_accounting_bank_imports")["total"] == 0
