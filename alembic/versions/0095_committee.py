# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the committee module: meetings, agenda, minutes, decisions, tasks and signatures

Refs #592, #756, #772

Creates the tables of the module "Ausschuss" (``committee_*``): seats, rubrics, templates,
meetings with attendances, sections and items, topics, decisions, tasks with assignees,
appointments, birthdays, documents, signatures (status ``signing`` of a meeting included), links
of items to objects of other modules and the sync deletions. The tables start empty, nothing has
to move.

Revision ID: 0095
Revises: 0094
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0095"
down_revision: str | None = "0094"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _quarter_hour(table: str, column: str) -> sa.CheckConstraint:
    """Builds the CHECK that keeps a time column on a quarter of an hour.

    :param table: Table of the column, part of the name.
    :param column: Name of the ``time`` column.
    :return: The constraint; an empty value passes.
    """
    return sa.CheckConstraint(
        f"{column} IS NULL OR (extract(minute FROM {column})::int % 15 = 0 "
        f"AND extract(second FROM {column}) = 0)",
        name=op.f(f"ck_{table}_{column}_quarter_hour"),
    )


def upgrade() -> None:
    """Creates the tables of the committee with their keys, checks and indexes."""
    op.create_table(
        "committee_appointments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("host", sa.String(length=200), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("starts_at", sa.Time(), nullable=True),
        sa.Column("ends_at", sa.Time(), nullable=True),
        sa.Column("meeting_point", sa.String(length=200), nullable=True),
        sa.Column("meeting_at", sa.Time(), nullable=True),
        sa.Column(
            "origin",
            sa.Enum("own", "invitation", name="appointmentorigin", native_enum=False, length=16),
            server_default="own",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "polling",
                "accepted",
                "declined",
                "cancelled",
                name="appointmentstatus",
                native_enum=False,
                length=16,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column("reply_sent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("terms", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        _quarter_hour("committee_appointments", "ends_at"),
        sa.CheckConstraint(
            "ends_on IS NULL OR ends_on >= starts_on", name=op.f("ck_committee_appointments_period")
        ),
        _quarter_hour("committee_appointments", "meeting_at"),
        _quarter_hour("committee_appointments", "starts_at"),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_appointments_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_appointments")),
    )
    op.create_index(
        "ix_committee_appointments_group_id_change_seq",
        "committee_appointments",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_appointments_group_id_starts_on",
        "committee_appointments",
        ["group_id", "starts_on"],
        unique=False,
    )
    op.create_table(
        "committee_birthdays",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column("member_kind", sa.String(length=32), nullable=True),
        sa.Column("gift_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column(
            "serenade",
            sa.Enum("wanted", "unwanted", "unknown", name="serenade", native_enum=False, length=16),
            server_default="unknown",
            nullable=False,
        ),
        sa.Column("visitors", sa.Text(), nullable=True),
        sa.Column("done", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "age IS NULL OR age >= 0", name=op.f("ck_committee_birthdays_age_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_birthdays_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_birthdays")),
    )
    op.create_index(
        "ix_committee_birthdays_group_id_day",
        "committee_birthdays",
        ["group_id", "day"],
        unique=False,
    )
    op.create_table(
        "committee_rubrics",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_rubrics_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_rubrics")),
        sa.UniqueConstraint("group_id", "name", name=op.f("uq_committee_rubrics_group_id")),
    )
    op.create_index(
        "ix_committee_rubrics_group_id_position",
        "committee_rubrics",
        ["group_id", "position"],
        unique=False,
    )
    op.create_table(
        "committee_sync_deletions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("object_id", sa.Uuid(), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_sync_deletions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_sync_deletions")),
    )
    op.create_index(
        op.f("ix_committee_sync_deletions_deleted_at"),
        "committee_sync_deletions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_committee_sync_deletions_group_id_change_seq",
        "committee_sync_deletions",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_table(
        "committee_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("starts_at", sa.Time(), nullable=True),
        sa.Column("ends_at", sa.Time(), nullable=True),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        _quarter_hour("committee_templates", "ends_at"),
        _quarter_hour("committee_templates", "starts_at"),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_templates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_templates")),
    )
    op.create_index(
        "ix_committee_templates_group_id", "committee_templates", ["group_id"], unique=False
    )
    op.create_index(
        "uq_committee_templates_default",
        "committee_templates",
        ["group_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "committee_template_sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("rubric_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "blocks",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("preset", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_template_sections_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rubric_id"],
            ["committee_rubrics.id"],
            name=op.f("fk_committee_template_sections_rubric_id_committee_rubrics"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["committee_templates.id"],
            name=op.f("fk_committee_template_sections_template_id_committee_templates"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_template_sections")),
        sa.UniqueConstraint(
            "template_id", "rubric_id", name=op.f("uq_committee_template_sections_template_id")
        ),
    )
    op.create_index(
        "ix_committee_template_sections_rubric_id",
        "committee_template_sections",
        ["rubric_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_template_sections_template_id_position",
        "committee_template_sections",
        ["template_id", "position"],
        unique=False,
    )
    op.create_table(
        "committee_meetings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("starts_at", sa.Time(), nullable=True),
        sa.Column("ends_at", sa.Time(), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("online_url", sa.String(length=500), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "planned",
                "running",
                "review",
                "signing",
                "final",
                "cancelled",
                name="meetingstatus",
                native_enum=False,
                length=16,
            ),
            server_default="planned",
            nullable=False,
        ),
        sa.Column("chair_membership_id", sa.Uuid(), nullable=True),
        sa.Column("chair_name", sa.String(length=200), nullable=True),
        sa.Column("minutes_by_membership_id", sa.Uuid(), nullable=True),
        sa.Column("minutes_by_name", sa.String(length=200), nullable=True),
        sa.Column("template_id", sa.Uuid(), nullable=True),
        sa.Column("previous_meeting_id", sa.Uuid(), nullable=True),
        sa.Column("finalised_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalised_by_id", sa.Uuid(), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "chair_membership_id IS NULL OR chair_name IS NULL",
            name=op.f("ck_committee_meetings_chair_membership_id_or_name"),
        ),
        _quarter_hour("committee_meetings", "ends_at"),
        sa.CheckConstraint(
            "minutes_by_membership_id IS NULL OR minutes_by_name IS NULL",
            name=op.f("ck_committee_meetings_minutes_by_membership_id_or_name"),
        ),
        _quarter_hour("committee_meetings", "starts_at"),
        sa.CheckConstraint(
            "starts_at IS NULL OR ends_at IS NULL OR ends_at >= starts_at",
            name=op.f("ck_committee_meetings_times"),
        ),
        sa.ForeignKeyConstraint(
            ["chair_membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_meetings_chair_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["finalised_by_id"],
            ["users.id"],
            name=op.f("fk_committee_meetings_finalised_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_meetings_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["minutes_by_membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_meetings_minutes_by_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["previous_meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_meetings_previous_meeting_id_committee_meetings"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["committee_templates.id"],
            name=op.f("fk_committee_meetings_template_id_committee_templates"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_meetings")),
    )
    op.create_index(
        "ix_committee_meetings_chair_membership_id",
        "committee_meetings",
        ["chair_membership_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meetings_group_id_change_seq",
        "committee_meetings",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meetings_group_id_day",
        "committee_meetings",
        ["group_id", "day"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meetings_minutes_by_membership_id",
        "committee_meetings",
        ["minutes_by_membership_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meetings_previous_meeting_id",
        "committee_meetings",
        ["previous_meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meetings_template_id", "committee_meetings", ["template_id"], unique=False
    )
    op.create_table(
        "committee_seats",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("short_name", sa.String(length=100), nullable=True),
        sa.Column("function", sa.String(length=200), nullable=True),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("active_from", sa.Date(), nullable=True),
        sa.Column("active_to", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "active_to IS NULL OR active_from IS NULL OR active_to >= active_from",
            name=op.f("ck_committee_seats_period"),
        ),
        sa.CheckConstraint(
            "membership_id IS NULL OR name IS NULL",
            name=op.f("ck_committee_seats_membership_id_or_name"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_seats_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_seats_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_seats")),
    )
    op.create_index(
        "ix_committee_seats_group_id_position",
        "committee_seats",
        ["group_id", "position"],
        unique=False,
    )
    op.create_index(
        "ix_committee_seats_membership_id", "committee_seats", ["membership_id"], unique=False
    )
    op.create_table(
        "committee_topics",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("rubric_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "requested",
                "scheduled",
                "deferred",
                "done",
                name="topicstatus",
                native_enum=False,
                length=16,
            ),
            server_default="requested",
            nullable=False,
        ),
        sa.Column("requested_by_membership_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by_name", sa.String(length=200), nullable=True),
        sa.Column("wanted_for", sa.Date(), nullable=True),
        sa.Column("confidential", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "requested_by_membership_id IS NULL OR requested_by_name IS NULL",
            name=op.f("ck_committee_topics_requested_by_membership_id_or_name"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_topics_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_topics_requested_by_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["rubric_id"],
            ["committee_rubrics.id"],
            name=op.f("fk_committee_topics_rubric_id_committee_rubrics"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_topics")),
    )
    op.create_index(
        "ix_committee_topics_group_id_change_seq",
        "committee_topics",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_topics_group_id_status",
        "committee_topics",
        ["group_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_committee_topics_requested_by_membership_id",
        "committee_topics",
        ["requested_by_membership_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_topics_rubric_id", "committee_topics", ["rubric_id"], unique=False
    )
    op.create_table(
        "committee_attendances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "expected",
                "present",
                "online",
                "excused",
                "absent",
                "guest",
                name="attendancestatus",
                native_enum=False,
                length=16,
            ),
            server_default="expected",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "membership_id IS NULL OR name IS NULL",
            name=op.f("ck_committee_attendances_membership_id_or_name"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_attendances_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_attendances_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_attendances_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_attendances")),
        sa.UniqueConstraint(
            "meeting_id", "membership_id", name=op.f("uq_committee_attendances_meeting_id")
        ),
    )
    op.create_index(
        "ix_committee_attendances_meeting_id", "committee_attendances", ["meeting_id"], unique=False
    )
    op.create_index(
        "ix_committee_attendances_membership_id",
        "committee_attendances",
        ["membership_id"],
        unique=False,
    )
    op.create_table(
        "committee_sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("rubric_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "blocks",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_sections_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_sections_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rubric_id"],
            ["committee_rubrics.id"],
            name=op.f("fk_committee_sections_rubric_id_committee_rubrics"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_sections")),
    )
    op.create_index(
        "ix_committee_sections_meeting_id_position",
        "committee_sections",
        ["meeting_id", "position"],
        unique=False,
    )
    op.create_index(
        "ix_committee_sections_rubric_id", "committee_sections", ["rubric_id"], unique=False
    )
    op.create_table(
        "committee_signatures",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "chair", "minutes", "other", name="signaturerole", native_enum=False, length=16
            ),
            nullable=False,
        ),
        sa.Column("role_label", sa.String(length=200), nullable=True),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("signed_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum("drawn", "confirmed", name="signaturekind", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("drawing", sa.Text(), nullable=True),
        sa.Column("snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "membership_id IS NULL OR name IS NULL",
            name=op.f("ck_committee_signatures_membership_id_or_name"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_signatures_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_signatures_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_signatures_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["signed_by_id"],
            ["users.id"],
            name=op.f("fk_committee_signatures_signed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_signatures")),
    )
    op.create_index(
        "ix_committee_signatures_meeting_id", "committee_signatures", ["meeting_id"], unique=False
    )
    op.create_index(
        "ix_committee_signatures_membership_id",
        "committee_signatures",
        ["membership_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_signatures_signed_by_id",
        "committee_signatures",
        ["signed_by_id"],
        unique=False,
    )
    op.create_table(
        "committee_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("section_id", sa.Uuid(), nullable=False),
        sa.Column("topic_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("preparation", sa.Text(), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("confidential", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum("open", "done", "deferred", name="itemoutcome", native_enum=False, length=16),
            server_default="open",
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_items_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["section_id"],
            ["committee_sections.id"],
            name=op.f("fk_committee_items_section_id_committee_sections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["committee_topics.id"],
            name=op.f("fk_committee_items_topic_id_committee_topics"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_items")),
    )
    op.create_index(
        "ix_committee_items_group_id_change_seq",
        "committee_items",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_items_section_id_position",
        "committee_items",
        ["section_id", "position"],
        unique=False,
    )
    op.create_index("ix_committee_items_topic_id", "committee_items", ["topic_id"], unique=False)
    op.create_table(
        "committee_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "result",
            sa.Enum("accepted", "rejected", name="decisionresult", native_enum=False, length=16),
            server_default="accepted",
            nullable=False,
        ),
        sa.Column("votes_yes", sa.Integer(), nullable=True),
        sa.Column("votes_no", sa.Integer(), nullable=True),
        sa.Column("votes_abstain", sa.Integer(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("condition", sa.Text(), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "(votes_yes IS NULL OR votes_yes >= 0) AND (votes_no IS NULL OR votes_no >= 0) "
            "AND (votes_abstain IS NULL OR votes_abstain >= 0)",
            name=op.f("ck_committee_decisions_votes_not_negative"),
        ),
        sa.CheckConstraint("number >= 1", name=op.f("ck_committee_decisions_number_positive")),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_decisions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["committee_items.id"],
            name=op.f("fk_committee_decisions_item_id_committee_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_decisions_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["committee_decisions.id"],
            name=op.f("fk_committee_decisions_replaced_by_id_committee_decisions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_decisions")),
        sa.UniqueConstraint(
            "group_id", "year", "number", name=op.f("uq_committee_decisions_group_id")
        ),
    )
    op.create_index(
        "ix_committee_decisions_group_id_change_seq",
        "committee_decisions",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_decisions_item_id", "committee_decisions", ["item_id"], unique=False
    )
    op.create_index(
        "ix_committee_decisions_meeting_id", "committee_decisions", ["meeting_id"], unique=False
    )
    op.create_index(
        "ix_committee_decisions_replaced_by_id",
        "committee_decisions",
        ["replaced_by_id"],
        unique=False,
    )
    op.create_table(
        "committee_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum("photo", "document", name="attachmentkind", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("stored_name", sa.String(length=64), nullable=False),
        sa.Column("preview_stored_name", sa.String(length=64), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "preview_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "size_bytes >= 0", name=op.f("ck_committee_documents_size_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_committee_documents_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_documents_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["committee_items.id"],
            name=op.f("fk_committee_documents_item_id_committee_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_documents_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_documents")),
    )
    op.create_index(
        "ix_committee_documents_item_id", "committee_documents", ["item_id"], unique=False
    )
    op.create_index(
        "ix_committee_documents_meeting_id_created_at",
        "committee_documents",
        ["meeting_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "committee_item_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("ref_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("status_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_item_links_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["committee_items.id"],
            name=op.f("fk_committee_item_links_item_id_committee_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_item_links")),
        sa.UniqueConstraint(
            "item_id", "kind", "ref_id", name=op.f("uq_committee_item_links_item_id")
        ),
    )
    op.create_index(
        "ix_committee_item_links_group_id", "committee_item_links", ["group_id"], unique=False
    )
    op.create_table(
        "committee_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "in_progress",
                "done",
                "dropped",
                name="committeetaskstatus",
                native_enum=False,
                length=16,
            ),
            server_default="open",
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["completed_by_id"],
            ["users.id"],
            name=op.f("fk_committee_tasks_completed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_tasks_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["committee_items.id"],
            name=op.f("fk_committee_tasks_item_id_committee_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_tasks_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_tasks")),
    )
    op.create_index(
        "ix_committee_tasks_group_id_change_seq",
        "committee_tasks",
        ["group_id", "change_seq"],
        unique=False,
    )
    op.create_index(
        "ix_committee_tasks_group_id_due_on",
        "committee_tasks",
        ["group_id", "due_on"],
        unique=False,
    )
    op.create_index("ix_committee_tasks_item_id", "committee_tasks", ["item_id"], unique=False)
    op.create_index(
        "ix_committee_tasks_meeting_id", "committee_tasks", ["meeting_id"], unique=False
    )
    op.create_table(
        "committee_task_assignees",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("tentative", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "membership_id IS NULL OR name IS NULL",
            name=op.f("ck_committee_task_assignees_membership_id_or_name"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_task_assignees_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_task_assignees_membership_id_memberships"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["committee_tasks.id"],
            name=op.f("fk_committee_task_assignees_task_id_committee_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_task_assignees")),
        sa.UniqueConstraint(
            "task_id", "membership_id", name=op.f("uq_committee_task_assignees_task_id")
        ),
    )
    op.create_index(
        "ix_committee_task_assignees_membership_id",
        "committee_task_assignees",
        ["membership_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_task_assignees_task_id", "committee_task_assignees", ["task_id"], unique=False
    )


def downgrade() -> None:
    """Drops the committee tables; every meeting, decision and signature is lost."""
    op.drop_index("ix_committee_task_assignees_task_id", table_name="committee_task_assignees")
    op.drop_index(
        "ix_committee_task_assignees_membership_id", table_name="committee_task_assignees"
    )
    op.drop_table("committee_task_assignees")
    op.drop_index("ix_committee_tasks_meeting_id", table_name="committee_tasks")
    op.drop_index("ix_committee_tasks_item_id", table_name="committee_tasks")
    op.drop_index("ix_committee_tasks_group_id_due_on", table_name="committee_tasks")
    op.drop_index("ix_committee_tasks_group_id_change_seq", table_name="committee_tasks")
    op.drop_table("committee_tasks")
    op.drop_index("ix_committee_item_links_group_id", table_name="committee_item_links")
    op.drop_table("committee_item_links")
    op.drop_index("ix_committee_documents_meeting_id_created_at", table_name="committee_documents")
    op.drop_index("ix_committee_documents_item_id", table_name="committee_documents")
    op.drop_table("committee_documents")
    op.drop_index("ix_committee_decisions_replaced_by_id", table_name="committee_decisions")
    op.drop_index("ix_committee_decisions_meeting_id", table_name="committee_decisions")
    op.drop_index("ix_committee_decisions_item_id", table_name="committee_decisions")
    op.drop_index("ix_committee_decisions_group_id_change_seq", table_name="committee_decisions")
    op.drop_table("committee_decisions")
    op.drop_index("ix_committee_items_topic_id", table_name="committee_items")
    op.drop_index("ix_committee_items_section_id_position", table_name="committee_items")
    op.drop_index("ix_committee_items_group_id_change_seq", table_name="committee_items")
    op.drop_table("committee_items")
    op.drop_index("ix_committee_signatures_signed_by_id", table_name="committee_signatures")
    op.drop_index("ix_committee_signatures_membership_id", table_name="committee_signatures")
    op.drop_index("ix_committee_signatures_meeting_id", table_name="committee_signatures")
    op.drop_table("committee_signatures")
    op.drop_index("ix_committee_sections_rubric_id", table_name="committee_sections")
    op.drop_index("ix_committee_sections_meeting_id_position", table_name="committee_sections")
    op.drop_table("committee_sections")
    op.drop_index("ix_committee_attendances_membership_id", table_name="committee_attendances")
    op.drop_index("ix_committee_attendances_meeting_id", table_name="committee_attendances")
    op.drop_table("committee_attendances")
    op.drop_index("ix_committee_topics_rubric_id", table_name="committee_topics")
    op.drop_index("ix_committee_topics_requested_by_membership_id", table_name="committee_topics")
    op.drop_index("ix_committee_topics_group_id_status", table_name="committee_topics")
    op.drop_index("ix_committee_topics_group_id_change_seq", table_name="committee_topics")
    op.drop_table("committee_topics")
    op.drop_index("ix_committee_seats_membership_id", table_name="committee_seats")
    op.drop_index("ix_committee_seats_group_id_position", table_name="committee_seats")
    op.drop_table("committee_seats")
    op.drop_index("ix_committee_meetings_template_id", table_name="committee_meetings")
    op.drop_index("ix_committee_meetings_previous_meeting_id", table_name="committee_meetings")
    op.drop_index("ix_committee_meetings_minutes_by_membership_id", table_name="committee_meetings")
    op.drop_index("ix_committee_meetings_group_id_day", table_name="committee_meetings")
    op.drop_index("ix_committee_meetings_group_id_change_seq", table_name="committee_meetings")
    op.drop_index("ix_committee_meetings_chair_membership_id", table_name="committee_meetings")
    op.drop_table("committee_meetings")
    op.drop_index(
        "ix_committee_template_sections_template_id_position",
        table_name="committee_template_sections",
    )
    op.drop_index(
        "ix_committee_template_sections_rubric_id", table_name="committee_template_sections"
    )
    op.drop_table("committee_template_sections")
    op.drop_index(
        "uq_committee_templates_default",
        table_name="committee_templates",
        postgresql_where=sa.text("is_default"),
    )
    op.drop_index("ix_committee_templates_group_id", table_name="committee_templates")
    op.drop_table("committee_templates")
    op.drop_index(
        "ix_committee_sync_deletions_group_id_change_seq", table_name="committee_sync_deletions"
    )
    op.drop_index(
        op.f("ix_committee_sync_deletions_deleted_at"), table_name="committee_sync_deletions"
    )
    op.drop_table("committee_sync_deletions")
    op.drop_index("ix_committee_rubrics_group_id_position", table_name="committee_rubrics")
    op.drop_table("committee_rubrics")
    op.drop_index("ix_committee_birthdays_group_id_day", table_name="committee_birthdays")
    op.drop_table("committee_birthdays")
    op.drop_index(
        "ix_committee_appointments_group_id_starts_on", table_name="committee_appointments"
    )
    op.drop_index(
        "ix_committee_appointments_group_id_change_seq", table_name="committee_appointments"
    )
    op.drop_table("committee_appointments")
