# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for budget and account groups (#701): planning, comparing, starting with the year before.

The services themselves; the JSON routes are tested in ``test_buchhaltung_budget_api.py``, the pages
in ``test_buchhaltung_budget_pages.py``. Names and amounts are invented.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import DAY, YEAR, Books, make_books
from tests.factories import make_group, make_project, make_user
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingBudgetLine,
    AccountingEntry,
    AccountingEntryLine,
    AccountingFiscalYear,
    AccountingLedgerGroup,
    AccountingProposal,
    AccountingProposalLine,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    LedgerKind,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import budget, journal, ledger_groups, ledgers
from tutti.modules.buchhaltung.budget import BudgetSource, TakenOver
from tutti.modules.buchhaltung.budget_export import export_rows
from tutti.modules.buchhaltung.budget_figures import BudgetState, Figure
from tutti.modules.buchhaltung.budget_report import (
    BudgetReport,
    CenterBudget,
    budget_report,
    project_budget,
)
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.cost_centers import project_center, track_project
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.reversal import reverse_entry
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.buchhaltung.stats import overview_figures
from tutti.modules.buchhaltung.table_export import accounting_tables
from tutti.modules.buchhaltung.years import create_fiscal_year

IN, OUT = EntryDirection.IN, EntryDirection.OUT


@pytest.fixture
def books(db_session: Session, settings: Settings) -> Books:
    """Creates books with the shipped chart and its groups.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :return: The books.
    """
    return make_books(db_session, settings)


def group_of(books: Books, name: str) -> AccountingLedgerGroup:
    """Finds a group of the shipped chart.

    :param books: The books.
    :param name: Its name.
    :return: The group.
    """
    return books.db.scalars(
        select(AccountingLedgerGroup).where(
            AccountingLedgerGroup.account_id == books.group.account_id,
            AccountingLedgerGroup.name == name,
        )
    ).one()


def planned(books: Books, target: str, amount: str, **values: object) -> AccountingBudgetLine:
    """Plans an amount in the year of the books.

    :param books: The books.
    :param target: Number of a ledger account or name of a group.
    :param amount: The amount.
    :param values: Further values of ``create_line``, ``year`` for another year.
    :return: The plan.
    """
    year = values.pop("year", books.year)
    assert isinstance(year, AccountingFiscalYear)
    if target.isdigit():
        values["ledger_account_id"] = books.ledger(target).id
    else:
        values["ledger_group_id"] = group_of(books, target).id
    return budget.create_line(
        books.db,
        books.group.account_id,
        year.id,
        amount=Decimal(amount),
        **values,  # type: ignore[arg-type]
    )


def part(report: BudgetReport, code: str | None) -> CenterBudget:
    """Finds a cost center in a report.

    :param report: The report.
    :param code: Its code, ``None`` for entries without one.
    :return: The part.
    """
    return next(row for row in report.centers if (row.center.code if row.center else None) == code)


def names(found: CenterBudget) -> list[tuple[str, Decimal | None, Decimal]]:
    """Lists the rows of a cost center.

    :param found: The part of the report.
    :return: Number or name of the group, plan and actual of each.
    """
    return [
        (
            row.ledger.number if row.ledger else row.group.name if row.group else "",
            row.figure.planned,
            row.figure.actual,
        )
        for row in found.rows
    ]


# ---- groups --------------------------------------------------------------------------------


def test_the_chart_brings_groups_for_all_that_can_be_planned(books: Books) -> None:
    """Every income and expense account of the chart has one, numbered from 1 on each side."""
    rows = ledger_groups.list_groups(books.db, books.group.account_id)
    for side in (IN, OUT):
        mine = [row for row in rows if row.group.direction == side]
        assert [row.group.position for row in mine] == list(range(1, len(mine) + 1))
        assert all(row.ledgers and not row.budget_lines for row in mine)
    assert [row.group.direction for row in rows] == sorted(row.group.direction for row in rows)
    assert not [
        row.number
        for row in ledgers.ledger_accounts(books.db, books.group.account_id)
        if row.kind in {LedgerKind.INCOME, LedgerKind.EXPENSE} and row.ledger_group_id is None
    ]


def test_a_chart_loaded_again_keeps_the_own_groups(books: Books) -> None:
    """A club that made its own order gets no group back it has deleted."""
    account_id = books.group.account_id
    ledger_groups.delete_group(books.db, account_id, group_of(books, "Spenden").id)
    before = len(ledger_groups.list_groups(books.db, account_id))
    ledgers.load_chart(books.db, account_id, SKR42)
    assert len(ledger_groups.list_groups(books.db, account_id)) == before
    assert books.ledger("40500").ledger_group_id is None


def test_a_group_moves_and_the_others_make_room(books: Books) -> None:
    """Positions stay without a gap, a place beyond the last one means the last."""
    account_id = books.group.account_id
    group = ledger_groups.create_group(books.db, account_id, name=" Jugend ", direction=OUT)
    count = group.position

    def order() -> list[str]:
        """Lists the groups for expenses in their order."""
        rows = ledger_groups.list_groups(books.db, account_id)
        mine = [row.group for row in rows if row.group.direction == OUT]
        assert [row.position for row in mine] == list(range(1, count + 1))
        return [row.name for row in mine]

    assert order()[-1] == "Jugend"
    ledger_groups.update_group(books.db, account_id, group.id, {"position": 2})
    assert order()[1] == "Jugend"
    ledger_groups.update_group(
        books.db, account_id, group.id, {"position": 90, "name": "Nachwuchs"}
    )
    assert order()[-1] == "Nachwuchs"


def test_names_of_groups_are_unique_on_their_side(books: Books) -> None:
    """The same name may stand for income and for expenses, never twice on one side."""
    account_id = books.group.account_id
    ledger_groups.create_group(books.db, account_id, name="Spenden", direction=OUT)
    with pytest.raises(AccountingError, match="gibt es schon"):
        ledger_groups.create_group(books.db, account_id, name="SPENDEN", direction=IN)
    with pytest.raises(AccountingError, match="Einnahmen oder für Ausgaben"):
        ledger_groups.create_group(
            books.db, account_id, name="Neu", direction=EntryDirection.TRANSFER
        )
    with pytest.raises(AccountingError):
        ledger_groups.create_group(books.db, account_id, name="  ", direction=IN)


def test_a_group_with_a_plan_stays_and_one_without_leaves_its_accounts(books: Books) -> None:
    """Deleting never touches a plan or an entry."""
    account_id = books.group.account_id
    group = group_of(books, "Spenden")
    line = planned(books, "Spenden", "500.00")
    with pytest.raises(AccountingError, match="Planwerte im Budget"):
        ledger_groups.delete_group(books.db, account_id, group.id)
    budget.delete_line(books.db, account_id, line.id)
    ledger = books.ledger("40500")
    seen = ledger.change_seq
    ledger_groups.delete_group(books.db, account_id, group.id)
    books.db.refresh(ledger)
    assert ledger.ledger_group_id is None
    assert ledger.change_seq > seen


def test_an_account_only_fits_a_group_of_its_side(books: Books) -> None:
    """A group for income takes no expense account and no money account."""
    account_id = books.group.account_id
    donations = group_of(books, "Spenden").id
    for number in ("68200", "18000"):
        with pytest.raises(AccountingError, match="passt nicht"):
            ledgers.update_ledger(
                books.db, account_id, books.ledger(number).id, {"ledger_group_id": donations}
            )


# ---- planning ------------------------------------------------------------------------------


def test_a_plan_is_checked(books: Books) -> None:
    """An account or a group, above zero, once per cost center, nothing that cannot be planned."""
    account_id, year_id = books.group.account_id, books.year.id
    planned(books, "68200", "300.00", cost_center_id=books.band.id)
    planned(books, "68200", "50.00")
    planned(books, "Noten und Instrumente", "900.00", cost_center_id=books.band.id)
    for target, center in (("68200", books.band.id), ("68200", None)):
        with pytest.raises(AccountingError, match="schon einen Planwert") as found:
            planned(books, target, "1.00", cost_center_id=center)
        assert found.value.status == 409
    for amount in ("0", "-5", "NaN", "1.001"):
        with pytest.raises(AccountingError):
            planned(books, "40000", amount)
    for number in ("18000", "13700"):
        with pytest.raises(AccountingError, match="nicht planen"):
            planned(books, number, "10.00")
    both = {
        "ledger_account_id": books.ledger("40000").id,
        "ledger_group_id": group_of(books, "Spenden").id,
    }
    for values in ({}, both):
        with pytest.raises(AccountingError, match="Sachkonto oder eine Kontengruppe"):
            budget.create_line(books.db, account_id, year_id, amount=Decimal(1), **values)
    with pytest.raises(AccountingError, match="Notiz"):
        planned(books, "40000", "10.00", note="x" * 201)


def test_a_plan_changes_its_target(books: Books) -> None:
    """From an account to its group; onto a plan that exists it is refused."""
    account_id = books.group.account_id
    line = planned(books, "68200", "300.00")
    other = planned(books, "Spenden", "300.00")
    target = {"ledger_account_id": None, "ledger_group_id": group_of(books, "Verwaltung").id}
    budget.update_line(books.db, account_id, line.id, target | {"amount": Decimal("310.5")})
    assert (line.ledger_account_id, line.amount) == (None, Decimal("310.50"))
    with pytest.raises(AccountingError, match="schon einen Planwert"):
        budget.update_line(
            books.db, account_id, line.id, {"ledger_group_id": other.ledger_group_id}
        )


def test_a_plan_keeps_an_archived_account(books: Books) -> None:
    """The amount still changes, a new plan for the account is refused."""
    account_id = books.group.account_id
    line = planned(books, "68200", "300.00")
    ledgers.update_ledger(books.db, account_id, books.ledger("68200").id, {"archived": True})
    budget.update_line(books.db, account_id, line.id, {"amount": Decimal(20)})
    with pytest.raises(AccountingError, match="nicht planen"):
        planned(books, "68200", "1.00", cost_center_id=books.band.id)


def test_a_closed_year_keeps_its_budget(books: Books) -> None:
    """No plan is added, changed, deleted or taken over."""
    account_id = books.group.account_id
    line = planned(books, "68200", "300.00")
    books.year.status = FiscalYearStatus.CLOSED
    books.db.flush()
    for refused in (
        lambda: planned(books, "40000", "10.00"),
        lambda: budget.update_line(books.db, account_id, line.id, {"amount": Decimal(1)}),
        lambda: budget.delete_line(books.db, account_id, line.id),
        lambda: budget.take_over(books.db, account_id, books.year.id, BudgetSource.PLAN),
    ):
        with pytest.raises(AccountingError, match="abgeschlossen") as found:
            refused()
        assert found.value.status == 409
    assert not budget.read_budget(books.db, books.year).editable


# ---- plan and actual -----------------------------------------------------------------------


def test_every_line_counts_once(books: Books) -> None:
    """The plan of the account wins over that of its group, all else is listed as not planned."""
    band = books.band.id
    planned(books, "68200", "300.00", cost_center_id=band, note="Neue Mappe")
    planned(books, "Noten und Instrumente", "900.00", cost_center_id=band)
    planned(books, "40000", "2000.00")
    group = group_of(books, "Noten und Instrumente").id
    other = next(
        row.number
        for row in ledgers.ledger_accounts(books.db, books.group.account_id)
        if row.ledger_group_id == group and row.number != "68200"
    )
    books.booked("100.00", books.line("68200", "100.00", cost_center_id=band))
    books.booked("40.00", books.line(other, "40.00", cost_center_id=band))
    # Money back for a purchase lowers the expense
    books.booked("10.00", books.line("68200", "10.00", cost_center_id=band), direction=IN)
    # The same account in another cost center has no plan there
    books.booked("7.00", books.line("68200", "7.00", cost_center_id=books.festival.id))
    books.booked("1500.00", books.line("40000", "1500.00"), direction=IN)
    books.booked("30.00", books.line("13700", "30.00"), direction=IN)
    books.draft("999.00", books.line("68200", "999.00", cost_center_id=band))

    report = budget_report(books.db, books.year)

    mine = part(report, books.band.code)
    assert names(mine) == [
        ("Noten und Instrumente", Decimal(900), Decimal(40)),
        ("68200", Decimal(300), Decimal(90)),
    ]
    assert mine.expenses == Figure(OUT, Decimal(1200), Decimal(130))
    assert mine.income == Figure(IN, None, Decimal(0))
    assert names(part(report, "FEST")) == [("68200", None, Decimal(7))]
    rest = part(report, None)
    assert names(rest) == [("40000", Decimal(2000), Decimal(1500))]
    assert rest.transit == report.transit == Decimal(30)
    assert report.income == Figure(IN, Decimal(2000), Decimal(1500))
    assert report.expenses == Figure(OUT, Decimal(1200), Decimal(137))
    assert [row.center is None for row in report.centers] == [False, False, True]


def test_the_actual_is_the_sum_of_the_entries_per_cost_center(books: Books) -> None:
    """Whatever is planned, income minus expenses plus what passes through is the money moved."""
    planned(books, "Noten und Instrumente", "900.00", cost_center_id=books.band.id)
    for number, direction, amount, center in (
        ("68200", OUT, "12.34", books.band.id),
        ("40000", IN, "99.99", books.band.id),
        ("68200", OUT, "45.00", books.festival.id),
        ("40500", IN, "17.01", None),
        ("13700", OUT, "3.00", books.festival.id),
        ("68200", IN, "2.00", books.festival.id),
    ):
        line = books.line(number, amount, cost_center_id=center)
        books.booked(amount, line, direction=direction)
    signed = func.sum(AccountingEntryLine.amount).filter(AccountingEntry.direction == IN)
    paid = func.sum(AccountingEntryLine.amount).filter(AccountingEntry.direction == OUT)
    sums = {
        center: (came or 0) - (went or 0)
        for center, came, went in books.db.execute(
            select(AccountingEntryLine.cost_center_id, signed, paid)
            .join(AccountingEntry, AccountingEntry.id == AccountingEntryLine.entry_id)
            .where(AccountingEntry.status == EntryStatus.BOOKED)
            .group_by(AccountingEntryLine.cost_center_id)
        )
    }

    report = budget_report(books.db, books.year)

    assert {
        row.center.id if row.center else None: (
            row.income.actual - row.expenses.actual + row.transit
        )
        for row in report.centers
    } == sums


def test_a_reversed_entry_counts_for_nothing(books: Books) -> None:
    """The reversal is booked the other way round, both together leave the plan untouched."""
    planned(books, "68200", "300.00")
    entry = books.booked("100.00", books.line("68200", "100.00"))
    reverse_entry(books.db, books.group, entry, DAY, "Falsch")
    assert budget_report(books.db, books.year).expenses.actual == 0


def test_a_part_of_the_year_counts_only_its_entries(books: Books) -> None:
    """The plan stays that of the whole year; a period outside of it is refused."""
    planned(books, "68200", "300.00")
    line = books.line("68200", "10.00")
    books.booked("10.00", line, booked_on=date(YEAR, 1, 31))
    books.booked("10.00", line, booked_on=date(YEAR, 2, 1))

    report = budget_report(books.db, books.year, starts_on=date(YEAR, 2, 1))

    assert (report.whole_year, report.expenses) == (False, Figure(OUT, Decimal(300), Decimal(10)))
    for period in (
        {"starts_on": date(YEAR - 1, 12, 31)},
        {"starts_on": date(YEAR, 3, 1), "ends_on": date(YEAR, 2, 1)},
    ):
        with pytest.raises(AccountingError, match="im Geschäftsjahr"):
            budget_report(books.db, books.year, **period)


@pytest.mark.parametrize(
    ("figure", "percent", "state"),
    [
        (Figure(OUT, Decimal(100), Decimal("89.99")), 90, BudgetState.OK),
        (Figure(OUT, Decimal(100), Decimal(90)), 90, BudgetState.WARNING),
        (Figure(OUT, Decimal(100), Decimal(100)), 100, BudgetState.WARNING),
        (Figure(OUT, Decimal(100), Decimal("100.01")), 100, BudgetState.OVER),
        (Figure(OUT, None, Decimal(5)), None, None),
        (Figure(IN, Decimal(100), Decimal(500)), 500, None),
    ],
)
def test_the_traffic_light(figure: Figure, percent: int | None, state: BudgetState | None) -> None:
    """It goes by the exact amounts, not by the rounded percent, and only expenses have one."""
    assert (figure.percent, figure.state) == (percent, state)


def test_the_export_lists_rows_or_sums(books: Books) -> None:
    """With accounts one row each, without them one per cost center and side; no sum on top."""
    planned(books, "68200", "50.00", note="Mappe")
    books.booked("60.00", books.line("68200", "60.00"))
    report = budget_report(books.db, books.year)

    [row] = export_rows(report)
    assert row[0:5] == ["Ohne Kostenstelle", "", "Ausgaben", "68200", books.ledger("68200").name]
    assert row[5:] == [Decimal(50), Decimal(60), Decimal(-10), 120, "Mappe"]
    [total] = export_rows(report.totals_only())
    assert total[3:5] == ["", "Summe"]
    assert total[5:] == [Decimal(50), Decimal(60), Decimal(-10), 120, ""]


# ---- the year before -----------------------------------------------------------------------


def test_ten_plans_are_taken_over_and_adjusted(books: Books) -> None:
    """The acceptance of the issue: a budget from the year before that then goes its own way."""
    account_id = books.group.account_id
    numbers = [
        row.number
        for row in ledgers.ledger_accounts(books.db, account_id)
        if row.kind == LedgerKind.EXPENSE
    ][:8]
    for number in numbers:
        planned(books, number, "100.00", cost_center_id=books.band.id, note="Wie immer")
    planned(books, "Spenden", "400.00")
    planned(books, "40000", "2000.00")
    following = create_fiscal_year(books.db, account_id, YEAR + 1)

    assert budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN) == TakenOver(10)
    plan = budget.read_budget(books.db, following)
    assert (plan.income, plan.expenses) == (Decimal(2400), Decimal(800))
    line = plan.centers[0].lines[0]
    assert line.note == "Wie immer"
    budget.update_line(books.db, account_id, line.id, {"amount": Decimal(250)})
    assert budget.read_budget(books.db, following).expenses == Decimal(950)
    assert budget.read_budget(books.db, books.year).expenses == Decimal(800)
    # A second time keeps what was changed meanwhile
    again = budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)
    assert again == TakenOver(0, kept=10)
    assert budget.read_budget(books.db, following).expenses == Decimal(950)


@pytest.mark.parametrize(
    ("before", "present"), [("68200", "Noten und Instrumente"), ("Noten und Instrumente", "68200")]
)
def test_a_group_and_its_account_are_not_planned_twice(
    books: Books, before: str, present: str
) -> None:
    """What a plan of the new year already stands for is kept out, only in its cost center."""
    account_id = books.group.account_id
    group = group_of(books, "Noten und Instrumente")
    assert books.ledger("68200").ledger_group_id == group.id
    planned(books, before, "100.00")
    planned(books, before, "70.00", cost_center_id=books.band.id)
    following = create_fiscal_year(books.db, account_id, YEAR + 1)
    planned(books, present, "900.00", year=following)

    done = budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)

    assert done == TakenOver(1, kept=1)
    assert budget.read_budget(books.db, following).expenses == Decimal(970)


def test_a_group_and_an_account_beside_it_are_both_taken_over(books: Books) -> None:
    """A year that planned both side by side meant both, also when one of them is there already."""
    account_id = books.group.account_id
    planned(books, "Noten und Instrumente", "500.00")
    planned(books, "68200", "100.00")
    following = create_fiscal_year(books.db, account_id, YEAR + 1)
    planned(books, "Noten und Instrumente", "900.00", year=following)

    done = budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)

    assert done == TakenOver(1, kept=1)
    assert budget.read_budget(books.db, following).expenses == Decimal(1000)


def test_a_year_holds_a_limited_number_of_plans(
    books: Books, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit also counts for what is taken over."""
    account_id = books.group.account_id
    planned(books, "68200", "100.00")
    planned(books, "Spenden", "400.00")
    following = create_fiscal_year(books.db, account_id, YEAR + 1)
    monkeypatch.setattr(budget, "MAX_LINES", 1)
    with pytest.raises(AccountingError, match="Planwerte je Jahr") as caught:
        budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)
    assert caught.value.status == 409


def test_actual_amounts_become_whole_euros(books: Books) -> None:
    """Planned rows keep their shape, what came without a plan becomes one, nothing below 1 €."""
    account_id = books.group.account_id
    planned(books, "Noten und Instrumente", "900.00", note="Alt")
    books.booked("120.50", books.line("68200", "120.50"))
    books.booked("80.49", books.line("40500", "80.49"), direction=IN)
    books.booked("0.40", books.line("40000", "0.40"), direction=IN)
    following = create_fiscal_year(books.db, account_id, YEAR + 1)

    assert budget.take_over(books.db, account_id, following.id, BudgetSource.ACTUAL).added == 2
    [center] = budget.read_budget(books.db, following).centers
    assert [(line.ledger_group is not None, line.amount, line.note) for line in center.lines] == [
        (False, Decimal(80), ""),
        (True, Decimal(121), ""),
    ]


def test_projects_and_archived_things_are_not_taken_over(books: Books) -> None:
    """A festival happens once; an archived account or cost center is counted as left out."""
    account_id = books.group.account_id
    switch_modules(books.db, books.group, [*books.group.enabled_modules, "organisation"])
    project = make_project(books.db, books.group, "Sommerkonzert")
    track_project(books.db, project, True)
    center = project_center(books.db, project)
    assert center is not None
    planned(books, "68200", "10.00", cost_center_id=center.id)
    planned(books, "68200", "20.00", cost_center_id=books.festival.id)
    planned(books, "40000", "30.00")
    planned(books, "40500", "40.00")
    books.festival.archived = True
    books.ledger("40000").archived = True
    following = create_fiscal_year(books.db, account_id, YEAR + 1)

    done = budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)

    assert done == TakenOver(added=1, kept=0, left_out=2)


def test_nothing_to_take_over_is_said(books: Books) -> None:
    """Without a year before or with an empty one."""
    account_id = books.group.account_id
    with pytest.raises(AccountingError, match="Vor diesem Geschäftsjahr"):
        budget.take_over(books.db, account_id, books.year.id, BudgetSource.PLAN)
    following = create_fiscal_year(books.db, account_id, YEAR + 1)
    with pytest.raises(AccountingError, match="nichts zu übernehmen"):
        budget.take_over(books.db, account_id, following.id, BudgetSource.PLAN)


# ---- one project, start page ---------------------------------------------------------------


def test_a_project_adds_up_all_years_and_what_waits(books: Books) -> None:
    """Plan and entries of both years, drafts and open proposals apart; archived means none."""
    account_id = books.group.account_id
    youth = make_group(books.db, "jugend", "Jugendkapelle Beispielstadt")
    switch_modules(books.db, youth, ["organisation"])
    project = make_project(books.db, youth, "Silvesterball")
    assert project_budget(books.db, project) is None
    track_project(books.db, project, True)
    center = project_center(books.db, project)
    assert center is not None
    found = project_budget(books.db, project)
    assert found is not None
    assert (found.planned_result, found.result) == (None, 0)

    following = create_fiscal_year(books.db, account_id, YEAR + 1)
    planned(books, "68200", "100.00", cost_center_id=center.id)
    planned(books, "68200", "50.00", cost_center_id=center.id, year=following)
    planned(books, "40500", "400.00", cost_center_id=center.id)
    line = books.line("68200", "30.00", cost_center_id=center.id)
    books.booked("30.00", line)
    books.booked("30.00", line, booked_on=date(YEAR + 1, 1, 2))
    books.draft("30.00", line)
    for direction, amounts in ((IN, ("70.00", "-5.00")), (OUT, ("8.00",))):
        proposal = AccountingProposal(
            account_id=account_id,
            group_id=books.group.id,
            source_kind="cash_register",
            source_id=uuid.uuid4(),
            direction=direction,
            occurred_on=date(YEAR, 12, 31),
            amount=sum(map(Decimal, amounts)),
            text="Abrechnung",
        )
        books.db.add(proposal)
        books.db.flush()
        books.db.add_all(
            AccountingProposalLine(
                account_id=account_id,
                proposal_id=proposal.id,
                position=place,
                amount=Decimal(amount),
                cost_center_id=center.id,
            )
            for place, amount in enumerate(amounts, start=1)
        )
    books.db.flush()

    found = project_budget(books.db, project)

    assert found is not None
    assert (found.planned_income, found.planned_expenses) == (Decimal(400), Decimal(150))
    assert (found.income, found.expenses, found.result) == (0, Decimal(60), Decimal(-60))
    # The kept fee of a register is an expense, without any ledger account the sign tells
    assert (found.open_income, found.open_expenses) == (Decimal(70), Decimal(43))
    center.archived = True
    books.db.flush()
    assert project_budget(books.db, project) is None


def test_the_start_page_shows_what_is_left(books: Books, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whole euros of the planned expenses of the current year; nothing without a plan."""
    monkeypatch.setattr(journal, "today", lambda: date(YEAR, 6, 1))
    # The limit of the commercial business is a figure of its own (test_buchhaltung_start.py)
    settings_of(books.db, books.group.account_id).nonprofit = False
    assert overview_figures(books.db, books.group) == []
    planned(books, "68200", "300.00")
    books.booked("100.40", books.line("68200", "100.40"))
    [figure] = overview_figures(books.db, books.group)
    assert (figure.value, figure.unit) == (200, "€")


def test_nothing_of_another_club_can_be_planned(books: Books, settings: Settings) -> None:
    """Foreign accounts, groups and cost centers are refused, foreign years and plans unknown."""
    other = create_account(books.db, "Fremdverein", [make_user(books.db, "Fremd")])
    foreign = make_books(books.db, settings, "fremd", other)
    account_id = books.group.account_id
    line = planned(foreign, "68200", "10.00")
    for values in (
        {"ledger_account_id": foreign.ledger("68200").id},
        {"ledger_group_id": group_of(foreign, "Spenden").id},
        {"ledger_account_id": books.ledger("68200").id, "cost_center_id": foreign.band.id},
    ):
        with pytest.raises(AccountingError):
            budget.create_line(books.db, account_id, books.year.id, amount=Decimal(1), **values)
    with pytest.raises(UnknownObjectError):
        budget.delete_line(books.db, account_id, line.id)
    with pytest.raises(UnknownObjectError):
        planned(books, "68200", "1.00", year=foreign.year)
    with pytest.raises(UnknownObjectError):
        ledger_groups.update_group(
            books.db, account_id, group_of(foreign, "Spenden").id, {"name": "Neu"}
        )


def test_the_tables_hold_groups_and_plans(books: Books) -> None:
    """With the names beside the ids, also for a plan of a group without a cost center."""
    planned(books, "68200", "100.00", cost_center_id=books.festival.id, note="Mappen")
    planned(books, "Spenden", "400.00")
    tables = {table.name: table.rows for table in accounting_tables(books.db, books.group).tables}
    assert {row["name"] for row in tables["accounting_ledger_groups"]} >= {"Spenden"}
    account = next(row for row in tables["accounting_ledger_accounts"] if row["number"] == "68200")
    assert account["ledger_group_name"] == "Noten und Instrumente"
    plans = {
        (
            row["fiscal_year_name"],
            row["ledger_account_number"],
            row["ledger_group_name"],
            row["cost_center_code"],
            row["amount"],
            row["note"],
        )
        for row in tables["accounting_budget_lines"]
    }
    assert plans == {
        (books.year.name, "68200", "", "FEST", Decimal(100), "Mappen"),
        (books.year.name, "", "Spenden", "", Decimal(400), ""),
    }
