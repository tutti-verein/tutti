# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for stored texts under an English interface (#559, #581).

The interface follows ``tutti_language`` or ``Accept-Language``. The history of an item stores
keys and raw values (#581, #586), the hint lines of setlists a German template; pages
show them in the language of the reader, also older entries with German labels. The inventory
export, whose columns the import reads again, stays German. The tests use English requests and
look at what was stored, shown or downloaded. Data is invented.
"""

import csv
import io
from datetime import date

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
from tests.helpers import HTMX, log_in
from tests.test_inventar_export import fill_inventory, import_actions
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.role_admin import (
    Actor,
    create_role,
    list_roles,
    log_action_label,
    recent_log,
    set_member_roles,
    update_role,
)
from tutti.history.anonymous import ANONYMOUS
from tutti.history.service import record_event
from tutti.i18n import reset_language, set_language
from tutti.loans.service import record_loan
from tutti.models import Group, ObjectEvent, Role, RoleAuditEntry, User
from tutti.modules.inventar.counts import (
    EntryValues,
    check_entry,
    finish_count,
    retire_missing,
    start_count,
)
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import retire_item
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
        select(ObjectEvent)
        .where(ObjectEvent.object_id == item.id, ObjectEvent.event == "maintenance_added")
        .order_by(ObjectEvent.seq)
    ).all()
    assert len(events) == 1
    assert events[0].data["kind"] == "repair"
    assert events[0].data["status"] == "open"
    assert events[0].data["cost"] == "180.00"
    assert events[0].data["description"] == "Zug verbogen"
    english = client.get(f"{MAINTENANCE}/{item.id}/history", headers=ENGLISH | HTMX).text
    assert "Repair: Zug verbogen · Open" in english
    assert "€180.00" in english
    german = client.get(f"{MAINTENANCE}/{item.id}/history", headers=GERMAN | HTMX).text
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

    english = client.get(f"{MAINTENANCE}/{item.id}/history", headers=ENGLISH | HTMX).text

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

    # Values, no text with a German frame since #586
    assert entry.detail is None
    assert entry.detail_data == {"roles": ["Mitglied", "Vorstand"]}
    assert "Roles: Member, Board" in page


def test_role_log_shows_action_labels_instead_of_keys(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The log page names ``role.create`` and ``member.roles`` in the reader's language (#647)."""
    erika = make_user(db_session, "Erika")
    membership = add_member(db_session, group, erika, Role.MEMBER)
    roles = {role.key: role.id for role in list_roles(db_session, group)}
    create_role(db_session, group, "Dirigent", ["noten.lesen"], Actor.of(keeper))
    set_member_roles(db_session, group, membership, [roles["board"]], Actor.of(keeper))
    db_session.commit()

    german = client.get("/g/stadt/admin/roles/log", headers=GERMAN).text
    english = client.get("/g/stadt/admin/roles/log", headers=ENGLISH).text

    assert "Rolle angelegt" in german and "Rollen geändert" in german
    assert "Role created" in english and "Roles changed" in english
    for page in (german, english):
        assert "role.create" not in page
        assert "member.roles" not in page


def test_unknown_role_log_action_falls_back_to_the_key() -> None:
    """An action without a label (old or future entry) is shown as stored (#647)."""
    assert log_action_label("role.archive") == "role.archive"
    assert log_action_label("member.remove") == "Mitglied entfernt"


def test_role_names_with_separators_stay_whole_in_the_log(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A role named ``Dirigent, Stv.`` is one name in the English log, not two roles (#586)."""
    erika = make_user(db_session, "Erika")
    membership = add_member(db_session, group, erika, Role.MEMBER)
    odd = create_role(db_session, group, "Dirigent, Stv.; Probe", ["noten.lesen"], Actor.of(keeper))
    roles = {role.key: role.id for role in list_roles(db_session, group)}
    set_member_roles(db_session, group, membership, [odd.id, roles["board"]], Actor.of(keeper))
    update_role(db_session, group, odd, "Dirigent, Stv.; Probe", ["noten.lesen"], Actor.of(keeper))
    db_session.commit()

    english = client.get("/g/stadt/admin/roles/log", headers=ENGLISH).text
    german = client.get("/g/stadt/admin/roles/log", headers=GERMAN).text

    assert "Roles: Dirigent, Stv.; Probe, Board" in english
    assert "Rollen: Dirigent, Stv.; Probe, Vorstand" in german
    assert "unchanged" in english


def test_old_role_log_entry_with_german_text_still_reads_in_english(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An entry written before #586 has the German text and no values; it is translated."""
    db_session.add(
        RoleAuditEntry(
            group_id=group.id,
            actor_name="Iris",
            action="member.roles",
            subject="Erika",
            detail="Rollen: Mitglied, Vorstand",
        )
    )
    db_session.commit()

    page = client.get("/g/stadt/admin/roles/log", headers=ENGLISH).text

    assert "Roles: Member, Board" in page


def test_anonymised_recipient_is_stored_as_key_and_shown_in_the_language(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Retiring an item stores the key; the history page names it in each language (#586)."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
        returned_on=date(2026, 1, 20),
    )
    retire_item(db_session, item, date(2026, 3, 1), None)
    db_session.commit()

    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == item.id, ObjectEvent.event == "loaned")
    ).one()
    english = client.get(f"{MAINTENANCE}/{item.id}/history", headers=ENGLISH | HTMX).text
    german = client.get(f"{MAINTENANCE}/{item.id}/history", headers=GERMAN | HTMX).text

    assert event.data["recipient_name"] == ANONYMOUS == "anonymised"
    assert "Erika Muster" not in english
    assert "To Anonymized" in english
    assert "An Anonymisiert" in german


def test_stocktaking_unit_and_missing_reason_follow_the_language_of_the_reader(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A count with the default unit reads ``pcs`` and a missing item's reason is written (#586)."""
    stock = make_inventory_item(db_session, group, "Notenständer", quantity=5, area="office")
    lost = make_inventory_item(db_session, group, "Tuba", number="I-1")
    count = start_count(db_session, group, None, None, None)
    for entry in count.entries:
        values = EntryValues(3 if entry.item_id == stock.id else 0)
        check_entry(db_session, entry, values, None)
    db_session.flush()
    finish_count(db_session, count, None)
    retire_missing(db_session, count)
    db_session.commit()

    counted = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == stock.id, ObjectEvent.event == "counted")
    ).one()
    english = client.get(
        f"/g/stadt/inventory/office-supplies/{stock.id}/history", headers=ENGLISH | HTMX
    ).text
    german = client.get(
        f"/g/stadt/inventory/office-supplies/{stock.id}/history", headers=GERMAN | HTMX
    ).text
    detail_en = client.get(f"{MAINTENANCE}/{lost.id}", headers=ENGLISH).text
    detail_de = client.get(f"{MAINTENANCE}/{lost.id}", headers=GERMAN).text

    assert counted.data["unit"] == "Stück"
    assert "3 of 5 pcs" in english
    assert "3 von 5 Stück" in german
    day = date.fromisoformat(db_session.refresh(lost) or lost.retired_reason.split(":")[1])
    assert lost.retired_reason == f"inventory-count:{day.isoformat()}"
    assert "Not found at stocktaking on" in detail_en
    assert "Bei der Inventur am" in detail_de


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


@pytest.mark.parametrize(("headers", "word"), [(ENGLISH, "Anonymized"), (GERMAN, "Anonymisiert")])
def test_templates_name_an_anonymised_recipient_instead_of_the_key(
    client: TestClient, db_session: Session, group: Group, keeper: User, headers: dict, word: str
) -> None:
    """The loan block of an item and the list of people write the word, never the key (#586)."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient=ANONYMOUS,
        membership_id=None,
        issued_on=date(2026, 1, 1),
        returned_on=date(2026, 1, 20),
    )
    db_session.commit()

    detail = client.get(f"{MAINTENANCE}/{item.id}", headers=headers).text

    assert word in detail
    assert "anonymised" not in detail
