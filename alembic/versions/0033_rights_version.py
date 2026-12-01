# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add a rights version to groups, raised by triggers whenever permissions change

Revision ID: 0033
Revises: 0032
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Raises groups.rights_version for the group a changed row belongs to. Triggers instead of
# mapper events: they also see cascades and statements that bypass the ORM, so a cached set of
# permissions can never outlive a change.
BUMP_FUNCTION = """
CREATE FUNCTION notenwart_bump_rights_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    changed record;
    target uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        changed := OLD;
    ELSE
        changed := NEW;
    END IF;
    IF TG_TABLE_NAME IN ('roles', 'memberships') THEN
        target := changed.group_id;
    ELSIF TG_TABLE_NAME = 'role_permissions' THEN
        SELECT group_id INTO target FROM roles WHERE id = changed.role_id;
    ELSE
        SELECT group_id INTO target FROM memberships WHERE id = changed.membership_id;
    END IF;
    IF target IS NOT NULL THEN
        UPDATE groups SET rights_version = rights_version + 1 WHERE id = target;
    END IF;
    RETURN NULL;
END;
$$
"""

# Table and the events that can change permissions of a membership
TRIGGERS = {
    "role_permissions": "INSERT OR UPDATE OR DELETE",
    "membership_roles": "INSERT OR UPDATE OR DELETE",
    # A deleted role or membership takes its rows of the tables above with it; the cascade may
    # remove the parent first, so its own trigger raises the version too
    "roles": "DELETE",
    "memberships": "DELETE",
}


def upgrade() -> None:
    """Adds ``groups.rights_version`` and the triggers that raise it."""
    op.add_column(
        "groups",
        sa.Column("rights_version", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.execute(BUMP_FUNCTION)
    for table, events in TRIGGERS.items():
        op.execute(
            f"CREATE TRIGGER {table}_bump_rights_version AFTER {events} ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION notenwart_bump_rights_version()"
        )


def downgrade() -> None:
    """Removes the triggers, the function and the column."""
    for table in TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_bump_rights_version ON {table}")
    op.execute("DROP FUNCTION IF EXISTS notenwart_bump_rights_version()")
    op.drop_column("groups", "rights_version")
