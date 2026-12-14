# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setlist types per group instead of the fixed occasions

Refs #853

The kind of a setlist is now ``event`` or ``repertoire``; what kind of event it is (concert,
rehearsal, parade, ...) is a ``setlist_types`` row of the group. Every group gets the three
former occasions as types, the German names, or the English ones for the demo group
``exampleton`` (a group has no language of its own). Existing setlists keep their meaning:
``concert``, ``rehearsal`` and ``parade`` become ``event`` with the matching type, repertoire
folders stay without a type.

Revision ID: 0117
Revises: 0116
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0117"
down_revision: str | None = "0116"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KIND_CHECK = "kind IN ('concert', 'rehearsal', 'parade', 'repertoire')"
NEW_KIND_CHECK = "kind IN ('event', 'repertoire')"
TYPE_CHECK = "(type_id IS NULL) = (kind = 'repertoire')"


def upgrade() -> None:
    """Creates the table, gives each group its three default types and maps the setlists."""
    op.create_table(
        "setlist_types",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_setlist_types_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_setlist_types")),
        sa.UniqueConstraint("group_id", "name", name=op.f("uq_setlist_types_group_id_name")),
    )
    # The model sets the time in Python, so the default only served the insert below
    op.alter_column("setlist_types", "created_at", server_default=None)
    op.create_index(op.f("ix_setlist_types_group_id"), "setlist_types", ["group_id"], unique=False)

    op.add_column("setlists", sa.Column("type_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_setlists_type_id_setlist_types"),
        "setlists",
        "setlist_types",
        ["type_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(op.f("ix_setlists_type_id"), "setlists", ["type_id"], unique=False)

    # Three types per group in the order concert, rehearsal, parade
    op.execute(
        """
        INSERT INTO setlist_types (id, group_id, name, position, created_at)
        SELECT gen_random_uuid(), g.id,
               CASE WHEN g.slug = 'exampleton' THEN names.english ELSE names.german END,
               names.position, now()
        FROM groups g
        CROSS JOIN (VALUES
            (0, 'Konzert', 'Concert'),
            (1, 'Probe', 'Rehearsal'),
            (2, 'Umzug', 'Parade')
        ) AS names (position, german, english)
        """
    )
    op.execute(
        """
        UPDATE setlists s SET type_id = t.id
        FROM setlist_types t
        WHERE t.group_id = s.group_id
          AND t.position = CASE s.kind
              WHEN 'concert' THEN 0 WHEN 'rehearsal' THEN 1 WHEN 'parade' THEN 2 END
        """
    )

    op.drop_constraint(op.f("ck_setlists_kind"), "setlists", type_="check")
    op.execute("UPDATE setlists SET kind = 'event' WHERE kind <> 'repertoire'")
    op.create_check_constraint(op.f("ck_setlists_kind"), "setlists", NEW_KIND_CHECK)
    op.create_check_constraint(op.f("ck_setlists_repertoire_has_no_type"), "setlists", TYPE_CHECK)


def downgrade() -> None:
    """Maps the types back by their position and drops the table.

    Not lossless: the first type of a group becomes ``concert``, the second ``rehearsal``, the
    third ``parade`` and every other one ``concert``. The names and custom types are lost.
    """
    op.drop_constraint(op.f("ck_setlists_repertoire_has_no_type"), "setlists", type_="check")
    op.drop_constraint(op.f("ck_setlists_kind"), "setlists", type_="check")
    op.execute(
        """
        UPDATE setlists s SET kind = CASE ranked.rank
            WHEN 2 THEN 'rehearsal' WHEN 3 THEN 'parade' ELSE 'concert' END
        FROM (
            SELECT id, row_number() OVER (PARTITION BY group_id ORDER BY position, name) AS rank
            FROM setlist_types
        ) ranked
        WHERE s.type_id = ranked.id
        """
    )
    op.execute("UPDATE setlists SET kind = 'concert' WHERE kind = 'event'")
    op.create_check_constraint(op.f("ck_setlists_kind"), "setlists", OLD_KIND_CHECK)

    op.drop_index(op.f("ix_setlists_type_id"), table_name="setlists")
    op.drop_constraint(op.f("fk_setlists_type_id_setlist_types"), "setlists", type_="foreignkey")
    op.drop_column("setlists", "type_id")
    op.drop_index(op.f("ix_setlist_types_group_id"), table_name="setlist_types")
    op.drop_table("setlist_types")
