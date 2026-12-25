# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entries of the books (#692): draft, booking, change, deletion of a draft.

A **draft** may be incomplete: it needs a day, a money account, a direction and an amount, the
lines may be missing or not add up yet. **Booking** checks it completely, gives it the next number
of its fiscal year (under a lock on the year, so the numbers have no gaps) and makes it count. A
booked entry is never deleted, only reversed (``reversal.py``). Until it is locked (#695) it can be
changed, every change goes into the history with the old and the new value and into the audit log
(``audit.py``); it stays in its fiscal year, because the number belongs to the year. Nothing is
entered on a day that is locked, not even a draft.

A booked entry has a receipt or says why there is none (decision of 22.12.2026), e.g. for the fees
of the bank that only stand on the statement.

Amounts of an entry are positive, the direction tells where the money goes. The lines add up to the
amount; a line may be negative, e.g. the fee a payment service kept back (income 100, expense
account -2, 98 arrive). A transfer between two money accounts has no lines.

The tax of a line follows from its key and the day of the service, else the date of the document,
else the day of the payment: VAT status and rate of that day apply. Two people writing at once do
not overwrite each other: every change raises ``version`` and names the version it saw.

The functions take the leading group of the account, for the history, and flush but never commit.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select, true
from sqlalchemy.orm import Session

from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, format_day, format_money
from tutti.models import (
    AccountingCostCenter,
    AccountingDocument,
    AccountingDonation,
    AccountingEntry,
    AccountingEntryDocument,
    AccountingEntryLine,
    AccountingLedgerAccount,
    AccountingMoneyAccount,
    AccountingProposal,
    EntryDirection,
    EntryStatus,
    Group,
    LedgerKind,
    Sphere,
    TaxKey,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit, bank_links
from tutti.modules.buchhaltung.errors import AccountingError, EntryConflictError, field_error
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.labels import DIRECTIONS, SPHERES
from tutti.modules.buchhaltung.setup import (
    check_unlocked,
    clean_amount,
    lock_books,
    vat_status_on,
)
from tutti.modules.buchhaltung.tax import RULES, effective_key, keys_for, rate_of, split_amount
from tutti.modules.buchhaltung.years import fiscal_year_on, open_year_on

# Lines of one entry; a statement with more parts is several entries
MAX_LINES = 50
# Receipts of one entry
MAX_DOCUMENTS = 20
# Longest texts, as the columns hold them
TEXT_LIMITS = {
    "document_number": 50,
    "external_reference": 100,
    "counterparty": 200,
    "text": 500,
    "no_document_reason": 200,
}
LINE_TEXT_LIMIT = 200
# Most days a donation may lie apart from its money when that came in in another year
MAX_DAYS_APART = 31


@dataclass(frozen=True)
class LineValues:
    """What a user enters for one line.

    :param ledger_account_id: Ledger account.
    :param amount: Gross amount, may be negative.
    :param tax_key: Tax key, ``None`` for the usual one of the ledger account.
    :param sphere: Sphere, ``None`` for the usual one of the ledger account.
    :param cost_center_id: Cost center.
    :param text: Text of the line.
    """

    ledger_account_id: uuid.UUID
    amount: Decimal
    tax_key: TaxKey | None = None
    sphere: Sphere | None = None
    cost_center_id: uuid.UUID | None = None
    text: str = ""


@dataclass(frozen=True)
class EntryValues:
    """What a user enters for an entry; the names are those of ``AccountingEntry``.

    ``document_ids`` are all receipts of the entry, ``None`` leaves them as they are.
    """

    booked_on: date
    direction: EntryDirection
    amount: Decimal
    money_account_id: uuid.UUID
    transfer_money_account_id: uuid.UUID | None = None
    document_date: date | None = None
    service_date: date | None = None
    document_number: str = ""
    external_reference: str = ""
    counterparty: str = ""
    text: str = ""
    no_document_reason: str = ""
    lines: Sequence[LineValues] = field(default_factory=tuple)
    document_ids: Sequence[uuid.UUID] | None = None

    @property
    def tax_day(self) -> date:
        """Finds the day that decides about VAT status and rate.

        :return: Day of the service, else of the document, else of the payment.
        """
        return self.service_date or self.document_date or self.booked_on


# Columns copied from the values as they are
PLAIN_FIELDS = (
    "booked_on",
    "document_date",
    "service_date",
    "document_number",
    "external_reference",
    "counterparty",
    "text",
    "no_document_reason",
    "direction",
    "amount",
    "money_account_id",
    "transfer_money_account_id",
)


# ---- checks --------------------------------------------------------------------------------


def _check_text(value: str, limit: int, field: str) -> str:
    """Checks the length of a text.

    :param value: Text as entered.
    :param limit: Longest text.
    :param field: Name of the field.
    :return: The text without blanks around it.
    :raises AccountingError: When it is too long.
    """
    value = value.strip()
    if len(value) > limit:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": limit}, field=field
        )
    return value


def _money_account(
    db: Session,
    account_id: uuid.UUID,
    money_account_id: uuid.UUID,
    keep: Sequence[uuid.UUID],
    field: str,
) -> AccountingMoneyAccount:
    """Loads a money account of the club for an entry.

    :param db: Database session.
    :param account_id: The account.
    :param money_account_id: Id as sent.
    :param keep: Money accounts the entry already uses, they may be archived by now.
    :param field: Name of the field.
    :return: The money account.
    :raises AccountingError: When it does not exist here or is archived.
    """
    row = db.get(AccountingMoneyAccount, money_account_id)
    if row is None or row.account_id != account_id:
        raise AccountingError(_("Dieses Geldkonto gibt es nicht."), field=field)
    if row.archived and row.id not in keep:
        raise coded(
            AccountingError(
                _("Das Geldkonto „%(name)s“ ist archiviert.") % {"name": row.name}, field=field
            ),
            "archived",
        )
    return row


def _build_line(
    db: Session,
    account_id: uuid.UUID,
    values: LineValues,
    position: int,
    day: date,
    keep: Sequence[uuid.UUID],
) -> AccountingEntryLine:
    """Checks a line and computes its tax.

    :param db: Database session.
    :param account_id: The account.
    :param values: The line as entered.
    :param position: Position in the entry, from 1.
    :param day: Day that decides about the tax.
    :param keep: Ledger accounts and cost centers the entry already uses, they may be archived.
    :return: The line, not yet in the session.
    :raises AccountingError: For an unknown or archived account or cost center, a tax key that is
        not allowed or a bad amount; it names the place of the line, counted from 0.
    """
    place = f"lines.{position - 1}"
    ledger = db.get(AccountingLedgerAccount, values.ledger_account_id)
    if ledger is None or ledger.account_id != account_id:
        raise AccountingError(
            _("Dieses Sachkonto gibt es nicht."), field=f"{place}.ledger_account_id"
        )
    if ledger.kind == LedgerKind.MONEY:
        raise AccountingError(
            _("„%(name)s“ ist ein Finanzkonto. Nutze dafür das Geldkonto der Buchung.")
            % {"name": ledger.name},
            field=f"{place}.ledger_account_id",
        )
    if ledger.archived and ledger.id not in keep:
        raise coded(
            AccountingError(
                _("Das Sachkonto „%(name)s“ ist archiviert.") % {"name": ledger.name},
                field=f"{place}.ledger_account_id",
            ),
            "archived",
        )
    if values.cost_center_id is not None:
        center = db.get(AccountingCostCenter, values.cost_center_id)
        if center is None or center.account_id != account_id:
            raise AccountingError(
                _("Diese Kostenstelle gibt es nicht."), field=f"{place}.cost_center_id"
            )
        if center.archived and center.id not in keep:
            raise coded(
                AccountingError(
                    _("Die Kostenstelle „%(name)s“ ist archiviert.") % {"name": center.name},
                    field=f"{place}.cost_center_id",
                ),
                "archived",
            )
    amount = clean_amount(values.amount, negative=True, field=f"{place}.amount")
    status = vat_status_on(db, account_id, day)
    key = values.tax_key or effective_key(ledger.default_tax_key, ledger.kind, status)
    if key not in keys_for(ledger.kind, status):
        raise AccountingError(
            _("Der Steuerschlüssel passt nicht zu „%(name)s“ oder zum Umsatzsteuerstatus.")
            % {"name": ledger.name},
            field=f"{place}.tax_key",
        )
    rate = rate_of(key, day)
    net_amount, tax_amount = split_amount(amount, key, rate)
    return AccountingEntryLine(
        account_id=account_id,
        position=position,
        ledger_account=ledger,
        cost_center_id=values.cost_center_id,
        sphere=values.sphere or ledger.sphere,
        tax_key=key,
        tax_rate=rate,
        amount=amount,
        net_amount=net_amount,
        tax_amount=tax_amount,
        text=_check_text(values.text, LINE_TEXT_LIMIT, f"{place}.text"),
    )


@dataclass(frozen=True)
class Checked:
    """Values of an entry after every check, ready to be written."""

    amount: Decimal
    texts: dict[str, str]
    lines: list[AccountingEntryLine]


def check_values(
    db: Session,
    account_id: uuid.UUID,
    values: EntryValues,
    used_money: Sequence[uuid.UUID | None] = (),
    used: Sequence[uuid.UUID] = (),
) -> Checked:
    """Checks the values of a draft without writing anything; the day itself is not checked.

    :param db: Database session.
    :param account_id: The account.
    :param values: The values.
    :param used_money: Money accounts the entry already uses, they may be archived by now.
    :param used: Ledger accounts and cost centers it already uses, likewise.
    :return: Amount, texts and lines; the lines are not in the session.
    :raises AccountingError: When a value is not allowed.
    """
    _money_account(db, account_id, values.money_account_id, used_money, "money_account_id")
    transfer = values.direction == EntryDirection.TRANSFER
    if transfer != (values.transfer_money_account_id is not None):
        raise AccountingError(
            _("Eine Umbuchung braucht genau ein zweites Geldkonto."),
            field="transfer_money_account_id",
        )
    if transfer:
        _money_account(
            db,
            account_id,
            values.transfer_money_account_id,
            used_money,
            "transfer_money_account_id",
        )
        if values.transfer_money_account_id == values.money_account_id:
            raise AccountingError(
                _("Eine Umbuchung braucht zwei verschiedene Geldkonten."),
                field="transfer_money_account_id",
            )
        if values.lines:
            raise AccountingError(
                _("Eine Umbuchung zwischen Geldkonten hat keine Aufteilung."), field="lines"
            )
    if len(values.lines) > MAX_LINES:
        raise AccountingError(
            _("Eine Buchung hat höchstens %(max)s Zeilen.") % {"max": MAX_LINES}, field="lines"
        )
    lines = [
        _build_line(db, account_id, line, position, values.tax_day, used)
        for position, line in enumerate(values.lines, start=1)
    ]
    amount = clean_amount(values.amount, field="amount")
    texts = {
        name: _check_text(getattr(values, name), limit, name) for name, limit in TEXT_LIMITS.items()
    }
    return Checked(amount, texts, lines)


def _fill(db: Session, entry: AccountingEntry, values: EntryValues) -> None:
    """Checks the values and writes them to an entry with fresh lines.

    :param db: Database session.
    :param entry: A new or loaded entry.
    :param values: The values.
    :raises AccountingError: When a value is not allowed.
    """
    account_id = entry.account_id
    check_days(
        field_error,
        entry,
        booked_on=values.booked_on,
        document_date=values.document_date,
        service_date=values.service_date,
    )
    check_unlocked(db, account_id, values.booked_on, "booked_on")
    used_money = [entry.money_account_id, entry.transfer_money_account_id]
    used = [line.ledger_account_id for line in entry.lines]
    used += [line.cost_center_id for line in entry.lines if line.cost_center_id]
    checked = check_values(db, account_id, values, used_money, used)
    with db.no_autoflush:
        for name in PLAIN_FIELDS:
            setattr(entry, name, checked.texts.get(name, getattr(values, name)))
        entry.direction = values.direction
        entry.amount = checked.amount
        entry.lines = checked.lines


def documents_of(db: Session, entry: AccountingEntry) -> list[AccountingDocument]:
    """Reads the receipts of an entry as they are in the database.

    :param db: Database session.
    :param entry: The entry, flushed.
    :return: Receipts, the oldest first.
    """
    link = AccountingEntryDocument
    return list(
        db.scalars(
            select(AccountingDocument)
            .join(link, link.document_id == AccountingDocument.id)
            .where(link.entry_id == entry.id)
            .order_by(AccountingDocument.created_at, AccountingDocument.id)
        )
    )


def _set_documents(
    db: Session, entry: AccountingEntry, document_ids: Sequence[uuid.UUID] | None
) -> None:
    """Links exactly the named receipts to an entry.

    :param db: Database session.
    :param entry: The entry, flushed and locked.
    :param document_ids: Ids of all receipts, ``None`` changes nothing.
    :raises AccountingError: For a receipt of another club or too many of them.
    """
    if document_ids is None:
        return
    wanted = set(document_ids)
    if len(wanted) > MAX_DOCUMENTS:
        raise AccountingError(
            _("Eine Buchung hat höchstens %(max)s Belege.") % {"max": MAX_DOCUMENTS},
            field="document_ids",
        )
    document = AccountingDocument
    known = select(document.id).where(
        document.account_id == entry.account_id, document.id.in_(wanted)
    )
    if set(db.scalars(known)) != wanted:
        raise AccountingError(_("Diesen Beleg gibt es nicht."), field="document_ids")
    links = {
        link.document_id: link
        for link in db.scalars(
            select(AccountingEntryDocument).where(AccountingEntryDocument.entry_id == entry.id)
        )
    }
    for document_id in links.keys() - wanted:
        db.delete(links[document_id])
    for document_id in wanted - links.keys():
        db.add(
            AccountingEntryDocument(
                entry_id=entry.id, document_id=document_id, account_id=entry.account_id
            )
        )
    db.flush()


def check_document(db: Session, entry: AccountingEntry) -> None:
    """Refuses a booked entry without a receipt that does not say why.

    :param db: Database session.
    :param entry: The entry, flushed.
    :raises AccountingError: When both are missing.
    """
    if not entry.no_document_reason and not documents_of(db, entry):
        raise AccountingError(
            _("Ohne Beleg braucht die Buchung eine Begründung, z. B. „Steht auf dem Kontoauszug“."),
            field="no_document_reason",
        )


def _check_lines(entry: AccountingEntry) -> None:
    """Checks the lines of an entry that is booked; a transfer has none.

    :param entry: The entry.
    :raises AccountingError: When lines are missing, do not add up or have no sphere.
    """
    if entry.direction == EntryDirection.TRANSFER:
        return
    if not entry.lines:
        raise AccountingError(
            _("Bitte wähle, wofür das Geld war (mindestens ein Sachkonto)."), field="lines"
        )
    total = sum((line.amount for line in entry.lines), Decimal(0))
    if total != entry.amount:
        raise AccountingError(
            _("Die Aufteilung ergibt %(total)s, die Buchung %(amount)s.")
            % {"total": format_money(total), "amount": format_money(entry.amount)},
            field="lines",
        )
    for index, line in enumerate(entry.lines):
        kind = line.ledger_account.kind
        if line.sphere is None and kind not in (LedgerKind.TRANSIT, LedgerKind.TAX):
            raise AccountingError(
                _("Bitte wähle den Bereich für „%(name)s“.") % {"name": line.ledger_account.name},
                field=f"lines.{index}.sphere",
            )


def _check_complete(db: Session, entry: AccountingEntry) -> None:
    """Checks what a booked entry needs beyond a draft.

    :param db: Database session.
    :param entry: The entry, flushed.
    :raises AccountingError: When the lines are not complete or there is neither a receipt nor a
        reason.
    """
    _check_lines(entry)
    check_document(db, entry)


# ---- history -------------------------------------------------------------------------------


def _shown_lines(entry: AccountingEntry) -> str:
    """Writes the lines as text for the history.

    :param entry: The entry.
    :return: One part per line, e.g. ``68200 Noten, 25,00 €, Ausgabe ohne Vorsteuerabzug``.
    """
    return "; ".join(
        ", ".join(
            part
            for part in (
                f"{line.ledger_account.number} {line.ledger_account.name}",
                format_money(line.amount),
                _(RULES[line.tax_key].label),
                str(SPHERES[line.sphere]) if line.sphere else "",
                line.cost_center.code if line.cost_center else "",
                line.text,
            )
            if part
        )
        for line in entry.lines
    )


def snapshot(db: Session, entry: AccountingEntry) -> dict[str, Any]:
    """Reads the values of an entry the history compares, with names instead of ids.

    :param db: Database session.
    :param entry: The entry, flushed.
    :return: Value by field name of ``history.ENTRY_FIELDS``.
    """
    db.refresh(entry, ["lines"])
    names = {
        "money_account_id": "money_account",
        "transfer_money_account_id": "transfer_money_account",
    }
    values: dict[str, Any] = {}
    for name in PLAIN_FIELDS:
        value = getattr(entry, name)
        if name in names:
            account = db.get(AccountingMoneyAccount, value) if value else None
            values[names[name]] = account.name if account else None
        else:
            values[name] = value
    values["direction"] = str(DIRECTIONS[entry.direction])
    values["lines"] = _shown_lines(entry)
    values["documents"] = "; ".join(row.filename for row in documents_of(db, entry))
    return values


def record(
    db: Session, group: Group, entry: AccountingEntry, event: str, data: dict[str, Any]
) -> None:
    """Writes an event to the history of an entry, of a booked one also to the audit log.

    :param db: Database session.
    :param group: Leading group.
    :param entry: The entry.
    :param event: What happened.
    :param data: Details.
    """
    record_event(db, group_id=group.id, kind=ENTRY_KIND, object_id=entry.id, event=event, data=data)
    if entry.status == EntryStatus.BOOKED:
        db.flush()
        audit.log(db, entry.account_id, event, ENTRY_KIND, entry.id, entry.display_number, data)


# ---- actions -------------------------------------------------------------------------------


def lock_entry(
    db: Session, group: Group, entry: AccountingEntry, version: int | None = None
) -> AccountingEntry:
    """Locks the books for a change of an entry and checks the version the caller saw.

    :param db: Database session.
    :param group: Leading group.
    :param entry: The entry.
    :param version: Version the caller saw, ``None`` skips the check.
    :return: The entry, freshly read.
    :raises EntryConflictError: When it was changed or deleted since, or belongs to another club.
    """
    lock_books(db, group.account_id)
    locked = db.scalar(
        select(AccountingEntry)
        .where(AccountingEntry.id == entry.id, AccountingEntry.account_id == group.account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or (version is not None and locked.version != version):
        raise EntryConflictError
    return locked


def check_open(db: Session, entry: AccountingEntry) -> None:
    """Refuses a change of an entry that is locked for good or lies in a closed year.

    :param db: Database session.
    :param entry: The locked row of the entry.
    :raises AccountingError: When it cannot be changed any more; it names no field, as the day is
        the one that is stored and not one that was sent.
    """
    if entry.locked_at is not None:
        raise AccountingError(_("Diese Buchung ist festgeschrieben."), 409, api_code="closed")
    if entry.status == EntryStatus.BOOKED:
        try:
            open_year_on(db, entry.account_id, entry.booked_on)
        except AccountingError as error:
            error.field = ""
            raise


def reversed_by(db: Session, entry: AccountingEntry) -> uuid.UUID | None:
    """Finds the reversal of an entry.

    :param db: Database session with the books locked.
    :param entry: The entry.
    :return: Id of the reversal, ``None`` when the entry counts.
    """
    return db.scalar(select(AccountingEntry.id).where(AccountingEntry.reversal_of_id == entry.id))


def check_not_reversed(db: Session, entry: AccountingEntry) -> None:
    """Refuses a change of a reversal and of the entry it takes back, they stay a pair.

    :param db: Database session with the books locked.
    :param entry: The entry.
    :raises AccountingError: When it is one of the two.
    """
    if entry.reversal_of_id is not None:
        raise AccountingError(
            _("Eine Stornobuchung lässt sich nicht ändern."), 409, api_code="closed"
        )
    if reversed_by(db, entry) is not None:
        raise AccountingError(_("Diese Buchung ist storniert."), 409, api_code="closed")


def release_bank(db: Session, group: Group, entry: AccountingEntry) -> None:
    """Frees the transactions of the bank an entry was assigned to, because it does not count.

    :param db: Database session with the books locked.
    :param group: Leading group.
    :param entry: The entry.
    """
    for row in bank_links.dissolve_entry(db, entry.id):
        record(db, group, row, "bank_released", {})


def _check_bank(db: Session, entry: AccountingEntry, values: EntryValues) -> None:
    """Refuses a change that would no longer fit the transactions an entry is assigned to.

    :param db: Database session with the books locked.
    :param entry: The entry as it is.
    :param values: The new values.
    :raises AccountingError: For another amount, direction or money account.
    """
    names = ("amount", "direction", "money_account_id", "transfer_money_account_id")
    for name in names:
        if getattr(entry, name) != getattr(values, name) and bank_links.is_linked(db, entry.id):
            raise AccountingError(
                _(
                    "Die Buchung ist einem Umsatz des Kontoauszugs zugeordnet. Löse zuerst die "
                    "Zuordnung, dann kannst du Betrag, Richtung und Geldkonto ändern."
                ),
                409,
                name,
            )


def fits_donation(entry: AccountingEntry | EntryValues, donated_on: date) -> bool:
    """Tells whether money can be a donation of a day (#1059).

    Money given at the end of a year may arrive in the next one. More than ``MAX_DAYS_APART`` days
    apart, another year is a slip. An entry made later, e.g. as the correction of one in a locked
    year, names the day the money came in as its day of service or of the document.

    :param entry: The entry, or the values it gets.
    :param donated_on: Day of the donation.
    :return: Whether one of its days is of the same year or near enough.
    """
    days = (entry.booked_on, entry.service_date, entry.document_date)
    return any(
        day.year == donated_on.year or abs((day - donated_on).days) <= MAX_DAYS_APART
        for day in days
        if day is not None
    )


def _check_donation_days(db: Session, entry: AccountingEntry, values: EntryValues) -> None:
    """Refuses to move an entry into another year than its donations.

    :param db: Database session with the books locked.
    :param entry: The entry as it is.
    :param values: The new values.
    :raises AccountingError: When a donation that fits now would not fit any more.
    """
    given = db.scalars(
        select(AccountingDonation.donated_on).where(AccountingDonation.entry_id == entry.id)
    )
    for day in given:
        if fits_donation(entry, day) and not fits_donation(values, day):
            raise AccountingError(
                _(
                    "Zu dieser Buchung gehört eine Spende vom %(day)s. Das neue Datum liegt in "
                    "einem anderen Jahr."
                )
                % {"day": format_day(day)},
                409,
                "booked_on",
            )


def _check_claims(db: Session, entry: AccountingEntry, values: EntryValues) -> None:
    """Refuses a change that would take the money from the claims an entry paid back (#1059).

    :param db: Database session with the books locked.
    :param entry: The entry as it is.
    :param values: The new values.
    :raises AccountingError: When it is no expense any more or holds less than its claims.
    """
    paid = claims_paid_by(db, entry)
    expense = values.direction == entry.direction
    if not paid or (expense and values.amount >= min(paid, entry.amount)):
        return
    raise AccountingError(
        _(
            "Diese Buchung hat Auslagen über %(amount)s erstattet. Sie muss eine Ausgabe "
            "mindestens in dieser Höhe bleiben."
        )
        % {"amount": format_money(paid)},
        409,
        "amount" if expense else "direction",
    )


def claims_paid_by(db: Session, entry: AccountingEntry, but: uuid.UUID | None = None) -> Decimal:
    """Adds up the expense claims an entry paid back.

    :param db: Database session.
    :param entry: The entry.
    :param but: Proposal of a claim that is left out.
    :return: The sum, zero without any.
    """
    proposal = AccountingProposal
    found = db.scalar(
        select(func.sum(proposal.amount)).where(
            proposal.account_id == entry.account_id,
            proposal.entry_id == entry.id,
            proposal.source_kind == EXPENSE_KIND,
            proposal.id != but if but is not None else true(),
        )
    )
    return found or Decimal(0)


def _check_donations(db: Session, entry: AccountingEntry, values: EntryValues) -> None:
    """Refuses a change that would take the money from the donations of an entry (#700).

    :param db: Database session with the books locked.
    :param entry: The entry as it is.
    :param values: The new values.
    :raises AccountingError: When it is no income any more or holds less than was donated.
    """
    donation = AccountingDonation
    given = db.scalar(select(func.sum(donation.amount)).where(donation.entry_id == entry.id))
    if not given:
        return
    income = values.direction == EntryDirection.IN
    if not income or values.amount < given:
        raise AccountingError(
            _(
                "Zu dieser Buchung gehören Spenden über %(amount)s. Sie muss eine Einnahme "
                "mindestens in dieser Höhe bleiben."
            )
            % {"amount": format_money(given)},
            409,
            "amount" if income else "direction",
        )


def create_entry(
    db: Session, group: Group, values: EntryValues, user: User | None = None
) -> AccountingEntry:
    """Creates a draft.

    :param db: Database session.
    :param group: Leading group, its account owns the books.
    :param values: The values, the lines may be incomplete.
    :param user: Who creates it.
    :return: The draft, flushed.
    :raises AccountingError: When a value is not allowed.
    """
    lock_books(db, group.account_id)
    entry = AccountingEntry(
        id=uuid.uuid4(),
        account_id=group.account_id,
        status=EntryStatus.DRAFT,
        version=0,
        created_by_id=user.id if user else None,
    )
    _fill(db, entry, values)
    db.add(entry)
    db.flush()
    _set_documents(db, entry, values.document_ids)
    record(db, group, entry, "created", {"amount": entry.amount, "text": entry.text})
    db.flush()
    return entry


def update_entry(
    db: Session,
    group: Group,
    entry: AccountingEntry,
    values: EntryValues,
    version: int | None = None,
) -> AccountingEntry:
    """Changes a draft or a booked entry that is not locked yet.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Entry of the account.
    :param values: All values, also the unchanged ones.
    :param version: Version the caller saw.
    :return: The changed entry, flushed.
    :raises EntryConflictError: When somebody else changed it meanwhile.
    :raises AccountingError: When a value is not allowed, the entry is locked, reversed or a
        reversal, its year is closed, the new day lies in another fiscal year than the number or
        the new values do not fit the transaction of the bank, its donations or claims any more.
    """
    entry = lock_entry(db, group, entry, version)
    check_open(db, entry)
    check_not_reversed(db, entry)
    booked = entry.status == EntryStatus.BOOKED
    if booked:
        year = fiscal_year_on(db, entry.account_id, values.booked_on)
        if year is None or year.id != entry.fiscal_year_id:
            raise AccountingError(
                _(
                    "Das neue Datum liegt in einem anderen Geschäftsjahr, die Nummer gehört aber "
                    "zu diesem. Storniere die Buchung und lege sie neu an."
                ),
                409,
                "booked_on",
            )
    _check_bank(db, entry, values)
    _check_donations(db, entry, values)
    _check_donation_days(db, entry, values)
    _check_claims(db, entry, values)
    before = snapshot(db, entry)
    _fill(db, entry, values)
    entry.version += 1
    db.flush()
    _set_documents(db, entry, values.document_ids)
    if booked:
        _check_complete(db, entry)
    after = snapshot(db, entry)
    changes = {name: [before[name], after[name]] for name in after if before[name] != after[name]}
    if changes:
        record(db, group, entry, "updated", {"changes": changes})
        db.flush()
    return entry


def book_entry(
    db: Session,
    group: Group,
    entry: AccountingEntry,
    user: User | None = None,
    version: int | None = None,
    no_document_reason: str = "",
) -> AccountingEntry:
    """Books a draft: checks it completely and gives it the next number of its fiscal year.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Draft of the account.
    :param user: Who books it.
    :param version: Version the caller saw.
    :param no_document_reason: Why there is no receipt, empty keeps what the draft says.
    :return: The booked entry, flushed.
    :raises EntryConflictError: When somebody else changed it meanwhile.
    :raises AccountingError: When it is booked already, incomplete or has no open fiscal year.
    """
    entry = lock_entry(db, group, entry, version)
    if entry.status != EntryStatus.DRAFT:
        raise AccountingError(_("Diese Buchung ist schon gebucht."), 409, api_code="already_done")
    reason = _check_text(
        no_document_reason, TEXT_LIMITS["no_document_reason"], "no_document_reason"
    )
    if reason and reason != entry.no_document_reason:
        changes = {"no_document_reason": [entry.no_document_reason, reason]}
        entry.no_document_reason = reason
        record(db, group, entry, "updated", {"changes": changes})
    _check_complete(db, entry)
    number_entry(db, entry, user)
    entry.version += 1
    db.flush()
    record(db, group, entry, "booked", {"number": entry.display_number})
    db.flush()
    return entry


def number_entry(db: Session, entry: AccountingEntry, user: User | None) -> None:
    """Gives an entry the next number of its fiscal year and marks it as booked.

    :param db: Database session with the books locked; the caller flushes.
    :param entry: A checked entry without a number.
    :param user: Who books it.
    :raises AccountingError: When its day has no open fiscal year or is locked.
    """
    year = open_year_on(db, entry.account_id, entry.booked_on)
    year.last_number += 1
    entry.fiscal_year = year
    entry.number = year.last_number
    entry.status = EntryStatus.BOOKED
    entry.booked_at = utc_now()
    entry.booked_by_id = user.id if user else None


def delete_draft(
    db: Session, group: Group, entry: AccountingEntry, version: int | None = None
) -> None:
    """Deletes a draft; its receipts stay, its proposal and its bank transactions are open again.

    :param db: Database session.
    :param group: Leading group.
    :param entry: Entry of the account.
    :param version: Version the caller saw.
    :raises EntryConflictError: When somebody else changed it meanwhile.
    :raises AccountingError: When it is booked or a donation belongs to it.
    """
    entry = lock_entry(db, group, entry, version)
    if entry.status != EntryStatus.DRAFT:
        raise AccountingError(
            _("Eine gebuchte Buchung lässt sich nicht löschen, nur stornieren."),
            409,
            api_code="closed",
        )
    if db.scalar(select(exists().where(AccountingDonation.entry_id == entry.id))):
        # The credit is open again then, and entering it once more would count the donation twice
        raise AccountingError(
            _("Zu diesem Entwurf gehört eine Spende. Bitte lösche zuerst die Spende."),
            409,
            api_code="in_use",
        )
    release_bank(db, group, entry)
    record(db, group, entry, "deleted", {"amount": entry.amount, "text": entry.text})
    # Here, because the proposals build on this file
    from tutti.modules.buchhaltung.sources import release

    release(db, entry, forget=True)
    db.delete(entry)
    db.flush()


def values_of(entry: AccountingEntry) -> EntryValues:
    """Reads what a user would enter to get this entry, for a partial change, a form or a copy.

    :param entry: The entry with its lines.
    :return: Its values; the receipts are left out, so a change with them keeps the links.
    """
    return EntryValues(
        **{name: getattr(entry, name) for name in PLAIN_FIELDS},
        lines=tuple(
            LineValues(
                ledger_account_id=line.ledger_account_id,
                amount=line.amount,
                tax_key=line.tax_key,
                sphere=line.sphere,
                cost_center_id=line.cost_center_id,
                text=line.text,
            )
            for line in entry.lines
        ),
    )
