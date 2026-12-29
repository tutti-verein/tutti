# SPDX-License-Identifier: AGPL-3.0-or-later
"""Models of the audit of the books by the auditors of a club (Kassenprüfung, #704).

An audit covers a period of one fiscal year. The auditors draw samples, look at entries and leave
marks; with the report the audit is closed and frozen by triggers of the database (migration 0147).
It goes with its fiscal year after the retention (``modules/buchhaltung/expiry.py``). Not to be
confused with ``AccountingAuditLog``, the log that proves what happened to the books.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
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
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.accounting import (
    AccountingEntry,
    AccountingFiscalYear,
    _account_id,
    _books_id,
    _created_at,
    _id,
    _text,
    _updated_at,
    _user_id,
)
from tutti.models.base import Base, string_enum


class AuditAdvice(StrEnum):
    """What the auditors recommend to the assembly about the discharge (Entlastung)."""

    DISCHARGE = "discharge"
    NO_DISCHARGE = "no_discharge"


class AuditSampleKind(StrEnum):
    """How the entries of a sample were chosen."""

    RANDOM = "random"
    AMOUNT = "amount"


class AuditMarkState(StrEnum):
    """Where an entry stands in an audit.

    ``open`` was drawn and nobody looked at it yet, ``question`` waits for the treasurer,
    ``answered`` for the auditors, ``finding`` stays an objection in the report.
    """

    OPEN = "open"
    CHECKED = "checked"
    QUESTION = "question"
    ANSWERED = "answered"
    FINDING = "finding"


class AccountingAudit(Base):
    """An audit of the books: period, auditors, and once it is closed the result.

    The names of the auditors stay when their user is deleted. ``findings`` is what they write
    themselves, the report also lists the entries with a question or an objection. ``storage_key``
    names the PDF of the report, ``sha256`` proves it.
    """

    __tablename__ = "accounting_audits"
    __table_args__ = (
        Index("ix_accounting_audits_books_id_starts_on", "books_id", "starts_on"),
        CheckConstraint("ends_on >= starts_on", name="period"),
        CheckConstraint(
            "(closed_at IS NULL) = (storage_key IS NULL) "
            "AND (closed_at IS NULL) = (advice IS NULL)",
            name="closed_has_report",
        ),
        CheckConstraint("second_auditor_id <> first_auditor_id", name="two_people"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    fiscal_year_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_fiscal_years.id"), index=True
    )
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    first_auditor_id: Mapped[uuid.UUID | None] = _user_id()
    first_auditor_name: Mapped[str] = _text(200)
    second_auditor_id: Mapped[uuid.UUID | None] = _user_id()
    # Empty when only one person audits
    second_auditor_name: Mapped[str] = _text(200)
    advice: Mapped[AuditAdvice | None] = mapped_column(string_enum(AuditAdvice))
    findings: Mapped[str] = mapped_column(Text, default="", server_default="")
    storage_key: Mapped[str | None] = mapped_column(String(300))
    size: Mapped[int] = mapped_column(BigInteger, default=0, server_default=sql_text("0"))
    sha256: Mapped[str] = _text(64)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_by_id: Mapped[uuid.UUID | None] = _user_id()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    fiscal_year: Mapped[AccountingFiscalYear] = relationship(viewonly=True)
    samples: Mapped[list["AccountingAuditSample"]] = relationship(
        order_by="AccountingAuditSample.created_at, AccountingAuditSample.id", viewonly=True
    )

    @property
    def auditor_ids(self) -> frozenset[uuid.UUID]:
        """Names the users who may work on the audit.

        :return: Their ids, without those that are gone.
        """
        return frozenset(filter(None, (self.first_auditor_id, self.second_auditor_id)))

    @property
    def auditor_names(self) -> tuple[str, ...]:
        """Names the auditors.

        :return: One or two names.
        """
        return tuple(filter(None, (self.first_auditor_name, self.second_auditor_name)))


class AccountingAuditSample(Base):
    """A sample the auditors drew.

    A random one can be repeated: every booked entry of the period gets the SHA-256 of
    ``<seed>:<number>``, the ``size`` smallest are the sample. ``population`` is how many entries
    there were to choose from, ``drawn`` how many were chosen.
    """

    __tablename__ = "accounting_audit_samples"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'random') = (seed IS NOT NULL AND size IS NOT NULL) "
            "AND (kind = 'amount') = (min_amount IS NOT NULL)",
            name="kind_has_values",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id(index=True)
    account_id: Mapped[uuid.UUID] = _account_id()
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_audits.id"), index=True)
    kind: Mapped[AuditSampleKind] = mapped_column(string_enum(AuditSampleKind))
    seed: Mapped[int | None] = mapped_column(Integer)
    size: Mapped[int | None] = mapped_column(Integer)
    min_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    population: Mapped[int] = mapped_column(Integer)
    drawn: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()


class AccountingAuditMark(Base):
    """What the auditors noted about an entry.

    ``sampled`` tells a drawn entry from one the auditors picked themselves. ``notes`` is what was
    said, the oldest first: ``kind`` (state it led to), ``at``, ``by_id``, ``by_name`` and
    ``text``. ``entry_digest`` is the checksum of the entry when an auditor looked at it last
    (``audit.entry_digest``), so a later change shows.
    """

    __tablename__ = "accounting_audit_marks"
    __table_args__ = (
        UniqueConstraint("audit_id", "entry_id", name="uq_accounting_audit_marks_entry"),
        Index("ix_accounting_audit_marks_books_id_state", "books_id", "state"),
    )

    id: Mapped[uuid.UUID] = _id()
    books_id: Mapped[uuid.UUID] = _books_id()
    account_id: Mapped[uuid.UUID] = _account_id()
    audit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_audits.id"))
    entry_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounting_entries.id"), index=True)
    sampled: Mapped[bool] = mapped_column(default=False, server_default=sql_text("false"))
    state: Mapped[AuditMarkState] = mapped_column(
        string_enum(AuditMarkState), default=AuditMarkState.OPEN, server_default="open"
    )
    notes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=sql_text("'[]'::jsonb")
    )
    entry_digest: Mapped[str] = _text(64)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    audit: Mapped[AccountingAudit] = relationship(viewonly=True)
    entry: Mapped[AccountingEntry] = relationship(viewonly=True)
