# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0058 (inventory area "sheet_music" becomes "office", #466) against a database of its own.

The test database is migrated to 0057 only, filled with items of the former area and the rows
that carry the area key (categories, counts, loan terms, usage figures), then upgraded to 0058
and downgraded again. It needs its own database because the shared one always sits at the
newest revision.
"""

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database

NOTE_TITLE_PUBLISHER = "Titel / Bezeichnung: Marschbuch\nKomponist / Verlag: Beispiel-Verlag"


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0058").render_as_string(hide_password=False)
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


def rows(db: Connection, sql: str, **params: Any) -> list[Any]:
    """Runs a query.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    :return: All rows.
    """
    return list(db.execute(text(sql), params).all())


def insert_item(
    db: Connection,
    group: uuid.UUID,
    number: str,
    area: str,
    note: str | None = None,
    details: str = "{}",
) -> uuid.UUID:
    """Inserts an inventory item with only the mandatory columns.

    :param db: Connection to the database at revision 0057.
    :param group: Owning group.
    :param number: Inventory number.
    :param area: Area key.
    :param note: Existing note or None.
    :param details: JSON text of the extra fields.
    :return: Id of the item.
    """
    item = uuid.uuid4()
    run(
        db,
        "INSERT INTO inventory_items (id, group_id, area, number, name, note, details, "
        "created_at, updated_at, change_seq) VALUES (:i, :g, :a, :n, :n, :note, "
        "CAST(:d AS jsonb), now(), now(), 1)",
        i=item, g=group, a=area, n=number, note=note, d=details,
    )  # fmt: skip
    return item


def fill_0057(db: Connection) -> dict[str, Any]:
    """Inserts two groups with items, categories, counts, terms, usage and sync entries.

    :param db: Connection to the database at revision 0057.
    :return: Ids the assertions need.
    """
    ids: dict[str, Any] = {key: uuid.uuid4() for key in ("account", "g1", "g2")}
    run(
        db,
        "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
        i=ids["account"],
    )
    for key, slug, seq in (("g1", "beispielstadt", 5), ("g2", "musterhausen", 7)):
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq, change_floor) VALUES (:i, :s, :s, "
            "'#000000', '#111111', 'x', now(), :a, :seq, 2)",
            i=ids[key], s=slug, a=ids["account"], seq=seq,
        )  # fmt: skip

    g1 = ids["g1"]
    ids["full"] = insert_item(
        db, g1, "1", "sheet_music", None,
        '{"kind": "Marschbuch", "title": "Marschbuch", "publisher": "Beispiel-Verlag"}',
    )  # fmt: skip
    ids["with_note"] = insert_item(db, g1, "2", "sheet_music", "Im Schrank", '{"title": "Band 1"}')
    ids["blank"] = insert_item(
        db, g1, "3", "sheet_music", None, '{"title": "", "publisher": "   ", "kind": "Mappe"}'
    )
    ids["empty_note"] = insert_item(db, g1, "4", "sheet_music", "", '{"title": "  "}')
    ids["other_area"] = insert_item(db, g1, "5", "technology", "Bleibt", '{"title": "Kabel"}')

    run(
        db,
        "INSERT INTO inventory_categories (id, group_id, area, name, number_prefix, position, created_at) "
        "VALUES (:i, :g, 'sheet_music', 'Notenmaterial', 'NO', 0, now())",
        i=uuid.uuid4(), g=g1,
    )  # fmt: skip
    run(
        db,
        "INSERT INTO inventory_counts (id, group_id, area, started_at, updated_at) "
        "VALUES (:i, :g, 'sheet_music', now(), now())",
        i=uuid.uuid4(), g=g1,
    )  # fmt: skip
    for scope in ("inventar.sheet_music", "inventar.technology"):
        run(
            db,
            "INSERT INTO loan_terms (id, group_id, scope, text, updated_at) VALUES (:i, :g, :s, 'Text', now())",
            i=uuid.uuid4(), g=g1, s=scope,
        )  # fmt: skip
    for metric in (
        "inventar.items_sheet_music",
        "inventar.value_sheet_music",
        "inventar.items_other",
    ):
        run(
            db,
            "INSERT INTO usage_daily (account_id, group_id, day, metric, value) VALUES (:a, :g, :d, :m, 3)",
            a=ids["account"], g=g1, d=date(2026, 12, 1), m=metric,
        )  # fmt: skip

    # Only group 1 has synced inventory objects
    run(
        db,
        "INSERT INTO inventory_sync_entries (id, group_id, kind, object_id, change_seq, deleted, changed_at) "
        "VALUES (:i, :g, 'item', :o, 1, false, now())",
        i=uuid.uuid4(), g=g1, o=ids["full"],
    )  # fmt: skip
    return ids


def migrate_filled(config: Config, engine: Engine) -> dict[str, Any]:
    """Migrates to 0057, fills the database and upgrades to 0058.

    :param config: Alembic config of the test database.
    :param engine: Engine of the test database.
    :return: Ids from ``fill_0057``.
    """
    command.upgrade(config, "0057")
    with engine.begin() as db:
        ids = fill_0057(db)
    command.upgrade(config, "0058")
    return ids


def test_upgrade_moves_items_to_office_and_title_and_publisher_into_the_note(
    migration_database: tuple[Config, Engine],
) -> None:
    """0058 sets the area to office, writes title and publisher into the note and keeps other details."""
    config, engine = migration_database
    ids = migrate_filled(config, engine)

    with engine.connect() as db:
        items = {
            row.id: row for row in rows(db, "SELECT id, area, note, details FROM inventory_items")
        }

    full = items[ids["full"]]
    assert full.area == "office"
    assert full.note == NOTE_TITLE_PUBLISHER
    assert full.details == {"kind": "Marschbuch"}
    # An existing note stays first, the title follows
    assert items[ids["with_note"]].note == "Im Schrank\nTitel / Bezeichnung: Band 1"
    assert items[ids["with_note"]].details == {}
    # Empty and blank values are skipped, the other detail key stays
    assert items[ids["blank"]].note is None
    assert items[ids["blank"]].details == {"kind": "Mappe"}
    # Nothing left over: an empty note becomes NULL
    assert items[ids["empty_note"]].note is None
    assert items[ids["empty_note"]].area == "office"
    # Items of other areas are not touched
    other = items[ids["other_area"]]
    assert (other.area, other.note, other.details) == ("technology", "Bleibt", {"title": "Kabel"})


def test_upgrade_renames_area_in_categories_counts_terms_and_usage(
    migration_database: tuple[Config, Engine],
) -> None:
    """0058 moves categories, counts, loan terms and usage metrics to the office keys."""
    config, engine = migration_database
    migrate_filled(config, engine)

    with engine.connect() as db:
        assert [r.area for r in rows(db, "SELECT area FROM inventory_categories")] == ["office"]
        assert [r.area for r in rows(db, "SELECT area FROM inventory_counts")] == ["office"]
        scopes = {r.scope for r in rows(db, "SELECT scope FROM loan_terms")}
        assert scopes == {"inventar.office", "inventar.technology"}
        metrics = {r.metric for r in rows(db, "SELECT metric FROM usage_daily")}
        assert metrics == {"inventar.items_office", "inventar.value_office", "inventar.items_other"}


def test_upgrade_raises_sync_floor_only_for_groups_with_synced_objects(
    migration_database: tuple[Config, Engine],
) -> None:
    """Groups with inventory sync entries get change_seq + 1 as both number and floor, others stay."""
    config, engine = migration_database
    migrate_filled(config, engine)

    with engine.connect() as db:
        groups = {
            r.slug: (r.change_seq, r.change_floor)
            for r in rows(db, "SELECT slug, change_seq, change_floor FROM groups")
        }
    assert groups == {"beispielstadt": (6, 6), "musterhausen": (7, 2)}


def test_downgrade_restores_area_and_keys(
    migration_database: tuple[Config, Engine],
) -> None:
    """Downgrading to 0057 brings area and keys back to sheet_music and raises the floor again."""
    config, engine = migration_database
    ids = migrate_filled(config, engine)

    command.downgrade(config, "0057")

    with engine.connect() as db:
        areas = {r.id: r.area for r in rows(db, "SELECT id, area FROM inventory_items")}
        assert areas[ids["full"]] == "sheet_music"
        assert areas[ids["other_area"]] == "technology"
        assert [r.area for r in rows(db, "SELECT area FROM inventory_categories")] == [
            "sheet_music"
        ]
        assert [r.area for r in rows(db, "SELECT area FROM inventory_counts")] == ["sheet_music"]
        scopes = {r.scope for r in rows(db, "SELECT scope FROM loan_terms")}
        assert scopes == {"inventar.sheet_music", "inventar.technology"}
        metrics = {r.metric for r in rows(db, "SELECT metric FROM usage_daily")}
        assert metrics == {
            "inventar.items_sheet_music",
            "inventar.value_sheet_music",
            "inventar.items_other",
        }
        # The text moved into the note stays there, it is not split into fields again
        note = rows(db, "SELECT note FROM inventory_items WHERE id = :i", i=ids["full"])[0].note
        assert note == NOTE_TITLE_PUBLISHER
        seqs = {
            r.slug: (r.change_seq, r.change_floor)
            for r in rows(db, "SELECT slug, change_seq, change_floor FROM groups")
        }
        assert seqs["beispielstadt"] == (7, 7)
        assert seqs["musterhausen"] == (7, 2)
