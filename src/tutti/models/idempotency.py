# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model of the writing API requests that carried an ``Idempotency-Key`` (#1061).

A row is written in the transaction of the request it belongs to, so it exists exactly when the
change of the request does. ``tutti.api.idempotency`` reads and fills it.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class IdempotencyKey(Base):
    """One writing API request of a user and the answer it got."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # No reference to the group: its foreign key would lock the row of the group before the
    # request does, and two requests at once could then wait for each other
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # SHA-256 of the key the client made, in hex
    key_hash: Mapped[str] = mapped_column(String(64))
    # SHA-256 over method, path, query and content: the same key with another request is refused
    fingerprint: Mapped[str] = mapped_column(String(64))
    # Empty until the request was answered
    status_code: Mapped[int | None] = mapped_column(SmallInteger)
    # Answer, encrypted: it may hold personal data or a link that is shown only once. Empty when
    # the answer was no JSON or too large
    answer_token: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
