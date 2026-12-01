# SPDX-License-Identifier: AGPL-3.0-or-later
"""Move roles and permissions of group members into the database

Revision ID: 0024
Revises: 0023
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Permissions of the standard roles as of this revision. Written out here on purpose: a migration
# must not change when the catalog of the app does, the app adds later permissions itself.
MEMBER_PERMISSIONS = ("noten.lesen",)
EDITOR_PERMISSIONS = ("gruppe.verwalten", "noten.lesen", "noten.schreiben", "import.verwenden")


def upgrade() -> None:
    """Creates the role tables, gives every group its two standard roles and drops the old column.

    Members become holders of the member role, editors of the editor role, so nobody gains or
    loses a right.
    """
    op.create_table(
        "roles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=16), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"], ["groups.id"], name=op.f("fk_roles_group_id_groups"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_roles")),
        sa.UniqueConstraint("group_id", "key", name="uq_roles_group_id_key"),
        sa.UniqueConstraint("group_id", "name", name="uq_roles_group_id_name"),
    )
    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("permission", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name=op.f("fk_role_permissions_role_id_roles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("role_id", "permission", name=op.f("pk_role_permissions")),
    )
    op.create_table(
        "membership_roles",
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name=op.f("fk_membership_roles_membership_id_memberships"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name=op.f("fk_membership_roles_role_id_roles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("membership_id", "role_id", name=op.f("pk_membership_roles")),
    )

    for key, name, permissions in (
        ("member", "Mitglied", MEMBER_PERMISSIONS),
        ("editor", "Notenwart", EDITOR_PERMISSIONS),
    ):
        op.execute(
            sa.text(
                "INSERT INTO roles (id, group_id, key, name) "
                "SELECT gen_random_uuid(), id, :key, :name FROM groups"
            ).bindparams(key=key, name=name)
        )
        for permission in permissions:
            op.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_id, permission) "
                    "SELECT id, :permission FROM roles WHERE key = :key"
                ).bindparams(permission=permission, key=key)
            )
        op.execute(
            sa.text(
                "INSERT INTO membership_roles (membership_id, role_id) "
                "SELECT m.id, r.id FROM memberships m "
                "JOIN roles r ON r.group_id = m.group_id AND r.key = :key "
                "WHERE m.role = :key"
            ).bindparams(key=key)
        )

    op.drop_column("memberships", "role")


def downgrade() -> None:
    """Restores the role column from the standard roles, own roles and permissions are lost.

    A member who holds the editor role becomes an editor, everyone else a member.
    """
    op.add_column(
        "memberships",
        sa.Column("role", sa.String(length=16), nullable=False, server_default="member"),
    )
    op.execute(
        sa.text(
            "UPDATE memberships SET role = 'editor' WHERE id IN ("
            "SELECT mr.membership_id FROM membership_roles mr "
            "JOIN roles r ON r.id = mr.role_id WHERE r.key = 'editor')"
        )
    )
    op.alter_column("memberships", "role", server_default=None)
    op.create_check_constraint(
        op.f("ck_memberships_role"), "memberships", "role IN ('editor', 'member')"
    )
    op.drop_table("membership_roles")
    op.drop_table("role_permissions")
    op.drop_table("roles")
