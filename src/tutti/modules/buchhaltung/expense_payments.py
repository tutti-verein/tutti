# SPDX-License-Identifier: AGPL-3.0-or-later
"""Paying approved expense claims back and finding the payments again (#699).

Three ways lead to the entry that makes a claim ``reimbursed`` (``expense_state.follow``):

* **by hand**: the treasurer transfers the money and says on which day (``book_by_hand``),
* **as a file**: several claims go into one ``pain.001`` for the online banking
  (``create_payment``), they are ``handed_over`` from then on,
* **the statement of the bank** shows the debit: ``settle`` runs after every import and books what
  it recognises beyond doubt, everything else is left to the page of the transactions.

All of them make a draft from the proposal of the claim, so ledger account, cost center and receipt
are there and the treasurer only checks it. The functions flush but never commit.

A bank takes two files with one message id for the same order. So a file that loses a claim gets
the next id and a new time (``_take_out``, #1261), ``TUTTI-260520-ABCDEFGH`` becomes
``TUTTI-260520-ABCDEFGH-2``, while an unchanged one stays the same to the byte. The debit of an
older file stays open: a claim that left it may have come back from the bank, so whether it is
paid is for the treasurer to say (``_paid_by``).
"""

import logging
import re
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, contains_eager

from tutti import data_crypto
from tutti.clock import to_local, today
from tutti.config import Settings
from tutti.date_limits import any_day, check_days
from tutti.i18n import _, format_day
from tutti.models import (
    Account,
    AccountingBankTransaction,
    AccountingExpenseClaim,
    AccountingExpensePayment,
    AccountingMoneyAccount,
    AccountingProposal,
    BankTransactionStatus,
    ExpenseStatus,
    Group,
    MoneyAccountKind,
    ProposalStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import bank_matching, sources
from tutti.modules.buchhaltung.bank_files import comparable
from tutti.modules.buchhaltung.entry_form import proposal_form, read_entry
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError, field_error
from tutti.modules.buchhaltung.expense_state import EXPENSE_KIND, EXPENSES_SOURCE, record
from tutti.modules.buchhaltung.expenses import TO_PAY, iban_of, lock_claim
from tutti.modules.buchhaltung.sepa import Transfer, credit_transfer
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.buchhaltung.tax import ZERO
from tutti.sepa_xml import REFERENCE_PREFIX, new_reference

logger = logging.getLogger(__name__)

# Claims of one file; more transactions do not fit one assignment of the statement
MAX_CLAIMS = 200
# How far ahead banks take an order (Anlage 3 of the DFÜ-Abkommen)
MAX_DAYS_AHEAD = 15
# Fields of a request or form that pays, by the names of the entry it makes
ENTRY_FIELDS = {"booked_on": "paid_on"}
# A debit without a word about the file is only taken for it this many days after its day
SETTLED_WITHIN = timedelta(days=7)
# What follows the reference of the order from its second file on; the code before is longer
_VERSION = re.compile(r"-(\d{1,3})$")
# A reference of ours in what a transaction says, ``comparable``: prefix and day
_OWN_FILE = re.compile(rf"{comparable(REFERENCE_PREFIX)}\d{{6}}")


@dataclass(frozen=True)
class PaymentRow:
    """A payment file with its claims.

    :param payment: The file.
    :param count: Claims that are still on their way.
    :param amount: What they add up to.
    :param settled: Claims whose debit is in the books already.
    """

    payment: AccountingExpensePayment
    count: int
    amount: Decimal
    settled: int


# ---- entries -------------------------------------------------------------------------------


def _proposal(db: Session, settings: Settings, claim: AccountingExpenseClaim) -> AccountingProposal:
    """Finds the open proposal of a claim, and makes it when an error kept it from coming.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store.
    :param claim: The claim, flushed.
    :return: The proposal.
    :raises AccountingError: When there is no open fiscal year for it.
    """
    query = (
        select(AccountingProposal)
        .where(
            AccountingProposal.source_kind == EXPENSE_KIND,
            AccountingProposal.source_id == claim.id,
            AccountingProposal.status == ProposalStatus.OPEN,
        )
        .execution_options(populate_existing=True)
    )
    proposal = db.scalar(query)
    if proposal is None:
        facts = EXPENSES_SOURCE.load(db, {claim.id})
        sources.sync(db, settings, EXPENSES_SOURCE, {claim.id}, facts)
        proposal = db.scalar(query)
    if proposal is None:
        raise AccountingError(
            _("Zu %(claim)s gibt es keinen Buchungsvorschlag. Lege zuerst das Geschäftsjahr an.")
            % {"claim": claim.label},
            409,
        )
    return proposal


def _book(
    db: Session,
    settings: Settings,
    group: Group,
    claim: AccountingExpenseClaim,
    money_account_id: uuid.UUID,
    day: date,
    user: User | None,
) -> uuid.UUID:
    """Makes the entry of a claim that was paid; the claim follows it.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param claim: The claim.
    :param money_account_id: Where the money came from.
    :param day: Day of the payment.
    :param user: Who books it.
    :return: Id of the draft.
    :raises AccountingError: When the day is locked or something the claim names is archived.
    """
    proposal = _proposal(db, settings, claim)
    if any(line.ledger_account_id is None for line in proposal.lines):
        raise AccountingError(
            _(
                "Das Sachkonto von %(claim)s ist archiviert. Nimm die Freigabe zurück und wähle "
                "ein anderes."
            )
            % {"claim": claim.label},
            409,
            api_code="archived",
        )
    form = replace(
        proposal_form(db, proposal),
        booked_on=day.isoformat(),
        money_account_id=str(money_account_id),
    )
    # The day of the receipt comes from the claim, the one of the payment was checked before
    with any_day():
        entry = bank_matching.create_entry(
            db, group, read_entry(form), user, proposal_id=proposal.id
        )
    return entry.id


def _paid_day(day: date) -> date:
    """Checks the day of a transfer.

    :param day: The day.
    :return: The day.
    :raises AccountingError: When it has not come yet.
    """
    if day > today():
        raise AccountingError(_("Das Datum liegt in der Zukunft."), field="paid_on")
    check_days(field_error, paid_on=day)
    return day


def book_by_hand(
    db: Session,
    settings: Settings,
    group: Group,
    claim_id: uuid.UUID,
    money_account_id: uuid.UUID,
    paid_on: date,
    user: User | None = None,
    version: int | None = None,
) -> AccountingExpenseClaim:
    """Books a claim the treasurer has transferred.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param claim_id: Id of an approved claim.
    :param money_account_id: Where the money came from.
    :param paid_on: Day of the transfer.
    :param user: Who books it.
    :param version: Change number the page showed.
    :return: The claim, reimbursed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is not approved, or the day or money account cannot be used.
    """
    _paid_day(paid_on)
    claim = lock_claim(db, group.account_id, claim_id, TO_PAY, version)
    _book(db, settings, group, claim, money_account_id, paid_on, user)
    return claim


# ---- payment files -------------------------------------------------------------------------


def _first_reference(reference: str) -> str:
    """Finds the reference all files of an order begin with.

    :param reference: Reference of any of them.
    :return: The one of the first file.
    """
    return _VERSION.sub("", reference)


def _version_of(reference: str) -> int:
    """Reads which file of its order a reference names.

    :param reference: Reference of the file.
    :return: Its number, from 1.
    """
    version = _VERSION.search(reference)
    return int(version[1]) if version else 1


def _next_reference(reference: str) -> str:
    """Counts the reference of an order on.

    A claim leaves an order only once, so ``MAX_CLAIMS`` keeps the number at three digits and the
    reference at 25 of the 35 characters SEPA allows.

    :param reference: Reference of the file so far.
    :return: The one of the next file.
    """
    return f"{_first_reference(reference)}-{_version_of(reference) + 1}"


def payable_from(db: Session, account_id: uuid.UUID) -> Sequence[AccountingMoneyAccount]:
    """Lists the bank accounts a file can be made for.

    :param db: Database session.
    :param account_id: The account.
    :return: Those with an IBAN, by name.
    """
    money = AccountingMoneyAccount
    return db.scalars(
        select(money)
        .where(
            money.account_id == account_id,
            money.archived.is_(False),
            money.kind == MoneyAccountKind.BANK,
            money.iban_token != "",
        )
        .order_by(money.name, money.id)
    ).all()


def create_payment(
    db: Session,
    settings: Settings,
    group: Group,
    claim_ids: Collection[uuid.UUID],
    money_account_id: uuid.UUID,
    execute_on: date,
    user: User | None = None,
) -> AccountingExpensePayment:
    """Puts approved claims into a file for the bank.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param group: Leading group.
    :param claim_ids: The claims.
    :param money_account_id: Bank account the money comes from.
    :param execute_on: Day the bank is to pay.
    :param user: Who makes it.
    :return: The payment, flushed.
    :raises UnknownObjectError: When the club lacks one of the claims.
    :raises AccountingError: Without a claim, for one that is not approved or has no IBAN, or for
        a day or bank account that does not work.
    :raises DataLockedError: When the server cannot read the bank data.
    """
    account_id, chosen = group.account_id, sorted(set(claim_ids))
    if not chosen:
        raise AccountingError(_("Bitte wähle mindestens eine Auslage."), field="claim_id")
    if len(chosen) > MAX_CLAIMS:
        raise AccountingError(
            _("Eine Datei hat höchstens %(max)s Auslagen.") % {"max": MAX_CLAIMS}, field="claim_id"
        )
    if not today() <= execute_on <= today() + timedelta(days=MAX_DAYS_AHEAD):
        raise AccountingError(
            _("Der Tag der Ausführung liegt zwischen heute und dem %(day)s.")
            % {"day": format_day(today() + timedelta(days=MAX_DAYS_AHEAD))},
            field="execute_on",
        )
    lock_books(db, account_id)
    money = next((row for row in payable_from(db, account_id) if row.id == money_account_id), None)
    if money is None:
        raise AccountingError(_("Bitte wähle ein Bankkonto mit IBAN."), field="money_account_id")
    # Refuses here what could not be read when the file is built
    debtor_iban = data_crypto.decrypt(settings, money.iban_token)
    claims = [lock_claim(db, account_id, each, (ExpenseStatus.APPROVED,)) for each in chosen]
    for claim in claims:
        if not iban_of(settings, claim):
            raise AccountingError(
                _("Zu %(claim)s fehlt die IBAN. Überweise sie von Hand oder frage nach.")
                % {"claim": claim.label},
                409,
                "claim_id",
            )
    payment = AccountingExpensePayment(
        account_id=account_id,
        money_account_id=money.id,
        reference=new_reference(),
        execute_on=execute_on,
        debtor_name=db.get_one(Account, account_id).name,
        # Not a copy of the token, it may still have the former key
        iban_token=data_crypto.encrypt(settings, debtor_iban),
        iban_hint=money.iban_hint,
        created_by_id=user.id if user else None,
    )
    db.add(payment)
    db.flush()
    for claim in claims:
        claim.status, claim.payment_id = ExpenseStatus.HANDED_OVER, payment.id
    db.flush()
    for claim in claims:
        record(db, claim, "handed_over", {"reference": payment.reference})
    db.flush()
    return payment


def _payment(db: Session, account_id: uuid.UUID, payment_id: uuid.UUID) -> AccountingExpensePayment:
    """Loads a payment file of the club.

    :param db: Database session.
    :param account_id: The account.
    :param payment_id: Its id.
    :return: The payment, freshly read.
    :raises UnknownObjectError: When the club has none with this id.
    """
    payment = db.get(AccountingExpensePayment, payment_id, populate_existing=True)
    if payment is None or payment.account_id != account_id:
        raise UnknownObjectError
    return payment


def _claims_of(db: Session, payment_id: uuid.UUID) -> Sequence[AccountingExpenseClaim]:
    """Reads the claims of a payment file.

    :param db: Database session.
    :param payment_id: Id of the payment.
    :return: The claims by number, freshly read.
    """
    return db.scalars(
        select(AccountingExpenseClaim)
        .where(AccountingExpenseClaim.payment_id == payment_id)
        .order_by(AccountingExpenseClaim.number)
        .execution_options(populate_existing=True)
    ).all()


def payment_file(
    db: Session, settings: Settings, account_id: uuid.UUID, payment_id: uuid.UUID
) -> tuple[str, bytes]:
    """Builds the file of a payment, the same one until a claim leaves it.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param account_id: The account.
    :param payment_id: Id of the payment.
    :return: Name and content.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When the bank has carried it out already or an IBAN is gone.
    :raises DataLockedError: When the server cannot read the bank data.
    """
    kept, claim = AccountingExpensePayment, AccountingExpenseClaim
    # In one statement: a claim that leaves meanwhile must not leave the old id to the new content
    rows = (
        db.execute(
            select(kept, claim)
            .join(claim, claim.payment_id == kept.id)
            .where(kept.id == payment_id, kept.account_id == account_id)
            .order_by(claim.number)
            .execution_options(populate_existing=True)
        )
        .tuples()
        .all()
    )
    payment = rows[0][0] if rows else _payment(db, account_id, payment_id)
    claims = [row[1] for row in rows]
    if not claims or any(claim.status != ExpenseStatus.HANDED_OVER for claim in claims):
        raise AccountingError(
            _("Diese Zahlung ist schon ausgeführt."), 409, api_code="already_done"
        )
    if missing := [claim.label for claim in claims if not claim.iban_token]:
        raise AccountingError(
            _("Zu %(claims)s fehlt die IBAN. Nimm sie aus der Zahlung und überweise von Hand.")
            % {"claims": ", ".join(missing)},
            409,
        )
    content = credit_transfer(
        reference=payment.reference,
        created_at=to_local(payment.created_at).replace(tzinfo=None),
        execute_on=payment.execute_on,
        debtor=payment.debtor_name or db.get_one(Account, account_id).name,
        debtor_iban=data_crypto.decrypt(
            settings, payment.iban_token or payment.money_account.iban_token
        ),
        transfers=[
            Transfer(
                reference=claim.label,
                name=claim.account_holder or claim.member_name,
                iban=data_crypto.decrypt(settings, claim.iban_token),
                amount=claim.amount,
                purpose=f"{claim.label} {claim.purpose}",
            )
            for claim in claims
        ],
    )
    return f"{payment.reference}.xml", content


def list_payments(
    db: Session, account_id: uuid.UUID, only: uuid.UUID | None = None
) -> list[PaymentRow]:
    """Lists the payment files with claims that are still on their way.

    :param db: Database session.
    :param account_id: The account.
    :param only: Id of the one wanted, also when it is settled.
    :return: Payments, the oldest first.
    """
    payment, claim = AccountingExpensePayment, AccountingExpenseClaim
    waiting = claim.status == ExpenseStatus.HANDED_OVER
    count = func.count(claim.id).filter(waiting)
    query = (
        select(
            payment,
            count,
            func.coalesce(func.sum(claim.amount).filter(waiting), 0),
            func.count(claim.id).filter(~waiting),
        )
        .join(payment.money_account)
        .outerjoin(claim, claim.payment_id == payment.id)
        .where(payment.account_id == account_id)
        .options(contains_eager(payment.money_account))
        .group_by(payment.id, AccountingMoneyAccount.id)
        .order_by(payment.created_at, payment.id)
    )
    query = query.where(payment.id == only) if only is not None else query.having(count > 0)
    return [PaymentRow(*row) for row in db.execute(query).tuples()]


def find_payment(db: Session, account_id: uuid.UUID, payment_id: uuid.UUID) -> PaymentRow:
    """Loads a payment file of the club with its totals.

    :param db: Database session.
    :param account_id: The account.
    :param payment_id: Its id.
    :return: The payment.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rows = list_payments(db, account_id, payment_id)
    if not rows:
        raise UnknownObjectError
    return rows[0]


def _take_out(
    db: Session,
    payment: AccountingExpensePayment | None,
    claims: Sequence[AccountingExpenseClaim],
) -> None:
    """Takes claims out of their file, they wait for their money again.

    :param db: Database session with the books locked.
    :param payment: The file, freshly read. It goes when nothing is left in it, else it is another
        order for the bank from now on.
    :param claims: Claims of it that are handed over.
    """
    left = {"reference": payment.reference} if payment else {}
    for claim in claims:
        claim.status, claim.payment_id = ExpenseStatus.APPROVED, None
    db.flush()
    for claim in claims:
        record(db, claim, "taken_out", left)
    if payment is not None and not _claims_of(db, payment.id):
        db.delete(payment)
    elif payment is not None and claims:
        payment.reference = _next_reference(payment.reference)
        payment.created_at = utc_now()
    db.flush()


def take_out(
    db: Session, account_id: uuid.UUID, claim_id: uuid.UUID, version: int | None = None
) -> AccountingExpenseClaim:
    """Takes one claim out of its file, e.g. because the bank did not carry it out.

    :param db: Database session.
    :param account_id: The account.
    :param claim_id: Id of the claim.
    :param version: Change number the page showed.
    :return: The claim, approved.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is in no file.
    """
    claim = lock_claim(db, account_id, claim_id, (ExpenseStatus.HANDED_OVER,), version)
    _take_out(db, _payment(db, account_id, claim.payment_id) if claim.payment_id else None, [claim])
    return claim


def cancel_payment(db: Session, account_id: uuid.UUID, payment_id: uuid.UUID) -> int:
    """Gives a payment file up; what the bank has carried out of it already stays.

    :param db: Database session.
    :param account_id: The account.
    :param payment_id: Id of the payment.
    :return: How many claims wait for their money again.
    :raises UnknownObjectError: When the club has none with this id.
    """
    lock_books(db, account_id)
    payment = _payment(db, account_id, payment_id)
    waiting = [
        claim for claim in _claims_of(db, payment.id) if claim.status == ExpenseStatus.HANDED_OVER
    ]
    _take_out(db, payment, waiting)
    return len(waiting)


def book_payment(
    db: Session,
    settings: Settings,
    group: Group,
    payment_id: uuid.UUID,
    paid_on: date,
    user: User | None = None,
) -> int:
    """Books all claims of a file the bank has carried out, for clubs that import no statements.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param payment_id: Id of the payment.
    :param paid_on: Day of the debit.
    :param user: Who books it.
    :return: How many claims were booked.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When none is left or the day cannot be used.
    """
    _paid_day(paid_on)
    lock_books(db, group.account_id)
    payment = _payment(db, group.account_id, payment_id)
    waiting = [
        claim for claim in _claims_of(db, payment.id) if claim.status == ExpenseStatus.HANDED_OVER
    ]
    if not waiting:
        raise AccountingError(
            _("Diese Zahlung ist schon ausgeführt."), 409, api_code="already_done"
        )
    for claim in waiting:
        _book(db, settings, group, claim, payment.money_account_id, paid_on, user)
    return len(waiting)


# ---- statement of the bank -----------------------------------------------------------------


def _names_file(text: str, reference: str) -> bool:
    """Tells whether a transaction names exactly this file, not another one of its order.

    :param text: What the transaction says.
    :param reference: Reference of the file.
    :return: Whether it is there. Banks may break the text anywhere but in the number at the end.
    """
    version = _version_of(reference)
    # Books from an older backup may not know yet that there is a later file
    number = rf"\s*-\s*{version}(?!\d)" if version > 1 else r"(?!\s*-\s*\d{1,3}(?!\d))"
    order = r"[\W_]*".join(comparable(_first_reference(reference)))
    return re.search(order + number, text, re.IGNORECASE) is not None


def _paid_by(
    row: AccountingBankTransaction,
    claims: Sequence[AccountingExpenseClaim],
    payments: dict[uuid.UUID, AccountingExpensePayment],
) -> Sequence[AccountingExpenseClaim]:
    """Finds the claims a debit paid, only when there is no doubt.

    A debit that names one of our files pays what is in this very file today or nothing: an older
    one had claims that have left it since, and these are never booked by themselves (#1261).

    :param row: A debit.
    :param claims: Claims that wait for their money.
    :param payments: Their payment files from this money account, by id.
    :return: The claims, empty for none.
    """
    paid = -row.amount

    def fits(chosen: Sequence[AccountingExpenseClaim]) -> bool:
        """Compares the amounts."""
        return bool(chosen) and sum((each.amount for each in chosen), ZERO) == paid

    text = f"{row.purpose} {row.reference} {row.payment_reference}"
    said = comparable(text)
    named = [claim for claim in claims if comparable(claim.label) in said]
    files = {
        payment_id: [claim for claim in claims if claim.payment_id == payment_id]
        for payment_id in payments
    }
    if _OWN_FILE.search(said):
        for payment_id, inside in files.items():
            if _names_file(text, payments[payment_id].reference):
                # Some banks book every transfer of a file on its own
                alone = [claim for claim in inside if claim in named]
                return alone if fits(alone) else inside if fits(inside) else ()
        return ()
    if fits(named) and len({claim.payment_id for claim in named}) == 1:
        # One of a file beside one of no file: an older file, still with the claim that left it
        return named
    if named or row.iban_hint or row.counterparty:
        # It says something else, or the money went to one person
        return ()
    silent = [
        inside
        for payment_id, inside in files.items()
        if len(inside) > 1
        and fits(inside)
        and payments[payment_id].execute_on
        <= row.booked_on
        <= payments[payment_id].execute_on + SETTLED_WITHIN
    ]
    return silent[0] if len(silent) == 1 else ()


def settle(
    db: Session,
    settings: Settings,
    group: Group,
    money_account_id: uuid.UUID,
    rows: Sequence[AccountingBankTransaction],
    user: User | None = None,
) -> int:
    """Books the claims new transactions of the bank have paid.

    :param db: Database session with the books locked.
    :param settings: Settings naming the file store.
    :param group: Leading group.
    :param money_account_id: The money account of the statement.
    :param rows: Its new transactions, flushed.
    :param user: Who imported it.
    :return: How many claims are reimbursed. One that cannot be booked, because the day is locked
        for example, stays open like its transaction, the import works all the same.
    """
    debits = [row for row in rows if row.amount < 0 and row.status == BankTransactionStatus.OPEN]
    claim, payment = AccountingExpenseClaim, AccountingExpensePayment
    waiting = (
        list(
            db.scalars(
                select(claim)
                .where(claim.account_id == group.account_id, claim.status.in_(TO_PAY))
                .order_by(claim.number)
                .execution_options(populate_existing=True)
            )
        )
        if debits
        else []
    )
    if not waiting:
        return 0
    payments = {
        row.id: row
        for row in db.scalars(
            select(payment).where(
                payment.id.in_({each.payment_id for each in waiting if each.payment_id}),
                payment.money_account_id == money_account_id,
            )
        )
    }
    count = 0
    for debit in debits:
        paid = _paid_by(debit, waiting, payments)
        if not paid:
            continue
        try:
            with db.begin_nested():
                entry_ids = [
                    _book(db, settings, group, each, money_account_id, debit.booked_on, user)
                    for each in paid
                ]
                bank_matching.match(
                    db, group, [debit.id], entry_ids, user, BankTransactionStatus.BOOKED
                )
        except AccountingError:
            logger.info("Transaction %s pays claims that cannot be booked", debit.id)
            continue
        count += len(paid)
        waiting = [each for each in waiting if each not in paid]
    return count
