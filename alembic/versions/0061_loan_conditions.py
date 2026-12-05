# SPDX-License-Identifier: AGPL-3.0-or-later
"""Conditions of loans only from the fixed list (#492)

The condition at issue (``loans.condition_out``) and at return (``loans.condition_in``) was free
text. From now on it is one of the conditions of the inventory, stored as
its key like ``inventory_items.condition``. Stored text that names a condition (key or German
label, case, surrounding spaces, inner spaces, underscores, hyphens and dots ignored, umlauts
also written out) becomes its key; text that names none is cleared, as decided in the issue.
The columns shrink to 16 characters and get a CHECK on the keys.

The rules are a copy of ``tutti.conditions`` as of this revision: a migration must not change
when the application does later.

Downgrade writes the German label back into the text columns; what was cleared stays empty.

Revision ID: 0061
Revises: 0060
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0061"
down_revision: str | None = "0060"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("condition_out", "condition_in")
# Keys and German labels of the conditions as of this revision
LABELS = {
    "new": "Neu",
    "very_good": "Sehr gut",
    "good": "Gut",
    "used": "Gebraucht",
    "needs_repair": "Reparaturbedürftig",
    "defective": "Defekt",
}
KEYS = ", ".join(f"'{key}'" for key in LABELS)
_IGNORED = re.compile(r"[\s_.\-]+")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _normalize(value: str) -> str:
    """Brings stored text into the form used for comparing.

    :param value: Text as stored.
    :return: Lower case, umlauts written out, without spaces, underscores, hyphens and dots.
    """
    return _IGNORED.sub("", value.strip().lower().translate(_UMLAUTS))


LOOKUP = {
    **{_normalize(key): key for key in LABELS},
    **{_normalize(label): key for key, label in LABELS.items()},
}


def map_condition(value: str) -> str | None:
    """Finds the key a stored text names.

    :param value: Free text of a loan.
    :return: The key, ``None`` when the text names no condition.
    """
    return LOOKUP.get(_normalize(value))


def upgrade() -> None:
    """Maps stored text to keys, clears the rest, shrinks the columns and adds the checks."""
    connection = op.get_bind()
    for column in COLUMNS:
        stored = connection.execute(
            sa.text(f"SELECT DISTINCT {column} FROM loans WHERE {column} IS NOT NULL")
        ).scalars()
        for value in list(stored):
            mapped = map_condition(value)
            if mapped == value:
                continue
            connection.execute(
                sa.text(f"UPDATE loans SET {column} = :new WHERE {column} = :old"),
                {"new": mapped, "old": value},
            )
        op.alter_column(
            "loans",
            column,
            type_=sa.String(length=16),
            existing_type=sa.String(),
            existing_nullable=True,
        )
        op.create_check_constraint(op.f(f"ck_loans_{column}"), "loans", f"{column} IN ({KEYS})")


def downgrade() -> None:
    """Drops the checks, widens the columns and writes the German labels back."""
    for column in COLUMNS:
        op.drop_constraint(op.f(f"ck_loans_{column}"), "loans", type_="check")
        op.alter_column(
            "loans",
            column,
            type_=sa.String(),
            existing_type=sa.String(length=16),
            existing_nullable=True,
        )
        for key, label in LABELS.items():
            op.execute(
                sa.text(f"UPDATE loans SET {column} = :label WHERE {column} = :key").bindparams(
                    label=label, key=key
                )
            )
