# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: E501 (long SQL strings keep the inserts readable)
"""Migration 0046 (tuning per part, #282) against a database of its own.

The test database is migrated to 0045 only, filled with the seeded tuned instruments ("Klarinette
in B", "Horn in Es", ...) and rows that use them, then upgraded to 0046 and downgraded again. It
needs its own database because the shared one always sits at the newest revision.
"""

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
    own = url.set(database=f"{url.database}_m0046").render_as_string(hide_password=False)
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


def instrument(db: Connection, name: str) -> uuid.UUID:
    """Looks up an instrument by exact name.

    :param db: Connection.
    :param name: Instrument name.
    :return: Its id.
    """
    return db.execute(text("SELECT id FROM instruments WHERE name = :n"), {"n": name}).scalar_one()


def run(db: Connection, sql: str, **params: Any) -> None:
    """Executes one statement.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    """
    db.execute(text(sql), params)


def fill_0045(db: Connection) -> dict[str, Any]:
    """Inserts groups, score sets, lineups, members, items and synonyms on schema 0045.

    :param db: Connection to the database at revision 0045.
    :return: Ids the assertions need.
    """
    ids: dict[str, Any] = {key: uuid.uuid4() for key in (
        "account", "g1", "g2", "u1", "u2", "m1", "m2", "piece", "set_a", "set_b", "job",
        "item_horn", "item_tpt",
    )}  # fmt: skip
    # An existing plain instrument that is the target of "Flügelhorn in B"
    ids["fluegel_plain"] = uuid.uuid4()
    ids["tpt_bb"] = uuid.uuid4()
    run(
        db,
        "INSERT INTO accounts (id, name, state, created_at) VALUES (:i, 'Test', 'active', now())",
        i=ids["account"],
    )
    for key, slug, seq in (("g1", "beispielstadt", 5), ("g2", "musterhausen", 7)):
        run(
            db,
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq) VALUES (:i, :s, :s, '#000000', "
            "'#111111', 'x', now(), :a, :seq)",
            i=ids[key], s=slug, a=ids["account"], seq=seq,
        )  # fmt: skip
    for key, sub in (("u1", "sub-1"), ("u2", "sub-2")):
        run(
            db,
            "INSERT INTO users (id, oidc_subject, display_name, is_admin, created_at, "
            "last_login_at) VALUES (:i, :s, :s, false, now(), now())",
            i=ids[key], s=sub,
        )  # fmt: skip
    for key, user in (("m1", "u1"), ("m2", "u2")):
        run(
            db,
            "INSERT INTO memberships (id, user_id, group_id) VALUES (:i, :u, :g)",
            i=ids[key], u=ids[user], g=ids["g1"],
        )  # fmt: skip
    run(
        db,
        "INSERT INTO pieces (id, title, tags) VALUES (:i, 'Marsch', '{}')",
        i=ids["piece"],
    )
    for key, group in (("set_a", "g1"), ("set_b", "g2")):
        run(
            db,
            "INSERT INTO score_sets (id, group_id, piece_id, status, created_at, change_seq) "
            "VALUES (:i, :g, :p, 'incomplete', now(), 3)",
            i=ids[key], g=ids[group], p=ids["piece"],
        )  # fmt: skip

    run(
        db,
        "INSERT INTO instruments (id, name, sort_order, is_score) VALUES (:i, 'Flügelhorn', 999, false)",
        i=ids["fluegel_plain"],
    )
    run(
        db,
        "INSERT INTO instruments (id, name, sort_order, is_score) VALUES (:i, 'Trompete in Bb', 151, false)",
        i=ids["tpt_bb"],
    )

    # Files: (set, instrument name, part_number)
    files = [
        ("set_a", "Klarinette in B", 2),
        ("set_a", "Klarinette in Es", 1),
        ("set_a", "Trompete in B", 1),
        ("set_a", "Trompete in Bb", None),
        ("set_a", "Horn in F", 3),
        ("set_a", "Horn in Es", 1),
        ("set_b", "Bassklarinette", 1),
    ]
    for number, (key, name, part) in enumerate(files):
        run(
            db,
            "INSERT INTO score_files (id, score_set_id, role, instrument_id, part_number, "
            "stored_name, sha256, size_bytes, page_count, created_at) VALUES (:i, :s, 'part', "
            ":ins, :p, :n, :h, 1, 1, now())",
            i=uuid.uuid4(), s=ids[key], ins=instrument(db, name), p=part, n=f"f{number}", h=f"{number:064d}",
        )  # fmt: skip

    # Lineup of set A: "Trompete in B" (2) and "Trompete in Bb" (3) fall together
    lineup = [("Klarinette in B", 3), ("Klarinette in Es", 1), ("Trompete in B", 2),
              ("Trompete in Bb", 3), ("Horn in F", 1)]  # fmt: skip
    for name, count in lineup:
        run(
            db,
            "INSERT INTO score_set_lineup (id, score_set_id, instrument_id, part_count) "
            "VALUES (:i, :s, :ins, :c)",
            i=uuid.uuid4(), s=ids["set_a"], ins=instrument(db, name), c=count,
        )  # fmt: skip

    # Members: m1 plays "Trompete in B" 1 and "Trompete in Bb" 1 (the same after the merge)
    for member, name, part in (
        ("m1", "Trompete in B", 1),
        ("m1", "Trompete in Bb", 1),
        ("m1", "Klarinette in B", None),
        ("m2", "Horn in Es", None),
    ):
        run(
            db,
            "INSERT INTO member_instruments (id, membership_id, instrument_id, part_number) "
            "VALUES (:i, :m, :ins, :p)",
            i=uuid.uuid4(), m=ids[member], ins=instrument(db, name), p=part,
        )  # fmt: skip

    run(
        db,
        "INSERT INTO import_jobs (id, group_id, filename, stored_name, sha256, size_bytes, "
        "page_count, status, progress, attempts, created_at) VALUES (:i, :g, 'a.pdf', 'a', :h, "
        "1, 1, 'done', 100, 1, now())",
        i=ids["job"], g=ids["g1"], h="a" * 64,
    )  # fmt: skip
    run(
        db,
        "INSERT INTO import_parts (id, job_id, position, instrument_id, part_number, pages, "
        "confidence, uncertain, vision_suggested) VALUES (:i, :j, 1, :ins, 4, '{1}', 1.0, false, false)",
        i=uuid.uuid4(), j=ids["job"], ins=instrument(db, "Klarinette in Es"),
    )  # fmt: skip

    # Inventory: one item without tuning, one that already has one
    for key, number, name, details in (
        ("item_horn", "1", "Althorn Nr. 1", "{}"),
        ("item_tpt", "2", "Trompete Nr. 2", '{"tuning": "C"}'),
    ):
        run(
            db,
            "INSERT INTO inventory_items (id, group_id, area, number, name, details, instrument_id, "
            "created_at, updated_at, change_seq) VALUES (:i, :g, 'instrument', :n, :name, "
            "CAST(:d AS jsonb), :ins, now(), now(), 2)",
            i=ids[key], g=ids["g1"], n=number, name=name, d=details,
            ins=instrument(db, "Horn in Es" if key == "item_horn" else "Trompete in B"),
        )  # fmt: skip

    # Synonyms: one that names a tuning in its text, one that must not get one, one scoped to the account
    for name, synonym, account in (
        ("Bassklarinette", "Es-Testhorn", None),
        ("Bassklarinette", "E-Gitarre", None),
        ("Bassklarinette", "Klarinette", ids["account"]),
    ):
        run(
            db,
            "INSERT INTO instrument_synonyms (id, instrument_id, account_id, synonym) VALUES (:i, :ins, :a, :s)",
            i=uuid.uuid4(), ins=instrument(db, name), a=account, s=synonym,
        )  # fmt: skip
    return ids


def rows(db: Connection, sql: str, **params: Any) -> list[Any]:
    """Runs a query.

    :param db: Connection.
    :param sql: SQL with ``:name`` parameters.
    :param params: Values of the parameters.
    :return: All rows.
    """
    return list(db.execute(text(sql), params).all())


def test_upgrade_merges_tuned_instruments_and_downgrade_returns(
    migration_database: tuple[Config, Engine],
) -> None:
    """0046 moves tunings from instrument names to the parts and 0045 can be restored."""
    config, engine = migration_database
    command.upgrade(config, "0045")
    with engine.begin() as db:
        ids = fill_0045(db)

    command.upgrade(config, "0046")

    with engine.connect() as db:
        names = {row.name: row for row in rows(db, "SELECT id, name, sort_order FROM instruments")}
        assert not [name for name in names if " in " in name]
        for name in ("Klarinette", "Horn", "Althorn", "Trompete", "Flügelhorn", "Bassklarinette"):
            assert name in names
        # Renamed first source keeps its id and the smallest sort_order of the group
        assert names["Klarinette"].sort_order == 60
        # An existing plain instrument is the target, with the smaller sort_order of the sources
        assert names["Flügelhorn"].id == ids["fluegel_plain"]
        assert names["Flügelhorn"].sort_order == 140
        assert names["Trompete"].sort_order == 150

        klarinette, trompete = names["Klarinette"].id, names["Trompete"].id
        horn, althorn = names["Horn"].id, names["Althorn"].id

        files = {
            (row.instrument_id, row.tuning, row.part)
            for row in rows(db, "SELECT instrument_id, tuning, part FROM score_files")
        }
        assert files >= {
            (klarinette, "B", "2"),
            (klarinette, "Es", "1"),
            (trompete, "B", "1"),
            (trompete, "B", None),
            (horn, "F", "3"),
            (althorn, "Es", "1"),
        }

        lineup = {
            (row.instrument_id, row.tuning): row.parts
            for row in rows(
                db,
                "SELECT instrument_id, tuning, parts FROM score_set_lineup WHERE score_set_id = :s",
                s=ids["set_a"],
            )
        }
        assert lineup == {
            (klarinette, "B"): ["1", "2", "3"],
            (klarinette, "Es"): [],
            (trompete, "B"): ["1", "2", "3"],
            (horn, "F"): [],
        }

        members = rows(
            db,
            "SELECT membership_id, instrument_id, tuning, part FROM member_instruments "
            "ORDER BY membership_id, instrument_id",
        )
        assert sorted((str(row.instrument_id), row.tuning, row.part) for row in members) == sorted(
            [
                (str(trompete), "B", "1"),
                (str(klarinette), "B", None),
                (str(althorn), "Es", None),
            ]
        )

        part = rows(db, "SELECT instrument_id, tuning, part FROM import_parts")[0]
        assert (part.instrument_id, part.tuning, part.part) == (klarinette, "Es", "4")

        details = {
            row.id: (row.instrument_id, row.details)
            for row in rows(db, "SELECT id, instrument_id, details FROM inventory_items")
        }
        assert details[ids["item_horn"]] == (althorn, {"tuning": "Es"})
        assert details[ids["item_tpt"]] == (trompete, {"tuning": "C"})

        synonyms = {
            row.synonym: (row.instrument_id, row.tuning, row.account_id)
            for row in rows(
                db, "SELECT synonym, instrument_id, tuning, account_id FROM instrument_synonyms"
            )
        }
        # The old names stay recognisable and imply the tuning
        assert synonyms["Klarinette in B"] == (klarinette, "B", None)
        assert synonyms["Klarinette in Es"] == (klarinette, "Es", None)
        assert synonyms["Horn in F"] == (horn, "F", None)
        assert synonyms["Horn in Es"] == (althorn, "Es", None)
        # Synonyms of the sources moved along and took the tuning
        assert synonyms["Clarinet in Bb"] == (klarinette, "B", None)
        assert synonyms["Eb Clarinet"] == (klarinette, "Es", None)
        assert synonyms["Es-Horn"] == (althorn, "Es", None)
        # A synonym spelled like the target name is gone, in every account
        lowered = {key.lower() for key in synonyms}
        assert not {"klarinette", "horn", "althorn", "trompete"} & lowered
        # A tuning in the synonym's own text counts, "E-Gitarre" is no tuning
        assert synonyms["Es-Testhorn"][1] == "Es"
        assert synonyms["E-Gitarre"][1] is None

        # Only changed groups and rows get a new change number
        seqs = {row.slug: row.change_seq for row in rows(db, "SELECT slug, change_seq FROM groups")}
        assert seqs == {"beispielstadt": 6, "musterhausen": 7}
        sets = {row.id: row.change_seq for row in rows(db, "SELECT id, change_seq FROM score_sets")}
        assert sets == {ids["set_a"]: 6, ids["set_b"]: 3}
        item_seqs = {row.change_seq for row in rows(db, "SELECT change_seq FROM inventory_items")}
        assert item_seqs == {6}

    command.downgrade(config, "0045")

    with engine.connect() as db:
        columns = {
            row.column_name
            for row in rows(
                db,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name IN ('score_files', 'score_set_lineup', 'member_instruments')",
            )
        }
        assert {"part_number", "part_count"} <= columns
        assert not {"tuning", "part", "parts"} & columns
        files = rows(
            db,
            "SELECT part_number FROM score_files WHERE instrument_id = :i",
            i=klarinette,
        )
        assert sorted(row.part_number for row in files if row.part_number) == [1, 2]
        counts = {
            row.instrument_id: row.part_count
            for row in rows(
                db,
                "SELECT instrument_id, part_count FROM score_set_lineup WHERE score_set_id = :s",
                s=ids["set_a"],
            )
        }
        # One line per instrument stays, the one with the most parts, at least one part
        assert counts == {klarinette: 3, trompete: 3, horn: 1}

    # And forward again on the downgraded data
    command.upgrade(config, "0046")
