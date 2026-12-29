# SPDX-License-Identifier: AGPL-3.0-or-later
"""Models for accounts: the customer above the groups, and its exports."""

import uuid
from datetime import date, datetime, timedelta
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.user import User


class AccountState(StrEnum):
    """Lifecycle state of an account, set by the app admin.

    ``read_only`` blocks writing in every group of the account, reading and export keep working.
    ``deletion`` hides the groups of the account; the data is deleted only by a separate step.
    """

    ACTIVE = "active"
    READ_ONLY = "read_only"
    DELETION = "deletion"


class ExportState(StrEnum):
    """Progress of an account export job."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


# States of an export that is waiting or at work
UNFINISHED_EXPORTS = (ExportState.QUEUED, ExportState.RUNNING)
# An export without a sign of life for this long was interrupted. Storing a large archive in S3 is
# the longest step without one
EXPORT_SILENCE = timedelta(minutes=15)
EXPORT_INTERRUPTED = (
    "Der Export wurde unterbrochen, etwa durch einen Neustart des Servers. Bitte starte ihn neu."
)


# People who run an account; the app admin stays the emergency exit and needs no entry
account_owners = Table(
    "account_owners",
    Base.metadata,
    Column("account_id", ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class Account(Base):
    """A customer, usually a club, that owns one or more groups."""

    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str]
    state: Mapped[AccountState] = mapped_column(
        string_enum(AccountState), default=AccountState.ACTIVE
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Last change number handed out for the people of the card index (offline sync of the app,
    # #726). The card index belongs to the account, so its counter does too; raising it locks the
    # row until commit, so changes commit in number order.
    register_change_seq: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default=text("0")
    )
    # Change numbers up to here may have lost their deletion records; older cursors are refused
    register_change_floor: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default=text("0")
    )

    # Last change number handed out for the books of the club (module "Buchhaltung", #692), for the
    # same reason a counter of the account
    accounting_change_seq: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default=text("0")
    )
    # As ``register_change_floor``, for the books (#706)
    accounting_change_floor: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default=text("0")
    )

    # When the app admin allowed deleting data the law wants kept, e.g. the books of a club that
    # was dissolved (#695, ``groups/retention.py``); empty while the retention holds
    retention_lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Quota profile and single limits that replace the ones of the profile (metric key to value)
    quota_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quota_profiles.id", ondelete="SET NULL")
    )
    quota_overrides: Mapped[dict[str, int] | None] = mapped_column(JSONB)

    owners: Mapped[list[User]] = relationship(secondary=account_owners)


class AccountModuleGroup(Base):
    """The leading group of a module that runs in one group per set of books only (#691, #1389).

    Written by ``tutti.modules.leading``. The row stays while the module is off, so the group keeps
    its claim; it goes with the group, the books or the account. A trigger takes the account from
    the books, and the main books for a row that names only the account.
    """

    __tablename__ = "account_module_groups"

    books_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounting_books.id", ondelete="CASCADE"), primary_key=True
    )
    module_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), FetchedValue(), index=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )


class AccountExport(Base):
    """Export of everything an account holds, built in the background as a ZIP file.

    The file lies below ``DATA_DIR/accounts/<account_id>/exports`` and is removed after a few
    days; the row stays as a record. The export of a single module of one group (#728) is the
    same job with ``group_id`` and ``module_key`` set; ``granted`` holds the restricted
    permissions the requester held (``ModuleSpec.export_rights``), which decide what the archive
    leaves out. Account exports have all three empty.
    """

    __tablename__ = "account_exports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    state: Mapped[ExportState] = mapped_column(string_enum(ExportState), default=ExportState.QUEUED)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    module_key: Mapped[str | None] = mapped_column(String(32))
    granted: Mapped[list[str] | None] = mapped_column(ARRAY(String))
    file_name: Mapped[str | None]
    size_bytes: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Last sign of life of the job while it runs (#1044)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def current_state(self) -> ExportState:
        """State to show: a job without a sign of life counts as failed before anybody notes it."""
        silent = utc_now() - (self.heartbeat_at or self.created_at) > EXPORT_SILENCE
        if self.state in UNFINISHED_EXPORTS and silent:
            return ExportState.FAILED
        return self.state

    @property
    def current_error(self) -> str | None:
        """Why the export failed, matching ``current_state``."""
        if self.state in UNFINISHED_EXPORTS and self.current_state == ExportState.FAILED:
            return EXPORT_INTERRUPTED
        return self.error


class QuotaMetric(StrEnum):
    """What is counted per account."""

    STORAGE = "storage"
    MEMBERS = "members"
    GROUPS = "groups"
    IMPORT_PAGES = "import_pages"
    VISION_PAGES = "vision_pages"


class QuotaProfile(Base):
    """Named limits an account can get; a limit left empty means unlimited.

    ``modules`` lists the module keys the profile includes, empty means all modules.
    """

    __tablename__ = "quota_profiles"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(unique=True)
    max_storage_bytes: Mapped[int | None] = mapped_column(BigInteger)
    max_members: Mapped[int | None]
    max_groups: Mapped[int | None]
    max_import_pages_month: Mapped[int | None]
    max_vision_pages_month: Mapped[int | None]
    modules: Mapped[list[str] | None] = mapped_column(ARRAY(String))


class AccountUsage(Base):
    """Current value of one counter of an account.

    Monthly counters have one row per month (``period`` is the first day of the month), the
    others a single row with the first day of the year 1970 as period.
    """

    __tablename__ = "account_usage"

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    metric: Mapped[str] = mapped_column(String(24), primary_key=True)
    period: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class UsageEvent(Base):
    """One booking on a counter, the basis for reconciliation and statistics."""

    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_events_account_id_at", "account_id", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="SET NULL"))
    metric: Mapped[str] = mapped_column(String(24))
    delta: Mapped[int] = mapped_column(BigInteger)
    ref: Mapped[str | None]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class UsageDaily(Base):
    """One figure of the statistics, per account, group and day.

    Account-level figures (the quota history) use ``ACCOUNT_ROW`` as group. Snapshot figures
    (stock, members, activity) hold the value of that night, counting figures (downloads, import
    work) the sum of that day. Old days are folded into one row per month. There is deliberately
    no row per person or per file: the statistics count, they do not record who did what.
    ``group_id`` has no foreign key because of ``ACCOUNT_ROW``: the rows of a group go with its
    account, so code that deletes a single group must delete its rows here too.
    """

    __tablename__ = "usage_daily"
    # The pages read by group (and metric, day), the primary key starts with the account
    __table_args__ = (Index("ix_usage_daily_group_id_metric_day", "group_id", "metric", "day"),)

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    metric: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, default=0)


class DownloadDaily(Base):
    """How often a score set was downloaded on a day, for the most downloaded list.

    Only a counter per score set and day; who downloaded is not stored.
    """

    __tablename__ = "download_daily"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    score_set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("score_sets.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(default=0)
