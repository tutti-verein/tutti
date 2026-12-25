# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model of a background job of the import assistant: one uploaded PDF and its processing.

A PDF from a forScore setlist export (#390) carries the fields forScore kept for it and the
line of the draft setlist it goes to once confirmed.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now


class ImportJobStatus(StrEnum):
    """Where a job is in its life."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class PageTextSource(StrEnum):
    """Where the recognized text of a page came from."""

    TEXT = "text"
    OCR = "ocr"
    NONE = "none"


class ImportJob(Base):
    """One uploaded PDF waiting for, or going through, the import assistant.

    The jobs are the queue: a worker takes the oldest queued row with ``FOR UPDATE SKIP LOCKED``,
    so two workers never take the same job and no Redis is needed. ``heartbeat_at`` moves on with
    every step; a running job whose heartbeat is old belongs to a worker that died and is queued
    again. The PDF lies below ``DATA_DIR/<group_id>/imports/<id>/``.
    """

    __tablename__ = "import_jobs"
    __table_args__ = (
        Index(
            "ix_import_jobs_queue",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # Name of the upload as shown to the user, never used as a path
    filename: Mapped[str]
    stored_name: Mapped[str]
    sha256: Mapped[str]
    size_bytes: Mapped[int]
    page_count: Mapped[int]
    status: Mapped[ImportJobStatus] = mapped_column(
        string_enum(ImportJobStatus), default=ImportJobStatus.QUEUED
    )
    # Percent, 0 to 100
    progress: Mapped[int] = mapped_column(default=0)
    # Short German text for the list, e.g. the current step or the reason of a failure
    message: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Suggestion for the piece from the first page; only a suggestion, the review decides
    suggested_title: Mapped[str | None]
    suggested_composer: Mapped[str | None]
    suggested_arranger: Mapped[str | None]
    suggestion_confidence: Mapped[float | None]
    # Piece of the catalog that probably is this one, so the editor reuses it
    suggested_piece_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pieces.id", ondelete="SET NULL")
    )
    # Score set chosen at the upload (for example from its detail page); the review preselects it.
    # It is checked against the group when set and again when confirming
    target_score_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("score_sets.id", ondelete="SET NULL")
    )
    # Fields forScore kept for this PDF (``tutti.forscore.fields.metadata_json``), ``None`` for a
    # plain PDF upload (SQL NULL, not JSON null, so ``IS NULL`` finds them); they prefill the
    # suggestion and the new piece (#390)
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Draft setlist of the forScore upload and the text of the hint line that stands in for this
    # PDF until it is confirmed; the line is found by its text, so editing the setlist keeps it
    setlist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("setlists.id", ondelete="SET NULL")
    )
    setlist_placeholder: Mapped[str | None] = mapped_column(String(600))


class ImportPage(Base):
    """What the text recognition found at the top of one page of an import job.

    Only the header region is kept, it is what the assignment of parts works on. ``source`` says
    where the text came from: the text layer of the PDF, OCR of a scan, or nothing readable.
    ``rotation`` is the turn in degrees (0, 90, 180, 270) that made the page readable.
    """

    __tablename__ = "import_pages"
    __table_args__ = (UniqueConstraint("job_id", "page_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True
    )
    # 1-based, like the page numbers a person sees
    page_number: Mapped[int]
    header_text: Mapped[str] = mapped_column(default="")
    source: Mapped[PageTextSource] = mapped_column(string_enum(PageTextSource))
    rotation: Mapped[int] = mapped_column(default=0)


class ImportPart(Base):
    """A part found in an import: instrument, tuning, part and the pages that belong to it.

    The assignment writes these rows, the review mask lets an editor change them before anything
    is saved as score files. ``pages`` are 1-based page numbers of the job's PDF in reading order.
    ``confidence`` below the threshold marks the part as uncertain.
    """

    __tablename__ = "import_parts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True
    )
    # Order of the parts in the PDF
    position: Mapped[int]
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("instruments.id"))
    # Tuning and part designation (#282, tutti.parts)
    tuning: Mapped[str | None] = mapped_column(String(20))
    part: Mapped[str | None] = mapped_column(String(20))
    pages: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    confidence: Mapped[float] = mapped_column(default=0.0)
    uncertain: Mapped[bool] = mapped_column(default=True)
    # The instrument was suggested by the optional vision fallback, the review says so
    vision_suggested: Mapped[bool] = mapped_column(default=False)
