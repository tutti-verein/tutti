# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0152 (who signed the minutes, apart from membership and account, #1086).

Signatures given before get the new checksum when the old one fits, also those of somebody who left
since; a changed one must not become valid by the upgrade.
"""

import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.conftest import REPOSITORY_ROOT, recreate_database
from tutti.models import CommitteeSignature
from tutti.modules.ausschuss.signature_checksum import is_unchanged

GROUP, USER, MEETING = (str(uuid.UUID(int=number)) for number in (2, 3, 4))
STAYED, LEFT = (str(uuid.UUID(int=number)) for number in (5, 6))
SIGNED_AT = "2026-12-01T18:30:00.123456+00:00"
SETUP = f"""
INSERT INTO accounts (id, name, state, created_at)
VALUES ('{uuid.UUID(int=1)}', 'A', 'active', now());
INSERT INTO groups (id, slug, name, account_id, print_primary_color, print_accent_color,
                    print_font, created_at)
VALUES ('{GROUP}', 'one', 'one', '{uuid.UUID(int=1)}', '#000000', '#000000', 'serif', now());
INSERT INTO users (id, oidc_subject, display_name, is_admin, created_at, last_login_at)
VALUES ('{USER}', 's', 'Erika Muster', false, now(), now());
INSERT INTO memberships (id, user_id, group_id) VALUES ('{STAYED}', '{USER}', '{GROUP}');
"""


@pytest.fixture
def migration_database(database_url: str) -> Iterator[tuple[Config, Engine]]:
    """Creates an empty database for the migration test and drops it afterwards.

    :param database_url: URL of the shared test database; the new one gets a suffix.
    :return: Iterator yielding the Alembic config and an engine of the new database.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_m0152").render_as_string(hide_password=False)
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


def give(db: Connection, label: str, given: dict[str, Any], stored: dict[str, Any]) -> None:
    """Writes a signature as revision 0151 did.

    :param db: Open connection.
    :param label: Label of the line, names the case.
    :param given: Person and drawing when it was signed, the checksum is made of them.
    :param stored: What of it stands in the table now.
    """
    fields = {
        "role": "other",
        "role_label": label,
        "membership_id": None,
        "name": None,
        "signed_by_id": USER,
        "on_device_of_id": None,
        "on_device_name": None,
        "kind": "drawn",
        "drawing": "M 1 1 L 2 2",
        "signed_at": SIGNED_AT,
        "snapshot_sha256": "a" * 64,
        **given,
    }
    canonical = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    row = {
        **fields,
        **stored,
        "id": str(uuid.uuid4()),
        "group_id": GROUP,
        "meeting_id": MEETING,
        "fields_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }
    names = ", ".join(row)
    values = ", ".join(f":{name}" for name in row)
    statement = (
        f"INSERT INTO committee_signatures ({names}, created_at, updated_at) "
        f"VALUES ({values}, now(), now())"
    )
    db.execute(text(statement), row)


def valid(engine: Engine) -> dict[str, tuple[bool, str]]:
    """Checks every signature the way the app does.

    :param engine: Engine of the migrated database.
    :return: Whether it is unchanged and the name of the signer, by label.
    """
    with Session(engine) as db:
        return {
            str(each.role_label): (is_unchanged(each), each.signer_name)
            for each in db.query(CommitteeSignature)
        }


def test_signatures_given_before_stay_valid_or_changed(
    migration_database: tuple[Config, Engine],
) -> None:
    config, engine = migration_database
    command.upgrade(config, "0151")
    snapshot = json.dumps(
        {"attendance": [{"membership_id": None}, {"membership_id": LEFT, "name": "Otto Weg"}]}
    )
    with engine.begin() as db:
        db.execute(text(SETUP))
        db.execute(
            text(
                "INSERT INTO committee_meetings "
                "(id, group_id, title, day, status, snapshot, created_at, updated_at) VALUES "
                "(:id, :group, 'Sitzung', '2026-12-01', 'final', cast(:snapshot AS jsonb), "
                "now(), now())"
            ),
            {"id": MEETING, "group": GROUP, "snapshot": snapshot},
        )
        give(db, "member", {"membership_id": STAYED}, {})
        give(db, "guest", {"name": "Frau Gast"}, {})
        gone = {"membership_id": None, "name": "Otto Weg"}
        give(db, "left", {"membership_id": LEFT}, gone)
        give(db, "renamed", {"membership_id": LEFT}, gone | {"name": "Jemand Anderes"})
        give(db, "changed", {"membership_id": STAYED}, {"drawing": "M 9 9 L 2 2"})
        give(db, "unknown", {"membership_id": str(uuid.UUID(int=99))}, gone)

    expected = {
        "member": (True, "Erika Muster"),
        "guest": (True, "Frau Gast"),
        "left": (True, "Otto Weg"),
        "renamed": (False, "Otto Weg"),
        "changed": (False, ""),
        "unknown": (False, ""),
    }
    command.upgrade(config, "0152")
    assert valid(engine) == expected
    with engine.begin() as db:
        swapped = "UPDATE committee_signatures SET name = 'Frau Falsch' WHERE role_label = 'guest'"
        db.execute(text(swapped))
    expected["guest"] = (False, "Frau Gast")
    assert valid(engine) == expected
    # Back and forth keeps what was valid, and nothing else becomes it
    command.downgrade(config, "0151")
    command.upgrade(config, "0152")
    assert {label: fits for label, (fits, _name) in valid(engine).items()} == {
        label: fits for label, (fits, _name) in expected.items()
    }
