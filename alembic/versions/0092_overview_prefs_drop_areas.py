# SPDX-License-Identifier: AGPL-3.0-or-later
"""Drop the area order from saved overview layouts and rename two tile keys

The areas of the start page follow the sidebar and cannot be moved any more, and the counted
"Für mich" tiles share the key of their menu entry (``my-equipment`` becomes ``inventory-mine``,
``my-tasks`` becomes ``organisation-mine``).

Refs #735

Revision ID: 0092
Revises: 0091
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0092"
down_revision: str | None = "0091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Old tile key and the key it is stored under from now on
RENAMED_TILE_KEYS = {"my-equipment": "inventory-mine", "my-tasks": "organisation-mine"}


def upgrade() -> None:
    """Removes ``areas`` from ``memberships.overview_prefs`` and renames the two tile keys.

    The keys are renamed inside the ``hidden`` list and the lists of ``tiles``. Both lists may end
    up with a duplicate when a layout already holds the new key; the reader drops duplicates.
    Rows without a layout stay ``NULL``.
    """
    connection = op.get_bind()
    connection.exec_driver_sql(
        "UPDATE memberships SET overview_prefs = overview_prefs - 'areas' "
        "WHERE overview_prefs ? 'areas'"
    )
    for old, new in RENAMED_TILE_KEYS.items():
        # Plain text replacement of the quoted key is safe: keys are lower-case slugs, and the
        # stored JSON holds nothing but keys
        connection.exec_driver_sql(
            "UPDATE memberships SET overview_prefs = "
            "replace(overview_prefs::text, %s, %s)::jsonb "
            "WHERE overview_prefs::text LIKE %s",
            (f'"{old}"', f'"{new}"', f'%"{old}"%'),
        )


def downgrade() -> None:
    """Does nothing: the dropped area orders and the old tile keys are not restored.

    An older release reads the renamed keys as unknown and skips them, so the layouts stay usable.
    """
