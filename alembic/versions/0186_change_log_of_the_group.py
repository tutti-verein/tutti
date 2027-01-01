# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prepare the history for one change log of the whole group

An event tells where the change was made (web, app, assistant); older events stay without it. Two
indexes serve the log, newest first and by person. The right to open it goes to the owners of a
group: the role "Vorstand" gets it at the start of the app like every new right, the own roles of a
club that manage the roles get it here.

Refs #1458

Revision ID: 0186
Revises: 0185
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0186"
down_revision: str | None = "0185"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "object_events"
ORIGINS = ("web", "app", "assistant")
BY_TIME = "ix_object_events_group_time"
BY_ACTOR = "ix_object_events_actor"
RIGHT = "gruppe.protokoll"


def upgrade() -> None:
    """Adds the origin of an event, the indexes and the right of the owners."""
    op.add_column(TABLE, sa.Column("origin", sa.String(length=16), nullable=True))
    values = ", ".join(f"'{origin}'" for origin in ORIGINS)
    op.create_check_constraint(
        op.f("ck_object_events_origin"), TABLE, f"origin IS NULL OR origin IN ({values})"
    )
    op.create_index(BY_TIME, TABLE, ["group_id", "occurred_at", "seq"])
    op.create_index(BY_ACTOR, TABLE, ["group_id", "actor_id", "occurred_at", "seq"])
    # Whoever may give rights could take this one themselves, so nobody learns more than before
    op.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission) "
            "SELECT role_id, :right FROM role_permissions WHERE permission = 'gruppe.rollen' "
            "ON CONFLICT DO NOTHING"
        ).bindparams(right=RIGHT)
    )


def downgrade() -> None:
    """Takes the origin, the indexes and the right away; the origins are lost."""
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission = :right").bindparams(right=RIGHT)
    )
    op.drop_index(BY_ACTOR, table_name=TABLE)
    op.drop_index(BY_TIME, table_name=TABLE)
    op.drop_constraint(op.f("ck_object_events_origin"), TABLE, type_="check")
    op.drop_column(TABLE, "origin")
