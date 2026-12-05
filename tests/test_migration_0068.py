# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0068 (units as a list per inventory category, #527) against a database of its own.

The database is migrated to 0067, filled with a category and items with free units, then
upgraded: the category lists the units of its items without "Stück", each once whatever the
case, the most common first; an item without category gets "Stück". The downgrade removes the
list and the switch "Andere Einheiten erlauben" again.
"""

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0068").render_as_string(hide_password=False)
    recreate_database(own)
    config = Config(REPOSITORY_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(REPOSITORY_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", own.replace("%", "%%"))
    engine = create_engine(own)
    yield config, engine
    engine.dispose()
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{make_url(own).database}" WITH (FORCE)'))
    maintenance.dispose()


def run(db: Connection, sql: str, **params: Any) -> None:
    """Executes one statement.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    """
    db.execute(text(sql), params)


def test_upgrade_lists_the_units_and_downgrade_removes_them(
    migration_database: tuple[Config, Engine],
) -> None:
    """Units become the list of their category; items without category get "Stück"."""
    config, engine = migration_database
    command.upgrade(config, "0067")
    category = uuid.uuid4()
    loose = uuid.uuid4()
    with engine.begin() as db:
        account, group = uuid.uuid4(), uuid.uuid4()
        run(
            db,
            "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
            i=account,
        )
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, 'beispielstadt', "
            "'Beispielstadt', '#000000', '#111111', 'x', now(), :a, 1, 1)",
            i=group, a=account,
        )  # fmt: skip
        run(
            db,
            "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, "
            "created_at, value_options, free_fields) VALUES (:i, :g, 'technology', 'Kabel', 'TE', 0, now(), "
            "CAST(:v AS jsonb), '[]'::jsonb)",
            i=category, g=group, v=json.dumps({"colour": ["Schwarz"]}),
        )  # fmt: skip
        units = ["Rolle", "Meter", "meter", "Meter", "Stück", "stück", "Rolle", "Meter", ""]
        for number, unit in enumerate([*units, "Paar"]):
            item = loose if unit == "Paar" else uuid.uuid4()
            run(
                db,
                "INSERT INTO inventory_items (id, group_id, area, number, name, category_id, details, unit, "
                "created_at, updated_at, change_seq) VALUES (:i, :g, 'technology', :n, :n, :c, "
                "'{}'::jsonb, :u, now(), now(), 1)",
                i=item, g=group, n=f"TE-{number}", c=None if unit == "Paar" else category, u=unit,
            )  # fmt: skip

    command.upgrade(config, "0068")
    with engine.connect() as db:
        options = db.execute(
            text("SELECT value_options FROM inventory_categories WHERE id = :i"), {"i": category}
        ).scalar_one()
        unit = db.execute(
            text("SELECT unit FROM inventory_items WHERE id = :i"), {"i": loose}
        ).scalar_one()
    assert options == {"colour": ["Schwarz"], "unit": ["Meter", "Rolle"]}
    assert unit == "Stück"

    with engine.begin() as db:
        run(db, 'UPDATE inventory_categories SET free_fields = \'["size", "unit"]\'::jsonb')
    command.downgrade(config, "0067")
    with engine.connect() as db:
        options, free = db.execute(
            text("SELECT value_options, free_fields FROM inventory_categories WHERE id = :i"),
            {"i": category},
        ).one()
    assert options == {"colour": ["Schwarz"]}
    assert free == ["size"]
