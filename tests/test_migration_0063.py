# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0063 (list of cuts per uniform category, #493) against a database of its own.

The test database is migrated to 0062 only, filled with categories and items, then upgraded to
0063: every uniform category gets the default cuts, a list that is already there stays, cuts of
the items are added, other areas stay untouched. The downgrade removes the list and the switch
again. It needs its own database because the shared one always sits at the newest revision.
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
from tutti.modules.inventar.types import CUT_OPTIONS

DEFAULTS = ["Herren", "Damen", "Unisex", "Kinder"]


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0063").render_as_string(hide_password=False)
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


def fill(
    config: Config,
    engine: Engine,
    categories: dict[str, tuple[str, dict[str, Any], list[str]]],
) -> None:
    """Migrates to 0062 and inserts one group with the given categories and items.

    :param config: Alembic config of the test database.
    :param engine: Engine of the test database.
    :param categories: Per category name its area, stored ``value_options`` and the cuts of
        its items (one item per cut).
    """
    command.upgrade(config, "0062")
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
        for name, (area, value_options, cuts) in categories.items():
            category = uuid.uuid4()
            run(
                db,
                "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, "
                "created_at, value_options) VALUES (:i, :g, :a, :n, 'U', 0, now(), CAST(:v AS jsonb))",
                i=category, g=group, a=area, n=name, v=json.dumps(value_options),
            )  # fmt: skip
            for number, cut in enumerate(cuts):
                run(
                    db,
                    "INSERT INTO inventory_items (id, group_id, area, number, name, category_id, details, "
                    "created_at, updated_at, change_seq) VALUES (:i, :g, :a, :n, :n, :c, "
                    "CAST(:d AS jsonb), now(), now(), 1)",
                    i=uuid.uuid4(), g=group, a=area, n=f"{name}-{number}", c=category,
                    d=json.dumps({"cut": cut}),
                )  # fmt: skip


def stored(engine: Engine) -> dict[str, tuple[Any, Any]]:
    """Reads the lists of every category.

    :param engine: Engine of the test database.
    :return: ``value_options`` and ``free_fields`` by category name.
    """
    with engine.connect() as db:
        rows = db.execute(
            text("SELECT name, value_options, free_fields FROM inventory_categories")
        ).all()
    return {row.name: (row.value_options, row.free_fields) for row in rows}


def test_defaults_match_the_cuts_of_the_app() -> None:
    """The migration writes the same default cuts as ``types.CUT_OPTIONS``."""
    assert list(CUT_OPTIONS) == DEFAULTS


def test_upgrade_gives_every_uniform_category_the_default_cuts(
    migration_database: tuple[Config, Engine],
) -> None:
    """Uniform categories get the four cuts next to their colours, other areas stay as they are."""
    config, engine = migration_database
    fill(
        config,
        engine,
        {
            "Jacken": ("uniform", {"colour": ["Schwarz"]}, []),
            "Hüte": ("uniform", {}, []),
            "Licht": ("technology", {}, []),
        },
    )

    command.upgrade(config, "0063")

    lists = stored(engine)
    assert lists["Jacken"][0] == {"colour": ["Schwarz"], "cut": DEFAULTS}
    assert lists["Hüte"][0] == {"cut": DEFAULTS}
    assert lists["Licht"][0] == {}


def test_upgrade_adds_cuts_of_the_items_once_whatever_the_case(
    migration_database: tuple[Config, Engine],
) -> None:
    """Cuts the items carry that the defaults lack come after them, a default in another case does not."""
    config, engine = migration_database
    fill(
        config,
        engine,
        {"Jacken": ("uniform", {}, ["Tailliert", "herren", " tailliert ", "Gerade"])},
    )

    command.upgrade(config, "0063")

    assert stored(engine)["Jacken"][0] == {"cut": [*DEFAULTS, "Gerade", "Tailliert"]}


def test_upgrade_keeps_a_list_of_cuts_that_is_already_there(
    migration_database: tuple[Config, Engine],
) -> None:
    """A category with a list of cuts keeps it without defaults; cuts of its items are added."""
    config, engine = migration_database
    fill(config, engine, {"Jacken": ("uniform", {"cut": ["Lang"]}, ["Kurz", "lang"])})

    command.upgrade(config, "0063")

    assert stored(engine)["Jacken"][0] == {"cut": ["Lang", "Kurz"]}


def test_downgrade_removes_the_list_and_the_switch_of_cuts(
    migration_database: tuple[Config, Engine],
) -> None:
    """Back at 0062 no category names ``cut``; colours, other switches and the items stay."""
    config, engine = migration_database
    fill(config, engine, {"Jacken": ("uniform", {"colour": ["Schwarz"]}, ["Herren"])})
    command.upgrade(config, "0063")
    with engine.begin() as db:
        run(db, 'UPDATE inventory_categories SET free_fields = \'["size", "cut"]\'::jsonb')

    command.downgrade(config, "0062")

    assert stored(engine)["Jacken"] == ({"colour": ["Schwarz"]}, ["size"])
    with engine.connect() as db:
        details = db.execute(text("SELECT details FROM inventory_items")).scalar_one()
    assert details == {"cut": "Herren"}
