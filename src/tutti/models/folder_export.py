# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model of a large download of "Meine Mappe" that a worker builds in the background (#408).

A folder or forScore export of a repertoire folder easily holds hundreds of MB of parts. Built
inside the request it would run into the timeouts of reverse proxies, and a broken connection
would throw away the whole work. Above a threshold the request queues a job instead; the worker
builds the file into the cache of the folder and the page polls its progress until the download
link appears. The job only describes what to build; the file itself is the cache file named by
``cache_key``.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now


class FolderExportStatus(StrEnum):
    """Where a job is in its life."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class FolderExportFormat(StrEnum):
    """What the job builds: the merged PDF, the ZIP, or the forScore setlist with PDFs."""

    PDF = "pdf"
    ZIP = "zip"
    FORSCORE = "forscore"


class FolderExport(Base):
    """One download of a folder that is built in the background.

    The jobs are the queue, like ``import_jobs``: a worker takes the oldest queued row with
    ``FOR UPDATE SKIP LOCKED``, and ``heartbeat_at`` tells a running job from one whose worker
    died. Only the member who asked for it sees the job and downloads the file.
    """

    __tablename__ = "folder_exports"
    __table_args__ = (
        Index(
            "ix_folder_exports_queue",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
        # The lookup of an earlier job in ``queue_export`` and the ``SET NULL`` of a setlist
        Index("ix_folder_exports_user_setlist", "user_id", "setlist_id"),
        Index("ix_folder_exports_setlist_id", "setlist_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    # Member who asked for it; their instruments decide the parts unless ``part`` is set.
    # Deleting the member or the setlist keeps the job (``SET NULL``) until the nightly purge,
    # which also removes its copy in the bucket; a cascade would leave that copy behind
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    setlist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("setlists.id", ondelete="SET NULL")
    )
    format: Mapped[FolderExportFormat] = mapped_column(string_enum(FolderExportFormat))
    # Part a Notenwart chose (``PartChoice.key``), empty for the member's own instruments
    part: Mapped[str | None] = mapped_column(String(200))
    # Only pieces added on or after this day (a small update of the folder), empty for all
    since: Mapped[date | None] = mapped_column(Date)
    # Name of the cache file (``folder_cache_key`` or ``forscore_cache_key``); the worker sets
    # it again when the folder changed between the request and the build
    cache_key: Mapped[str] = mapped_column(String(64))
    # Language of the member who asked (#559); the worker builds the table of contents in it
    language: Mapped[str] = mapped_column(String(5), default="de", server_default="de")
    status: Mapped[FolderExportStatus] = mapped_column(
        string_enum(FolderExportStatus), default=FolderExportStatus.QUEUED
    )
    # Files written so far and in all, for "PDF 37 von 120"
    done_files: Mapped[int] = mapped_column(default=0)
    total_files: Mapped[int] = mapped_column(default=0)
    # Short German text for the page, e.g. the reason of a failure
    message: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
