# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add groups, memberships, invitations and the instrument list

Revision ID: 0003
Revises: 0002
"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_CHECK = "role IN ('admin', 'editor', 'member')"

# name, is_score, synonyms; ordered like a score, the list stays editable in the app
BASE_INSTRUMENTS: list[tuple[str, bool, list[str]]] = [
    ("Partitur/Direktion", True, ["Partitur", "Direktion", "Dirigent", "Conductor", "Full Score"]),
    ("Piccolo", False, ["Piccoloflöte", "Flauto Piccolo", "Ottavino"]),
    ("Flöte", False, ["Querflöte", "Flute", "Flauto"]),
    ("Oboe", False, ["Hautbois"]),
    ("Fagott", False, ["Bassoon", "Fagotto"]),
    ("Klarinette in Es", False, ["Es-Klarinette", "Eb Clarinet", "Clarinet in Eb"]),
    ("Klarinette in B", False, ["B-Klarinette", "Klarinette", "Clarinet", "Clarinet in Bb"]),
    ("Bassklarinette", False, ["Bass-Klarinette", "Bass Clarinet"]),
    ("Altsaxophon", False, ["Alt-Saxophon", "Altsax", "Alto Sax", "Alto Saxophone"]),
    ("Tenorsaxophon", False, ["Tenor-Saxophon", "Tenorsax", "Tenor Sax", "Tenor Saxophone"]),
    ("Baritonsaxophon", False, ["Bariton-Saxophon", "Baritonsax", "Baritone Sax"]),
    ("Soprankornett in Es", False, ["Soprano Cornet", "Eb Cornet", "Es-Kornett"]),
    ("Kornett in B", False, ["Kornett", "Cornet", "Cornet in Bb"]),
    ("Flügelhorn in B", False, ["Flügelhorn", "Flugelhorn", "Flicorno"]),
    ("Trompete in B", False, ["Trompete", "Trumpet", "Trumpet in Bb", "Tromba"]),
    ("Horn in F", False, ["Horn", "French Horn", "Waldhorn", "Corno"]),
    ("Horn in Es", False, ["Es-Horn", "Althorn", "Tenor Horn in Eb", "Alto Horn"]),
    ("Tenorhorn in B", False, ["Tenorhorn", "Tenor Horn in Bb"]),
    ("Bariton in B", False, ["Bariton", "Baritone", "Baritone in Bb"]),
    ("Euphonium", False, ["Eufonium"]),
    ("Posaune", False, ["Trombone", "Zugposaune", "Tenorposaune"]),
    ("Bassposaune", False, ["Bass Trombone"]),
    ("Tuba", False, ["Bass", "Tuba in B", "Tuba in Es", "Bb Bass", "Eb Bass"]),
    ("E-Bass", False, ["Bassgitarre", "Bass Guitar"]),
    ("Schlagwerk", False, ["Schlagzeug", "Percussion", "Drums", "Drum Set"]),
    ("Pauken", False, ["Timpani"]),
    ("Mallets", False, ["Glockenspiel", "Xylophon", "Vibraphon"]),
]


def upgrade() -> None:
    """Creates groups, memberships, invitations and instruments with the base list."""
    op.create_table(
        "groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("logo_path", sa.String(), nullable=True),
        sa.Column("print_primary_color", sa.String(), nullable=False),
        sa.Column("print_accent_color", sa.String(), nullable=False),
        sa.Column("print_font", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name=op.f("uq_groups_slug")),
    )
    op.create_table(
        "memberships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "group_id", sa.Uuid(), sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.UniqueConstraint("user_id", "group_id", name=op.f("uq_memberships_user_id")),
        sa.CheckConstraint(ROLE_CHECK, name=op.f("ck_memberships_role")),
    )
    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "group_id", sa.Uuid(), sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("use_count", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invitations_token_hash")),
        sa.CheckConstraint(ROLE_CHECK, name=op.f("ck_invitations_role")),
    )

    instruments = op.create_table(
        "instruments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_score", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("name", name=op.f("uq_instruments_name")),
    )
    instrument_synonyms = op.create_table(
        "instrument_synonyms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "instrument_id",
            sa.Uuid(),
            sa.ForeignKey("instruments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("synonym", sa.String(), nullable=False),
    )
    op.create_index(
        "uq_instrument_synonyms_lower_synonym",
        "instrument_synonyms",
        [sa.text("lower(synonym)")],
        unique=True,
    )
    op.create_table(
        "member_instruments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "membership_id",
            sa.Uuid(),
            sa.ForeignKey("memberships.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("instrument_id", sa.Uuid(), sa.ForeignKey("instruments.id"), nullable=False),
        sa.Column("part_number", sa.Integer(), nullable=True),
        sa.UniqueConstraint(
            "membership_id",
            "instrument_id",
            "part_number",
            name=op.f("uq_member_instruments_membership_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    for position, (name, is_score, synonyms) in enumerate(BASE_INSTRUMENTS, start=1):
        instrument_id = uuid.uuid4()
        op.bulk_insert(
            instruments,
            [
                {
                    "id": instrument_id,
                    "name": name,
                    "sort_order": position * 10,
                    "is_score": is_score,
                }
            ],
        )
        op.bulk_insert(
            instrument_synonyms,
            [
                {"id": uuid.uuid4(), "instrument_id": instrument_id, "synonym": synonym}
                for synonym in synonyms
            ],
        )


def downgrade() -> None:
    """Drops the tables of this revision in reverse dependency order."""
    op.drop_table("member_instruments")
    op.drop_table("instrument_synonyms")
    op.drop_table("instruments")
    op.drop_table("invitations")
    op.drop_table("memberships")
    op.drop_table("groups")
