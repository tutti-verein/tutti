# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of entries: what happened to a score set or an item, when and who recorded it.

Rows are only ever added. The core owns the table, modules announce the kinds of objects they
record (``ModuleSpec.history_kinds``) and write through ``tutti.history.record``. Who entered
an event stays for good (``actor_name``, kept when the user is deleted); names of recipients
without an account are anonymised once their object is deleted or retired.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now


class EventOrigin(StrEnum):
    """Where a change was made (#1458)."""

    WEB = "web"
    # Everything that works with a token of the API: the apps, also a program of the club
    APP = "app"
    # An AI assistant, through the MCP server
    ASSISTANT = "assistant"


class ObjectEvent(Base):
    """One event in the history of an object of a module."""

    __tablename__ = "object_events"
    __table_args__ = (
        Index("ix_object_events_object", "group_id", "kind", "object_id", "occurred_at"),
        # The change log of the whole group, newest first, and its filter by person (#1458)
        Index("ix_object_events_group_time", "group_id", "occurred_at", "seq"),
        Index("ix_object_events_actor", "group_id", "actor_id", "occurred_at", "seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Order of writing; several events of one flush share the same time
    seq: Mapped[int] = mapped_column(BigInteger, Identity())
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Kind of the object as a module announces it, "<module>.<object>" (noten.score_set)
    kind: Mapped[str] = mapped_column(String(64))
    # No foreign key: the history outlives the object it tells about
    object_id: Mapped[uuid.UUID]
    # What happened, e.g. created, updated, loaned, returned, deleted, note
    event: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Name of the actor at the time, stays when the user is gone
    actor_name: Mapped[str | None]
    # Empty for events from before #1458 and for those of the nightly jobs and the worker
    origin: Mapped[EventOrigin | None] = mapped_column(string_enum(EventOrigin))
    # Details of the event, e.g. changed fields as {"field": [old, new]}
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    note: Mapped[str | None]
