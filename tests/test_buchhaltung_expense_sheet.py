# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the blank sheet for expenses on paper (#1429).

It names the legal entity of the books, carries the texts of the setup and is there for whoever
hands in expenses or enters those of others. Names are invented.
"""

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books, make_two_books
from tests.cash_helpers import member_with
from tests.expense_helpers import join, make_expense_books
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import AccountingSettings
from tutti.modules.buchhaltung import setup
from tutti.modules.buchhaltung.access import APPROVE, EXPENSES, READ, SETUP, WRITE
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.expense_sheet_pdf import RECEIPT_HEIGHT, render_expense_sheet

BASE = "/g/beispiel/accounting"
SHEET = f"{BASE}/expense-sheet.pdf"


@pytest.fixture
def books(
    client: TestClient, db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Books:
    """Creates books.

    :param client: Starts the app.
    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Moves the clock.
    :return: The books.
    """
    return make_expense_books(db_session, settings, monkeypatch)


def words(data: bytes) -> str:
    """Reads a PDF of one page with evened out blanks.

    :param data: The file.
    :return: Its text.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert document.page_count == 1
        return " ".join(document[0].get_text().split())


def test_the_sheet_asks_for_what_the_form_asks(books: Books, settings: Settings) -> None:
    """Everything the treasurer needs to enter the claim, on one page."""
    text = words(render_expense_sheet(books.db, settings, books.group))
    for part in (
        "Auslagenersatz",
        books.group.account.name,
        "Vorname und Name",
        "Betrag in Euro",
        "Datum des Belegs",
        "Wofür",
        "IBAN",
        "spende es dem Verein",
        "Bitte mit dem Beleg bei der Kasse abgeben.",
    ):
        assert part in text, part


def test_the_receipt_goes_below_everything_to_read(books: Books, settings: Settings) -> None:
    """Its field starts under the last detail and holds a receipt from a till, 80 mm and more."""
    data = render_expense_sheet(books.db, settings, books.group)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        page = document[0]
        frames = [d["rect"] for d in page.get_drawings() if d["dashes"] not in (None, "", "[] 0")]
        [frame] = [rect for rect in frames if rect.height > 100]
        [last] = page.search_for("bei der Kasse abgeben.")
    assert frame.y0 > last.y1 and frame.height >= RECEIPT_HEIGHT


def test_long_hints_move_the_receipt_to_the_next_page(books: Books, settings: Settings) -> None:
    """The field never gets smaller than a receipt."""
    note = "\n".join(["Bitte an Kim."] * 40)
    setup.update_settings(books.db, books.group.books_id, {"expense_sheet_note": note})
    data = render_expense_sheet(books.db, settings, books.group)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        assert document.page_count == 2 and "Beleg nur in dieses Feld" in document[1].get_text()


def test_the_association_has_its_own_sheet(db_session: Session, settings: Settings) -> None:
    """Name and texts are those of the books, not of the account."""
    two = make_two_books(db_session, settings)
    changes = {"expense_sheet_note": "Bitte an Kim.", "expense_sheet_footer": "Bank\nBeispielbank"}
    setup.update_settings(db_session, two.friends.group.books_id, changes)
    theirs = words(render_expense_sheet(db_session, settings, two.friends.group))
    ours = words(render_expense_sheet(db_session, settings, two.club.group))
    assert "Förderverein Beispielstadt" in theirs and "Musikverein Beispielstadt" in ours
    assert "Bitte an Kim." in theirs and "Beispielbank" in theirs
    assert "Kasse abgeben" not in theirs and "Bitte an Kim." not in ours


def test_long_texts_are_refused_and_lines_stay(books: Books) -> None:
    """Line breaks of a browser are evened out, a text above the limit is refused."""
    books_id = books.group.books_id
    setup.update_settings(books.db, books_id, {"expense_sheet_footer": " Eins \r\n\r\nZwei\r\n"})
    assert books.db.get_one(AccountingSettings, books_id).expense_sheet_footer == "Eins\n\nZwei"
    with pytest.raises(AccountingError) as refused:
        setup.update_settings(books.db, books_id, {"expense_sheet_note": "a" * 1001})
    assert refused.value.field == "expense_sheet_note"


@pytest.mark.parametrize("right", [EXPENSES, READ, WRITE, APPROVE])
def test_who_hands_in_or_enters_expenses_gets_the_sheet(
    books: Books, client: TestClient, settings: Settings, right: str
) -> None:
    """One right of these is enough, the settings of the module are none of them."""
    log_in(client, member_with(books.db, books.group, "Anna", right).user, settings)
    answer = client.get(SHEET)
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/pdf"


def test_without_a_right_there_is_no_sheet(
    books: Books, client: TestClient, settings: Settings
) -> None:
    """Somebody without any of the rights is turned away."""
    log_in(client, member_with(books.db, books.group, "Gast").user, settings)
    assert client.get(SHEET).status_code in (403, 404)


def test_the_pages_offer_the_sheet_and_the_setup_changes_it(
    books: Books, client: TestClient, settings: Settings
) -> None:
    """Both lists of claims link it; a refused text stays in its field below its own heading."""
    log_in(client, join(books, "Anna Beispiel"), settings)
    assert SHEET in client.get(f"{BASE}/my-expenses").text
    log_in(client, join(books, "Kim Kasse", "kassier"), settings)
    assert SHEET in client.get(f"{BASE}/expenses").text
    assert SHEET in client.get(f"{BASE}/setup").text

    path = f"{BASE}/setup/expense-sheet"
    long = client.post(path, data={"expense_sheet_note": "Lang" * 300})
    assert long.status_code == 422 and "LangLang" in long.text
    saved = client.post(path, data={"expense_sheet_note": "Zu Kim."}, follow_redirects=False)
    assert saved.status_code == 303 and saved.headers["location"].endswith("#auslagenersatz")
    assert "Zu Kim." in client.get(f"{BASE}/setup").text

    log_in(client, member_with(books.db, books.group, "Leser", READ).user, settings)
    assert client.post(path, data={}).status_code == 403
    assert "Zu Kim." in client.get(f"{BASE}/setup").text
    log_in(client, member_with(books.db, books.group, "Einrichter", READ, SETUP).user, settings)
    client.post(path, data={})
    assert "Zu Kim." not in client.get(f"{BASE}/setup").text
