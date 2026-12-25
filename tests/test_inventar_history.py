# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the history of inventory items (#225): automatic events, web part and API.

The events come from the ``before_flush`` listener of ``tutti.modules.inventar.history``, so the
tests change items through the service functions and read ``object_events``; the web and API
tests check the part "Verlauf", corrections and who may see or extend the history.
"""

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, list_values, make_group, make_inventory_item, make_user
from tests.helpers import HTMX, log_in
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.history.service import ANONYMOUS, events_page, record_event
from tutti.loans.service import record_loan
from tutti.models import (
    Group,
    InventoryItem,
    ItemCondition,
    Loan,
    ObjectEvent,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.access import READ, WRITE
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import (
    ItemValues,
    create_category,
    delete_item,
    restore_item,
    retire_item,
    update_item,
)
from tutti.modules.inventar.sharing import move_item, set_grant

WEB = "/g/beispiel/inventory/instruments"
API = "/api/v1/g/beispiel/inventory/items"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel", "Beispielstadt")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    return group


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The first group.
    :return: The second group.
    """
    youth = make_group(db_session, "jugend", "Jugend Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    db_session.commit()
    return youth


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart: a member whose only extra role is the inventory role.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Ida Inventarwart")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("inventar",))
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``inventar.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def events_of(db: Session, item_id: uuid.UUID, event: str | None = None) -> list[ObjectEvent]:
    """Reads the stored events of an item, oldest first.

    :param db: Database session of the test.
    :param item_id: Id of the item.
    :param event: Only this event, all by default.
    :return: The events.
    """
    query = select(ObjectEvent).where(
        ObjectEvent.kind == ITEM_KIND, ObjectEvent.object_id == item_id
    )
    if event is not None:
        query = query.where(ObjectEvent.event == event)
    return list(db.scalars(query.order_by(ObjectEvent.seq)))


def values_of(item: InventoryItem, **changes: object) -> ItemValues:
    """Builds the form values that keep an item as it is, apart from the given changes.

    :param item: The item.
    :param changes: Values that differ.
    :return: Values for ``update_item``.
    """
    base = ItemValues(
        name=item.name,
        number=item.number,
        category_id=item.category_id,
        quantity=item.quantity,
        unit=item.unit,
        condition=item.condition,
        location=item.location,
        details=dict(item.details),
    )
    return ItemValues(**{**base.__dict__, **changes})


# --- automatic events -------------------------------------------------------------------------


def test_creating_an_item_records_created_with_name_and_number(
    db_session: Session, group: Group
) -> None:
    """A new item gets one ``created`` event that names the item and its number."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0042")

    events = events_of(db_session, item.id)

    assert [entry.event for entry in events] == ["created"]
    assert events[0].group_id == group.id
    assert events[0].data["name"] == "Tuba"
    assert events[0].data["number"] == "IN-0042"


def test_changing_location_and_condition_records_updated_and_unchanged_save_nothing(
    db_session: Session, group: Group
) -> None:
    """Location and condition show old and new value (condition in German); a repeat is silent."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Probenraum")

    update_item(
        db_session,
        item,
        values_of(item, location="Probenraum", condition=ItemCondition.NEEDS_REPAIR),
    )
    db_session.commit()
    updated = events_of(db_session, item.id, "updated")
    update_item(db_session, item, values_of(item))
    db_session.commit()

    assert len(updated) == 1
    assert updated[0].data["changes"] == {
        "location": [None, "Probenraum"],
        "condition": [None, "needs_repair"],
    }
    assert len(events_of(db_session, item.id, "updated")) == 1


def test_changing_details_and_category_records_keys_and_category_names(
    db_session: Session, group: Group
) -> None:
    """An extra field shows as ``details.<key>``, the category by its name, not its id."""
    item = make_inventory_item(db_session, group, "Trompete", details={"tuning": "B"})
    brass = create_category(db_session, group, "instrument", "Blech")
    db_session.commit()

    update_item(db_session, item, values_of(item, details={"tuning": "C"}, category_id=brass.id))
    db_session.commit()

    changes = events_of(db_session, item.id, "updated")[0].data["changes"]
    assert changes == {"details.tuning": ["B", "C"], "category": [None, "Blech"]}


def test_retiring_and_restoring_record_retired_with_reason_and_restored(
    db_session: Session, group: Group
) -> None:
    """Retiring writes ``retired`` with the reason, taking it back writes ``restored``."""
    item = make_inventory_item(db_session, group, "Tuba")

    retire_item(db_session, item, date(2026, 3, 1), "irreparabel")
    db_session.commit()
    restore_item(db_session, item)
    db_session.commit()

    names = [entry.event for entry in events_of(db_session, item.id)]
    retired = events_of(db_session, item.id, "retired")[0]
    assert names == ["created", "retired", "restored"]
    assert retired.data["reason"] == "irreparabel"


def test_deleting_an_item_records_deleted_and_history_stays_readable(
    db_session: Session, group: Group
) -> None:
    """After deleting the item its events, including ``deleted`` with the name, remain."""
    item = make_inventory_item(db_session, group, "Versehen", number="IN-0099")
    item_id = item.id

    delete_item(db_session, item)
    db_session.commit()

    page = events_page(db_session, group.id, ITEM_KIND, item_id)
    assert db_session.get(InventoryItem, item_id) is None
    assert [entry.event for entry in page.events] == ["deleted", "created"]
    assert page.events[0].data["name"] == "Versehen"
    assert page.events[0].data["number"] == "IN-0099"


def test_moving_an_item_records_moved_and_takes_the_history_along(
    db_session: Session, group: Group, youth: Group
) -> None:
    """``moved`` is recorded and all earlier events belong to the new group afterwards."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Probenraum")
    update_item(db_session, item, values_of(item, location="Probenraum"))
    db_session.commit()

    move_item(db_session, group, item, youth)
    db_session.commit()

    new_page = events_page(db_session, youth.id, ITEM_KIND, item.id)
    old_page = events_page(db_session, group.id, ITEM_KIND, item.id)
    assert [entry.event for entry in new_page.events] == ["moved", "updated", "created"]
    assert new_page.events[0].data == {"from": "Beispielstadt", "to": "Jugend Beispielstadt"}
    assert old_page.total == 0


def test_moving_an_item_takes_its_loans_to_the_new_group(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Open and returned loans of the item belong to the new group after ``move_item``."""
    item = make_inventory_item(db_session, group, "Tuba")
    for issued_on, returned_on in ((date(2026, 1, 1), date(2026, 1, 20)), (date(2026, 2, 1), None)):
        record_loan(
            db_session,
            group_id=group.id,
            kind=ITEM_KIND,
            object_id=item.id,
            recipient="Erika Muster",
            membership_id=None,
            issued_on=issued_on,
            returned_on=returned_on,
        )
    other = make_inventory_item(db_session, group, "Posaune")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=other.id,
        recipient="Hans Beispiel",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.commit()

    move_item(db_session, group, item, youth)
    db_session.commit()

    db_session.expire_all()
    moved = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).all()
    assert len(moved) == 2
    assert {loan.group_id for loan in moved} == {youth.id}
    stays = db_session.scalars(select(Loan).where(Loan.object_id == other.id)).one()
    assert stays.group_id == group.id


def test_retiring_a_returned_item_removes_the_name_from_the_loaned_event(
    db_session: Session, group: Group
) -> None:
    """After the return, retiring replaces the free-text name in loan and ``loaned`` event."""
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
    db_session.commit()

    retire_item(db_session, item, date(2026, 3, 1), None)
    db_session.commit()

    db_session.expire_all()
    assert db_session.scalars(select(Loan)).one().recipient_name == ANONYMOUS
    for event in events_of(db_session, item.id, "loaned"):
        assert event.data["recipient_name"] == ANONYMOUS


def test_deleting_an_item_removes_the_name_from_the_loaned_event(
    db_session: Session, group: Group
) -> None:
    """Deleting removes the loans and anonymises the name in the ``loaned`` event."""
    item = make_inventory_item(db_session, group, "Tuba")
    item_id = item.id
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item_id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
        returned_on=date(2026, 2, 1),
    )
    db_session.commit()

    delete_item(db_session, item)
    db_session.commit()

    assert db_session.scalars(select(Loan)).all() == []
    loaned = events_of(db_session, item_id, "loaned")
    assert len(loaned) == 1
    assert loaned[0].data["recipient_name"] == ANONYMOUS


@pytest.mark.parametrize("with_target_category", [True, False])
def test_moving_an_item_records_the_category_change_by_name(
    db_session: Session, group: Group, youth: Group, with_target_category: bool
) -> None:
    """``move_item`` sets only the relationship; ``updated`` still names old and new category.

    With a category of the new group the change ends at its name, without one at ``None``.
    """
    brass = create_category(db_session, group, "instrument", "Blech")
    youth_brass = create_category(db_session, youth, "instrument", "Jugend-Blech")
    db_session.commit()
    item = make_inventory_item(db_session, group, "Tuba")
    update_item(db_session, item, values_of(item, category_id=brass.id))
    db_session.commit()

    target_id = youth_brass.id if with_target_category else None
    move_item(db_session, group, item, youth, category_id=target_id)
    db_session.commit()

    updated = events_of(db_session, item.id, "updated")[-1]
    expected = "Jugend-Blech" if with_target_category else None
    assert updated.group_id == youth.id
    assert updated.data["changes"]["category"] == ["Blech", expected]


# --- web --------------------------------------------------------------------------------------


def test_web_history_part_renders_for_the_inventarwart(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The part "Verlauf" answers 200 and lists the ``created`` event as "Angelegt"."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/{item.id}/history", headers=HTMX)

    assert response.status_code == 200
    assert "Angelegt" in response.text


def test_web_history_shows_costs_the_german_way_with_one_arrow(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Costs entered in the form read ``– → 1299,00 €``, stored values stay decimal text (#327)."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0001")
    log_in(client, keeper, settings)

    client.post(
        f"{WEB}/{item.id}/edit",
        data={
            "name": "Tuba",
            "number": "IN-0001",
            "quantity": "1",
            "purchase_cost": "1299.00",
            "replacement_value": "1500",
        },
    )
    response = client.get(f"{WEB}/{item.id}/history", params={"event": "updated"}, headers=HTMX)

    assert events_of(db_session, item.id, "updated")[0].data["changes"] == {
        "replacement_value": [None, "1500.00"],
        "purchase_cost": [None, "1299.00"],
    }
    assert "<li>Kosten: – → 1299,00 €</li>" in response.text
    assert "<li>Wiederbeschaffungswert: – → 1500,00 €</li>" in response.text


def test_web_history_is_forbidden_without_inventar_schreiben(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """A member who may not write in the inventory gets 403 for reading and correcting."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, member, settings)

    read = client.get(f"{WEB}/{item.id}/history", headers=HTMX)
    write = client.post(f"{WEB}/{item.id}/history", data={"note": "x"})

    assert (read.status_code, write.status_code) == (403, 403)
    assert [entry.event for entry in events_of(db_session, item.id)] == ["created"]


def test_web_history_is_hidden_from_non_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Someone outside the group gets 404, as if the group did not exist."""
    item = make_inventory_item(db_session, group, "Tuba")
    outsider = make_user(db_session, "Fritz Fremd")
    log_in(client, outsider, settings)

    response = client.get(f"{WEB}/{item.id}/history", headers=HTMX)

    assert response.status_code == 404


def test_web_history_of_a_shared_item_is_404_and_detail_has_no_placeholder(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
) -> None:
    """A group that sees the item through a grant neither reads the history nor sees its place."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    jana = make_user(db_session, "Jana")
    add_member(db_session, youth, jana, Role.EDITOR)
    log_in(client, jana, settings)
    youth_item = f"/g/jugend/inventory/instruments/{item.id}"

    history = client.get(f"{youth_item}/history", headers=HTMX)
    correction = client.post(f"{youth_item}/history", data={"note": "x"})
    detail = client.get(youth_item)

    assert (history.status_code, correction.status_code) == (404, 404)
    assert detail.status_code == 200
    assert 'id="verlauf"' not in detail.text


def test_web_detail_shows_the_placeholder_to_the_inventarwart_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The detail page of an own item carries ``id="verlauf"`` only with ``inventar.schreiben``.

    The reader holds only ``inventar.lesen``: a plain member has no inventory right at all and
    gets 403 for the detail page itself.
    """
    item = make_inventory_item(db_session, group, "Tuba")
    reader = member_with(db_session, group, [READ], "Rita Leserin")
    log_in(client, keeper, settings)
    with_right = client.get(f"{WEB}/{item.id}")
    log_in(client, reader, settings)
    without_right = client.get(f"{WEB}/{item.id}")

    assert 'id="verlauf"' in with_right.text
    assert without_right.status_code == 200
    assert 'id="verlauf"' not in without_right.text


def test_web_correction_adds_an_event_and_redirects_to_the_history(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """POST with a note stores a ``correction`` and redirects to the item at ``#verlauf``."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/{item.id}/history", data={"note": "Beleg nachgereicht"}, follow_redirects=False
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{WEB}/{item.id}#verlauf"
    correction = events_of(db_session, item.id, "correction")
    assert [entry.note for entry in correction] == ["Beleg nachgereicht"]


# --- API --------------------------------------------------------------------------------------


def test_api_lists_the_created_event(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """GET events returns the page with the ``created`` event of the item."""
    item = make_inventory_item(db_session, group, "Tuba")

    body = client.get(f"{API}/{item.id}/events", headers=auth(idp, keeper)).json()

    assert (body["total"], body["page"], body["per_page"]) == (1, 1, 50)
    assert body["items"][0]["event"] == "created"
    assert body["items"][0]["data"]["name"] == "Tuba"


def test_api_correction_returns_201_and_is_stored(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """POST events creates a ``correction`` with the note and answers 201."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{API}/{item.id}/events", json={"note": "Zustand geprüft"}, headers=auth(idp, keeper)
    )

    assert response.status_code == 201
    assert response.json()["event"] == "correction"
    assert response.json()["note"] == "Zustand geprüft"
    assert [entry.note for entry in events_of(db_session, item.id, "correction")] == [
        "Zustand geprüft"
    ]


@pytest.mark.parametrize("note", ["", "   "])
def test_api_correction_with_blank_note_is_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    note: str,
) -> None:
    """An empty or blank note is refused and nothing is stored."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{API}/{item.id}/events", json={"note": note}, headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    assert events_of(db_session, item.id, "correction") == []


def test_api_item_of_another_group_is_404(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
) -> None:
    """An item of another group answers 404 for reading and correcting."""
    foreign = make_inventory_item(db_session, youth, "Posaune")

    read = client.get(f"{API}/{foreign.id}/events", headers=auth(idp, keeper))
    write = client.post(f"{API}/{foreign.id}/events", json={"note": "x"}, headers=auth(idp, keeper))

    assert (read.status_code, write.status_code) == (404, 404)
    assert events_of(db_session, foreign.id, "correction") == []


def test_api_without_inventar_schreiben_is_403(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    """A member without ``inventar.schreiben`` may neither read nor extend the history."""
    item = make_inventory_item(db_session, group, "Tuba")

    read = client.get(f"{API}/{item.id}/events", headers=auth(idp, member))
    write = client.post(f"{API}/{item.id}/events", json={"note": "x"}, headers=auth(idp, member))

    assert (read.status_code, write.status_code) == (403, 403)


def test_api_history_of_a_shared_item_is_404_for_the_receiving_group(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, youth: Group
) -> None:
    """A group that sees the item through a grant at level write gets 404, also with the right.

    The user of the receiving group holds ``inventar.schreiben`` there; only the primary group
    keeps the history, and no correction is stored.
    """
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    jana = member_with(db_session, youth, [READ, WRITE], "Jana Jugend")
    youth_api = f"/api/v1/g/jugend/inventory/items/{item.id}/events"

    read = client.get(youth_api, headers=auth(idp, jana))
    write = client.post(youth_api, json={"note": "x"}, headers=auth(idp, jana))

    assert (read.status_code, write.status_code) == (404, 404)
    assert events_of(db_session, item.id, "correction") == []


def test_api_keeps_german_labels_and_amounts_for_any_language(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Keys of new events and German texts of old ones both come out as before #581."""
    item = make_inventory_item(db_session, group, "Tuba")
    for data in (
        {"kind": "repair", "status": "done", "description": "Neu", "cost": "180.00"},
        {"kind": "Reparatur", "status": "Erledigt", "description": "Alt", "cost": "180,00 €"},
    ):
        record_event(
            db_session,
            group_id=group.id,
            kind=ITEM_KIND,
            object_id=item.id,
            event="maintenance_added",
            data=data,
        )
    db_session.commit()

    body = client.get(
        f"{API}/{item.id}/events",
        params={"event": "maintenance_added"},
        headers={**auth(idp, keeper), "Accept-Language": "en"},
    ).json()

    shown = {entry["data"]["description"]: entry for entry in body["items"]}
    for description in ("Neu", "Alt"):
        data = shown[description]["data"]
        assert (data["kind"], data["status"], data["cost"]) == ("Reparatur", "Erledigt", "180,00 €")
        assert shown[description]["label"] == "Maintenance added"


def record_item_events(
    db: Session, group: Group, item: InventoryItem, event: str, *datas: dict[str, object]
) -> None:
    """Stores events of an item directly, as older versions or an account import wrote them.

    :param db: Database session of the test.
    :param group: Group of the item.
    :param item: The item.
    :param event: Stored event.
    :param datas: Details of one event each, in this order.
    """
    for data in datas:
        record_event(
            db, group_id=group.id, kind=ITEM_KIND, object_id=item.id, event=event, data=data
        )
    db.commit()


@pytest.mark.parametrize(
    ("event", "old", "new", "expected"),
    [
        (
            "counted",
            {"scope": "Instrumente · Probenraum", "result": "3 von 5 Stück", "condition": "Gut"},
            {
                "area": "instrument",
                "location": "Probenraum",
                "counted": 3,
                "expected": 5,
                "unit": "Stück",
                "single": False,
                "condition": "good",
            },
            {"scope": "Instrumente · Probenraum", "result": "3 von 5 Stück", "condition": "Gut"},
        ),
        (
            "updated",
            {"changes": {"condition": ["Gut", "Defekt"]}},
            {"changes": {"condition": ["good", "defective"]}},
            {"changes": {"condition": ["Gut", "Defekt"]}},
        ),
        (
            "confirmed",
            {"issued_on": "2026-12-01", "terms": "Instrumente"},
            {"issued_on": "2026-12-01", "terms": "inventar.instrument"},
            {"terms": "Instrumente"},
        ),
    ],
)
def test_api_names_counted_condition_and_terms_in_german_for_old_and_new_events(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    event: str,
    old: dict[str, object],
    new: dict[str, object],
    expected: dict[str, object],
) -> None:
    """German texts of old events and keys of new ones both come out German, in any language."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_item_events(db_session, group, item, event, old, new)

    body = client.get(
        f"{API}/{item.id}/events",
        params={"event": event},
        headers={**auth(idp, keeper), "Accept-Language": "en"},
    ).json()

    newest, oldest = body["items"]
    for entry in (newest, oldest):
        assert {key: entry["data"][key] for key in expected} == expected
    if event == "counted":
        # Raw values of new events come as additional fields
        assert {key: newest["data"][key] for key in ("area", "counted", "single")} == {
            "area": "instrument",
            "counted": 3,
            "single": False,
        }


@pytest.mark.parametrize(
    "data",
    [
        {"area": ["instrument"], "location": {"room": 1}, "counted": 1, "expected": 1},
        {"area": {"key": "instrument"}, "single": True, "counted": 1, "expected": 1},
        {"scope": ["Instrumente"], "result": {"text": "fehlt"}},
    ],
)
def test_counted_events_with_values_that_are_no_text_still_show(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    data: dict[str, object],
) -> None:
    """An imported history may hold lists or objects for area and scope: page and API answer 200."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_item_events(db_session, group, item, "counted", data)
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/{item.id}/history", params={"event": "counted"}, headers=HTMX)
    api = client.get(
        f"{API}/{item.id}/events", params={"event": "counted"}, headers=auth(idp, keeper)
    )

    assert (page.status_code, api.status_code) == (200, 200)
    assert api.json()["items"][0]["data"]["area" if "area" in data else "scope"] == (
        data.get("area", data.get("scope"))
    )
