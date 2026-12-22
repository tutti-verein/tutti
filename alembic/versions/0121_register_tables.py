# SPDX-License-Identifier: AGPL-3.0-or-later
"""Card index of the member administration (people, contacts, histories, instruments)

Refs #709

Creates the tables of the module "Mitgliederverwaltung": the value lists of an account, the people
with their master data, their contacts, the histories of status, area and function and the
instruments they play. All tables are new, no data is moved.

Revision ID: 0121
Revises: 0120
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0121"
down_revision: str | None = "0120"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _period_table(name: str, *, with_honours: bool = False) -> None:
    """Creates one of the history tables with its constraints and indexes.

    :param name: Table name (``register_<x>_periods``).
    :param with_honours: Adds the column ``counts_for_honours`` (status history only).
    """
    columns = [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("value_id", sa.Uuid(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
    ]
    if with_honours:
        columns.append(
            sa.Column(
                "counts_for_honours", sa.Boolean(), server_default=sa.text("true"), nullable=False
            )
        )
    op.create_table(
        name,
        *columns,
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f(f"ck_{name}_order")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f(f"fk_{name}_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["value_id"], ["register_values.id"], name=op.f(f"fk_{name}_value_id_register_values")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
    )
    op.create_index(op.f(f"ix_{name}_person_id"), name, ["person_id"])
    op.create_index(op.f(f"ix_{name}_value_id"), name, ["value_id"])


def upgrade() -> None:
    """Creates the seven ``register_*`` tables."""
    op.create_table(
        "register_values",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=True),
        sa.Column("role_id", sa.Uuid(), nullable=True),
        sa.Column("archived", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('status', 'area', 'function', 'qualification', 'relation')",
            name=op.f("ck_register_values_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_values_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_register_values_group_id_groups"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name=op.f("fk_register_values_role_id_roles"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_values")),
        sa.UniqueConstraint(
            "account_id", "kind", "name", name=op.f("uq_register_values_account_kind_name")
        ),
    )

    op.create_table(
        "register_people",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("member_number", sa.String(length=32), nullable=False),
        sa.Column("salutation", sa.String(length=64), server_default="", nullable=False),
        sa.Column("first_name", sa.String(length=120), server_default="", nullable=False),
        sa.Column("last_name", sa.String(length=120), server_default="", nullable=False),
        sa.Column("birth_name", sa.String(length=120), server_default="", nullable=False),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("birth_place", sa.String(length=120), server_default="", nullable=False),
        sa.Column("marital_status", sa.String(length=64), server_default="", nullable=False),
        sa.Column("wedding_date", sa.Date(), nullable=True),
        sa.Column("occupation", sa.String(length=120), server_default="", nullable=False),
        sa.Column("street", sa.String(length=200), server_default="", nullable=False),
        sa.Column("postal_code", sa.String(length=32), server_default="", nullable=False),
        sa.Column("city", sa.String(length=120), server_default="", nullable=False),
        sa.Column("district", sa.String(length=120), server_default="", nullable=False),
        sa.Column("country", sa.String(length=120), server_default="", nullable=False),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.Column("memo", sa.Text(), server_default="", nullable=False),
        sa.Column("gema_free", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("photo_key", sa.String(length=255), nullable=True),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_register_people_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_register_people_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_people")),
        sa.UniqueConstraint(
            "account_id", "member_number", name=op.f("uq_register_people_account_number")
        ),
        sa.UniqueConstraint("account_id", "user_id", name=op.f("uq_register_people_account_user")),
    )
    op.create_index(op.f("ix_register_people_account_id"), "register_people", ["account_id"])

    op.create_table(
        "register_contacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("scope", sa.String(length=16), server_default="private", nullable=False),
        sa.Column("value", sa.String(length=255), nullable=False),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.Column("sharing", sa.String(length=16), server_default="intern", nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('phone', 'mobile', 'fax', 'email')", name=op.f("ck_register_contacts_kind")
        ),
        sa.CheckConstraint(
            "scope IN ('private', 'business')", name=op.f("ck_register_contacts_scope")
        ),
        sa.CheckConstraint(
            "sharing IN ('intern', 'verein', 'verband')", name=op.f("ck_register_contacts_sharing")
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_contacts_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_contacts")),
    )
    op.create_index(op.f("ix_register_contacts_person_id"), "register_contacts", ["person_id"])

    _period_table("register_status_periods", with_honours=True)
    _period_table("register_area_periods")
    _period_table("register_function_periods")

    op.create_table(
        "register_instruments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("remark", sa.String(length=255), server_default="", nullable=False),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
            name=op.f("ck_register_instruments_order"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name=op.f("fk_register_instruments_instrument_id_instruments"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["register_people.id"],
            name=op.f("fk_register_instruments_person_id_register_people"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_instruments")),
    )
    op.create_index(
        op.f("ix_register_instruments_person_id"), "register_instruments", ["person_id"]
    )
    op.create_index(
        op.f("ix_register_instruments_instrument_id"), "register_instruments", ["instrument_id"]
    )


def downgrade() -> None:
    """Drops the ``register_*`` tables in reverse order; all card index data is lost."""
    op.drop_table("register_instruments")
    op.drop_table("register_function_periods")
    op.drop_table("register_area_periods")
    op.drop_table("register_status_periods")
    op.drop_table("register_contacts")
    op.drop_table("register_people")
    op.drop_table("register_values")
