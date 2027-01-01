# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings and VAT status of the books, and what every change of them starts with (#692, #693).

The books belong to the account, so every function takes the account id; the caller has checked the
rights in the leading group. Nothing here commits.

Whoever writes to the books takes ``lock_books`` first: the row of the account is locked anyway
once a change gets its number (``events.py``), so taking it at the start gives every writer the
same order of locks and makes the checks before a write reliable. The storage counter of the account
comes before it: a purchase of another module with an uploaded file holds that one already when it
reaches the books (``tutti.accounting_sources``).
"""

import re
import uuid
from collections.abc import Collection, Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from tutti.date_limits import check_days
from tutti.i18n import _, format_day
from tutti.models import (
    Account,
    AccountingBooks,
    AccountingEntry,
    AccountingEntryLine,
    AccountingLedgerAccount,
    AccountingSettings,
    AccountingVatPeriod,
    QuotaMetric,
    VatStatus,
)
from tutti.modules.buchhaltung import events  # noqa: F401  (registers the change numbers)
from tutti.modules.buchhaltung.books import account_of
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.tax import CENT, RULES
from tutti.paper_form import tidy_text
from tutti.quotas.usage import lock_counter

# Largest amount the columns hold
MAX_AMOUNT = Decimal("99999999.99")


# Key of ``Session.info``: by books the transaction that locked them
LOCKED = "tutti.accounting_books"


def lock_books(db: Session, books_id: uuid.UUID) -> None:
    """Lets only one request at a time change the books of a club, until its transaction ends.

    :param db: Database session.
    :param books_id: The books.
    """
    held = db.info.setdefault(LOCKED, {})
    owner = held.get(books_id)
    # A savepoint that was rolled back gave its locks up, so only an open one still counts
    if owner is not None and owner.is_active:
        return
    account_id = account_of(db, books_id)
    lock_counter(db, account_id, QuotaMetric.STORAGE)
    # FOR NO KEY UPDATE: rows that merely refer to the account can still be added elsewhere
    db.execute(select(Account.id).where(Account.id == account_id).with_for_update(key_share=True))
    held[books_id] = db.get_nested_transaction() or db.get_transaction()


def lock_several(db: Session, books_ids: Collection[uuid.UUID]) -> None:
    """Locks some books, always in the same order.

    :param db: Database session.
    :param books_ids: The books.
    """
    # The lock is on the account, so its id gives the order
    books = AccountingBooks
    for books_id in db.scalars(
        select(books.id).where(books.id.in_(books_ids)).order_by(books.account_id, books.id)
    ).all():
        lock_books(db, books_id)


def clean_amount(
    value: Decimal, *, negative: bool = False, zero: bool = False, field: str = ""
) -> Decimal:
    """Checks an amount in euros.

    :param value: Amount as sent.
    :param negative: Whether it may be below zero.
    :param zero: Whether it may be zero.
    :param field: Form field a refusal names, empty for none.
    :return: The amount with two decimals.
    :raises AccountingError: When it is not allowed, too large or has fractions of a cent.
    """
    if not value.is_finite() or abs(value) > MAX_AMOUNT or value != value.quantize(CENT):
        raise AccountingError(_("Bitte gib einen Betrag in Euro und Cent ein."), field=field)
    if value == 0 and not zero:
        raise AccountingError(_("Der Betrag darf nicht 0 sein."), field=field)
    if value < 0 and not negative:
        raise AccountingError(
            _("Der Betrag ist immer positiv. Ob Geld kommt oder geht, sagt die Richtung."),
            field=field,
        )
    return value.quantize(CENT)


def clean_name(value: str, limit: int) -> str:
    """Checks the name of an object of the setup.

    :param value: Name as entered.
    :param limit: How long it may be.
    :return: The name without blanks around it.
    :raises AccountingError: When it is empty or too long.
    """
    value = value.strip()
    if not value:
        raise AccountingError(_("Bitte gib einen Namen ein."), field="name")
    if len(value) > limit:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit}, field="name"
        )
    return value


# ---- settings and VAT status ---------------------------------------------------------------


def settings_of(db: Session, books_id: uuid.UUID) -> AccountingSettings:
    """Reads the settings of the books and creates them with the defaults if needed.

    :param db: Database session.
    :param books_id: The books.
    :return: The settings, flushed.
    """
    row = db.get(AccountingSettings, books_id)
    if row is None:
        row = AccountingSettings(books_id=books_id)
        db.add(row)
        db.flush()
    return row


def locked_until(db: Session, books_id: uuid.UUID) -> date | None:
    """Tells up to which day the books are locked (#695).

    :param db: Database session.
    :param books_id: The books.
    :return: The last locked day, ``None`` while nothing is locked.
    """
    return db.scalar(
        select(AccountingSettings.locked_until).where(AccountingSettings.books_id == books_id)
    )


def check_unlocked(db: Session, books_id: uuid.UUID, day: date, field: str = "") -> None:
    """Refuses a day that is locked already.

    :param db: Database session.
    :param books_id: The books.
    :param day: Day something is to be entered on.
    :param field: Name of the form field with the day.
    :raises AccountingError: When the books are locked up to this day or a later one.
    """
    last = locked_until(db, books_id)
    if last is not None and day <= last:
        raise AccountingError(
            _("Bis zum %(day)s ist alles festgeschrieben. Bitte nimm ein späteres Datum.")
            % {"day": format_day(last)},
            409,
            field,
            api_code="closed",
        )


def vat_status_on(db: Session, books_id: uuid.UUID, day: date) -> VatStatus:
    """Finds the VAT status of the club on a day.

    :param db: Database session.
    :param books_id: The books.
    :param day: Day of the service, else of the document.
    :return: Status of the last period that has started, small business without any.
    """
    status = db.scalar(
        select(AccountingVatPeriod.status)
        .where(AccountingVatPeriod.books_id == books_id, AccountingVatPeriod.valid_from <= day)
        .order_by(AccountingVatPeriod.valid_from.desc())
        .limit(1)
    )
    return status or VatStatus.SMALL_BUSINESS


def set_vat_status(
    db: Session, books_id: uuid.UUID, status: VatStatus, valid_from: date
) -> AccountingVatPeriod:
    """Sets the VAT status from a day on; entries before that day keep theirs.

    The tax keys of locked entries rest on the status of their day, so it cannot change in a locked
    period, and every change goes to the audit log (#1059).

    :param db: Database session.
    :param books_id: The books.
    :param status: The new status.
    :param valid_from: First day it applies.
    :return: The period; the one that already started on this day is changed.
    :raises AccountingError: When the books are locked up to this day or a later one.
    """
    lock_books(db, books_id)
    period = db.scalar(
        select(AccountingVatPeriod).where(
            AccountingVatPeriod.books_id == books_id,
            AccountingVatPeriod.valid_from == valid_from,
        )
    )
    check_days(field_error, period, valid_from=valid_from)
    if period is not None and period.status == status:
        return period
    # Writing down what applies on that day anyway changes nothing for the entries
    if period is not None or status != vat_status_on(db, books_id, valid_from):
        check_unlocked(db, books_id, valid_from, "valid_from")
    before = period.status if period is not None else None
    if period is None:
        period = AccountingVatPeriod(books_id=books_id, valid_from=valid_from, status=status)
        db.add(period)
    period.status = status
    db.flush()
    _log_vat_status(db, books_id, valid_from, before, status)
    return period


def _log_vat_status(
    db: Session,
    books_id: uuid.UUID,
    valid_from: date,
    before: VatStatus | None,
    after: VatStatus | None,
) -> None:
    """Records a changed VAT status in the audit log.

    :param db: Database session with the books locked.
    :param books_id: The books.
    :param valid_from: First day the status applies.
    :param before: The status before, ``None`` for a new entry.
    :param after: The status now, ``None`` for a removed entry.
    """
    # Here, because the audit log takes the lock from this file
    from tutti.modules.buchhaltung import audit

    audit.log(
        db,
        books_id,
        "vat_status_changed",
        audit.BOOKS_KIND,
        None,
        "",
        {"valid_from": valid_from, "old": before, "new": after},
    )


def vat_periods(db: Session, books_id: uuid.UUID) -> list[AccountingVatPeriod]:
    """Lists the VAT statuses of the club.

    :param db: Database session.
    :param books_id: The books.
    :return: Periods, the newest first.
    """
    return list(
        db.scalars(
            select(AccountingVatPeriod)
            .where(AccountingVatPeriod.books_id == books_id)
            .order_by(AccountingVatPeriod.valid_from.desc())
        )
    )


def delete_vat_period(db: Session, books_id: uuid.UUID, period_id: uuid.UUID) -> None:
    """Removes a VAT status entered by mistake; the one before it goes on.

    :param db: Database session.
    :param books_id: The books.
    :param period_id: Id of the period.
    :raises UnknownObjectError: When the club has no such period.
    :raises AccountingError: When the books are locked up to its first day or a later one.
    """
    lock_books(db, books_id)
    period = db.get(AccountingVatPeriod, period_id)
    if period is None or period.books_id != books_id:
        raise UnknownObjectError
    check_unlocked(db, books_id, period.valid_from)
    db.delete(period)
    db.flush()
    _log_vat_status(db, books_id, period.valid_from, period.status, None)


def misfit(books_id: uuid.UUID) -> ColumnElement[bool]:
    """Builds the condition that the tax key of a line does not fit the VAT status of its day.

    :param books_id: The books.
    :return: Condition on ``AccountingEntryLine`` joined with ``AccountingEntry``.
    """
    day = func.coalesce(
        AccountingEntry.service_date, AccountingEntry.document_date, AccountingEntry.booked_on
    )
    status = func.coalesce(
        select(AccountingVatPeriod.status)
        .where(AccountingVatPeriod.books_id == books_id, AccountingVatPeriod.valid_from <= day)
        .order_by(AccountingVatPeriod.valid_from.desc())
        .limit(1)
        .correlate(AccountingEntry)
        .scalar_subquery(),
        VatStatus.SMALL_BUSINESS.value,
    )
    return or_(
        *(
            and_(status == each.value, AccountingEntryLine.tax_key == key)
            for each in VatStatus
            for key, rule in RULES.items()
            if each not in rule.statuses
        )
    )


def entries_against_status(db: Session, books_id: uuid.UUID) -> int:
    """Counts the entries whose tax key does not fit the VAT status of their day.

    A new status only applies to entries from its day on, but some of them may be entered already.
    They stay as they are, the page asks to look at them.

    :param db: Database session.
    :param books_id: The books.
    :return: How many entries have to be looked at.
    """
    return (
        db.scalar(
            select(func.count(distinct(AccountingEntry.id)))
            .join(AccountingEntryLine, AccountingEntryLine.entry_id == AccountingEntry.id)
            .where(AccountingEntry.books_id == books_id, misfit(books_id))
        )
        or 0
    )


# ---- general settings ----------------------------------------------------------------------

# Longest text of each field, as the columns hold it
TEXT_LIMITS = {
    "tax_number": 30,
    "tax_office": 100,
    # The blank sheet for expenses on paper (#1429), both may have several lines
    "expense_sheet_note": 1000,
    "expense_sheet_footer": 1000,
}
# Digits of the numbers the tax adviser has with DATEV
DATEV_NUMBERS = {"datev_consultant_number": (4, 7), "datev_client_number": (1, 5)}
MIN_NUMBER_LENGTH, MAX_NUMBER_LENGTH = 4, 8


def update_settings(
    db: Session, books_id: uuid.UUID, changes: Mapping[str, Any]
) -> AccountingSettings:
    """Changes the general settings of the books.

    :param db: Database session.
    :param books_id: The books.
    :param changes: New values by column name; what is left out stays.
    :return: The settings, flushed.
    :raises AccountingError: For a bad value, or another length of the account numbers while there
        are ledger accounts.
    """
    lock_books(db, books_id)
    settings = settings_of(db, books_id)
    values = dict(changes)
    for name, limit in TEXT_LIMITS.items():
        if name in values:
            values[name] = tidy_text(values[name]).strip()
            if len(values[name]) > limit:
                raise AccountingError(
                    _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit},
                    field=name,
                )
    for name, (shortest, longest) in DATEV_NUMBERS.items():
        if name in values:
            values[name] = values[name].strip()
            if values[name] and not re.fullmatch(
                rf"[1-9][0-9]{{{shortest - 1},{longest - 1}}}", values[name]
            ):
                raise AccountingError(
                    _("Die Nummer besteht aus %(min)s bis %(max)s Ziffern und beginnt nicht mit 0.")
                    % {"min": shortest, "max": longest},
                    field=name,
                )
    month = values.get("fiscal_year_start_month", settings.fiscal_year_start_month)
    if not 1 <= month <= 12:
        raise AccountingError(_("Bitte wähle einen Monat."), field="fiscal_year_start_month")
    length = values.get("account_number_length", settings.account_number_length)
    if length != settings.account_number_length:
        if not MIN_NUMBER_LENGTH <= length <= MAX_NUMBER_LENGTH:
            raise AccountingError(
                _("Kontonummern haben %(min)s bis %(max)s Ziffern.")
                % {"min": MIN_NUMBER_LENGTH, "max": MAX_NUMBER_LENGTH},
                field="account_number_length",
            )
        if db.scalar(
            select(AccountingLedgerAccount.id)
            .where(AccountingLedgerAccount.books_id == books_id)
            .limit(1)
        ):
            raise AccountingError(
                _(
                    "Die Länge der Kontonummern lässt sich nur ändern, solange es keine "
                    "Sachkonten gibt."
                ),
                409,
                "account_number_length",
            )
    if values.get("second_approval_from") is not None:
        values["second_approval_from"] = clean_amount(
            values["second_approval_from"], field="second_approval_from"
        )
    before = settings.second_approval_from
    for name, value in values.items():
        setattr(settings, name, value)
    db.flush()
    if settings.second_approval_from != before:
        # Here, because the audit log takes the lock from this file
        from tutti.modules.buchhaltung import audit

        # A control of the club: turning it off for a moment has to stay visible (#699)
        audit.log(
            db,
            books_id,
            "second_approval_changed",
            audit.BOOKS_KIND,
            None,
            "",
            {"old": before, "new": settings.second_approval_from},
        )
    return settings
