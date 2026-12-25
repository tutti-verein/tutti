# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the services behind the reports of a fiscal year (#703).

The report for the assembly closes with the balances of the books, income and expenses go to the
area of the line, the limit of the taxation follows the year, and the files hold what the page
shows. Pages and API are in ``test_buchhaltung_report_pages.py``, the figures of a whole seeded year
in ``test_seed.py``. Names are invented.
"""

from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_books
from tests.factories import make_user
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingFiscalYear,
    AccountingLedgerGroup,
    AccountingMoneyAccount,
    EntryDirection,
    FiscalYearStatus,
    MoneyAccountKind,
    Sphere,
)
from tutti.modules.buchhaltung import ledgers
from tutti.modules.buchhaltung.annual_report import ReportSide, annual_report
from tutti.modules.buchhaltung.ledger_groups import create_group
from tutti.modules.buchhaltung.money_accounts import create_money_account
from tutti.modules.buchhaltung.report_export import annual_rows, sphere_rows
from tutti.modules.buchhaltung.report_pdf import render_annual, render_spheres
from tutti.modules.buchhaltung.report_texts import limit_text
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.sphere_report import (
    CommercialLimit,
    LimitState,
    SpherePart,
    commercial_limit,
    sphere_report,
)
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance

IN, OUT, TRANSFER = EntryDirection.IN, EntryDirection.OUT, EntryDirection.TRANSFER
EARLIER = date(YEAR - 1, 5, 4)


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books with opening balances.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


def year_before(books: Books) -> AccountingFiscalYear:
    """Opens the fiscal year before, with what lay on the accounts at its start.

    :param books: The books.
    :return: The year.
    """
    year = create_fiscal_year(books.db, books.group.account_id, YEAR - 1)
    set_opening_balance(books.db, year, books.bank, Decimal("500.00"))
    return year


def make_other_cash(books: Books) -> AccountingMoneyAccount:
    """Creates a second cash register.

    :param books: The books.
    :return: The money account.
    """
    return create_money_account(
        books.db,
        books.settings,
        books.group.account_id,
        name="Festkasse",
        kind=MoneyAccountKind.CASH,
        ledger_account_id=books.ledger("16100").id,
    )


def sums(side: ReportSide) -> dict[str, tuple[str, str | None]]:
    """Writes a side of the report down.

    :param side: Income or expenses.
    :return: Amount and that of the year before by the name of the group.
    """
    return {
        part.group.name if part.group else "": (
            str(part.amount),
            None if part.previous is None else str(part.previous),
        )
        for part in side.groups
    }


def area(parts: list[SpherePart], sphere: Sphere | None) -> SpherePart:
    """Finds an area.

    :param parts: Areas of the report.
    :param sphere: The area.
    :return: Its part.
    """
    return next(part for part in parts if part.sphere == sphere)


# ---- report for the assembly ---------------------------------------------------------------


def test_the_report_closes_with_the_balances(books: Books) -> None:
    """Start plus income minus expenses plus what passed through is what lies there at the end."""
    set_opening_balance(books.db, books.year, books.bank, Decimal("1000.00"))
    books.booked("300.00", books.line("40000", "300.00"), direction=IN)
    books.booked("45.50", books.line("68200", "45.50"))
    # Money back for a purchase lowers the expense
    books.booked("5.50", books.line("68200", "5.50"), direction=IN)
    # A fee kept back: 100 of income, 97 arrived
    fee = (books.line("40450", "100.00"), books.line("68550", "-3.00"))
    books.booked("97.00", *fee, direction=IN)
    books.booked(
        "20.00", books.line("13700", "20.00"), direction=IN, money_account_id=books.cash.id
    )
    books.booked("50.00", lines=(), direction=TRANSFER, transfer_money_account_id=books.cash.id)
    books.draft("999.00")

    report = annual_report(books.db, books.year)

    assert [(row.money.name, row.opening, row.closing) for row in report.money] == [
        ("Barkasse", Decimal(0), Decimal(70)),
        ("Vereinskonto", Decimal(1000), Decimal(1307)),
    ]
    assert sums(report.income) == {
        "Mitgliedsbeiträge": ("300.00", None),
        "Spenden": ("100.00", None),
    }
    assert sums(report.expenses) == {
        "Noten und Instrumente": ("40.00", None),
        "Verwaltung": ("3.00", None),
    }
    assert (report.result, report.transit) == (Decimal(357), Decimal(20))
    assert report.opening + report.result + report.transit == report.closing == Decimal(1377)
    assert (report.previous, report.previous_result, report.previous_transit) == (None, None, None)
    assert (report.provisional, report.drafts) == (True, 1)


def test_the_year_before_stands_beside_it(books: Books) -> None:
    """Also groups with entries in one of the two years, and nothing reads as minus zero."""
    year_before(books)
    books.booked("80.00", booked_on=EARLIER)
    books.booked("200.00", books.line("40000", "200.00"), direction=IN, booked_on=EARLIER)
    books.booked("12.00", books.line("68550", "12.00"))

    report = annual_report(books.db, books.year)

    assert report.previous.name == str(YEAR - 1)
    # The end of the year before is the start of this one
    assert [row.opening for row in report.money if row.money == books.bank] == [Decimal(620)]
    assert sums(report.income) == {"Mitgliedsbeiträge": ("0.00", "200.00")}
    assert sums(report.expenses) == {
        "Noten und Instrumente": ("0.00", "80.00"),
        "Verwaltung": ("12.00", "0.00"),
    }
    assert (report.result, report.previous_result) == (Decimal(-12), Decimal(120))
    cells = [str(cell) for row in annual_rows(report, centers=True) for cell in row]
    assert not [cell for cell in cells if cell.startswith("-0")]
    assert annual_report(books.db, report.previous).previous is None


def test_groups_keep_their_order_and_the_rest_comes_last(books: Books) -> None:
    """An own group stands where it was put, an account without a group below all."""
    db, account_id = books.db, books.group.account_id
    own = create_group(db, account_id, name="Jugend", direction=OUT)
    books.ledger("68210").ledger_group_id = own.id
    books.ledger("68200").ledger_group_id = None
    db.flush()
    for number in ("68200", "68210", "68550"):
        books.booked("1.00", books.line(number, "1.00"))

    groups = annual_report(db, books.year).expenses.groups

    # The groups of the chart come first, "Jugend" was added behind them
    assert [part.group.name if part.group else None for part in groups] == [
        "Verwaltung",
        "Jugend",
        None,
    ]
    assert [row.ledger.number for row in groups[-1].rows] == ["68200"]


def test_cost_centers_compare_both_years(books: Books) -> None:
    """One without entries this year stays while the year before has some."""
    year_before(books)
    old = books.line("68200", "30.00", cost_center_id=books.festival.id)
    books.booked("30.00", old, booked_on=EARLIER)
    mine = books.line("40000", "90.00", cost_center_id=books.band.id)
    books.booked("90.00", mine, direction=IN)
    books.booked("10.00", books.line("68200", "10.00", cost_center_id=books.band.id))
    books.booked("7.00", books.line("68550", "7.00"))
    # What only passes through is no result of a cost center
    books.booked("5.00", books.line("13700", "5.00", cost_center_id=books.band.id))

    centers = annual_report(books.db, books.year).centers

    found = {
        row.center.code if row.center else None: (row.income, row.expenses, row.previous_result)
        for row in centers
    }
    assert found == {
        books.band.code: (Decimal(90), Decimal(10), Decimal(0)),
        "FEST": (Decimal(0), Decimal(0), Decimal(-30)),
        None: (Decimal(0), Decimal(7), Decimal(0)),
    }
    assert centers[-1].center is None


def test_a_reversed_entry_leaves_nothing(books: Books) -> None:
    """Both entries are booked, together they are zero on the side of the ledger account."""
    entry = books.booked("100.00")
    reverse_entry(books.db, books.group, entry, DAY, "Falsch")

    report = annual_report(books.db, books.year)

    assert sums(report.expenses) == {"Noten und Instrumente": ("0.00", None)}
    assert report.income.groups == []
    assert sphere_report(books.db, books.year).expenses == 0


def test_a_reversal_of_another_year_is_named(books: Books) -> None:
    """It lowers the income of this year, also beside the limit; one of this year is fine."""
    year_before(books)
    old = books.booked("300.00", books.line("42051", "300.00"), direction=IN, booked_on=EARLIER)
    new = books.booked("80.00", books.line("42051", "80.00"), direction=IN)
    reverse_entry(books.db, books.group, new, DAY, "Falsch")
    assert sphere_report(books.db, books.year).reversals == 0
    reverse_entry(books.db, books.group, old, DAY, "Falsch")

    report = sphere_report(books.db, books.year)

    assert (report.reversals, report.limit.income) == (1, Decimal(-300))
    _pages, text = pdf_text(render_spheres(books.settings, books.group, report))
    assert "1 Storno nimmt eine Buchung aus einem anderen Geschäftsjahr zurück" in text


def test_an_archived_account_stays_while_it_says_something(books: Books) -> None:
    """Without a balance and a movement it is gone, an open one is always listed."""
    other = make_other_cash(books)
    other.archived = True
    books.db.flush()
    names = [row.money.name for row in annual_report(books.db, books.year).money]
    assert names == ["Barkasse", "Vereinskonto"]
    other.archived = False
    books.booked("1.00", money_account_id=other.id)
    other.archived = True
    books.db.flush()
    names = [row.money.name for row in annual_report(books.db, books.year).money]
    assert names == ["Barkasse", "Festkasse", "Vereinskonto"]


def test_a_closed_year_is_final(books: Books) -> None:
    """The word provisional goes when the year is closed."""
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()
    assert annual_report(books.db, books.year).provisional is False
    assert sphere_report(books.db, books.year).provisional is False


# ---- by tax area ---------------------------------------------------------------------------


def test_the_area_of_the_line_counts(books: Books) -> None:
    """One ledger account in two areas, purchases for years named, what passes through left out."""
    books.booked("60.00", books.line("68200", "60.00", sphere=Sphere.IDEAL))
    books.booked("25.00", books.line("68200", "25.00", sphere=Sphere.COMMERCIAL))
    books.booked("900.00", books.line("06320", "900.00"))
    books.booked("400.00", books.line("42051", "400.00"), direction=IN)
    books.booked("30.00", books.line("38400", "30.00"))
    books.booked("15.00", books.line("13700", "15.00"), direction=IN)

    report = sphere_report(books.db, books.year)

    assert [part.sphere for part in report.parts] == [*Sphere, None]
    ideal, commercial = area(report.parts, Sphere.IDEAL), area(report.parts, Sphere.COMMERCIAL)
    assert [(row.ledger.number, row.amount) for row in ideal.rows] == [
        ("06320", Decimal(900)),
        ("68200", Decimal(60)),
    ]
    assert (commercial.income, commercial.expenses, commercial.result) == (400, 25, 375)
    # Income first, whatever the numbers say
    assert [row.direction for row in commercial.rows] == [IN, OUT]
    assert area(report.parts, Sphere.PURPOSE_BUSINESS).rows == []
    assert report.without_sphere.expenses == 30
    assert (report.assets, report.transit) == (900, 15)
    assert report.result == annual_report(books.db, books.year).result == 400 - 1015


def test_without_a_gap_there_is_no_part_for_it(books: Books) -> None:
    """The four areas are always there, a fifth only for lines without one."""
    books.booked("1.00")
    report = sphere_report(books.db, books.year)
    assert [part.sphere for part in report.parts] == list(Sphere)
    assert report.without_sphere is None


# ---- limit of the taxation -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("income", "state", "percent"),
    [
        ("0.00", LimitState.OK, 0),
        ("-5.00", LimitState.OK, 0),
        ("39999.99", LimitState.OK, 79),
        ("40000.00", LimitState.WARNING, 80),
        # The law says "exceed": the limit itself is still free
        ("50000.00", LimitState.WARNING, 100),
        ("50000.01", LimitState.EXCEEDED, 100),
    ],
)
def test_the_limit_is_exceeded_only_above_it(income: str, state: LimitState, percent: int) -> None:
    """The percent never say more than the state.

    :param income: Gross income.
    :param state: What it means.
    :param percent: Whole percent.
    """
    limit = CommercialLimit(2026, 2026, Decimal(50000), Decimal(income))
    assert (limit.state, limit.percent) == (state, percent)


def test_the_limit_is_that_of_the_year(books: Books) -> None:
    """45,000 euros in 2025 and 50,000 from 2026 on, only the gross income of the area counts."""
    before = year_before(books)
    for day in (EARLIER, DAY):
        books.booked("119.00", books.line("42052", "119.00"), direction=IN, booked_on=day)
        books.booked("70.00", books.line("40000", "70.00"), direction=IN, booked_on=day)
        cost = books.line("68200", "50.00", sphere=Sphere.COMMERCIAL)
        books.booked("50.00", cost, booked_on=day)
    books.draft("40.00", books.line("42052", "40.00"), direction=IN)

    for year, amount in ((before, 45000), (books.year, 50000)):
        limit = commercial_limit(books.db, year)
        assert limit == sphere_report(books.db, year).limit
        assert (limit.limit, limit.income, limit.source_year) == (amount, 119, year.starts_on.year)


def test_a_year_over_the_turn_belongs_to_the_one_it_ends_in(
    db_session: Session, settings: Settings
) -> None:
    """September 2025 to August 2026 has the limit of 2026."""
    books = make_books(db_session, settings)
    db_session.delete(books.year)
    settings_of(db_session, books.group.account_id).fiscal_year_start_month = 9
    db_session.flush()
    year = create_fiscal_year(db_session, books.group.account_id, 2025)
    assert commercial_limit(db_session, year).limit == 50000


def test_only_a_nonprofit_club_has_the_limit(books: Books) -> None:
    """Without the status there is nothing to compare with."""
    settings_of(books.db, books.group.account_id).nonprofit = False
    books.db.flush()
    assert commercial_limit(books.db, books.year) is None
    assert sphere_report(books.db, books.year).limit is None


def test_an_unknown_year_says_whose_limit_it_uses() -> None:
    """The sentence only comes while the values of the year are missing."""
    known = CommercialLimit(2026, 2026, Decimal(50000), Decimal(1))
    assert len(limit_text(known)) == 2
    text = limit_text(CommercialLimit(2031, 2026, Decimal(50000), Decimal(1)))[-1]
    assert "2031" in text and "2026" in text


# ---- files ---------------------------------------------------------------------------------


def pdf_text(data: bytes) -> tuple[int, str]:
    """Reads a PDF.

    :param data: The file.
    :return: Number of pages and the text of all of them.
    """
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return document.page_count, "\n".join(page.get_text() for page in document)


def test_forty_accounts_fit_on_two_pages(books: Books) -> None:
    """With the year before and the cost centers; every account of the report is in it."""
    year_before(books)
    used = [
        row
        for row in ledgers.ledger_accounts(books.db, books.group.account_id)
        if row.kind.value in ("income", "expense")
    ][:40]
    assert len(used) == 40
    for index, row in enumerate(used):
        direction = IN if row.kind.value == "income" else OUT
        center = books.band if index % 2 else books.festival
        line = books.line(row.number, "10.00", cost_center_id=center.id)
        books.booked("10.00", line, direction=direction)
    report = annual_report(books.db, books.year)

    pages, text = pdf_text(render_annual(books.settings, books.group, report, centers=True))

    assert pages <= 2
    assert all(row.number in text for row in used)
    assert f"Kassenbericht {YEAR} (vorläufig)" in text and "Sommerfest" in text
    _pages, short = pdf_text(render_annual(books.settings, books.group, report))
    assert "Sommerfest" not in short


def test_the_pdf_by_area_names_the_limit(books: Books) -> None:
    """Title, areas and limit; a final report is not called provisional."""
    books.booked("50000.01", books.line("42051", "50000.01"), direction=IN)
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()
    report = sphere_report(books.db, books.year)
    pages, text = pdf_text(render_spheres(books.settings, books.group, report))
    assert pages == 1
    assert f"EÜR nach Bereichen {YEAR}\n" in text and "vorläufig" not in text
    assert "42051" in text and "überschritten" in text


def test_the_tables_hold_every_account_once(books: Books) -> None:
    """Typed amounts, so a spreadsheet can add them up; what passed through has a row of its own."""
    state = "vorläufig"
    set_opening_balance(books.db, books.year, books.bank, Decimal("10.00"))
    books.booked("8.00", books.line("40000", "8.00"), direction=IN)
    books.booked("3.00", books.line("13700", "3.00"))
    report = annual_report(books.db, books.year)
    rows = annual_rows(report)
    assert ["Einnahmen", "Mitgliedsbeiträge", "40000", "Mitgliedsbeiträge", 8, None, state] in rows
    assert ["Durchlaufend", "", "", "Durchlaufende Posten", -3, None, state] in rows
    assert rows[0][:5] == ["Anfangsbestand", "", "", "Barkasse", 0]
    assert rows[-1][:5] == ["Endbestand", "", "", "Vereinskonto", 15]
    assert sphere_rows(sphere_report(books.db, books.year)) == [
        ["Ideeller Bereich", "Einnahmen", "40000", "Mitgliedsbeiträge", 8, state],
        ["", "Durchlaufend", "", "Durchlaufende Posten", -3, state],
    ]
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()
    closed = annual_rows(annual_report(books.db, books.year))
    closed += sphere_rows(sphere_report(books.db, books.year))
    assert {row[-1] for row in closed} == {"endgültig"}


def test_another_club_counts_for_nothing(books: Books, settings: Settings) -> None:
    """Two clubs with the same chart keep their figures apart."""
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, settings, "fremd", other)
    foreign.booked("77.00", foreign.line("42051", "77.00"), direction=IN)
    report = annual_report(books.db, books.year)
    assert (report.income.groups, report.closing) == ([], 0)
    assert commercial_limit(books.db, books.year).income == 0
    groups = {part.group.id for part in annual_report(books.db, foreign.year).income.groups}
    owner = books.db.get(AccountingLedgerGroup, groups.pop())
    assert owner.account_id == foreign.group.account_id
