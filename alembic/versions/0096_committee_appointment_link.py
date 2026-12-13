# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a committee appointment name a project of the organisation

Refs #596

Adds ``link_kind`` and ``link_id`` to ``committee_appointments``: kind and id of an object of
another module, so far ``organisation.project``, with no foreign key (the module "Ausschuss" does
not reach into the tables of another module, like ``planning_references``). A CHECK keeps the two
columns together. Existing appointments have no link, nothing has to move.

It also maps the free text of ``committee_birthdays.member_kind`` that older entries and imports
hold onto the keys ``active``, ``supporting`` and ``honorary`` (the words of ``_LEGACY_KINDS`` in
``modules/ausschuss/birthdays.py``); any other text becomes ``NULL``.

Revision ID: 0096
Revises: 0095
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0096"
down_revision: str | None = "0095"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Words of ``_LEGACY_KINDS`` by the key they stand for, as of this revision
_KIND_WORDS = {
    "active": ("aktiv", "active"),
    "supporting": ("passiv", "fördernd", "foerdernd", "supporting"),
    "honorary": ("ehrenmitglied", "honorary", "honorary member"),
}


def upgrade() -> None:
    """Adds the link columns and the CHECK, and maps ``member_kind`` onto its three keys."""
    op.add_column(
        "committee_appointments", sa.Column("link_kind", sa.String(length=64), nullable=True)
    )
    op.add_column("committee_appointments", sa.Column("link_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        op.f("ck_committee_appointments_link_kind_and_id_together"),
        "committee_appointments",
        "(link_kind IS NULL) = (link_id IS NULL)",
    )
    cases = " ".join(
        "WHEN lower(btrim(member_kind)) IN ("
        + ", ".join(f"'{word}'" for word in words)
        + f") THEN '{key}'"
        for key, words in _KIND_WORDS.items()
    )
    op.execute(
        "UPDATE committee_birthdays SET member_kind = "
        f"CASE {cases} ELSE NULL END WHERE member_kind IS NOT NULL"
    )


def downgrade() -> None:
    """Drops the CHECK and the columns; the links of appointments to projects are lost.

    The mapping of ``member_kind`` is not reversible: the old free text is gone.
    """
    op.drop_constraint(
        op.f("ck_committee_appointments_link_kind_and_id_together"),
        "committee_appointments",
        type_="check",
    )
    op.drop_column("committee_appointments", "link_id")
    op.drop_column("committee_appointments", "link_kind")
