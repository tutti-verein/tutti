# SPDX-License-Identifier: AGPL-3.0-or-later
"""Printed parts the music librarian has to get for single musicians (#1467).

A request names one part of one piece for one person: a member of the group, or a typed name for
somebody without an account. The librarian enters it, or the member asks for it. It ends when the
part is handed over or declined; it is no loan, nothing comes back.

The piece is a score set of the archive or, for what the archive does not know, only a title. The
title is stored in both cases, so a request still reads right after its score set was deleted. The
requests of a member go with the membership: whoever has left needs no parts.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti import parts
from tutti.models.base import Base, string_enum, utc_now
from tutti.models.catalog import ScoreSet
from tutti.models.group import Membership
from tutti.models.instrument import Instrument
from tutti.models.user import User


class PartRequestReason(StrEnum):
    """Why somebody needs a printed part."""

    LOST = "lost"
    # The digital part is there, but the member cannot print it
    NO_PRINTER = "no_printer"
    NEVER_RECEIVED = "never_received"
    OTHER = "other"


class PartRequestStatus(StrEnum):
    """How far a request is."""

    OPEN = "open"
    # Printed or bought, waiting to be handed over
    READY = "ready"
    HANDED_OVER = "handed_over"
    DECLINED = "declined"


class PartRequest(Base):
    """One part that one person needs on paper."""

    __tablename__ = "part_requests"
    __table_args__ = (
        Index("ix_part_requests_group_id_status", "group_id", "status"),
        # A member asks for the same part once until it is handed over or declined
        Index(
            "uq_part_requests_pending",
            "membership_id",
            "score_set_id",
            "instrument_id",
            "tuning",
            "part",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text(
                "status IN ('open', 'ready')"
                " AND membership_id IS NOT NULL AND score_set_id IS NOT NULL"
            ),
        ),
        CheckConstraint(
            "reason IN ('lost', 'no_printer', 'never_received', 'other')", name="reason"
        ),
        CheckConstraint("status IN ('open', 'ready', 'handed_over', 'declined')", name="status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), index=True
    )
    # Name when the request was made; pages show the current name of a member (``name``)
    person_name: Mapped[str] = mapped_column(String(200))
    score_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("score_sets.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(300))
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("instruments.id"))
    # Tuning and part as on the files (``tutti.parts``)
    tuning: Mapped[str | None] = mapped_column(String(20))
    part: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[PartRequestReason] = mapped_column(string_enum(PartRequestReason))
    note: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[PartRequestStatus] = mapped_column(
        string_enum(PartRequestStatus), default=PartRequestStatus.OPEN
    )
    # What the librarian tells the member, needed when a request is declined
    answer: Mapped[str | None] = mapped_column(String(500))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # When the status changed last, the creation at first
    status_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    membership: Mapped[Membership | None] = relationship()
    score_set: Mapped[ScoreSet | None] = relationship()
    instrument: Mapped[Instrument | None] = relationship()
    created_by: Mapped[User | None] = relationship()

    @property
    def name(self) -> str:
        """Names the person.

        :return: The current display name of a member, else the typed name.
        """
        return self.membership.user.display_name if self.membership else self.person_name

    @property
    def piece_title(self) -> str:
        """Names the piece.

        :return: The current title of the score set, else the stored one.
        """
        return self.score_set.piece.title if self.score_set else self.title

    @property
    def part_label(self) -> str:
        """Names the part like the files do ("Horn in F 2").

        :return: The label, empty when no instrument was given.
        """
        if self.instrument is None:
            return self.part or ""
        return parts.describe(self.instrument.name, self.tuning, self.part)

    @property
    def pending(self) -> bool:
        """Tells whether the person still waits for the part.

        :return: ``True`` while it is open or ready.
        """
        return self.status in (PartRequestStatus.OPEN, PartRequestStatus.READY)
