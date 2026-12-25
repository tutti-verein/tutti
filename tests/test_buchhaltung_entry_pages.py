# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of entries, receipts and the ledger (#694).

What a treasurer does in the browser: photograph a receipt, enter and split an entry, book it, look
at journal and ledger. The rules are tested on the services, the JSON routes in
``test_buchhaltung_entries_api.py``. Names and numbers are invented.
"""

import re
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import PDF, REASON, Books, make_books
from tests.factories import add_member, make_user
from tests.helpers import HTMX, log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingDocument,
    AccountingEntry,
    EntryDirection,
    EntryStatus,
    Role,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import entry_routes, journal
from tutti.modules.buchhaltung.entry_form import copy_of
from tutti.modules.buchhaltung.setup import set_vat_status

BASE = "/g/beispiel/accounting"
FILE = ("bon.pdf", PDF, "application/pdf")


def log_in_as(client: TestClient, books: Books, role: str) -> None:
    """Logs a member of the group in.

    :param client: Test client.
    :param books: The books.
    :param role: Key of the role.
    """
    user = make_user(books.db, f"Kim {role}")
    add_member(books.db, books.group, user, Role.MEMBER, extra_roles=(role,))
    log_in(client, user, books.settings)


@pytest.fixture
def books(client: TestClient, db_session: Session, settings: Settings) -> Books:
    """Creates books and logs their treasurer in.

    :param client: Test client.
    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    books = make_books(db_session, settings)
    log_in_as(client, books, "kassier")
    return books


def form(books: Books, amount: str = "119,00", **values: Any) -> dict[str, Any]:
    """Fills in the form of an expense with one line for sheet music.

    :param books: The books.
    :param amount: Amount as typed.
    :param values: Further or other fields.
    :return: The fields.
    """
    return {
        "booked_on": "2026-05-04",
        "direction": "out",
        "amount": amount,
        "money_account_id": str(books.bank.id),
        "line_ledger": [str(books.ledger("68200").id)],
        "line_amount": [""],
        **values,
    }


def only_entry(books: Books) -> AccountingEntry:
    """Reads the only entry, as the request left it.

    :param books: The books.
    :return: The entry.
    """
    books.db.expire_all()
    return books.db.scalars(select(AccountingEntry)).one()


def test_a_photographed_receipt_is_booked_with_two_tax_rates(
    client: TestClient, books: Books
) -> None:
    """The way of the issue: photo, form, split with 19 % and 7 %, booked in one go."""
    set_vat_status(
        books.db,
        books.group.account_id,
        valid_from=books.year.starts_on,
        status=VatStatus.STANDARD,
    )
    books.db.commit()
    data = form(
        books,
        "226,00",
        counterparty="Musikhaus Muster",
        line_ledger=[str(books.ledger("52002").id), str(books.ledger("68200").id)],
        line_amount=["119,00", ""],
        line_center=[str(books.festival.id), ""],
        line_tax=["input_standard", "input_reduced"],
        line_sphere=["", ""],
        line_text=["", ""],
        book="1",
    )
    answer = client.post(
        f"{BASE}/entries", data=data, files={"photos": FILE}, follow_redirects=False
    )

    entry = only_entry(books)
    assert answer.headers["location"] == f"{BASE}/entries/{entry.id}"
    assert (entry.display_number, entry.documents[0].filename) == ("2026-0001", "bon.pdf")
    assert [(str(line.amount), str(line.tax_amount)) for line in entry.lines] == [
        ("119.00", "19.00"),
        ("107.00", "7.00"),
    ]
    # The receipt knows what the form said
    document = entry.documents[0]
    assert (document.issuer, str(document.amount)) == ("Musikhaus Muster", "226.00")
    page = client.get(answer.headers["location"]).text
    assert "2026-0001" in page and "19,00 €" in page and "bon.pdf" in page


def test_a_refused_form_keeps_what_was_typed_and_the_upload(
    client: TestClient, books: Books
) -> None:
    """The photo is stored and ticked although the amount is wrong; nothing is booked."""
    data = form(books, "zwölf", text="Saiten", book="1")
    answer = client.post(f"{BASE}/entries", data=data, files={"files": FILE})

    assert answer.status_code == 422
    assert "zwölf" in answer.text and "Saiten" in answer.text
    document = books.db.scalars(select(AccountingDocument)).one()
    assert re.search(rf'value="{document.id}"[^>]*checked', answer.text)
    assert books.db.scalars(select(AccountingEntry)).all() == []

    data = form(books, "12,00", document_id=[str(document.id)], book="1")
    client.post(f"{BASE}/entries", data=data)
    assert only_entry(books).documents == [document]


def test_a_receipt_joins_an_entry_with_an_old_slip_in_its_day(
    client: TestClient, books: Books
) -> None:
    """The document date from before the rule (#1183) comes back unchanged, the receipt is new."""
    client.post(f"{BASE}/entries", data=form(books, "12,00", document_date="2026-05-04"))
    entry = only_entry(books)
    entry.document_date = date(26, 5, 4)
    books.db.commit()
    books.db.refresh(entry)

    data = form(books, "12,00", document_date="0026-05-04", version=str(entry.version))
    answer = client.post(f"{BASE}/entries/{entry.id}", data=data, files={"files": FILE})

    assert answer.status_code == 200, answer.text
    entry = only_entry(books)
    assert entry.document_date == date(26, 5, 4)
    assert [document.document_date for document in entry.documents] == [None]


def test_a_bad_file_does_not_lose_the_good_one(client: TestClient, books: Books) -> None:
    """Of two uploads the one that is no receipt is named, the other one stays."""
    files = [("files", FILE), ("files", ("notiz.txt", b"Notiz", "text/plain"))]
    answer = client.post(f"{BASE}/entries", data=form(books), files=files)
    assert answer.status_code == 422
    assert "notiz.txt" in answer.text
    assert books.db.scalars(select(AccountingDocument.filename)).all() == ["bon.pdf"]


def test_a_draft_is_changed_and_booked_with_a_reason(client: TestClient, books: Books) -> None:
    """Without a receipt the page asks for a reason, which stands on the entry afterwards."""
    client.post(f"{BASE}/entries", data=form(books))
    entry = only_entry(books)
    path = f"{BASE}/entries/{entry.id}"
    assert entry.status == EntryStatus.DRAFT

    page = client.post(f"{path}/book", data={"version": entry.version})
    assert only_entry(books).status == EntryStatus.DRAFT
    assert "Begründung" in page.text or "Beleg" in page.text
    client.post(path, data=form(books, "50,00", version=str(only_entry(books).version)))
    assert str(only_entry(books).amount) == "50.00"
    client.post(
        f"{path}/book",
        data={"version": only_entry(books).version, "no_document_reason": REASON},
    )
    assert only_entry(books).display_number == "2026-0001"
    assert REASON in client.get(path).text


def test_an_old_form_does_not_overwrite_a_newer_change(client: TestClient, books: Books) -> None:
    """Two people had the entry open; the second one gets the form back with the reason."""
    entry = books.booked("25.00")
    books.db.commit()
    path, version = f"{BASE}/entries/{entry.id}", str(entry.version)
    first = form(books, "25,00", text="Erste", no_document_reason=REASON, version=version)
    client.post(path, data=first)
    answer = client.post(path, data=first | {"text": "Zweite"})
    assert answer.status_code == 409
    assert "Zweite" in answer.text
    assert only_entry(books).text == "Erste"
    # Loading this page again only sends the form again, so a link leads to the entry as it is now
    assert f'href="{path}/edit" target="_blank"' in answer.text
    assert "lade sie neu" not in answer.text
    wrong = client.post(path, data=first | {"amount": "abc"})
    assert wrong.status_code == 422 and "Gespeicherten Stand" not in wrong.text


def test_new_forms_start_from_an_entry_or_a_receipt(client: TestClient, books: Books) -> None:
    """A copy takes partner and lines but no number; a receipt fills in what is known about it."""
    entry = books.booked("25.00", counterparty="Notenversand Muster", external_reference="RE-77")
    document = books.document(issuer="Musikhaus Muster", amount=books.values("31.90").amount)
    books.db.commit()

    copy = client.get(f"{BASE}/entries/new?copy={entry.id}").text
    assert "Notenversand Muster" in copy and "RE-77" not in copy
    text = client.get(f"{BASE}/entries/new?document={document.id}").text
    assert "Musikhaus Muster" in text and "31,90" in text
    assert re.search(rf'value="{document.id}"[^>]*checked', text)
    for name in ("copy", "document"):
        missing = f"{BASE}/entries/new?{name}=00000000-0000-0000-0000-000000000000"
        assert client.get(missing).status_code == 404


def chosen(page: str, name: str) -> list[str]:
    """Reads what the selects of the form stand on, "" for the usual value.

    :param page: The page.
    :param name: Name of the field.
    :return: The chosen value of each select with that name.
    """
    selects = re.findall(rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', page, re.DOTALL)
    found = [re.findall(r'<option[^>]*value="([^"]*)"[^>]*\bselected\b', each) for each in selects]
    return [each[0] if each else "" for each in found]


def test_a_form_names_only_what_differs_from_the_usual(client: TestClient, books: Books) -> None:
    """The usual tax key follows another account and another VAT status, a chosen one stays."""
    account_id = books.group.account_id
    takings: dict[str, Any] = {"direction": EntryDirection.IN}
    before = books.booked("25.00", books.line("42051", "25.00"), **takings)
    set_vat_status(books.db, account_id, valid_from=date(2026, 6, 1), status=VatStatus.STANDARD)
    takings["booked_on"] = date(2026, 7, 1)
    usual, own = (
        books.booked("25.00", books.line("42051", "25.00", **values), **takings)
        for values in ({}, {"tax_key": TaxKey.EXEMPT, "sphere": Sphere.PURPOSE_BUSINESS})
    )
    books.db.commit()
    assert usual.lines[0].tax_key != before.lines[0].tax_key

    for entry, tax, sphere in (
        (before, "", ""),
        (usual, "", ""),
        (own, "exempt", "purpose_business"),
    ):
        for path in (f"/entries/{entry.id}/edit", f"/entries/new?copy={entry.id}"):
            page = client.get(BASE + path)
            assert page.status_code == 200
            assert chosen(page.text, "line_tax")[0] == tax, path
            assert chosen(page.text, "line_sphere")[0] == sphere, path


def test_the_copy_of_a_negative_entry_is_positive(books: Books) -> None:
    """Amount and lines turn round together, or the lines would not add up."""
    lines = (books.line("68200", "20.00"), books.line("68501", "5.00"))
    entry = books.draft("25.00", *lines)
    # Only a reversal may be negative
    entry.reversal_of_id = books.booked().id
    entry.amount = -entry.amount
    for line in entry.lines:
        line.amount = -line.amount
    form = copy_of(books.db, entry)
    assert (form.amount, [line.amount for line in form.lines]) == ("25,00", ["20,00", "5,00"])


def test_an_unticked_receipt_can_be_ticked_again(client: TestClient, books: Books) -> None:
    """A refused form still offers the receipt that was just taken off the entry."""
    document = books.document("bon.pdf")
    entry = books.draft("25.00", document_ids=[document.id])
    books.db.commit()
    data = form(books, "abc", version=str(entry.version))
    answer = client.post(f"{BASE}/entries/{entry.id}", data=data)
    assert answer.status_code == 422
    box = re.search(rf'<input[^>]*value="{document.id}"[^>]*>', answer.text)
    assert box and "checked" not in box.group()


def test_journal_ledger_and_start_page(client: TestClient, books: Books) -> None:
    """Filters without a meaning are ignored; the ledger shows the running balance."""
    books.booked("25.00", text="Saiten")
    income = {"direction": EntryDirection.IN, "text": "Losverkauf"}
    books.booked("100.00", books.line("42110", "100.00"), **income)
    books.db.commit()

    journal = client.get(f"{BASE}/entries").text
    assert "Saiten" in journal and "Losverkauf" in journal and "75,00 €" in journal
    assert "Losverkauf" not in client.get(f"{BASE}/entries?q=Saiten").text.split("<h1>")[1]
    odd = client.get(f"{BASE}/entries?direction=x&year=x&money=x&starts_on=x&sphere=x&page=99")
    assert odd.status_code == 200
    ledger = client.get(f"{BASE}/money-accounts/{books.bank.id}")
    assert "-25,00 €" in ledger.text and "75,00 €" in ledger.text
    start = client.get(BASE).text
    assert "Vereinskonto" in start and "75,00 €" in start


def test_a_later_day_is_named_and_does_not_count_yet(
    client: TestClient, books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mostly it is a slip: the page says so, and the balance of today stays right."""
    for module in (entry_routes, journal):
        monkeypatch.setattr(module, "today", lambda: date(2026, 5, 3))
    hint = "Das Datum 04.05.2026 liegt in der Zukunft."
    saved = client.post(
        f"{BASE}/entries", data=form(books, "25,00", no_document_reason=REASON, book="1")
    )
    assert "Gebucht als 2026-0001." in saved.text and hint in saved.text
    assert "mit späterem Datum: -25,00" in client.get(BASE).text

    for module in (entry_routes, journal):
        monkeypatch.setattr(module, "today", lambda: date(2026, 5, 4))
    saved = client.post(f"{BASE}/entries", data=form(books, "10,00"))
    assert "Entwurf gespeichert." in saved.text and hint not in saved.text
    assert "mit späterem Datum" not in client.get(BASE).text


def test_receipts_wait_in_the_inbox(client: TestClient, books: Books) -> None:
    """Several at once, the same file twice with a hint, changed and deleted on their pages."""
    files = [("files", FILE), ("photos", ("foto.pdf", PDF, "application/pdf"))]
    answer = client.post(f"{BASE}/documents", files=files)
    assert "doppelt hochgeladen" in answer.text
    assert "2 Belege hochgeladen" in answer.text
    inbox = client.get(f"{BASE}/documents?unlinked=1").text
    assert "bon.pdf" in inbox and "foto.pdf" in inbox

    document = books.db.scalars(
        select(AccountingDocument).where(AccountingDocument.filename == "bon.pdf")
    ).one()
    path = f"{BASE}/documents/{document.id}"
    client.post(path, data={"kind": "receipt", "amount": "12,50", "issuer": "Bäckerei Muster"})
    page = client.get(path).text
    assert "Bäckerei Muster" in page and "12,50 €" in page and "foto.pdf" in page
    assert client.get(f"{path}/file").content == PDF
    client.post(f"{path}/delete")
    assert client.get(path).status_code == 404
    assert "Bitte wähle eine Datei aus" in client.post(f"{BASE}/documents").text


def test_the_history_takes_corrections(client: TestClient, books: Books) -> None:
    """The part "Verlauf" of an entry and a receipt loads and takes a note."""
    entry, document = books.booked("25.00"), books.document()
    books.db.commit()
    for path in (f"{BASE}/entries/{entry.id}", f"{BASE}/documents/{document.id}"):
        client.post(f"{path}/history", data={"note": "Betrag stand anders auf dem Bon"})
        assert "Betrag stand anders" in client.get(f"{path}/history", headers=HTMX).text


def test_an_auditor_sees_everything_and_changes_nothing(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Every page opens without a form that writes, every write is refused."""
    books = make_books(db_session, settings)
    document = books.document()
    entry = books.draft("25.00", document_ids=[document.id])
    db_session.commit()
    log_in_as(client, books, "kassenpruefer")
    one, paper = f"/entries/{entry.id}", f"/documents/{document.id}"

    pages = ("", "/entries", "/documents", one, paper, f"/money-accounts/{books.bank.id}")
    for page in pages:
        answer = client.get(BASE + page)
        assert answer.status_code == 200, page
        assert 'method="post"' not in answer.text.split("<h1>")[1], page
    assert client.get(f"{BASE}{paper}/file").status_code == 200
    for path in ("/entries/new", f"{one}/edit"):
        assert client.get(BASE + path).status_code == 403
    for path in ("/entries", one, f"{one}/book", f"{one}/delete", paper, f"{paper}/delete"):
        assert client.post(BASE + path, data=form(books)).status_code == 403, path
    for path in (one, paper):
        assert client.post(f"{BASE}{path}/history", data={"note": "x"}).status_code == 403
    assert client.post(f"{BASE}/documents", files={"files": FILE}).status_code == 403


def test_pages_of_another_club_do_not_exist(client: TestClient, books: Books) -> None:
    """Every path with an id of another club answers 404."""
    owner = make_user(books.db, "Fremd")
    other = make_books(
        books.db, books.settings, "fremd", create_account(books.db, "Fremdverein", [owner])
    )
    entry, document = other.draft("44.00"), other.document()
    books.db.commit()
    one, paper = f"/entries/{entry.id}", f"/documents/{document.id}"

    reading = (one, f"{one}/edit", f"{one}/history", paper, f"{paper}/file", f"{paper}/history")
    new = (f"/entries/new?copy={entry.id}", f"/entries/new?document={document.id}")
    for path in (*reading, *new, f"/money-accounts/{other.bank.id}"):
        assert client.get(BASE + path).status_code == 404, path
    for path in (one, f"{one}/book", f"{one}/delete", paper, f"{paper}/delete"):
        assert client.post(BASE + path, data=form(books)).status_code == 404, path
    for path in (one, paper):
        assert client.post(f"{BASE}{path}/history", data={"note": "x"}).status_code == 404


def test_a_form_names_nothing_of_another_club(client: TestClient, books: Books) -> None:
    """An id of another club in a field is refused, for a new entry and for one that exists."""
    owner = make_user(books.db, "Fremd")
    other = make_books(
        books.db, books.settings, "fremd", create_account(books.db, "Fremdverein", [owner])
    )
    document, own = other.document(), books.draft("119.00")
    books.db.commit()
    transfer = {"direction": "transfer", "transfer_money_account_id": str(other.cash.id)}

    for foreign in (
        {"money_account_id": str(other.bank.id)},
        {"line_ledger": [str(other.ledger("68200").id)]},
        {"line_center": [str(other.band.id)]},
        {"document_id": [str(document.id)]},
        transfer,
    ):
        for path in ("/entries", f"/entries/{own.id}"):
            data = form(books, **{"version": str(own.version), **foreign})
            answer = client.post(BASE + path, data=data)
            assert answer.status_code == 422, (path, foreign)
            assert "Fremdverein" not in answer.text
    assert only_entry_of(books) == [(own.id, own.version)]


def only_entry_of(books: Books) -> list[Any]:
    """Reads ids and versions of the entries of the club, as the requests left them.

    :param books: The books.
    :return: Pairs of id and version.
    """
    rows = select(AccountingEntry.id, AccountingEntry.version)
    found = books.db.execute(rows.where(AccountingEntry.account_id == books.group.account_id))
    return [tuple(row) for row in found]
