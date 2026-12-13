# SPDX-License-Identifier: AGPL-3.0-or-later
"""Catalog models: pieces shared by all groups and the score sets each group owns."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.instrument import Instrument
from tutti.models.user import User
from tutti.musical_keys import MusicalKey, musical_summary
from tutti.parts import describe, part_sort_key, tuning_sort_key
from tutti.web_links import MAX_URL_LENGTH

PIECE_SEARCH_EXPRESSION = (
    "f_unaccent(lower(title || ' ' || coalesce(composer, '') || ' ' || coalesce(arranger, '')))"
)


class ScoreSetStatus(StrEnum):
    """How complete the parts of a score set are."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    MISSING = "missing"


class ScoreFileRole(StrEnum):
    """What a PDF file of a score set contains."""

    SCORE = "score"
    PART = "part"
    OTHER = "other"


class Piece(Base):
    """A published work of one account, or of the reference catalog when ``account_id`` is empty.

    Groups of an account see and change only the pieces of their account and read the reference
    pieces the operator maintains. Changing a reference piece makes a copy for the account.
    """

    __tablename__ = "pieces"
    __table_args__ = (
        Index("ix_pieces_account_id", "account_id"),
        Index(
            "ix_pieces_search_text",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
        CheckConstraint("tempo_bpm BETWEEN 1 AND 400", name="tempo_bpm_range"),
        CheckConstraint(
            "time_signature ~ '^[1-9][0-9]?/[1-9][0-9]?$'", name="time_signature_format"
        ),
        CheckConstraint("musical_key ~ '^[A-G][b#]?m?$'", name="musical_key_format"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    title: Mapped[str]
    composer: Mapped[str | None]
    arranger: Mapped[str | None]
    publisher: Mapped[str | None]
    genre: Mapped[str | None]
    gema_work_number: Mapped[str | None]
    duration_seconds: Mapped[int | None]
    difficulty: Mapped[str | None]
    tags: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    # Beats per minute, checked by tutti.musical_keys.check_tempo (#388)
    tempo_bpm: Mapped[int | None]
    # "2/4", "6/8"; written by tutti.musical_keys.clean_time_signature
    time_signature: Mapped[str | None] = mapped_column(String(5))
    # Sounding key of the piece as MusicalKey.code ("Eb", "F#m"), shown in German
    musical_key: Mapped[str | None] = mapped_column(String(4))
    search_text: Mapped[str] = mapped_column(Computed(PIECE_SEARCH_EXPRESSION, persisted=True))

    @property
    def musical_key_name(self) -> str | None:
        """The key in German, e.g. "Es-Dur", for pages and the API.

        :return: The German name, or ``None`` without a key.
        """
        return MusicalKey.from_code(self.musical_key).german if self.musical_key else None

    @property
    def musical_summary(self) -> str:
        """Key, time signature and tempo in one line, e.g. "Es-Dur · 6/8 · 120 BPM".

        :return: The line, empty when none is known.
        """
        return musical_summary(self.musical_key, self.time_signature, self.tempo_bpm)


class ScoreSet(Base):
    """The physical and digital set of parts of a piece owned by one group."""

    __tablename__ = "score_sets"
    __table_args__ = (
        UniqueConstraint("group_id", "archive_number"),
        # Target of composite foreign keys that keep references inside one group
        UniqueConstraint("group_id", "id", name="uq_score_sets_group_id_id"),
        Index("ix_score_sets_group_id_change_seq", "group_id", "change_seq"),
        CheckConstraint("purchase_cost >= 0", name="purchase_cost_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    piece_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pieces.id"), index=True)
    archive_number: Mapped[str | None]
    storage_location: Mapped[str | None]
    status: Mapped[ScoreSetStatus] = mapped_column(string_enum(ScoreSetStatus))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Change number in the group for the offline sync, set by tutti.modules.noten.sync
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Purchase data, only for roles with noten.schreiben (#228)
    purchase_date: Mapped[date | None] = mapped_column(Date)
    purchase_shop: Mapped[str | None]
    invoice_number: Mapped[str | None]
    # Euros with cents; Numeric keeps them exact
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Receipt (invoice as PDF or picture) in the file store, see receipt_key
    receipt_stored_name: Mapped[str | None]
    receipt_filename: Mapped[str | None]
    receipt_content_type: Mapped[str | None]
    receipt_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Web addresses (http or https, see tutti.web_links) of the publisher's page of the edition
    # and of one recording, so musicians can listen to a new programme (#530)
    publisher_url: Mapped[str | None] = mapped_column(String(MAX_URL_LENGTH))
    recording_url: Mapped[str | None] = mapped_column(String(MAX_URL_LENGTH))

    piece: Mapped[Piece] = relationship()
    comments: Mapped[list["ScoreSetComment"]] = relationship(
        back_populates="score_set",
        cascade="all, delete-orphan",
        order_by="(ScoreSetComment.created_at, ScoreSetComment.id)",
    )
    files: Mapped[list["ScoreFile"]] = relationship(
        back_populates="score_set", cascade="all, delete-orphan"
    )
    lineup: Mapped[list["ScoreSetLineupEntry"]] = relationship(
        back_populates="score_set", cascade="all, delete-orphan"
    )


class ScoreSetLineupEntry(Base):
    """One line of the lineup of a score set: an instrument in a tuning and its parts (#282).

    With a lineup the status of the score set is calculated from the files (see
    ``tutti.modules.noten.scores.lineup``). ``parts`` ["1", "2", "3", "Solo"] for the clarinet in
    B means these four parts are expected; an empty list means one part, whatever it is called.
    """

    __tablename__ = "score_set_lineup"
    __table_args__ = (
        # One line per instrument and tuning; a line without tuning counts as its own tuning
        UniqueConstraint(
            "score_set_id", "instrument_id", "tuning", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("cardinality(parts) <= 99", name="parts_count_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    score_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("score_sets.id", ondelete="CASCADE"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    # Tuning of the parts (tutti.parts), empty when the instrument has none or it does not matter
    tuning: Mapped[str | None] = mapped_column(String(20))
    # Part designations ("1", "Solo"), empty for one part
    parts: Mapped[list[str]] = mapped_column(
        ARRAY(String(20)), default=list, server_default=text("'{}'")
    )

    score_set: Mapped["ScoreSet"] = relationship(back_populates="lineup")
    instrument: Mapped[Instrument] = relationship()


class ScoreSetComment(Base):
    """Note on a score set, for example which part is missing."""

    __tablename__ = "score_set_comments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    score_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("score_sets.id", ondelete="CASCADE"))
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=text("now()")
    )

    score_set: Mapped[ScoreSet] = relationship(back_populates="comments")
    author: Mapped[User | None] = relationship()


class ScoreFile(Base):
    """PDF file of a score set, stored below ``DATA_DIR``."""

    __tablename__ = "score_files"
    __table_args__ = (UniqueConstraint("score_set_id", "sha256"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    score_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("score_sets.id", ondelete="CASCADE"))
    role: Mapped[ScoreFileRole] = mapped_column(string_enum(ScoreFileRole))
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("instruments.id"))
    # Tuning and part designation of the part (#282, tutti.parts); empty for scores and others
    tuning: Mapped[str | None] = mapped_column(String(20))
    part: Mapped[str | None] = mapped_column(String(20))
    stored_name: Mapped[str]
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    page_count: Mapped[int]
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    score_set: Mapped[ScoreSet] = relationship(back_populates="files")
    instrument: Mapped[Instrument | None] = relationship()

    @property
    def label(self) -> str:
        """Names the file for lists and download names.

        :return: Instrument with tuning and part ("Klarinette in B 2"), or ``Sonstiges``.
        """
        if self.instrument is None:
            return "Sonstiges"
        return describe(self.instrument.name, self.tuning, self.part)

    @property
    def sort_key(self) -> tuple:
        """Files without instrument go last, the rest follow the order of a score.

        :return: Key for ``sorted``: missing instrument, instrument order, tuning, part.
        """
        sort_order = self.instrument.sort_order if self.instrument else 0
        return (
            self.instrument is None,
            sort_order,
            tuning_sort_key(self.tuning),
            part_sort_key(self.part),
        )
