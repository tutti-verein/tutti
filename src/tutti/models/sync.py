# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deletion records for the offline sync of the native app (module "Noten").

A deleted score set or setlist leaves a row here with the change number of its deletion, so an
app that asks for the changes since its last sync learns that it is gone. Records expire after
``CHANGES_RETENTION`` (see ``tutti.modules.noten.sync``); a cursor older than the newest
expired record is refused and the app syncs in full.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class SyncDeletion(Base):
    """A score set or setlist that was deleted, with the change number of the deletion."""

    __tablename__ = "noten_sync_deletions"
    __table_args__ = (
        Index("ix_noten_sync_deletions_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # "score_set" or "setlist"
    kind: Mapped[str] = mapped_column(String(16))
    object_id: Mapped[uuid.UUID]
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )
