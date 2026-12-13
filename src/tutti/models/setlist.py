# SPDX-License-Identifier: AGPL-3.0-or-later
"""Models for setlists and their entries."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.catalog import ScoreSet


class SetlistKind(StrEnum):
    """Occasion a setlist is made for."""

    CONCERT = "concert"
    REHEARSAL = "rehearsal"
    PARADE = "parade"
    # A folder of the current repertoire (#408): no date, never played, each score set once
    REPERTOIRE = "repertoire"


class SetlistStatus(StrEnum):
    """Whether a setlist is still planned or was already played."""

    PLANNED = "planned"
    PLAYED = "played"


class SetlistSortMode(StrEnum):
    """How the pieces of a setlist are ordered (#408).

    ``alphabetical`` sorts the pieces by title within each block between two headings, so the
    order follows every rename; ``manual`` keeps the order the user chose.
    """

    MANUAL = "manual"
    ALPHABETICAL = "alphabetical"


class SetlistEntryKind(StrEnum):
    """Entry type: a piece from the archive or a heading like a break."""

    PIECE = "piece"
    HEADING = "heading"


class Setlist(Base):
    """Ordered list of pieces for one event, or a folder of the current repertoire.

    A repertoire folder (``kind`` ``repertoire``) has no date or location, is never played and
    lists each score set at most once. Once played, ``played_snapshot`` keeps the list as it was
    and the setlist becomes read-only; only ``recordings`` stay editable then (#778).
    ``share_token`` enables a public link until ``share_expires_at``.
    """

    __tablename__ = "setlists"
    __table_args__ = (
        UniqueConstraint("group_id", "id", name="uq_setlists_group_id_id"),
        Index("ix_setlists_group_id_change_seq", "group_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str]
    event_date: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str | None]
    kind: Mapped[SetlistKind] = mapped_column(string_enum(SetlistKind))
    status: Mapped[SetlistStatus] = mapped_column(
        string_enum(SetlistStatus), default=SetlistStatus.PLANNED
    )
    sort_mode: Mapped[SetlistSortMode] = mapped_column(
        string_enum(SetlistSortMode),
        default=SetlistSortMode.MANUAL,
        server_default=SetlistSortMode.MANUAL.value,
    )
    played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    played_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    share_token: Mapped[str | None] = mapped_column(unique=True)
    share_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Own recordings of the event, e.g. the concert video (#778): a short list of
    # ``{"label": str | None, "url": str}`` with http(s) addresses (see ``tutti.web_links``). Not
    # part of ``played_snapshot``, it stays editable after the event. A JSON column rather than a
    # table: the list is always read and replaced as a whole and a change counts for the sync.
    recordings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # Whether the public share link also shows the recordings; off unless chosen when sharing,
    # since a recording may be unlisted on the video platform (#778)
    share_show_recordings: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Change number in the group for the offline sync, set by tutti.modules.noten.sync
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))

    entries: Mapped[list["SetlistEntry"]] = relationship(
        back_populates="setlist",
        cascade="all, delete-orphan",
        order_by="SetlistEntry.position",
        overlaps="score_set",
    )


class SetlistEntry(Base):
    """One line of a setlist: a piece with optional note, or a heading."""

    __tablename__ = "setlist_entries"
    __table_args__ = (
        # The group is part of both keys, so an entry cannot point into another group
        ForeignKeyConstraint(
            ["group_id", "setlist_id"],
            ["setlists.group_id", "setlists.id"],
            ondelete="CASCADE",
            name="fk_setlist_entries_setlist",
        ),
        ForeignKeyConstraint(
            ["group_id", "score_set_id"],
            ["score_sets.group_id", "score_sets.id"],
            name="fk_setlist_entries_score_set",
        ),
        CheckConstraint("kind = 'heading' OR score_set_id IS NOT NULL", name="piece_has_score_set"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID]
    setlist_id: Mapped[uuid.UUID] = mapped_column(index=True)
    position: Mapped[int]
    kind: Mapped[SetlistEntryKind] = mapped_column(string_enum(SetlistEntryKind))
    score_set_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    text: Mapped[str | None]
    # When the line came into the setlist; kept when the list is saved again, so an export can
    # offer only the pieces added since a date (#408)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    setlist: Mapped[Setlist] = relationship(back_populates="entries", overlaps="score_set")
    score_set: Mapped[ScoreSet | None] = relationship(overlaps="entries,setlist")
