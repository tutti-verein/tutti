# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans: who has an object of a module (a score set, an item), since when and until when.

The core owns the table, modules announce what can be lent (``ModuleSpec.loan_kinds``). A single
object has at most one open loan; a stock (an inventory item with a quantity other than 1, #483) has
several, each with its own quantity, as long as their sum stays within the stock. A partial return
splits a loan: the open loan keeps the rest, a closed copy holds what came back; a lost part is
written off the same way (``written_off``). The recipient is a membership of the group or a free
text for people without an account; the name is kept as it was, so a loan still reads right after
the member left. A member confirms the receipt and the loan terms in the app (#421); the loan keeps
when and a copy of the terms text that applied then, so a later change of the terms does not alter
what was confirmed. Who confirmed needs no column: only the recipient member can.
The condition at issue and at return is one of the fixed list of the core (``tutti.conditions``,
#492), stored as its key.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from tutti.conditions import Condition
from tutti.models.base import Base, string_enum, utc_now


class RecipientKind(StrEnum):
    """Whether a loan went to a member, a person of the member records or someone in free text."""

    MEMBER = "member"
    TEXT = "text"
    # A person of the member records, with or without a login (#721)
    REGISTER = "register"


class Loan(Base):
    """One loan of an object, open until it is returned."""

    __tablename__ = "loans"
    __table_args__ = (
        Index("ix_loans_group_id_returned_on", "group_id", "returned_on"),
        # At most one open loan per single object; loans of a stock (#483) are counted instead
        Index(
            "uq_loans_open_object",
            "kind",
            "object_id",
            unique=True,
            postgresql_where=text("returned_on IS NULL AND NOT stock"),
        ),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Kind of the object as a module announces it, "<module>.<object>"
    kind: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID]
    recipient_kind: Mapped[RecipientKind] = mapped_column(string_enum(RecipientKind))
    recipient_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL"), index=True
    )
    # Person of the member records the loan went to (#721), also of a member who has left the group
    # or lost the login since (#1152, ``loans/erasure.py``); empty once the person was deleted
    recipient_register_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL"), index=True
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
    # Condition at issue and at return, keys of the list of the core; the migration adds the CHECK
    condition_out: Mapped[Condition | None] = mapped_column(string_enum(Condition))
    condition_in: Mapped[Condition | None] = mapped_column(string_enum(Condition))
    note: Mapped[str | None]
    # When the recipient member confirmed receipt and loan terms in the app (#421), empty before
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Copy of the loan terms text the member confirmed, empty when there were none to confirm
    confirmed_terms: Mapped[str | None] = mapped_column(Text)
    # How many units of the object went out; 1 for a single object (#483)
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    # Whether the loan comes from a stock, whose open loans the unique index does not limit
    stock: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Closed because the units were lost and written off the stock, not because they came back
    written_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
