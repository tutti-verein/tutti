# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of sets of inventory items, a main item with its parts (#211).

The first part calls ``tutti.modules.inventar.sets``, ``service`` and ``sharing.move_item``
directly against the test database: the rules for adding a part, the history of both items,
deleting and moving. The second part covers the web: the routes ``/parts`` and ``/leave-set``
with their rights, issuing and taking back with all parts through the core forms of the loans
and the detail page. The third part checks the JSON routes (``parent_id``, ``part_ids``,
``with_parts``). Groups and people are invented (Beispielstadt, Musterhausen).
"""

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    Loan,
    ObjectEvent,
    RecipientKind,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.service import (
    InventoryConflict,
    InventoryError,
    ItemValues,
    create_category,
    delete_item,
    retire_item,
    update_item,
)
from tutti.modules.inventar.sets import (
    add_part,
    add_part_by_number,
    remove_part,
    set_parent,
    visible_part_ids,
)
from tutti.modules.inventar.sharing import move_item, set_grant

KIND = "inventar.item"
WEB = "/g/stadt"
API = "/api/v1/g/stadt/inventory"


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


@pytest.fixture
def group(db_session: Session) -> Group:
    """The primary group of the items, with the module Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group ``stadt``.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """A second group of the same account with the inventory switched on.

    :param db_session: Database session of the test.
    :param group: The primary group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def brass(db_session: Session, group: Group) -> Group:
    """A third group of the same account, the target of a move.

    :param db_session: Database session of the test.
    :param group: The primary group, which fixes the account.
    :return: The group ``blaeser``.
    """
    return make_group(db_session, "blaeser", "Brassband Beispielstadt", account=group.account)


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every right of the group.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def youth_keeper(db_session: Session, youth: Group) -> User:
    """A member of the partner group with every right of that group.

    :param db_session: Database session of the test.
    :param youth: The partner group.
    :return: The user.
    """
    user = make_user(db_session, "Jonas")
    add_member(db_session, youth, user, Role.EDITOR)
    return user


@pytest.fixture
def reader(db_session: Session, group: Group) -> User:
    """A member who may only read the inventory, without ``inventar.schreiben``.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name="Nur lesen")
    role.permissions = [RolePermission(permission="inventar.lesen")]
    db_session.add(role)
    user = make_user(db_session, "Lena")
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles = [role]
    db_session.commit()
    return user


@pytest.fixture
def main(db_session: Session, group: Group) -> InventoryItem:
    """The main item, a single instrument.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The item ``IN-1 Tenorhorn``.
    """
    return make_inventory_item(db_session, group, "Tenorhorn", number="IN-1")


@pytest.fixture
def case(db_session: Session, group: Group) -> InventoryItem:
    """A free single item that becomes a part.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The item ``IN-2 Koffer``.
    """
    return make_inventory_item(db_session, group, "Koffer", number="IN-2")


@pytest.fixture
def mouthpiece(db_session: Session, group: Group) -> InventoryItem:
    """A second free single item that becomes a part.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The item ``IN-3 Mundstück``.
    """
    return make_inventory_item(db_session, group, "Mundstück", number="IN-3")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def join(db: Session, parent: InventoryItem, *parts: InventoryItem) -> None:
    """Puts items into the set of a main item and commits.

    :param db: Database session.
    :param parent: The main item.
    :param parts: The new parts.
    """
    for part in parts:
        add_part(db, parent, part)
    db.commit()


def put_loan(
    db: Session,
    group: Group,
    item: InventoryItem,
    name: str = "Frieda Muster",
    issued_on: date = date(2020, 1, 1),
) -> Loan:
    """Creates an open loan directly in the database.

    :param db: Database session, committed at the end.
    :param group: Group that issued the item.
    :param item: The item.
    :param name: Recipient as written.
    :param issued_on: Day of issue.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=KIND,
        object_id=item.id,
        recipient_kind=RecipientKind.TEXT,
        recipient_name=name,
        issued_on=issued_on,
    )
    db.add(loan)
    db.commit()
    return loan


def open_loans(db: Session, *items: InventoryItem) -> set[uuid.UUID]:
    """Finds which of the items have an open loan.

    :param db: Database session.
    :param items: The items to look at.
    :return: Ids of the items that are out.
    """
    return set(
        db.scalars(
            select(Loan.object_id).where(
                Loan.object_id.in_([item.id for item in items]), Loan.returned_on.is_(None)
            )
        )
    )


def events_of(db: Session, item: InventoryItem, event: str) -> list[ObjectEvent]:
    """Reads the history events of one kind for an item.

    :param db: Database session.
    :param item: The item.
    :param event: Name of the event (``set_joined``, ``part_added`` ...).
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == item.id, ObjectEvent.event == event)
            .order_by(ObjectEvent.seq)
        )
    )


def values_of(item: InventoryItem, quantity: int) -> ItemValues:
    """Builds the values of an unchanged item with another quantity.

    :param item: The item.
    :param quantity: The new quantity.
    :return: Values for ``update_item``.
    """
    return ItemValues(name=item.name, number=item.number, quantity=quantity)


# --- service: add a part -------------------------------------------------------------------


def test_add_part_makes_the_item_a_part_of_the_main_item(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """A free single item of the same group becomes a part: its parent_id is the main item."""
    result = add_part(db_session, main, case)

    assert result is case
    assert case.parent_id == main.id
    assert main.parent_id is None


def test_add_part_refuses_the_item_itself(db_session: Session, main: InventoryItem) -> None:
    """An item cannot be a part of itself: InventoryError at the field part_number."""
    with pytest.raises(InventoryError) as error:
        add_part(db_session, main, main)

    assert error.value.field == "part_number"
    assert main.parent_id is None


def test_add_part_refuses_an_item_of_another_group(
    db_session: Session, main: InventoryItem, youth: Group
) -> None:
    """Parts belong to the primary group of the main item: another group's item is refused."""
    foreign = make_inventory_item(db_session, youth, "Fremdes Horn", number="IN-9")

    with pytest.raises(InventoryError) as error:
        add_part(db_session, main, foreign)

    assert error.value.field == "part_number"
    assert foreign.parent_id is None


def test_add_part_refuses_a_main_item_that_is_a_part(
    db_session: Session,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A set has one level: a part cannot get parts of its own."""
    join(db_session, main, case)

    with pytest.raises(InventoryError) as error:
        add_part(db_session, case, mouthpiece)

    assert error.value.field == "part_number"
    assert mouthpiece.parent_id is None


def test_add_part_refuses_a_main_item_as_part(
    db_session: Session,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A set has one level: an item that has parts cannot become a part."""
    join(db_session, main, case)

    with pytest.raises(InventoryError) as error:
        add_part(db_session, mouthpiece, main)

    assert error.value.field == "part_number"
    assert main.parent_id is None


def test_add_part_conflicts_when_the_part_is_in_another_set(
    db_session: Session,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A part of another set answers InventoryConflict and stays where it is."""
    join(db_session, main, case)

    with pytest.raises(InventoryConflict):
        add_part(db_session, mouthpiece, case)

    assert case.parent_id == main.id


def test_add_part_refuses_an_entry_with_a_quantity(
    db_session: Session, group: Group, main: InventoryItem
) -> None:
    """Only single items form a set: an entry with quantity 5 is refused."""
    stock = make_inventory_item(db_session, group, "Notenständer", number="IN-5", quantity=5)

    with pytest.raises(InventoryError) as error:
        add_part(db_session, main, stock)

    assert error.value.field == "part_number"
    assert stock.parent_id is None


def test_add_part_refuses_a_retired_item(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """A retired item cannot join a set."""
    retire_item(db_session, case, today(), "verkauft")
    db_session.commit()

    with pytest.raises(InventoryError) as error:
        add_part(db_session, main, case)

    assert error.value.field == "part_number"
    assert case.parent_id is None


def test_add_part_by_number_ignores_the_case(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """The inventory number is found whatever the case and surrounding spaces."""
    part = add_part_by_number(db_session, main, "  in-2 ")

    assert part is case
    assert case.parent_id == main.id


@pytest.mark.parametrize("number", ["IN-404", "", "   "])
def test_add_part_by_number_refuses_unknown_and_empty_numbers(
    db_session: Session, main: InventoryItem, number: str
) -> None:
    """An unknown or empty number is an InventoryError at the field part_number."""
    with pytest.raises(InventoryError) as error:
        add_part_by_number(db_session, main, number)

    assert error.value.field == "part_number"


def test_set_parent_sets_and_clears_the_main_item(
    db_session: Session, group: Group, main: InventoryItem, case: InventoryItem
) -> None:
    """set_parent puts an item into a set and, with None, out of it again."""
    set_parent(db_session, group, case, main.id)
    assert case.parent_id == main.id

    set_parent(db_session, group, case, None)
    assert case.parent_id is None


def test_set_parent_refuses_a_direct_switch_to_another_main_item(
    db_session: Session, group: Group, main: InventoryItem, case: InventoryItem
) -> None:
    """set_parent for a part of set A with main item B raises InventoryConflict, A stays."""
    other = make_inventory_item(db_session, group, "Bariton", number="IN-4")
    join(db_session, main, case)

    with pytest.raises(InventoryConflict):
        set_parent(db_session, group, case, other.id)

    assert case.parent_id == main.id


def test_remove_part_refuses_an_item_without_set(db_session: Session, case: InventoryItem) -> None:
    """Taking out an item that is in no set is an InventoryError."""
    with pytest.raises(InventoryError):
        remove_part(db_session, case)


def test_visible_part_ids_lists_the_parts_by_number(
    db_session: Session,
    group: Group,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """The visible parts of a main item come by inventory number."""
    join(db_session, main, mouthpiece, case)

    assert visible_part_ids(db_session, group, [main.id]) == {main.id: [case.id, mouthpiece.id]}


# --- service: quantity, delete, history ----------------------------------------------------


def test_update_item_refuses_a_quantity_on_a_part_and_on_a_main_item(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """Quantity 2 on a part or on a main item is refused at the field quantity."""
    join(db_session, main, case)

    for item in (case, main):
        with pytest.raises(InventoryError) as error:
            update_item(db_session, item, values_of(item, 2))
        assert error.value.field == "quantity"
        assert item.quantity == 1


def test_update_item_accepts_a_quantity_on_a_single_item_without_set(
    db_session: Session, case: InventoryItem
) -> None:
    """Quantity 2 on an item that is in no set still works (counter-check of the refusal)."""
    update_item(db_session, case, values_of(case, 2))

    assert case.quantity == 2


def test_delete_main_item_frees_its_parts(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """Deleting the main item keeps the part, without parent, with the event set_left."""
    join(db_session, main, case)

    delete_item(db_session, main)
    db_session.commit()
    db_session.refresh(case)

    assert case.parent_id is None
    assert len(events_of(db_session, case, "set_left")) == 1


def test_delete_part_is_noted_at_the_main_item(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """Deleting a part gives the main item the event part_removed naming the part."""
    join(db_session, main, case)

    delete_item(db_session, case)
    db_session.commit()

    events = events_of(db_session, main, "part_removed")
    assert [event.data["item"] for event in events] == ["IN-2 Koffer"]


def test_joining_a_set_is_logged_on_both_items(
    db_session: Session, main: InventoryItem, case: InventoryItem
) -> None:
    """The part gets set_joined, the main item part_added, each naming the other item."""
    join(db_session, main, case)

    joined = events_of(db_session, case, "set_joined")
    added = events_of(db_session, main, "part_added")
    assert [event.data["item"] for event in joined] == ["IN-1 Tenorhorn"]
    assert [event.data["item"] for event in added] == ["IN-2 Koffer"]


# --- service: move -------------------------------------------------------------------------


def test_moving_the_main_item_takes_its_parts_along(
    db_session: Session,
    group: Group,
    brass: Group,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Both items change the group, the part stays in the set and loses its category."""
    category = create_category(db_session, group, "instrument", "Blech")
    case.category = category
    join(db_session, main, case)

    move_item(db_session, group, main, brass)
    db_session.commit()
    db_session.refresh(case)

    assert (main.group_id, case.group_id) == (brass.id, brass.id)
    assert case.parent_id == main.id
    assert case.category is None


def test_moving_a_part_alone_takes_it_out_of_the_set(
    db_session: Session,
    group: Group,
    brass: Group,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A part moved on its own changes the group and has no parent any more."""
    join(db_session, main, case)

    move_item(db_session, group, case, brass)
    db_session.commit()

    assert case.group_id == brass.id
    assert case.parent_id is None
    assert main.group_id == group.id


def test_moving_the_main_item_moves_loans_and_events_of_an_issued_part(
    db_session: Session,
    group: Group,
    brass: Group,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Loan and history events of a part issued by the primary group get the new group id."""
    join(db_session, main, case)
    loan = put_loan(db_session, group, case)
    assert events_of(db_session, case, "set_joined")

    move_item(db_session, group, main, brass)
    db_session.commit()
    db_session.refresh(loan)

    assert loan.group_id == brass.id
    events = list(db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == case.id)))
    assert events
    assert {event.group_id for event in events} == {brass.id}


def test_moving_a_part_alone_is_logged_as_set_left_and_part_removed(
    db_session: Session,
    group: Group,
    brass: Group,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A part moved on its own gets set_left, the old main item gets part_removed."""
    join(db_session, main, case)

    move_item(db_session, group, case, brass)
    db_session.commit()

    assert len(events_of(db_session, case, "set_left")) == 1
    assert len(events_of(db_session, main, "part_removed")) == 1


def test_moving_refuses_when_the_target_has_the_number_of_a_part(
    db_session: Session,
    group: Group,
    brass: Group,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A number of a part that the target uses stops the move; nothing is moved."""
    join(db_session, main, case)
    make_inventory_item(db_session, brass, "Anderer Koffer", number="IN-2")

    with pytest.raises(InventoryError):
        move_item(db_session, group, main, brass)

    assert (main.group_id, case.group_id) == (group.id, group.id)
    assert case.parent_id == main.id


# --- web: loans with all parts -------------------------------------------------------------


def issue_data(item: InventoryItem, **values: str) -> dict[str, str]:
    """Builds the data of the form to issue an item.

    :param item: The item.
    :param values: Values that replace the defaults.
    :return: Form data.
    """
    return {"kind": KIND, "object_id": str(item.id), "recipient": "Frieda Muster"} | values


def test_issue_form_offers_all_parts_only_when_there_are_parts(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """The box "Mit allen Teilen ausgeben" shows for a main item and not for a single item."""
    log_in(client, keeper, settings)
    alone = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": main.id})
    join(db_session, main, case)

    with_parts = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": main.id})

    assert "Mit allen Teilen" not in alone.text
    assert "Mit allen Teilen ausgeben" in with_parts.text
    assert "IN-2 Koffer" in with_parts.text


def test_issuing_with_parts_lends_the_main_item_and_every_part(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """with_parts=1 opens a loan for the main item and one for each part, same recipient."""
    join(db_session, main, case, mouthpiece)
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/loans", data=issue_data(main, with_parts="1"), follow_redirects=False
    )

    assert response.status_code == 303
    assert open_loans(db_session, main, case, mouthpiece) == {main.id, case.id, mouthpiece.id}
    names = set(db_session.scalars(select(Loan.recipient_name)))
    assert names == {"Frieda Muster"}
    assert "mit 2 Teilen" in client.get(response.headers["location"]).text


def test_issuing_without_with_parts_lends_only_the_main_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Without the box only the main item goes out."""
    join(db_session, main, case)
    log_in(client, keeper, settings)

    client.post(f"{WEB}/loans", data=issue_data(main))

    assert open_loans(db_session, main, case) == {main.id}


def test_issuing_with_parts_skips_a_part_that_is_out_and_names_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A part already out stays with its recipient and is named; the others still go."""
    join(db_session, main, case, mouthpiece)
    existing = put_loan(db_session, group, case, "Anna Beispiel")
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/loans", data=issue_data(main, with_parts="1"), follow_redirects=False
    )

    page = client.get(response.headers["location"])
    assert open_loans(db_session, main, case, mouthpiece) == {main.id, case.id, mouthpiece.id}
    db_session.refresh(existing)
    assert existing.recipient_name == "Anna Beispiel"
    assert existing.returned_on is None
    assert "Nicht ausgegeben" in page.text
    assert "IN-2 Koffer" in page.text


def test_issuing_with_parts_leaves_a_retired_part_at_home_without_naming_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A retired part is not issued and not reported as skipped."""
    join(db_session, main, case, mouthpiece)
    retire_item(db_session, case, today(), "defekt")
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/loans", data=issue_data(main, with_parts="1"), follow_redirects=False
    )

    page = client.get(response.headers["location"])
    assert open_loans(db_session, main, case, mouthpiece) == {main.id, mouthpiece.id}
    assert "Nicht ausgegeben" not in page.text


def test_returning_with_parts_takes_back_only_parts_of_the_same_recipient(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """with_parts=1 closes the loan of the part at the same recipient, not the other one."""
    join(db_session, main, case, mouthpiece)
    loan = put_loan(db_session, group, main, "Frieda Muster")
    put_loan(db_session, group, case, "Frieda Muster")
    put_loan(db_session, group, mouthpiece, "Anna Beispiel")
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/loans/{loan.id}/return", data={"with_parts": "1"}, follow_redirects=False
    )

    assert response.status_code == 303
    assert open_loans(db_session, main, case, mouthpiece) == {mouthpiece.id}


# --- web: parts and leave-set --------------------------------------------------------------


def test_adding_a_part_by_number_redirects_and_stores_the_set(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """POST /parts answers 303 and the item belongs to the set afterwards."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/inventory/instruments/{main.id}/parts",
        data={"part_number": "IN-2"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.refresh(case)
    assert case.parent_id == main.id


def test_adding_an_unknown_number_answers_422_with_the_message(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem
) -> None:
    """An unknown number shows the detail page again, 422 with the message at the field."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/inventory/instruments/{main.id}/parts", data={"part_number": "IN-404"}
    )

    assert response.status_code == 422
    assert "IN-404 gibt es in dieser Gruppe nicht" in response.text


def test_leave_set_with_back_parent_redirects_to_the_main_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Taking a part out with back=parent leads to the main item and frees the part."""
    join(db_session, main, case)
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/inventory/instruments/{case.id}/leave-set",
        data={"back": "parent"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"/inventory/instruments/{main.id}")
    db_session.refresh(case)
    assert case.parent_id is None


def test_member_without_write_permission_gets_403_on_parts_and_leave_set(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    reader: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Without inventar.schreiben both routes answer 403 and change nothing."""
    log_in(client, reader, settings)

    added = client.post(
        f"{WEB}/inventory/instruments/{main.id}/parts", data={"part_number": "IN-2"}
    )
    join(db_session, main, case)
    left = client.post(f"{WEB}/inventory/instruments/{case.id}/leave-set", data={})

    assert added.status_code == 403
    assert left.status_code == 403
    db_session.refresh(case)
    assert case.parent_id == main.id


def test_non_member_gets_404_on_parts_and_leave_set(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A user outside the group learns nothing: both routes answer 404."""
    outsider = make_user(db_session, "Berta")
    log_in(client, outsider, settings)

    added = client.post(
        f"{WEB}/inventory/instruments/{main.id}/parts", data={"part_number": "IN-2"}
    )
    left = client.post(f"{WEB}/inventory/instruments/{case.id}/leave-set", data={})

    assert added.status_code == 404
    assert left.status_code == 404


def test_shared_item_cannot_get_a_part_or_leave_a_set_from_the_partner_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """Even with a grant at the level write the partner group gets 403 for set changes."""
    join(db_session, main, case)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    log_in(client, youth_keeper, settings)

    added = client.post(
        f"/g/jugend/inventory/instruments/{main.id}/parts", data={"part_number": "IN-3"}
    )
    left = client.post(f"/g/jugend/inventory/instruments/{case.id}/leave-set", data={})

    assert added.status_code == 403
    assert left.status_code == 403
    db_session.refresh(case)
    db_session.refresh(mouthpiece)
    assert case.parent_id == main.id
    assert mouthpiece.parent_id is None


def test_detail_pages_show_the_parts_and_the_main_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """The main item lists its part, the part says "Teil von" and names the main item."""
    join(db_session, main, case)
    log_in(client, keeper, settings)

    main_page = client.get(f"{WEB}/inventory/instruments/{main.id}")
    part_page = client.get(f"{WEB}/inventory/instruments/{case.id}")

    assert "IN-2 · Koffer" in main_page.text
    assert "Teil von" not in main_page.text
    assert "Teil von" in part_page.text
    assert "IN-1 · Tenorhorn" in part_page.text


def test_detail_hides_the_recipient_of_a_part_the_partner_group_may_only_read(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    youth_keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Grants differ per category: the partner group sees the part's loan badge, not the name.

    The main item is shared at the level issue, the part only at read. A member of the partner
    group with ``inventar.ausgeben`` still gets no recipient for the part, the primary group does.
    """
    brass_cat = create_category(db_session, group, "instrument", "Blechblas")
    case_cat = create_category(db_session, group, "instrument", "Zubehör")
    main.category_id = brass_cat.id
    case.category_id = case_cat.id
    join(db_session, main, case)
    put_loan(db_session, group, case, "Erika Beispiel")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE, brass_cat.id)
    set_grant(db_session, group, youth.id, ShareLevel.READ, case_cat.id)
    db_session.commit()

    log_in(client, youth_keeper, settings)
    partner_page = client.get(f"/g/jugend/inventory/instruments/{main.id}")
    client.cookies.clear()
    log_in(client, keeper, settings)
    own_page = client.get(f"{WEB}/inventory/instruments/{main.id}")

    assert partner_page.status_code == 200
    assert "IN-2 · Koffer" in partner_page.text
    assert "ausgegeben" in partner_page.text
    assert "Erika Beispiel" not in partner_page.text
    assert own_page.status_code == 200
    assert "Erika Beispiel" in own_page.text


def test_unshared_main_item_is_hidden_from_the_partner_group_on_the_part(
    client: TestClient,
    idp: FakeIdp,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    youth_keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A part shared without its main item shows no parent: parent_id is null, no "Satz" section.

    The primary group still sees the link (parent_id set).
    """
    case_cat = create_category(db_session, group, "instrument", "Zubehör")
    case.category_id = case_cat.id
    join(db_session, main, case)
    set_grant(db_session, group, youth.id, ShareLevel.READ, case_cat.id)
    db_session.commit()

    partner_api = client.get(
        f"/api/v1/g/jugend/inventory/items/{case.id}", headers=auth(idp, youth_keeper)
    )
    own_api = client.get(f"{API}/items/{case.id}", headers=auth(idp, keeper))
    log_in(client, youth_keeper, settings)
    partner_page = client.get(f"/g/jugend/inventory/instruments/{case.id}")

    assert partner_api.status_code == 200
    assert partner_api.json()["parent_id"] is None
    assert own_api.json()["parent_id"] == str(main.id)
    assert partner_page.status_code == 200
    assert "Teil von" not in partner_page.text
    assert "IN-1 · Tenorhorn" not in partner_page.text
    assert 'id="satz"' not in partner_page.text


# --- API -----------------------------------------------------------------------------------


def test_api_item_names_parent_and_parts(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """ItemOut carries parent_id on the part and part_ids on the main item."""
    join(db_session, main, case)
    headers = auth(idp, keeper)

    of_main = client.get(f"{API}/items/{main.id}", headers=headers).json()
    of_part = client.get(f"{API}/items/{case.id}", headers=headers).json()

    assert of_main["part_ids"] == [str(case.id)]
    assert of_main["parent_id"] is None
    assert of_part["parent_id"] == str(main.id)
    assert of_part["part_ids"] == []


def test_api_patch_sets_and_clears_parent_id(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """PATCH with parent_id puts the item into the set, with null takes it out."""
    headers = auth(idp, keeper)

    put = client.patch(f"{API}/items/{case.id}", json={"parent_id": str(main.id)}, headers=headers)
    assert put.status_code == 200
    assert put.json()["parent_id"] == str(main.id)
    db_session.refresh(case)
    assert case.parent_id == main.id

    cleared = client.patch(f"{API}/items/{case.id}", json={"parent_id": None}, headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["parent_id"] is None
    db_session.refresh(case)
    assert case.parent_id is None


def test_api_patch_parent_id_of_another_group_answers_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    youth: Group,
    keeper: User,
    case: InventoryItem,
) -> None:
    """A main item that belongs to another group is unknown here: 422, nothing changes."""
    foreign = make_inventory_item(db_session, youth, "Fremdes Horn", number="IN-9")

    response = client.patch(
        f"{API}/items/{case.id}", json={"parent_id": str(foreign.id)}, headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    db_session.refresh(case)
    assert case.parent_id is None


def test_api_patch_parent_id_on_a_shared_item_answers_403(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """The partner group may write the item but not change its set: 403."""
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()

    response = client.patch(
        f"/api/v1/g/jugend/inventory/items/{case.id}",
        json={"parent_id": str(main.id)},
        headers=auth(idp, youth_keeper),
    )

    assert response.status_code == 403
    db_session.refresh(case)
    assert case.parent_id is None


def test_api_issue_with_parts_returns_parts_and_skipped(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """with_parts issues the free part (parts) and names the one that is out (skipped)."""
    join(db_session, main, case, mouthpiece)
    put_loan(db_session, group, case, "Anna Beispiel")

    response = client.post(
        f"{API}/items/{main.id}/loans",
        json={"recipient": "Frieda Muster", "with_parts": True},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    body = response.json()
    assert [part["object_id"] for part in body["parts"]] == [str(mouthpiece.id)]
    assert len(body["skipped"]) == 1
    assert "IN-2" in body["skipped"][0]


def test_api_return_with_parts_lists_the_parts_taken_back(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """Return with with_parts closes the part loans as well and lists them as parts."""
    join(db_session, main, case)
    headers = auth(idp, keeper)
    issued = client.post(
        f"{API}/items/{main.id}/loans",
        json={"recipient": "Frieda Muster", "with_parts": True},
        headers=headers,
    ).json()

    response = client.post(
        f"{API}/loans/{issued['id']}/return", json={"with_parts": True}, headers=headers
    )

    assert response.status_code == 200
    body = response.json()
    assert [part["object_id"] for part in body["parts"]] == [str(case.id)]
    assert open_loans(db_session, main, case) == set()


def test_api_patch_refuses_a_direct_switch_and_logs_the_switch_via_null(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """PATCH parent_id of a part of A to B answers 409; via null it works and is logged."""
    other = make_inventory_item(db_session, group, "Bariton", number="IN-4")
    join(db_session, main, case)
    headers = auth(idp, keeper)
    url = f"{API}/items/{case.id}"

    refused = client.patch(url, json={"parent_id": str(other.id)}, headers=headers)
    assert refused.status_code == 409
    db_session.refresh(case)
    assert case.parent_id == main.id

    assert client.patch(url, json={"parent_id": None}, headers=headers).status_code == 200
    moved = client.patch(url, json={"parent_id": str(other.id)}, headers=headers)

    assert moved.status_code == 200
    db_session.refresh(case)
    assert case.parent_id == other.id
    assert len(events_of(db_session, main, "part_removed")) == 1
    assert len(events_of(db_session, other, "part_added")) == 1
    assert len(events_of(db_session, case, "set_left")) == 1
    assert len(events_of(db_session, case, "set_joined")) == 2


def test_api_issue_with_parts_skips_a_part_issued_by_a_partner_group(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
    mouthpiece: InventoryItem,
) -> None:
    """A part the partner group issued stays with it: skipped, the rest is stored as open."""
    join(db_session, main, case, mouthpiece)
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    foreign = put_loan(db_session, youth, mouthpiece, "Anna Beispiel")

    response = client.post(
        f"{API}/items/{main.id}/loans",
        json={"recipient": "Frieda Muster", "with_parts": True},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    body = response.json()
    assert [part["object_id"] for part in body["parts"]] == [str(case.id)]
    assert len(body["skipped"]) == 1
    assert "IN-3" in body["skipped"][0]
    db_session.expire_all()
    assert open_loans(db_session, main, case, mouthpiece) == {main.id, case.id, mouthpiece.id}
    db_session.refresh(foreign)
    assert foreign.returned_on is None
    assert foreign.group_id == youth.id
    own = set(
        db_session.scalars(
            select(Loan.object_id).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
        )
    )
    assert own == {main.id, case.id}


def test_api_return_with_parts_keeps_a_part_issued_after_the_return_day(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    main: InventoryItem,
    case: InventoryItem,
) -> None:
    """A part issued on 10 March stays out when the main item comes back on 5 March."""
    join(db_session, main, case)
    loan = put_loan(db_session, group, main, issued_on=date(2026, 3, 1))
    put_loan(db_session, group, case, issued_on=date(2026, 3, 10))

    response = client.post(
        f"{API}/loans/{loan.id}/return",
        json={"with_parts": True, "returned_on": "2026-03-05"},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 200
    assert response.json()["parts"] == []
    db_session.expire_all()
    assert open_loans(db_session, main, case) == {case.id}
