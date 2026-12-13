# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export of a single module: scope columns on account_exports

Refs #728

Adds ``group_id``, ``module_key`` and ``granted`` to ``account_exports``. All three stay empty for
the exports of whole accounts, so existing rows are unchanged; a module export sets them. The
downgrade drops the columns and deletes the rows of module exports first, as they would read as
account exports afterwards.

Revision ID: 0116
Revises: 0115
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0116"
down_revision: str | None = "0115"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the three nullable columns and the index and foreign key of ``group_id``."""
    op.add_column("account_exports", sa.Column("group_id", sa.Uuid(), nullable=True))
    op.add_column("account_exports", sa.Column("module_key", sa.String(length=32), nullable=True))
    op.add_column(
        "account_exports",
        sa.Column("granted", postgresql.ARRAY(sa.String()), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_account_exports_group_id_groups"),
        "account_exports",
        "groups",
        ["group_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        op.f("ix_account_exports_group_id"), "account_exports", ["group_id"], unique=False
    )


def downgrade() -> None:
    """Deletes the module exports and drops the columns again."""
    op.execute("DELETE FROM account_exports WHERE module_key IS NOT NULL")
    op.drop_index(op.f("ix_account_exports_group_id"), table_name="account_exports")
    op.drop_constraint(
        op.f("fk_account_exports_group_id_groups"), "account_exports", type_="foreignkey"
    )
    op.drop_column("account_exports", "granted")
    op.drop_column("account_exports", "module_key")
    op.drop_column("account_exports", "group_id")
