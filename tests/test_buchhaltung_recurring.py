# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of recurring entries (#1004): dates, drafts, what is in their way and what blocks them.

The clock stands on the first of March 2026 and is moved on from there. Names are invented.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.accounting_helpers import YEAR, Books, make_books, move_clock
from tests.factories import make_user
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    AccountingEntry,
    AccountingRecurringEntry,
    AccountState,
    EntryDirection,
    EntryStatus,
    RecurringRhythm,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung import recurring
from tutti.modules.buchhaltung.cost_centers import delete_cost_center
from tutti.modules.buchhaltung.entries import book_entry, delete_draft
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.ledgers import delete_ledger
from tutti.modules.buchhaltung.locking import lock_until
from tutti.modules.buchhaltung.money_accounts import delete_money_account
from tutti.modules.buchhaltung.years import create_fiscal_year, set_opening_balance

TODAY = date(YEAR, 3, 1)
NEXT = date(YEAR, 3, 15)


@pytest.fixture
def books(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Books:
    """Creates books with opening balances on the first of March.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The books.
    """
    move_clock(monkeypatch, TODAY)
    books = make_books(db_session, settings)
    for money in (books.bank, books.cash):
        set_opening_balance(db_session, books.year, money, Decimal("100.00"))
    db_session.commit()
    return books


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Moves the clock.

    :param monkeypatch: Patches the clock.
    :return: Takes the arguments of ``date``.
    """
    return lambda *day: move_clock(monkeypatch, date(*day))


def values(books: Books, next_on: date = NEXT, **more: Any) -> recurring.RecurringValues:
    """Builds the values of a monthly rent.

    :param books: The books.
    :param next_on: Next date.
    :param more: Further values of the template.
    :return: The values.
    """
    entry = books.values("120.00", booked_on=next_on, text="Miete")
    return recurring.RecurringValues(
        **{"name": "Miete", "rhythm": RecurringRhythm.MONTHLY, "entry": entry} | more
    )


def make(books: Books, next_on: date = NEXT, **more: Any) -> AccountingRecurringEntry:
    """Creates a template, see ``values``.

    :param books: The books.
    :param next_on: Next date.
    :param more: Further values.
    :return: The template, committed.
    """
    row, _drafts = recurring.create_recurring(books.db, books.group, values(books, next_on, **more))
    books.db.commit()
    return row


def dates(books: Books) -> list[date]:
    """Reads the days of the drafts that came from templates.

    :param books: The books.
    :return: The days.
    """
    entry = AccountingEntry
    return list(
        books.db.scalars(
            select(entry.booked_on)
            .where(entry.recurring_entry_id.is_not(None))
            .order_by(entry.booked_on)
        )
    )


@pytest.mark.parametrize(
    ("day", "rhythm", "expected"),
    [
        (date(2026, 1, 31), RecurringRhythm.MONTHLY, date(2026, 2, 28)),
        (date(2026, 2, 28), RecurringRhythm.MONTHLY, date(2026, 3, 31)),
        (date(2026, 11, 30), RecurringRhythm.QUARTERLY, date(2027, 2, 28)),
        (date(2026, 8, 31), RecurringRhythm.HALF_YEARLY, date(2027, 2, 28)),
        (date(2024, 2, 29), RecurringRhythm.YEARLY, date(2025, 2, 28)),
        (date(2026, 12, 15), RecurringRhythm.MONTHLY, date(2027, 1, 31)),
    ],
)
def test_a_short_month_does_not_shift_the_later_dates(
    day: date, rhythm: RecurringRhythm, expected: date
) -> None:
    """The dates were chosen for the 31st: a short month takes its last day, the next one not."""
    assert recurring.following(day, rhythm, 31) == expected


def test_a_yearly_template_makes_one_draft_on_its_date(books: Books, clock: Any) -> None:
    """Not a day before, once on the day, not again in a second run, and never booked."""
    row = make(books, rhythm=RecurringRhythm.YEARLY)
    clock(YEAR, 3, 14)
    assert recurring.run_due(books.db) == 0
    clock(YEAR, 3, 15)
    assert recurring.run_due(books.db) == 1
    assert recurring.run_due(books.db) == 0

    draft = books.db.scalars(select(AccountingEntry)).one()
    assert (draft.status, draft.number) == (EntryStatus.DRAFT, None)
    assert (draft.recurring_entry_id, draft.recurring_on) == (row.id, NEXT)
    assert (draft.booked_on, draft.amount, draft.text) == (NEXT, Decimal("120.00"), "Miete")
    assert [line.ledger_account.number for line in draft.lines] == ["68200"]
    books.db.refresh(row)
    assert row.next_on == date(YEAR + 1, 3, 15)


def test_a_run_makes_up_for_the_dates_of_an_outage(books: Books, clock: Any) -> None:
    """One draft for each date that passed, on its own day; a deleted draft does not come back."""
    make(books)
    clock(YEAR, 5, 20)
    assert recurring.run_due(books.db) == 3
    assert dates(books) == [date(YEAR, month, 15) for month in (3, 4, 5)]
    delete_draft(books.db, books.group, books.db.scalars(select(AccountingEntry)).first())
    books.db.commit()
    assert recurring.run_due(books.db) == 0
    assert len(dates(books)) == 2


def test_a_date_never_gets_two_drafts(books: Books, clock: Any) -> None:
    """Set back to a date that has its draft a template skips it; the database refuses a second."""
    row = make(books)
    clock(YEAR, 3, 20)
    recurring.run_due(books.db)
    _row, drafts = recurring.update_recurring(
        books.db, books.group, row.id, lambda _now: values(books)
    )
    books.db.commit()
    assert (drafts, dates(books), row.next_on) == (0, [NEXT], date(YEAR, 4, 15))

    second = books.draft()
    second.recurring_entry_id, second.recurring_on = row.id, NEXT
    with pytest.raises(IntegrityError, match="uq_accounting_entries_recurring"):
        books.db.flush()
    books.db.rollback()


def test_paused_and_ended_templates_make_nothing(books: Books, clock: Any) -> None:
    """The end counts to its last day; going on after a pause leaves the missed dates out."""
    paused = make(books, name="Pausiert", paused=True)
    make(books, name="Endet", ends_on=date(YEAR, 4, 15))
    clock(YEAR, 6, 1)
    assert recurring.run_due(books.db) == 2
    assert dates(books) == [NEXT, date(YEAR, 4, 15)]
    rows = recurring.list_recurring(books.db, books.group.account_id)
    assert [(row.name, row.ended) for row in rows] == [("Pausiert", False), ("Endet", True)]
    assert recurring.obstacles(books.db, books.group.account_id, rows) == {}
    with pytest.raises(AccountingError, match="beendet"):
        recurring.skip_date(books.db, books.group, rows[1].id, rows[1].next_on)

    _row, drafts = recurring.update_recurring(
        books.db, books.group, paused.id, lambda now: replace(now, paused=False)
    )
    assert (drafts, paused.next_on) == (0, date(YEAR, 6, 15))
    # The same for one that had ended
    clock(YEAR, 8, 1)
    _row, drafts = recurring.update_recurring(
        books.db, books.group, rows[1].id, lambda now: replace(now, ends_on=None)
    )
    assert (drafts, rows[1].next_on) == (0, date(YEAR, 8, 15))


def test_a_template_of_today_makes_its_draft_at_once(books: Books) -> None:
    """Saving is enough, nobody waits for the night."""
    _row, drafts = recurring.create_recurring(
        books.db, books.group, values(books, TODAY - timedelta(days=28))
    )
    assert drafts == 2
    assert dates(books) == [date(YEAR, 2, 1), TODAY]


def test_a_date_in_a_locked_period_waits_with_a_reason(books: Books, clock: Any) -> None:
    """No draft, but a reason; leaving the date out goes on with the next one."""
    row = make(books)
    clock(YEAR, 5, 1)
    lock_until(books.db, books.settings, books.group, date(YEAR, 3, 31))
    books.db.commit()
    assert recurring.run_due(books.db) == 0
    account_id = books.group.account_id
    assert "festgeschrieben" in recurring.obstacles(books.db, account_id)[row.id]
    assert row.next_on == NEXT

    with pytest.raises(AccountingError, match="inzwischen geändert") as refusal:
        recurring.skip_date(books.db, books.group, row.id, TODAY)
    assert refusal.value.status == 409
    _row, drafts = recurring.skip_date(books.db, books.group, row.id, NEXT)
    books.db.commit()
    assert (drafts, dates(books)) == (1, [date(YEAR, 4, 15)])
    assert recurring.obstacles(books.db, account_id) == {}
    with pytest.raises(AccountingError, match="festgeschrieben"):
        recurring.update_recurring(books.db, books.group, row.id, lambda _now: values(books))
    books.db.rollback()
    # Everything but the date can still be changed while it waits
    recurring.update_recurring(
        books.db, books.group, row.id, lambda now: replace(now, name="Pacht")
    )


def test_a_date_without_an_open_year_waits_until_there_is_one(books: Books, clock: Any) -> None:
    """The reason is worked out live, so it goes away with its cause."""
    row = make(books, date(YEAR + 1, 1, 15))
    clock(YEAR + 1, 1, 20)
    assert recurring.run_due(books.db) == 0
    account_id = books.group.account_id
    assert "Geschäftsjahr" in recurring.obstacles(books.db, account_id)[row.id]
    create_fiscal_year(books.db, account_id, YEAR + 1)
    books.db.commit()
    assert recurring.obstacles(books.db, account_id) == {}
    assert recurring.run_due(books.db) == 1


def test_an_archived_account_is_an_obstacle(books: Books, clock: Any) -> None:
    """A template keeps what it uses, a new draft may not name it any more."""
    row = make(books)
    books.ledger("68200").archived = True
    books.db.commit()
    clock(YEAR, 3, 15)
    assert recurring.run_due(books.db) == 0
    assert row.id in recurring.obstacles(books.db, books.group.account_id)
    recurring.update_recurring(
        books.db, books.group, row.id, lambda now: replace(now, name="Pacht")
    )
    assert (row.name, dates(books)) == ("Pacht", [])


def test_a_transfer_comes_again(books: Books, clock: Any) -> None:
    """It has a target and no lines."""
    entry = replace(
        values(books).entry,
        direction=EntryDirection.TRANSFER,
        transfer_money_account_id=books.cash.id,
        lines=(),
    )
    recurring.create_recurring(books.db, books.group, replace(values(books), entry=entry))
    books.db.commit()
    clock(YEAR, 3, 15)
    assert recurring.run_due(books.db) == 1
    draft = books.db.scalars(select(AccountingEntry)).one()
    assert (draft.transfer_money_account_id, draft.lines) == (books.cash.id, [])


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"next_on": date(YEAR + 11, 1, 1)}, "booked_on"),
        ({"ends_on": NEXT - timedelta(days=1)}, "ends_on"),
        ({"name": "  "}, "name"),
    ],
)
def test_wrong_values_are_refused(books: Books, change: dict[str, Any], field: str) -> None:
    """Every refusal names its field."""
    with pytest.raises(AccountingError) as refusal:
        recurring.create_recurring(books.db, books.group, values(books, **change))
    assert (refusal.value.status, refusal.value.field) == (422, field)


def test_deleting_a_template_leaves_its_entries(books: Books, clock: Any) -> None:
    """Also a locked one, which nothing else may change any more."""
    row = make(books)
    clock(YEAR, 3, 15)
    recurring.run_due(books.db)
    entry = book_entry(books.db, books.group, books.db.scalars(select(AccountingEntry)).one())
    clock(YEAR, 4, 1)
    lock_until(books.db, books.settings, books.group, date(YEAR, 3, 31))
    books.db.commit()
    recurring.delete_recurring(books.db, books.group, row.id)
    books.db.commit()
    books.db.refresh(entry)
    assert (entry.recurring_entry_id, entry.recurring_on) == (None, NEXT)
    with pytest.raises(UnknownObjectError):
        recurring.find_recurring(books.db, books.group.account_id, row.id)


def test_what_a_template_uses_cannot_be_deleted(books: Books) -> None:
    """Ledger account, cost center and money account stay while a template needs them."""
    line = books.line("68501", "120.00", cost_center_id=books.festival.id)
    entry = replace(values(books).entry, lines=(line,))
    recurring.create_recurring(books.db, books.group, replace(values(books), entry=entry))
    books.db.commit()
    for delete, used in (
        (delete_ledger, books.ledger("68501")),
        (delete_cost_center, books.festival),
        (delete_money_account, books.bank),
    ):
        with pytest.raises(AccountingError) as refusal:
            delete(books.db, books.group.account_id, used.id)
        assert refusal.value.status == 409
        books.db.rollback()


def test_a_switched_off_module_makes_nothing(books: Books, clock: Any) -> None:
    """The dates are made up for once the module is back."""
    make(books)
    modules = list(books.group.enabled_modules)
    switch_modules(books.db, books.group, [key for key in modules if key != "buchhaltung"])
    books.db.commit()
    clock(YEAR, 3, 15)
    assert recurring.run_due(books.db) == 0
    switch_modules(books.db, books.group, modules)
    books.db.commit()
    assert recurring.run_due(books.db) == 1


@pytest.mark.parametrize("state", [AccountState.READ_ONLY, AccountState.DELETION])
def test_a_club_that_is_not_active_gets_no_drafts(
    books: Books, clock: Any, state: AccountState
) -> None:
    """Its books must not change; once it is active again the dates are made up for."""
    make(books)
    books.group.account.state = state
    books.db.commit()
    clock(YEAR, 3, 15)
    assert recurring.run_due(books.db) == 0
    books.group.account.state = AccountState.ACTIVE
    books.db.commit()
    assert recurring.run_due(books.db) == 1


def test_a_club_that_fails_does_not_stop_the_others(
    books: Books, clock: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The error is logged with the account, the other club gets its draft."""
    account = create_account(books.db, "Brassband", [make_user(books.db, "Fremd")])
    other = make_books(books.db, books.settings, "musterhausen", account)
    make(books)
    make(other)
    clock(YEAR, 3, 15)
    original = recurring.create_drafts

    def broken(db: Session, group: Any, row: AccountingRecurringEntry) -> int:
        """Fails for the first club.

        :param db: Database session.
        :param group: Leading group.
        :param row: The template.
        :return: Number of drafts of the other club.
        :raises RuntimeError: For the first club.
        """
        if group.slug == "beispiel":
            raise RuntimeError("broken")
        return original(db, group, row)

    monkeypatch.setattr(recurring, "create_drafts", broken)
    assert recurring.run_due(books.db) == 1
    assert str(books.group.account_id) in caplog.text
    draft = books.db.scalars(select(AccountingEntry)).one()
    assert draft.account_id == other.group.account_id


def test_a_change_works_on_the_current_values(books: Books, clock: Any) -> None:
    """The nightly run came in between: the next date and its day of the month stay."""
    row = make(books, date(YEAR, 3, 31))
    stale = recurring.values_of(row)
    clock(YEAR, 4, 30)
    assert recurring.run_due(books.db) == 2
    assert stale.entry.booked_on == date(YEAR, 3, 31)
    recurring.update_recurring(
        books.db, books.group, row.id, lambda now: replace(now, name="Pacht")
    )
    assert (row.name, row.next_on, row.due_day) == ("Pacht", date(YEAR, 5, 31), 31)
