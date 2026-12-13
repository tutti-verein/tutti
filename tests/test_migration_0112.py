# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0112 (change numbers of the versions of the regulations, #800).

The database is migrated to 0111 and filled with versions in every status; the upgrade adds
``change_seq``, numbers only the versions in force and superseded after the counter of their
group and raises that counter, the downgrade drops the column and the deletion records of the
versions. Needs its own database because the shared one always sits at the newest revision.
"""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import REPOSITORY_ROOT, recreate_database


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0112").render_as_string(hide_password=False)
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


def _group_with_versions(
    db, statuses: list[str], counter: int
) -> tuple[uuid.UUID, list[uuid.UUID]]:  # noqa: ANN001
    """Inserts a group with one regulation and a version in each status.

    :param db: Connection of the database migrated to 0111.
    :param statuses: Status of each version, in creation order.
    :param counter: Start value of ``groups.change_seq``.
    :return: Id of the group and the ids of the versions in the order of ``statuses``.
    """
    account, group, bylaw = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO accounts (id, name, state, created_at) "
            "VALUES (:id, 'Konto', 'active', now())"
        ),
        {"id": account},
    )
    db.execute(
        text(
            "INSERT INTO groups (id, slug, name, print_primary_color, print_accent_color, "
            "print_font, created_at, account_id, change_seq) VALUES (:id, :slug, 'Gruppe', "
            "'#000000', '#000000', 'serif', now(), :account, :counter)"
        ),
        {"id": group, "slug": f"g-{group.hex[:8]}", "account": account, "counter": counter},
    )
    db.execute(
        text(
            "INSERT INTO committee_bylaws (id, group_id, kind, title, created_at, updated_at) "
            "VALUES (:id, :group, 'statute', 'Satzung', now(), now())"
        ),
        {"id": bylaw, "group": group},
    )
    version_ids = []
    for number, status in enumerate(statuses):
        version = uuid.uuid4()
        version_ids.append(version)
        db.execute(
            text(
                "INSERT INTO committee_bylaw_versions (id, bylaw_id, group_id, status, "
                "adopted_on, in_force_from, created_at, updated_at) VALUES (:id, :bylaw, "
                ":group, :status, :day, :force, now() + make_interval(secs => :number), now())"
            ),
            {
                "id": version,
                "bylaw": bylaw,
                "group": group,
                "status": status,
                "day": None if status == "draft" else "2020-01-01",
                "force": "2020-01-01" if status in ("in_force", "superseded") else None,
                "number": number,
            },
        )
    return group, version_ids


def test_the_upgrade_numbers_readable_versions_and_the_downgrade_drops_the_column(
    migration_database: tuple[Config, Engine],
) -> None:
    """Versions in force and superseded get numbers after the counter, the others keep 0."""
    config, engine = migration_database
    command.upgrade(config, "0111")
    with engine.begin() as db:
        group, versions = _group_with_versions(
            db, ["superseded", "in_force", "adopted", "draft"], counter=7
        )
        empty, _none = _group_with_versions(db, ["draft"], counter=3)

    command.upgrade(config, "0112")

    with engine.connect() as db:
        numbers = dict(
            db.execute(text("SELECT id, change_seq FROM committee_bylaw_versions")).all()
        )
        counters = dict(db.execute(text("SELECT id, change_seq FROM groups")).all())
    assert (numbers[versions[0]], numbers[versions[1]]) == (8, 9)
    assert (numbers[versions[2]], numbers[versions[3]]) == (0, 0)
    assert counters[group] == 9
    assert counters[empty] == 3

    with engine.begin() as db:
        for kind in ("bylaw_version", "item"):
            db.execute(
                text(
                    "INSERT INTO committee_sync_deletions (id, group_id, kind, object_id, "
                    "change_seq, deleted_at) VALUES (:id, :group, :kind, :object, 1, now())"
                ),
                {"id": uuid.uuid4(), "group": group, "kind": kind, "object": uuid.uuid4()},
            )

    command.downgrade(config, "0111")

    with engine.connect() as db:
        kinds = db.execute(text("SELECT kind FROM committee_sync_deletions")).scalars().all()
    assert kinds == ["item"]

    with engine.connect() as db:
        columns = db.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'committee_bylaw_versions'"
            )
        ).scalars()
        assert "change_seq" not in set(columns)
