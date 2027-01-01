# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0184 (an honour with several conditions, the honorary membership, #1441)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

# The fixture works for any migration, the database it creates is dropped after each test
from tests.test_migration_0176 import CLUB, A, migration_database  # noqa: F401
from tests.test_migration_0179 import HONOUR
from tests.test_migration_0183 import VALUE

BEFORE = "0183"
AFTER = "0184"


def test_conditions_come_and_go_and_other_honours_stay(
    migration_database: tuple[Config, Engine],  # noqa: F811
) -> None:
    """What was there keeps its rule, an honour with conditions has none after the way back."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        db.exec_driver_sql(CLUB.format(A))
        db.exec_driver_sql(HONOUR.format(A, "Nadel", "active_years", 10))
        db.exec_driver_sql(VALUE.format(A, "function", "Vorsitz"))

    command.upgrade(config, AFTER)

    with engine.begin() as db:
        # An instance of the version before names none of the new columns
        db.exec_driver_sql(HONOUR.format(A, "Orden", "none", "NULL"))
        switch = text("SELECT grants_honorary FROM register_honours")
        assert db.scalars(switch).all() == [False, False]
        db.exec_driver_sql(HONOUR.format(A, "Ehrenmitgliedschaft", "conditions", "NULL"))
        db.exec_driver_sql(
            "UPDATE register_honours SET own_club_only = true, grants_honorary = true "
            "WHERE basis = 'conditions'"
        )
        db.exec_driver_sql(
            "INSERT INTO register_honour_conditions (id, account_id, honour_id, member_years) "
            "SELECT gen_random_uuid(), account_id, id, 50 FROM register_honours "
            "WHERE basis = 'conditions'"
        )
        db.exec_driver_sql(
            "INSERT INTO register_honour_offices (account_id, honour_id, value_id) "
            "SELECT h.account_id, h.id, v.id FROM register_honours h, register_values v "
            "WHERE h.basis = 'conditions'"
        )
    for change, constraint in (
        ("register_honours SET years = 5 WHERE basis = 'conditions'", "ck_register_honours_rule"),
        (
            "register_honours SET max_years_after_end = 5 WHERE basis = 'conditions'",
            "ck_register_honours_max_years_after_end",
        ),
        ("register_honour_conditions SET member_years = 0", "ck_register_honour_conditions_years"),
    ):
        with pytest.raises(DBAPIError, match=constraint), engine.begin() as db:
            db.exec_driver_sql(f"UPDATE {change}")

    command.downgrade(config, BEFORE)

    with engine.begin() as db:
        rules = db.execute(text("SELECT name, basis, years FROM register_honours ORDER BY name"))
        assert [tuple(row) for row in rules] == [
            ("Ehrenmitgliedschaft", "none", None),
            ("Nadel", "active_years", 10),
            ("Orden", "none", None),
        ]
