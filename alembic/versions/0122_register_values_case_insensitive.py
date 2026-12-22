# SPDX-License-Identifier: AGPL-3.0-or-later
"""Value list names of the card index are unique ignoring case

Refs #710

The services already refuse a name that differs only in case; this makes the database say so
too, so two requests at once cannot both pass. The unique constraint on (account, kind, name)
becomes a unique index on (account, kind, lower(name)). The table is new with the module and
holds no data that clashes in practice; should two names differ only in case the upgrade fails
and one of them has to be renamed first.

Revision ID: 0122
Revises: 0121
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0122"
down_revision: str | None = "0121"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "uq_register_values_account_kind_name"


def upgrade() -> None:
    """Replaces the unique constraint by a unique index on the lower-cased name."""
    op.drop_constraint(NAME, "register_values", type_="unique")
    op.create_index(
        NAME,
        "register_values",
        ["account_id", "kind", sa.text("lower(name)")],
        unique=True,
    )


def downgrade() -> None:
    """Restores the case-sensitive unique constraint."""
    op.drop_index(NAME, table_name="register_values")
    op.create_unique_constraint(NAME, "register_values", ["account_id", "kind", "name"])
