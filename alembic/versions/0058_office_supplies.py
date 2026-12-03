# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turn the inventory area "sheet_music" into "office" (office supplies, #466)

The area "Noten & Zubehör" becomes "Büromaterial": the key changes from ``sheet_music`` to
``office`` and the extra fields ``title`` and ``publisher`` are dropped, only ``kind`` stays.
This is a pure data migration, the area is a plain string column. Existing items move along:
their title and publisher are appended to the note, so nothing is lost on upgrade. The notes
are plain ``text`` without a database limit; the application limit (``MAX_NOTE_LENGTH``) is
only checked on write, so a migrated note may exceed it in theory.

Revision ID: 0058
Revises: 0057
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0058"
down_revision: str | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables with a plain ``area`` column besides the items
AREA_TABLES = ("inventory_categories", "inventory_counts")


def _force_full_sync() -> None:
    """Lets every group with synced inventory objects sync in full on its next request.

    Offline apps cache the area key. The floor goes to a fresh change number, like
    ``force_full_sync`` in the inventory events does, so every cursor handed out before expires.
    """
    op.execute(
        """
        UPDATE groups
        SET change_seq = change_seq + 1, change_floor = change_seq + 1
        WHERE id IN (SELECT DISTINCT group_id FROM inventory_sync_entries)
        """
    )


def _rename_area(old: str, new: str) -> None:
    """Renames the area key in categories, counts, loan terms and usage figures.

    :param old: The key (without the ``inventar.`` prefix) that is replaced.
    :param new: The key that takes its place.
    """
    for table in AREA_TABLES:
        op.execute(f"UPDATE {table} SET area = '{new}' WHERE area = '{old}'")
    op.execute(f"UPDATE loan_terms SET scope = 'inventar.{new}' WHERE scope = 'inventar.{old}'")
    for metric in ("items", "value"):
        op.execute(
            f"UPDATE usage_daily SET metric = 'inventar.{metric}_{new}' "
            f"WHERE metric = 'inventar.{metric}_{old}'"
        )


def upgrade() -> None:
    """Moves items, categories, counts, loan terms and usage figures to the area ``office``.

    Title and publisher of the items go into the note as ``Titel / Bezeichnung: ...`` and
    ``Komponist / Verlag: ...`` (empty values are skipped, a note that stays empty is NULL),
    then both keys leave ``details``. Afterwards every group with synced objects gets a sync
    floor, so offline apps load the new area key.
    """
    op.execute(
        """
        UPDATE inventory_items
        SET note = nullif(
                concat_ws(
                    E'\\n',
                    nullif(note, ''),
                    CASE WHEN nullif(btrim(details->>'title'), '') IS NOT NULL
                        THEN 'Titel / Bezeichnung: ' || btrim(details->>'title') END,
                    CASE WHEN nullif(btrim(details->>'publisher'), '') IS NOT NULL
                        THEN 'Komponist / Verlag: ' || btrim(details->>'publisher') END
                ),
                ''
            ),
            details = details - 'title' - 'publisher',
            area = 'office'
        WHERE area = 'sheet_music'
        """
    )
    _rename_area("sheet_music", "office")
    _force_full_sync()


def downgrade() -> None:
    """Moves everything back to the area ``sheet_music``.

    Title and publisher that upgrade moved into the notes are not restored: they stay in the
    note as text and the fields ``title`` and ``publisher`` are empty again. Groups with
    synced objects get a sync floor, like on upgrade.
    """
    op.execute("UPDATE inventory_items SET area = 'sheet_music' WHERE area = 'office'")
    _rename_area("office", "sheet_music")
    _force_full_sync()
