# SPDX-License-Identifier: AGPL-3.0-or-later
"""Register section of an instrument

Refs #904

``instruments.section`` groups the instruments into registers (``partitur``, ``holz``, ``blech``,
``schlagwerk``, ``sonstiges``) so long lineups can be shown in sections. Existing rows are filled:
the score is ``partitur``; every other instrument is assigned by name fragments
(``NAME_FRAGMENTS``, checked in the order woodwind, brass, percussion), so the base list (``0003``,
as merged by ``0046``) and similar names added by hand land in their register. A name that matches
no fragment is ``sonstiges``.

Revision ID: 0119
Revises: 0118
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0119"
down_revision: str | None = "0118"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SECTIONS = ("partitur", "holz", "blech", "schlagwerk", "sonstiges")

# Lower-case name fragments of the base instruments per section; the first section that matches
# wins, so "bassposaune" is brass although it contains "bass" and "bassklarinette" stays woodwind.
NAME_FRAGMENTS: dict[str, tuple[str, ...]] = {
    # "englischhorn" and "bassetthorn" are woodwinds although they end in "horn"; woodwind is
    # checked before brass, so the brass fragment "horn" does not catch them
    "holz": (
        "piccolo",
        "flöte",
        "oboe",
        "englischhorn",
        "fagott",
        "klarinette",
        "bassetthorn",
        "saxophon",
    ),
    "blech": (
        "kornett",
        "flügelhorn",
        "trompete",
        "horn",
        "bariton",
        "euphonium",
        "posaune",
        "tuba",
    ),
    "schlagwerk": ("schlagwerk", "schlagzeug", "pauken", "mallets"),
}


def section_for(name: str, is_score: bool) -> str:
    """Chooses the section of an existing instrument.

    :param name: Instrument name.
    :param is_score: Whether the instrument is the score.
    :return: One of ``SECTIONS``.
    """
    if is_score:
        return "partitur"
    lowered = name.lower()
    for section, fragments in NAME_FRAGMENTS.items():
        if any(fragment in lowered for fragment in fragments):
            return section
    return "sonstiges"


def upgrade() -> None:
    """Adds ``instruments.section`` and fills it for the existing rows."""
    op.add_column(
        "instruments",
        sa.Column("section", sa.String(length=16), nullable=False, server_default="sonstiges"),
    )
    op.create_check_constraint(
        op.f("ck_instruments_section"),
        "instruments",
        "section IN ('partitur', 'holz', 'blech', 'schlagwerk', 'sonstiges')",
    )
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT id, name, is_score FROM instruments")).all()
    for row in rows:
        section = section_for(row.name, row.is_score)
        if section != "sonstiges":
            connection.execute(
                sa.text("UPDATE instruments SET section = :section WHERE id = :id"),
                {"section": section, "id": row.id},
            )
    # The model supplies the value, the default only served the existing rows
    op.alter_column("instruments", "section", server_default=None)


def downgrade() -> None:
    """Drops ``instruments.section``."""
    op.drop_constraint(op.f("ck_instruments_section"), "instruments", type_="check")
    op.drop_column("instruments", "section")
