# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reminder mail to the responsible members before a committee meeting

Refs #842

Adds the three settings of the reminder to ``committee_settings`` (``reminders_enabled`` off,
``reminder_days_before`` 3, ``reminder_hour`` 18, with checks for the allowed ranges) and the table
``committee_reminders_sent``: one row per meeting and member who got the reminder, so nobody gets
it twice (``sent_at`` is NULL after a failed attempt, ``attempts`` and ``last_attempt_at``
limit the retries). Existing groups keep reminders off.
The downgrade drops the table and the columns; the
record of sent reminders is lost.

Revision ID: 0115
Revises: 0114
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0115"
down_revision: str | None = "0114"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the reminder settings and the table of sent reminders."""
    op.add_column(
        "committee_settings",
        sa.Column(
            "reminders_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "committee_settings",
        sa.Column(
            "reminder_days_before", sa.Integer(), server_default=sa.text("3"), nullable=False
        ),
    )
    op.add_column(
        "committee_settings",
        sa.Column("reminder_hour", sa.Integer(), server_default=sa.text("18"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_committee_settings_reminder_days_before"),
        "committee_settings",
        "reminder_days_before BETWEEN 1 AND 14",
    )
    op.create_check_constraint(
        op.f("ck_committee_settings_reminder_hour"),
        "committee_settings",
        "reminder_hour BETWEEN 0 AND 23",
    )
    op.create_table(
        "committee_reminders_sent",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("meeting_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "last_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_reminders_sent_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["committee_meetings.id"],
            name=op.f("fk_committee_reminders_sent_meeting_id_committee_meetings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_committee_reminders_sent_membership_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_reminders_sent")),
        sa.UniqueConstraint(
            "meeting_id", "membership_id", name=op.f("uq_committee_reminders_sent_meeting_id")
        ),
    )
    op.create_index(
        "ix_committee_reminders_sent_meeting_id", "committee_reminders_sent", ["meeting_id"]
    )
    op.create_index(
        "ix_committee_reminders_sent_membership_id", "committee_reminders_sent", ["membership_id"]
    )


def downgrade() -> None:
    """Drops the table of sent reminders and the three settings."""
    op.drop_index(
        "ix_committee_reminders_sent_membership_id", table_name="committee_reminders_sent"
    )
    op.drop_index("ix_committee_reminders_sent_meeting_id", table_name="committee_reminders_sent")
    op.drop_table("committee_reminders_sent")
    op.drop_constraint(
        op.f("ck_committee_settings_reminder_hour"), "committee_settings", type_="check"
    )
    op.drop_constraint(
        op.f("ck_committee_settings_reminder_days_before"), "committee_settings", type_="check"
    )
    op.drop_column("committee_settings", "reminder_hour")
    op.drop_column("committee_settings", "reminder_days_before")
    op.drop_column("committee_settings", "reminders_enabled")
