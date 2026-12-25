# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages and JSON routes of the reports of a fiscal year (#703).

Who may see them, the links to the entries, the choice of the year, the files, the hint near the
limit of the taxation and what the API answers. The figures themselves are tested on the services
in ``test_buchhaltung_reports.py``. All names are invented.
"""

# ruff: noqa: F811
import csv
import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books
from tests.factories import make_user
from tests.test_buchhaltung_budget_api import Call, as_role  # noqa: F401
from tests.test_buchhaltung_budget_pages import log_in_as
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import EntryDirection, FiscalYearStatus
from tutti.modules.buchhaltung import journal
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.years import create_fiscal_year, list_years, set_opening_balance

PAGES = "/g/beispiel/accounting/reports"
START = "/g/beispiel/accounting"
IN = EntryDirection.IN
PATHS = ("/reports/annual", "/reports/annual/export", "/reports/spheres", "/reports/spheres/export")


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with some entries of two years; today lies in the second one.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    monkeypatch.setattr(journal, "today", lambda: date(YEAR, 6, 1))
    books = make_books(db_session, settings)
    before = create_fiscal_year(db_session, books.group.account_id, YEAR - 1)
    set_opening_balance(db_session, before, books.bank, Decimal("1000.00"))
    old = date(YEAR - 1, 5, 4)
    books.booked("200.00", books.line("40000", "200.00"), direction=IN, booked_on=old)
    before.status = FiscalYearStatus.CLOSED
    line = books.line("68200", "120.00", cost_center_id=books.band.id)
    books.booked("120.00", line)
    books.booked("1300.00", books.line("42051", "1300.00"), direction=IN)
    db_session.commit()
    return books


# ---- pages ---------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["kassier", "kassenpruefer", "board"])
def test_who_reads_the_books_sees_both_reports(client: TestClient, books: Books, role: str) -> None:
    """Treasurer, auditor and board: pages, menu, tile and all files.

    :param role: Key of the role.
    """
    log_in_as(client, books, role)
    annual = client.get(f"{PAGES}/annual")
    assert annual.status_code == 200
    assert "Kassenbericht" in annual.text and "Festbetrieb" in annual.text
    spheres = client.get(f"{PAGES}/spheres")
    assert spheres.status_code == 200
    assert "Wirtschaftlicher Geschäftsbetrieb" in spheres.text
    assert 'href="/g/beispiel/accounting/reports/annual"' in client.get(START).text
    for name in ("annual", "spheres"):
        for file_format in ("pdf", "csv", "xlsx"):
            answer = client.get(f"{PAGES}/{name}/export", params={"format": file_format})
            assert answer.status_code == 200
            assert f"{YEAR}-vorlaeufig.{file_format}" in answer.headers["content-disposition"]


@pytest.mark.parametrize("roles", [(), ("organisation",)])
def test_members_and_the_organising_team_do_not(
    client: TestClient, books: Books, roles: tuple[str, ...]
) -> None:
    """The rights of the budget report open neither page nor file.

    :param roles: Keys of the roles.
    """
    log_in_as(client, books, *roles)
    for path in ("annual", "annual/export", "spheres", "spheres/export"):
        assert client.get(f"{PAGES}/{path}").status_code in (403, 404)


def test_every_amount_leads_to_its_entries(client: TestClient, books: Books) -> None:
    """Account and area are filters of the journal, only booked entries are behind a figure."""
    log_in_as(client, books, "kassenpruefer")
    ledger = books.ledger("42051").id
    link = f"/g/beispiel/accounting/entries?year={books.year.id}&amp;ledger={ledger}"
    assert f'href="{link}&amp;status=booked"' in client.get(f"{PAGES}/annual").text
    text = client.get(f"{PAGES}/spheres").text
    assert f'href="{link}&amp;status=booked&amp;sphere=commercial"' in text


def test_the_year_is_chosen_and_compared(client: TestClient, books: Books) -> None:
    """The current year is provisional and stands beside the one before, the closed one is final."""
    log_in_as(client, books, "kassier")
    books.draft("5.00")
    books.db.commit()
    now = client.get(f"{PAGES}/annual", params={"year": "xyz"}).text
    assert "vorläufig" in now and "1 Entwurf zählt noch nicht." in now
    assert "nw-report-compared" in now
    before = list_years(books.db, books.group.account_id)[-1]
    old = client.get(f"{PAGES}/annual", params={"year": str(before.id)}).text
    assert "vorläufig" not in old and "nw-report-compared" not in old
    assert "Mitgliedsbeiträge" in old and "Festbetrieb" not in old
    assert "45.000,00" in client.get(f"{PAGES}/spheres", params={"year": str(before.id)}).text
    for name in ("annual", "spheres"):
        answer = client.get(f"{PAGES}/{name}/export", params={"year": str(before.id)})
        assert f'-{YEAR - 1}.pdf"' in answer.headers["content-disposition"]
        # A page falls back to the current year, a file must not
        assert client.get(f"{PAGES}/{name}/export", params={"year": "xyz"}).status_code == 404


def test_cost_centers_come_on_request(client: TestClient, books: Books) -> None:
    """The box carries over to the files."""
    log_in_as(client, books, "kassier")
    assert "Nach Kostenstellen" not in client.get(f"{PAGES}/annual").text.split('id="report"')[1]
    text = client.get(f"{PAGES}/annual", params={"centers": "1"}).text
    assert "Nach Kostenstellen" in text.split('id="report"')[1] and "&amp;centers=1" in text
    export = client.get(f"{PAGES}/annual/export", params={"format": "csv", "centers": "1"})
    assert "Ergebnis je Kostenstelle" in export.text


def test_the_start_page_warns_near_the_limit(client: TestClient, books: Books) -> None:
    """A plain figure far below, a warning from 80 percent on, nothing if not nonprofit."""
    log_in_as(client, books, "kassier")
    page = client.get(START).text
    assert "bis zur Steuergrenze" in page and "Besteuerungsgrenze" not in page
    books.booked("40000.00", books.line("42051", "40000.00"), direction=IN)
    books.db.commit()
    assert f"hat {YEAR} schon 82 Prozent der Besteuerungsgrenze" in client.get(START).text
    books.booked("9000.00", books.line("42052", "9000.00"), direction=IN)
    books.db.commit()
    assert f"liegt {YEAR} über der Besteuerungsgrenze" in client.get(START).text
    assert "überschritten" in client.get(f"{PAGES}/spheres").text
    settings_of(books.db, books.group.account_id).nonprofit = False
    books.db.commit()
    for path in (START, f"{PAGES}/spheres"):
        assert "Besteuerungsgrenze" not in client.get(path).text


def test_a_line_without_an_area_is_named(client: TestClient, books: Books) -> None:
    """VAT paid to the tax office belongs to no area."""
    log_in_as(client, books, "kassier")
    assert "Ohne Bereich" not in client.get(f"{PAGES}/spheres").text
    books.booked("30.00", books.line("38400", "30.00"))
    books.db.commit()
    page = client.get(f"{PAGES}/spheres").text
    assert "Ohne Bereich" in page and "kannst du den Bereich in der Buchung wählen" in page
    link = f"/g/beispiel/accounting/entries?year={books.year.id}&ledger={books.ledger('38400').id}"
    assert f'href="{link}&status=booked&sphere=none"'.replace("&", "&amp;") in page
    assert "1 Buchung" in client.get(f"{START}/entries", params={"sphere": "none"}).text
    log_in_as(client, books, "kassenpruefer")
    assert "kannst du den Bereich" not in client.get(f"{PAGES}/spheres").text


def test_books_without_a_year_say_so(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Pages explain it, files are not found."""
    books = make_books(db_session, settings)
    db_session.delete(books.year)
    db_session.commit()
    log_in_as(client, books, "kassier")
    for name in ("annual", "spheres"):
        assert "Noch keine Geschäftsjahre." in client.get(f"{PAGES}/{name}").text
        assert client.get(f"{PAGES}/{name}/export").status_code == 404


# ---- API -----------------------------------------------------------------------------------


def test_the_api_answers_the_report_for_the_assembly(as_role: Call, books: Books) -> None:
    """Balances, both sides with the year before and the cost centers; it closes."""
    api = as_role("kassenpruefer")

    report = api("GET", "/reports/annual")

    assert (report["fiscal_year_name"], report["previous_year_name"]) == (str(YEAR), str(YEAR - 1))
    assert (report["provisional"], report["drafts"]) == (True, 0)
    assert (report["opening"], report["result"], report["closing"]) == (
        "1200.00",
        "1180.00",
        "2380.00",
    )
    assert (report["transit"], report["previous_result"]) == ("0.00", "200.00")
    [fees, party] = report["income"]["groups"]
    assert (fees["name"], fees["amount"], fees["previous"]) == (
        "Mitgliedsbeiträge",
        "0.00",
        "200.00",
    )
    assert [row["number"] for row in party["ledger_accounts"]] == ["42051"]
    centers = {row["code"]: row for row in report["cost_centers"]}
    assert centers[books.band.code]["result"] == "-120.00"
    assert centers[""]["cost_center_id"] is None
    old = api("GET", "/reports/annual", fiscal_year_id=report["previous_year_id"])
    assert (old["provisional"], old["previous_year_id"], old["income"]["previous"]) == (
        False,
        None,
        None,
    )


def test_the_api_answers_the_areas(as_role: Call, books: Books) -> None:
    """Four areas, their accounts and the limit; ``null`` for a club that is not nonprofit."""
    api = as_role("board")
    report = api("GET", "/reports/spheres")
    found = {row["sphere"]: row for row in report["spheres"]}
    assert list(found) == ["ideal", "asset_management", "purpose_business", "commercial"]
    assert found["ideal"]["expenses"] == "120.00"
    [row] = found["commercial"]["ledger_accounts"]
    assert (row["number"], row["direction"], row["amount"]) == ("42051", "in", "1300.00")
    assert report["commercial_limit"] == {
        "year": YEAR,
        "source_year": YEAR,
        "limit": "50000",
        "income": "1300.00",
        "rest": "48700.00",
        "percent": 2,
        "state": "ok",
    }
    settings_of(books.db, books.group.account_id).nonprofit = False
    books.db.commit()
    assert api("GET", "/reports/spheres")["commercial_limit"] is None


def test_the_api_delivers_the_files(as_role: Call, books: Books) -> None:
    """A PDF unless another format is wanted; amounts are numbers in the table."""
    api = as_role("kassier")
    for path, name in (("annual", "kassenbericht"), ("spheres", "euer")):
        answer = api("GET", f"/reports/{path}/export")
        assert answer.content.startswith(b"%PDF")
        assert f'"{name}-{YEAR}-vorlaeufig.pdf"' in answer.headers["content-disposition"]
        api("GET", f"/reports/{path}/export", format="docx", status=422)
    answer = api("GET", "/reports/annual/export", format="csv", cost_centers=True)
    rows = list(csv.DictReader(io.StringIO(answer.content.decode("utf-8-sig")), delimiter=";"))
    found = {row["Konto"]: (row["Betrag"], row["Vorjahr"]) for row in rows}
    assert found["68200"] == ("120,00", "0,00")
    assert "Ausgaben je Kostenstelle" in {row["Abschnitt"] for row in rows}
    answer = api("GET", "/reports/spheres/export", format="xlsx")
    values = list(load_workbook(io.BytesIO(answer.content)).active.iter_rows(values_only=True))
    assert values[1] == (
        "Ideeller Bereich",
        "Ausgaben",
        "68200",
        "Noten und Fachliteratur",
        120,
        "vorläufig",
    )


def test_the_api_keeps_rights_and_clubs_apart(as_role: Call, books: Books) -> None:
    """403 without the right to read, 404 for the year of another club and an unknown one."""
    for roles in ((), ("organisation",)):
        without = as_role(*roles)
        for path in PATHS:
            without("GET", path, status=403)
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, books.settings, "fremd", other)
    books.db.commit()
    api = as_role("kassier")
    for path in PATHS:
        for year in (foreign.year.id, uuid.uuid4()):
            api("GET", path, status=404, fiscal_year_id=str(year))
