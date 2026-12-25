# SPDX-License-Identifier: AGPL-3.0-or-later
"""Donations (#700): money, things and expenses somebody does not want back.

- **Money** belongs to an entry of the books, because only money that came in can be confirmed. It
  is entered from a transaction of the bank, which books it at once (``donate_transaction``), from
  an entry that exists, or without one, to be linked later. One entry may hold several donations.
- **A thing** never moves money, so it has no entry. Its value and how it was found are the
  responsibility of the club, the receipt prints both.
- **An expense waiver** comes from an approved claim whose member does without the money (#699,
  ``donate_claim``), or is entered by hand, for example for a waived fee.

A donation that is confirmed cannot be changed or deleted, only its entry may be exchanged when that
was corrected. Issuing is in ``donation_receipts.py``. Nothing here commits.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, extract, func, or_, select
from sqlalchemy.orm import Session, joinedload

from tutti.clock import to_local, today
from tutti.date_limits import any_day, check_days
from tutti.history.service import record_event
from tutti.i18n import _, format_day, format_money
from tutti.models import (
    AccountingDocument,
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonationReceiptItem,
    AccountingDonor,
    AccountingEntry,
    AccountingEntryLine,
    AccountingExpenseClaim,
    AccountingLedgerAccount,
    BankTransactionStatus,
    DonationKind,
    DonationOrigin,
    EntryDirection,
    EntryStatus,
    Group,
    LedgerKind,
    User,
)
from tutti.modules.buchhaltung import bank_matching, entries
from tutti.modules.buchhaltung.amount_search import amount_conditions
from tutti.modules.buchhaltung.donors import donor_of_user, find_donor
from tutti.modules.buchhaltung.entries import EntryValues, LineValues
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.history import DONATION_KIND
from tutti.modules.buchhaltung.setup import clean_amount, lock_books
from tutti.modules.buchhaltung.tax import tax_values

PAGE_SIZE = 50
ZERO = Decimal("0.00")
# Receipts for a year are issued in the first months of the next one (#1127)
LAST_MONTH_FOR_LAST_YEAR = 3
# Longest texts; the names are those of ``AccountingDonation``
TEXT_LIMITS = {
    "purpose": 200,
    "description": 300,
    "age": 100,
    "condition": 100,
    "valuation": 300,
}
# Only a thing has these
IN_KIND_FIELDS = (
    "description",
    "age",
    "condition",
    "purchase_price",
    "origin",
    "valuation",
    "document_id",
)
# Ledger account of the shipped chart for money that gets a receipt, the first suggestion
USUAL_LEDGER = "40450"


@dataclass(frozen=True)
class DonationValues:
    """What a user enters for a donation; the names are those of ``AccountingDonation``."""

    donor_id: uuid.UUID
    kind: DonationKind
    amount: Decimal
    donated_on: date
    purpose: str = ""
    entry_id: uuid.UUID | None = None
    description: str = ""
    age: str = ""
    condition: str = ""
    purchase_price: Decimal | None = None
    origin: DonationOrigin | None = None
    valuation: str = ""
    document_id: uuid.UUID | None = None


class DonationState(StrEnum):
    """What still has to happen with a donation."""

    # Money without a booked entry
    UNBOOKED = "unbooked"
    OPEN = "open"
    CONFIRMED = "confirmed"
    # Confirmed, but its entry was reversed since
    REVERSED = "reversed"


@dataclass(frozen=True)
class DonationRow:
    """A donation with its receipts.

    :param donation: The donation, with donor, entry and claim.
    :param receipt: The valid receipt, ``None`` without one.
    :param receipts: All receipts, also cancelled ones, the newest first.
    :param booked: Whether the money is booked; true for anything but money.
    """

    donation: AccountingDonation
    receipt: AccountingDonationReceipt | None
    receipts: Sequence[AccountingDonationReceipt]
    booked: bool

    @property
    def state(self) -> DonationState:
        """Says what still has to happen.

        :return: The state.
        """
        if self.receipt is not None:
            return DonationState.CONFIRMED if self.booked else DonationState.REVERSED
        return DonationState.OPEN if self.booked else DonationState.UNBOOKED

    @property
    def simplified(self) -> bool:
        """Tells whether the donor needs no receipt for the tax office (§ 50 Abs. 4 EStDV).

        :return: Whether a transfer slip is enough: money up to the limit of its year.
        """
        return (
            self.donation.kind == DonationKind.MONEY
            and self.donation.amount
            <= tax_values(self.donation.donated_on.year).simplified_donation_limit
        )


@dataclass(frozen=True)
class DonationPage:
    """One page of the donations.

    :param rows: Donations, the newest first.
    :param total: Number of matching donations.
    :param amount: Their sum.
    :param page: Number of the page, from 1.
    :param pages: Number of pages, at least 1.
    """

    rows: Sequence[DonationRow]
    total: int
    amount: Decimal
    page: int
    pages: int


# ---- read ----------------------------------------------------------------------------------


def receipt_label() -> ColumnElement[str]:
    """Builds the name of a receipt the way ``AccountingDonationReceipt.label`` does.

    :return: For example ``ZB-2026-0001``.
    """
    receipt = AccountingDonationReceipt
    return func.concat("ZB-", receipt.year, "-", func.to_char(receipt.number, "FM0000"))


def confirmed(*also: ColumnElement[bool]) -> ColumnElement[bool]:
    """Builds the condition that a donation has a valid receipt.

    :param also: What else the receipt has to meet.
    :return: Condition on ``AccountingDonation``.
    """
    item, receipt = AccountingDonationReceiptItem, AccountingDonationReceipt
    return (
        exists()
        .where(
            item.donation_id == AccountingDonation.id,
            receipt.id == item.receipt_id,
            receipt.cancelled_at.is_(None),
            *also,
        )
        .correlate(AccountingDonation)
    )


def booked() -> ColumnElement[bool]:
    """Builds the condition that nothing is missing in the books.

    :return: Condition on ``AccountingDonation``: no money, or its entry is booked and stands.
    """
    entry, reversal = AccountingEntry, AccountingEntry.__table__.alias("reversal")
    stands = (
        exists()
        .where(
            entry.id == AccountingDonation.entry_id,
            entry.status == EntryStatus.BOOKED,
            ~exists().where(reversal.c.reversal_of_id == entry.id).correlate(entry),
        )
        .correlate(AccountingDonation)
    )
    return or_(AccountingDonation.kind != DonationKind.MONEY, stands)


def _rows(db: Session, donations: Sequence[AccountingDonation]) -> list[DonationRow]:
    """Adds the receipts to donations with a query each.

    :param db: Database session.
    :param donations: The donations.
    :return: The rows in the same order.
    """
    ids = [row.id for row in donations]
    item, receipt = AccountingDonationReceiptItem, AccountingDonationReceipt
    found: dict[uuid.UUID, list[AccountingDonationReceipt]] = {}
    for donation_id, row in db.execute(
        select(item.donation_id, receipt)
        .join(receipt, receipt.id == item.receipt_id)
        .where(item.donation_id.in_(ids))
        .order_by(receipt.created_at.desc(), receipt.id)
    ).tuples():
        found.setdefault(donation_id, []).append(row)
    standing = set(
        db.scalars(select(AccountingDonation.id).where(AccountingDonation.id.in_(ids), booked()))
    )
    return [
        DonationRow(
            donation,
            next(
                (row for row in found.get(donation.id, ()) if row.cancelled_at is None),
                None,
            ),
            found.get(donation.id, ()),
            donation.id in standing,
        )
        for donation in donations
    ]


def _loaded() -> tuple[Any, ...]:
    """Lists what a page shows of a donation, loaded with it.

    :return: Options for the query.
    """
    donation = AccountingDonation
    return (
        joinedload(donation.donor),
        joinedload(donation.entry).joinedload(AccountingEntry.fiscal_year),
        joinedload(donation.claim),
        joinedload(donation.document),
    )


def of_year(year: int) -> ColumnElement[bool]:
    """Builds the condition for a calendar year; receipts follow it, not the fiscal year.

    :param year: The year.
    :return: Condition on ``AccountingDonation``.
    """
    return and_(
        AccountingDonation.donated_on >= date(year, 1, 1),
        AccountingDonation.donated_on <= date(year, 12, 31),
    )


def list_donations(
    db: Session,
    account_id: uuid.UUID,
    *,
    year: int | None = None,
    state: DonationState | None = None,
    kind: DonationKind | None = None,
    donor_id: uuid.UUID | None = None,
    entry_id: uuid.UUID | None = None,
    text: str = "",
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> DonationPage:
    """Lists the donations of the club.

    :param db: Database session.
    :param account_id: The account.
    :param year: Only this calendar year.
    :param state: Only donations in this state.
    :param kind: Only this kind.
    :param donor_id: Only those of a donor.
    :param entry_id: Only those of an entry.
    :param text: Part of the donor's name, the purpose or the description, the number of the
        receipt or an amount, also a rough one (``~50``).
    :param page: Page from 1; beyond the last the last is returned.
    :param page_size: Donations per page.
    :return: The page with the sum of all matching donations.
    """
    donation, donor = AccountingDonation, AccountingDonor
    conditions = [donation.account_id == account_id]
    if year is not None:
        conditions.append(of_year(year))
    if state is not None:
        has_receipt = state in (DonationState.CONFIRMED, DonationState.REVERSED)
        is_booked = state in (DonationState.CONFIRMED, DonationState.OPEN)
        conditions += [
            confirmed() if has_receipt else ~confirmed(),
            booked() if is_booked else ~booked(),
        ]
    for column, value in (
        (donation.kind, kind),
        (donation.donor_id, donor_id),
        (donation.entry_id, entry_id),
    ):
        if value is not None:
            conditions.append(column == value)
    if text := text.strip():
        conditions.append(
            or_(
                *(
                    column.icontains(text, autoescape=True)
                    for column in (donor.name, donation.purpose, donation.description)
                ),
                confirmed(receipt_label().icontains(text, autoescape=True)),
                *amount_conditions(text, donation.amount),
            )
        )
    total, amount = db.execute(
        select(func.count(), func.coalesce(func.sum(donation.amount), Decimal("0.00")))
        .join(donor, donor.id == donation.donor_id)
        .where(*conditions)
    ).one()
    pages = max(1, -(-total // page_size))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(donation)
        .join(donor, donor.id == donation.donor_id)
        .where(*conditions)
        .options(*_loaded())
        .order_by(donation.donated_on.desc(), donation.created_at.desc(), donation.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return DonationPage(_rows(db, rows), total, Decimal(amount), page, pages)


def load_rows(db: Session, donation_ids: Collection[uuid.UUID]) -> list[DonationRow]:
    """Loads donations by their ids for issuing receipts.

    :param db: Database session with the books locked.
    :param donation_ids: Ids of donations of the club.
    :return: The donations, freshly read, by day.
    """
    donation = AccountingDonation
    rows = db.scalars(
        select(donation)
        .where(donation.id.in_(donation_ids))
        .options(*_loaded())
        .order_by(donation.donated_on, donation.id)
        .execution_options(populate_existing=True)
    ).all()
    return _rows(db, rows)


def years(db: Session, account_id: uuid.UUID) -> list[int]:
    """Lists the calendar years with donations.

    :param db: Database session.
    :param account_id: The account.
    :return: Years, the newest first, always with the current one.
    """
    found = db.scalars(
        select(extract("year", AccountingDonation.donated_on))
        .where(AccountingDonation.account_id == account_id)
        .distinct()
    )
    return sorted({today().year, *(int(year) for year in found)}, reverse=True)


def usual_year(db: Session, account_id: uuid.UUID) -> int:
    """Chooses the year the pages of the donations open with (#1127).

    A donation whose entry is missing or reversed counts as open too: the list of donations asks
    for it, and it needs its receipt after that.

    :param db: Database session.
    :param account_id: The account.
    :return: Last year until the end of March while one of its donations has no valid receipt,
        else the current year.
    """
    now = today()
    open_donation = select(AccountingDonation.id).where(
        AccountingDonation.account_id == account_id, of_year(now.year - 1), ~confirmed()
    )
    if now.month <= LAST_MONTH_FOR_LAST_YEAR and db.scalar(open_donation.limit(1)):
        return now.year - 1
    return now.year


def find_donation(db: Session, account_id: uuid.UUID, donation_id: uuid.UUID) -> DonationRow:
    """Loads a donation of the club.

    :param db: Database session.
    :param account_id: The account.
    :param donation_id: Its id.
    :return: The donation, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    """
    donation = db.scalar(
        select(AccountingDonation)
        .where(AccountingDonation.id == donation_id, AccountingDonation.account_id == account_id)
        .options(*_loaded())
        .execution_options(populate_existing=True)
    )
    if donation is None:
        raise UnknownObjectError
    return _rows(db, [donation])[0]


# ---- checks --------------------------------------------------------------------------------


def _given_by(db: Session, entry_id: uuid.UUID, without: uuid.UUID | None = None) -> Decimal:
    """Sums what is entered as donated with an entry.

    :param db: Database session.
    :param entry_id: The entry.
    :param without: A donation that does not count.
    :return: The sum.
    """
    donation = AccountingDonation
    conditions = [donation.entry_id == entry_id]
    if without is not None:
        conditions.append(donation.id != without)
    return db.scalar(select(func.sum(donation.amount)).where(*conditions)) or ZERO


def free_amount(db: Session, entry: AccountingEntry) -> Decimal:
    """Tells how much of an entry is no donation yet.

    :param db: Database session.
    :param entry: The entry.
    :return: The rest, zero for an entry that cannot hold a donation.
    """
    if not takes_donations(db, entry):
        return ZERO
    return max(entry.amount - _given_by(db, entry.id), ZERO)


def takes_donations(db: Session, entry: AccountingEntry) -> bool:
    """Tells whether money of an entry can be a donation.

    :param db: Database session.
    :param entry: The entry.
    :return: Whether it is income that was not taken back.
    """
    return (
        entry.direction == EntryDirection.IN
        and entry.reversal_of_id is None
        and entries.reversed_by(db, entry) is None
    )


def _for_donations() -> ColumnElement[bool]:
    """Builds the condition for ledger accounts donations are booked on.

    :return: Condition on ``AccountingLedgerAccount``.
    """
    ledger = AccountingLedgerAccount
    return or_(ledger.name.icontains("spende"), ledger.number == USUAL_LEDGER)


def suits(db: Session, entry: AccountingEntry) -> bool:
    """Tells whether the page of an entry offers to enter a donation.

    :param db: Database session.
    :param entry: The entry.
    :return: Whether it is booked on an account for donations and some of it is no donation yet.
    """
    line, ledger = AccountingEntryLine, AccountingLedgerAccount
    return bool(free_amount(db, entry)) and bool(
        db.scalar(
            select(
                exists()
                .where(line.entry_id == entry.id, ledger.id == line.ledger_account_id)
                .where(_for_donations())
            )
        )
    )


def _check_entry(
    db: Session,
    account_id: uuid.UUID,
    entry_id: uuid.UUID,
    amount: Decimal,
    donated_on: date,
    donation: AccountingDonation | None,
) -> AccountingEntry:
    """Checks the entry money came in with.

    Money of another year is a slip (``entries.fits_donation``), and the club is liable for a
    confirmation of the wrong year. The entry that corrects a reversed one is always right.

    :param db: Database session with the books locked.
    :param account_id: The account.
    :param entry_id: Id of the entry.
    :param amount: Amount of the donation.
    :param donated_on: Day of the donation.
    :param donation: The donation as it is, ``None`` for a new one.
    :return: The entry.
    :raises AccountingError: When it is no income of the club, holds too little or came in at
        another time.
    """
    entry = db.get(AccountingEntry, entry_id, populate_existing=True)
    if entry is None or entry.account_id != account_id or not takes_donations(db, entry):
        raise AccountingError(
            _("Bitte wähle eine Einnahme, die nicht storniert ist."), field="entry_id"
        )
    rest = entry.amount - _given_by(db, entry.id, donation.id if donation else None)
    if amount > rest:
        raise AccountingError(
            _("Von dieser Buchung sind nur noch %(rest)s frei.") % {"rest": format_money(rest)},
            field="amount",
        )
    before = donation.entry if donation is not None else None
    corrects = before is not None and entries.reversed_by(db, before) is not None
    if not corrects and not entries.fits_donation(entry, donated_on):
        raise AccountingError(
            _(
                "Das Geld kam am %(day)s, die Spende liegt in einem anderen Jahr. Bitte prüfe das "
                "Datum der Spende."
            )
            % {"day": format_day(entry.booked_on)},
            field="donated_on",
        )
    return entry


def _checked(
    db: Session,
    account_id: uuid.UUID,
    values: DonationValues,
    donation: AccountingDonation | None = None,
) -> dict[str, Any]:
    """Checks what was entered, apart from the entry.

    :param db: Database session.
    :param account_id: The account.
    :param values: The values as entered.
    :param donation: The donation being changed, ``None`` for a new one.
    :return: Values by column; what a kind does not have is empty.
    :raises AccountingError: For a bad value; it names the field.
    """
    found: dict[str, Any] = {name: getattr(values, name) for name in vars(values)}
    for name, limit in TEXT_LIMITS.items():
        found[name] = " ".join(found[name].split())
        if len(found[name]) > limit:
            raise AccountingError(
                _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit},
                field=name,
            )
    for name in ("amount", "purchase_price"):
        if found[name] is not None:
            try:
                found[name] = clean_amount(found[name])
            except AccountingError as error:
                raise AccountingError(str(error), field=name) from error
    if values.donated_on > today():
        raise AccountingError(_("Das Datum liegt in der Zukunft."), field="donated_on")
    check_days(field_error, donation, donated_on=values.donated_on)
    try:
        find_donor(db, account_id, values.donor_id)
    except UnknownObjectError as error:
        raise AccountingError(_("Bitte wähle einen Spender aus."), field="donor_id") from error
    if values.kind != DonationKind.MONEY:
        found["entry_id"] = None
    if values.kind != DonationKind.IN_KIND:
        found.update(dict.fromkeys(("purchase_price", "origin", "document_id")))
        found.update(dict.fromkeys(("description", "age", "condition", "valuation"), ""))
        return found
    for name, message in (
        ("description", _("Bitte beschreibe die Sache genau.")),
        ("condition", _("Bitte gib den Zustand an.")),
        ("origin", _("Bitte gib an, woher die Sache stammt.")),
    ):
        if not found[name]:
            raise AccountingError(message, field=name)
    if values.origin != DonationOrigin.BUSINESS and not found["valuation"]:
        raise AccountingError(_("Bitte gib an, wie der Wert ermittelt wurde."), field="valuation")
    if values.document_id is not None:
        document = db.get(AccountingDocument, values.document_id)
        if document is None or document.account_id != account_id:
            raise AccountingError(_("Diesen Beleg gibt es nicht."), field="document_id")
    return found


# ---- change --------------------------------------------------------------------------------


def _shown(donation: AccountingDonation) -> dict[str, Any]:
    """Reads what the history compares.

    :param donation: The donation.
    :return: Values by name.
    """
    return {
        "donor": donation.donor.name,
        "kind": donation.kind,
        "amount": donation.amount,
        "donated_on": donation.donated_on,
        "purpose": donation.purpose,
        "entry": (donation.entry.display_number or _("Entwurf")) if donation.entry else "",
        **{name: getattr(donation, name) for name in IN_KIND_FIELDS[:-1]},
        "document": donation.document.filename if donation.document else "",
    }


def record(
    db: Session,
    group: Group,
    donation: AccountingDonation,
    event: str,
    data: Mapping[str, Any] | None = None,
) -> None:
    """Writes an event into the history of a donation.

    :param db: Database session.
    :param group: Leading group.
    :param donation: The donation.
    :param event: What happened.
    :param data: Details.
    """
    record_event(
        db,
        group_id=group.id,
        kind=DONATION_KIND,
        object_id=donation.id,
        event=event,
        data=dict(data or {}),
    )


def create_donation(
    db: Session, group: Group, values: DonationValues, user: User | None = None
) -> AccountingDonation:
    """Enters a donation.

    :param db: Database session.
    :param group: Leading group.
    :param values: What was entered.
    :param user: Who enters it.
    :return: The donation, flushed.
    :raises AccountingError: For a bad value or an entry that does not hold enough.
    """
    lock_books(db, group.account_id)
    checked = _checked(db, group.account_id, values)
    if checked["entry_id"] is not None:
        _check_entry(
            db,
            group.account_id,
            checked["entry_id"],
            checked["amount"],
            checked["donated_on"],
            None,
        )
    return _add(db, group, checked, user)


def _add(
    db: Session,
    group: Group,
    checked: Mapping[str, Any],
    user: User | None,
    claim_id: uuid.UUID | None = None,
) -> AccountingDonation:
    """Saves a checked donation and records it.

    :param db: Database session.
    :param group: Leading group.
    :param checked: Values by column.
    :param user: Who enters it.
    :param claim_id: Expense claim it comes from.
    :return: The donation, flushed.
    """
    donation = AccountingDonation(
        id=uuid.uuid4(),
        account_id=group.account_id,
        claim_id=claim_id,
        created_by_id=user.id if user else None,
        **checked,
    )
    db.add(donation)
    db.flush()
    record(db, group, donation, "created", {"amount": donation.amount, "name": donation.donor.name})
    db.flush()
    return donation


def lock_donation(
    db: Session, account_id: uuid.UUID, donation_id: uuid.UUID, version: int | None = None
) -> DonationRow:
    """Locks the books and loads a donation for a change.

    :param db: Database session.
    :param account_id: The account.
    :param donation_id: Its id.
    :param version: Change number the page showed.
    :return: The donation, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it was changed meanwhile.
    """
    lock_books(db, account_id)
    row = find_donation(db, account_id, donation_id)
    if version is not None and version != row.donation.change_seq:
        raise AccountingError(
            _("Die Spende hat sich inzwischen geändert. Bitte sieh sie dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
    return row


def update_donation(
    db: Session,
    group: Group,
    donation_id: uuid.UUID,
    values: DonationValues,
    version: int | None = None,
) -> AccountingDonation:
    """Changes a donation without a valid receipt.

    :param db: Database session.
    :param group: Leading group.
    :param donation_id: Its id.
    :param values: All values, also the unchanged ones; what comes from an expense claim keeps its
        kind and amount.
    :param version: Change number the page showed.
    :return: The donation, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad value or while a receipt confirms it.
    """
    row = lock_donation(db, group.account_id, donation_id, version)
    donation = row.donation
    if row.receipt is not None:
        raise AccountingError(
            _("Die Spende ist mit %(receipt)s bestätigt. Storniere zuerst die Bestätigung.")
            % {"receipt": row.receipt.label},
            409,
        )
    checked = _checked(db, group.account_id, values, donation)
    if donation.claim_id is not None and (
        checked["kind"] != donation.kind or checked["amount"] != donation.amount
    ):
        raise AccountingError(
            _("Art und Betrag kommen aus der Auslage und lassen sich hier nicht ändern."),
            409,
            "amount",
        )
    if checked["entry_id"] is not None:
        _check_entry(
            db,
            group.account_id,
            checked["entry_id"],
            checked["amount"],
            checked["donated_on"],
            donation,
        )
    _write(db, group, donation, checked)
    return donation


def _write(
    db: Session, group: Group, donation: AccountingDonation, checked: Mapping[str, Any]
) -> None:
    """Writes checked values into a donation and records what changed.

    :param db: Database session.
    :param group: Leading group.
    :param donation: The donation, with its relations.
    :param checked: Values by column.
    """
    before = _shown(donation)
    for name, value in checked.items():
        setattr(donation, name, value)
    db.flush()
    db.refresh(donation, ["donor", "entry", "document"])
    after = _shown(donation)
    changes = {name: [before[name], after[name]] for name in after if before[name] != after[name]}
    if changes:
        record(db, group, donation, "updated", {"changes": changes})
        db.flush()


def link_entry(
    db: Session,
    group: Group,
    donation_id: uuid.UUID,
    entry_id: uuid.UUID | None,
    version: int | None = None,
) -> AccountingDonation:
    """Exchanges the entry of money, also after it was confirmed: an entry can be corrected.

    :param db: Database session.
    :param group: Leading group.
    :param donation_id: The donation.
    :param entry_id: The entry the money came in with; ``None`` removes it, which a confirmed
        donation refuses.
    :param version: Change number the page showed.
    :return: The donation, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is no money or the entry does not fit.
    """
    row = lock_donation(db, group.account_id, donation_id, version)
    donation = row.donation
    if donation.kind != DonationKind.MONEY:
        raise AccountingError(_("Nur eine Geldspende gehört zu einer Buchung."), 409, "entry_id")
    if entry_id is None and row.receipt is not None:
        raise AccountingError(_("Bitte wähle eine Buchung aus der Liste."), field="entry_id")
    if entry_id is not None:
        _check_entry(db, group.account_id, entry_id, donation.amount, donation.donated_on, donation)
    _write(db, group, donation, {"entry_id": entry_id})
    return donation


def delete_donation(
    db: Session, group: Group, donation_id: uuid.UUID, version: int | None = None
) -> None:
    """Deletes a donation that was never confirmed; its entry stays.

    :param db: Database session.
    :param group: Leading group.
    :param donation_id: Its id.
    :param version: Change number the page showed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When there is a receipt, also a cancelled one.
    """
    row = lock_donation(db, group.account_id, donation_id, version)
    if row.receipts:
        raise AccountingError(
            _(
                "Zu dieser Spende gibt es eine Zuwendungsbestätigung. Der Verein muss beides "
                "aufbewahren."
            ),
            409,
            api_code="in_use",
        )
    record(
        db,
        group,
        row.donation,
        "deleted",
        {"amount": row.donation.amount, "name": row.donation.donor.name},
    )
    db.delete(row.donation)
    db.flush()


# ---- where donations come from -------------------------------------------------------------


def linkable_entries(
    db: Session, account_id: uuid.UUID, donation: AccountingDonation | None = None
) -> Sequence[AccountingEntry]:
    """Lists the entries a donation of money can belong to.

    :param db: Database session.
    :param account_id: The account.
    :param donation: The donation to link; its own entry is always in the list.
    :return: Income with free money on an account for donations or near the day, the newest first.
    """
    entry, line, ledger = AccountingEntry, AccountingEntryLine, AccountingLedgerAccount
    reversal = AccountingEntry.__table__.alias("reversal")
    given = (
        select(func.coalesce(func.sum(AccountingDonation.amount), Decimal("0.00")))
        .where(
            AccountingDonation.entry_id == entry.id,
            *((AccountingDonation.id != donation.id,) if donation else ()),
        )
        .correlate(entry)
        .scalar_subquery()
    )
    wanted = donation.amount if donation is not None else Decimal("0.01")
    fits = [
        entry.amount - given >= wanted,
        exists()
        .where(line.entry_id == entry.id, ledger.id == line.ledger_account_id)
        .where(_for_donations())
        .correlate(entry),
    ]
    own = entry.id == donation.entry_id if donation and donation.entry_id else None
    return db.scalars(
        select(entry)
        .where(
            entry.account_id == account_id,
            entry.direction == EntryDirection.IN,
            entry.reversal_of_id.is_(None),
            ~exists().where(reversal.c.reversal_of_id == entry.id).correlate(entry),
            and_(*fits) if own is None else or_(own, and_(*fits)),
        )
        .options(joinedload(entry.fiscal_year))
        .order_by(entry.booked_on.desc(), entry.id)
        .limit(200)
    ).all()


def income_ledgers(db: Session, account_id: uuid.UUID) -> Sequence[AccountingLedgerAccount]:
    """Lists the ledger accounts donated money can be booked on.

    :param db: Database session.
    :param account_id: The account.
    :return: Accounts for income by number.
    """
    ledger = AccountingLedgerAccount
    return db.scalars(
        select(ledger)
        .where(
            ledger.account_id == account_id,
            ledger.kind == LedgerKind.INCOME,
            ledger.archived.is_(False),
        )
        .order_by(ledger.number)
    ).all()


def usual_ledger(db: Session, account_id: uuid.UUID) -> uuid.UUID | None:
    """Suggests the ledger account for donated money.

    :param db: Database session.
    :param account_id: The account.
    :return: The one the last donation was booked on, else the one of the shipped chart.
    """
    ledger, line, donation = AccountingLedgerAccount, AccountingEntryLine, AccountingDonation
    usable = (
        ledger.account_id == account_id,
        ledger.kind == LedgerKind.INCOME,
        ledger.archived.is_(False),
    )
    last = db.scalar(
        select(ledger.id)
        .join(line, line.ledger_account_id == ledger.id)
        .join(donation, donation.entry_id == line.entry_id)
        .where(*usable)
        .order_by(donation.created_at.desc(), line.position)
        .limit(1)
    )
    return last or db.scalar(select(ledger.id).where(*usable, ledger.number == USUAL_LEDGER))


# The entry of a donation has a single line: its values by the names the entry gives them. A sphere
# is missing when the ledger account has none, so another account is the way out
LINE_FIELDS = {
    "lines.0.ledger_account_id": "ledger_account_id",
    "lines.0.cost_center_id": "cost_center_id",
    "lines.0.sphere": "ledger_account_id",
}


@any_day()
def donate_transaction(
    db: Session,
    group: Group,
    transaction_id: uuid.UUID,
    donor_id: uuid.UUID,
    purpose: str,
    ledger_account_id: uuid.UUID,
    cost_center_id: uuid.UUID | None = None,
    user: User | None = None,
    *,
    book: bool = True,
) -> AccountingDonation:
    """Books a credit of the bank as a donation: entry, assignment and donation in one step.

    The day is the one of the statement, nobody enters it here, so it is taken as it is.

    :param db: Database session.
    :param group: Leading group.
    :param transaction_id: Open transaction of the bank, money that came in.
    :param donor_id: Who gave it.
    :param purpose: What it is for, may be empty.
    :param ledger_account_id: Ledger account for the income.
    :param cost_center_id: Cost center.
    :param user: Who enters it.
    :param book: ``False`` leaves the entry a draft: an assistant never books without one (#707),
        and the donation cannot be confirmed before somebody booked it.
    :return: The donation, flushed.
    :raises UnknownObjectError: When the club has no such transaction.
    :raises AccountingError: When it is assigned already, no credit, or cannot be booked.
    """
    account_id = group.account_id
    lock_books(db, account_id)
    transaction = bank_matching.find_transaction(db, account_id, transaction_id)
    if transaction.status != BankTransactionStatus.OPEN:
        raise AccountingError(
            _("Dieser Umsatz ist schon zugeordnet."), 409, api_code="already_done"
        )
    if transaction.amount <= 0:
        raise AccountingError(_("Nur ein Geldeingang kann eine Spende sein."), 409)
    checked = _checked(
        db,
        account_id,
        DonationValues(
            donor_id, DonationKind.MONEY, transaction.amount, transaction.booked_on, purpose
        ),
    )
    donor = find_donor(db, account_id, donor_id).donor
    text = _("Spende von %(name)s") % {"name": donor.name}
    entry = bank_matching.create_entry(
        db,
        group,
        EntryValues(
            booked_on=transaction.booked_on,
            direction=EntryDirection.IN,
            amount=transaction.amount,
            money_account_id=transaction.money_account_id,
            counterparty=donor.name[: entries.TEXT_LIMITS["counterparty"]],
            text=(f"{text}: {checked['purpose']}" if checked["purpose"] else text)[
                : entries.TEXT_LIMITS["text"]
            ],
            no_document_reason=_("Spende laut Kontoauszug"),
            lines=[
                LineValues(ledger_account_id, transaction.amount, cost_center_id=cost_center_id)
            ],
        ),
        user,
        transaction_ids=[transaction.id],
    )
    if book:
        entries.book_entry(db, group, entry, user)
    return _add(db, group, {**checked, "entry_id": entry.id}, user)


def donate_claim(
    db: Session, group: Group, claim: AccountingExpenseClaim, user: User | None = None
) -> AccountingDonation | None:
    """Makes a donation of an approved claim whose member does without the money.

    The day of the donation is the one the claim was handed in, because the member gave the money
    up with it; the treasurer may correct it.

    :param db: Database session with the member (``donors.hold_member``) and the books locked.
    :param group: Leading group.
    :param claim: The claim.
    :param user: Who approved it last.
    :return: The donation, flushed; ``None`` when the member is gone.
    """
    member = db.get(User, claim.user_id) if claim.user_id else None
    if member is None:
        return None
    donor = donor_of_user(db, group.account_id, member)
    return _add(
        db,
        group,
        {
            "donor_id": donor.id,
            "kind": DonationKind.EXPENSE_WAIVER,
            "amount": claim.amount,
            "donated_on": max(claim.spent_on, to_local(claim.created_at).date()),
            "purpose": claim.purpose,
        },
        user,
        claim.id,
    )


def by_claims(db: Session, claim_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Finds the donations that came from expense claims.

    :param db: Database session.
    :param claim_ids: The claims.
    :return: Id of the donation by claim.
    """
    donation = AccountingDonation
    return {
        claim_id: donation_id
        for claim_id, donation_id in db.execute(
            select(donation.claim_id, donation.id).where(donation.claim_id.in_(claim_ids))
        ).tuples()
        if claim_id is not None
    }
