# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model of the personal calendar subscription of a user (#604).

A user has at most one feed. Its link carries a random token; only the SHA-256 of the token is
stored, so the link can be shown only once, right after it was made. Making it again replaces the
hash and the old link stops working at once. The chosen kinds of entries belong to the feed, a
user without a feed has chosen nothing.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class CalendarFeed(Base):
    """The secret calendar link of a user and what it shows."""

    __tablename__ = "calendar_feeds"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # One feed per user; it goes with the user
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    # SHA-256 of the token in hex, never the token itself; looked up on every fetch
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Keys of the kinds of entries the user chose (``CalendarKind.key``); unknown keys of a
    # module that is gone are ignored when the feed is built
    kinds: Mapped[list[str]] = mapped_column(ARRAY(String))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Last fetch by a calendar, at most every few minutes written; empty before the first one
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
