# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the onboarding state of a user (#534)

New members are led to their profile after the first login. Only users created by a login from
now on start with ``welcome`` (the login sets it), so every user that exists already counts as
``done`` and never sees the onboarding (decision of 05.12.2026 in #534).

Revision ID: 0071
Revises: 0070
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0071"
down_revision: str | None = "0070"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adds ``users.onboarding`` with a CHECK of its values; existing users get ``done``.

    The server default fills the existing rows and stays, so a user written without the column
    (seeds, older code paths) never lands in the onboarding.
    """
    op.add_column(
        "users",
        sa.Column(
            "onboarding",
            sa.Enum(
                "welcome",
                "open",
                "done",
                "skipped",
                name="onboardingstate",
                native_enum=False,
                length=16,
                create_constraint=True,
            ),
            server_default="done",
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drops the column; where each user stood with the onboarding is lost."""
    op.drop_column("users", "onboarding")
