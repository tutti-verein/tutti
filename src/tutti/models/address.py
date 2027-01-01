# SPDX-License-Identifier: AGPL-3.0-or-later
"""The address book of a group (#1433, #1435): other clubs, companies and authorities it writes to.

Several modules take addresses from it (the letters of the committee, the bookkeeping), so the table
lives in the core and the service (``tutti.address_book``) knows no module. Whoever takes an entry
keeps a copy of it: what stood on a paper that went out stays, whatever happens to the entry.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class Address(Base):
    """An entry of the address book: another club, a company or an authority."""

    __tablename__ = "addresses"
    __table_args__ = (Index("ix_addresses_group_id_name", "group_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Name of the club or company, first line of the address
    name: Mapped[str] = mapped_column(String(200))
    contact_person: Mapped[str | None] = mapped_column(String(200))
    # Street, postcode and town (and country) as lines, printed as they are
    address: Mapped[str | None] = mapped_column(String(500))
    email: Mapped[str | None] = mapped_column(String(254))
    # Whole line, e.g. "Liebe Erika,"; empty takes the salutation of the letter
    salutation: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
