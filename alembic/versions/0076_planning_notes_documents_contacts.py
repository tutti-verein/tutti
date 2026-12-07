# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add notes, documents, contacts and the review of projects (#449)

Adds the review to ``planning_projects`` (text, when and by whom it was changed last) and creates
``planning_notes`` (notes at a project or work package), ``planning_attachments`` (documents and
photos at a project or task, files in the file store), ``planning_contacts`` (contacts of the
group) and ``planning_contact_links`` (a contact in a project with its role). Existing projects
keep everything and start without a review; the new tables start empty.

Revision ID: 0076
Revises: 0075
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0076"
down_revision: str | None = "0075"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column]:
    """Builds the columns every new table shares: creation, change and change number.

    :return: ``created_at``, ``updated_at`` and ``change_seq``.
    """
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    ]


def _fk(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    """Builds a foreign key named by the convention of the models.

    :param table: Table that holds the key.
    :param column: Column of the key.
    :param target: Referenced table, its column is ``id``.
    :param ondelete: ``CASCADE`` or ``SET NULL``.
    :return: The constraint.
    """
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def upgrade() -> None:
    """Adds the review columns and creates the four tables with keys and indexes."""
    op.add_column("planning_projects", sa.Column("review", sa.Text(), nullable=True))
    op.add_column(
        "planning_projects",
        sa.Column("review_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("planning_projects", sa.Column("review_updated_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_planning_projects_review_updated_by_id_users"),
        "planning_projects",
        "users",
        ["review_updated_by_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "planning_notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("package_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("noted_on", sa.Date(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("author_name", sa.String(length=200), nullable=True),
        *_timestamps(),
        _fk("planning_notes", "group_id", "groups", "CASCADE"),
        _fk("planning_notes", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_notes", "package_id", "planning_packages", "SET NULL"),
        _fk("planning_notes", "author_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_notes")),
    )
    op.create_index(
        "ix_planning_notes_project_id_noted_on", "planning_notes", ["project_id", "noted_on"]
    )
    op.create_index(
        "ix_planning_notes_group_id_change_seq", "planning_notes", ["group_id", "change_seq"]
    )
    op.create_index("ix_planning_notes_package_id", "planning_notes", ["package_id"])

    op.create_table(
        "planning_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "photo",
                "document",
                name="attachmentkind",
                native_enum=False,
                length=16,
                create_constraint=False,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("stored_name", sa.String(length=64), nullable=False),
        sa.Column("preview_stored_name", sa.String(length=64), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "preview_size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "size_bytes >= 0", name=op.f("ck_planning_attachments_size_not_negative")
        ),
        _fk("planning_attachments", "group_id", "groups", "CASCADE"),
        _fk("planning_attachments", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_attachments", "task_id", "planning_tasks", "SET NULL"),
        _fk("planning_attachments", "created_by_id", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_attachments")),
    )
    op.create_index(
        "ix_planning_attachments_project_id_created_at",
        "planning_attachments",
        ["project_id", "created_at"],
    )
    op.create_index(
        "ix_planning_attachments_group_id_change_seq",
        "planning_attachments",
        ["group_id", "change_seq"],
    )
    op.create_index("ix_planning_attachments_task_id", "planning_attachments", ["task_id"])

    op.create_table(
        "planning_contacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("company", sa.String(length=200), nullable=True),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        *_timestamps(),
        _fk("planning_contacts", "group_id", "groups", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_contacts")),
    )
    op.create_index("ix_planning_contacts_group_id_name", "planning_contacts", ["group_id", "name"])
    op.create_index(
        "ix_planning_contacts_group_id_change_seq", "planning_contacts", ["group_id", "change_seq"]
    )

    op.create_table(
        "planning_contact_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.String(length=200), nullable=True),
        *_timestamps(),
        _fk("planning_contact_links", "group_id", "groups", "CASCADE"),
        _fk("planning_contact_links", "project_id", "planning_projects", "CASCADE"),
        _fk("planning_contact_links", "contact_id", "planning_contacts", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_contact_links")),
    )
    op.create_index(
        "ix_planning_contact_links_project_id", "planning_contact_links", ["project_id"]
    )
    op.create_index(
        "ix_planning_contact_links_contact_id", "planning_contact_links", ["contact_id"]
    )
    op.create_index(
        "ix_planning_contact_links_group_id_change_seq",
        "planning_contact_links",
        ["group_id", "change_seq"],
    )


def downgrade() -> None:
    """Drops the four tables and the review; notes, documents (rows), contacts and reviews are lost.

    Files of documents stay in the file store below the group, the nightly comparison of the
    storage counter no longer counts them.
    """
    op.drop_table("planning_contact_links")
    op.drop_table("planning_contacts")
    op.drop_table("planning_attachments")
    op.drop_table("planning_notes")
    op.drop_constraint(
        op.f("fk_planning_projects_review_updated_by_id_users"),
        "planning_projects",
        type_="foreignkey",
    )
    op.drop_column("planning_projects", "review_updated_by_id")
    op.drop_column("planning_projects", "review_updated_at")
    op.drop_column("planning_projects", "review")
