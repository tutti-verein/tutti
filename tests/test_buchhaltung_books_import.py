# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the import of the books of another program (#1377): plan, writing, API and pages.

The rules that matter: all or nothing, only into years without entries, every balance of the other
program is compared, numbers follow the order of the file, nothing that is there is changed. All
accounts, names and amounts are invented.
"""

# ruff: noqa: F811
import io
import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import Books
from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.test_buchhaltung_setup_pages import books  # noqa: F401
from tests.test_inventar_import_pages import form_of
from tutti.config import Settings
from tutti.models import (
    Account,
    AccountingAuditLog,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingLedgerAccount,
    AccountingOpeningBalance,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    GroupRole,
    LedgerKind,
    Membership,
    ObjectEvent,
    Role,
    RolePermission,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung.access import READ, SETUP
from tutti.modules.buchhaltung.annual_report import annual_report
from tutti.modules.buchhaltung.audit import check_books
from tutti.modules.buchhaltung.books_import.planning import (
    BooksOptions,
    BooksReport,
    _free_number,
    analyze,
)
from tutti.modules.buchhaltung.books_import.reading import pack, read_file, unpack
from tutti.modules.buchhaltung.books_import.writing import apply_books
from tutti.modules.buchhaltung.locking import close_year, lock_until
from tutti.modules.buchhaltung.setup import set_vat_status, settings_of
from tutti.modules.buchhaltung.years import list_years, set_opening_balance, start_balances
from tutti.table_import import ImportFileError

Book = dict[str, list[list[Any]]]

MONEY = [
    ["Konto", "Name", "Art"],
    ["1000", "Alte Kasse", "Kasse"],
    ["1200", "Vereinskonto", "Bank"],
]
LEDGERS = [
    ["Konto", "Name", "Art", "Bereich"],
    ["2110", "Beiträge", "Einnahme", "Ideell"],
    ["4600", "Noten alt", "Ausgabe", "Zweckbetrieb"],
    ["8000", "Getränke", "Einnahme", "Wirtschaftlicher Geschäftsbetrieb"],
]
BALANCES = [
    ["Jahr", "Konto", "Anfangsbestand", "Endbestand"],
    ["2024", "1000", 50, 80],
    ["2024", "1200", 1000, 1045],
    ["2025", "1000", 80, 80],
    ["2025", "1200", 1045, 1025],
]
HEAD = [
    "Beleg",
    "Datum",
    "Geldkonto",
    "Betrag",
    "Sachkonto",
    "Umbuchung auf",
    "Bereich",
    "Steuersatz",
    "Kostenstelle",
    "Text",
    "Zahlungspartner",
    "Bemerkung",
]
OLD = [
    HEAD,
    ["1", "2024-02-01", "1200", 100, "2110", "", "", "", "", "Beitrag", "Kim Klang", ""],
    ["2", "2024-05-10", "1200", -25, "4600", "", "", 7, "Sommerfest", "Marsch", "", "Satz"],
    ["2", "2024-05-10", "1200", 5, "4600", "", "", "", "", "Marsch", "", "Rabatt"],
    ["3", "2024-06-01", "1200", -30, "", "1000", "", "", "", "Kasse füllen", "", ""],
    ["5", "2024-07-01", "1200", -5, "4600", "", "Ideell", "", "", "Porto", "", ""],
]
NEW = [
    HEAD,
    ["1", "2025-01-15", "1200", -20, "4600", "", "", "", "", "Mappen", "", ""],
]


def book(**changes: list[list[Any]]) -> Book:
    """Builds the workbook of two years.

    :param changes: Other rows by sheet, an empty list leaves the sheet out.
    :return: Rows by sheet, the header first.
    """
    sheets = {
        "Geldkonten": MONEY,
        "Sachkonten": LEDGERS,
        "Anfangsbestände": BALANCES,
        "Buchungen 2024": OLD,
        "Buchungen 2025": NEW,
        **changes,
    }
    return {name: rows for name, rows in sheets.items() if rows}


def workbook(sheets: Book) -> bytes:
    """Writes a workbook.

    :param sheets: Rows by sheet.
    :return: The file.
    """
    file = openpyxl.Workbook()
    file.remove(file.worksheets[0])
    for name, rows in sheets.items():
        sheet = file.create_sheet(name)
        for row in rows:
            sheet.append(row)
    target = io.BytesIO()
    file.save(target)
    return target.getvalue()


@pytest.fixture
def plan(books: Books) -> Callable[..., BooksReport]:
    """Gives a function that analyses a workbook with the old cash box as a new one.

    :param books: The books with chart, two money accounts and the year 2026.
    :return: The function; it takes the workbook and values of ``BooksOptions``.
    """

    def run(sheets: Book | None = None, **options: Any) -> BooksReport:
        """Analyses a workbook.

        :param sheets: Rows by sheet, the usual ones when left out.
        :param options: Values of ``BooksOptions``.
        :return: The report.
        """
        targets = {("money", "1000"): "new", **options.pop("targets", {})}
        return analyze(
            books.db,
            books.group.account_id,
            read_file("alt.xlsx", workbook(sheets or book())),
            BooksOptions(program="Altprogramm", targets=targets, **options),
        )

    return run


def write(books: Books, report: BooksReport) -> list[AccountingEntry]:
    """Writes a report and reads the entries back.

    :param books: The books.
    :param report: The report.
    :return: All booked entries in the order of their numbers.
    """
    user = make_user(books.db, "Ina Import")
    apply_books(books.db, books.settings, books.group, report, user)
    books.db.commit()
    books.db.expire_all()
    return list(
        books.db.scalars(
            select(AccountingEntry)
            .join(AccountingFiscalYear)
            .order_by(AccountingFiscalYear.starts_on, AccountingEntry.number)
        )
    )


def reasons(report: BooksReport) -> str:
    """Joins what stops an import.

    :param report: The report.
    :return: Places and reasons.
    """
    return " | ".join(": ".join(row) for row in report.problems)


def test_years_come_in_with_numbers_lines_and_balances(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """Two years before the first one are created, entries are complete and add up."""
    report = plan()
    assert (reasons(report), report.differences, report.ready) == ("", [], True)
    assert [(y.label, y.new, y.entries) for y in report.years] == [
        ("2024", True, 4),
        ("2025", True, 1),
    ]
    entries = write(books, report)

    assert [e.display_number for e in entries] == [
        "2024-0001",
        "2024-0002",
        "2024-0003",
        "2024-0004",
        "2025-0001",
    ]
    fee, score, transfer, postage, _folders = entries
    assert (fee.direction, fee.amount, fee.counterparty) == (
        EntryDirection.IN,
        Decimal("100.00"),
        "Kim Klang",
    )
    assert fee.money_account_id == books.bank.id
    assert fee.no_document_reason == "Übernommen aus Altprogramm, Beleg 1"
    assert (score.amount, score.direction) == (Decimal("20.00"), EntryDirection.OUT)
    assert [(line.amount, line.text) for line in score.lines] == [
        (Decimal("25.00"), "Satz"),
        (Decimal("-5.00"), "Rabatt"),
    ]
    assert score.lines[0].cost_center_id == books.festival.id
    assert (transfer.direction, transfer.amount, transfer.lines) == (
        EntryDirection.TRANSFER,
        Decimal("30.00"),
        [],
    )
    assert transfer.transfer_money_account.name == "Alte Kasse"
    assert (postage.document_number, postage.lines[0].sphere) == ("5", Sphere.IDEAL)
    assert all(e.status == EntryStatus.BOOKED and e.booked_at for e in entries)

    old, new, current = reversed(list_years(books.db, books.group.account_id))
    cash = transfer.transfer_money_account_id
    held = {key: amount for key, (amount, _entered) in start_balances(books.db, new).items()}
    assert (held[books.bank.id], held[cash]) == (Decimal("1045.00"), Decimal("80.00"))
    assert start_balances(books.db, current)[books.bank.id][0] == Decimal("1025.00")
    # A money account only Tutti has starts the first year with nothing
    assert start_balances(books.db, old)[books.cash.id] == (Decimal("0.00"), True)
    assert (old.last_number, new.last_number, current.last_number) == (4, 1, 0)


def test_new_accounts_get_numbers_and_are_archived(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """Old numbers are filled up, a taken one moves on; an unused account stays out."""
    taken = books.db.scalar(
        select(AccountingLedgerAccount).where(AccountingLedgerAccount.number == "46000")
    )
    if taken is None:
        books.ledger("68200").number = "46000"
        books.db.flush()
    write(books, plan())
    made = {
        row.name: row
        for row in books.db.scalars(
            select(AccountingLedgerAccount).where(AccountingLedgerAccount.from_chart.is_(False))
        )
    }
    assert set(made) == {"Alte Kasse", "Beiträge", "Noten alt"}
    assert (made["Beiträge"].number, made["Noten alt"].number) == ("21100", "46001")
    assert (made["Beiträge"].archived, made["Alte Kasse"].archived) == (True, False)
    assert made["Alte Kasse"].kind == LedgerKind.MONEY
    assert made["Beiträge"].default_tax_key == TaxKey.NOT_TAXABLE


def test_accounts_go_where_the_user_says(books: Books, plan: Callable[..., BooksReport]) -> None:
    """Chosen accounts are used as they are, a cost center can stay out, archiving can be off."""
    ledger = books.ledger("68200")
    report = plan(
        targets={("ledger", "4600"): str(ledger.id), ("center", "sommerfest"): "skip"},
        archive=False,
    )
    entries = write(books, report)
    assert {line.ledger_account_id for line in entries[1].lines} == {ledger.id}
    assert entries[1].lines[0].cost_center_id is None
    # The sphere of the file counts, not the usual one of the account
    assert entries[1].lines[0].sphere == Sphere.PURPOSE_BUSINESS
    archived = select(func.count()).where(
        AccountingLedgerAccount.archived, AccountingLedgerAccount.name == "Beiträge"
    )
    assert books.db.scalar(archived) == 0


def test_targets_that_do_not_fit_are_ignored(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """An account of another kind and one of nobody fall back to the usual target."""
    income = next(
        row
        for row in books.db.scalars(select(AccountingLedgerAccount))
        if row.kind == LedgerKind.INCOME
    )
    report = plan(
        targets={
            ("ledger", "4600"): str(income.id),
            ("ledger", "2110"): str(books.group.id),
            ("money", "1200"): "skip",
        }
    )
    assert [c.target for c in report.of_kind("ledger")] == ["new", "new"]
    assert report.of_kind("money")[1].target == str(books.bank.id)


@pytest.mark.parametrize("empty", [("ledger", "4600"), ("center", "sommerfest")])
def test_an_empty_target_is_the_usual_one(
    books: Books, plan: Callable[..., BooksReport], empty: tuple[str, str]
) -> None:
    """Only a money account may stay open; the rest would end in an error while writing."""
    report = plan(targets={empty: ""})
    [choice] = [row for row in report.choices if (row.kind, row.source) == empty]
    assert choice.target
    assert write(books, report)


def test_new_books_get_every_money_account(books: Books, plan: Callable[..., BooksReport]) -> None:
    """A club without money accounts has nothing to choose, each one is created."""
    for account in (books.bank, books.cash):
        books.db.delete(account)
    books.db.flush()
    report = analyze(
        books.db, books.group.account_id, read_file("alt.xlsx", workbook(book())), BooksOptions()
    )
    assert [choice.target for choice in report.of_kind("money")] == ["new", "new"]
    assert report.ready, reasons(report)


def test_the_second_part_goes_to_the_archived_accounts(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """Whoever splits the file by years does not get every account twice."""
    write(books, plan(book(Anfangsbestände=[], **{"Buchungen 2024": []})))
    earlier = plan(book(Anfangsbestände=[], **{"Buchungen 2025": []}), targets={})
    [notes] = [row for row in earlier.of_kind("ledger") if row.source == "4600"]
    account = books.db.get(AccountingLedgerAccount, uuid.UUID(notes.target))
    assert (account.name, account.archived) == ("Noten alt", True)
    assert "46000 Noten alt (archiviert)" in dict(notes.options).values()


def test_a_chart_without_a_free_number_stops_the_import() -> None:
    """The search ends when every number is taken."""
    taken = {str(number) for number in range(10)}
    assert _free_number("4600", 1, taken) == ""
    assert _free_number("4600", 1, taken - {"3"}) == "3"


def test_money_accounts_are_chosen_one_to_one(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """An unknown one has to be chosen, and two never share one."""
    open_choice = plan(targets={("money", "1000"): ""})
    assert "Bitte wähle, für welches Geldkonto das steht." in reasons(open_choice)
    twice = plan(targets={("money", n): str(books.bank.id) for n in ("1000", "1200")})
    assert "ist schon für ein anderes Konto gewählt" in reasons(twice)
    assert not open_choice.ready
    assert not twice.ready


def test_history_audit_log_and_sync_know_the_entries(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """Bulk rows leave the same traces as entries made one by one."""
    before = books.db.scalar(
        select(Account.accounting_change_seq).where(Account.id == books.group.account_id)
    )
    entries = write(books, plan())
    seqs = [entry.change_seq for entry in entries]
    assert len(set(seqs)) == 5
    assert min(seqs) > before
    assert max(seqs) <= books.db.scalar(
        select(Account.accounting_change_seq).where(Account.id == books.group.account_id)
    )
    events = books.db.scalars(
        select(ObjectEvent.event).where(ObjectEvent.object_id.in_([e.id for e in entries]))
    ).all()
    assert events == ["taken_over"] * 5
    log = books.db.scalars(
        select(AccountingAuditLog.action).order_by(AccountingAuditLog.seq.desc()).limit(6)
    ).all()
    assert log == ["books_imported"] + ["booked"] * 5
    assert check_books(books.db, books.group.account_id) is None


def test_the_report_of_an_imported_year_adds_up(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """The annual report shows what the other program said, a year can be closed as usual."""
    write(books, plan())
    old = list_years(books.db, books.group.account_id)[-1]
    report = annual_report(books.db, old)
    assert {row.closing for row in report.money} == {Decimal("1045.00"), Decimal("80.00"), 0}
    lock_until(books.db, books.settings, books.group, old.ends_on)
    assert close_year(books.db, books.group, old.id).status == FiscalYearStatus.CLOSED
    assert (report.income.amount, report.expenses.amount) == (Decimal("100.00"), Decimal("25.00"))


def test_the_same_file_twice_changes_nothing(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """The years are booked then, so the second run is refused."""
    write(books, plan())
    again = plan()
    assert "Darin ist schon gebucht" in reasons(again)
    with pytest.raises(ValueError, match="open points"):
        write(books, again)


def test_wrong_balances_need_a_yes(books: Books, plan: Callable[..., BooksReport]) -> None:
    """What does not fit is named once, then the balance of the other program goes on."""
    balances = [*BALANCES[:2], ["2024", "1200", 1000, 1055], ["2025", "1200", 1055, 1035]]
    report = plan(book(Anfangsbestände=balances))
    assert [(d.year, d.what, d.expected, d.computed) for d in report.differences] == [
        ("2024", "closing", Decimal("1055.00"), Decimal("1045.00"))
    ]
    assert not report.ready
    accepted = plan(book(Anfangsbestände=balances), accept_differences=True)
    assert accepted.ready
    write(books, accepted)
    new = list_years(books.db, books.group.account_id)[1]
    assert start_balances(books.db, new)[books.bank.id] == (Decimal("1055.00"), True)


def test_an_opening_that_does_not_follow_is_named(plan: Callable[..., BooksReport]) -> None:
    """The next year has to begin with what the one before ended with."""
    balances = [*BALANCES[:4], ["2025", "1200", 900, ""]]
    [found] = plan(book(Anfangsbestände=balances)).differences
    assert (found.year, found.what, found.expected, found.computed) == (
        "2025",
        "opening",
        Decimal("900.00"),
        Decimal("1045.00"),
    )


def test_an_entered_balance_stays(books: Books, plan: Callable[..., BooksReport]) -> None:
    """The balance of the year after the imported ones is only mentioned."""
    set_opening_balance(books.db, books.year, books.bank, Decimal("999.00"))
    report = plan()
    assert "beginnt das Jahr 2026 in Tutti mit 999,00 €" in " ".join(report.notices)
    write(books, report)
    amount = books.db.scalar(
        select(AccountingOpeningBalance.amount).where(
            AccountingOpeningBalance.fiscal_year_id == books.year.id,
            AccountingOpeningBalance.money_account_id == books.bank.id,
        )
    )
    assert amount == Decimal("999.00")


def test_gaps_between_the_years_are_filled(books: Books, plan: Callable[..., BooksReport]) -> None:
    """Years without entries only carry the balance on, and the report says so."""
    rows = [[*row] for row in OLD]
    for row in rows[1:]:
        row[1] = row[1].replace("2024", "2022")
    report = plan(book(Anfangsbestände=[], **{"Buchungen 2024": rows, "Buchungen 2025": []}))
    assert "2023, 2024, 2025" in " ".join(report.notices)
    write(books, report)
    years = list_years(books.db, books.group.account_id)
    assert [year.name for year in years] == ["2026", "2025", "2024", "2023", "2022"]
    assert start_balances(books.db, books.year)[books.bank.id][0] == Decimal("45.00")


def test_an_empty_year_in_tutti_takes_entries(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """The year that is there is used; one with an entry is not."""
    rows = [HEAD, ["9", "2026-03-01", "1200", 10, "2110", "", "", "", "", "Beitrag", "", ""]]
    sheets = book(Anfangsbestände=[], **{"Buchungen 2024": rows, "Buchungen 2025": []})
    report = plan(sheets)
    assert [(year.label, year.new) for year in report.years] == [("2026", False)]
    [entry] = write(books, report)
    assert entry.fiscal_year_id == books.year.id


def test_nothing_comes_into_a_closed_year(books: Books, plan: Callable[..., BooksReport]) -> None:
    """A closed year stays as it is, even an empty one."""
    rows = [HEAD, ["9", "2026-03-01", "1200", 10, "2110", "", "", "", "", "Beitrag", "", ""]]
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()
    report = plan(book(Anfangsbestände=[], **{"Buchungen 2024": rows, "Buchungen 2025": []}))
    assert "Es ist abgeschlossen." in reasons(report)
    assert not report.ready


def test_a_balance_without_a_fiscal_year_is_named(
    books: Books, plan: Callable[..., BooksReport]
) -> None:
    """After a change of the first month a calendar year may have no beginning of a year."""
    books.year.starts_on, books.year.ends_on = date(2025, 7, 1), date(2027, 6, 30)
    settings_of(books.db, books.group.account_id).fiscal_year_start_month = 7
    books.db.flush()
    rows = [HEAD, ["9", "2026-08-01", "1200", 10, "2110", "", "", "", "", "Beitrag", "", ""]]
    balances = [BALANCES[0], [2026, "1200", 0, 10]]
    report = plan(book(Anfangsbestände=balances, **{"Buchungen 2024": rows, "Buchungen 2025": []}))
    assert "Anfangsbestände 2026: In diesem Jahr beginnt kein Geschäftsjahr." in reasons(report)


def test_locked_years_stay_locked(books: Books, plan: Callable[..., BooksReport]) -> None:
    """Nothing comes before or into what is locked."""
    set_opening_balance(books.db, books.year, books.bank, Decimal("0"))
    set_opening_balance(books.db, books.year, books.cash, Decimal("0"))
    books.booked()
    lock_until(books.db, books.settings, books.group, date(2026, 5, 31))
    assert "ist alles festgeschrieben" in reasons(plan())


def test_vat_follows_the_status_of_the_day(books: Books, plan: Callable[..., BooksReport]) -> None:
    """A small business gets gross amounts and a word about it, otherwise the rate of the file."""
    small = plan()
    line = small.entries[1].lines[0]
    assert (line.tax_key, line.tax_rate, line.tax_amount) == (TaxKey.NO_INPUT_TAX, 0, 0)
    assert "Umsatzsteuerstatus" in " ".join(small.notices)

    set_vat_status(books.db, books.group.account_id, VatStatus.STANDARD, date(2024, 1, 1))
    rows = [*OLD, ["6", "2024-08-01", "1200", 116, "8000", "", "", 16, "", "Fest", "", ""]]
    rows.append(["7", "2024-08-02", "1200", 10, "8000", "", "", "", "", "Fest", "", ""])
    taxed = plan(book(Anfangsbestände=[], **{"Buchungen 2024": rows}))
    assert not any("Umsatzsteuerstatus" in notice for notice in taxed.notices)
    score = taxed.entries[1].lines[0]
    assert (score.tax_key, score.net_amount, score.tax_amount) == (
        TaxKey.INPUT_REDUCED,
        Decimal("23.36"),
        Decimal("1.64"),
    )
    drinks, plain = (entry.lines[0] for entry in taxed.entries[4:6])
    assert (drinks.tax_key, drinks.tax_rate, drinks.net_amount) == (
        TaxKey.OUTPUT_STANDARD,
        Decimal("16.00"),
        Decimal("100.00"),
    )
    # The file says there was none, whatever is usual for the account
    assert (plain.tax_key, plain.tax_amount) == (TaxKey.EXEMPT, 0)


def test_rows_that_cancel_each_other_out_become_entries(
    plan: Callable[..., BooksReport],
) -> None:
    """Tutti has no entry over 0 euros; a row without an amount is left out with a notice."""
    rows = [
        HEAD,
        ["1", "2025-02-01", "1200", 40, "2110", "", "", "", "", "Tausch", "", ""],
        ["1", "2025-02-01", "1200", -40, "4600", "", "", "", "", "Tausch", "", ""],
        ["2", "2025-02-01", "1200", 0, "4600", "", "", "", "", "Leer", "", ""],
    ]
    report = plan(book(Anfangsbestände=[], **{"Buchungen 2024": [], "Buchungen 2025": rows}))
    assert [(e.direction, e.amount) for e in report.entries] == [
        (EntryDirection.IN, Decimal("40.00")),
        (EntryDirection.OUT, Decimal("40.00")),
    ]
    assert "Zeilen ohne Betrag bleiben weg: 1" in report.notices


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (["1", "gestern", "1200", 5, "2110"], "ist kein Datum"),
        (["1", "2025-01-01", "1200", "fünf", "2110"], "ist kein Betrag"),
        (["1", "2025-01-01", "1200", 5.005, "2110"], "ist kein Betrag"),
        (["1", "2025-01-01", "1300", 5, "2110"], "Das Konto 1300 fehlt"),
        (["1", "2025-01-01", "1200", 5, "9999"], "Das Konto 9999 fehlt"),
        (["1", "2025-01-01", "1200", 5, ""], "Nötig ist ein Sachkonto"),
        (["1", "2025-01-01", "1200", 5, "", "1200"], "zwei verschiedene Geldkonten"),
        (["1", "2025-01-01", "1200", 5, "2110", "", "Mond"], "ist nicht bekannt"),
        (["1", "2025-01-01", "1200", 5, "2110", "", "", "0.19"], "Schreibe 19"),
        (["1", "1925-01-01", "1200", 5, "2110"], "Bitte prüfe das erste und letzte"),
    ],
)
def test_one_bad_row_stops_everything(
    plan: Callable[..., BooksReport], row: list[Any], reason: str
) -> None:
    """Half a year of entries would be wrong books."""
    report = plan(book(Anfangsbestände=[], **{"Buchungen 2025": [HEAD, row]}))
    assert reason in reasons(report)
    assert not report.ready


def test_money_paid_back_lowers_its_side(plan: Callable[..., BooksReport]) -> None:
    """The review adds up like the annual report, so that both can be compared."""
    row = ["", "2024-03-01", "1200", 5, "4600", "", "", "", "", "Rückgabe", "", ""]
    sheets = book()
    name = next(name for name in sheets if name.startswith("Buchungen"))
    sheets[name] = [*sheets[name], row[: len(sheets[name][0])]]
    year = plan(sheets).years[0]
    assert (year.income, year.expenses) == (Decimal("100.00"), Decimal("20.00"))


def test_income_without_a_sphere_is_named_once(plan: Callable[..., BooksReport]) -> None:
    """The report counts the rows instead of listing each."""
    ledgers = [[*row[:3], ""] if row[0] == "4600" else row for row in LEDGERS]
    report = plan(book(Sachkonten=ledgers))
    assert reasons(report).count("fehlt der Bereich") == 1
    assert "4600 Noten alt: Für 3 Zeilen fehlt der Bereich" in reasons(report)


def test_the_hidden_field_brings_the_workbook_back() -> None:
    """The review page carries the file, a broken or endless field is refused."""
    sheets = read_file("alt.xlsx", workbook(book()))
    assert unpack(pack(sheets)) == sheets
    for text in ("", "abc", pack(sheets)[:-20], "ä"):
        with pytest.raises(ImportFileError):
            unpack(text)


def test_books_of_twenty_years_fit(books: Books, plan: Callable[..., BooksReport]) -> None:
    """Thousands of entries come in at once and fit into the hidden field."""
    rows = {
        f"Buchungen {year}": [HEAD]
        + [
            [
                str(number),
                f"{year}-{number % 12 + 1:02d}-{number % 28 + 1:02d}",
                "1200",
                number,
                "2110",
                "",
                "",
                "",
                "",
                f"Beitrag {number} für das Jahr {year}",
                f"Mitglied {number * 7919 % 9973}",
                "",
            ]
            for number in range(1, 251)
        ]
        for year in range(2006, 2026)
    }
    report = plan(
        {"Geldkonten": MONEY, "Sachkonten": LEDGERS, **rows},
    )
    assert len(pack(report.sheets)) < 1_000_000
    assert len(write(books, report)) == 5000


# ---- API and pages -----------------------------------------------------------------------------

PAGE = "/g/beispiel/accounting/setup/import"


def test_the_pages_lead_to_the_entries(client: TestClient, books: Books) -> None:
    """Upload, choose the open money account, import; the years page follows."""
    assert "Buchungen importieren" in client.get(PAGE).text
    shown = client.post(
        PAGE,
        files={"file": ("alt.xlsx", workbook(book()))},
        data={"program": "Altprogramm"},
    )
    assert shown.status_code == 200
    assert "Das ist noch offen" in shown.text
    form = form_of(shown.text, "/check")
    form["target_money-0"] = "new"
    early = client.post(f"{PAGE}/confirm", data=form)
    assert early.status_code == 400
    checked = client.post(f"{PAGE}/check", data=form)
    assert "5 Buchungen übernehmen" in checked.text
    done = client.post(
        f"{PAGE}/confirm", data=form_of(checked.text, "/check"), follow_redirects=False
    )
    assert (done.status_code, done.headers["location"]) == (
        303,
        "/g/beispiel/accounting/setup/fiscal-years",
    )
    entry = books.db.scalar(select(AccountingEntry).where(AccountingEntry.document_number == "2"))
    assert entry.no_document_reason == "Übernommen aus Altprogramm, Beleg 2"
    history = client.get(
        f"/g/beispiel/accounting/entries/{entry.id}/history", headers={"HX-Request": "true"}
    )
    assert "Aus einem anderen Programm übernommen" in history.text
    assert "Belegnummer 2024-0002" in history.text


def test_a_wrong_file_shows_the_form_again(client: TestClient, books: Books) -> None:
    """The message stands at the field, the name of the program stays."""
    for name, content in (("alt.csv", b"a;b"), ("alt.xlsx", workbook({"Mond": [["A"], ["1"]]}))):
        answer = client.post(PAGE, files={"file": (name, content)}, data={"program": "Altprogramm"})
        assert answer.status_code == 400
        assert 'value="Altprogramm"' in answer.text
        assert "is-invalid" in answer.text
    assert client.post(f"{PAGE}/check", data={"sheets": "kaputt"}).status_code == 400


@pytest.mark.parametrize("extra", [("kassenpruefer",), ()])
def test_the_import_needs_both_rights(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    books: Books,
    extra: tuple[str, ...],
) -> None:
    """Neither an auditor nor who only sets up the books sees the page or its entry in the menu."""
    user = make_user(db_session, "Pia Prüfer")
    add_member(db_session, books.group, user, Role.MEMBER, extra_roles=extra)
    if not extra:
        role = GroupRole(group_id=books.group.id, name="Einrichtung")
        role.permissions = [RolePermission(permission=key) for key in (READ, SETUP)]
        db_session.add(role)
        membership = db_session.scalar(select(Membership).where(Membership.user_id == user.id))
        membership.roles.append(role)
        db_session.commit()
    log_in(client, user, settings)
    assert client.get(PAGE).status_code == 403
    assert PAGE not in client.get("/g/beispiel/accounting/setup").text
