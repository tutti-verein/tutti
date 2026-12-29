# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fee runs of a club: what members owe, what was collected by direct debit, what came back (#720).

A **run** (``register_fee_runs``) collects the fees that fall due up to a day. While it is a draft
it only holds what was asked for (days, kinds, who is left out); what it would charge is computed
from the card index every time somebody looks. Closing it writes the result down for good:

* a **charge** (``register_fee_charges``) is what somebody owes for a period, open or paid;
* **coverage** (``register_fee_coverage``) says whose fee of which period a charge settles. Its key
  is the guard against charging twice: no second row for the same person, kind and period;
* a **debit** (``register_fee_debits``) is one payment of the file for the bank. The links between
  debits and charges (``register_fee_debit_charges``) allow one live debit per charge, the second
  guard: what is on its way or was collected cannot get into another file.

The file itself is stored encrypted (``file_token``), so a second download is the same order for the
bank. Names and member numbers are copied, because the rows outlive a deleted person: they are
records of the money of the club. No IBAN stands outside of the file.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.fee_books import OfBooks, books_key
from tutti.models.register import PaymentMethod


class FeeRunStatus(StrEnum):
    """Where a fee run stands."""

    DRAFT = "draft"
    CLOSED = "closed"
    # The bank did not carry out the file, its charges are open again
    CANCELLED = "cancelled"


class FeeChargeStatus(StrEnum):
    """Whether a charge is settled; one in the file for the bank counts as paid until it returns."""

    OPEN = "open"
    PAID = "paid"
    # The club does without the money (#1225): settled, nobody pays or collects it
    WAIVED = "waived"


class DebitSequence(StrEnum):
    """Whether a direct debit is the first one of its mandate or a later one."""

    FIRST = "first"
    RECURRING = "recurring"


def _account_id() -> Mapped[uuid.UUID]:
    """Builds the column of the club.

    :return: Column that goes with the account.
    """
    return mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)


def _user_id() -> Mapped[uuid.UUID | None]:
    """Builds a column for who did something.

    :return: Column that is emptied when the user goes.
    """
    return mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


def _person_id() -> Mapped[uuid.UUID | None]:
    """Builds a column for a person whose row may go before the record does.

    :return: Column that is emptied when the person goes.
    """
    return mapped_column(ForeignKey("register_people.id", ondelete="SET NULL"), index=True)


class RegisterFeeRun(OfBooks, Base):
    """A run that charges the fees due in a period and collects them.

    ``due_from`` and ``due_to`` limit the due days it takes, ``collect_on`` is the day the bank is
    to debit. The figures are written when it is closed and never change afterwards, whatever
    comes back later.
    """

    __tablename__ = "register_fee_runs"
    __table_args__ = (
        UniqueConstraint("account_id", "reference", name="uq_register_fee_runs_reference"),
        CheckConstraint("due_from <= due_to", name="due_order"),
        CheckConstraint("status IN ('draft', 'closed', 'cancelled')", name="status"),
        CheckConstraint(
            "status = 'draft' OR (reference IS NOT NULL AND closed_at IS NOT NULL)", name="closed"
        ),
        books_key(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_id()
    # The group it was made in, for the cost center of the proposal
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(100))
    due_from: Mapped[date] = mapped_column(Date)
    due_to: Mapped[date] = mapped_column(Date)
    collect_on: Mapped[date] = mapped_column(Date)
    status: Mapped[FeeRunStatus] = mapped_column(
        string_enum(FeeRunStatus), default=FeeRunStatus.DRAFT, server_default="draft"
    )
    # Message id of the file; also given to a run without a file
    reference: Mapped[str | None] = mapped_column(String(35))
    # Creditor identifier in the file, empty without a direct debit
    creditor_id: Mapped[str] = mapped_column(String(35), default="", server_default="")
    # The file for the bank, encrypted (``data_crypto``); empty without a direct debit. Loaded only
    # when asked for: it holds every IBAN of the run.
    file_token: Mapped[str] = mapped_column(Text, default="", server_default="", deferred=True)
    charge_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    charge_total: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default=text("0")
    )
    debit_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    debit_total: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default=text("0")
    )
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    closed_by_id: Mapped[uuid.UUID | None] = _user_id()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RegisterFeeRunKind(Base):
    """A fee kind a run charges."""

    __tablename__ = "register_fee_run_kinds"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_runs.id", ondelete="CASCADE"), primary_key=True
    )
    fee_kind_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_kinds.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    account_id: Mapped[uuid.UUID] = _account_id()


class RegisterFeeRunExclusion(Base):
    """A payer somebody took out of a run by hand; nothing of theirs is charged or collected."""

    __tablename__ = "register_fee_run_exclusions"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_runs.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    account_id: Mapped[uuid.UUID] = _account_id()


class RegisterFeeCharge(OfBooks, Base):
    """What somebody owes the club for a period, or for a debit that came back.

    ``person_id`` is who the fee is for, ``payer_person_id`` who pays. A fee for a returned debit
    has no kind and no period. ``to_collect`` asks the next run to debit an open charge.
    """

    __tablename__ = "register_fee_charges"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("status IN ('open', 'paid', 'waived')", name="status"),
        CheckConstraint(
            "(status = 'paid') = (paid_on IS NOT NULL AND paid_via IS NOT NULL)", name="paid"
        ),
        CheckConstraint("paid_via IN ('direct_debit', 'transfer', 'cash')", name="paid_via"),
        CheckConstraint(
            "(status = 'waived') = (waived_on IS NOT NULL) "
            "AND (status = 'waived' OR waive_reason = '')",
            name="waived",
        ),
        CheckConstraint(
            "(fee_kind_id IS NULL) = (period_from IS NULL) "
            "AND (period_from IS NULL) = (period_to IS NULL)",
            name="period",
        ),
        Index("ix_register_fee_charges_account_id_status", "account_id", "status"),
        books_key(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    # The run that charged it; a later one may collect it
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_fee_runs.id", ondelete="SET NULL"), index=True
    )
    payer_person_id: Mapped[uuid.UUID | None] = _person_id()
    payer_name: Mapped[str] = mapped_column(String(250))
    payer_number: Mapped[str] = mapped_column(String(32))
    person_id: Mapped[uuid.UUID | None] = _person_id()
    person_name: Mapped[str] = mapped_column(String(250))
    person_number: Mapped[str] = mapped_column(String(32))
    fee_kind_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_fee_kinds.id"), index=True
    )
    # Name of the kind, or what the charge is for
    title: Mapped[str] = mapped_column(String(100))
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    status: Mapped[FeeChargeStatus] = mapped_column(
        string_enum(FeeChargeStatus), default=FeeChargeStatus.OPEN, server_default="open"
    )
    to_collect: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    paid_on: Mapped[date | None] = mapped_column(Date)
    paid_via: Mapped[PaymentMethod | None] = mapped_column(string_enum(PaymentMethod))
    waived_on: Mapped[date | None] = mapped_column(Date)
    # Why the club does without it; emptied when the data of the person are erased
    waive_reason: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # Transaction of the statement that paid it, when the club keeps its books here
    bank_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_bank_transactions.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class RegisterFeeCoverage(Base):
    """Says that the fee of a person for a period is charged, by itself or by a family fee."""

    __tablename__ = "register_fee_coverage"

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), primary_key=True
    )
    fee_kind_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_kinds.id"), primary_key=True, index=True
    )
    period_from: Mapped[date] = mapped_column(Date, primary_key=True)
    period_to: Mapped[date] = mapped_column(Date)
    charge_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_charges.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = _account_id()


class RegisterFeeDebit(Base):
    """One direct debit of a run: everything a payer owes in one payment.

    ``first_used_before`` and ``last_used_before`` are what the mandate said before the run, so it
    can be put back when the bank refuses the whole file.
    """

    __tablename__ = "register_fee_debits"
    __table_args__ = (
        UniqueConstraint("account_id", "end_to_end_id", name="uq_register_fee_debits_end_to_end"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("sequence IN ('first', 'recurring')", name="sequence"),
        CheckConstraint("return_fee IS NULL OR return_fee >= 0", name="return_fee"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_id()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_runs.id", ondelete="CASCADE"), index=True
    )
    payer_person_id: Mapped[uuid.UUID | None] = _person_id()
    payer_name: Mapped[str] = mapped_column(String(250))
    payer_number: Mapped[str] = mapped_column(String(32))
    holder_name: Mapped[str] = mapped_column(String(250))
    mandate_reference: Mapped[str] = mapped_column(String(35))
    mandate_date: Mapped[date] = mapped_column(Date)
    sequence: Mapped[DebitSequence] = mapped_column(string_enum(DebitSequence))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    end_to_end_id: Mapped[str] = mapped_column(String(35))
    purpose: Mapped[str] = mapped_column(String(140))
    first_used_before: Mapped[date | None] = mapped_column(Date)
    last_used_before: Mapped[date | None] = mapped_column(Date)
    # Set once the bank gave the money back
    returned_on: Mapped[date | None] = mapped_column(Date)
    return_reason: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # What the bank charged the club for it
    return_fee: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))


class RegisterFeeDebitCharge(Base):
    """A charge in a debit; ``active`` until the debit comes back."""

    __tablename__ = "register_fee_debit_charges"
    __table_args__ = (
        # At most one debit at a time may collect a charge
        Index(
            "uq_register_fee_debit_charges_active",
            "charge_id",
            unique=True,
            postgresql_where=text("active"),
        ),
    )

    debit_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_debits.id", ondelete="CASCADE"), primary_key=True
    )
    charge_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fee_charges.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    account_id: Mapped[uuid.UUID] = _account_id()
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
