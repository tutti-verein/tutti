# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0179 (honours for supporting years and the whole membership, #1404, #1410)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import CLUB, A, migration_database  # noqa: F401

BEFORE = "0178"
AFTER = "0179"

HONOUR = (
    "INSERT INTO register_honours (id, account_id, name, issuer, basis, years, position, archived, "
    "created_at) VALUES (gen_random_uuid(), '{0}', '{1}', 'verein', '{2}', {3}, 0, false, now())"
)

PERSON = (
    "INSERT INTO register_people (id, account_id, member_number, first_name, last_name, "
    "created_at, updated_at) "
    "VALUES (gen_random_uuid(), '{0}', '{1}', 'Anna', 'Muster', now(), now())"
)


def test_honours_keep_their_rule_and_the_way_back_drops_the_new_ones(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """The old rule stays as it was, the version before writes on, and new rules become none."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A))
        db.exec_driver_sql(HONOUR.format(A, "Nadel", "active_years", 10))
        db.exec_driver_sql(PERSON.format(A, 1))

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        # An instance of the version before names neither of the new columns
        db.exec_driver_sql(HONOUR.format(A, "Orden", "member_years", 25))
        db.exec_driver_sql(PERSON.format(A, 2))
        noted = "SELECT no_honours FROM register_people"
        assert db.scalars(text(noted)).all() == [False, False]
        rules = "SELECT basis, years, min_active_years, max_years_after_end FROM register_honours"
        assert db.execute(text(f"{rules} ORDER BY name")).tuples().all() == [
            ("active_years", 10, 0, None),
            ("member_years", 25, 0, None),
        ]
        db.exec_driver_sql(HONOUR.format(A, "Treue", "total_years", 40))
        db.exec_driver_sql("UPDATE register_honours SET min_active_years = 30 WHERE years = 40")
    with pytest.raises(DBAPIError, match="ck_register_honours_min_active"), engine.begin() as db:
        db.exec_driver_sql("UPDATE register_honours SET min_active_years = 5 WHERE years = 10")

    command.downgrade(config, BEFORE)

    with engine.begin() as db:
        assert db.execute(
            text("SELECT basis, years FROM register_honours ORDER BY name")
        ).tuples().all() == [("active_years", 10), ("member_years", 25), ("none", None)]
