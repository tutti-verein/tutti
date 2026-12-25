# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0172 (waived fees of the member records, #1225)."""

# ruff: noqa: F811
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from tests.test_migration_0170 import (
    CHARGED,
    CLUB,
    MEMBER,
    A,
    migration_database,  # noqa: F401
)

BEFORE = "0171"
WAIVED = "0172"


def test_a_waived_fee_is_open_again_after_the_way_back(
    migration_database: tuple[Config, Engine],
) -> None:
    """What is charged stays as it is; the way back opens a waived charge, no run collects it."""
    config, engine = migration_database
    command.upgrade(config, BEFORE)
    with engine.begin() as db:
        for statement in (CLUB.format(A, "a", "skr42", "false"), MEMBER, CHARGED):
            db.exec_driver_sql(statement)

    command.upgrade(config, WAIVED)

    state = text("SELECT status, waived_on, waive_reason FROM register_fee_charges")
    with engine.begin() as db:
        assert tuple(db.execute(state).one()) == ("open", None, "")
    for wrong in ("status = 'waived'", "waive_reason = 'Notlage'", "waived_on = '2027-03-01'"):
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.exec_driver_sql(f"UPDATE register_fee_charges SET {wrong}")
    with engine.begin() as db:
        db.exec_driver_sql(
            "UPDATE register_fee_charges SET status = 'waived', to_collect = false,"
            " waived_on = '2027-03-01', waive_reason = 'Notlage'"
        )

    command.downgrade(config, BEFORE)

    columns = {each["name"] for each in inspect(engine).get_columns("register_fee_charges")}
    assert not {"waived_on", "waive_reason"} & columns
    with engine.begin() as db:
        back = db.execute(text("SELECT status, to_collect FROM register_fee_charges")).one()
        assert tuple(back) == ("open", False)
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.exec_driver_sql("UPDATE register_fee_charges SET status = 'waived'")
    command.upgrade(config, WAIVED)
