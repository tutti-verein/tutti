# SPDX-License-Identifier: AGPL-3.0-or-later
"""What members owe: open fees, payments, returned debits and the account of a person (#720).

Charges come from closed fee runs (``fee_runs.py``). One is settled by a direct debit of a run, or
by hand: somebody writes down that the money came by transfer or in cash, or picks the transaction
of the statement when the club keeps its books in Tutti (``matches``). Nothing is settled by
itself, a match is only suggested. A payment written down by mistake can be taken back, a direct
debit only through its return.

The club may also do without an open charge, with a reason (``waive_charge``, #1225). It is settled
then: no run collects it, and since it still covers its period no run charges that again. Taking
the waiver back opens the charge, but no run collects it until somebody asks for it.

``return_debit`` is for the bank giving the money back: the charges of that debit are open again.
What the bank wants for it can be charged to the payer, and both can wait for the next run. Every
change holds the lock of ``fee_runs.lock_fees``. Nothing here commits.
"""

import re
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.accounting_sources.kinds import IncomingPayment
from tutti.accounting_sources.service import incoming_payments
from tutti.clock import to_local, today
from tutti.date_limits import check_days
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    FeeChargeStatus,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeRun,
    RegisterPerson,
)
from tutti.modules.mitglieder.fee_entities import entities
from tutti.modules.mitglieder.fee_periods import period_label
from tutti.modules.mitglieder.fee_runs import lock_fees, release_mandate
from tutti.modules.mitglieder.fees import MAX_AMOUNT, RegisterFeeError, field_error
from tutti.modules.mitglieder.history import PERSON_KIND

ZERO = Decimal("0.00")
MAX_REASON = 200
# How far back transactions of the statement are offered
MATCH_DAYS = 365
_WORD = re.compile(r"\w+")
# How the history names the states
_STATES = {
    FeeChargeStatus.OPEN: "offen",
    FeeChargeStatus.PAID: "bezahlt",
    FeeChargeStatus.WAIVED: "erlassen",
}


@dataclass(frozen=True)
class ReturnedDebit:
    """What is written down when the bank gives a debit back.

    :param returned_on: Day it came back.
    :param reason: What the bank says.
    :param fee: What the bank charged the club, ``None`` when nothing or unknown.
    :param charge_fee: Whether the payer owes that fee.
    :param collect_again: Whether the next run tries again.
    :param confirm_refused: Whether the user says that the bank refused the debit, needed before
        the day it is due.
    """

    returned_on: date
    reason: str = ""
    fee: Decimal | None = None
    charge_fee: bool = False
    collect_again: bool = False
    confirm_refused: bool = False


@dataclass(frozen=True)
class Match:
    """A transaction of the statement that seems to pay what somebody owes.

    :param payment: The transaction.
    :param charges: The charges of one payer, together of the same amount.
    """

    payment: IncomingPayment
    charges: tuple[RegisterFeeCharge, ...]


@dataclass(frozen=True)
class AccountYear:
    """What a person pays in a calendar year.

    :param year: The year.
    :param paid: Sum of what they paid.
    :param open: Sum of what they still owe.
    :param waived: Sum of what the club did without.
    :param charges: Their charges and those others pay for them, the latest first.
    """

    year: int
    paid: Decimal
    open: Decimal
    waived: Decimal
    charges: tuple[RegisterFeeCharge, ...]


# ---- lists ---------------------------------------------------------------------------------


def list_charges(
    db: Session,
    account_id: uuid.UUID,
    *,
    status: FeeChargeStatus | None = None,
    run_id: uuid.UUID | None = None,
    books_id: uuid.UUID | None = None,
    search: str = "",
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[RegisterFeeCharge], int, Decimal]:
    """Lists charges of the club.

    :param db: Database session.
    :param account_id: The club.
    :param status: Only those of this state.
    :param run_id: Only those a run charged or collected.
    :param books_id: Only those of the legal entity with these books.
    :param search: Part of the name or the member number of the payer or the person.
    :param limit: At most so many, all when left out.
    :param offset: How many to leave out before.
    :return: The charges by payer and due day, how many there are and what they add up to.
    """
    charge = RegisterFeeCharge
    where = [charge.account_id == account_id]
    if status is not None:
        where.append(charge.status == status)
    if books_id is not None:
        where.append(charge.books_id == books_id)
    if run_id is not None:
        collected = (
            select(RegisterFeeDebitCharge.charge_id)
            .join(RegisterFeeDebit, RegisterFeeDebit.id == RegisterFeeDebitCharge.debit_id)
            .where(RegisterFeeDebit.run_id == run_id)
        )
        where.append(or_(charge.run_id == run_id, charge.id.in_(collected)))
    for word in search.split():
        names = (charge.payer_name, charge.payer_number, charge.person_name, charge.person_number)
        where.append(or_(*(name.icontains(word, autoescape=True) for name in names)))
    total, amount = db.execute(
        select(func.count(), func.coalesce(func.sum(charge.amount), 0)).where(*where)
    ).one()
    rows = db.scalars(
        select(charge)
        .where(*where)
        .order_by(charge.payer_name, charge.due_on, charge.title, charge.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total, Decimal(amount).quantize(ZERO)


def find_charges(
    db: Session, account_id: uuid.UUID, charge_ids: Collection[uuid.UUID], *, lock: bool = False
) -> list[RegisterFeeCharge]:
    """Loads charges of the club.

    :param db: Database session.
    :param account_id: The club.
    :param charge_ids: Their ids.
    :param lock: Lock them and read them anew.
    :return: The charges by due day.
    :raises RegisterFeeError: 404 when the club lacks one of them.
    """
    query = (
        select(RegisterFeeCharge)
        .where(RegisterFeeCharge.account_id == account_id, RegisterFeeCharge.id.in_(charge_ids))
        .order_by(RegisterFeeCharge.due_on, RegisterFeeCharge.id)
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    found = list(db.scalars(query))
    if len(found) != len(set(charge_ids)):
        raise RegisterFeeError("", 404)
    return found


def debit_payers(db: Session, charges: Iterable[RegisterFeeCharge]) -> set[uuid.UUID]:
    """Tells who of the payers pays by direct debit now.

    :param db: Database session.
    :param charges: Charges of the club.
    :return: Ids of the people.
    """
    payers = {each.payer_person_id for each in charges if each.payer_person_id}
    return set(
        db.scalars(
            select(RegisterBankAccount.person_id).where(
                RegisterBankAccount.person_id.in_(payers),
                RegisterBankAccount.payment_method == PaymentMethod.DIRECT_DEBIT,
            )
        )
    )


def person_account(db: Session, person: RegisterPerson) -> list[AccountYear]:
    """Lists what a person owed and paid, by year.

    Charges somebody else pays for the person are listed too, but do not count as theirs.

    :param db: Database session.
    :param person: The person.
    :return: The years, the latest first; the year of a charge is that of its due day.
    """
    charge = RegisterFeeCharge
    years: dict[int, list[RegisterFeeCharge]] = defaultdict(list)
    for row in db.scalars(
        select(charge)
        .where(or_(charge.payer_person_id == person.id, charge.person_id == person.id))
        .order_by(charge.due_on.desc(), charge.title, charge.id)
    ):
        years[row.due_on.year].append(row)

    def total(rows: Iterable[RegisterFeeCharge], status: FeeChargeStatus) -> Decimal:
        """Adds up what the person themselves paid or owes, or what the club did without.

        :param rows: Charges of a year.
        :param status: State of the charges.
        :return: The sum.
        """
        return sum(
            (
                row.amount
                for row in rows
                if row.status == status and row.payer_person_id == person.id
            ),
            ZERO,
        )

    return [
        AccountYear(
            year=year,
            paid=total(rows, FeeChargeStatus.PAID),
            open=total(rows, FeeChargeStatus.OPEN),
            waived=total(rows, FeeChargeStatus.WAIVED),
            charges=tuple(rows),
        )
        for year, rows in sorted(years.items(), reverse=True)
    ]


# ---- payments ------------------------------------------------------------------------------


def _day(day: date, field: str) -> date:
    """Checks the day of something that has happened.

    :param day: The day.
    :param field: Form field for the message.
    :return: The day.
    :raises RegisterFeeError: 422 when it has not come yet.
    """
    if day > today():
        raise RegisterFeeError(_("Das Datum liegt in der Zukunft."), 422, field)
    return day


def _check_open(charge: RegisterFeeCharge, field: str | None = None) -> None:
    """Refuses to settle a charge that is settled already.

    :param charge: The charge, freshly read.
    :param field: Place of the charge in the request, ``None`` for the one in the path.
    :raises RegisterFeeError: 409 when it is paid or waived.
    """
    if charge.status == FeeChargeStatus.PAID:
        raise RegisterFeeError(
            _("Der Beitrag ist schon bezahlt."), 409, field, api_code="already_done"
        )
    if charge.status == FeeChargeStatus.WAIVED:
        raise RegisterFeeError(
            _("Der Beitrag ist erlassen. Nimm zuerst den Erlass zurück."),
            409,
            field,
            api_code="already_done",
        )


def _check_transaction(
    db: Session, ctx: GroupContext, transaction_id: uuid.UUID, charges: Sequence[RegisterFeeCharge]
) -> IncomingPayment:
    """Checks the transaction somebody picked for a payment.

    :param db: Database session with the fees locked.
    :param ctx: Group context of the request.
    :param transaction_id: Id of the transaction.
    :param charges: What it is to settle.
    :return: The transaction.
    :raises RegisterFeeError: 404 for one the member may not see, 409 for one that paid something
        else already, 422 when the amounts differ or the charges are of several legal entities.
    """
    # Money on the account of one legal entity does not pay what somebody owes another one
    owners = {each.books_id for each in charges}
    if len(owners) > 1:
        raise RegisterFeeError(
            _("Mit einem Umsatz lassen sich nur Beiträge desselben Rechtsträgers bezahlen."),
            422,
            "fee_charge_ids",
        )
    payment = next(
        (
            each
            for each in incoming_payments(db, ctx, books_id=owners.pop())
            if each.id == transaction_id
        ),
        None,
    )
    if payment is None:
        raise RegisterFeeError("", 404)
    if db.scalar(
        select(func.count())
        .select_from(RegisterFeeCharge)
        .where(RegisterFeeCharge.bank_transaction_id == transaction_id)
    ):
        raise RegisterFeeError(
            _("Mit diesem Umsatz sind schon andere Beiträge bezahlt."),
            409,
            "bank_transaction_id",
            api_code="in_use",
        )
    if sum((each.amount for each in charges), ZERO) != payment.amount:
        raise RegisterFeeError(
            _("Der Umsatz hat einen anderen Betrag als die gewählten Beiträge."),
            422,
            "bank_transaction_id",
        )
    return payment


def record_payment(
    db: Session,
    ctx: GroupContext,
    charge_ids: Sequence[uuid.UUID],
    *,
    paid_on: date | None = None,
    method: PaymentMethod = PaymentMethod.TRANSFER,
    transaction_id: uuid.UUID | None = None,
) -> list[RegisterFeeCharge]:
    """Writes down that open charges were paid by transfer or in cash.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param charge_ids: The charges.
    :param paid_on: Day the money came; that of the transaction when one is given.
    :param method: Transfer or cash.
    :param transaction_id: Transaction of the statement that paid them.
    :return: The charges.
    :raises RegisterFeeError: 404, 409 when one is paid or waived already or 422 for a wrong value.
    """
    if not charge_ids:
        raise RegisterFeeError(_("Bitte wähle mindestens einen Beitrag."), 422, "fee_charge_ids")
    if method == PaymentMethod.DIRECT_DEBIT:
        raise RegisterFeeError(
            _("Lastschriften entstehen nur durch einen Beitragslauf."), 422, "method"
        )
    lock_fees(db, ctx.group.account_id)
    charges = find_charges(db, ctx.group.account_id, charge_ids, lock=True)
    places = {charge_id: place for place, charge_id in enumerate(charge_ids)}
    for each in charges:
        _check_open(each, f"fee_charge_ids.{places[each.id]}")
    if transaction_id is not None:
        payment = _check_transaction(db, ctx, transaction_id, charges)
        paid_on, method = payment.booked_on, PaymentMethod.TRANSFER
    else:
        check_days(field_error, paid_on=paid_on)
    if paid_on is None:
        raise RegisterFeeError(_("Bitte ein gültiges Datum eingeben."), 422, "paid_on")
    _day(paid_on, "paid_on")
    for each in charges:
        each.status, each.to_collect = FeeChargeStatus.PAID, False
        each.paid_on, each.paid_via = paid_on, method
        each.bank_transaction_id = transaction_id
        _log(db, ctx, each, FeeChargeStatus.OPEN)
    db.flush()
    return charges


def _log(
    db: Session, ctx: GroupContext, charge: RegisterFeeCharge, before: FeeChargeStatus
) -> None:
    """Notes in the history of the payer that a charge was settled or is open again.

    The reason of a waiver is not written there, whoever keeps the card index reads the history
    without the fees right.

    :param db: Database session.
    :param ctx: Group context of the request, names the user.
    :param charge: The charge as it is now; one whose payer is gone has no history.
    :param before: Its state before.
    """
    if charge.payer_person_id is None:
        return
    name = f"{charge.title} {period_label(charge.period_from, charge.period_to)}".strip()
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=charge.payer_person_id,
        event="updated",
        data={"fees": [f"{name}: {_STATES[each]}" for each in (before, charge.status)]},
    )


def undo_payment(db: Session, ctx: GroupContext, charge_id: uuid.UUID) -> RegisterFeeCharge:
    """Opens a charge again whose payment was written down by mistake.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param charge_id: Id of the charge.
    :return: The charge.
    :raises RegisterFeeError: 404, or 409 when it is not paid or was collected by a direct debit.
    """
    lock_fees(db, ctx.group.account_id)
    (charge,) = find_charges(db, ctx.group.account_id, [charge_id], lock=True)
    if charge.status != FeeChargeStatus.PAID:
        raise RegisterFeeError(_("Der Beitrag ist nicht bezahlt."), 409)
    if charge.paid_via == PaymentMethod.DIRECT_DEBIT:
        raise RegisterFeeError(
            _("Der Beitrag wurde eingezogen. Trage beim Lauf eine Rücklastschrift ein."), 409
        )
    charge.status, charge.paid_on, charge.paid_via = FeeChargeStatus.OPEN, None, None
    charge.bank_transaction_id = None
    _log(db, ctx, charge, FeeChargeStatus.PAID)
    db.flush()
    return charge


def waive_charge(
    db: Session, ctx: GroupContext, charge_id: uuid.UUID, reason: str
) -> RegisterFeeCharge:
    """Does without an open charge (#1225).

    A draft that was to collect it leaves it out from now on; whoever looked at its preview before
    has to look again (``fee_preview.Preview.fingerprint``). One a closed run debits counts as
    paid and is refused until the debit came back.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param charge_id: Id of the charge.
    :param reason: Why, shown to who has the fees right. It is needed but not kept when both the
        payer and the person were deleted or their data erased: nobody would ever clear it.
    :return: The charge.
    :raises RegisterFeeError: 404, 409 when it is paid or waived already, 422 without a reason or
        for one that is too long.
    """
    text = " ".join(reason.split())
    if not text:
        raise RegisterFeeError(_("Bitte einen Grund eintragen."), 422, "reason")
    if len(text) > MAX_REASON:
        raise RegisterFeeError(_("Der Grund ist zu lang."), 422, "reason")
    lock_fees(db, ctx.group.account_id)
    (charge,) = find_charges(db, ctx.group.account_id, [charge_id], lock=True)
    _check_open(charge)
    known = db.scalar(
        select(RegisterPerson.id)
        .where(
            RegisterPerson.id.in_([charge.payer_person_id, charge.person_id]),
            RegisterPerson.erased_on.is_(None),
        )
        .limit(1)
    )
    charge.status, charge.to_collect = FeeChargeStatus.WAIVED, False
    charge.waived_on, charge.waive_reason = today(), text if known else ""
    _log(db, ctx, charge, FeeChargeStatus.OPEN)
    db.flush()
    return charge


def undo_waiver(db: Session, ctx: GroupContext, charge_id: uuid.UUID) -> RegisterFeeCharge:
    """Opens a waived charge again; no run collects it before somebody asks for it.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param charge_id: Id of the charge.
    :return: The charge.
    :raises RegisterFeeError: 404, or 409 when it is not waived.
    """
    lock_fees(db, ctx.group.account_id)
    (charge,) = find_charges(db, ctx.group.account_id, [charge_id], lock=True)
    if charge.status != FeeChargeStatus.WAIVED:
        raise RegisterFeeError(_("Der Beitrag ist nicht erlassen."), 409)
    charge.status, charge.waived_on, charge.waive_reason = FeeChargeStatus.OPEN, None, ""
    _log(db, ctx, charge, FeeChargeStatus.WAIVED)
    db.flush()
    return charge


def set_to_collect(
    db: Session, account_id: uuid.UUID, charge_id: uuid.UUID, to_collect: bool
) -> RegisterFeeCharge:
    """Decides whether the next run collects an open charge.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param charge_id: Id of the charge.
    :param to_collect: Whether to collect it.
    :return: The charge.
    :raises RegisterFeeError: 404, or 409 when it is paid or waived or the payer does not pay by
        direct debit.
    """
    lock_fees(db, account_id)
    (charge,) = find_charges(db, account_id, [charge_id], lock=True)
    _check_open(charge)
    if to_collect:
        bank = (
            db.get(RegisterBankAccount, charge.payer_person_id) if charge.payer_person_id else None
        )
        if bank is None or bank.payment_method != PaymentMethod.DIRECT_DEBIT:
            raise RegisterFeeError(
                _("Wer hier zahlt, hat keine Lastschrift als Zahlungsart."), 409, "to_collect"
            )
    charge.to_collect = to_collect
    db.flush()
    return charge


# ---- returned debits -----------------------------------------------------------------------


def find_debit(
    db: Session, account_id: uuid.UUID, run_id: uuid.UUID, debit_id: uuid.UUID
) -> RegisterFeeDebit:
    """Loads a direct debit of a run.

    :param db: Database session.
    :param account_id: The club.
    :param run_id: The run.
    :param debit_id: Id of the debit.
    :return: The debit, freshly read and locked.
    :raises RegisterFeeError: 404 when the run has none with this id.
    """
    debit = db.scalar(
        select(RegisterFeeDebit)
        .where(
            RegisterFeeDebit.id == debit_id,
            RegisterFeeDebit.run_id == run_id,
            RegisterFeeDebit.account_id == account_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if debit is None:
        raise RegisterFeeError("", 404)
    return debit


def collection_ahead(run: RegisterFeeRun) -> bool:
    """Tells whether the bank has yet to collect the money of a run.

    :param run: A closed run.
    :return: ``True`` until the day before the debit.
    """
    return today() < run.collect_on


def return_debit(
    db: Session, ctx: GroupContext, run: RegisterFeeRun, debit_id: uuid.UUID, form: ReturnedDebit
) -> RegisterFeeDebit:
    """Writes down that the bank gave a debit back; its charges are open again.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param run: The run.
    :param debit_id: Id of the debit.
    :param form: What happened.
    :return: The debit.
    :raises RegisterFeeError: 404, 409 for one that came back already or belongs to a cancelled
        run and for a missing confirmation, 422 for a wrong value.
    """
    account_id = ctx.group.account_id
    lock_fees(db, account_id)
    debit = find_debit(db, account_id, run.id, debit_id)
    db.refresh(run)
    if run.cancelled_at is not None or debit.returned_on is not None:
        raise RegisterFeeError(
            _("Diese Lastschrift ist schon zurückgegeben."), 409, api_code="already_done"
        )
    check_days(field_error, returned_on=form.returned_on)
    _day(form.returned_on, "returned_on")
    # Banks refuse some debits before the day they are due, for example for a closed account
    if run.closed_at is None or form.returned_on < to_local(run.closed_at).date():
        raise RegisterFeeError(
            _("Die Rückgabe liegt vor dem Abschluss des Laufs."), 422, "returned_on"
        )
    # The file still holds the debit, so the bank may collect it beside the one of the next run
    if collection_ahead(run) and not form.confirm_refused:
        raise RegisterFeeError(
            _(
                "Der Tag des Einzugs kommt erst noch. Bestätige, dass die Bank diese Lastschrift "
                "abgelehnt hat, sonst zieht der nächste Lauf doppelt ein."
            ),
            409,
            "confirm_refused",
            api_code="collection_ahead",
        )
    fee = form.fee or None
    if fee is not None and not (ZERO < fee <= MAX_AMOUNT and fee == fee.quantize(ZERO)):
        raise RegisterFeeError(_("Der Betrag muss zwischen 0 und 99999,99 € liegen."), 422, "fee")
    if form.charge_fee and fee is None:
        raise RegisterFeeError(_("Bitte die Gebühr der Bank eintragen."), 422, "fee")
    reason = " ".join(form.reason.split())
    if len(reason) > MAX_REASON:
        raise RegisterFeeError(_("Der Grund ist zu lang."), 422, "reason")
    links = db.scalars(
        select(RegisterFeeDebitCharge).where(RegisterFeeDebitCharge.debit_id == debit.id)
    ).all()
    for charge in find_charges(db, account_id, [each.charge_id for each in links], lock=True):
        charge.status, charge.to_collect = FeeChargeStatus.OPEN, form.collect_again
        charge.paid_on = charge.paid_via = None
        _log(db, ctx, charge, FeeChargeStatus.PAID)
    for link in links:
        link.active = False
    debit.returned_on, debit.return_reason, debit.return_fee = form.returned_on, reason, fee
    if collection_ahead(run):
        release_mandate(db, run, debit)
    if form.charge_fee and fee is not None:
        db.add(
            RegisterFeeCharge(
                account_id=account_id,
                accounting_books_id=run.accounting_books_id,
                run_id=run.id,
                payer_person_id=debit.payer_person_id,
                payer_name=debit.payer_name,
                payer_number=debit.payer_number,
                person_id=debit.payer_person_id,
                person_name=debit.payer_name,
                person_number=debit.payer_number,
                title=_("Rücklastschriftgebühr"),
                due_on=form.returned_on,
                amount=fee,
                to_collect=form.collect_again,
            )
        )
    db.flush()
    return debit


# ---- transactions of the statement ---------------------------------------------------------


def _fits(payment: IncomingPayment, charges: Sequence[RegisterFeeCharge]) -> bool:
    """Tells whether a transaction names who owes something.

    :param payment: The transaction.
    :param charges: Charges of one payer.
    :return: Whether the text has a member number of the charges, or first and last name of the
        payer.
    """
    words = {each.casefold() for each in _WORD.findall(f"{payment.counterparty} {payment.purpose}")}
    numbers = {each.payer_number for each in charges} | {each.person_number for each in charges}
    # A short number is in many texts by chance
    if any(
        len(number) >= 3 and set(_WORD.findall(number.casefold())) <= words for number in numbers
    ):
        return True
    name = _WORD.findall(charges[0].payer_name.casefold())
    return bool(name) and set(name) <= words


def matches(db: Session, ctx: GroupContext) -> list[Match]:
    """Suggests which transactions of the statement pay which open charges.

    Only what is beyond doubt: the amount is that of one charge or of everything a payer owes, the
    text names the payer, and no other payer fits. Each legal entity on its own: money on the
    account of one does not pay what somebody owes another one.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: The suggestions, the latest transaction first; none without the books or without the
        right to read them.
    """
    found = [
        match
        for entity in entities(db, ctx.group.account_id)
        for match in _matches_of(db, ctx, entity.id)
    ]
    # Stable, so those of a day keep their order
    return sorted(found, key=lambda each: each.payment.booked_on, reverse=True)


def _matches_of(db: Session, ctx: GroupContext, books_id: uuid.UUID) -> list[Match]:
    """Suggests which transactions pay the open charges of one legal entity, see ``matches``.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param books_id: Books of the entity.
    :return: The suggestions, the latest transaction first.
    """
    account_id = ctx.group.account_id
    since = today() - timedelta(days=MATCH_DAYS)
    payments = incoming_payments(db, ctx, since, books_id)
    if not payments:
        return []
    used = set(
        db.scalars(
            select(RegisterFeeCharge.bank_transaction_id).where(
                RegisterFeeCharge.account_id == account_id,
                RegisterFeeCharge.bank_transaction_id.is_not(None),
            )
        )
    )
    owed: dict[object, list[RegisterFeeCharge]] = defaultdict(list)
    for charge in list_charges(db, account_id, status=FeeChargeStatus.OPEN, books_id=books_id)[0]:
        owed[charge.payer_person_id or charge.payer_name].append(charge)
    # What may be paid by one transaction, by amount: most transactions have no such amount
    by_amount: dict[Decimal, list[tuple[RegisterFeeCharge, ...]]] = defaultdict(list)
    for charges in owed.values():
        by_amount[sum((each.amount for each in charges), ZERO)].append(tuple(charges))
        if len(charges) > 1:
            for charge in charges:
                by_amount[charge.amount].append((charge,))
    found, taken = [], set()
    for payment in sorted(payments, key=lambda each: (each.booked_on, str(each.id)), reverse=True):
        if payment.id in used:
            continue
        fitting = [
            each
            for each in by_amount.get(payment.amount, ())
            if not taken & {charge.id for charge in each} and _fits(payment, each)
        ]
        if (
            fitting
            and len({each[0].payer_person_id or each[0].payer_name for each in fitting}) == 1
        ):
            # Of several months of the same amount the oldest one
            taken |= {charge.id for charge in fitting[0]}
            found.append(Match(payment, fitting[0]))
    return found
