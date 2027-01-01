# SPDX-License-Identifier: AGPL-3.0-or-later
"""What had no history before stands in the change log now: settings, catalogues, parts (#1458).

``history.recorded`` writes the events of the tables a module names in ``ModuleSpec.recorded``; the
core adds its settings, the address book and the log of the roles. The checks of the rights over
all kinds are in ``test_change_log.py``, whose world is used here.
"""

import csv
import io
import re
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer
from tests.factories import (
    add_member,
    make_committee_meeting,
    make_group,
    make_project,
    make_user,
)
from tests.helpers import log_in
from tests.test_accounts import exported_archive, second_account
from tests.test_change_log import API as LOG_API
from tests.test_change_log import (  # noqa: F401 - fixtures
    NOON,
    PAGE,
    World,
    add_event,
    api,
    read,
    with_rights,
    world,
)
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.groups.core_tables import core_tables
from tutti.groups.module_export import _restrict_core, core_export_rights
from tutti.groups.role_admin import Actor, create_role
from tutti.history.actor import set_actor
from tutti.history.recorded import Recorded
from tutti.history.service import suspended
from tutti.models import (
    Address,
    AttachmentKind,
    CommitteeDocument,
    CommitteeMeeting,
    Group,
    ObjectEvent,
    PlanningAttachment,
    PlanningCashRegister,
    PlanningChecklist,
    PlanningInfoSheet,
    PlanningMilestone,
    PlanningProject,
    ProjectKind,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterOwnList,
    RegisterValue,
    Role,
    RoleAuditEntry,
    SetlistType,
    User,
)
from tutti.modules import recorded_tables, switch_modules
from tutti.modules.organisation.feedback import create_feedback
from tutti.permissions import CORE_PERMISSIONS, LOG_READ

GROUP = "/api/v1/g/beispielstadt"


@pytest.fixture
def headers(world: World, api: FakeIdp, db_session: Session) -> dict[str, str]:  # noqa: F811
    """Signs in a member with every right for the API; the log starts empty.

    :param world: The group with its objects.
    :param api: The provider.
    :param db_session: Database session of the test.
    :return: Headers of the requests.
    """
    api_member(db_session, world.group, Role.EDITOR)
    db_session.query(ObjectEvent).delete()
    db_session.query(RoleAuditEntry).delete()
    db_session.commit()
    return bearer(api.token())


def told(db: Session, kind: str) -> list[tuple[str, dict[str, Any]]]:
    """Lists the events of a kind in their order.

    :param db: Database session of the test.
    :param kind: The kind.
    :return: Event and details.
    """
    db.expire_all()
    rows = db.scalars(select(ObjectEvent).where(ObjectEvent.kind == kind).order_by(ObjectEvent.seq))
    return [(row.event, row.data) for row in rows]


def lines(page: str) -> str:
    """Reads the text of a page.

    :param page: The page.
    :return: Its text without tags, on one line.
    """
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


# --- The tables ----------------------------------------------------------------------------------


def test_every_recorded_table_leads_to_its_page(
    client: TestClient,
    settings: Settings,
    world: World,  # noqa: F811
    db_session: Session,
) -> None:
    """Each row of the world is named in the log, and its link opens."""
    db_session.query(ObjectEvent).delete()
    without_rows = set()
    expected: dict[str, Recorded] = {}
    for table in recorded_tables():
        if table.model is Group:
            row = db_session.get(Group, world.group.id)
        else:
            row = db_session.scalars(select(table.model).limit(1)).first()
        if row is None:
            without_rows.add(table.model.__name__)
            continue
        object_id = getattr(row, table.id_column)
        add_event(db_session, world.group, table.kind, object_id, data={"object_type": table.key})
        expected[str(object_id) + table.kind] = table
    log_in(client, world.owner, settings)

    entries = client.get(PAGE).text.split('<li class="nw-note">')[1:]

    assert len(entries) == len(expected)
    # Rows the world has no sample of; a new table belongs into ``isolation_samples``
    assert without_rows <= {
        "LoanTerms",
        "ValueList",
        "CommitteeSettings",
        "PlanningSettings",
        "RegisterCreditor",
        "RegisterSettings",
        "PlanningInfoSheet",
    }
    for entry in entries:
        assert "nicht mehr vorhanden" not in entry, lines(entry)[:200]
        link = re.search(r'<strong><a href="([^"]+)"', entry)
        if link is None:
            assert "Einstellungen" in entry or "Werteliste" in entry, lines(entry)[:200]
            continue
        assert client.get(link[1]).status_code == 200, link[1]


def test_settings_tell_old_and_new_and_nothing_when_unchanged(
    client: TestClient,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    body = client.get(f"{GROUP}/settings", headers=headers).json()
    wanted = {
        name: body[name]
        for name in ("name", "print_primary_color", "print_accent_color", "print_font")
    }
    assert client.put(f"{GROUP}/settings", json=wanted, headers=headers).status_code == 200
    assert told(db_session, "gruppe.settings") == []

    wanted |= {"name": "Neue Stadtkapelle"}
    assert client.put(f"{GROUP}/settings", json=wanted, headers=headers).status_code == 200

    assert told(db_session, "gruppe.settings") == [
        (
            "updated",
            {
                "object_type": "group",
                "changes": {"name": [body["name"], "Neue Stadtkapelle"]},
            },
        )
    ]


def test_value_lists_and_loan_terms_name_the_list(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """A list tells what came and went, the terms only that they changed; the same again nothing."""
    values, terms = (
        f"{GROUP}/inventory/value-lists/manufacturer",
        f"{GROUP}/loan-terms/inventar.instrument",
    )
    for body in (["Beispiel", "Muster"], ["Beispiel", "Muster"], ["Muster", "Neu"], []):
        sent = client.put(values, json={"area": "instrument", "values": body}, headers=headers)
        assert sent.status_code == 200, sent.text
    for text in ("Bitte pfleglich behandeln.", "Bitte pfleglich behandeln.", ""):
        sent = client.put(terms, json={"text": text}, headers=headers)
        assert sent.status_code == 200, sent.text

    found = told(db_session, "gruppe.settings")
    assert [data["changes"] for _event, data in found] == [
        {"values": [[], ["Beispiel", "Muster"]]},
        {"values": [["Beispiel"], ["Neu"]]},
        {"values": [["Muster", "Neu"], []]},
        {"text": [None, None]},
        {"text": [None, None]},
    ]
    assert {event for event, _data in found} == {"updated"}
    log_in(client, world.owner, settings)
    page = lines(client.get(PAGE).text)
    assert "Werteliste: Hersteller" in page and "neu: Neu; entfernt: Beispiel" in page
    assert "pfleglich" not in page


def test_the_catalogue_of_honours_keeps_its_changes(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """The example of the issue: created, changed with its conditions, deleted."""
    path = f"{GROUP}/register/honour-catalog"
    new = {"name": "Ehrennadel", "issuer": "verein", "basis": "member_years", "years": 25}
    created = client.post(path, json=new, headers=headers)
    assert created.status_code == 201, created.text
    honour = f"{path}/{created.json()['id']}"
    for change in (
        {"years": 30},
        {"years": 30},
        {
            "basis": "conditions",
            "years": None,
            "conditions": [{"member_years": 30}, {"member_years": 20}],
        },
    ):
        sent = client.patch(honour, json=change, headers=headers)
        assert sent.status_code == 200, sent.text
    db_session.expire_all()
    conditions = db_session.scalar(select(func.count()).select_from(RegisterHonourCondition))
    assert client.delete(honour, headers=headers).status_code == 204

    events = told(db_session, "mitglieder.setup")
    assert [event for event, _data in events][0] == "created"
    assert [event for event, _data in events][-1] == "deleted"
    assert events[1][1]["changes"]["years"] == [25, 30]
    if conditions:
        assert any("conditions" in data.get("changes", {}) for _event, data in events)
    log_in(client, world.owner, settings)
    page = lines(client.get(PAGE, params={"event": "deleted"}).text)
    assert "Ehrung im Katalog: Ehrennadel" in page and "nicht mehr vorhanden" in page


def test_saving_an_own_list_unchanged_is_no_change(
    client: TestClient,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """Its columns are written anew each time, the same ones tell nothing."""
    own = db_session.scalars(select(RegisterOwnList)).one()
    path = f"{GROUP}/register/own-lists/{own.id}"
    same = {"name": own.name, "columns": [{"kind": "name"}]}
    assert client.patch(path, json=same, headers=headers).status_code == 200
    assert told(db_session, "mitglieder.list") == []

    wider = same | {"columns": [{"kind": "name"}, {"kind": "status"}], "search_text": "Geheim"}
    assert client.patch(path, json=wider, headers=headers).status_code == 200

    ((event, data),) = told(db_session, "mitglieder.list")
    assert event == "updated"
    assert data["changes"] == {"columns": [None, None], "query": [None, None]}
    assert "Geheim" not in str(data)


def test_a_setlist_type_that_is_gone_keeps_its_name(
    client: TestClient,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    created = client.post(f"{GROUP}/setlist-types", json={"name": "Platzkonzert"}, headers=headers)
    assert created.status_code == 201, created.text
    path = f"{GROUP}/setlist-types/{created.json()['id']}"
    assert client.put(path, json={"name": "Dorfkonzert"}, headers=headers).status_code == 200
    assert client.delete(path, headers=headers).status_code == 204

    listed = client.get(LOG_API, params={"module": "noten"}, headers=headers).json()["items"]

    assert [each["event"] for each in listed] == ["deleted", "updated", "created"]
    assert {each["object_name"] for each in listed} == {"Setlist-Typ: Dorfkonzert"}
    assert {each["origin"] for each in listed} == {"app"}


# --- Personal data -------------------------------------------------------------------------------


def test_contacts_and_addresses_leave_no_name_behind(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """The log names somebody as long as the entry exists, and stores nothing about them."""
    secret = {"name": "Erika Geheim", "email": "erika@beispiel.example"}
    for path in (f"{GROUP}/addresses", f"{GROUP}/organisation/contacts"):
        created = client.post(path, json=secret, headers=headers)
        assert created.status_code == 201, created.text
        entry = f"{path}/{created.json()['id']}"
        changed = client.patch(entry, json={"name": "Erika Anders"}, headers=headers)
        assert changed.status_code == 200, changed.text
        log_in(client, world.owner, settings)
        assert "Erika Anders" in client.get(PAGE).text
        assert client.delete(entry, headers=headers).status_code == 204

    for kind in ("gruppe.address", "organisation.person"):
        found = told(db_session, kind)
        assert [event for event, _data in found] == ["created", "updated", "deleted"]
        assert found[1][1]["changes"] == {"name": [None, None]}
        assert not re.search("erika|geheim|anders", str(found).lower())
    page = client.get(PAGE).text
    assert "Erika" not in page and "Eintrag im Adressbuch" in page


@pytest.mark.parametrize(
    ("held", "visible"),
    [
        (("ausschuss.lesen",), True),
        (("buchhaltung.lesen", "buchhaltung.buchen"), True),
        (("buchhaltung.lesen",), False),
        (("gruppe.verwalten",), False),
    ],
)
def test_the_log_shows_the_address_book_to_whom_it_opens(
    client: TestClient,
    world: World,  # noqa: F811
    api: FakeIdp,  # noqa: F811
    db_session: Session,
    held: tuple[str, ...],
    visible: bool,
) -> None:
    membership = api_member(db_session, world.group)
    with_rights(db_session, membership, *held)

    kinds = {choice["key"] for choice in read(client, api, "/filters")["kinds"]}

    assert ("gruppe.address" in kinds) is visible
    assert read(client, api, kind="gruppe.address")["total"] == int(visible)


# --- Parts of a plan and of a meeting ------------------------------------------------------------


def test_a_new_plan_and_ticks_add_nothing_but_changes_of_the_plan_do(
    client: TestClient,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """A project created with its plan is one event; ticking off is told by the project alone."""
    db_session.expire_all()
    project = PlanningProject(group_id=world.group.id, name="Sommerfest", kind=ProjectKind.EVENT)
    db_session.add(project)
    db_session.flush()
    db_session.add(
        PlanningMilestone(
            group_id=world.group.id,
            project_id=project.id,
            name="Plakate",
            due_on=date(2027, 5, 1),
        )
    )
    db_session.commit()
    assert told(db_session, "organisation.part") == []

    created = client.post(
        f"{GROUP}/organisation/projects/{project.id}/checklists",
        json={"name": "Aufbau", "items": [{"title": "Zelt"}, {"title": "Strom"}]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    checklist = created.json()
    items = f"{GROUP}/organisation/checklists/{checklist['id']}/items"
    for title in ("Wasser", "Licht"):
        assert client.post(items, json={"title": title}, headers=headers).status_code == 201
    ticked = client.post(
        f"{GROUP}/organisation/checklist-items/{checklist['items'][0]['id']}/check",
        json={"checked": True},
        headers=headers,
    )
    assert ticked.status_code == 200, ticked.text

    found = told(db_session, "organisation.part")
    assert [event for event, _data in found] == ["created", "updated", "updated"]
    assert {data["project"] for _event, data in found} == {str(project.id)}
    assert found[1][1]["changes"] == {"items": [None, None]}
    listed = client.get(LOG_API, params={"kind": "organisation.part"}, headers=headers).json()[
        "items"
    ]
    assert {each["object_name"] for each in listed} == {"Checkliste: Aufbau (Sommerfest)"}


def test_settings_of_a_new_plan_add_nothing(
    db_session: Session,
    world: World,  # noqa: F811
) -> None:
    """Also when they are written in a second step and within a savepoint."""
    db_session.query(ObjectEvent).delete()
    project = PlanningProject(group_id=world.group.id, name="Kopie", kind=ProjectKind.EVENT)
    db_session.add(project)
    db_session.flush()
    with db_session.begin_nested():
        db_session.add(PlanningChecklist(group_id=world.group.id, project_id=project.id, name="A"))
    db_session.add(
        PlanningInfoSheet(group_id=world.group.id, project_id=project.id, intro="Willkommen")
    )
    db_session.commit()
    assert told(db_session, "organisation.part") == []

    sheet = db_session.scalars(
        select(PlanningInfoSheet).where(PlanningInfoSheet.project_id == project.id)
    ).one()
    sheet.intro = "Hallo"
    db_session.commit()
    ((event, data),) = told(db_session, "organisation.part")
    assert event == "updated" and data["changes"] == {"intro": [None, None]}


def test_switching_a_module_on_is_one_change(
    db_session: Session,
) -> None:
    """The values the module brings along are no changes of their own."""
    group = make_group(db_session, "musterhausen")
    group.enabled_modules = ["noten"]
    db_session.commit()
    db_session.query(ObjectEvent).delete()
    set_actor(db_session, make_user(db_session, "Vorstand"), group)

    switch_modules(db_session, group, {"noten", "mitglieder"})
    db_session.commit()

    assert db_session.scalar(select(func.count()).select_from(RegisterValue))
    kinds = set(db_session.scalars(select(ObjectEvent.kind)))
    assert "mitglieder.setup" not in kinds
    ((_event, data),) = told(db_session, "gruppe.settings")
    assert data["changes"] == {"enabled_modules": [[], ["mitglieder"]]}
    table = next(each for each in recorded_tables() if each.model is Group)
    assert str(table.labels_of("enabled_modules")["mitglieder"]) != "mitglieder"


def test_an_imported_account_finds_its_rows_again(db_session: Session, settings: Settings) -> None:
    """Events lead to the new rows and the new project; what was deleted before stays gone."""
    owner = make_user(db_session, "Vorstand")
    account = second_account(db_session, owner)
    group = make_group(db_session, "musterhausen")
    group.account_id = account.id
    db_session.commit()
    db_session.query(ObjectEvent).delete()
    set_actor(db_session, owner, group)
    project = make_project(db_session, group, "Sommerfest")
    rows = {
        "type": SetlistType(group_id=group.id, name="Konzert", position=0),
        "list": PlanningChecklist(group_id=group.id, project_id=project.id, name="Aufbau"),
        "gone": PlanningChecklist(group_id=group.id, project_id=project.id, name="Weg"),
    }
    db_session.add_all(rows.values())
    db_session.commit()
    rows["type"].name = "Platzkonzert"
    db_session.delete(rows["gone"])
    group.print_font = "Merriweather"
    db_session.commit()
    before = {(row.kind, row.event) for row in db_session.scalars(select(ObjectEvent))}
    archive = exported_archive(db_session, settings, account)

    new_account, _notes = import_archive(
        db_session, settings, archive, [make_user(db_session, "Import")]
    )
    db_session.commit()

    new = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    found: dict[tuple[str, str], set[object]] = {}
    projects = set()
    for row in db_session.scalars(select(ObjectEvent).where(ObjectEvent.group_id == new.id)):
        found.setdefault((row.kind, row.event), set()).add(row.object_id)
        projects.add(row.data.get("project"))
    assert set(found) == before
    kind = db_session.scalars(select(SetlistType.id).where(SetlistType.group_id == new.id)).one()
    checklist = db_session.scalars(
        select(PlanningChecklist).where(PlanningChecklist.group_id == new.id)
    ).one()
    assert found["noten.setup", "updated"] == {kind}
    assert found["gruppe.settings", "updated"] == {new.id}
    assert checklist.id in found["organisation.part", "created"]
    assert found["organisation.part", "deleted"].isdisjoint({checklist.id})
    assert projects == {None, str(checklist.project_id)}


def test_feedback_and_its_photos_stay_with_who_evaluates(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """Who may plan sees neither the feedback of others nor that a photo of it came or went."""
    project = make_project(db_session, world.group, "Sommerfest")
    feedback, _created = create_feedback(
        db_session, world.group, project, "Zu wenig Tische", world.owner
    )
    db_session.commit()
    register = PlanningCashRegister(group_id=world.group.id, project_id=project.id, name="Bar")
    db_session.add(register)
    db_session.commit()
    for name, belongs in (
        ("geheim.jpg", {"feedback_id": feedback.id}),
        ("beleg.jpg", {"cash_register_id": register.id}),
        ("plan.jpg", {}),
    ):
        db_session.add(
            PlanningAttachment(
                group_id=world.group.id,
                project_id=project.id,
                kind=AttachmentKind.DOCUMENT,
                filename=name,
                stored_name=name,
                content_type="image/jpeg",
                size_bytes=1,
                sha256="0" * 64,
                **belongs,
            )
        )
    db_session.commit()

    assert [event for event, _data in told(db_session, "organisation.feedback")] == ["created"]
    assert [data["object_type"] for _event, data in told(db_session, "organisation.part")] == [
        "attachment"
    ]
    membership = add_member(db_session, world.group, make_user(db_session, "Planer"))
    with_rights(db_session, membership, "organisation.lesen", "organisation.schreiben")
    log_in(client, db_session.get_one(User, membership.user_id), settings)
    page = client.get(PAGE).text
    assert "Foto oder Dokument" in page and "Rückmeldung" not in page
    assert "Zu wenig Tische" not in str(told(db_session, "organisation.feedback"))


def test_a_deleted_project_leaves_one_entry(
    client: TestClient,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """The history of the plan goes, who deleted it stays."""
    kept, gone = (make_project(db_session, world.group, name) for name in ("Bleibt", "Geht"))
    for project in (kept, gone):
        checklist = PlanningChecklist(group_id=world.group.id, project_id=project.id, name="Liste")
        db_session.add(checklist)
        db_session.commit()
    gone_id = str(gone.id)

    answer = client.delete(f"{GROUP}/organisation/projects/{gone_id}", headers=headers)
    assert answer.status_code == 204, answer.text

    parts = told(db_session, "organisation.part")
    assert {data["project"] for _event, data in parts} == {str(kept.id)}
    left = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == gone_id, ObjectEvent.event != "x")
    ).all()
    assert [(row.kind, row.event, row.data) for row in left] == [
        ("organisation.project", "deleted", {"name": "Geht"})
    ]
    listed = client.get(LOG_API, params={"event": "deleted"}, headers=headers).json()["items"]
    assert [each["object_name"] for each in listed] == ["Geht"]


def test_a_deleted_meeting_leaves_one_entry(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """Also the entries of its documents go."""
    meeting = make_committee_meeting(db_session, world.group)
    set_actor(db_session, world.owner, world.group)
    document = CommitteeDocument(
        group_id=world.group.id,
        meeting_id=meeting.id,
        kind=AttachmentKind.DOCUMENT,
        title="Angebot",
        filename="angebot.pdf",
        stored_name="angebot.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="0" * 64,
    )
    db_session.add(document)
    db_session.commit()
    assert [data["name"] for _event, data in told(db_session, "ausschuss.document")] == ["Angebot"]
    meeting_id, title = str(meeting.id), meeting.title

    answer = client.delete(f"{GROUP}/committee/meetings/{meeting_id}", headers=headers)
    assert answer.status_code == 204, answer.text

    assert told(db_session, "ausschuss.document") == []
    ((event, data),) = told(db_session, "ausschuss.meeting")
    assert event == "deleted" and data["title"] == title
    assert db_session.get(CommitteeMeeting, meeting_id) is None
    listed = client.get(LOG_API, params={"event": "deleted"}, headers=headers).json()["items"]
    assert [each["object_name"] for each in listed if each["object_name"]] == [title]


# --- Roles ---------------------------------------------------------------------------------------


def test_the_log_of_the_roles_is_part_of_the_list(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """Sorted, filtered and named like every other entry, with the origin of the change."""
    created = client.post(
        f"{GROUP}/roles", json={"name": "Festwart", "permissions": []}, headers=headers
    )
    assert created.status_code == 201, created.text
    add_event(db_session, world.group, "inventar.item", world.ids["inventar.item"])

    everything = client.get(LOG_API, headers=headers).json()
    assert [each["kind"] for each in everything["items"]] == ["gruppe.role", "inventar.item"]
    entry = everything["items"][0]
    assert (entry["module"], entry["event"], entry["origin"]) == (
        "gruppe",
        "role.create",
        "app",
    )
    assert "Festwart" in entry["object_name"] and entry["object_path"] == "/admin/roles"
    choices = client.get(f"{LOG_API}/filters", headers=headers).json()
    assert "role.create" in {choice["key"] for choice in choices["events"]}
    editor = next(each["key"] for each in choices["people"] if each["label"] == "Api User")
    for filters in (
        {"module": "gruppe"},
        {"event": "role.create"},
        {"origin": "app"},
        {"person": editor},
        {"starts_on": "2026-04-01"},
    ):
        found = client.get(LOG_API, params=filters, headers=headers).json()
        assert [each["kind"] for each in found["items"]] == ["gruppe.role"], filters
        assert found["total"] == 1
    log_in(client, world.owner, settings)
    page = lines(client.get(PAGE, params={"kind": "gruppe.role"}).text)
    assert "Festwart" in page and "durch Api User" in page


def test_the_log_of_the_roles_needs_its_right_and_group(
    client: TestClient,
    world: World,  # noqa: F811
    api: FakeIdp,  # noqa: F811
    db_session: Session,
) -> None:
    other = make_group(db_session, "brassband", "Brassband Musterhausen", world.group.account)
    for group in (world.group, other):
        db_session.add(
            RoleAuditEntry(
                group_id=group.id,
                actor_name=f"Person in {group.slug}",
                action="role.create",
                subject=f"Rolle in {group.slug}",
                detail_data={"permissions": ["gruppe.protokoll", "frueher.einmal"]},
            )
        )
    db_session.commit()
    membership = api_member(db_session, world.group)
    with_rights(db_session, membership)

    assert read(client, api, module="gruppe")["total"] == 0
    assert "Person in" not in str(read(client, api, "/filters"))

    owner = make_user(db_session, "Vorstand")
    create = create_role(db_session, world.group, "Besitz", ["gruppe.rollen"], Actor.of(owner))
    membership.roles.append(create)
    db_session.commit()
    found = read(client, api, kind="gruppe.role")
    assert "Rolle in beispielstadt" in {each["object_name"] for each in found["items"]}
    assert "brassband" not in str(found) + str(read(client, api, "/filters"))
    # Permissions by the name the roles show, one that no longer exists by its key
    label = next(str(each.label) for each in CORE_PERMISSIONS if each.key == LOG_READ)
    assert f"{label}, frueher.einmal" in str(found) and LOG_READ not in str(found["items"])


# --- Listener and export -------------------------------------------------------------------------


def test_nothing_is_recorded_while_the_history_is_suspended(
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """An import of an account brings its own history along."""
    with suspended(db_session):
        db_session.add(SetlistType(group_id=world.group.id, name="Aus dem Archiv", position=9))
        db_session.commit()

    assert told(db_session, "noten.setup") == []


def test_what_belongs_to_the_club_stands_with_the_group_it_was_changed_in(
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """The card index is shared, the change is not: without a group there is nowhere to tell it."""
    other = make_group(db_session, "brassband", "Brassband Musterhausen", world.group.account)
    honour = db_session.scalars(select(RegisterHonour)).first()
    assert honour is not None
    set_actor(db_session, world.owner, other)
    honour.name = "Umbenannt"
    db_session.commit()

    rows = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.kind == "mitglieder.setup")
    ).all()
    assert [row.group_id for row in rows] == [other.id]


def test_a_group_leaves_without_events(db_session: Session) -> None:
    """Deleting a group writes nothing about what goes with it."""
    group = make_group(db_session, "kurz")
    db_session.add(Address(group_id=group.id, name="Jemand"))
    db_session.commit()
    db_session.delete(group)
    db_session.commit()

    assert db_session.scalars(select(ObjectEvent)).all() == []


@pytest.mark.parametrize(
    ("held", "kinds"),
    [
        ({"gruppe.verwalten"}, {"gruppe.settings"}),
        ({"gruppe.verwalten", "ausschuss.lesen"}, {"gruppe.settings", "gruppe.address"}),
        ({"ausschuss.lesen"}, set()),
    ],
)
def test_the_export_holds_only_what_the_reader_may_see(
    db_session: Session,
    world: World,  # noqa: F811
    held: set[str],
    kinds: set[str],
) -> None:
    assert held <= set(core_export_rights()) | {"ausschuss.lesen"}
    tables = core_tables(db_session, world.group)

    kept = _restrict_core(tables, world.group, lambda right: right is None or right in held)

    rows = next(table.rows for table in kept.tables if table.name == "history")
    assert {row["kind"] for row in rows if row["kind"].startswith("gruppe.")} == kinds


# --- CSV -----------------------------------------------------------------------------------------


def rows_of(content: bytes) -> list[dict[str, str]]:
    """Reads the CSV file.

    :param content: The file.
    :return: Its rows by heading.
    """
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


def test_the_file_holds_the_filtered_list(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    world: World,  # noqa: F811
    headers: dict[str, str],
) -> None:
    """Page and API send the same rows, worded like the page; no cell becomes a formula."""
    item = world.ids["inventar.item"]
    add_event(
        db_session,
        world.group,
        "inventar.item",
        item,
        actor_name='=HYPERLINK("https://example.org")',
        data={"changes": {"name": ["<b>Alt</b> & gut", "Neu"], "manufacturer": ["Eins", "Zwei"]}},
    )
    add_event(db_session, world.group, "noten.setlist", world.ids["noten.setlist"])
    log_in(client, world.owner, settings)

    page = client.get(f"{PAGE}.csv", params={"module": "inventar"})
    sent = client.get(f"{LOG_API}.csv", params={"module": "inventar"}, headers=headers)

    assert page.status_code == sent.status_code == 200, sent.text
    assert page.content == sent.content
    assert "Aenderungsprotokoll_beispielstadt.csv" in page.headers["content-disposition"]
    assert page.headers["cache-control"] == "private, no-store"
    (row,) = rows_of(page.content)
    assert (row["Datum"], row["Uhrzeit"]) == (
        NOON.astimezone().strftime("%d.%m.%Y"),
        NOON.astimezone().strftime("%H:%M"),
    )
    assert row["Modul"] == "Inventar" and row["Ereignis"] == "Geändert"
    assert row["Person"].startswith("'=HYPERLINK")
    assert row["Einzelheiten"] == "Bezeichnung: <b>Alt</b> & gut → Neu; Hersteller: Eins → Zwei"
    assert len(rows_of(client.get(f"{PAGE}.csv").content)) == 2
    assert (
        f'href="{PAGE}.csv?module=inventar"' in client.get(PAGE, params={"module": "inventar"}).text
    )


def test_the_file_hides_what_the_page_hides(
    client: TestClient,
    settings: Settings,
    world: World,  # noqa: F811
    db_session: Session,
) -> None:
    add_event(
        db_session,
        world.group,
        "mitglieder.person",
        world.ids["mitglieder.person"],
        data={"fees": ["12,00", "815,00"]},
    )
    membership = api_member(db_session, world.group)
    with_rights(db_session, membership, "mitglieder.lesen", "mitglieder.bearbeiten")
    log_in(client, db_session.get_one(User, membership.user_id), settings)

    content = client.get(f"{PAGE}.csv").content

    assert b"815" not in content
    assert not {row["Modul"] for row in rows_of(content)} & {"Buchhaltung", "Ausschuss"}
    assert len(rows_of(content)) == read_total(client)


def read_total(client: TestClient) -> int:
    """Reads the number of hits off the page.

    :param client: Signed-in client.
    :return: The number.
    """
    found = re.search(r"(\d+) Änderung", client.get(PAGE).text)
    assert found is not None
    return int(found[1])


def test_the_file_is_limited_and_the_page_says_so(
    client: TestClient,
    settings: Settings,
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the newest entries, and nobody has to guess that some are missing."""
    monkeypatch.setattr("tutti.history.log_view.MAX_ROWS", 5)
    monkeypatch.setattr("tutti.admin.change_log_routes.MAX_ROWS", 5)
    log_in(client, world.owner, settings)

    assert len(rows_of(client.get(f"{PAGE}.csv").content)) == 5
    assert "enthält die neuesten 5 Änderungen" in client.get(PAGE).text
    assert "enthält die neuesten" not in client.get(PAGE, params={"module": "noten"}).text
