# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep what a member status means apart from its name

Refs #1066

Revision ID: 0158
Revises: 0157
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0158"
down_revision: str | None = "0157"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The names Tutti went by until now, ignoring case
MEANINGS = {
    "aktiv": "active",
    "passiv/fördernd": "supporting",
    "ehrenmitglied": "honorary",
    "extern": "external",
    "aushilfe": "helper",
    "gast": "guest",
    "ausgetreten": "left",
    "verstorben": "deceased",
}


def upgrade() -> None:
    """Adds ``register_values.meaning`` and fills it from the names.

    A status that was renamed before had lost its meaning already and stays without; the club
    chooses it in the value lists.
    """
    op.add_column("register_values", sa.Column("meaning", sa.String(length=16), nullable=True))
    values = sa.table(
        "register_values", sa.column("kind"), sa.column("name"), sa.column("meaning", sa.String())
    )
    op.execute(
        values.update()
        .where(values.c.kind == "status", sa.func.lower(values.c.name).in_(MEANINGS))
        .values(
            meaning=sa.case(
                *((sa.func.lower(values.c.name) == name, key) for name, key in MEANINGS.items())
            )
        )
    )
    known = ", ".join(f"'{key}'" for key in MEANINGS.values())
    op.create_check_constraint(
        op.f("ck_register_values_meaning"), "register_values", f"meaning IN ({known})"
    )
    op.create_check_constraint(
        op.f("ck_register_values_meaning_of_status"),
        "register_values",
        "meaning IS NULL OR kind = 'status'",
    )


def downgrade() -> None:
    """Drops the column; the names decide again."""
    op.drop_column("register_values", "meaning")
