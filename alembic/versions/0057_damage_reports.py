# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add damage and loss reports of members to inventory maintenance records (#425)

Revision ID: 0057
Revises: 0056
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0057"
down_revision: str | None = "0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPORT_KIND_CHECK = "report_kind IN ('damage', 'loss')"
REPORT_TEXT_CHECK = "(report_kind IS NULL) = (report_text IS NULL)"


def upgrade() -> None:
    """Adds ``report_kind``, ``reported_by_membership_id`` and ``report_text`` to maintenance.

    All stay empty for existing records: they were entered by those who look after the
    inventory. The membership falls back to empty when it is deleted, kind and text stay.
    """
    op.add_column(
        "inventory_maintenance", sa.Column("report_kind", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "inventory_maintenance",
        sa.Column("reported_by_membership_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "inventory_maintenance", sa.Column("report_text", sa.String(length=500), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_inventory_maintenance_reported_by_membership_id_memberships"),
        "inventory_maintenance",
        "memberships",
        ["reported_by_membership_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_inventory_maintenance_report_kind"), "inventory_maintenance", REPORT_KIND_CHECK
    )
    op.create_check_constraint(
        op.f("ck_inventory_maintenance_report_has_kind"),
        "inventory_maintenance",
        "reported_by_membership_id IS NULL OR report_kind IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_inventory_maintenance_report_has_text"), "inventory_maintenance", REPORT_TEXT_CHECK
    )
    op.create_index(
        "ix_inventory_maintenance_reported_by_membership_id",
        "inventory_maintenance",
        ["reported_by_membership_id"],
    )


def downgrade() -> None:
    """Drops the columns; the records stay as plain repairs without a reporting member."""
    op.drop_index(
        "ix_inventory_maintenance_reported_by_membership_id", table_name="inventory_maintenance"
    )
    op.drop_constraint(
        op.f("ck_inventory_maintenance_report_has_text"), "inventory_maintenance", type_="check"
    )
    op.drop_constraint(
        op.f("ck_inventory_maintenance_report_has_kind"), "inventory_maintenance", type_="check"
    )
    op.drop_constraint(
        op.f("ck_inventory_maintenance_report_kind"), "inventory_maintenance", type_="check"
    )
    op.drop_constraint(
        op.f("fk_inventory_maintenance_reported_by_membership_id_memberships"),
        "inventory_maintenance",
        type_="foreignkey",
    )
    op.drop_column("inventory_maintenance", "report_text")
    op.drop_column("inventory_maintenance", "reported_by_membership_id")
    op.drop_column("inventory_maintenance", "report_kind")
