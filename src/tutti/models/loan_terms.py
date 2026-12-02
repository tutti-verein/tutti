# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loan terms of a group (#419): one plain text per scope, printed on the slip of a loan.

The scopes come from the modules (``LoanKind.terms_scopes``): one for score sets, one per area of
the inventory. A group has at most one text per scope; no row (or an empty text, which the service
never stores) means no terms. The club is responsible for the text, Tutti ships none. Who changed
it last is kept by name as well, so the page still reads right after the user is gone.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class LoanTerms(Base):
    """The text of loan terms of one group for one scope."""

    __tablename__ = "loan_terms"
    # One text per group and scope; the constraint also serves lookups by group
    __table_args__ = (UniqueConstraint("group_id", "scope"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Key of a scope a module announces, e.g. "noten" or "inventar.instrument"
    scope: Mapped[str] = mapped_column(String(64))
    # Plain text: blank lines separate paragraphs, a line starting with "# " is a heading
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Name of who changed it last, kept when the user is deleted
    updated_by_name: Mapped[str | None] = mapped_column(String(200))
