# SPDX-License-Identifier: AGPL-3.0-or-later
"""Raise the rights version once per statement instead of once per row

Refs #1017

The triggers of migration 0033 updated the row of the group for every single permission. A new group
gets more than two hundred of them at once, so its row was rewritten as often. The triggers now
look at all rows of a statement together. When the version rises stays the same: with every insert,
update and delete that can change rights, cascades and statements past the ORM included.

Revision ID: 0151
Revises: 0150
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0151"
down_revision: str | None = "0150"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ``changed`` holds the rows of the statement: the new ones, for a delete the old ones. Postgres
# plans a query only once its branch runs, so each table only needs the columns of its own branch.
BUMP_FUNCTION = """
CREATE FUNCTION bump_rights_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME IN ('roles', 'memberships') THEN
        UPDATE groups SET rights_version = rights_version + 1
        WHERE id IN (SELECT group_id FROM changed);
    ELSIF TG_TABLE_NAME = 'role_permissions' THEN
        UPDATE groups SET rights_version = rights_version + 1
        WHERE id IN (
            SELECT roles.group_id FROM changed JOIN roles ON roles.id = changed.role_id
        );
    ELSE
        UPDATE groups SET rights_version = rights_version + 1
        WHERE id IN (
            SELECT memberships.group_id FROM changed
            JOIN memberships ON memberships.id = changed.membership_id
        );
    END IF;
    RETURN NULL;
END;
$$
"""

# Table and the events that can change permissions of a membership, as in migration 0033. A trigger
# that sees the rows of its statement can only have one event.
TRIGGERS = {
    "role_permissions": ("INSERT", "UPDATE", "DELETE"),
    "membership_roles": ("INSERT", "UPDATE", "DELETE"),
    # A deleted role or membership takes its rows of the tables above with it; the cascade may
    # remove the parent first, so its own trigger raises the version too
    "roles": ("DELETE",),
    "memberships": ("DELETE",),
}

# With several pods the old version still answers while this runs. A request reads the memberships
# first, so the tables are locked in that order and all at once, before the first change.
LOCK = "LOCK TABLE memberships, membership_roles, roles, role_permissions IN ACCESS EXCLUSIVE MODE"

# The function and events of migration 0033, for the way back
OLD_FUNCTION = """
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


def upgrade() -> None:
    """Replaces the triggers per row by triggers per statement."""
    op.execute(LOCK)
    for table in TRIGGERS:
        op.execute(f"DROP TRIGGER {table}_bump_rights_version ON {table}")
    op.execute("DROP FUNCTION notenwart_bump_rights_version()")
    op.execute(BUMP_FUNCTION)
    for table, events in TRIGGERS.items():
        for event in events:
            rows = "OLD" if event == "DELETE" else "NEW"
            op.execute(
                f"CREATE TRIGGER {table}_bump_rights_version_{event.lower()} "
                f"AFTER {event} ON {table} REFERENCING {rows} TABLE AS changed "
                "FOR EACH STATEMENT EXECUTE FUNCTION bump_rights_version()"
            )


def downgrade() -> None:
    """Puts the triggers per row back."""
    op.execute(LOCK)
    for table, events in TRIGGERS.items():
        for event in events:
            op.execute(f"DROP TRIGGER {table}_bump_rights_version_{event.lower()} ON {table}")
    op.execute("DROP FUNCTION bump_rights_version()")
    op.execute(OLD_FUNCTION)
    for table, events in TRIGGERS.items():
        op.execute(
            f"CREATE TRIGGER {table}_bump_rights_version AFTER {' OR '.join(events)} ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION notenwart_bump_rights_version()"
        )
