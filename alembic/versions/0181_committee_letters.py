# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep letters of the committee

Letters in the print design of the group with their recipients, the templates they start from and
the address book of other clubs. The settings of the committee get the line of the sender and the
footer, both empty at first.

Refs #1433

Revision ID: 0181
Revises: 0180
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0181"
down_revision: str | None = "0180"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the tables and the two settings."""
    op.create_table(
        "committee_addresses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("contact_person", sa.String(length=200), nullable=True),
        sa.Column("address", sa.String(length=500), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("salutation", sa.String(length=200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_addresses_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_addresses")),
    )
    op.create_index(
        "ix_committee_addresses_group_id_name",
        "committee_addresses",
        ["group_id", "name"],
        unique=False,
    )
    op.create_table(
        "committee_letter_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=True),
        sa.Column("salutation", sa.String(length=200), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("closing", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_letter_templates_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_letter_templates")),
    )
    op.create_index(
        "ix_committee_letter_templates_group_id_name",
        "committee_letter_templates",
        ["group_id", "name"],
        unique=False,
    )
    op.create_table(
        "committee_letters",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("salutation", sa.String(length=200), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("place", sa.String(length=200), nullable=True),
        sa.Column("written_on", sa.Date(), nullable=False),
        sa.Column("closing", sa.String(length=200), nullable=True),
        sa.Column("signer", sa.String(length=200), nullable=True),
        sa.Column("signer_role", sa.String(length=200), nullable=True),
        sa.Column("link_kind", sa.String(length=64), nullable=True),
        sa.Column("link_id", sa.Uuid(), nullable=True),
        sa.Column("sent_on", sa.Date(), nullable=True),
        sa.Column("stored_name", sa.String(length=64), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(link_kind IS NULL) = (link_id IS NULL)",
            name=op.f("ck_committee_letters_link_kind_and_id_together"),
        ),
        sa.CheckConstraint(
            "(sent_on IS NULL) = (stored_name IS NULL) AND (sent_on IS NULL) = (sha256 IS NULL)",
            name=op.f("ck_committee_letters_sent_with_file"),
        ),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_committee_letters_size_not_negative")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_committee_letters_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_letters_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_letters")),
    )
    op.create_index(
        "ix_committee_letters_group_id_written_on",
        "committee_letters",
        ["group_id", "written_on"],
        unique=False,
    )
    op.create_index("ix_committee_letters_link_id", "committee_letters", ["link_id"], unique=False)
    op.create_table(
        "committee_letter_recipients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("letter_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("address_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("contact_person", sa.String(length=200), nullable=True),
        sa.Column("address", sa.String(length=500), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("salutation", sa.String(length=200), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 1",
            name=op.f("ck_committee_letter_recipients_page_count_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["address_id"],
            ["committee_addresses.id"],
            name=op.f("fk_committee_letter_recipients_address_id_committee_addresses"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["groups.id"],
            name=op.f("fk_committee_letter_recipients_group_id_groups"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["letter_id"],
            ["committee_letters.id"],
            name=op.f("fk_committee_letter_recipients_letter_id_committee_letters"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_committee_letter_recipients")),
    )
    op.create_index(
        "ix_committee_letter_recipients_address_id",
        "committee_letter_recipients",
        ["address_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_letter_recipients_group_id",
        "committee_letter_recipients",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        "ix_committee_letter_recipients_letter_id_position",
        "committee_letter_recipients",
        ["letter_id", "position"],
        unique=False,
    )
    op.add_column(
        "committee_settings",
        sa.Column("letter_sender", sa.String(length=200), server_default="", nullable=False),
    )
    op.add_column(
        "committee_settings",
        sa.Column("letter_footer", sa.String(length=1000), server_default="", nullable=False),
    )


def downgrade() -> None:
    """Drops them."""
    op.drop_column("committee_settings", "letter_footer")
    op.drop_column("committee_settings", "letter_sender")
    op.drop_index(
        "ix_committee_letter_recipients_letter_id_position",
        table_name="committee_letter_recipients",
    )
    op.drop_index(
        "ix_committee_letter_recipients_group_id", table_name="committee_letter_recipients"
    )
    op.drop_index(
        "ix_committee_letter_recipients_address_id", table_name="committee_letter_recipients"
    )
    op.drop_table("committee_letter_recipients")
    op.drop_index("ix_committee_letters_link_id", table_name="committee_letters")
    op.drop_index("ix_committee_letters_group_id_written_on", table_name="committee_letters")
    op.drop_table("committee_letters")
    op.drop_index(
        "ix_committee_letter_templates_group_id_name", table_name="committee_letter_templates"
    )
    op.drop_table("committee_letter_templates")
    op.drop_index("ix_committee_addresses_group_id_name", table_name="committee_addresses")
    op.drop_table("committee_addresses")
