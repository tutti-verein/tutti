# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0059 (lists of values per inventory category, #485) against a database of its own.

The test database is migrated to 0058 only, filled with categories and items that carry sizes
and colours, then upgraded to 0059. It checks ``_learn_values``: a category without a list learns
the sizes and colours of its items, a category with a list keeps it, and a category with too many
values names the field in ``free_fields`` instead. It needs its own database because the shared
one always sits at the newest revision.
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

MAX_OPTIONS = 60


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0059").render_as_string(hide_password=False)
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


def insert_category(
    db: Connection, group: uuid.UUID, name: str, size_options: list[str] | None = None
) -> uuid.UUID:
    """Inserts an inventory category of the uniform area.

    Revision 0058 has no ``value_options`` yet, so an existing colour list cannot occur.

    :param db: Connection to the database at revision 0058.
    :param group: Owning group.
    :param name: Name of the category.
    :param size_options: Existing size list, ``None`` for the column default (empty).
    :return: Id of the category.
    """
    category = uuid.uuid4()
    run(
        db,
        "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, created_at, "
        "size_options) VALUES (:i, :g, 'uniform', :n, 'U', 0, now(), CAST(:o AS jsonb))",
        i=category, g=group, n=name, o=json.dumps(size_options or []),
    )  # fmt: skip
    return category


def insert_item(
    db: Connection, group: uuid.UUID, category: uuid.UUID, number: str, details: dict[str, str]
) -> None:
    """Inserts an inventory item with only the mandatory columns.

    :param db: Connection to the database at revision 0058.
    :param group: Owning group.
    :param category: Category of the item.
    :param number: Inventory number.
    :param details: Extra fields of the item.
    """
    run(
        db,
        "INSERT INTO inventory_items (id, group_id, area, number, name, category_id, details, "
        "created_at, updated_at, change_seq) VALUES (:i, :g, 'uniform', :n, :n, :c, "
        "CAST(:d AS jsonb), now(), now(), 1)",
        i=uuid.uuid4(), g=group, n=number, c=category, d=json.dumps(details),
    )  # fmt: skip


def migrate_with(
    config: Config,
    engine: Engine,
    categories: dict[str, tuple[list[str] | None, list[str]]],
    colours: dict[str, list[str]] | None = None,
) -> dict[str, tuple[Any, Any, Any]]:
    """Migrates to 0058, fills categories with items of the given values and upgrades to 0059.

    :param config: Alembic config of the test database.
    :param engine: Engine of the test database.
    :param categories: Per category name its existing size list (``None`` for none) and the
        sizes of its items (an empty string stands for an item without size).
    :param colours: Per category name the colours of its items, by position like the sizes; a
        category missing here has items without colour.
    :return: Stored ``size_options``, ``value_options`` and ``free_fields`` by category name.
    """
    colours = colours or {}
    command.upgrade(config, "0058")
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
        for name, (existing, sizes) in categories.items():
            used_colours = colours.get(name, [])
            category = insert_category(db, group, name, existing)
            for number in range(max(len(sizes), len(used_colours))):
                details = {}
                if number < len(sizes) and sizes[number] != "":
                    details["size"] = sizes[number]
                if number < len(used_colours):
                    details["colour"] = used_colours[number]
                insert_item(db, group, category, f"{name}-{number}", details)
    command.upgrade(config, "0059")
    with engine.connect() as db:
        result = db.execute(
            text("SELECT name, size_options, value_options, free_fields FROM inventory_categories")
        ).all()
    return {row.name: (row.size_options, row.value_options, row.free_fields) for row in result}


def test_upgrade_learns_sizes_once_per_case_in_natural_order(
    migration_database: tuple[Config, Engine],
) -> None:
    """A category without a list gets its sizes once whatever the case, 44 before 102, S before M."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {
            "Hosen": (None, ["102", "44", "50", "44", " 50 ", ""]),
            "Westen": (None, ["XL", "s", "S", "M", "xl"]),
        },
    )

    assert stored["Hosen"][0] == ["44", "50", "102"]
    assert stored["Hosen"][2] == []
    # The first spelling wins, "M" sorts before "s" and "XL" alphabetically
    assert stored["Westen"][0] == ["M", "s", "XL"]
    assert stored["Westen"][2] == []


def test_upgrade_keeps_a_list_that_is_already_filled(
    migration_database: tuple[Config, Engine],
) -> None:
    """A category with a size list is not changed, even if its items have other sizes."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {"Jacken": (["48", "50"], ["48", "58"]), "Mützen": (None, [])},
    )

    assert stored["Jacken"] == (["48", "50"], {}, [])
    # Without items there is nothing to learn
    assert stored["Mützen"] == ([], {}, [])


def test_upgrade_allows_free_fields_when_there_are_too_many_sizes(
    migration_database: tuple[Config, Engine],
) -> None:
    """More than MAX_OPTIONS distinct sizes leave the list empty and name size in free_fields, exactly MAX_OPTIONS fit."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {
            "Viele": (None, [str(n) for n in range(MAX_OPTIONS + 1)]),
            "Genau": (None, [str(n) for n in range(MAX_OPTIONS)]),
        },
    )

    assert stored["Viele"] == ([], {}, ["size"])
    assert stored["Genau"][2] == []
    assert len(stored["Genau"][0]) == MAX_OPTIONS
    assert stored["Genau"][0][:3] == ["0", "1", "2"]


def test_upgrade_learns_colours_of_a_category_without_a_colour_list(
    migration_database: tuple[Config, Engine],
) -> None:
    """The colours of the items become the colour list once whatever the case; sizes are learned too."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {"Jacken": (None, ["50", "52", "50"])},
        {"Jacken": ["Schwarz", "schwarz", "Dunkelblau"]},
    )

    sizes, values, free = stored["Jacken"]
    assert sizes == ["50", "52"]
    assert values == {"colour": ["Dunkelblau", "Schwarz"]}
    assert free == []


def test_upgrade_learns_colours_but_keeps_a_filled_size_list(
    migration_database: tuple[Config, Engine],
) -> None:
    """A category with a size list keeps it; its colours are learned on their own."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {"Jacken": (["48"], ["48", "58"])},
        {"Jacken": ["Bordeaux", "Grün"]},
    )

    assert stored["Jacken"] == (["48"], {"colour": ["Bordeaux", "Grün"]}, [])


def test_upgrade_frees_the_colour_when_there_are_too_many_colours(
    migration_database: tuple[Config, Engine],
) -> None:
    """More than MAX_OPTIONS colours leave the list empty and name only colour in free_fields."""
    config, engine = migration_database
    stored = migrate_with(
        config,
        engine,
        {"Viele": (None, ["50"])},
        {"Viele": [f"Farbe {n}" for n in range(MAX_OPTIONS + 1)]},
    )

    sizes, values, free = stored["Viele"]
    assert sizes == ["50"]
    assert values.get("colour", []) == []
    assert free == ["colour"]
