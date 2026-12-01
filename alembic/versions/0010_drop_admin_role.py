# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drop the admin role from memberships, app admin lives only on the user

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_ROLE_CHECK = "role IN ('admin', 'editor', 'member')"
NEW_ROLE_CHECK = "role IN ('editor', 'member')"


def upgrade() -> None:
    """Turns leftover admin roles into editors and narrows the CHECK constraint."""
    # An admin role in a group meant running it, which is what the editor does now
    op.execute("UPDATE memberships SET role = 'editor' WHERE role = 'admin'")
    op.drop_constraint(op.f("ck_memberships_role"), "memberships", type_="check")
    op.create_check_constraint(op.f("ck_memberships_role"), "memberships", NEW_ROLE_CHECK)


def downgrade() -> None:
    """Widens the CHECK constraint again; roles stay as they are."""
    op.drop_constraint(op.f("ck_memberships_role"), "memberships", type_="check")
    op.create_check_constraint(op.f("ck_memberships_role"), "memberships", OLD_ROLE_CHECK)
