# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for who may list and download a module export, and for what the restriction drops (#728).

An archive is built with the restricted rights its creator held (``AccountExport.granted``). Only
readers who hold all of them now see it in the list and can download it; everyone else gets 404.
The core part drops history and loan rows of kinds no module announces, and the committee export
blanks the decision of a bylaw version when that decision is confidential. The organisation export
drops what the pages show only with the helper, shift or feedback right, the inventory export the
grants without the right to share.
"""

import json
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.conftest import settings_with_copied_files
from tests.helpers import log_in
from tests.test_account_ausschuss import build_committee  # noqa: F401  (used via fixture)
from tests.test_account_inventory import build_world
from tests.test_account_organisation import build_plan
from tests.test_accounts import background_session  # noqa: F401  (fixture)
from tests.test_module_export import (
    CONFIDENTIAL,
    READ,
    SETUP,
    committee,  # noqa: F401  (fixture)
    module_committee,  # noqa: F401  (fixture)
    role_member,
    run_export_of,
)
from tutti.config import Settings
from tutti.groups.module_export import _restrict_core
from tutti.groups.table_export import ExportColumn, ExportTable, ModuleTables, TableSchema
from tutti.models import (
    Account,
    AttachmentKind,
    Group,
    PlanningAttachment,
    PlanningContact,
    PlanningFeedback,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
)
from tutti.models.base import utc_now
from tutti.modules import MODULES
from tutti.modules.ausschuss.export_restrict import restrict_committee
from tutti.modules.organisation.export_restrict import restrict_organisation

pytestmark = [pytest.mark.module_data, pytest.mark.xdist_group("test_module_export_rights")]


@pytest.fixture
def settings(
    module_committee: tuple[uuid.UUID, uuid.UUID, Path],  # noqa: F811
    database_url: str,
    tmp_path: Path,
) -> Settings:
    """Settings of the test, with a copy of the files of the committee built for this module (#781).

    The committee is built once for this module with the fixture of ``tests.test_module_export``,
    it is not shared with the tests of that module.

    :param module_committee: The committee of this module.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the copied files.
    """
    return settings_with_copied_files(database_url, module_committee[2], tmp_path)


def _drop_right(db: Session, user_name: str, group: Group, permission: str) -> None:
    """Removes one permission from the role of a test member.

    :param db: Database session of the test.
    :param user_name: Display name used by ``role_member`` for the role.
    :param group: The group.
    :param permission: Permission to remove.
    """
    from tutti.models import GroupRole

    role = db.scalar(
        select(GroupRole).where(
            GroupRole.group_id == group.id, GroupRole.name == f"Rolle {user_name}"
        )
    )
    for entry in list(role.permissions):
        if entry.permission == permission:
            db.delete(entry)
    db.commit()


def _sees_and_gets(client: TestClient, group: Group, key: str, export_id: uuid.UUID) -> tuple:
    """Asks the page and the download of an export.

    :param client: Logged-in client.
    :param group: The group.
    :param key: Module key.
    :param export_id: Export to look for.
    :return: Whether the id shows on the page and the download status code.
    """
    base = f"/g/{group.slug}/admin/export/{key}"
    page = client.get(base)
    assert page.status_code == 200
    return str(export_id) in page.text, client.get(f"{base}/{export_id}/download").status_code


def test_committee_export_of_confidential_creator_is_hidden_from_others(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],  # noqa: F811
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    creator = role_member(db_session, group, "Ersteller", SETUP, READ, CONFIDENTIAL)
    other = role_member(db_session, group, "Anderer", SETUP, READ)
    log_in(client, creator, settings)
    export, _ = run_export_of(client, db_session, group, "ausschuss")
    assert _sees_and_gets(client, group, "ausschuss", export.id) == (True, 200)

    log_in(client, other, settings)
    assert _sees_and_gets(client, group, "ausschuss", export.id) == (False, 404)


def test_core_export_of_creator_with_restricted_history_is_hidden_from_other_admin(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],  # noqa: F811
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    creator = role_member(db_session, group, "Ersteller", "gruppe.verwalten", CONFIDENTIAL)
    other = role_member(db_session, group, "Verwalter", "gruppe.verwalten")
    log_in(client, creator, settings)
    export, _ = run_export_of(client, db_session, group, "allgemein")
    assert CONFIDENTIAL in export.granted
    assert _sees_and_gets(client, group, "allgemein", export.id) == (True, 200)

    log_in(client, other, settings)
    assert _sees_and_gets(client, group, "allgemein", export.id) == (False, 404)


def test_creator_who_lost_the_right_cannot_download_their_own_export(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    committee: tuple[Account, Group],  # noqa: F811
    background_session: None,  # noqa: F811
) -> None:
    _, group = committee
    creator = role_member(db_session, group, "Ersteller", SETUP, READ, CONFIDENTIAL)
    log_in(client, creator, settings)
    export, _ = run_export_of(client, db_session, group, "ausschuss")

    _drop_right(db_session, "Ersteller", group, CONFIDENTIAL)

    assert _sees_and_gets(client, group, "ausschuss", export.id) == (False, 404)


def _table(name: str, columns: tuple[str, ...], rows: list[dict]) -> ExportTable:
    """Builds a small export table of text columns.

    :param name: Table name.
    :param columns: Column keys.
    :param rows: Rows.
    :return: The table.
    """
    schema = TableSchema(name, name, tuple(ExportColumn(key, key, "text") for key in columns))
    return ExportTable.from_schema(schema, rows)


def test_core_history_and_loans_of_unknown_kinds_are_dropped() -> None:
    history = _table(
        "history",
        ("kind",),
        [{"kind": "ausschuss.item"}, {"kind": "nobody.knows"}],
    )
    loans = _table("loans", ("kind",), [{"kind": "nobody.knows"}])

    group = Group(enabled_modules=["ausschuss"])
    result = _restrict_core(ModuleTables(tables=[history, loans]), group, lambda permission: True)

    by_name = {table.name: table.rows for table in result.tables}
    assert [row["kind"] for row in by_name["history"]] == ["ausschuss.item"]
    assert by_name["loans"] == []


def test_core_history_of_the_club_needs_the_module_in_the_group() -> None:
    """A group that got the history of one that left (#1041) does not read it without the module."""
    history = _table("history", ("kind",), [{"kind": "buchhaltung.entry"}])
    for modules, expected in ((["noten"], 0), (["noten", "buchhaltung"], 1)):
        result = _restrict_core(
            ModuleTables(tables=[history]), Group(enabled_modules=modules), lambda permission: True
        )
        assert len(result.tables[0].rows) == expected


def test_bylaw_version_loses_the_id_of_a_hidden_decision() -> None:
    hidden, shown = uuid.uuid4(), uuid.uuid4()
    item = uuid.uuid4()
    tables = ModuleTables(
        tables=[
            _table(
                "committee_items",
                ("id", "confidential", "topic_id", "topic_title"),
                [{"id": item, "confidential": True, "topic_id": "", "topic_title": ""}],
            ),
            _table(
                "committee_decisions",
                ("id", "item_id"),
                [{"id": hidden, "item_id": item}, {"id": shown, "item_id": uuid.uuid4()}],
            ),
            _table(
                "committee_bylaw_versions",
                ("id", "decision_id"),
                [{"id": 1, "decision_id": hidden}, {"id": 2, "decision_id": shown}],
            ),
        ]
    )

    result = restrict_committee(tables, lambda permission: False)

    rows = next(t.rows for t in result.tables if t.name == "committee_bylaw_versions")
    assert [row["decision_id"] for row in rows] == ["", shown]


def test_stored_minutes_lose_what_became_confidential_later() -> None:
    """A stored version drops the item, decision and topic that are confidential today (#1087)."""
    item, topic, decision, open_item = (uuid.uuid4() for _ in range(4))
    snapshot = {
        "items": [
            {"id": str(item), "confidential": False},
            {"id": str(open_item), "confidential": False},
        ],
        "decisions": [
            {"id": str(decision), "item_id": str(item)},
            {"id": "gone", "item_id": str(open_item)},
        ],
        "topics": [{"id": str(topic), "confidential": False}],
    }
    tables = ModuleTables(
        tables=[
            _table("committee_topics", ("id", "confidential"), [{"id": topic, "confidential": 1}]),
            _table(
                "committee_items",
                ("id", "confidential", "topic_id", "topic_title"),
                [{"id": item, "confidential": True, "topic_id": topic, "topic_title": "Geheim"}],
            ),
            _table(
                "committee_meeting_versions",
                ("id", "snapshot"),
                [{"id": 1, "snapshot": json.dumps(snapshot)}],
            ),
        ]
    )

    result = restrict_committee(tables, lambda permission: False)

    rows = next(t.rows for t in result.tables if t.name == "committee_meeting_versions")
    kept = json.loads(rows[0]["snapshot"])
    assert [each["id"] for each in kept["items"]] == [str(open_item)]
    assert [each["id"] for each in kept["decisions"]] == ["gone"]
    assert kept["topics"] == []


# --- organisation: what the pages show only with helpers, shifts or feedback -------------------


def _organisation_export(
    client: TestClient, db: Session, settings: Settings, group: Group, name: str, *rights: str
) -> zipfile.ZipFile:
    """Exports the organisation as a member with the setup right, reading and the given rights.

    :param client: Test client, logged in as the member.
    :param db: Database session of the test.
    :param settings: Settings of the app.
    :param group: The group with the demo plan.
    :param name: Display name of the member.
    :param rights: Further permissions of the member.
    :return: The archive.
    """
    user = role_member(db, group, name, "organisation.vorlagen", "organisation.lesen", *rights)
    log_in(client, user, settings)
    return run_export_of(client, db, group, "organisation")[1]


def _csvs(archive: zipfile.ZipFile) -> dict[str, str]:
    """Maps the table name of every CSV of an archive to its text.

    :param archive: The ZIP.
    :return: Text by table name.
    """
    return {
        name.rsplit("/", 1)[-1].removesuffix(".csv"): archive.read(name).decode()
        for name in archive.namelist()
        if name.endswith(".csv")
    }


@pytest.fixture
def plan_group(db_session: Session, settings: Settings) -> Group:
    """Builds the demo plan with a feedback entry, a feedback photo and a phone number.

    :param db_session: Database session of the test.
    :param settings: Settings with the file store.
    :return: The group with every module on.
    """
    _, group = build_plan(db_session, settings)
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == group.id)
    ).first()
    contact = PlanningContact(
        group_id=group.id, name="Technik Muster", phone="0170 5550199", email="t@beispiel.example"
    )
    entry = PlanningFeedback(
        group_id=group.id,
        project_id=project.id,
        client_id=uuid.uuid4(),
        body="Streng geheime Rückmeldung",
        noted_at=utc_now(),
    )
    db_session.add_all([contact, entry])
    db_session.flush()
    db_session.add(
        PlanningAttachment(
            group_id=group.id,
            project_id=project.id,
            feedback_id=entry.id,
            kind=AttachmentKind.PHOTO,
            title="Foto der Rückmeldung",
            filename="r.jpg",
            stored_name="r.jpg",
            content_type="image/jpeg",
            size_bytes=1,
            sha256="0" * 64,
        )
    )
    db_session.commit()
    return group


def test_organisation_without_helpers_loses_contacts_people_requests_and_phones(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    plan_group: Group,
    background_session: None,  # noqa: F811
) -> None:
    assert db_session.scalar(select(func.count()).select_from(PlanningPerson)) > 0
    assert db_session.scalar(select(func.count()).select_from(PlanningRequest)) > 0
    full = _csvs(
        _organisation_export(
            client, db_session, settings, plan_group, "Voll", "organisation.helfer"
        )
    )
    cut = _csvs(_organisation_export(client, db_session, settings, plan_group, "Knapp"))

    assert "0170 5550199" in full["org_contacts"] and "t@beispiel.example" in full["org_contacts"]
    assert "org_people" in full and "org_requests" in full
    assert "Technik Muster" in cut["org_contacts"]
    assert "0170 5550199" not in cut["org_contacts"]
    assert "t@beispiel.example" not in cut["org_contacts"]
    assert "Telefon" not in cut["org_contacts"].splitlines()[0]
    assert "org_people" not in cut and "org_requests" not in cut


def test_organisation_without_shifts_loses_info_sheets_and_default_texts(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    plan_group: Group,
    background_session: None,  # noqa: F811
) -> None:
    full = _csvs(
        _organisation_export(
            client, db_session, settings, plan_group, "Voll", "organisation.schichten"
        )
    )
    cut = _csvs(_organisation_export(client, db_session, settings, plan_group, "Knapp"))

    assert "org_info_sheets" in full and "org_info_sheet_prints" in full
    assert "Standardtexte" in full["org_settings"].splitlines()[0]
    assert "org_info_sheets" not in cut and "org_info_sheet_prints" not in cut
    assert "Standardtexte" not in cut["org_settings"].splitlines()[0]


def test_organisation_without_feedback_loses_entries_and_their_photos(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    plan_group: Group,
    background_session: None,  # noqa: F811
) -> None:
    full = _organisation_export(
        client, db_session, settings, plan_group, "Voll", "organisation.feedback"
    )
    cut = _organisation_export(client, db_session, settings, plan_group, "Knapp")

    assert "Streng geheime Rückmeldung" in _csvs(full)["org_feedback"]
    assert "Foto der Rückmeldung" in _csvs(full)["org_attachments"]
    assert "org_feedback" not in _csvs(cut)
    assert "Streng geheime" not in "".join(_csvs(cut).values())
    assert "Foto der Rückmeldung" not in _csvs(cut)["org_attachments"]


def test_reservations_and_links_of_unreadable_modules_are_dropped() -> None:
    rows = [
        {"kind": "inventar.item", "id": 1},
        {"kind": "noten.setlist", "id": 2},
        {"kind": "nobody.knows", "id": 3},
    ]
    tables = ModuleTables(
        tables=[
            _table("org_reservations", ("kind", "id"), rows),
            _table("org_references", ("kind", "id"), rows),
        ]
    )

    only_noten = restrict_organisation(tables, lambda right: right in (None, "noten.lesen"))
    everything = restrict_organisation(tables, lambda right: True)

    assert [[r["id"] for r in t.rows] for t in only_noten.tables] == [[2], [2]]
    assert [[r["id"] for r in t.rows] for t in everything.tables] == [[1, 2], [1, 2]]


def test_inventory_grants_need_the_right_to_share(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    background_session: None,  # noqa: F811
) -> None:
    world = build_world(db_session)
    world.a.enabled_modules = [module.key for module in MODULES]
    db_session.commit()
    keeper = role_member(
        db_session, world.a, "Wart", "inventar.schreiben", "inventar.lesen", "inventar.freigeben"
    )
    plain = role_member(db_session, world.a, "Schreiber", "inventar.schreiben", "inventar.lesen")
    log_in(client, keeper, settings)
    _, full = run_export_of(client, db_session, world.a, "inventar")
    log_in(client, plain, settings)
    _, cut = run_export_of(client, db_session, world.a, "inventar")

    assert any(name.endswith("/shares.csv") for name in full.namelist())
    assert not any(name.endswith("/shares.csv") for name in cut.namelist())
    assert any(name.endswith("/items.csv") for name in cut.namelist())


def test_decision_loses_the_id_of_a_hidden_replacement() -> None:
    hidden, shown, item = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    tables = ModuleTables(
        tables=[
            _table(
                "committee_items",
                ("id", "confidential", "topic_id", "topic_title"),
                [{"id": item, "confidential": True, "topic_id": "", "topic_title": ""}],
            ),
            _table(
                "committee_decisions",
                ("id", "item_id", "replaced_by_id"),
                [
                    {"id": shown, "item_id": uuid.uuid4(), "replaced_by_id": hidden},
                    {"id": hidden, "item_id": item, "replaced_by_id": ""},
                ],
            ),
        ]
    )

    result = restrict_committee(tables, lambda permission: False)

    rows = next(t.rows for t in result.tables if t.name == "committee_decisions")
    assert [(row["id"], row["replaced_by_id"]) for row in rows] == [(shown, "")]
