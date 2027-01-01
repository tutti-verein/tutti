# SPDX-License-Identifier: AGPL-3.0-or-later
"""Models of the books of a club (module "Buchhaltung", #692).

Everything belongs to a set of books (``AccountingBooks``, #1388), one per legal entity of the
account, never to a group: the leading group only decides who works in them
(``AccountModuleGroup``). The references to books and account have no ``CASCADE`` on purpose, nor
has any other reference that would take booked data along. Books are kept for ten years, so whoever
deletes an account or a user must say what happens to them (``groups/account_deletion.py``); groups,
projects and users that are gone leave ``NULL``.

Code names and asks for ``books_id`` only. ``account_id`` is what the tables hung on before; a
trigger (migration 0176) derives it from the books, and the books of a row that an instance of the
version before writes during an update. The column goes with a later version.

What the apps keep offline carries ``change_seq`` from ``accounts.accounting_change_seq``
(``modules/buchhaltung/events.py``); what is deleted leaves an ``AccountingSyncDeletion`` (#706).
Amounts are euros with two decimals, gross unless the name
says otherwise. Bank data is only stored encrypted.

What is locked is also guarded by triggers of the database (migrations 0138, #695, and 0145, #700):
changing or deleting a locked entry, a closed fiscal year, a row of the audit log or an issued
donation receipt fails there, whatever the code does. Only
``groups/retention.allow_deletion`` opens them for a deletion.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.group import Group
from tutti.models.user import User


class VatStatus(StrEnum):
    """How the club stands towards the VAT from a day on."""

    SMALL_BUSINESS = "small_business"  # § 19 UStG
    STANDARD = "standard"


class FiscalYearStatus(StrEnum):
    """Whether a fiscal year still takes entries."""

    OPEN = "open"
    CLOSED = "closed"


class LedgerKind(StrEnum):
    """What a ledger account stands for.

    ``asset`` is something the club buys for years (an instrument): money goes out, but the tax
    adviser writes it off over time. ``tax`` is what goes to and comes from the tax office for the
    VAT. ``money`` belongs to a money account and is never chosen for a line, ``transit`` is money
    that only passes through.
    """

    INCOME = "income"
    EXPENSE = "expense"
    ASSET = "asset"
    MONEY = "money"
    TRANSIT = "transit"
    TAX = "tax"


class Sphere(StrEnum):
    """The four tax areas of a non-profit club (Sphären)."""

    IDEAL = "ideal"
    ASSET_MANAGEMENT = "asset_management"
    PURPOSE_BUSINESS = "purpose_business"
    COMMERCIAL = "commercial"


class TaxKey(StrEnum):
    """Why and how a line is taxed; the properties are in ``modules/buchhaltung/tax.py``.

    "No tax" is several keys, because the cases count differently for the limits of the small
    business and in a VAT return.
    """

    NOT_TAXABLE = "not_taxable"
    EXEMPT = "exempt"
    EXEMPT_COUNTING = "exempt_counting"
    SMALL_BUSINESS = "small_business"
    OUTPUT_REDUCED = "output_reduced"
    OUTPUT_STANDARD = "output_standard"
    INPUT_REDUCED = "input_reduced"
    INPUT_STANDARD = "input_standard"
    REVERSE_CHARGE = "reverse_charge"
    NO_INPUT_TAX = "no_input_tax"


class MoneyAccountKind(StrEnum):
    """Where the money of a money account lies."""

    BANK = "bank"
    CASH = "cash"
    PAYPAL = "paypal"
    OTHER = "other"


class CostCenterKind(StrEnum):
    """Where a cost center comes from."""

    GROUP = "group"
    PROJECT = "project"
    CUSTOM = "custom"


class EntryStatus(StrEnum):
    """State of an entry; a draft has no number and may be deleted."""

    DRAFT = "draft"
    BOOKED = "booked"


class EntryDirection(StrEnum):
    """Whether money comes in, goes out or moves between two money accounts."""

    IN = "in"
    OUT = "out"
    TRANSFER = "transfer"


class AccountingDocumentKind(StrEnum):
    """Kind of a receipt."""

    INVOICE = "invoice"
    RECEIPT = "receipt"
    BANK_STATEMENT = "bank_statement"
    CASH_COUNT = "cash_count"
    DONATION = "donation"
    OTHER = "other"


class ProposalTopic(StrEnum):
    """What another module proposes an entry for; each has a usual ledger account."""

    SCORE_PURCHASE = "score_purchase"
    ITEM_PURCHASE = "item_purchase"
    REPAIR = "repair"
    CASH_DESK = "cash_desk"
    # What members paid out of their own pocket (#699)
    EXPENSE = "expense"
    # What a fee run of the member records collected (#720)
    MEMBERSHIP_FEE = "membership_fee"


class ProposalStatus(StrEnum):
    """State of a proposal from another module."""

    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    # The source changed after the entry was booked, somebody has to look at it
    CHANGED = "changed"


class BankFileFormat(StrEnum):
    """What a statement of the bank was read from."""

    CAMT = "camt"  # CAMT.053, XML or a ZIP with it
    CSV = "csv"


class BankTransactionStatus(StrEnum):
    """Whether a transaction of the bank is in the books."""

    OPEN = "open"
    # Assigned to entries that were there before
    MATCHED = "matched"
    # The entry was made from the transaction
    BOOKED = "booked"


class ExpenseStatus(StrEnum):
    """Where an expense claim of a member stands (#699)."""

    SUBMITTED = "submitted"
    # The treasurer wants to know something, the member answers
    QUESTION = "question"
    # One person has approved it, the amount needs a second one
    SECOND_APPROVAL = "second_approval"
    APPROVED = "approved"
    # In a payment file for the bank
    HANDED_OVER = "handed_over"
    # In the books, so the money has gone out
    REIMBURSED = "reimbursed"
    REJECTED = "rejected"
    # The member does without the money and donates it
    DONATED = "donated"


class DonationKind(StrEnum):
    """What a donor gave (#700)."""

    MONEY = "money"
    IN_KIND = "in_kind"
    # The member did without the money for an expense
    EXPENSE_WAIVER = "expense_waiver"


class DonationOrigin(StrEnum):
    """Where a donated thing comes from, one of the boxes of the official template."""

    BUSINESS = "business"
    PRIVATE = "private"
    UNKNOWN = "unknown"


class NoticeKind(StrEnum):
    """The notice of the tax office a club may confirm donations with."""

    EXEMPTION = "exemption"  # Freistellungsbescheid
    ASSESSMENT = "assessment"  # Anlage zum Körperschaftsteuerbescheid
    STATUTES = "statutes"  # Feststellung nach § 60a AO


class DonationReceiptKind(StrEnum):
    """The official templates of a donation receipt."""

    MONEY = "money"
    IN_KIND = "in_kind"
    COLLECTIVE = "collective"


class ReceiptMail(StrEnum):
    """Where the mail with a donation receipt stands."""

    NONE = "none"
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"


class RecurringRhythm(StrEnum):
    """How often a recurring entry comes due."""

    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    HALF_YEARLY = "half_yearly"
    YEARLY = "yearly"


def _id() -> Mapped[uuid.UUID]:
    """Builds the column of the primary key.

    :return: Mapped column.
    """
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _books_id(*, primary_key: bool = False, index: bool = False) -> Mapped[uuid.UUID]:
    """Builds the reference to the books, without ``CASCADE`` (see the head of the file).

    :param primary_key: For a table with one row per books.
    :param index: For a table without another index that starts with the books.
    :return: Mapped column.
    """
    return mapped_column(
        ForeignKey("accounting_books.id"), primary_key=primary_key, index=index or None
    )


def _account_id(*, ondelete: str | None = None) -> Mapped[uuid.UUID]:
    """Builds the reference to the account, which the database fills in (see the head of the file).

    :param ondelete: What happens to the row with the account, nothing by default.
    :return: Mapped column.
    """
    return mapped_column(
        ForeignKey("accounts.id", ondelete=ondelete), server_default=FetchedValue()
    )


def _user_id() -> Mapped[uuid.UUID | None]:
    """Builds the reference to a user who may be gone one day.

    :return: Mapped column.
    """
    return mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


def _created_at() -> Mapped[datetime]:
    """Builds the column of the creation time.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now)


def _updated_at() -> Mapped[datetime]:
    """Builds the column of the time of the last change.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


def _change_seq() -> Mapped[int]:
    """Builds the column of the change number for the offline sync.

    :return: Mapped column.
    """
    return mapped_column(BigInteger, default=0, server_default=sql_text("0"))


def _text(length: int) -> Mapped[str]:
    """Builds a short text column that is empty instead of ``NULL``.

    :param length: Longest value.
    :return: Mapped column.
    """
    return mapped_column(String(length), default="", server_default="")


def _amount() -> Mapped[Decimal]:
    """Builds a column for euros, two decimals.

    :return: Mapped column.
    """
    return mapped_column(Numeric(10, 2))


class AccountingBooks(Base):
    """One set of books: that of a legal entity, e.g. of the club or of its friends' association.

    Every account has its main books from the start, a trigger creates them with the account; they
    carry the id of the account, which kept every row and every hash of the audit log valid when the
    books became a level of their own (#1388). ``name`` is the legal entity, empty for the club
    itself, which is called like the account. Rows go with their account, but only without content:
    what refers to the books has no ``CASCADE``.
    """

    __tablename__ = "accounting_books"
    # Groups refer to both columns
    __table_args__ = (UniqueConstraint("id", "account_id"),)

    id: Mapped[uuid.UUID] = _id()
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = _text(200)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingSettings(Base):
    """Settings of the books, one row per books, created when they are first needed.

    ``nonprofit`` decides whether the limit of § 64 Abs. 3 AO applies. The DATEV numbers and
    ``account_number_length`` come from the tax adviser; the accounts of the SKR 42 have five
    digits. ``chart`` names the shipped chart of accounts the club started with, empty for an own
    one. Up to and including ``locked_until`` nothing can be booked, changed or deleted (#695).
    ``integrity_findings`` is what the last check of the locked books found (``audit.check_books``),
    ``NULL`` when everything was right. ``last_claim_number`` counts the expense claims, so the
    number of a deleted one is never given again.
    """

    __tablename__ = "accounting_settings"
    __table_args__ = (
        CheckConstraint("fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_year_start_month"),
        CheckConstraint("account_number_length BETWEEN 4 AND 8", name="account_number_length"),
    )

    books_id: Mapped[uuid.UUID] = _books_id(primary_key=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    fiscal_year_start_month: Mapped[int] = mapped_column(
        SmallInteger, default=1, server_default=sql_text("1")
    )
    nonprofit: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    tax_number: Mapped[str] = _text(30)
    tax_office: Mapped[str] = _text(100)
    datev_consultant_number: Mapped[str] = _text(7)
    datev_client_number: Mapped[str] = _text(5)
    account_number_length: Mapped[int] = mapped_column(
        SmallInteger, default=5, server_default=sql_text("5")
    )
    chart: Mapped[str] = _text(16)
    locked_until: Mapped[date | None] = mapped_column(Date)
    # From this amount on an expense claim needs two people (#699), empty for one
    second_approval_from: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # What the blank sheet for expenses on paper says (#1429): where to hand it in, empty for the
    # built-in sentence, and the text at the bottom
    expense_sheet_note: Mapped[str] = _text(1000)
    expense_sheet_footer: Mapped[str] = _text(1000)
    # Day the treasurers last got the mail about new expense claims
    expenses_told_on: Mapped[date | None] = mapped_column(Date)
    last_claim_number: Mapped[int] = mapped_column(Integer, default=0, server_default=sql_text("0"))
    integrity_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    integrity_findings: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingVatPeriod(Base):
    """The VAT status of the club from a day on, until the next row starts.

    A status may change in the middle of a year (over 100,000 euros), so older entries keep the
    one of their day: the day of the service decides, else the date of the document. Without a row
    the club is a small business.
    """

    __tablename__ = "accounting_vat_periods"
    __table_args__ = (
        UniqueConstraint(
            "books_id", "valid_from", name="uq_accounting_vat_periods_books_id_valid_from"
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    valid_from: Mapped[date] = mapped_column(Date)
    status: Mapped[VatStatus] = mapped_column(string_enum(VatStatus))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingFiscalYear(Base):
    """A fiscal year with the counter of its document numbers.

    ``name`` is the first part of the number (``2027-0042``). ``last_number`` is raised under a
    row lock when an entry is booked, so the numbers have no gaps. That years do not overlap is
    checked in ``years.create_fiscal_year``.
    """

    __tablename__ = "accounting_fiscal_years"
    __table_args__ = (
        UniqueConstraint("books_id", "name", name="uq_accounting_fiscal_years_books_id_name"),
        CheckConstraint("ends_on > starts_on", name="ends_after_start"),
        Index("ix_accounting_fiscal_years_books_id_starts_on", "books_id", "starts_on"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    name: Mapped[str] = mapped_column(String(20))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    status: Mapped[FiscalYearStatus] = mapped_column(
        string_enum(FiscalYearStatus), default=FiscalYearStatus.OPEN, server_default="open"
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[uuid.UUID | None] = _user_id()
    last_number: Mapped[int] = mapped_column(Integer, default=0, server_default=sql_text("0"))
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    # Only for reading, the offline sync delivers both with the year (#1064)
    opening_balances: Mapped[list["AccountingOpeningBalance"]] = relationship(
        viewonly=True, order_by="AccountingOpeningBalance.id"
    )
    budget_lines: Mapped[list["AccountingBudgetLine"]] = relationship(
        viewonly=True, order_by="AccountingBudgetLine.id"
    )


class AccountingLedgerGroup(Base):
    """A group of ledger accounts, e.g. "Noten und Instrumente" (#701).

    The budget may be planned per group and the report for the assembly (#703) is ordered by them.
    A group is for income or for expenses, ``position`` is its place among those of its side.
    """

    __tablename__ = "accounting_ledger_groups"
    __table_args__ = (
        UniqueConstraint(
            "books_id", "direction", "name", name="uq_accounting_ledger_groups_books_id_name"
        ),
        CheckConstraint("direction <> 'transfer'", name="has_side"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    name: Mapped[str] = mapped_column(String(100))
    direction: Mapped[EntryDirection] = mapped_column(string_enum(EntryDirection))
    position: Mapped[int] = mapped_column(SmallInteger)
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingLedgerAccount(Base):
    """A ledger account (Sachkonto) of the chart of accounts.

    ``sphere`` and ``default_tax_key`` are the defaults of a line, a line may differ. An archived
    account is no longer offered but stays on old entries. ``ledger_group_id`` is the group it is
    planned and reported with, on the side its kind belongs to.
    """

    __tablename__ = "accounting_ledger_accounts"
    __table_args__ = (
        UniqueConstraint(
            "books_id", "number", name="uq_accounting_ledger_accounts_books_id_number"
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    number: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[LedgerKind] = mapped_column(string_enum(LedgerKind))
    sphere: Mapped[Sphere | None] = mapped_column(string_enum(Sphere))
    default_tax_key: Mapped[TaxKey | None] = mapped_column(string_enum(TaxKey))
    ledger_group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_groups.id", ondelete="SET NULL"), index=True
    )
    from_chart: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingMoneyAccount(Base):
    """A bank account, a cash box or another place where money of the club lies.

    The IBAN is only stored encrypted (``iban_token``, see ``data_crypto``); ``iban_hint`` keeps
    the country and the last four digits for the masked display. ``csv_mapping`` says which columns
    of a CSV file of this bank mean what (#696, ``modules/buchhaltung/bank_csv.CsvMapping``).
    """

    __tablename__ = "accounting_money_accounts"
    __table_args__ = (Index("ix_accounting_money_accounts_books_id", "books_id"),)

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[MoneyAccountKind] = mapped_column(string_enum(MoneyAccountKind))
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = _text(40)
    csv_mapping: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped[AccountingLedgerAccount] = relationship()


class AccountingProposalAccount(Base):
    """The usual ledger account of the proposals for one topic, chosen in the setup (#693)."""

    __tablename__ = "accounting_proposal_accounts"

    books_id: Mapped[uuid.UUID] = _books_id(primary_key=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    topic: Mapped[ProposalTopic] = mapped_column(string_enum(ProposalTopic), primary_key=True)
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingOpeningBalance(Base):
    """What a money account held at the start of a fiscal year; may be negative."""

    __tablename__ = "accounting_opening_balances"
    __table_args__ = (
        UniqueConstraint(
            "fiscal_year_id",
            "money_account_id",
            name="uq_accounting_opening_balances_year_money_account",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_fiscal_years.id"))
    money_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    amount: Mapped[Decimal] = _amount()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingCostCenter(Base):
    """A cost center: a group of the club, a project of the planning or something of its own.

    ``code`` is the short form for DATEV, where it goes into the field KOST2: the SKR 42 keeps
    KOST1 for the sphere. Group and project may be deleted, the cost center and its entries stay.
    """

    __tablename__ = "accounting_cost_centers"
    __table_args__ = (
        UniqueConstraint("books_id", "code", name="uq_accounting_cost_centers_books_id_code"),
        # One cost center per group and per project; rows without one do not get in the way. With
        # the account, because a group may move to another club while its cost center stays
        UniqueConstraint(
            "books_id", "group_id", name="uq_accounting_cost_centers_books_id_group_id"
        ),
        UniqueConstraint(
            "books_id",
            "planning_project_id",
            name="uq_accounting_cost_centers_books_id_project",
        ),
        Index("ix_accounting_cost_centers_group_id", "group_id"),
        Index("ix_accounting_cost_centers_planning_project_id", "planning_project_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(36))
    kind: Mapped[CostCenterKind] = mapped_column(string_enum(CostCenterKind))
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="SET NULL"))
    planning_project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("planning_projects.id", ondelete="SET NULL")
    )
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingBudgetLine(Base):
    """What a club plans to take in or spend in a fiscal year (#701).

    Planned for a ledger account or for a whole group of them, and for a cost center; without one
    the line is about entries that name none. ``amount`` is positive, whether it is income or an
    expense follows from the account or the group. Goes with a deleted fiscal year.
    """

    __tablename__ = "accounting_budget_lines"
    __table_args__ = (
        # One plan per account or group and cost center, also where one of them is missing
        UniqueConstraint(
            "fiscal_year_id",
            "ledger_account_id",
            "ledger_group_id",
            "cost_center_id",
            name="uq_accounting_budget_lines_target",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "(ledger_account_id IS NULL) <> (ledger_group_id IS NULL)", name="account_or_group"
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_fiscal_years.id", ondelete="CASCADE")
    )
    ledger_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    ledger_group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_groups.id"), index=True
    )
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    amount: Mapped[Decimal] = _amount()
    note: Mapped[str] = _text(200)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped[AccountingLedgerAccount | None] = relationship(viewonly=True)
    ledger_group: Mapped[AccountingLedgerGroup | None] = relationship(viewonly=True)
    cost_center: Mapped[AccountingCostCenter | None] = relationship(viewonly=True)


class AccountingEntryDocument(Base):
    """Links an entry to a receipt: one receipt may cover several entries and the other way round.

    Goes with a deleted draft. The reference to the receipt has no ``CASCADE``, a receipt of an
    entry cannot be deleted.
    """

    __tablename__ = "accounting_entry_documents"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_entries.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_documents.id"), primary_key=True, index=True
    )
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    created_at: Mapped[datetime] = _created_at()


class AccountingDocument(Base):
    """A receipt: an own upload or a file of another module.

    ``storage_key`` names the own file below ``accounts/<account>/accounting/``,
    ``source_storage_key`` the file of another module, which is not copied (decision of
    22.12.2026). Exactly one of them is set. ``size`` counts in the storage of the account only for
    the own file, the other one is counted by its module. ``datev_guid`` is the name of the
    document in an export to DATEV.
    """

    __tablename__ = "accounting_documents"
    __table_args__ = (
        CheckConstraint(
            "(storage_key IS NULL) <> (source_storage_key IS NULL)", name="one_storage_key"
        ),
        Index("ix_accounting_documents_books_id_sha256", "books_id", "sha256"),
        Index("ix_accounting_documents_books_id_change_seq", "books_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    storage_key: Mapped[str | None] = mapped_column(String(300))
    source_storage_key: Mapped[str | None] = mapped_column(String(300), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[AccountingDocumentKind] = mapped_column(string_enum(AccountingDocumentKind))
    document_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    issuer: Mapped[str] = _text(200)
    datev_guid: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4)
    # When a check found the file missing or different from ``sha256``, empty while it is fine
    file_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_by_id: Mapped[uuid.UUID | None] = _user_id()
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingEntry(Base):
    """An entry in the books: money that came in, went out or moved between two money accounts.

    ``booked_on`` is the day of the payment and decides the fiscal year; the year and the number
    are only set when the draft is booked. ``service_date`` is the day of the service when it
    differs from ``document_date``, it decides the VAT status. ``external_reference`` is the
    invoice number of the issuer. ``no_document_reason`` says why there is no receipt; without one a
    booked entry needs a receipt (decision of 22.12.2026). ``amount`` is positive, only a reversal
    (``reversal_of_id``) is negative. ``version`` counts every change, whoever saves sends the
    version they saw. ``locked_at`` and ``exported_at`` are set by locking (#695) and by the
    export (#703). A draft of a recurring entry (#1004) names its template and the date it was made
    for, which stays when somebody moves the draft to another day.
    """

    __tablename__ = "accounting_entries"
    __table_args__ = (
        UniqueConstraint(
            "fiscal_year_id", "number", name="uq_accounting_entries_fiscal_year_id_number"
        ),
        UniqueConstraint("reversal_of_id", name="uq_accounting_entries_reversal_of_id"),
        # One draft per date, whatever runs at the same time (#1004)
        UniqueConstraint(
            "recurring_entry_id", "recurring_on", name="uq_accounting_entries_recurring"
        ),
        CheckConstraint(
            "(status = 'booked') = (number IS NOT NULL AND fiscal_year_id IS NOT NULL)",
            name="booked_has_number",
        ),
        CheckConstraint(
            "(direction = 'transfer') = (transfer_money_account_id IS NOT NULL)",
            name="transfer_has_target",
        ),
        CheckConstraint("transfer_money_account_id <> money_account_id", name="transfer_moves"),
        # A locked reversal outlives the entry it reversed when that expires first (#695)
        CheckConstraint(
            "amount > 0 OR reversal_of_id IS NOT NULL OR locked_at IS NOT NULL",
            name="amount_positive",
        ),
        Index("ix_accounting_entries_books_id_booked_on", "books_id", "booked_on"),
        Index("ix_accounting_entries_books_id_change_seq", "books_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    fiscal_year_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_fiscal_years.id")
    )
    number: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[EntryStatus] = mapped_column(
        string_enum(EntryStatus), default=EntryStatus.DRAFT, server_default="draft"
    )
    booked_on: Mapped[date] = mapped_column(Date)
    document_date: Mapped[date | None] = mapped_column(Date)
    service_date: Mapped[date | None] = mapped_column(Date)
    document_number: Mapped[str] = _text(50)
    external_reference: Mapped[str] = _text(100)
    counterparty: Mapped[str] = _text(200)
    text: Mapped[str] = _text(500)
    no_document_reason: Mapped[str] = _text(200)
    money_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    direction: Mapped[EntryDirection] = mapped_column(string_enum(EntryDirection))
    transfer_money_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    amount: Mapped[Decimal] = _amount()
    reversal_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounting_entries.id"))
    recurring_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_recurring_entries.id", ondelete="SET NULL")
    )
    recurring_on: Mapped[date | None] = mapped_column(Date)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booked_by_id: Mapped[uuid.UUID | None] = _user_id()
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default=sql_text("0"))
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    fiscal_year: Mapped[AccountingFiscalYear | None] = relationship()
    # For showing the names only, an entry is changed through the ids
    money_account: Mapped[AccountingMoneyAccount] = relationship(
        foreign_keys=[money_account_id], viewonly=True
    )
    transfer_money_account: Mapped[AccountingMoneyAccount | None] = relationship(
        foreign_keys=[transfer_money_account_id], viewonly=True
    )
    lines: Mapped[list["AccountingEntryLine"]] = relationship(
        order_by="AccountingEntryLine.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    documents: Mapped[list[AccountingDocument]] = relationship(
        secondary="accounting_entry_documents",
        order_by=AccountingDocument.created_at,
        viewonly=True,
    )

    recurring_entry: Mapped["AccountingRecurringEntry | None"] = relationship(viewonly=True)
    # Purchases of other modules it was made from or is linked with (#697)
    proposals: Mapped[list["AccountingProposal"]] = relationship(
        viewonly=True, order_by="AccountingProposal.occurred_on, AccountingProposal.id"
    )
    bank_transactions: Mapped[list["AccountingBankTransaction"]] = relationship(
        secondary="accounting_bank_links",
        order_by="AccountingBankTransaction.booked_on",
        viewonly=True,
    )

    # The entry that takes this one back, and the one this entry takes back
    reversed_by: Mapped["AccountingEntry | None"] = relationship(
        foreign_keys=[reversal_of_id], back_populates="reversal_of", viewonly=True, uselist=False
    )
    reversal_of: Mapped["AccountingEntry | None"] = relationship(
        foreign_keys=[reversal_of_id],
        remote_side=[id],
        back_populates="reversed_by",
        viewonly=True,
    )

    @property
    def display_number(self) -> str:
        """Builds the document number people see.

        :return: ``2027-0042``, empty for a draft.
        """
        if self.number is None or self.fiscal_year is None:
            return ""
        return f"{self.fiscal_year.name}-{self.number:04d}"


class AccountingEntryLine(Base):
    """A part of an entry with its own ledger account, cost center and tax.

    The lines add up to the amount of the entry; a single one may be negative (a fee that was kept
    back). ``tax_rate`` is stored in percent, so a later change of the law does not touch old
    entries. With ``reverse_charge`` nothing is included in ``amount``: ``net_amount`` equals it
    and ``tax_amount`` is what the club owes on top.
    """

    __tablename__ = "accounting_entry_lines"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_not_zero"),
        Index("ix_accounting_entry_lines_entry_id_position", "entry_id", "position"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_entries.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    sphere: Mapped[Sphere | None] = mapped_column(string_enum(Sphere))
    tax_key: Mapped[TaxKey] = mapped_column(string_enum(TaxKey))
    tax_rate: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), default=0, server_default=sql_text("0")
    )
    amount: Mapped[Decimal] = _amount()
    net_amount: Mapped[Decimal] = _amount()
    tax_amount: Mapped[Decimal] = _amount()
    text: Mapped[str] = _text(200)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped[AccountingLedgerAccount] = relationship()
    cost_center: Mapped[AccountingCostCenter | None] = relationship()


class AccountingProposal(Base):
    """A proposal for an entry that another module makes, e.g. for the purchase of a score set.

    One per source object (``source_kind`` and ``source_id``, no foreign key: the source belongs
    to another module and may be deleted). ``group_id`` is the group it comes from,
    ``external_reference`` the number of the invoice. ``reason`` says why it was rejected;
    ``decided_at`` and ``decided_by_id`` who rejected it, took it over or confirmed a change last.
    """

    __tablename__ = "accounting_proposals"
    __table_args__ = (
        UniqueConstraint(
            "books_id", "source_kind", "source_id", name="uq_accounting_proposals_source"
        ),
        Index("ix_accounting_proposals_books_id_status", "books_id", "status"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    source_kind: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[uuid.UUID] = mapped_column()
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), index=True
    )
    direction: Mapped[EntryDirection] = mapped_column(string_enum(EntryDirection))
    amount: Mapped[Decimal] = _amount()
    occurred_on: Mapped[date | None] = mapped_column(Date)
    text: Mapped[str] = _text(500)
    counterparty: Mapped[str] = _text(200)
    external_reference: Mapped[str] = _text(100)
    # Where the money went, when the source knows it (a cash register, #698)
    money_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_money_accounts.id", ondelete="SET NULL"), index=True
    )
    # With the old value at hand, the receipt it leaves waits again (buchhaltung/events.py)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_documents.id"), index=True, active_history=True
    )
    status: Mapped[ProposalStatus] = mapped_column(
        string_enum(ProposalStatus), default=ProposalStatus.OPEN, server_default="open"
    )
    # A draft made from the proposal may be deleted again, the proposal stays. While the proposal
    # is open, this is the reversed entry it was in before
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_entries.id", ondelete="SET NULL"), index=True
    )
    reason: Mapped[str] = _text(200)
    # The source is gone or has no amount any more; the treasurer has to hear of that only once
    withdrawn: Mapped[bool] = mapped_column(default=False, server_default=false())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[uuid.UUID | None] = _user_id()
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    lines: Mapped[list["AccountingProposalLine"]] = relationship(
        order_by="AccountingProposalLine.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    # Only for reading, the services set the ids
    group: Mapped["Group | None"] = relationship(viewonly=True)
    document: Mapped["AccountingDocument | None"] = relationship(viewonly=True)
    entry: Mapped["AccountingEntry | None"] = relationship(viewonly=True)
    decided_by: Mapped["User | None"] = relationship(viewonly=True)
    money_account: Mapped["AccountingMoneyAccount | None"] = relationship(viewonly=True)


class AccountingProposalLine(Base):
    """A part of a proposal, e.g. the food and the drinks of a cash desk (#698).

    Everything but the amount is a suggestion and may be missing.
    """

    __tablename__ = "accounting_proposal_lines"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_not_zero"),
        Index("ix_accounting_proposal_lines_proposal_id_position", "proposal_id", "position"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_proposals.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    text: Mapped[str] = _text(200)
    ledger_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    sphere: Mapped[Sphere | None] = mapped_column(string_enum(Sphere))
    tax_key: Mapped[TaxKey | None] = mapped_column(string_enum(TaxKey))
    amount: Mapped[Decimal] = _amount()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped["AccountingLedgerAccount | None"] = relationship(viewonly=True)
    cost_center: Mapped["AccountingCostCenter | None"] = relationship(viewonly=True)


class AccountingRecurringEntry(Base):
    """Template of a payment that comes again and again (#1004), e.g. the rent of the hall.

    On ``next_on`` the nightly run makes a draft of it and moves on by the rhythm; it never books.
    ``due_day`` is the day of the month the dates were chosen with, so a payment on the 31st comes
    back to it after a shorter month. After ``ends_on`` nothing is made any more. Everything else
    is what the draft gets; ``tax_key`` and ``sphere`` of a line stay empty for the usual ones of
    the ledger account, which are looked up for every date anew.
    """

    __tablename__ = "accounting_recurring_entries"
    __table_args__ = (
        CheckConstraint("due_day BETWEEN 1 AND 31", name="due_day"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(direction = 'transfer') = (transfer_money_account_id IS NOT NULL)",
            name="transfer_has_target",
        ),
        CheckConstraint("transfer_money_account_id <> money_account_id", name="transfer_moves"),
        Index("ix_accounting_recurring_entries_books_id_next_on", "books_id", "next_on"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    name: Mapped[str] = mapped_column(String(200))
    rhythm: Mapped[RecurringRhythm] = mapped_column(string_enum(RecurringRhythm))
    next_on: Mapped[date] = mapped_column(Date)
    due_day: Mapped[int] = mapped_column(SmallInteger)
    ends_on: Mapped[date | None] = mapped_column(Date)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    direction: Mapped[EntryDirection] = mapped_column(string_enum(EntryDirection))
    amount: Mapped[Decimal] = _amount()
    money_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    transfer_money_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    counterparty: Mapped[str] = _text(200)
    text: Mapped[str] = _text(500)
    no_document_reason: Mapped[str] = _text(200)
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    money_account: Mapped[AccountingMoneyAccount] = relationship(
        foreign_keys=[money_account_id], viewonly=True
    )
    transfer_money_account: Mapped[AccountingMoneyAccount | None] = relationship(
        foreign_keys=[transfer_money_account_id], viewonly=True
    )
    lines: Mapped[list["AccountingRecurringLine"]] = relationship(
        order_by="AccountingRecurringLine.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def ended(self) -> bool:
        """Tells whether no date is left.

        :return: Whether the next date lies behind the last one.
        """
        return self.ends_on is not None and self.next_on > self.ends_on


class AccountingRecurringLine(Base):
    """A line of a recurring entry (#1004)."""

    __tablename__ = "accounting_recurring_lines"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_not_zero"),
        Index(
            "ix_accounting_recurring_lines_recurring_entry_id_position",
            "recurring_entry_id",
            "position",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    recurring_entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_recurring_entries.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    sphere: Mapped[Sphere | None] = mapped_column(string_enum(Sphere))
    tax_key: Mapped[TaxKey | None] = mapped_column(string_enum(TaxKey))
    amount: Mapped[Decimal] = _amount()
    text: Mapped[str] = _text(200)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped[AccountingLedgerAccount] = relationship(viewonly=True)
    cost_center: Mapped[AccountingCostCenter | None] = relationship(viewonly=True)


class AccountingBankImport(Base):
    """A statement of the bank somebody uploaded (#696).

    The file is kept as a receipt of kind ``bank_statement``. Balances are only there when the file
    names them, a CSV file often does not. ``turnover`` adds up every transaction of the file, also
    the ones that were known already (``duplicate_count``); ``ignored_count`` are rows that never
    moved money on the account: reserved ones and other currencies.
    """

    __tablename__ = "accounting_bank_imports"
    __table_args__ = (
        UniqueConstraint("document_id", name="uq_accounting_bank_imports_document_id"),
        Index("ix_accounting_bank_imports_books_id", "books_id"),
        Index("ix_accounting_bank_imports_money_account_id_ends_on", "money_account_id", "ends_on"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    money_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_money_accounts.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_documents.id"))
    file_format: Mapped[BankFileFormat] = mapped_column(string_enum(BankFileFormat))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    opening_balance: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    closing_balance: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    turnover: Mapped[Decimal] = _amount()
    transaction_count: Mapped[int] = mapped_column(Integer)
    duplicate_count: Mapped[int] = mapped_column(Integer)
    ignored_count: Mapped[int] = mapped_column(Integer)
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = _created_at()

    money_account: Mapped[AccountingMoneyAccount] = relationship(viewonly=True)
    document: Mapped[AccountingDocument] = relationship(viewonly=True)


class AccountingBankTransaction(Base):
    """A transaction of a statement (#696); ``amount`` is negative for money that went out.

    ``fee`` is what the provider kept back, usually negative; it is part of ``amount``.
    ``fingerprint`` is the hash of day, amount and purpose and finds the same transaction in
    another file, ``reference`` is the one of the bank. The IBAN of the other side is only stored
    encrypted, like that of a money account.
    """

    __tablename__ = "accounting_bank_transactions"
    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_not_zero"),
        Index("ix_accounting_bank_transactions_books_id_status", "books_id", "status"),
        Index("ix_accounting_bank_transactions_import_id", "import_id"),
        Index(
            "ix_accounting_bank_transactions_money_account_id_booked_on",
            "money_account_id",
            "booked_on",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    money_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_money_accounts.id"))
    import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_bank_imports.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    booked_on: Mapped[date] = mapped_column(Date)
    value_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal] = _amount()
    fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    counterparty: Mapped[str] = _text(200)
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = _text(40)
    purpose: Mapped[str] = _text(1000)
    booking_text: Mapped[str] = _text(100)
    reference: Mapped[str] = _text(100)
    # Our own reference the bank gave back: of a single payment, or of a payment file (#699)
    payment_reference: Mapped[str] = _text(35)
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[BankTransactionStatus] = mapped_column(
        string_enum(BankTransactionStatus),
        default=BankTransactionStatus.OPEN,
        server_default="open",
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    money_account: Mapped[AccountingMoneyAccount] = relationship(viewonly=True)
    bank_import: Mapped[AccountingBankImport] = relationship(viewonly=True)
    entries: Mapped[list[AccountingEntry]] = relationship(
        secondary="accounting_bank_links",
        order_by=AccountingEntry.booked_on,
        viewonly=True,
    )


class AccountingBankLink(Base):
    """Assigns a transaction of the bank to an entry (#696).

    One transaction may pay several entries and the other way round; whoever is assigned together
    is linked each with each. A transfer has a transaction on both of its money accounts.
    """

    __tablename__ = "accounting_bank_links"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_bank_transactions.id", ondelete="CASCADE"), primary_key=True
    )
    entry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_entries.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = _created_at()


class AccountingBankRule(Base):
    """Says how transactions of an IBAN or with a text are booked (#696).

    With both, both have to fit. A rule only fills in the form of a new entry.
    """

    __tablename__ = "accounting_bank_rules"
    __table_args__ = (
        CheckConstraint("iban_token <> '' OR search_text <> ''", name="has_condition"),
        CheckConstraint("direction <> 'transfer'", name="no_transfer"),
        Index("ix_accounting_bank_rules_books_id", "books_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    direction: Mapped[EntryDirection] = mapped_column(string_enum(EntryDirection))
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = _text(40)
    # Whose IBAN it is, as the bank wrote it; only for the list of the rules
    counterparty: Mapped[str] = _text(200)
    search_text: Mapped[str] = _text(100)
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    ledger_account: Mapped[AccountingLedgerAccount] = relationship(viewonly=True)
    cost_center: Mapped[AccountingCostCenter | None] = relationship(viewonly=True)


class AccountingExpensePayment(Base):
    """A payment file for the bank with several expense claims (#699).

    The file itself is not kept: it is built from the claims whenever somebody downloads it, with
    the same ``reference``, by which the bank notices a second upload and the statement import
    recognises the debit. When a claim leaves it, the file is another one: ``reference`` counts on
    and ``created_at``, the time in the file, is the one of the change (#1261). Who pays
    (``debtor_name`` and the encrypted ``iban_token``) is kept as it was when the payment was made:
    a file with this ``reference`` has to stay the same when the club or the IBAN of its money
    account changes. Both are empty in books imported from an older export, then those of today
    count.
    """

    __tablename__ = "accounting_expense_payments"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_accounting_expense_payments_reference"),
        Index("ix_accounting_expense_payments_books_id", "books_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    money_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_money_accounts.id"), index=True
    )
    reference: Mapped[str] = mapped_column(String(35))
    execute_on: Mapped[date] = mapped_column(Date)
    debtor_name: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = _text(40)
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = _created_at()

    money_account: Mapped[AccountingMoneyAccount] = relationship(viewonly=True)
    created_by: Mapped["User | None"] = relationship(viewonly=True)


class AccountingExpenseClaim(Base):
    """Money a member paid for the club and wants back (#699).

    ``user_id`` is the member, ``member_name`` stays when they are gone; ``created_by_id`` is
    somebody else when the treasurer entered it. The receipt is a file of its own
    (``storage_key``), the books refer to it once the claim is approved. The IBAN is only stored
    encrypted and forgotten some time after the claim is done. ``ledger_account_id`` is what the
    treasurer books it on. ``question`` and ``answer`` hold the last round only, ``reason`` says
    why it was rejected. ``notice`` names the mail that still has to go to the member,
    ``told_at`` when the treasurers were told of the claim. ``client_id`` is the id an app chose
    for a claim written offline: sending it again changes nothing (#706).
    """

    __tablename__ = "accounting_expense_claims"
    __table_args__ = (
        UniqueConstraint("books_id", "number", name="uq_accounting_expense_claims_number"),
        UniqueConstraint("books_id", "client_id", name="uq_accounting_expense_claims_client_id"),
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_accounting_expense_claims_books_id_status", "books_id", "status"),
        Index("ix_accounting_expense_claims_user_id", "user_id"),
        Index(
            "ix_accounting_expense_claims_notice",
            "notice",
            postgresql_where=sql_text("notice <> ''"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    client_id: Mapped[uuid.UUID | None] = mapped_column()
    number: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[uuid.UUID | None] = _user_id()
    member_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[ExpenseStatus] = mapped_column(
        string_enum(ExpenseStatus), default=ExpenseStatus.SUBMITTED, server_default="submitted"
    )
    amount: Mapped[Decimal] = _amount()
    spent_on: Mapped[date] = mapped_column(Date)
    purpose: Mapped[str] = mapped_column(String(200))
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id"), index=True
    )
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = _text(40)
    account_holder: Mapped[str] = _text(70)
    # The member does without the money, the approval makes a donation of it
    donate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    storage_key: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(BigInteger)
    question: Mapped[str] = _text(500)
    answer: Mapped[str] = _text(500)
    reason: Mapped[str] = _text(500)
    ledger_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_ledger_accounts.id"), index=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[uuid.UUID | None] = _user_id()
    second_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    second_approved_by_id: Mapped[uuid.UUID | None] = _user_id()
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_expense_payments.id"), index=True
    )
    # When it was rejected, donated or reimbursed; the IBAN goes some time later
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notice: Mapped[str] = _text(16)
    notice_tries: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=sql_text("0"))
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    # Only for reading, the services set the ids
    user: Mapped["User | None"] = relationship(
        foreign_keys="AccountingExpenseClaim.user_id", viewonly=True
    )
    created_by: Mapped["User | None"] = relationship(
        foreign_keys="AccountingExpenseClaim.created_by_id", viewonly=True
    )
    approved_by: Mapped["User | None"] = relationship(
        foreign_keys="AccountingExpenseClaim.approved_by_id", viewonly=True
    )
    second_approved_by: Mapped["User | None"] = relationship(
        foreign_keys="AccountingExpenseClaim.second_approved_by_id", viewonly=True
    )
    cost_center: Mapped[AccountingCostCenter | None] = relationship(viewonly=True)
    ledger_account: Mapped[AccountingLedgerAccount | None] = relationship(viewonly=True)
    payment: Mapped[AccountingExpensePayment | None] = relationship(viewonly=True)

    @property
    def label(self) -> str:
        """Names the claim, also in the purpose of its payment, where the import looks for it.

        :return: For example ``AL-00017``.
        """
        return f"AL-{self.number:05d}"


class AccountingExpenseDraft(Base):
    """An expense claim a member has not handed in yet (#707), only they see it.

    It may miss anything, also the receipt; ``expense_drafts.submit_draft`` makes a claim of it once
    all is there, and the file moves along. There are no bank data in it: handing in takes the ones
    the member typed or those kept for them. ``version`` counts the changes.
    """

    __tablename__ = "accounting_expense_drafts"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_accounting_expense_drafts_books_id_user_id", "books_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, server_default=sql_text("1"))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    spent_on: Mapped[date | None] = mapped_column(Date)
    purpose: Mapped[str] = _text(200)
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_cost_centers.id", ondelete="SET NULL"), index=True
    )
    donate: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    storage_key: Mapped[str | None] = mapped_column(String(300))
    filename: Mapped[str] = _text(255)
    content_type: Mapped[str] = _text(100)
    size: Mapped[int] = mapped_column(BigInteger, default=0, server_default=sql_text("0"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    cost_center: Mapped[AccountingCostCenter | None] = relationship(viewonly=True)


class AccountingPayoutDetails(Base):
    """Where a member wants their money, remembered for the next claim until they delete it (#699).

    The IBAN is only stored encrypted.
    """

    __tablename__ = "accounting_payout_details"

    books_id: Mapped[uuid.UUID] = _books_id(primary_key=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    iban_token: Mapped[str] = mapped_column(Text)
    iban_hint: Mapped[str] = mapped_column(String(40))
    account_holder: Mapped[str] = mapped_column(String(70))
    updated_at: Mapped[datetime] = _updated_at()


class AccountingDonationSettings(Base):
    """What a club needs to confirm donations, one row per books (#700).

    Tax number and tax office are in ``AccountingSettings``. ``fees_deductible`` is false for a club
    whose membership fees cannot be deducted (§ 10b Abs. 1 Satz 8 EStG, music for leisure is one):
    its receipts confirm that the gift is no fee. ``machine_reported_on`` is the day the club told
    the tax office that its receipts are made without a signature by hand (R 10b.1 Abs. 4 EStR);
    only then the picture of the signature is printed and a receipt may go out by mail.
    """

    __tablename__ = "accounting_donation_settings"

    books_id: Mapped[uuid.UUID] = _books_id(primary_key=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    club_name: Mapped[str] = _text(200)
    street: Mapped[str] = _text(200)
    postal_code: Mapped[str] = _text(32)
    city: Mapped[str] = _text(120)
    notice_kind: Mapped[NoticeKind | None] = mapped_column(string_enum(NoticeKind))
    notice_date: Mapped[date | None] = mapped_column(Date)
    # Last assessment period the notice covers, as it is written there; not for § 60a AO
    notice_period: Mapped[str] = _text(40)
    purposes: Mapped[str] = _text(400)
    fees_deductible: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    machine_reported_on: Mapped[date | None] = mapped_column(Date)
    signer: Mapped[str] = _text(120)
    signature_key: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingDonor(Base):
    """Somebody who gave something to the club (#700).

    ``person_id`` links the member register: name and address then come from there and are copied
    here whenever they are used, so the donor keeps them once the person is erased. A company has
    its whole name in ``name``. ``user_id`` finds the donor of an expense somebody does not want
    back.
    """

    __tablename__ = "accounting_donors"
    __table_args__ = (
        UniqueConstraint("books_id", "person_id", name="uq_accounting_donors_person_id"),
        Index("ix_accounting_donors_books_id_name", "books_id", "name"),
        Index("ix_accounting_donors_person_id", "person_id"),
        Index("ix_accounting_donors_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL")
    )
    user_id: Mapped[uuid.UUID | None] = _user_id()
    name: Mapped[str] = mapped_column(String(250))
    street: Mapped[str] = _text(200)
    postal_code: Mapped[str] = _text(32)
    city: Mapped[str] = _text(120)
    country: Mapped[str] = _text(120)
    email: Mapped[str] = _text(254)
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class AccountingDonation(Base):
    """A gift of a donor: money, a thing or an expense they do not want back (#700).

    ``entry_id`` is the entry money came in with; one entry may hold several donations.
    ``claim_id`` is the expense claim of a waiver. The columns from ``description`` on are only for
    a thing, ``amount`` is its value then. ``valuation`` says how that was found.
    """

    __tablename__ = "accounting_donations"
    __table_args__ = (
        UniqueConstraint("claim_id", name="uq_accounting_donations_claim_id"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("entry_id IS NULL OR kind = 'money'", name="entry_only_for_money"),
        CheckConstraint(
            "(kind = 'in_kind') = (origin IS NOT NULL)", name="origin_only_for_in_kind"
        ),
        Index("ix_accounting_donations_books_id_donated_on", "books_id", "donated_on"),
        Index("ix_accounting_donations_donor_id", "donor_id"),
        Index("ix_accounting_donations_entry_id", "entry_id"),
        Index("ix_accounting_donations_document_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    donor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_donors.id"))
    kind: Mapped[DonationKind] = mapped_column(string_enum(DonationKind))
    amount: Mapped[Decimal] = _amount()
    donated_on: Mapped[date] = mapped_column(Date)
    purpose: Mapped[str] = _text(200)
    entry_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_entries.id", ondelete="SET NULL")
    )
    claim_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_expense_claims.id", ondelete="SET NULL")
    )
    description: Mapped[str] = _text(300)
    age: Mapped[str] = _text(100)
    condition: Mapped[str] = _text(100)
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    origin: Mapped[DonationOrigin | None] = mapped_column(string_enum(DonationOrigin))
    valuation: Mapped[str] = _text(300)
    # The invoice or report the value comes from; the old value stays at hand like above
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_documents.id", ondelete="SET NULL"), active_history=True
    )
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    change_seq: Mapped[int] = _change_seq()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    donor: Mapped[AccountingDonor] = relationship(viewonly=True)
    entry: Mapped[AccountingEntry | None] = relationship(viewonly=True)
    claim: Mapped[AccountingExpenseClaim | None] = relationship(viewonly=True)
    document: Mapped[AccountingDocument | None] = relationship(viewonly=True)


class AccountingDonationReceipt(Base):
    """An issued donation receipt with the duplicate the club has to keep (#700).

    Everything printed on it is frozen: a trigger of the database (migration 0145) refuses every
    change but the cancellation and the mail, and any deletion within the retention. A wrong one is
    cancelled with a reason, the one that follows names it in ``replaces_id``. ``sha256`` proves the
    stored PDF. ``machine_made`` means that it is valid without a signature by hand.
    """

    __tablename__ = "accounting_donation_receipts"
    __table_args__ = (
        UniqueConstraint(
            "books_id", "year", "number", name="uq_accounting_donation_receipts_number"
        ),
        CheckConstraint("(cancelled_at IS NULL) = (cancel_reason = '')", name="cancelled"),
        Index("ix_accounting_donation_receipts_donor_id", "donor_id"),
        Index("ix_accounting_donation_receipts_replaces_id", "replaces_id"),
        Index(
            "ix_accounting_donation_receipts_queued",
            "books_id",
            postgresql_where=sql_text("mail_state = 'queued'"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    # Year of the donations; the numbers start anew every year
    year: Mapped[int] = mapped_column(SmallInteger)
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[DonationReceiptKind] = mapped_column(string_enum(DonationReceiptKind))
    donor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_donors.id"))
    donor_name: Mapped[str] = mapped_column(String(250))
    donor_street: Mapped[str] = mapped_column(String(200))
    donor_postal_code: Mapped[str] = mapped_column(String(32))
    donor_city: Mapped[str] = mapped_column(String(120))
    donor_country: Mapped[str] = _text(120)
    amount: Mapped[Decimal] = _amount()
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    issued_on: Mapped[date] = mapped_column(Date)
    issued_by_id: Mapped[uuid.UUID | None] = _user_id()
    issued_by_name: Mapped[str] = _text(200)
    machine_made: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    storage_key: Mapped[str] = mapped_column(String(300))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    replaces_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounting_donation_receipts.id")
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by_id: Mapped[uuid.UUID | None] = _user_id()
    cancel_reason: Mapped[str] = _text(300)
    mail_state: Mapped[ReceiptMail] = mapped_column(
        string_enum(ReceiptMail), default=ReceiptMail.NONE, server_default="none"
    )
    mail_to: Mapped[str] = _text(254)
    mail_tries: Mapped[int] = mapped_column(SmallInteger, default=0, server_default=sql_text("0"))
    mailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    donor: Mapped[AccountingDonor] = relationship(viewonly=True)
    issued_by: Mapped["User | None"] = relationship(foreign_keys=[issued_by_id], viewonly=True)
    cancelled_by: Mapped["User | None"] = relationship(
        foreign_keys=[cancelled_by_id], viewonly=True
    )
    replaces: Mapped["AccountingDonationReceipt | None"] = relationship(
        remote_side=[id], viewonly=True
    )
    donations: Mapped[list[AccountingDonation]] = relationship(
        secondary="accounting_donation_receipt_items",
        order_by="AccountingDonation.donated_on, AccountingDonation.id",
        viewonly=True,
    )

    @property
    def label(self) -> str:
        """Names the receipt as it is printed on it.

        :return: For example ``ZB-2026-0001``.
        """
        return f"ZB-{self.year}-{self.number:04d}"


class AccountingDonationReceiptItem(Base):
    """A donation that a receipt confirms; frozen with it."""

    __tablename__ = "accounting_donation_receipt_items"
    __table_args__ = (
        Index("ix_accounting_donation_receipt_items_donation_id", "donation_id"),
        Index("ix_accounting_donation_receipt_items_books_id", "books_id"),
    )

    receipt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_donation_receipts.id"), primary_key=True
    )
    donation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_donations.id"), primary_key=True
    )
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()


class AccountingAuditLog(Base):
    """A row of the log that proves what happened to the books (#695); written by ``audit.log``.

    Rows are only added. A trigger of the database gives every row the next ``seq`` of the books
    and chains it: ``hash`` covers all columns and the hash of the row before, so a changed or
    missing row shows. ``actor_id`` is no foreign key and ``actor_name`` stays, the log names who
    it was after the user is gone. ``origin_account_id`` is the account an imported row was written
    in, the hash covers that one (#706).
    """

    __tablename__ = "accounting_audit_log"
    __table_args__ = (
        UniqueConstraint("books_id", "seq", name="uq_accounting_audit_log_books_id_seq"),
        Index("ix_accounting_audit_log_object_id", "object_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    # No foreign key: that account may be on another installation
    origin_account_id: Mapped[uuid.UUID | None] = mapped_column()
    # Set by the trigger, whatever is sent
    seq: Mapped[int] = mapped_column(Integer, default=0)
    occurred_at: Mapped[datetime] = _created_at()
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    actor_name: Mapped[str] = _text(200)
    action: Mapped[str] = mapped_column(String(32))
    object_kind: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[uuid.UUID | None] = mapped_column()
    label: Mapped[str] = _text(300)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64), default="")


class AccountingSyncDeletion(Base):
    """Something of the books that was deleted, kept for the offline sync of the apps (#706).

    ``kind`` is one of ``events.KIND_OF`` in the module. Only ids, never what it was: the app knows
    the object by its id. ``owner_id`` is the member of an expense claim, so nobody else's app
    hears of it. Rows expire after 90 days and raise ``accounts.accounting_change_floor``; an older
    cursor then needs a full sync.
    """

    __tablename__ = "accounting_sync_deletions"
    __table_args__ = (
        Index("ix_accounting_sync_deletions_books_id_change_seq", "books_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = _id()
    # Nothing here has to be kept, so unlike the books it goes with the account
    books_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_books.id", ondelete="CASCADE")
    )
    account_id: Mapped[uuid.UUID] = _account_id(ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(32))
    # No foreign keys: the record outlives what it reports
    object_id: Mapped[uuid.UUID] = mapped_column()
    owner_id: Mapped[uuid.UUID | None] = mapped_column()
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
