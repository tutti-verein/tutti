# SPDX-License-Identifier: AGPL-3.0-or-later
"""Locking the books for good, closing a fiscal year and what is still open (#695).

The books are locked up to a day, as a rule month by month. Afterwards nothing on these days can be
entered, changed or deleted: the services refuse it (``setup.check_unlocked``), and triggers of the
database do too (migration 0138). A mistake is taken back by a reversal (``reversal.py``). Locking
needs the whole period finished: no drafts, every receipt still the file that was uploaded, opening
balances that follow from the year before. Nothing is locked by itself (decided on
22.12.2026), the start page only reminds of months that are open for long.

A fiscal year is closed when it is locked to its last day; its closing balances become the opening
balances of the next one. There is no way back.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, selectinload

from tutti.clock import today
from tutti.config import Settings
from tutti.db import read_again
from tutti.history.service import record_event
from tutti.i18n import _, format_day, ngettext
from tutti.models import (
    AccountingDocument,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingMoneyAccount,
    AccountingOpeningBalance,
    AccountingSettings,
    EntryStatus,
    FiscalYearStatus,
    Group,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit
from tutti.modules.buchhaltung.documents import check_files, read_files
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.expiry import expired_years, retain_until
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books, settings_of
from tutti.modules.buchhaltung.tax import ZERO
from tutti.modules.buchhaltung.years import (
    balance_rows,
    closing_balances,
    create_fiscal_year,
    find_year,
    list_years,
    opening_balances,
)

# Days after the end of a month until the start page reminds of locking it
REMIND_AFTER = timedelta(days=60)


# ---- what is open --------------------------------------------------------------------------


@dataclass(frozen=True)
class MonthRow:
    """A month that is not locked yet, or the rest of one.

    :param starts_on: First open day.
    :param ends_on: Last day.
    :param entries: Booked entries.
    :param drafts: Drafts; they have to be booked or deleted before locking.
    """

    starts_on: date
    ends_on: date
    entries: int
    drafts: int

    @property
    def overdue(self) -> bool:
        """Tells whether the month should have been locked long ago.

        :return: ``True`` when something is in it and it ended more than 60 days ago.
        """
        return bool(self.entries or self.drafts) and self.ends_on + REMIND_AFTER < today()


@dataclass(frozen=True)
class YearRow:
    """A fiscal year with what can be done to it.

    :param year: The year.
    :param retain_until: Last day its data has to be kept.
    :param closable: It is locked completely, open and the year before is closed.
    :param deletable: It is the oldest one, closed, and nobody has to keep it any more.
    """

    year: AccountingFiscalYear
    retain_until: date
    closable: bool
    deletable: bool


@dataclass(frozen=True)
class LockState:
    """How far the books are locked and whether they are still what was locked.

    :param locked_until: Last locked day, ``None`` while nothing is.
    :param overdue: First day of the oldest open month with entries that ended long ago.
    :param checked_at: When chain and entries were checked last.
    :param findings: What that check found, see ``audit.check_books``.
    :param damaged: Receipts whose file is missing or changed.
    :param expired: Names of the fiscal years that no longer have to be kept.
    """

    locked_until: date | None
    overdue: date | None
    checked_at: datetime | None
    findings: dict[str, Any] | None
    damaged: int
    expired: Sequence[str]

    @property
    def intact(self) -> bool:
        """Tells whether log, entries and receipts are what was locked.

        :return: ``False`` when somebody has to look.
        """
        return not self.findings and not self.damaged


def _month_end(day: date) -> date:
    """Finds the last day of a month.

    :param day: A day of it.
    :return: The last one.
    """
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _entry_counts(
    db: Session, account_id: uuid.UUID, last: date | None
) -> dict[date, tuple[int, int]]:
    """Counts the open entries by month.

    :param db: Database session.
    :param account_id: The account.
    :param last: Last locked day.
    :return: Booked entries and drafts by the first day of the month.
    """
    entry = AccountingEntry
    month = func.date_trunc("month", entry.booked_on)
    draft = entry.status == EntryStatus.DRAFT
    rows = db.execute(
        select(month, func.count().filter(~draft), func.count().filter(draft))
        .where(entry.account_id == account_id, *([entry.booked_on > last] if last else []))
        .group_by(month)
    )
    return {moment.date(): (booked, drafts) for moment, booked, drafts in rows}


def lock_state(db: Session, account_id: uuid.UUID) -> LockState:
    """Reads how far the books are locked, for the start page and the page of the locking.

    :param db: Database session.
    :param account_id: The account.
    :return: The state.
    """
    settings = db.get(AccountingSettings, account_id)
    last = settings.locked_until if settings else None
    counts = _entry_counts(db, account_id, last)
    # A draft from before the first fiscal year lies in no month that could be locked
    years = list_years(db, account_id)
    first = years[-1].starts_on.replace(day=1) if years else date.max
    late = [
        month for month in counts if month >= first and _month_end(month) + REMIND_AFTER < today()
    ]
    document = AccountingDocument
    damaged = db.scalar(
        select(func.count()).where(
            document.account_id == account_id, document.file_error_at.is_not(None)
        )
    )
    return LockState(
        locked_until=last,
        overdue=min(late, default=None),
        checked_at=settings.integrity_checked_at if settings else None,
        findings=settings.integrity_findings if settings else None,
        damaged=damaged or 0,
        expired=[year.name for year in expired_years(db, account_id)],
    )


def open_months(db: Session, account_id: uuid.UUID) -> list[MonthRow]:
    """Lists the months that are not locked yet, up to the current one.

    :param db: Database session.
    :param account_id: The account.
    :return: Months, the oldest first; empty without a fiscal year.
    """
    years = list_years(db, account_id)
    if not years:
        return []
    settings = db.get(AccountingSettings, account_id)
    last = settings.locked_until if settings else None
    counts = _entry_counts(db, account_id, last)
    day = max(years[-1].starts_on, last + timedelta(days=1)) if last else years[-1].starts_on
    until, rows = min(today(), years[0].ends_on), []
    while day <= until:
        end = _month_end(day)
        rows.append(MonthRow(day, end, *counts.get(day.replace(day=1), (0, 0))))
        day = end + timedelta(days=1)
    return rows


def overdue_months(db: Session, account_id: uuid.UUID) -> list[MonthRow]:
    """Lists the open months that should have been locked long ago.

    :param db: Database session.
    :param account_id: The account.
    :return: Months, the oldest first.
    """
    return [month for month in open_months(db, account_id) if month.overdue]


def suggested_day(months: Sequence[MonthRow]) -> date | None:
    """Picks the day the form for locking starts with.

    :param months: The open months.
    :return: End of the last finished month before the first one with drafts; ``None`` when there
        is none.
    """
    found = None
    for month in months:
        if month.drafts or month.ends_on >= today():
            break
        found = month.ends_on
    return found


def year_rows(db: Session, account_id: uuid.UUID) -> list[YearRow]:
    """Lists the fiscal years for closing.

    :param db: Database session.
    :param account_id: The account.
    :return: Years, the newest first.
    """
    settings = db.get(AccountingSettings, account_id)
    last = settings.locked_until if settings else None
    years, rows, before = list_years(db, account_id), [], True
    for year in reversed(years):
        closed = year.status == FiscalYearStatus.CLOSED
        ready = bool(last and year.ends_on <= last)
        rows.append(
            YearRow(
                year,
                retain_until(year),
                closable=not closed and before and ready,
                deletable=closed and year is years[-1] and retain_until(year) < today(),
            )
        )
        before = closed
    return rows[::-1]


# ---- locking -------------------------------------------------------------------------------


def _check_day(years: Sequence[AccountingFiscalYear], last: date | None, day: date) -> None:
    """Checks up to which day the books are to be locked.

    :param years: Fiscal years, the newest first.
    :param last: Last locked day.
    :param day: The wanted day.
    :raises AccountingError: For a day that is not over, locked already or in no fiscal year.
    """
    if day >= today():
        raise AccountingError(_("Festschreiben geht nur bis zu einem vergangenen Tag."), 422, "day")
    if last is not None and day <= last:
        raise AccountingError(
            _("Bis zum %(day)s ist schon alles festgeschrieben.") % {"day": format_day(last)},
            409,
            "day",
            api_code="already_done",
        )
    if not years or not years[-1].starts_on <= day <= years[0].ends_on:
        raise AccountingError(_("Für dieses Datum gibt es noch kein Geschäftsjahr."), 409, "day")


def _check_openings(
    db: Session, years: Sequence[AccountingFiscalYear], last: date | None, day: date
) -> None:
    """Checks the opening balances of the years whose start is about to be locked.

    :param db: Database session.
    :param years: Fiscal years, the newest first.
    :param last: Last locked day.
    :param day: Last day to lock.
    :raises AccountingError: When the first year has none for a money account in use, or a later
        one starts with something else than the year before ended with.
    """
    for year in reversed(years):
        if year.starts_on > day or (last is not None and year.starts_on <= last):
            continue
        for row in balance_rows(db, year):
            if year is years[-1] and row.amount is None and not row.money.archived:
                raise AccountingError(
                    _("Im Geschäftsjahr %(year)s fehlt der Anfangsbestand von „%(name)s“.")
                    % {"year": year.name, "name": row.money.name},
                    409,
                )
            if None not in (row.amount, row.suggestion) and row.amount != row.suggestion:
                raise AccountingError(
                    _(
                        "Der Anfangsbestand von „%(name)s“ im Geschäftsjahr %(year)s ist nicht "
                        "der Endbestand des Vorjahres."
                    )
                    % {"year": year.name, "name": row.money.name},
                    409,
                )


def lock_until(db: Session, settings: Settings, group: Group, day: date) -> int:
    """Locks everything booked up to a day for good.

    When a receipt turns out to be damaged, the mark at the receipt is **committed here** before
    the refusal, so the start page shows it; nothing else has changed then.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param day: Last day to lock.
    :return: How many entries were locked.
    :raises AccountingError: For a day that does not work, drafts in the period, damaged receipts or
        opening balances that do not follow from the year before.
    """
    account_id, entry = group.account_id, AccountingEntry
    mine = (entry.account_id == account_id, entry.booked_on <= day)
    todo = entry.locked_at.is_(None)
    count_drafts = (
        select(func.count()).select_from(entry).where(*mine, entry.status == EntryStatus.DRAFT)
    )
    # The slow part before the lock, unless it is clear that this ends with a refusal
    refused = day >= today() or db.scalar(count_drafts)
    read = {} if refused else read_files(db, settings, and_(*mine, todo))
    lock_books(db, account_id)
    books = settings_of(db, account_id)
    db.refresh(books)
    years = list_years(db, account_id)
    _check_day(years, books.locked_until, day)
    drafts = db.scalar(count_drafts)
    if drafts:
        raise AccountingError(
            ngettext(
                "Bis zu diesem Tag gibt es noch %(num)s Entwurf. Bitte buche oder lösche ihn.",
                "Bis zu diesem Tag gibt es noch %(num)s Entwürfe. Bitte buche oder lösche sie.",
                drafts,
            )
            % {"num": drafts},
            409,
        )
    _check_openings(db, years, books.locked_until, day)
    damaged = check_files(db, settings, and_(*mine, todo), read)
    if damaged:
        db.commit()
        raise AccountingError(
            ngettext(
                "Die Datei von %(num)s Beleg fehlt oder wurde verändert. Bitte prüfe ihn zuerst.",
                "Die Dateien von %(num)s Belegen fehlen oder wurden verändert. Bitte prüfe sie "
                "zuerst.",
                damaged,
            )
            % {"num": damaged},
            409,
            api_code="file_damaged",
        )
    rows = db.scalars(
        select(entry)
        .where(*mine, todo)
        .options(
            selectinload(entry.lines),
            selectinload(entry.documents),
            selectinload(entry.fiscal_year),
        )
        .order_by(entry.booked_on, entry.fiscal_year_id, entry.number)
        .execution_options(populate_existing=True)
    ).all()
    now = utc_now()
    log = []
    for row in rows:
        row.locked_at = now
        record_event(
            db, group_id=group.id, kind=ENTRY_KIND, object_id=row.id, event="locked", data={}
        )
        data = {"digest": audit.entry_digest(row), "fiscal_year_id": row.fiscal_year_id}
        log.append(audit.LogRow("locked", ENTRY_KIND, row.id, row.display_number, data))
    first = books.locked_until + timedelta(days=1) if books.locked_until else years[-1].starts_on
    books.locked_until = day
    db.flush()
    period = {"starts_on": first, "ends_on": day, "entries": len(rows)}
    log.append(
        audit.LogRow(
            "period_locked",
            audit.BOOKS_KIND,
            None,
            f"{first.isoformat()} – {day.isoformat()}",
            period,
        )
    )
    audit.log_rows(db, account_id, log)
    return len(rows)


# ---- checking ------------------------------------------------------------------------------


def check_integrity(
    db: Session, settings: Settings, account_id: uuid.UUID, year_id: uuid.UUID | None = None
) -> None:
    """Checks log and locked entries, and on request the files of the receipts of a fiscal year.

    The result stays at the settings of the books and at the receipts, ``lock_state`` reads it.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param account_id: The account.
    :param year_id: Id of the year whose files are read, ``None`` for none.
    :raises UnknownObjectError: When the club has no year with this id.
    """
    year = find_year(db, account_id, year_id) if year_id else None
    # Reading the files takes longest, the check of the log locks the books
    mine = AccountingEntry.fiscal_year_id == year.id if year is not None else None
    read = read_files(db, settings, mine) if mine is not None else {}
    audit.check_books(db, account_id)
    if mine is not None:
        check_files(db, settings, mine, read)


# ---- closing a fiscal year -----------------------------------------------------------------


def close_year(
    db: Session, group: Group, year_id: uuid.UUID, user: User | None = None
) -> AccountingFiscalYear:
    """Closes a fiscal year for good and carries its balances over to the next one.

    :param db: Database session.
    :param group: Leading group.
    :param year_id: Id of the year.
    :param user: Who closes it.
    :return: The closed year, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is closed already, not locked to its end, the year before is
        open or the next one starts with other balances.
    """
    account_id = group.account_id
    lock_books(db, account_id)
    year = find_year(db, account_id, year_id)
    read_again(db, year)
    if year.status != FiscalYearStatus.OPEN:
        raise AccountingError(
            _("Das Geschäftsjahr %(name)s ist abgeschlossen.") % {"name": year.name},
            409,
            api_code="closed",
        )
    books = settings_of(db, account_id)
    db.refresh(books)
    if books.locked_until is None or books.locked_until < year.ends_on:
        raise AccountingError(
            _("Schreibe zuerst alles bis zum %(day)s fest.") % {"day": format_day(year.ends_on)},
            409,
        )
    years = list_years(db, account_id)
    before = next((row for row in years if row.ends_on < year.starts_on), None)
    if before is not None and before.status != FiscalYearStatus.CLOSED:
        raise AccountingError(
            _("Schließe zuerst das Geschäftsjahr %(name)s ab.") % {"name": before.name}, 409
        )
    following = next((row for row in reversed(years) if row.starts_on > year.ends_on), None)
    if following is None:
        following = create_fiscal_year(db, account_id)
    entered = opening_balances(db, following)
    closing = closing_balances(db, year)
    for money in db.scalars(
        select(AccountingMoneyAccount)
        .where(AccountingMoneyAccount.account_id == account_id)
        .order_by(AccountingMoneyAccount.name)
    ):
        amount = closing.get(money.id, ZERO)
        if money.id not in entered:
            # Written here and not with ``set_opening_balance``: the first days of the next year
            # may be locked already, and this is the amount they started with
            if amount or not money.archived:
                db.add(
                    AccountingOpeningBalance(
                        account_id=account_id,
                        fiscal_year_id=following.id,
                        money_account_id=money.id,
                        amount=amount,
                    )
                )
        elif entered[money.id] != amount:
            raise AccountingError(
                _(
                    "Der Anfangsbestand von „%(name)s“ im Geschäftsjahr %(year)s ist nicht "
                    "der Endbestand des Vorjahres."
                )
                % {"year": following.name, "name": money.name},
                409,
            )
    year.status = FiscalYearStatus.CLOSED
    year.closed_at = utc_now()
    year.closed_by_id = user.id if user else None
    db.flush()
    balances = {
        money.name: closing.get(money.id, ZERO)
        for money in db.scalars(
            select(AccountingMoneyAccount).where(
                AccountingMoneyAccount.account_id == account_id,
                AccountingMoneyAccount.id.in_(closing),
            )
        )
    }
    audit.log(
        db,
        account_id,
        "year_closed",
        audit.YEAR_KIND,
        year.id,
        year.name,
        {"last_number": year.last_number, "balances": balances},
    )
    db.flush()
    return year
