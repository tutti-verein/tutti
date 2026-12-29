# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0177 (groups with books of another legal entity, #1389)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import (  # noqa: F401
    CLUB,
    FRIENDS,
    A,
    B,
    migration_database,
)

BEFORE = "0176"
AFTER = "0177"

BAND, YOUTH = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
GROUP = """
INSERT INTO groups (id, account_id, slug, name, print_primary_color, print_accent_color, print_font,
    created_at)
VALUES ('{0}', '{1}', '{0}', 'Gruppe', '#000000', '#000000', 'serif', now())
"""
LEAD = (
    "INSERT INTO account_module_groups ({0}, module_key, group_id) "
    "VALUES ('{1}', 'buchhaltung', '{2}')"
)


def test_groups_stay_with_the_main_books_until_assigned(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """The leading group comes along, both versions write, and accounts do not mix."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        for club, group in ((A, BAND), (B, YOUTH)):
            db.exec_driver_sql(CLUB.format(club))
            db.exec_driver_sql(GROUP.format(group, club))
        db.exec_driver_sql(LEAD.format("account_id", A, BAND))

    command.upgrade(config, AFTER)

    leads = text("SELECT books_id::text, account_id::text FROM account_module_groups ORDER BY 1")
    with engine.begin() as db:
        assert db.execute(leads).tuples().all() == [(A, A)]
        assert db.scalar(text("SELECT count(accounting_books_id) FROM groups")) == 0
        # An instance of the version before names only the account
        db.exec_driver_sql(LEAD.format("account_id", B, YOUTH))
        assert db.execute(leads).tuples().all() == [(A, A), (B, B)]
        db.exec_driver_sql(
            "INSERT INTO accounting_books (id, account_id, name, created_at, updated_at) "
            f"VALUES ('{FRIENDS}', '{A}', 'Förderverein', now(), now())"
        )
    with pytest.raises(DBAPIError, match="fk_groups_accounting_books_id"), engine.begin() as db:
        db.exec_driver_sql(
            f"UPDATE groups SET accounting_books_id = '{FRIENDS}' WHERE id = '{YOUTH}'"
        )


def test_the_way_back_is_closed_by_assigned_groups(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """The version before would show the group the books of the club."""
    config, engine = migration_database
    command.upgrade(config, AFTER)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A))
        db.exec_driver_sql(GROUP.format(BAND, A))
        db.exec_driver_sql(
            "INSERT INTO accounting_books (id, account_id, name, created_at, updated_at) "
            f"VALUES ('{FRIENDS}', '{A}', 'Förderverein', now(), now())"
        )
        db.exec_driver_sql(f"UPDATE groups SET accounting_books_id = '{FRIENDS}'")

    with pytest.raises(RuntimeError, match="1 groups with books"):
        command.downgrade(config, BEFORE)

    with engine.begin() as db:
        # Deleting the books leaves the group with the main ones
        db.exec_driver_sql(f"DELETE FROM accounting_books WHERE id = '{FRIENDS}'")
        kept = "SELECT account_id::text, accounting_books_id FROM groups"
        assert db.execute(text(kept)).tuples().all() == [(A, None)]
        db.exec_driver_sql(LEAD.format("account_id", A, BAND))
    command.downgrade(config, BEFORE)
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM account_module_groups")) == 1
    command.upgrade(config, AFTER)
