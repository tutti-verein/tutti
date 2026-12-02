# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans: who has an object of a module (a score set, an item), since when and until when.

The core owns the table, modules announce what can be lent (``ModuleSpec.loan_kinds``). An object
has at most one open loan. The recipient is a membership of the group or a free text for people
without an account; the name is kept as it was, so a loan still reads right after the member left.
A member confirms the receipt and the loan terms in the app (#421); the loan keeps when and a copy
of the terms text that applied then, so a later change of the terms does not alter what was
confirmed. Who confirmed needs no column: only the recipient member can.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now


class RecipientKind(StrEnum):
    """Whether a loan went to a member of the group or to someone named in free text."""

    MEMBER = "member"
    TEXT = "text"


class Loan(Base):
    """One loan of an object, open until it is returned."""

    __tablename__ = "loans"
    __table_args__ = (
        Index("ix_loans_group_id_returned_on", "group_id", "returned_on"),
        # At most one open loan per object
        Index(
            "uq_loans_open_object",
            "kind",
            "object_id",
            unique=True,
            postgresql_where=text("returned_on IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Kind of the object as a module announces it, "<module>.<object>"
    kind: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID]
    recipient_kind: Mapped[RecipientKind] = mapped_column(string_enum(RecipientKind))
    recipient_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL")
    )
    recipient_name: Mapped[str]
    recipient_contact: Mapped[str | None]
    issued_on: Mapped[date] = mapped_column(Date)
    issued_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    due_on: Mapped[date | None] = mapped_column(Date)
    returned_on: Mapped[date | None] = mapped_column(Date)
    returned_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    condition_out: Mapped[str | None]
    condition_in: Mapped[str | None]
    note: Mapped[str | None]
    # When the recipient member confirmed receipt and loan terms in the app (#421), empty before
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Copy of the loan terms text the member confirmed, empty when there were none to confirm
    confirmed_terms: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
