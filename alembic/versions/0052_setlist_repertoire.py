# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add repertoire setlists, sort mode and entry timestamps (#408)

Revision ID: 0052
Revises: 0051
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KIND_CHECK = "kind IN ('concert', 'rehearsal', 'parade')"
NEW_KIND_CHECK = "kind IN ('concert', 'rehearsal', 'parade', 'repertoire')"
SORT_MODE_CHECK = "sort_mode IN ('manual', 'alphabetical')"


def upgrade() -> None:
    """Allows the kind ``repertoire``, adds ``setlists.sort_mode`` and ``setlist_entries.added_at``.

    Existing entries get the creation time of their setlist as ``added_at``. The column is
    added as nullable, filled with SQL and then set to NOT NULL, without a server default
    because the model sets the value in Python.
    """
    op.drop_constraint(op.f("ck_setlists_kind"), "setlists", type_="check")
    op.create_check_constraint(op.f("ck_setlists_kind"), "setlists", NEW_KIND_CHECK)

    op.add_column(
        "setlists",
        sa.Column("sort_mode", sa.String(length=16), server_default="manual", nullable=False),
    )
    op.create_check_constraint(op.f("ck_setlists_sort_mode"), "setlists", SORT_MODE_CHECK)

    op.add_column(
        "setlist_entries", sa.Column("added_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "UPDATE setlist_entries SET added_at = setlists.created_at "
        "FROM setlists WHERE setlists.id = setlist_entries.setlist_id"
    )
    op.alter_column("setlist_entries", "added_at", nullable=False)


def downgrade() -> None:
    """Drops the new columns and narrows the kind CHECK again.

    Not lossless: the old CHECK has no ``repertoire``, so those setlists become
    ``concert`` before it is restored (their entries stay). The sort mode and the
    ``added_at`` timestamps of entries are lost.
    """
    op.drop_column("setlist_entries", "added_at")
    op.drop_constraint(op.f("ck_setlists_sort_mode"), "setlists", type_="check")
    op.drop_column("setlists", "sort_mode")

    op.execute("UPDATE setlists SET kind = 'concert' WHERE kind = 'repertoire'")
    op.drop_constraint(op.f("ck_setlists_kind"), "setlists", type_="check")
    op.create_check_constraint(op.f("ck_setlists_kind"), "setlists", OLD_KIND_CHECK)
