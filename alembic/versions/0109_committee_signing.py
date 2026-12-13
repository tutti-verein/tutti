# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add signing the minutes in Tutti (device of the keeper, settings, earlier versions)

Refs #756

``committee_signatures`` (the table and the status ``signing`` of a meeting exist since 0095) gets
``on_device_of_id`` (account of the keeper of the minutes whose device collected the signature of a
person without an account, ``SET NULL``, indexed) and ``on_device_name`` (their name, which survives
the account). One CHECK ``account_or_device`` keeps ``signed_by_id`` and ``on_device_of_id`` apart,
and a partial unique index ``uq_committee_signatures_valid_role`` allows one valid signature per
role and meeting (``other`` excepted, revoked signatures do not count).

``committee_settings`` gets ``sign_without_drawing`` (default off) and ``sign_on_device`` (default
on). The new table ``committee_meeting_versions`` keeps the closed snapshot of minutes that were
opened again, so the old text stays readable next to its revoked signatures. A signature gets
``fields_sha256`` (checksum over its own fields, so a change of the drawing or the person shows in
``verify``) and ``meeting_version_id`` (the earlier version a revoked signature belongs to, ``SET
NULL``, indexed).

Data: existing signatures (none can have been written before this issue) keep their values and get
no device; the settings rows get the defaults.

Revision ID: 0109
Revises: 0108
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0109"
down_revision: str | None = "0108"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the device columns, the settings and the table of earlier versions."""
    op.add_column("committee_signatures", sa.Column("on_device_of_id", sa.Uuid(), nullable=True))
    op.add_column(
        "committee_signatures", sa.Column("on_device_name", sa.String(length=200), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_committee_signatures_on_device_of_id_users"),
        "committee_signatures",
        "users",
        ["on_device_of_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_committee_signatures_on_device_of_id",
        "committee_signatures",
        ["on_device_of_id"],
        unique=False,
    )
    op.create_check_constraint(
        op.f("ck_committee_signatures_account_or_device"),
        "committee_signatures",
        "signed_by_id IS NULL OR on_device_of_id IS NULL",
    )
    op.create_index(
        "uq_committee_signatures_valid_role",
        "committee_signatures",
        ["meeting_id", "role"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL AND role <> 'other'"),
    )

    op.add_column(
        "committee_settings",
        sa.Column(
            "sign_without_drawing", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "committee_settings",
        sa.Column("sign_on_device", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )

    op.create_table(
        "committee_meeting_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("finalised_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalised_by_id", sa.Uuid(), nullable=True),
        sa.Column("reopened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reopened_reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["finalised_by_id"],
            ["users.id"],
            name=op.f("fk_committee_meeting_versions_finalised_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_meeting_versions_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_meeting_versions_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_meeting_versions")),
    )
    op.create_index(
        "ix_committee_meeting_versions_meeting_id",
        "committee_meeting_versions",
        ["meeting_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_meeting_versions_finalised_by_id",
        "committee_meeting_versions",
        ["finalised_by_id"],
        unique=False,
    )
    op.add_column(
        "committee_signatures",
        sa.Column("fields_sha256", sa.String(length=64), server_default="", nullable=False),
    )
    op.add_column("committee_signatures", sa.Column("meeting_version_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_committee_signatures_version_id",
        "committee_signatures",
        "committee_meeting_versions",
        ["meeting_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_committee_signatures_meeting_version_id",
        "committee_signatures",
        ["meeting_version_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drops what the upgrade added; the earlier versions of reopened minutes are lost."""
    op.drop_index("ix_committee_signatures_meeting_version_id", table_name="committee_signatures")
    op.drop_constraint(
        "fk_committee_signatures_version_id",
        "committee_signatures",
        type_="foreignkey",
    )
    op.drop_column("committee_signatures", "meeting_version_id")
    op.drop_column("committee_signatures", "fields_sha256")
    op.drop_index(
        "ix_committee_meeting_versions_finalised_by_id", table_name="committee_meeting_versions"
    )
    op.drop_index(
        "ix_committee_meeting_versions_meeting_id", table_name="committee_meeting_versions"
    )
    op.drop_table("committee_meeting_versions")
    op.drop_column("committee_settings", "sign_on_device")
    op.drop_column("committee_settings", "sign_without_drawing")
    op.drop_index("uq_committee_signatures_valid_role", table_name="committee_signatures")
    op.drop_constraint(
        op.f("ck_committee_signatures_account_or_device"), "committee_signatures", type_="check"
    )
    op.drop_index("ix_committee_signatures_on_device_of_id", table_name="committee_signatures")
    op.drop_constraint(
        op.f("fk_committee_signatures_on_device_of_id_users"),
        "committee_signatures",
        type_="foreignkey",
    )
    op.drop_column("committee_signatures", "on_device_name")
    op.drop_column("committee_signatures", "on_device_of_id")
