# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bring erased and deleted people of the card index in line with the new rules

Refs #1067

Revision ID: 0159
Revises: 0158
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0159"
down_revision: str | None = "0158"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What an erasure empties or deletes (``reopened.py`` when this was written)
COLUMNS = (
    "salutation",
    "birth_name",
    "birth_place",
    "marital_status",
    "occupation",
    "street",
    "postal_code",
    "city",
    "district",
    "country",
    "remark",
    "memo",
)
ROWS = (
    "register_contacts",
    "register_bank_accounts",
    "register_person_fees",
    "register_consents",
    "register_field_values",
    "register_qualifications",
    "register_teachers",
    "register_access_links",
)


# History values a person keeps with the chronicle (``history.py`` when this was written)
CHRONICLE = [
    "honours",
    "statuses",
    "areas",
    "functions",
    "instruments",
    "instrument_rank",
    "counts_for_honours",
]


def upgrade() -> None:
    """Makes erased people with new data due again, clears the history of erased and deleted people.

    The login of a person who stays erased is unlinked, as an erasure does from now on.
    """
    filled = " OR ".join(f"p.{name} <> ''" for name in COLUMNS)
    rows = " OR ".join(f"EXISTS (SELECT 1 FROM {t} t WHERE t.person_id = p.id)" for t in ROWS)
    op.execute(
        sa.text(
            f"""
            UPDATE register_people p SET erased_on = NULL
            WHERE p.erased_on IS NOT NULL AND (
                {filled} OR p.birth_date IS NOT NULL OR p.wedding_date IS NOT NULL
                OR p.photo_key IS NOT NULL OR {rows}
                OR EXISTS (SELECT 1 FROM register_relations r
                           WHERE p.id IN (r.person_a_id, r.person_b_id))
                OR EXISTS (SELECT 1 FROM register_status_periods s
                           JOIN register_values v ON v.id = s.value_id
                           WHERE s.person_id = p.id
                             AND (s.valid_to IS NULL OR s.valid_to >= CURRENT_DATE)
                             AND (v.meaning IS NULL OR v.meaning NOT IN ('left', 'deceased')))
            )
            """
        )
    )
    op.execute(
        sa.text(
            "UPDATE register_people SET user_id = NULL "
            "WHERE erased_on IS NOT NULL AND user_id IS NOT NULL"
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE object_events e SET note = NULL, data = COALESCE((
                SELECT jsonb_object_agg(
                    d.key, CASE WHEN d.key = 'member_number'
                                  OR (p.id IS NOT NULL AND d.key = ANY(:chronicle))
                                THEN d.value ELSE '[null, null]'::jsonb END)
                FROM jsonb_each(e.data::jsonb) d
            ), '{}'::jsonb)
            FROM object_events o LEFT JOIN register_people p ON p.id = o.object_id
            WHERE o.id = e.id AND e.kind = 'mitglieder.person'
              AND (p.id IS NULL OR p.erased_on IS NOT NULL)
            """
        ).bindparams(sa.bindparam("chronicle", CHRONICLE, type_=sa.ARRAY(sa.Text)))
    )


def downgrade() -> None:
    """Does nothing: the values are gone for good, and the marks were wrong before."""
