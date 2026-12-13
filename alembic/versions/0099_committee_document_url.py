# SPDX-License-Identifier: AGPL-3.0-or-later
"""Let a committee document be a link

Refs #599

Adds ``url`` to ``committee_documents``: a link of a meeting or item has an address and no file
(``stored_name`` empty, sizes 0). Existing documents keep their files and have no address. A
CHECK keeps the two kinds apart: a file has a stored name and no address, a link an address and
neither file nor sizes.

Revision ID: 0099
Revises: 0098
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0099"
down_revision: str | None = "0098"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds the address of a link."""
    op.add_column("committee_documents", sa.Column("url", sa.String(length=2000), nullable=True))
    op.create_check_constraint(
        op.f("ck_committee_documents_file_xor_link"),
        "committee_documents",
        "(url IS NULL AND stored_name <> '') OR "
        "(url IS NOT NULL AND stored_name = '' AND size_bytes = 0 "
        "AND preview_stored_name IS NULL)",
    )


def downgrade() -> None:
    """Drops the address and the CHECK; links, which have no file, are removed with it."""
    op.drop_constraint(
        op.f("ck_committee_documents_file_xor_link"), "committee_documents", type_="check"
    )
    op.execute("DELETE FROM committee_documents WHERE url IS NOT NULL")
    op.drop_column("committee_documents", "url")
