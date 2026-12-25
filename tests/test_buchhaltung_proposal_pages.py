# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the proposals (#697): the way from the list into the books.

The rules are tested on the services (``test_buchhaltung_sources.py``), statuses and rights on the
API (``test_buchhaltung_proposals_api.py``).
"""

# ruff: noqa: F811
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from html import unescape

import pytest
from fastapi.testclient import TestClient

from tests.accounting_helpers import DAY, Books, make_books
from tests.bank_helpers import SHOP_IBAN, Move
from tests.factories import make_user
from tests.test_buchhaltung_bank import only
from tests.test_buchhaltung_entry_pages import form, log_in_as, only_entry
from tests.test_buchhaltung_sources import books, buy, proposal_of, take_over  # noqa: F401
from tutti.groups.accounts import create_account
from tutti.models import AccountingProposal, EntryStatus, ProposalStatus, ScoreSet
from tutti.modules.buchhaltung import proposals
from tutti.modules.buchhaltung.reversal import reverse_entry

BASE = "/g/beispiel/accounting"
LIST = f"{BASE}/proposals"


@pytest.fixture
def treasurer(client: TestClient, books: Books) -> TestClient:
    """Logs the treasurer in.

    :param client: Test client.
    :param books: The books.
    :return: The client.
    """
    log_in_as(client, books, "kassier")
    return client


def flat(text: str) -> str:
    """Reads a page as text with single spaces.

    :param text: HTML.
    :return: The text without tags.
    """
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())


def wanted(books: Books, source: ScoreSet) -> AccountingProposal:
    """Reads the proposal a test needs.

    :param books: The books.
    :param source: The purchase.
    :return: The proposal.
    """
    found = proposal_of(books, source)
    assert found is not None
    return found


def fields(text: str) -> dict[str, str]:
    """Reads the filled inputs of a form.

    :param text: HTML.
    :return: Value by name.
    """
    return {
        name: unescape(value)
        for name, value in re.findall(r'<input[^>]*? name="([^"]+)"[^>]*? value="([^"]*)"', text)
    }


def test_a_proposal_goes_through_the_form_into_the_books(
    treasurer: TestClient, books: Books
) -> None:
    """One tap fills in the form, saving leads back to the list."""
    row = wanted(books, buy(books))
    page = treasurer.get(LIST).text
    assert "Böhmischer Traum" in page and "rechnung.pdf" in page
    assert f"{BASE}/entries/new?proposal={row.id}" in page
    filled = fields(treasurer.get(f"{BASE}/entries/new?proposal={row.id}").text)
    assert filled["amount"] == "120,50"
    assert filled["counterparty"] == "Musikhaus Beispiel"
    assert (filled["proposal_id"], filled["proposal_version"]) == (
        str(row.id),
        str(row.change_seq),
    )
    data = form(
        books,
        "120,50",
        proposal_id=str(row.id),
        proposal_version=str(row.change_seq),
        document_id=[str(row.document_id)],
        book="1",
    )
    answer = treasurer.post(f"{BASE}/entries", data=data, follow_redirects=False)
    assert answer.status_code == 303, flat(answer.text)
    assert answer.headers["location"] == LIST
    entry = only_entry(books)
    assert entry.status == EntryStatus.BOOKED
    assert wanted(books, books.db.get(ScoreSet, row.source_id)).entry_id == entry.id
    assert "Nichts offen." in treasurer.get(LIST).text
    assert entry.display_number in treasurer.get(f"{LIST}?status=accepted").text
    assert f"{LIST}/{row.id}" in treasurer.get(f"{BASE}/entries/{entry.id}").text


def test_a_payment_that_fits_is_offered(treasurer: TestClient, books: Books) -> None:
    """The button of the list takes it along, the page of the proposal lists it."""
    paid = only(books, Move(DAY, "-120.50", "Musikhaus Beispiel", SHOP_IBAN, "RE-4711"))
    row = wanted(books, buy(books))
    query = f"proposal={row.id}&transaction={paid.id}"
    assert query in unescape(treasurer.get(LIST).text)
    page = treasurer.get(f"{LIST}/{row.id}")
    assert "Passende Kontoumsätze" in page.text and query in unescape(page.text)
    both = treasurer.get(f"{BASE}/entries/new?{query}").text
    assert "Aus dem Umsatz vom" in both and "Musikhaus Beispiel" in both


def test_rejecting_and_opening_again(treasurer: TestClient, books: Books) -> None:
    """From the list back to the list, from the page back to the page."""
    row = wanted(books, buy(books))
    data = {"reason": "Privat bezahlt", "version": str(row.change_seq), "back": "list"}
    answer = treasurer.post(f"{LIST}/{row.id}/reject", data=data, follow_redirects=False)
    assert answer.status_code == 303, flat(answer.text)
    assert answer.headers["location"] == LIST
    assert "Grund: Privat bezahlt" in flat(treasurer.get(f"{LIST}?status=rejected").text)
    page = treasurer.get(f"{LIST}/{row.id}").text
    assert "Wieder öffnen" in page and "Privat bezahlt" in page
    assert "wieder offen" in treasurer.post(f"{LIST}/{row.id}/reopen").text
    empty = treasurer.post(
        f"{LIST}/{row.id}/reject", data={"reason": " ", "version": str(row.change_seq)}
    )
    assert empty.status_code == 200
    books.db.expire_all()
    assert row.status == ProposalStatus.OPEN


def test_a_change_after_booking_is_shown_side_by_side(treasurer: TestClient, books: Books) -> None:
    """The entry stays, one tap says that it fits."""
    score_set = buy(books)
    entry = take_over(books, wanted(books, score_set))
    score_set.purchase_cost = Decimal("99")
    books.db.commit()
    row = wanted(books, score_set)
    assert "Hat sich nach dem Buchen geändert." not in treasurer.get(LIST).text
    changed = treasurer.get(f"{LIST}?status=changed").text
    assert "Hat sich nach dem Buchen geändert." in changed
    page = flat(treasurer.get(f"{LIST}/{row.id}").text)
    assert "Betrag 120,50 € 99,00 €" in page.replace("\xa0", " ")
    answer = treasurer.post(f"{LIST}/{row.id}/confirm", data={"version": str(row.change_seq)})
    assert "die Buchung bleibt wie sie ist" in answer.text
    books.db.expire_all()
    assert (row.status, entry.amount) == (ProposalStatus.ACCEPTED, Decimal("120.50"))


def test_a_proposal_is_linked_with_an_entry(treasurer: TestClient, books: Books) -> None:
    """The page offers it; without a choice nothing happens."""
    entry = books.booked("120.50", booked_on=DAY)
    books.db.commit()
    row = wanted(books, buy(books))
    page = treasurer.get(f"{LIST}/{row.id}").text
    assert "Schon gebucht?" in page and f'value="{entry.id}"' in page
    treasurer.post(f"{LIST}/{row.id}/link", data={"entry_id": "", "version": str(row.change_seq)})
    books.db.expire_all()
    assert row.status == ProposalStatus.OPEN
    answer = treasurer.post(
        f"{LIST}/{row.id}/link", data={"entry_id": str(entry.id), "version": str(row.change_seq)}
    )
    assert "Mit der Buchung verknüpft." in answer.text
    books.db.expire_all()
    assert row.entry_id == entry.id


def test_older_purchases_are_caught_up(treasurer: TestClient, books: Books) -> None:
    """The toast says how many; an unreadable day is refused."""
    buy(books)
    books.db.query(AccountingProposal).delete()
    books.db.commit()
    assert "Käufe nachholen" in treasurer.get(LIST).text
    path, period = f"{LIST}/catch-up", {"first": "2026-01-01", "last": "2026-12-31"}
    assert "1 Vorschlag angelegt." in treasurer.post(path, data=period).text
    assert "Nichts Neues gefunden." in treasurer.post(path, data=period).text
    assert "Vorschlag angelegt" not in treasurer.post(path, data={"first": "x"}).text


def test_an_auditor_reads_but_does_not_decide(client: TestClient, books: Books) -> None:
    """No buttons and 403 on every form; a plain member sees nothing."""
    row = wanted(books, buy(books))
    log_in_as(client, books, "kassenpruefer")
    for path in (LIST, f"{LIST}/{row.id}"):
        page = client.get(path)
        assert page.status_code == 200
        assert "entries/new" not in page.text and "/reject" not in page.text
    for action in ("reject", "reopen", "confirm", "link"):
        assert client.post(f"{LIST}/{row.id}/{action}").status_code == 403
    assert client.post(f"{LIST}/catch-up").status_code == 403
    log_in_as(client, books, "editor")
    assert client.get(LIST).status_code == 403


def test_a_proposal_of_another_club_has_no_page(treasurer: TestClient, books: Books) -> None:
    """Neither to read nor to decide."""
    account = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "fremd", account)
    foreign = wanted(other, buy(other))
    assert treasurer.get(f"{LIST}/{foreign.id}").status_code == 404
    for action in ("reject", "reopen", "confirm", "link"):
        assert treasurer.post(f"{LIST}/{foreign.id}/{action}").status_code == 404


def test_correcting_a_collective_invoice(treasurer: TestClient, books: Books) -> None:
    """The form warns about the changed purchase and takes all purchases of the entry along."""
    first, second = buy(books), buy(books, cost="30.00")
    entry = take_over(books, wanted(books, first))
    proposals.link(books.db, books.group, wanted(books, second).id, entry)
    second.purchase_cost = Decimal("35.00")
    books.db.commit()
    reverse_entry(books.db, books.group, entry, DAY, "Betrag geändert")
    books.db.commit()
    page = treasurer.get(f"{BASE}/entries/new?correct={entry.id}").text
    assert "Der Vorschlag nennt jetzt 155,50 €" in flat(page)
    filled = fields(page)
    ids = {str(wanted(books, each).id) for each in (first, second)}
    assert {filled["proposal_id"], filled["also_id"]} == ids
    keys = ("proposal_id", "proposal_version", "also_id", "also_version")
    data = form(books, "155,50", **{key: filled[key] for key in keys})
    # Changed by somebody else while the form was open: shown again with what it costs now
    other = first if str(wanted(books, first).id) == filled["also_id"] else second
    other.purchase_cost += 1
    books.db.commit()
    answer = treasurer.post(f"{BASE}/entries", data=data, follow_redirects=False)
    assert answer.status_code == 409
    assert "inzwischen geändert" in answer.text and "jetzt 156,50 €" in flat(answer.text)
    filled = fields(answer.text)
    data = form(books, "156,50", **{key: filled[key] for key in keys})
    answer = treasurer.post(f"{BASE}/entries", data=data, follow_redirects=False)
    assert answer.status_code == 303, flat(answer.text)
    both = [wanted(books, each) for each in (first, second)]
    assert {row.status for row in both} == {ProposalStatus.ACCEPTED}
    assert len({row.entry_id for row in both} - {entry.id}) == 1


def test_a_purchase_booked_elsewhere_is_not_booked_twice(
    treasurer: TestClient, books: Books
) -> None:
    """One of the purchases of a correction was booked alone meanwhile, the form says so."""
    first, second = buy(books), buy(books, cost="30.00")
    entry = take_over(books, wanted(books, first))
    proposals.link(books.db, books.group, wanted(books, second).id, entry)
    reverse_entry(books.db, books.group, entry, DAY, "Aufteilen")
    books.db.commit()
    filled = fields(treasurer.get(f"{BASE}/entries/new?correct={entry.id}").text)
    keys = ("proposal_id", "proposal_version", "also_id", "also_version")
    alone = books.db.get_one(AccountingProposal, uuid.UUID(filled["also_id"]))
    take_over(books, alone)
    data = form(books, "150,50", **{key: filled[key] for key in keys})
    answer = treasurer.post(f"{BASE}/entries", data=data, follow_redirects=False)
    assert answer.status_code == 409 and "schon erledigt" in answer.text
    assert 'name="also_id"' not in answer.text and "hier steht ein anderer Betrag" in flat(
        answer.text
    )


def test_a_payment_with_only_the_amount_is_not_taken_along(
    treasurer: TestClient, books: Books
) -> None:
    """The list books the purchase alone then, the page of the proposal still offers it."""
    paid = only(books, Move(DAY + timedelta(days=40), "-120.50", "Ganz Anders", SHOP_IBAN, "Miete"))
    row = wanted(books, buy(books))
    listed = unescape(treasurer.get(LIST).text)
    assert "Betrag passt" in listed and f"transaction={paid.id}" not in listed
    assert f"transaction={paid.id}" in unescape(treasurer.get(f"{LIST}/{row.id}").text)
