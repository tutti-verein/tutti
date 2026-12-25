# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the export of a single module from the administration (#728).

The demo committee of ``tests.test_account_ausschuss.build_committee`` (with a confidential topic,
item and documents) is exported by members with different rights: who may start, list and download,
what a reader without ``ausschuss.vertraulich`` does not get, that a foreign group and a module that
is off answer 404, that expired archives are not served and that the account export does not show
the module exports.
"""

import io
import re
import uuid
import zipfile
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_account_ausschuss import build_committee
from tests.test_account_inventory import build_world
from tests.test_account_organisation import build_plan
from tests.test_accounts import background_session  # noqa: F401  (fixture)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import (
    create_export,
    export_directory_key,
    list_exports,
    purge_expired,
    run_export,
)
from tutti.groups.module_export import create_module_export
from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
    restrict,
)
from tutti.history.service import record_event
from tutti.models import (
    Account,
    AccountExport,
    ExportState,
    Group,
    GroupRole,
    ImportJob,
    ObjectEvent,
    PlanningProject,
    Role,
    RolePermission,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES

pytestmark = [pytest.mark.module_data, pytest.mark.xdist_group("test_module_export")]

SECRET_TITLE = "Personalie Dirigent (vertraulich)"
SETUP = "ausschuss.vorlagen"
READ = "ausschuss.lesen"
CONFIDENTIAL = "ausschuss.vertraulich"


def role_member(db: Session, group: Group, name: str, *permissions: str) -> User:
    """Creates a member whose only role grants exactly the given permissions.

    :param db: Database session of the test.
    :param group: The group the user joins.
    :param name: Display name of the user.
    :param permissions: Permissions of the role.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=entry) for entry in permissions]
    db.add(role)
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


@pytest.fixture(scope="module")
def module_committee(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[uuid.UUID, uuid.UUID, Path]:
    """Builds the demo committee group with every module on once for the module (#781).

    Building it takes about four seconds, and the tests only read it or change it inside the
    savepoint of the test, which is rolled back.

    :param module_db_connection: Connection with the transaction of the module.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the files.
    :return: Ids of the account and the group, and the data directory with the files.
    """
    data_dir = tmp_path_factory.mktemp("module-export")
    with module_data_session(module_db_connection) as session:
        account, group = build_committee(session, build_settings(database_url, data_dir))
        # The demo plan some tests build next to it has the slug "beispielstadt"
        group.slug = "ausschuss-beispielstadt"
        session.commit()
        return account.id, group.id, data_dir


@pytest.fixture
def settings(
    module_committee: tuple[uuid.UUID, uuid.UUID, Path], database_url: str, tmp_path: Path
) -> Settings:
    """Settings of the test, with a copy of the files of the shared committee.

    :param module_committee: The shared committee.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the copied files.
    """
    return settings_with_copied_files(database_url, module_committee[2], tmp_path)


@pytest.fixture
def committee(
    db_session: Session, module_committee: tuple[uuid.UUID, uuid.UUID, Path]
) -> tuple[Account, Group]:
    """Loads the shared demo committee into the session of the test.

    :param db_session: Database session in the savepoint of the test.
    :param module_committee: The shared committee.
    :return: Account and group.
    """
    return db_session.get(Account, module_committee[0]), db_session.get(Group, module_committee[1])


def run_export_of(
    client: TestClient, db: Session, group: Group, key: str
) -> tuple[AccountExport, zipfile.ZipFile]:
    """Starts an export, which runs in the test session, and opens its ZIP.

    :param client: Logged-in client.
    :param db: Database session of the test.
    :param group: The group.
    :param key: Module key.
    :return: The finished record and its archive.
    """
    response = client.post(f"/g/{group.slug}/admin/export/{key}", follow_redirects=False)
    assert response.status_code == 303
    export = db.scalars(
        select(AccountExport)
        .where(AccountExport.group_id == group.id, AccountExport.module_key == key)
        .order_by(AccountExport.created_at.desc())
    ).first()
    db.refresh(export)
    assert export.state == ExportState.DONE, export.error
    download = client.get(f"/g/{group.slug}/admin/export/{key}/{export.id}/download")
    assert download.status_code == 200
    return export, zipfile.ZipFile(io.BytesIO(download.content))


def text_of(archive: zipfile.ZipFile) -> str:
    """Joins the CSV files of an archive into one text for searching.

    :param archive: The ZIP.
    :return: All CSV content.
    """
    return "\n".join(
        archive.read(name).decode() for name in archive.namelist() if name.endswith(".csv")
    )


def test_setup_holder_starts_lists_and_downloads(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ, CONFIDENTIAL)
    log_in(client, user, settings)

    export, archive = run_export_of(client, db_session, group, "ausschuss")
    page = client.get(f"/g/{group.slug}/admin/export/ausschuss")

    names = archive.namelist()
    assert any(name.endswith("/ausschuss.xlsx") for name in names)
    assert any(name.endswith("/ausschuss/committee_meetings.csv") for name in names)
    assert any(name.startswith("files/") for name in names)
    assert SECRET_TITLE in text_of(archive)
    assert export.size_bytes and export.expires_at and export.group_id == group.id
    assert page.status_code == 200 and "Herunterladen" in page.text
    assert "Export: " in page.text and "Bisherige Exporte" in page.text
    assert "nw-badge-ok" in page.text and "7 Tage" in page.text
    assert "stehen nicht im Export" not in page.text
    # The list of the module export is no part of the account page
    assert export not in list_exports(db_session, group.account)


def test_reader_without_confidential_right_gets_no_confidential_data(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    full = role_member(db_session, group, "Alles", SETUP, READ, CONFIDENTIAL)
    limited = role_member(db_session, group, "Eingeschraenkt", SETUP, READ)
    log_in(client, full, settings)
    _, whole = run_export_of(client, db_session, group, "ausschuss")
    log_in(client, limited, settings)
    export, cut = run_export_of(client, db_session, group, "ausschuss")

    assert export.granted == []
    assert "stehen nicht im Export" in client.get(f"/g/{group.slug}/admin/export/ausschuss").text
    assert SECRET_TITLE in text_of(whole) and SECRET_TITLE not in text_of(cut)
    assert "committee_items.csv" in " ".join(cut.namelist())
    # Fewer files: the confidential documents are not in the archive
    assert len([n for n in cut.namelist() if n.startswith("files/")]) < len(
        [n for n in whole.namelist() if n.startswith("files/")]
    )
    # Nothing of the snapshots of closed minutes names the item either
    assert "Dirigent" not in "".join(
        cut.read(name).decode()
        for name in cut.namelist()
        if name.endswith("committee_meetings.csv")
        or name.endswith("committee_meeting_versions.csv")
    )


def test_core_export_leaves_out_history_of_confidential_kinds(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    admin = role_member(db_session, group, "Verwalter", "gruppe.verwalten")
    db_session.add(
        ObjectEvent(
            group_id=group.id,
            kind="ausschuss.item",
            object_id=group.id,
            event="created",
            seq=1,
            occurred_at=utc_now(),
            note="Geheimer Vermerk",
        )
    )
    db_session.commit()
    log_in(client, admin, settings)

    _, archive = run_export_of(client, db_session, group, "allgemein")

    assert any(name.endswith("/allgemein.xlsx") for name in archive.namelist())
    assert "Geheimer Vermerk" not in text_of(archive)
    assert "ausschuss.item" not in text_of(archive)


@pytest.mark.parametrize("sees_fees", [False, True])
def test_core_export_names_no_fees_without_the_right(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    background_session: None,  # noqa: F811
    sees_fees: bool,
) -> None:
    """Who keeps the card index without the fees reads that they changed, not which (#1224)."""
    group = make_group(db_session, "alpha")
    group.enabled_modules = {"mitglieder"}
    rights = ["gruppe.verwalten", "mitglieder.lesen", "mitglieder.bearbeiten"]
    admin = role_member(db_session, group, "Verwalter", *rights)
    reader = role_member(db_session, group, "Kassier", *rights, "mitglieder.beitraege")
    record_event(
        db_session,
        group_id=group.id,
        kind="mitglieder.person",
        object_id=group.id,
        event="updated",
        data={"fees": [None, "Familienbeitrag ab 2026-01-01"], "statuses": [None, "Passiv"]},
    )
    db_session.commit()
    log_in(client, reader if sees_fees else admin, settings)

    export, archive = run_export_of(client, db_session, group, "allgemein")

    text = text_of(archive)
    assert "Passiv" in text
    assert '"fees"' in text.replace('""', '"')
    assert ("Familienbeitrag" in text) is sees_fees
    assert ("mitglieder.beitraege" in export.granted) is sees_fees
    if sees_fees:
        # Built with a right the other one lacks, so it is not theirs to download
        log_in(client, admin, settings)
        listed = client.get(f"/g/{group.slug}/admin/export/allgemein")
        assert str(export.id) not in listed.text


def test_noten_export_holds_the_score_tables(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    make_score_set(db_session, group, "Böhmischer Traum")
    user = role_member(db_session, group, "Notenwart", "noten.schreiben", "noten.lesen")
    log_in(client, user, settings)

    _, archive = run_export_of(client, db_session, group, "noten")

    assert any(name.endswith("/noten.xlsx") for name in archive.namelist())
    assert "Böhmischer Traum" in text_of(archive)


def test_member_without_the_setup_right_gets_403(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    reader = role_member(db_session, group, "Leser", "ausschuss.lesen", "ausschuss.vertraulich")
    log_in(client, reader, settings)
    base = f"/g/{group.slug}/admin/export/ausschuss"

    assert client.get(base).status_code == 403
    assert client.post(base).status_code == 403
    assert client.get(f"{base}/{group.id}/download").status_code == 403
    assert not db_session.scalars(select(AccountExport)).all()


def test_foreign_group_and_module_off_answer_404(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    other = make_group(db_session, "fremd")
    stranger = role_member(db_session, other, "Fremd", SETUP, READ)
    log_in(client, stranger, settings)
    assert client.get(f"/g/{group.slug}/admin/export/ausschuss").status_code == 404
    assert client.post(f"/g/{group.slug}/admin/export/ausschuss").status_code == 404

    user = role_member(db_session, group, "Pflege", SETUP, READ)
    log_in(client, user, settings)
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"/g/{group.slug}/admin/export/ausschuss").status_code == 404
    assert client.post(f"/g/{group.slug}/admin/export/ausschuss").status_code == 404


def test_download_needs_the_right_the_group_and_the_module(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ, "noten.schreiben", "noten.lesen")
    log_in(client, user, settings)
    export, _ = run_export_of(client, db_session, group, "ausschuss")
    url = f"/g/{group.slug}/admin/export/ausschuss/{export.id}/download"
    # The id of another module's path is not found
    assert client.get(f"/g/{group.slug}/admin/export/noten/{export.id}/download").status_code == 404
    assert client.get(url).status_code == 200

    # Whoever lost the right can no longer fetch an archive they started earlier
    role = db_session.scalars(select(GroupRole).where(GroupRole.name == "Rolle Pflege")).one()
    role.permissions = [
        RolePermission(permission="noten.schreiben"),
        RolePermission(permission="noten.lesen"),
    ]
    db_session.commit()
    log_in(client, user, settings)
    assert client.get(url).status_code == 403


def test_expired_export_is_not_served_and_its_file_is_removed(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    log_in(client, user, settings)
    export, _ = run_export_of(client, db_session, group, "ausschuss")
    key = f"{export_directory_key(export.account_id)}/{export.file_name}"
    assert file_store(settings).size(key) is not None
    export.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()

    page = client.get(f"/g/{group.slug}/admin/export/ausschuss")
    download = client.get(f"/g/{group.slug}/admin/export/ausschuss/{export.id}/download")
    purge_expired(db_session, settings)

    assert "Herunterladen" not in page.text
    assert download.status_code == 404
    assert file_store(settings).size(key) is None


def test_a_running_export_blocks_a_second_one_of_the_same_module(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    db_session.add(
        AccountExport(
            account_id=group.account_id,
            group_id=group.id,
            module_key="ausschuss",
            state=ExportState.RUNNING,
        )
    )
    db_session.commit()
    log_in(client, user, settings)

    client.post(f"/g/{group.slug}/admin/export/ausschuss")

    assert len(db_session.scalars(select(AccountExport)).all()) == 1


def test_sidebar_offers_the_export_to_holders_of_the_right(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    holder = role_member(db_session, group, "Pflege", SETUP, READ)
    log_in(client, holder, settings)

    page = client.get(f"/g/{group.slug}/admin/export/ausschuss")

    assert f"/g/{group.slug}/admin/export/ausschuss" in page.text
    assert f"/g/{group.slug}/admin/export/noten" not in page.text


def test_restrict_drops_tables_columns_and_files_and_empties_their_cells() -> None:
    schema = TableSchema(
        "docs",
        "Dokumente",
        (
            ExportColumn("id", "ID", ColumnKind.ID),
            ExportColumn("title", "Titel"),
            ExportColumn("note", "Notiz", requires="secret.read"),
            ExportColumn("file", "Datei"),
        ),
    )
    hidden = TableSchema("hidden", "Versteckt", (ExportColumn("id", "ID"),), requires="secret.read")
    tables = ModuleTables(
        [
            ExportTable.from_schema(
                schema,
                [
                    {"id": "1", "title": "a", "note": "n", "file": "x/a.pdf"},
                    {"id": "2", "title": "b", "note": "m", "file": "x/b.pdf"},
                ],
            ),
            ExportTable.from_schema(hidden, [{"id": "1"}]),
        ],
        [
            ExportFile("k1", "x/a.pdf", "docs", "file"),
            ExportFile("k2", "x/b.pdf", "docs", "file", requires="secret.read"),
        ],
    )

    cut = restrict(tables, lambda permission: permission is None)
    everything = restrict(tables, lambda permission: True)

    assert [table.name for table in cut.tables] == ["docs"]
    assert [column.key for column in cut.tables[0].columns] == ["id", "title", "file"]
    assert [row["file"] for row in cut.tables[0].rows] == ["x/a.pdf", ""]
    assert all("note" not in row for row in cut.tables[0].rows)
    assert [file.key for file in cut.files] == ["k1"]
    assert [table.name for table in everything.tables] == ["docs", "hidden"]
    assert len(everything.files) == 2
    # The input is not changed
    assert tables.tables[0].rows[1]["file"] == "x/b.pdf"


# --- read right, module off while running, parallel exports, other modules ---------------------


@pytest.mark.parametrize(
    ("key", "setup", "read"),
    [
        ("ausschuss", SETUP, READ),
        ("noten", "noten.schreiben", "noten.lesen"),
        ("inventar", "inventar.schreiben", "inventar.lesen"),
    ],
)
def test_export_needs_the_read_right_of_the_module_too(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    key: str,
    setup: str,
    read: str,
) -> None:
    _, group = committee
    base = f"/g/{group.slug}/admin/export/{key}"
    admin_page = f"/g/{group.slug}/admin/settings"
    without = role_member(db_session, group, f"Ohne {key}", setup, "gruppe.verwalten")
    with_read = role_member(db_session, group, f"Mit {key}", setup, read, "gruppe.verwalten")

    log_in(client, without, settings)
    assert client.get(base).status_code == 403
    assert client.post(base).status_code == 403
    assert client.get(f"{base}/{group.id}/download").status_code == 403
    assert base not in client.get(admin_page).text
    assert not db_session.scalars(select(AccountExport)).all()

    log_in(client, with_read, settings)
    assert client.get(base).status_code == 200
    assert base in client.get(admin_page).text


def test_module_switched_off_between_start_and_run_fails_the_export(
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    export = create_module_export(db_session, group, "ausschuss", user, [])
    db_session.commit()
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()

    run_export(lambda: nullcontext(db_session), settings, export.id)

    db_session.refresh(export)
    assert export.state == ExportState.FAILED and export.file_name is None


def test_a_running_module_export_does_not_block_the_account_export(
    db_session: Session,
    committee: tuple[Account, Group],
) -> None:
    account, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    create_module_export(db_session, group, "ausschuss", user, [])
    db_session.commit()

    export = create_export(db_session, account, user)

    assert export.module_key is None
    assert export.state == ExportState.QUEUED


def test_page_shows_a_running_export_of_someone_else_and_disables_the_button(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
) -> None:
    _, group = committee
    other = role_member(db_session, group, "Andere", SETUP, READ, CONFIDENTIAL)
    mine = role_member(db_session, group, "Ich", SETUP, READ)
    create_module_export(db_session, group, "ausschuss", other, [CONFIDENTIAL])
    db_session.commit()
    log_in(client, mine, settings)

    page = client.get(f"/g/{group.slug}/admin/export/ausschuss")

    assert "Ein Export läuft gerade" in page.text
    assert re.search(r"<button[^>]*btn-primary[^>]* disabled", page.text)
    assert "Andere" not in page.text


def test_organisation_export_holds_the_planning_tables(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    background_session: None,  # noqa: F811
) -> None:
    _, group = build_plan(db_session, settings)
    user = role_member(db_session, group, "Orga", "organisation.vorlagen", "organisation.lesen")
    log_in(client, user, settings)

    _, archive = run_export_of(client, db_session, group, "organisation")

    names = archive.namelist()
    assert any(name.endswith("/organisation.xlsx") for name in names)
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    assert any(name.endswith("/organisation/org_projects.csv") for name in names)
    assert project.name in text_of(archive)


def test_inventar_export_holds_the_items(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    background_session: None,  # noqa: F811
) -> None:
    world = build_world(db_session)
    world.a.enabled_modules = [module.key for module in MODULES]
    db_session.commit()
    user = role_member(db_session, world.a, "Wart", "inventar.schreiben", "inventar.lesen")
    log_in(client, user, settings)

    _, archive = run_export_of(client, db_session, world.a, "inventar")

    names = archive.namelist()
    assert any(name.endswith("/inventar.xlsx") for name in names)
    assert any(name.endswith("/inventar/items.csv") for name in names)
    assert next(iter(world.items)) in text_of(archive)


def test_importer_export_holds_the_jobs(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    group.enabled_modules = [module.key for module in MODULES]
    db_session.add(
        ImportJob(
            group_id=group.id,
            filename="Marsch-Partitur.pdf",
            stored_name="a.pdf",
            sha256="0" * 64,
            size_bytes=1,
            page_count=1,
        )
    )
    user = role_member(db_session, group, "Import", "import.verwenden")
    db_session.commit()
    log_in(client, user, settings)

    _, archive = run_export_of(client, db_session, group, "import")

    assert any(name.endswith("/import.xlsx") for name in archive.namelist())
    assert any(name.endswith("/import/import_jobs.csv") for name in archive.namelist())
    assert "Marsch-Partitur.pdf" in text_of(archive)
