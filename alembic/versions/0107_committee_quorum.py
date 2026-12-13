# SPDX-License-Identifier: AGPL-3.0-or-later
"""Add the rules of procedure (quorum, majority, casting vote) to templates, meetings and decisions

Refs #754

Eight columns of rules at ``committee_templates`` and ``committee_meetings`` (a meeting copies
them from its template when it is made): ``quorum_mode`` (``share`` or ``any``),
``quorum_numerator`` and ``quorum_denominator`` (default 1/2), ``online_counts`` (default true),
``default_majority`` (``simple``, ``two_thirds``, ``three_quarters``), ``casting_vote``,
``chair_from_offices`` and ``signature_lines`` (roles of the lines to sign, default chair and
minutes). One CHECK ``quorum_fraction`` on each table keeps the fraction between 1/100 and 1.

Four columns at ``committee_decisions``: ``majority`` (default ``simple``), ``casting_vote_used``,
``casting_vote_for`` (CHECK ``casting_vote_result``: only with ``casting_vote_used``) and
``quorate_at_decision`` (empty when unknown).

Data: existing templates and meetings get the defaults (a half, online counts, simple majority, no
casting vote, no chair from the offices, two signature lines); existing decisions are ``simple``
and their quorum is unknown (``NULL``). Nothing is recalculated: nobody knows who was a member
when an old decision was taken.

Revision ID: 0107
Revises: 0106
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0107"
down_revision: str | None = "0106"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables that carry the rules
RULE_TABLES = ("committee_templates", "committee_meetings")


def _rule_columns() -> list[sa.Column]:
    """Builds the eight columns of the rules; new objects each call, a column belongs to a table.

    :return: The columns, all with a default so existing rows are filled.
    """
    return [
        sa.Column(
            "quorum_mode",
            sa.Enum("share", "any", name="quorummode", native_enum=False, length=16),
            server_default="share",
            nullable=False,
        ),
        sa.Column("quorum_numerator", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("quorum_denominator", sa.Integer(), server_default=sa.text("2"), nullable=False),
        sa.Column("online_counts", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "default_majority",
            sa.Enum(
                "simple",
                "two_thirds",
                "three_quarters",
                name="majority",
                native_enum=False,
                length=16,
            ),
            server_default="simple",
            nullable=False,
        ),
        sa.Column("casting_vote", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "chair_from_offices", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "signature_lines",
            postgresql.ARRAY(sa.String(length=32)),
            server_default=sa.text("'{chair,minutes}'"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    """Adds the rules to templates and meetings and the vote columns to decisions."""
    for table in RULE_TABLES:
        for column in _rule_columns():
            op.add_column(table, column)
        op.create_check_constraint(
            op.f(f"ck_{table}_quorum_fraction"),
            table,
            "quorum_numerator >= 1 AND quorum_denominator >= 1 "
            "AND quorum_numerator <= quorum_denominator AND quorum_denominator <= 100",
        )
    op.add_column(
        "committee_decisions",
        sa.Column(
            "majority",
            sa.Enum(
                "simple",
                "two_thirds",
                "three_quarters",
                name="majority",
                native_enum=False,
                length=16,
            ),
            server_default="simple",
            nullable=False,
        ),
    )
    op.add_column(
        "committee_decisions",
        sa.Column(
            "casting_vote_used", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "committee_decisions",
        sa.Column(
            "casting_vote_for",
            sa.Enum("accepted", "rejected", name="decisionresult", native_enum=False, length=16),
            nullable=True,
        ),
    )
    op.add_column(
        "committee_decisions", sa.Column("quorate_at_decision", sa.Boolean(), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_committee_decisions_casting_vote_result"),
        "committee_decisions",
        "casting_vote_used OR casting_vote_for IS NULL",
    )


def downgrade() -> None:
    """Drops the columns again; the rules and votes are lost."""
    op.drop_constraint(
        op.f("ck_committee_decisions_casting_vote_result"), "committee_decisions", type_="check"
    )
    for column in ("quorate_at_decision", "casting_vote_for", "casting_vote_used", "majority"):
        op.drop_column("committee_decisions", column)
    for table in RULE_TABLES:
        op.drop_constraint(op.f(f"ck_{table}_quorum_fraction"), table, type_="check")
        for column in (
            "signature_lines",
            "chair_from_offices",
            "casting_vote",
            "default_majority",
            "online_counts",
            "quorum_denominator",
            "quorum_numerator",
            "quorum_mode",
        ):
            op.drop_column(table, column)
