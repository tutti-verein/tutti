# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages about donations, their receipts, donors and the setup (#700).

The rules are tested on the services; here it is about the ways through the pages. Names, addresses
and amounts are invented.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, YEAR, Books
from tests.bank_helpers import Move
from tests.donation_helpers import (
    ADDRESS,
    GIVEN,
    HORN,
    confirm,
    give,
    income,
    machine_made,
    make_donation_books,
    make_donor,
    signature,
    text_of,
)
from tests.expense_helpers import approve, hand_in, join
from tests.helpers import HTMX, log_in
from tests.test_buchhaltung_bank import only
from tests.test_buchhaltung_proposal_pages import fields, flat
from tutti.config import Settings
from tutti.models import (
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    BankTransactionStatus,
    DonationKind,
    EntryStatus,
    ReceiptMail,
    User,
)
from tutti.modules.buchhaltung import donation_setup, reversal

BASE = "/g/beispiel/accounting"
GIFTS = f"{BASE}/donations"
RECEIPTS = f"{BASE}/donation-receipts"
DONORS = f"{BASE}/donors"
SETUP = f"{BASE}/setup/donations"
#: The hint of ``file_again``; the closing tag tells it from the text ``base.html`` gives its script
FILE_AGAIN = "Die Datei musst du noch einmal auswählen.</p>"


@pytest.fixture
def books(
    client: TestClient, db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Books:
    """Creates books of a club that may confirm donations, on 20 May.

    :param client: Starts the app.
    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_donation_books(db_session, settings, monkeypatch)


@pytest.fixture
def kim(client: TestClient, books: Books) -> User:
    """Creates the treasurer and logs them in.

    :param client: Test client.
    :param books: The books.
    :return: The treasurer.
    """
    user = join(books, "Kim Kasse", "kassier")
    log_in(client, user, books.settings)
    return user


def only_row[T](books: Books, model: type[T]) -> T:
    """Reads the only row of a table, as the request left it.

    :param books: The books.
    :param model: The model.
    :return: The row.
    """
    books.db.expire_all()
    return books.db.scalars(select(model)).one()


def typed(**values: Any) -> dict[str, str]:
    """Fills in the form of a donation of money with a new donor.

    :param values: Further or other fields.
    :return: The fields.
    """
    return {
        "donor_id": "new",
        "name": "Erika Beispiel",
        **ADDRESS,
        "kind": "money",
        "amount": "1.250,00",
        "donated_on": GIVEN.isoformat(),
        **values,
    }


# ---- entering ------------------------------------------------------------------------------


def test_a_donation_brings_its_donor_and_waits_for_its_entry(
    client: TestClient, books: Books, kim: User
) -> None:
    """Donor and gift in one form; once the entry is linked it can be confirmed."""
    assert "gibt es noch keine Spenden" in client.get(GIFTS).text
    page = flat(client.post(GIFTS, data=typed(purpose="Jugend")).text)
    donation = only_row(books, AccountingDonation)
    assert donation.donor.city == "Beispielstadt" and donation.amount == 1250
    assert "Spende eingetragen." in page and "sobald der Geldeingang gebucht" in page
    assert "Bestätigung ausstellen" not in page

    entry = income(books, "1250.00")
    path = f"{GIFTS}/{donation.id}"
    assert str(entry.id) in client.get(path).text
    data = {"entry_id": str(entry.id), "version": str(donation.change_seq)}
    page = flat(client.post(f"{path}/entry", data=data).text)
    assert "Bestätigung ausstellen" in page and entry.display_number in page
    assert "Erika Beispiel, 1.250,00" in flat(client.get(f"{BASE}/entries/{entry.id}").text)

    page = flat(client.post(f"{path}/receipt", data={"version": ""}).text)
    receipt = only_row(books, AccountingDonationReceipt)
    assert f"{receipt.label} ausgestellt." in page and "Drucke sie aus" in page
    assert "/edit" not in client.get(path).text and "/delete" not in client.get(path).text
    form = client.get(f"{path}/edit", follow_redirects=False)
    assert form.headers["location"] == path


def test_a_thing_comes_with_its_invoice(client: TestClient, books: Books, kim: User) -> None:
    """The file becomes a receipt of the books; another one replaces it, none keeps it."""
    donor = make_donor(books, kim)
    thing = {name: str(value) for name, value in HORN.items()}
    data = typed(donor_id=str(donor.id), kind="in_kind", amount="800", **thing)
    files = {"document": ("rechnung.pdf", PDF, "application/pdf")}
    page = flat(client.post(GIFTS, data=data, files=files).text)
    donation = only_row(books, AccountingDonation)
    assert "Tenorhorn in B" in page and "rechnung.pdf" in page
    path, document_id = f"{GIFTS}/{donation.id}", donation.document_id
    assert document_id is not None

    form = client.get(f"{path}/edit").text
    assert "Bisher: rechnung.pdf" in form
    again = {**data, **fields(form), "kind": "in_kind", "amount": "750,50"}
    assert "Gespeichert." in client.post(path, data=again).text
    donation = only_row(books, AccountingDonation)
    assert (donation.amount, donation.document_id) == (Decimal("750.50"), document_id)

    broken = {**again, "version": str(donation.change_seq), "condition": ""}
    answer = client.post(path, data=broken, files=files)
    assert answer.status_code == 422 and "Bitte gib den Zustand an." in answer.text
    assert f'name="document_id" value="{document_id}"' in answer.text
    assert FILE_AGAIN in answer.text
    assert FILE_AGAIN not in client.post(path, data=broken).text

    wrong = {"document": ("rechnung.txt", b"kein Beleg", "text/plain")}
    answer = client.post(path, data={**again, "version": str(donation.change_seq)}, files=wrong)
    assert answer.status_code == 422 and "nur PDF, JPEG und PNG" in answer.text
    assert 'aria-describedby="donation-document-help receipt-error"' in answer.text
    assert FILE_AGAIN not in answer.text


@pytest.mark.parametrize(("kind", "said"), [("in_kind", True), ("money", False)])
def test_a_refused_new_donation_says_the_file_is_gone(
    client: TestClient, books: Books, kim: User, kind: str, said: bool
) -> None:
    """Saving again would drop the invoice in silence (#1324); money has none."""
    thing = {name: str(value) for name, value in HORN.items()}
    data = typed(donor_id=str(make_donor(books, kim).id), kind=kind, **{**thing, "amount": "viel"})
    files = {"document": ("rechnung.pdf", PDF, "application/pdf")}
    answer = client.post(GIFTS, data=data, files=files)
    assert answer.status_code == 422
    assert (FILE_AGAIN in answer.text) is said


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"amount": "viel"}, "Betrag"),
        ({"donor_id": ""}, "Liste"),
        ({"name": ""}, "Name"),
        ({"donated_on": "2030-01-01"}, "Zukunft"),
        ({"kind": "in_kind"}, "Sache genau"),
        ({"kind": "gold"}, "Liste"),
    ],
)
def test_a_refused_form_keeps_what_was_typed(
    client: TestClient, books: Books, kim: User, changes: dict[str, str], message: str
) -> None:
    """The form comes back with the message, and no donor stays behind."""
    answer = client.post(GIFTS, data=typed(purpose="Noten", **changes))
    assert answer.status_code == 422 and message in flat(answer.text)
    assert fields(answer.text)["purpose"] == "Noten"
    assert books.db.scalars(select(AccountingDonor)).all() == []


def test_a_credit_of_the_bank_becomes_a_donation(
    client: TestClient, books: Books, kim: User
) -> None:
    """Name and usual account are filled in, saving books it and assigns the transaction."""
    move = Move(GIVEN, "250.00", "Otto Muster", "Spende Jugend")
    credit = only(books, move)
    page = client.get(f"{BASE}/bank/transactions/{credit.id}").text
    link = f"{GIFTS}/new?transaction={credit.id}"
    assert link in page
    form = client.get(link).text
    assert fields(form)["name"] == "Otto Muster" and "250,00" in form
    ledger = books.ledger("40450").id
    assert f'value="{ledger}" selected' in form
    data = {"transaction": str(credit.id), "donor_id": "new", "name": "Otto Muster", **ADDRESS}
    refused = client.post(GIFTS, data=data)
    assert refused.status_code == 422 and "Als Spende buchen" in refused.text
    page = flat(client.post(GIFTS, data={**data, "ledger_account_id": str(ledger)}).text)
    assert "Spende eingetragen." in page and "Bestätigung ausstellen" in page
    donation = only_row(books, AccountingDonation)
    assert donation.entry is not None and donation.entry.status == EntryStatus.BOOKED
    books.db.refresh(credit)
    assert credit.status == BankTransactionStatus.BOOKED
    again = client.get(link)
    assert "Nur ein offener Geldeingang" in again.text


def test_an_entry_offers_to_be_a_donation(client: TestClient, books: Books, kim: User) -> None:
    """Income on the account for donations fills in the form; other entries do not offer it."""
    entry, other = income(books, "80.00"), books.booked("5.00")
    books.db.commit()
    link = f"{GIFTS}/new?entry={entry.id}"
    assert link in client.get(f"{BASE}/entries/{entry.id}").text
    assert "donations/new" not in client.get(f"{BASE}/entries/{other.id}").text
    form = client.get(link).text
    assert fields(form)["amount"] == "80,00" and f'value="{entry.id}" selected' in form
    data = typed(amount="80,00", entry_id=str(entry.id))
    assert "Spende eingetragen." in client.post(GIFTS, data=data).text
    assert "donations/new" not in client.get(f"{BASE}/entries/{entry.id}").text


def test_a_waived_expense_leads_to_its_donation(
    client: TestClient, books: Books, kim: User
) -> None:
    """The pages of the claim and of the donation link each other."""
    claim = hand_in(books, join(books, "Anna Beispiel"), "48.00", donate=True)
    approve(books, claim, kim)
    donation = only_row(books, AccountingDonation)
    assert f"{GIFTS}/{donation.id}" in client.get(f"{BASE}/expenses/{claim.id}").text
    page = client.get(f"{GIFTS}/{donation.id}").text
    assert f"{BASE}/expenses/{claim.id}" in page and "vollständige Anschrift" in page


def test_the_list_is_filtered(client: TestClient, books: Books, kim: User) -> None:
    """Year, state and text; a donation up to the limit says that a bank statement is enough."""
    erika, otto = make_donor(books, kim), make_donor(books, kim, "Otto Muster", street="")
    small = give(books, erika, "50.00")
    give(books, otto, "800.00", DonationKind.IN_KIND)
    # Without a year the page shows the current one, the books of the tests are of YEAR
    page = flat(client.get(f"{GIFTS}?year={YEAR}").text)
    assert "2 Spenden · 850,00" in page
    assert "Anschrift fehlt" in page and "Kontoauszug reicht" in page
    assert "Otto" not in flat(client.get(f"{GIFTS}?year={YEAR}&q=erika").text)
    confirm(books, small, kim)
    assert "Erika" not in client.get(f"{GIFTS}?year={YEAR}&state=open").text
    assert "ZB-" in client.get(f"{GIFTS}?state=confirmed&year=all").text
    assert "Keine Spenden gefunden." in client.get(f"{GIFTS}?year={YEAR - 1}&q=x").text
    for unknown in ("abc", "0000"):
        page = client.get(f"{GIFTS}?year={unknown}&state=nonsense")
        assert page.status_code == 200


def test_a_donation_without_a_receipt_is_deleted(
    client: TestClient, books: Books, kim: User
) -> None:
    """Afterwards the donor may go too; with a receipt neither works."""
    donor = make_donor(books, kim)
    donation = give(books, donor)
    assert "Spende gelöscht." in client.post(f"{GIFTS}/{donation.id}/delete").text
    kept = give(books, donor)
    confirm(books, kept, kim)
    assert "alert" in client.post(f"{GIFTS}/{kept.id}/delete").text
    assert "Spenden. Er lässt sich nicht löschen" in client.post(f"{DONORS}/{donor.id}/delete").text
    other = make_donor(books, kim, "Otto Muster")
    assert "Spender gelöscht." in client.post(f"{DONORS}/{other.id}/delete").text


def test_the_history_takes_corrections(client: TestClient, books: Books, kim: User) -> None:
    """Like everywhere in the books."""
    donation = give(books, make_donor(books, kim))
    path = f"{GIFTS}/{donation.id}/history"
    client.post(path, data={"note": "Beleg nachgereicht"})
    client.post(path, data={"note": "  "})
    assert flat(client.get(path, headers=HTMX).text).count("Beleg nachgereicht") == 1


# ---- receipts ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "done", "shown"),
    [
        (date(YEAR + 1, 1, 1), False, YEAR),
        (date(YEAR + 1, 3, 31), False, YEAR),
        (date(YEAR + 1, 4, 1), False, YEAR + 1),
        (date(YEAR + 1, 1, 1), True, YEAR + 1),
        (date(YEAR + 2, 1, 1), False, YEAR + 2),
    ],
)
def test_the_pages_open_with_last_year_while_receipts_are_missing(
    client: TestClient,
    books: Books,
    kim: User,
    monkeypatch: pytest.MonkeyPatch,
    now: date,
    done: bool,
    shown: int,
) -> None:
    """Until the end of March and only with a donation that has no receipt (#1127)."""
    gift = give(books, make_donor(books, kim), "50.00")
    if done:
        confirm(books, gift, kim)
    monkeypatch.setattr("tutti.modules.buchhaltung.donations.today", lambda: now)

    pages = [client.get(path).text for path in (GIFTS, RECEIPTS)]

    assert [f'<option value="{shown}" selected' in page for page in pages] == [True, True]


def test_a_year_is_confirmed_printed_and_cancelled(
    client: TestClient, books: Books, kim: User
) -> None:
    """Three gifts share a receipt, who has no address is named; a reversed entry shows."""
    erika, otto = make_donor(books, kim), make_donor(books, kim, "Otto Muster", city="")
    first = give(books, erika, "400.00")
    give(books, erika, "60.00", DonationKind.EXPENSE_WAIVER)
    give(books, otto)
    assert "3 Spenden über zusammen" in flat(client.get(f"{RECEIPTS}?year={YEAR}").text)
    page = flat(client.post(RECEIPTS, data={"year": str(YEAR)}).text)
    assert "1 Bestätigung ausgestellt." in page
    assert "Anschrift oder Buchung fehlt: Otto Muster" in page
    receipt = only_row(books, AccountingDonationReceipt)
    assert receipt.amount == 460 and "Sammelbestätigung" in page

    path = f"{RECEIPTS}/{receipt.id}"
    page = client.get(path)
    assert "400,00" in page.text and "60,00" in page.text
    file = client.get(f"{path}/file?download=true")
    assert file.headers["content-type"] == "application/pdf"
    assert f'attachment; filename="{receipt.label}.pdf"' == file.headers["content-disposition"]
    assert file.headers["cache-control"] == "no-store"
    printed = client.get(f"{RECEIPTS}/print?year={YEAR}")
    assert "Erika Beispiel" in text_of(printed.content)

    reversal.reverse_entry(books.db, books.group, first.entry, GIVEN, "Rücklastschrift", kim)
    books.db.commit()
    assert "bestätigten Spende wurde storniert" in client.get(path).text
    assert "Ordne die richtige Buchung zu" in client.get(f"{GIFTS}/{first.id}").text

    assert "Grund" in client.post(f"{path}/cancel", data={"reason": " "}).text
    page = flat(client.post(f"{path}/cancel", data={"reason": "Geld ging zurück"}).text)
    assert f"{receipt.label} storniert." in page and "Geld ging zurück" in page
    assert "-storniert.pdf" in client.get(f"{path}/file").headers["content-disposition"]
    assert "keine Bestätigungen" in client.get(f"{RECEIPTS}/print?year={YEAR}").text


def test_one_donor_gets_the_receipt_of_a_year(client: TestClient, books: Books, kim: User) -> None:
    """The dialog of the donor leads back there; a second time there is nothing to do."""
    donor = make_donor(books, kim)
    give(books, donor)
    assert 'name="donor_id"' in client.get(f"{DONORS}/{donor.id}").text
    data = {"year": str(YEAR), "donor_id": str(donor.id)}
    answer = client.post(RECEIPTS, data=data)
    assert str(answer.url).endswith(f"{DONORS}/{donor.id}") and "ZB-" in answer.text
    assert "ist alles bestätigt" in client.post(RECEIPTS, data=data).text
    assert "ganze Zahl" in client.post(RECEIPTS, data={"year": ""}).text


def test_a_club_without_a_notice_issues_nothing(
    client: TestClient, books: Books, kim: User
) -> None:
    """Every page says what is missing and offers no button."""
    donation_setup.update(books.db, books.group.account_id, {"notice_kind": None})
    donor = make_donor(books, kim)
    donation = give(books, donor)
    for path in (GIFTS, RECEIPTS, f"{GIFTS}/{donation.id}", f"{DONORS}/{donor.id}", SETUP):
        page = client.get(path).text
        assert "Bescheids vom Finanzamt fehlen" in page, path
        assert 'data-bs-target="#donation-issue"' not in page
        assert 'data-bs-target="#receipts-issue"' not in page
    assert "Bescheids" in client.post(f"{GIFTS}/{donation.id}/receipt").text
    assert "Bescheids" in client.post(RECEIPTS, data={"year": str(YEAR)}).text


def test_receipts_go_out_by_mail(
    client: TestClient, books: Books, kim: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only machine-made ones; "send all" leaves out who has no address."""
    monkeypatch.setattr("tutti.modules.buchhaltung.donation_receipts.mail_enabled", lambda _: True)
    monkeypatch.setattr(
        "tutti.modules.buchhaltung.donation_receipt_routes.mail_enabled", lambda _: True
    )
    paper = confirm(books, give(books, make_donor(books, kim)), kim)
    page = client.get(f"{RECEIPTS}/{paper.id}").text
    assert "receipt-mail" not in page
    machine_made(books)
    erika = confirm(books, give(books, paper.donor, "70.00"), kim)
    confirm(books, give(books, make_donor(books, kim, "Otto Muster", email="")), kim)
    assert "Alle verschicken" in client.get(f"{RECEIPTS}?year={YEAR}").text
    page = flat(client.post(f"{RECEIPTS}/mail", data={"year": str(YEAR)}).text)
    assert "1 Bestätigung wird verschickt." in page and "Bei 1 Bestätigung fehlt" in page
    books.db.refresh(erika)
    assert (erika.mail_state, erika.mail_to) == (ReceiptMail.QUEUED, "erika@example.org")
    path = f"{RECEIPTS}/{erika.id}"
    assert "gültige E-Mail" in client.post(f"{path}/mail", data={"email": "kaputt"}).text
    page = client.post(f"{path}/mail", data={"email": "neu@example.org"}).text
    assert f"{erika.label} wird verschickt." in page and "neu@example.org" in page


# ---- donors --------------------------------------------------------------------------------


def test_a_donor_is_entered_and_changed(client: TestClient, books: Books, kim: User) -> None:
    """The list finds them; an old form is refused."""
    assert "Noch keine Spender." in client.get(DONORS).text
    data = {"name": "Musikhaus Muster GmbH", **ADDRESS}
    assert "Musikhaus Muster GmbH eingetragen." in client.post(DONORS, data=data).text
    donor = only_row(books, AccountingDonor)
    form = fields(client.get(f"{DONORS}/{donor.id}/edit").text)
    assert form["city"] == "Beispielstadt"
    changed = {**data, "city": "Musterhausen", "version": form["version"]}
    assert "Musterhausen" in client.post(f"{DONORS}/{donor.id}", data=changed).text
    late = client.post(f"{DONORS}/{donor.id}", data=changed)
    assert late.status_code == 409 and "inzwischen geändert" in late.text
    # Loading the answer of a form again only sends it again, so there is a link to the state of now
    assert f'href="{DONORS}/{donor.id}/edit" target="_blank"' in late.text
    wrong = client.post(DONORS, data={"name": ""})
    assert wrong.status_code == 422 and "Gespeicherten Stand" not in wrong.text
    assert "Musikhaus" in client.get(f"{DONORS}?q=musterh").text
    assert "Keine Spender gefunden." in client.get(f"{DONORS}?q=xyz").text


# ---- setup and rights ----------------------------------------------------------------------


def test_the_setup_is_saved_with_a_signature(client: TestClient, books: Books, kim: User) -> None:
    """The sample shows what was entered; without the notice there is none."""
    page = client.get(SETUP).text
    assert "Der Verein kann Spenden bestätigen" in page
    data = {
        "club_name": "Musikverein Muster e. V.",
        "street": "Am Bach 2",
        "postal_code": "12345",
        "city": "Beispielstadt",
        "notice_kind": "assessment",
        "notice_date": date(YEAR - 1, 3, 1).isoformat(),
        "notice_period": "2024",
        "purposes": "von Kunst und Kultur",
        "machine_reported_on": date(YEAR - 1, 4, 1).isoformat(),
        "signer": "Kim Kasse",
    }
    assert "Gespeichert." in client.post(SETUP, data=data).text
    # The audit log names the fields as the form does
    log = client.get(f"{BASE}/locking/log").text
    assert "→ Anlage zum Körperschaftsteuerbescheid" in log and "→ Am Bach 2" in log
    assert "Name wie in der Satzung" in log
    assert "Bitte wähle ein Bild aus." in client.post(f"{SETUP}/signature").text
    assert client.get(f"{SETUP}/signature").status_code == 404
    files = {"picture": ("ich.png", signature(), "image/png")}
    assert (
        "Sie steht auf jeder Bestätigung über Geldspenden."
        in client.post(f"{SETUP}/signature", files=files).text
    )
    assert client.get(f"{SETUP}/signature").headers["content-type"] == "image/png"
    for kind in ("money", "in_kind", "collective"):
        sample = client.get(f"{SETUP}/sample?kind={kind}")
        assert "Musikverein Muster e. V." in text_of(sample.content)
    assert "Unterschrift entfernt." in client.post(f"{SETUP}/signature/delete").text
    # A refused form comes back with everything that was entered (#1103)
    refused = client.post(
        SETUP, data={**data, "signer": "Uli Unterschrift", "notice_date": "gestern"}
    )
    assert refused.status_code == 422
    assert "gültiges Datum" in refused.text
    assert re.findall(r'aria-invalid="true"[^>]*name="(\w+)"', refused.text) == ["notice_date"]
    assert fields(refused.text)["signer"] == "Uli Unterschrift"
    assert fields(refused.text)["street"] == "Am Bach 2"
    assert '<option value="assessment" selected>' in refused.text
    assert 'value="Uli Unterschrift"' not in client.get(SETUP).text
    client.post(SETUP, data={**data, "notice_kind": ""})
    assert "Bescheids" in client.get(f"{SETUP}/sample").text


def test_who_only_reads_changes_nothing(client: TestClient, books: Books, kim: User) -> None:
    """Auditors see everything without buttons; a member without the right gets 404."""
    donation = give(books, make_donor(books, kim))
    receipt = confirm(books, donation, kim)
    log_in(client, join(books, "Petra Prüfer", "kassenpruefer"), books.settings)
    for path in (
        GIFTS,
        RECEIPTS,
        DONORS,
        SETUP,
        f"{GIFTS}/{donation.id}",
        f"{RECEIPTS}/{receipt.id}",
        f"{DONORS}/{donation.donor_id}",
    ):
        answer = client.get(path)
        assert answer.status_code == 200, path
        main = answer.text.split("<main", 1)[1]
        assert 'method="post"' not in main or path == SETUP, path
    assert client.get(f"{RECEIPTS}/{receipt.id}/file").status_code == 200
    assert client.get(f"{SETUP}/signature").status_code in (403, 404)
    assert client.post(f"{RECEIPTS}/{receipt.id}/cancel", data={"reason": "x"}).status_code == 403
    log_in(client, join(books, "Anna Beispiel"), books.settings)
    assert client.get(GIFTS).status_code in (403, 404)
