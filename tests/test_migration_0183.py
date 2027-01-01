# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0183 (time in another club and the last honour of a club, #1440, #1442)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import CLUB, A, migration_database  # noqa: F401
from tests.test_migration_0179 import HONOUR

BEFORE = "0182"
AFTER = "0183"

VALUE = (
    "INSERT INTO register_values (id, account_id, kind, name, position, archived) "
    "VALUES (gen_random_uuid(), '{0}', '{1}', '{2}', 0, false)"
)


def test_every_switch_is_off_after_the_migration(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """What was there stays as it was, the version before writes on, and the way back works."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A))
        db.exec_driver_sql(HONOUR.format(A, "Nadel", "active_years", 10))
        db.exec_driver_sql(VALUE.format(A, "status", "Aktiv"))
        db.exec_driver_sql(f"INSERT INTO register_settings (account_id) VALUES ('{A}')")

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        # An instance of the version before names none of the new columns
        db.exec_driver_sql(HONOUR.format(A, "Orden", "none", "NULL"))
        db.exec_driver_sql(VALUE.format(A, "area", "Horn"))
        for column, table, rows in (
            ("own_club_only", "register_honours", 2),
            ("other_club", "register_values", 2),
            ("active_covers_supporting", "register_settings", 1),
            ("honorary_ends_club_honours", "register_settings", 1),
        ):
            assert db.scalars(text(f"SELECT {column} FROM {table}")).all() == [False] * rows
    for change, constraint in (
        ("register_honours SET own_club_only = true", "ck_register_honours_own_club_only"),
        ("register_values SET other_club = true", "ck_register_values_other_club_of_status"),
    ):
        with pytest.raises(DBAPIError, match=constraint), engine.begin() as db:
            db.exec_driver_sql(f"UPDATE {change}")

    command.downgrade(config, BEFORE)

    with engine.begin() as db:
        assert db.scalars(text("SELECT count(*) FROM register_honours")).one() == 2
