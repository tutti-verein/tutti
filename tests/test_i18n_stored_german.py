# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for stored texts under an English interface (#559, #581).

The interface follows ``tutti_language`` or ``Accept-Language``. The history of an item stores
keys and raw values (#581), the role log and the hint lines of setlists German templates; pages
show them in the language of the reader, also older entries with German labels. The inventory
export, whose columns the import reads again, stays German. The tests use English requests and
look at what was stored, shown or downloaded. Data is invented.
"""

import csv
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_heading_entry,
    add_member,
    make_group,
    make_inventory_item,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.test_inventar_export import fill_inventory, import_actions
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.role_admin import Actor, list_roles, recent_log, set_member_roles
from tutti.history.service import record_event
from tutti.i18n import reset_language, set_language
from tutti.models import Group, ObjectEvent, Role, User
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.noten.setlists.hints import PENDING_PREFIX

ENGLISH = {"Accept-Language": "en"}
GERMAN = {"Accept-Language": "de"}
EXPORT = "/g/stadt/inventory/export"
MAINTENANCE = "/g/stadt/inventory/instruments"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``stadt`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of the group.

    :param client: Test client.
    :param settings: App settings.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def test_maintenance_event_stores_keys_and_each_reader_sees_their_language(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A repair added in English keeps keys and decimal cost; the page translates them (#581)."""
    item = make_inventory_item(db_session, group, "Tuba")
    form = {
        "kind": "repair",
        "status": "open",
        "description": "Zug verbogen",
        "reported_on": today().isoformat(),
        "cost": "180,00",
    }

    response = client.post(
        f"{MAINTENANCE}/{item.id}/maintenance", data=form, headers=ENGLISH, follow_redirects=False
    )

    assert response.status_code == 303
    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == item.id, ObjectEvent.event == "maintenance_added"
        )
    ).all()
    assert len(events) == 1
    assert events[0].data["kind"] == "repair"
    assert events[0].data["status"] == "open"
    assert events[0].data["cost"] == "180.00"
    assert events[0].data["description"] == "Zug verbogen"
    english = client.get(f"{MAINTENANCE}/{item.id}/history", headers=ENGLISH).text
    assert "Repair: Zug verbogen · Open" in english
    assert "€180.00" in english
    german = client.get(f"{MAINTENANCE}/{item.id}/history", headers=GERMAN).text
    assert "Reparatur: Zug verbogen · Offen" in german
    assert "180,00 €" in german


def test_old_history_event_with_german_texts_reads_in_english(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An event stored before #581 with German labels and amount shows English labels."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_event(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        event="maintenance_added",
        data={
            "kind": "Prüfung",
            "status": "Erledigt",
            "description": "TÜV-Plakette",
            "cost": "45,50 €",
        },
    )
    db_session.commit()

    english = client.get(f"{MAINTENANCE}/{item.id}/history", headers=ENGLISH).text

    assert "Inspection: TÜV-Plakette · Done" in english
    assert "€45.50" in english


def test_role_log_is_stored_german_and_read_in_english(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A role change made in English stores ``Rollen: …``; the log page shows English."""
    erika = make_user(db_session, "Erika")
    membership = add_member(db_session, group, erika, Role.MEMBER)
    roles = {role.key: role.id for role in list_roles(db_session, group)}
    token = set_language("en")
    try:
        set_member_roles(
            db_session, group, membership, [roles["board"], roles["member"]], Actor.of(keeper)
        )
    finally:
        reset_language(token)
    db_session.commit()

    entry = recent_log(db_session, group)[0]
    page = client.get("/g/stadt/admin/roles/log", headers=ENGLISH).text

    assert entry.detail == "Rollen: Mitglied, Vorstand"
    assert "Roles: Member, Board" in page


def test_forscore_hint_line_is_stored_german_and_read_in_english(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A hint line keeps its German prefix in the setlist; the page shows it in English."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    add_heading_entry(db_session, setlist, f"{PENDING_PREFIX}Beispielmarsch")

    english = client.get(f"/g/stadt/setlists/{setlist.id}", headers=ENGLISH).text
    german = client.get(f"/g/stadt/setlists/{setlist.id}", headers=GERMAN).text

    assert "Not imported yet: Beispielmarsch" in english
    assert "Noch nicht importiert: Beispielmarsch" in german


def test_english_export_has_german_columns_and_goes_back_through_the_import(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A CSV downloaded in English keeps German heads, areas and conditions and re-imports."""
    fill_inventory(db_session, group)

    response = client.get(EXPORT, params={"format": "csv"}, headers=ENGLISH)

    text = response.content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert text.splitlines()[0].startswith("Inventarnummer;Bereich;Kategorie;Bezeichnung;")
    by_name = {row["Bezeichnung"]: row for row in rows}
    assert by_name["Tuba"]["Bereich"] == "Instrumente"
    assert by_name["Jacke"]["Bereich"] == "Bekleidung"
    report = import_actions(db_session, group, "inventar.csv", response.content)
    assert len(report.items) == 4
    assert report.count("unchanged") == 4
    assert report.errors == 0
