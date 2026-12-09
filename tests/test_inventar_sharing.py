# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of sharing the inventory between groups of one account and moving items (#227).

The first part calls ``tutti.modules.inventar.sharing`` directly against the test database
(``db_session``): grants and their history, who sees which item, what a member may do with a
shared item, and moving an item to another group. The second part checks the web page
``/g/{slug}/inventory/shares`` and the third the JSON routes below
``/api/v1/g/{slug}/inventory/shares``, each with the member who may share, a member without the
permission and an outsider.
"""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account, move_group
from tutti.models import (
    Group,
    InventoryShare,
    ObjectEvent,
    Role,
    ShareLevel,
)
from tutti.modules.inventar.service import (
    InventoryError,
    ItemValues,
    create_category,
    create_item,
    delete_category,
)
from tutti.modules.inventar.sharing import (
    VisibleItem,
    allowed_permissions,
    filter_options,
    given_grants,
    item_for_group,
    move_item,
    received_grants,
    revoke_grant,
    set_grant,
    visible_items,
)

READ = "inventar.lesen"
ISSUE = "inventar.ausgeben"
WRITE = "inventar.schreiben"
SHARES = "/g/stadt/inventory/shares"
API_SHARES = "/api/v1/g/stadt/inventory/shares"


@pytest.fixture
def group(db_session: Session) -> Group:
    """The primary group of the items, with the module Inventar switched on.

    :param db_session: Database session.
    :return: The group.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """A second group of the same account, the receiving one.

    :param db_session: Database session.
    :param group: The primary group, which fixes the account.
    :return: The group.
    """
    return make_group(db_session, "jugend", "Jugendkapelle Beispielstadt")


@pytest.fixture
def stranger(db_session: Session) -> Group:
    """A group of another account.

    :param db_session: Database session.
    :return: The group.
    """
    account = create_account(db_session, "Musterhausen", [make_user(db_session, "Berta")])
    db_session.commit()
    return make_group(db_session, "muster", "Brassband Musterhausen", account=account)


def events(db: Session, group: Group) -> list[ObjectEvent]:
    """Reads the grant events of a group in the order they were written.

    :param db: Database session.
    :param group: Group that owns the events.
    :return: The events.
    """
    query = (
        select(ObjectEvent)
        .where(ObjectEvent.group_id == group.id, ObjectEvent.kind == "inventar.share")
        .order_by(ObjectEvent.seq)
    )
    return list(db.scalars(query))


def item_with_category(db: Session, group: Group, name: str, category_id: uuid.UUID | None):
    """Creates an instrument, optionally inside a category.

    :param db: Database session, committed at the end.
    :param group: Primary group.
    :param name: Name of the item.
    :param category_id: Category of the group, or none.
    :return: The item.
    """
    item = create_item(db, group, "instrument", ItemValues(name=name, category_id=category_id))
    db.commit()
    return item


# --- set_grant and revoke_grant ---------------------------------------------------------------


def test_set_grant_creates_a_grant_and_logs_it(db_session, group, youth):
    """A new grant is stored with its level and the history gets one ``created`` event."""
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    stored = db_session.scalars(select(InventoryShare)).all()
    assert [(s.group_id, s.recipient_group_id, s.category_id, s.level) for s in stored] == [
        (group.id, youth.id, None, ShareLevel.READ)
    ]
    logged = events(db_session, group)
    assert [(e.event, e.object_id) for e in logged] == [("created", share.id)]
    assert logged[0].data["recipient"] == "Jugendkapelle Beispielstadt"
    # Keys and no category for the whole inventory, the page names them (#586)
    assert logged[0].data["category"] is None
    assert logged[0].data["level"] == "read"


def test_set_grant_again_changes_only_the_level(db_session, group, youth):
    """The same scope again keeps one row and logs ``updated`` with old and new level."""
    first = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    second = set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()

    assert second.id == first.id
    stored = db_session.scalars(select(InventoryShare)).all()
    assert [s.level for s in stored] == [ShareLevel.WRITE]
    assert [e.event for e in events(db_session, group)] == ["created", "updated"]
    assert events(db_session, group)[1].data["level"] == ["read", "write"]


def test_set_grant_with_the_same_level_logs_nothing_new(db_session, group, youth):
    """Repeating a grant unchanged adds no event."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    assert [e.event for e in events(db_session, group)] == ["created"]


def test_set_grant_keeps_a_category_grant_apart_from_the_whole_inventory(db_session, group, youth):
    """A category and the whole inventory are two grants for the same group."""
    category = create_category(db_session, group, "instrument", "Blechblas")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE, category.id)
    db_session.commit()

    assert db_session.scalars(select(InventoryShare)).all().__len__() == 2


def test_revoke_grant_deletes_it_and_logs_deleted(db_session, group, youth):
    """Revoking removes the row and writes a ``deleted`` event that still names the group."""
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    revoke_grant(db_session, share)
    db_session.commit()

    assert db_session.scalars(select(InventoryShare)).all() == []
    logged = events(db_session, group)
    assert [e.event for e in logged] == ["created", "deleted"]
    assert logged[1].data["recipient"] == "Jugendkapelle Beispielstadt"


def test_set_grant_to_the_group_itself_is_refused(db_session, group):
    """A group cannot share with itself."""
    with pytest.raises(InventoryError):
        set_grant(db_session, group, group.id, ShareLevel.READ)


def test_set_grant_to_another_account_gives_the_same_message_as_to_itself(
    db_session, group, stranger
):
    """A group of another account is refused with the message used for the group itself."""
    with pytest.raises(InventoryError) as itself:
        set_grant(db_session, group, group.id, ShareLevel.READ)
    with pytest.raises(InventoryError) as foreign:
        set_grant(db_session, group, stranger.id, ShareLevel.READ)

    assert str(foreign.value) == str(itself.value)
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_set_grant_with_a_category_of_another_group_raises_lookup_error(db_session, group, youth):
    """The category must belong to the primary group."""
    foreign = create_category(db_session, youth, "instrument", "Holz")

    with pytest.raises(LookupError):
        set_grant(db_session, group, youth.id, ShareLevel.READ, foreign.id)


# --- visible_items and item_for_group ----------------------------------------------------------


def test_visible_items_lists_own_and_whole_inventory_shares(db_session, group, youth):
    """With the whole inventory shared, the youth group sees its own and all shared items."""
    own = make_inventory_item(db_session, youth, "Flöte", number="J-1")
    shared = make_inventory_item(db_session, group, "Tuba", number="S-1")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    seen = visible_items(db_session, youth)

    assert [v.item.id for v in seen] == [own.id, shared.id]
    by_id = {v.item.id: v for v in seen}
    assert by_id[own.id].level is None
    assert by_id[own.id].owner_name is None
    assert by_id[own.id].shared is False
    assert by_id[shared.id].level == ShareLevel.ISSUE
    assert by_id[shared.id].owner_name == "Stadtkapelle Beispielstadt"
    assert by_id[shared.id].shared is True


def test_visible_items_without_a_grant_hides_the_other_group(db_session, group, youth):
    """Without a grant a group sees only its own items."""
    make_inventory_item(db_session, group, "Tuba")

    assert visible_items(db_session, youth) == []


def test_visible_items_with_a_category_grant_shows_only_that_category(db_session, group, youth):
    """A grant for one category leaves the items of other categories and without category hidden."""
    brass = create_category(db_session, group, "instrument", "Blechblas")
    wood = create_category(db_session, group, "instrument", "Holzblas")
    tuba = item_with_category(db_session, group, "Tuba", brass.id)
    item_with_category(db_session, group, "Klarinette", wood.id)
    item_with_category(db_session, group, "Triangel", None)
    set_grant(db_session, group, youth.id, ShareLevel.READ, brass.id)
    db_session.commit()

    seen = visible_items(db_session, youth)

    assert [v.item.id for v in seen] == [tuba.id]


def test_visible_items_filters_by_shared(db_session, group, youth):
    """``shared=True`` lists only foreign items, ``shared=False`` only own ones."""
    own = make_inventory_item(db_session, youth, "Flöte", number="J-1")
    shared = make_inventory_item(db_session, group, "Tuba", number="S-1")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    assert [v.item.id for v in visible_items(db_session, youth, shared=True)] == [shared.id]
    assert [v.item.id for v in visible_items(db_session, youth, shared=False)] == [own.id]


def test_visible_items_takes_the_highest_level_of_overlapping_grants(db_session, group, youth):
    """With the whole inventory and a category shared, the higher level wins on the category."""
    brass = create_category(db_session, group, "instrument", "Blechblas")
    in_brass = item_with_category(db_session, group, "Tuba", brass.id)
    outside = item_with_category(db_session, group, "Triangel", None)
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE, brass.id)
    db_session.commit()

    levels = {v.item.id: v.level for v in visible_items(db_session, youth)}

    assert levels == {in_brass.id: ShareLevel.WRITE, outside.id: ShareLevel.READ}


def test_higher_level_wins_the_other_way_round_too(db_session, group, youth):
    """A lower category grant does not lower a higher grant of the whole inventory."""
    brass = create_category(db_session, group, "instrument", "Blechblas")
    in_brass = item_with_category(db_session, group, "Tuba", brass.id)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    set_grant(db_session, group, youth.id, ShareLevel.READ, brass.id)
    db_session.commit()

    assert visible_items(db_session, youth)[0].item.id == in_brass.id
    assert visible_items(db_session, youth)[0].level == ShareLevel.WRITE


def test_grant_is_not_in_effect_while_the_module_is_off_in_the_primary_group(
    db_session, group, youth
):
    """Module off in the primary group hides its items, switching it on restores them."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    group.enabled_modules = [m for m in group.enabled_modules if m != "inventar"]
    db_session.commit()

    assert visible_items(db_session, youth) == []
    with pytest.raises(LookupError):
        item_for_group(db_session, youth, item.id)

    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()

    assert [v.item.id for v in visible_items(db_session, youth)] == [item.id]


def test_grant_is_gone_after_revoking(db_session, group, youth):
    """After a revoke the receiving group no longer sees the item."""
    item = make_inventory_item(db_session, group, "Tuba")
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    assert visible_items(db_session, youth)

    revoke_grant(db_session, share)
    db_session.commit()

    assert visible_items(db_session, youth) == []
    with pytest.raises(LookupError):
        item_for_group(db_session, youth, item.id)


def test_item_for_group_loads_own_and_shared_items(db_session, group, youth):
    """Own items come without level, shared ones with level and owner."""
    own = make_inventory_item(db_session, youth, "Flöte", number="J-1")
    shared = make_inventory_item(db_session, group, "Tuba", number="S-1")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    mine = item_for_group(db_session, youth, own.id)
    theirs = item_for_group(db_session, youth, shared.id)

    assert (mine.item.id, mine.level, mine.owner_name) == (own.id, None, None)
    assert (theirs.item.id, theirs.level, theirs.owner_name) == (
        shared.id,
        ShareLevel.ISSUE,
        "Stadtkapelle Beispielstadt",
    )


def test_item_for_group_refuses_an_item_that_is_not_shared(db_session, group, youth):
    """An item of another group without a grant is a LookupError, as is an unknown id."""
    item = make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(LookupError):
        item_for_group(db_session, youth, item.id)
    with pytest.raises(LookupError):
        item_for_group(db_session, youth, uuid.uuid4())


def test_item_for_group_refuses_an_item_of_a_category_that_is_not_shared(db_session, group, youth):
    """A category grant does not open the other items of the group."""
    brass = create_category(db_session, group, "instrument", "Blechblas")
    other = item_with_category(db_session, group, "Triangel", None)
    set_grant(db_session, group, youth.id, ShareLevel.READ, brass.id)
    db_session.commit()

    with pytest.raises(LookupError):
        item_for_group(db_session, youth, other.id)


# --- allowed_permissions -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "held", "expected"),
    [
        (ShareLevel.WRITE, {READ}, {READ}),
        (ShareLevel.READ, {READ, ISSUE, WRITE}, {READ}),
        (ShareLevel.ISSUE, {READ, ISSUE, WRITE}, {READ, ISSUE}),
        (ShareLevel.WRITE, {READ, ISSUE, WRITE}, {READ, ISSUE, WRITE}),
        (ShareLevel.WRITE, {READ, "noten.lesen"}, {READ}),
    ],
)
def test_allowed_permissions_of_a_shared_item_is_the_intersection(
    db_session, group, level, held, expected
):
    """What a member may do on a shared item is the lesser of the level and their own rights."""
    visible = VisibleItem(
        make_inventory_item(db_session, group), level, "Stadtkapelle Beispielstadt"
    )

    assert allowed_permissions(visible, frozenset(held)) == expected


def test_allowed_permissions_of_an_own_item_are_the_own_permissions(db_session, group):
    """An own item has no level, so the member keeps all their inventory permissions."""
    visible = VisibleItem(make_inventory_item(db_session, group))

    assert allowed_permissions(visible, frozenset({READ, ISSUE, WRITE, "noten.lesen"})) == {
        READ,
        ISSUE,
        WRITE,
    }


# --- move_item ---------------------------------------------------------------------------------


def test_move_item_changes_the_group_and_drops_the_old_category(db_session, group, youth):
    """Without a target category the item moves and loses the category of the old group."""
    brass = create_category(db_session, group, "instrument", "Blechblas")
    item = item_with_category(db_session, group, "Tuba", brass.id)

    move_item(db_session, group, item, youth)
    db_session.commit()
    db_session.refresh(item)

    assert item.group_id == youth.id
    assert item.category_id is None


def test_move_item_takes_the_category_of_the_target_group(db_session, group, youth):
    """A category of the new group in the same area is taken over."""
    item = make_inventory_item(db_session, group, "Tuba")
    target_category = create_category(db_session, youth, "instrument", "Blechblas")

    move_item(db_session, group, item, youth, target_category.id)
    db_session.commit()
    db_session.refresh(item)

    assert (item.group_id, item.category_id) == (youth.id, target_category.id)


def test_move_item_to_another_account_is_refused(db_session, group, stranger):
    """Items never leave the account."""
    item = make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(InventoryError):
        move_item(db_session, group, item, stranger)
    assert item.group_id == group.id


def test_move_item_to_its_own_group_is_refused(db_session, group):
    """Moving to the group the item already belongs to is an error."""
    item = make_inventory_item(db_session, group, "Tuba")

    with pytest.raises(InventoryError):
        move_item(db_session, group, item, group)


def test_move_item_refuses_a_number_the_target_group_uses_ignoring_case(db_session, group, youth):
    """The inventory number must be free in the new group, upper and lower case alike."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-0001")
    make_inventory_item(db_session, youth, "Horn", number="in-0001")

    with pytest.raises(InventoryError) as error:
        move_item(db_session, group, item, youth)

    assert "IN-0001" in str(error.value)
    assert item.group_id == group.id


def test_move_item_refuses_a_category_of_another_area(db_session, group, youth):
    """A category of the new group must belong to the area of the item."""
    item = make_inventory_item(db_session, group, "Tuba", area="instrument")
    clothing = create_category(db_session, youth, "clothing", "Jacken")

    with pytest.raises(InventoryError):
        move_item(db_session, group, item, youth, clothing.id)
    assert item.group_id == group.id


def test_old_group_sees_a_moved_item_only_through_a_grant_of_the_new_one(db_session, group, youth):
    """After moving, the old group loses the item until the new group shares it back."""
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    item = make_inventory_item(db_session, group, "Tuba")
    assert [v.item.id for v in visible_items(db_session, group)] == [item.id]

    move_item(db_session, group, item, youth)
    db_session.commit()

    assert visible_items(db_session, group) == []
    assert [v.item.id for v in visible_items(db_session, youth)] == [item.id]

    # A grant of the old group to the new one does not bring it back, it points the wrong way
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    assert visible_items(db_session, group) == []

    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()
    back = visible_items(db_session, group)
    assert [(v.item.id, v.level, v.owner_name) for v in back] == [
        (item.id, ShareLevel.READ, "Jugendkapelle Beispielstadt")
    ]


def item_with_category_in(db: Session, group: Group, name: str, category_id: uuid.UUID):
    """Creates a technology item inside a category.

    :param db: Database session, committed at the end.
    :param group: Primary group.
    :param name: Name of the item.
    :param category_id: Category of the group.
    :return: The item.
    """
    item = create_item(db, group, "technology", ItemValues(name=name, category_id=category_id))
    db.commit()
    return item


def test_filter_options_labels_a_shared_category_of_the_same_name_with_its_group(
    db_session, group, youth
):
    """Equal names stay apart: the own category keeps its name and comes first, the partner's
    category of the same name carries the name of its group (#364)."""
    foreign = create_category(db_session, group, "technology", "Beschallung")
    own = create_category(db_session, youth, "technology", "Beschallung")
    db_session.commit()
    item_with_category_in(db_session, group, "Mischpult", foreign.id)
    set_grant(db_session, group, youth.id, ShareLevel.READ, foreign.id)
    db_session.commit()

    categories, _ = filter_options(db_session, youth, "technology")

    assert [(option.id, option.label) for option in categories] == [
        (own.id, "Beschallung"),
        (foreign.id, "Beschallung (Stadtkapelle Beispielstadt)"),
    ]


def test_filter_options_without_a_grant_offers_no_foreign_category(db_session, group, youth):
    """A category of another group that is not shared does not show up in the options."""
    foreign = create_category(db_session, group, "technology", "Beschallung")
    own = create_category(db_session, youth, "technology", "Beschallung")
    db_session.commit()
    item_with_category_in(db_session, group, "Mischpult", foreign.id)

    categories, _ = filter_options(db_session, youth, "technology")

    assert [(option.id, option.label) for option in categories] == [(own.id, "Beschallung")]


# --- web page ----------------------------------------------------------------------------------


def keeper_of(db: Session, group: Group, name: str = "Ina"):
    """Creates a member with every standard role, among them Inventarwart.

    :param db: Database session.
    :param group: Group to join.
    :param name: Display name.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.EDITOR)
    return user


def test_web_keeper_sees_the_page(client, settings, db_session, group, youth):
    """A member with ``inventar.freigeben`` opens the page and finds the other group in the form."""
    log_in(client, keeper_of(db_session, group), settings)

    response = client.get(SHARES)

    assert response.status_code == 200
    assert "Freigaben" in response.text
    assert "Jugendkapelle Beispielstadt" in response.text


def test_web_keeper_creates_a_grant_and_sees_it_in_the_list(
    client, settings, db_session, group, youth
):
    """POST stores the grant, answers 303 and the page lists the receiving group."""
    log_in(client, keeper_of(db_session, group), settings)

    response = client.post(
        SHARES,
        data={"recipient_id": str(youth.id), "level": "issue", "category_id": "all"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == SHARES
    stored = db_session.scalars(select(InventoryShare)).all()
    assert [(s.group_id, s.recipient_group_id, s.level) for s in stored] == [
        (group.id, youth.id, ShareLevel.ISSUE)
    ]
    page = client.get(SHARES)
    assert "Freigegeben für" in page.text
    assert "Noch keine Freigaben." not in page.text
    assert "Gesamter Bestand" in page.text


def test_web_keeper_shows_received_grants(client, settings, db_session, group, youth):
    """The page lists what other groups share with this one."""
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    db_session.commit()
    log_in(client, keeper_of(db_session, group), settings)

    page = client.get(SHARES)

    assert "Keine andere Gruppe hat ihr Inventar für euch freigegeben." not in page.text
    assert "Jugendkapelle Beispielstadt" in page.text


def test_web_keeper_revokes_a_grant(client, settings, db_session, group, youth):
    """POST on ``/delete`` removes the grant and redirects back to the page."""
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    share_id = share.id
    log_in(client, keeper_of(db_session, group), settings)

    response = client.post(f"{SHARES}/{share_id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert db_session.scalars(select(InventoryShare)).all() == []


@pytest.mark.parametrize(
    ("recipient", "level", "message"),
    [
        ("keine-gruppe", "read", "Bitte eine Gruppe wählen."),
        ("{youth}", "alles", "Bitte eine Stufe wählen."),
        ("{other_account}", "read", "Diese Gruppe gibt es in diesem Konto nicht."),
    ],
)
def test_web_invalid_input_answers_400_with_a_message(
    client, settings, db_session, group, youth, stranger, recipient, level, message
):
    """An invalid group or level gives 400 with the message and stores nothing."""
    log_in(client, keeper_of(db_session, group), settings)
    recipient = recipient.format(youth=youth.id, other_account=stranger.id)

    response = client.post(
        SHARES,
        data={"recipient_id": recipient, "level": level, "category_id": "all"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert message in response.text
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_web_member_without_permission_gets_403(client, settings, db_session, group, youth):
    """A plain member neither sees the page nor creates a grant."""
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(SHARES).status_code == 403
    response = client.post(SHARES, data={"recipient_id": str(youth.id), "level": "read"})
    assert response.status_code == 403
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_web_member_with_only_read_permission_gets_403(client, settings, db_session, group, youth):
    """The Notenwart level without the Inventarwart role may not share."""
    user = make_user(db_session, "Nora")
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())
    log_in(client, user, settings)

    assert client.get(SHARES).status_code == 403


def test_web_outsider_gets_404(client, settings, db_session, group, youth):
    """A user outside the group learns nothing about the page."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(SHARES).status_code == 404
    response = client.post(SHARES, data={"recipient_id": str(youth.id), "level": "read"})
    assert response.status_code == 404


def test_web_revoking_a_grant_of_another_group_answers_404(
    client, settings, db_session, group, youth
):
    """A grant the youth group gave cannot be revoked through the town band's path."""
    foreign = set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()
    foreign_id = foreign.id
    log_in(client, keeper_of(db_session, group), settings)

    response = client.post(f"{SHARES}/{foreign_id}/delete", follow_redirects=False)

    assert response.status_code == 404
    assert db_session.get(InventoryShare, foreign_id) is not None


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
def api(app: FastAPI, client: TestClient, settings: Settings) -> dict[str, str]:
    """Lets the app verify tokens against a fake IdP and returns the header of its token.

    :param app: App under test.
    :param client: Test client.
    :param settings: Settings of the app.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return bearer(idp.token())


def test_api_get_lists_given_and_received(client, db_session, group, youth, api):
    """GET returns the grants the group gave and those it received."""
    api_member(db_session, group, Role.EDITOR)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    given = set_grant(db_session, group, youth.id, ShareLevel.READ)
    received = set_grant(db_session, youth, group.id, ShareLevel.WRITE)
    db_session.commit()

    response = client.get(API_SHARES, headers=api)

    assert response.status_code == 200
    body = response.json()
    assert [(s["id"], s["level"], s["category_id"]) for s in body["given"]] == [
        (str(given.id), "read", None)
    ]
    assert [(s["id"], s["level"]) for s in body["received"]] == [(str(received.id), "write")]
    assert body["given"][0]["recipient_group_id"] == str(youth.id)


def test_api_put_creates_and_changes_a_grant(client, db_session, group, youth, api):
    """PUT answers 200 for a new grant and again for the same scope with the new level."""
    api_member(db_session, group, Role.EDITOR)
    payload = {"recipient_group_id": str(youth.id), "level": "read"}

    created = client.put(API_SHARES, json=payload, headers=api)
    changed = client.put(API_SHARES, json={**payload, "level": "write"}, headers=api)

    assert created.status_code == 200
    assert created.json()["level"] == "read"
    assert changed.status_code == 200
    assert changed.json()["id"] == created.json()["id"]
    assert changed.json()["level"] == "write"
    db_session.expire_all()
    assert [s.level for s in db_session.scalars(select(InventoryShare))] == [ShareLevel.WRITE]


def test_api_put_for_another_account_answers_400(client, db_session, group, stranger, api):
    """A group of another account is a 400 and nothing is stored."""
    api_member(db_session, group, Role.EDITOR)

    response = client.put(
        API_SHARES,
        json={"recipient_group_id": str(stranger.id), "level": "read"},
        headers=api,
    )

    assert response.status_code == 400
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_api_delete_revokes_a_grant(client, db_session, group, youth, api):
    """DELETE answers 204 and the grant is gone."""
    api_member(db_session, group, Role.EDITOR)
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    share_id = share.id

    response = client.delete(f"{API_SHARES}/{share_id}", headers=api)

    assert response.status_code == 204
    db_session.expire_all()
    assert db_session.get(InventoryShare, share_id) is None


def test_api_delete_of_a_foreign_grant_answers_404(client, db_session, group, youth, api):
    """A grant another group gave is unknown to this group, and a random id too."""
    api_member(db_session, group, Role.EDITOR)
    foreign = set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()
    foreign_id = foreign.id

    assert client.delete(f"{API_SHARES}/{foreign_id}", headers=api).status_code == 404
    assert client.delete(f"{API_SHARES}/{uuid.uuid4()}", headers=api).status_code == 404
    assert db_session.get(InventoryShare, foreign_id) is not None


def test_api_without_permission_answers_403(client, db_session, group, youth, api):
    """A plain member may neither list, create nor delete grants."""
    api_member(db_session, group, Role.MEMBER)
    share = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    share_id = share.id

    assert client.get(API_SHARES, headers=api).status_code == 403
    put = client.put(
        API_SHARES, json={"recipient_group_id": str(youth.id), "level": "write"}, headers=api
    )
    assert put.status_code == 403
    assert client.delete(f"{API_SHARES}/{share_id}", headers=api).status_code == 403
    db_session.expire_all()
    assert db_session.get(InventoryShare, share_id).level == ShareLevel.READ


def test_api_for_a_non_member_answers_404(client, db_session, group, youth, api):
    """Someone without membership in the group gets 404 for the routes."""
    assert client.get(API_SHARES, headers=api).status_code == 404


# --- isolation: received grants, other accounts, moving groups, foreign categories --------------


@pytest.fixture
def heimat(db_session: Session, group: Group) -> Group:
    """A third group of the same account that only receives a grant.

    :param db_session: Database session.
    :param group: The primary group, which fixes the account.
    :return: The group, module Inventar on.
    """
    created = make_group(db_session, "heimat", "Heimatkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


def test_web_receiving_group_cannot_revoke_a_received_grant(
    client, settings, db_session, group, heimat
):
    """The receiving group gets 404 when it revokes a received grant, which stays."""
    received = set_grant(db_session, group, heimat.id, ShareLevel.WRITE)
    db_session.commit()
    received_id = received.id
    log_in(client, keeper_of(db_session, heimat, "Hanna"), settings)

    response = client.post(
        f"/g/heimat/inventory/shares/{received_id}/delete", follow_redirects=False
    )

    assert response.status_code == 404
    assert db_session.get(InventoryShare, received_id) is not None


def test_api_receiving_group_cannot_revoke_a_received_grant(client, db_session, group, heimat, api):
    """API DELETE of a received grant answers 404 and keeps it."""
    api_member(db_session, heimat, Role.EDITOR)
    received = set_grant(db_session, group, heimat.id, ShareLevel.WRITE)
    db_session.commit()
    received_id = received.id

    response = client.delete(f"/api/v1/g/heimat/inventory/shares/{received_id}", headers=api)

    assert response.status_code == 404
    db_session.expire_all()
    assert db_session.get(InventoryShare, received_id) is not None


def test_grant_row_to_another_account_is_ignored_everywhere(db_session, group, stranger):
    """A grant row to a group of another account (written past the service) has no effect."""
    stranger.enabled_modules = [*stranger.enabled_modules, "inventar"]
    item = make_inventory_item(db_session, group, "Tuba")
    db_session.add(
        InventoryShare(group_id=group.id, recipient_group_id=stranger.id, level=ShareLevel.WRITE)
    )
    db_session.commit()

    assert visible_items(db_session, stranger) == []
    with pytest.raises(LookupError):
        item_for_group(db_session, stranger, item.id)
    assert received_grants(db_session, stranger) == []
    assert given_grants(db_session, group) == []


def test_move_group_deletes_grants_across_the_new_accounts(db_session, group, youth, heimat):
    """Moving a group to another account drops its grants across the accounts, with events."""
    first = set_grant(db_session, group, youth.id, ShareLevel.READ)
    second = set_grant(db_session, youth, group.id, ShareLevel.WRITE)
    kept = set_grant(db_session, group, heimat.id, ShareLevel.READ)
    db_session.commit()
    first_id, second_id, kept_id = first.id, second.id, kept.id
    account = create_account(db_session, "Musterhausen", [make_user(db_session, "Berta")])

    move_group(db_session, youth, account)
    db_session.flush()
    db_session.commit()

    remaining = {s.id for s in db_session.scalars(select(InventoryShare))}
    assert remaining == {kept_id}
    deleted = [e for g in (group, youth) for e in events(db_session, g) if e.event == "deleted"]
    assert {e.object_id for e in deleted} == {first_id, second_id}
    assert all(e.note for e in deleted)
    assert {e.group_id for e in deleted} == {group.id, youth.id}


def test_move_group_keeps_grants_inside_the_same_account(db_session, group, youth, heimat):
    """Moving a third group away leaves the grant between the two others alone."""
    kept = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    kept_id = kept.id
    account = create_account(db_session, "Musterhausen", [make_user(db_session, "Berta")])

    move_group(db_session, heimat, account)
    db_session.commit()

    assert db_session.get(InventoryShare, kept_id) is not None
    assert [e.event for e in events(db_session, group)] == ["created"]


def test_web_foreign_category_answers_like_an_unknown_one(
    client, settings, db_session, group, youth
):
    """A category of another group gives the same 400 and text as a random id."""
    foreign = create_category(db_session, youth, "instrument", "Holz")
    db_session.commit()
    log_in(client, keeper_of(db_session, group), settings)

    def post(category_id: uuid.UUID):
        """Posts a grant for a category id."""
        return client.post(
            SHARES,
            data={"recipient_id": str(youth.id), "level": "read", "category_id": str(category_id)},
            follow_redirects=False,
        )

    known, unknown = post(foreign.id), post(uuid.uuid4())

    assert known.status_code == unknown.status_code == 400
    assert "Diese Kategorie gibt es nicht." in known.text
    assert "Diese Kategorie gibt es nicht." in unknown.text
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_api_foreign_category_answers_like_an_unknown_one(client, db_session, group, youth, api):
    """API PUT with a category of another group is 404 like a random id, nothing is stored."""
    api_member(db_session, group, Role.EDITOR)
    foreign = create_category(db_session, youth, "instrument", "Holz")
    db_session.commit()

    def put(category_id: uuid.UUID):
        """Puts a grant for a category id."""
        return client.put(
            API_SHARES,
            json={
                "recipient_group_id": str(youth.id),
                "level": "read",
                "category_id": str(category_id),
            },
            headers=api,
        )

    known, unknown = put(foreign.id), put(uuid.uuid4())

    assert known.status_code == unknown.status_code == 404
    assert known.json() == unknown.json()
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_move_item_by_a_receiving_group_raises_lookup_error(db_session, group, youth):
    """A group that sees the item through a write grant cannot move it, only the primary group."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()

    with pytest.raises(LookupError):
        move_item(db_session, youth, item, group)
    assert item.group_id == group.id


def test_web_scope_must_be_chosen(client, settings, db_session, group, youth):
    """Without a scope nothing is shared: the whole inventory is a choice of its own (``all``)."""
    log_in(client, keeper_of(db_session, group), settings)

    response = client.post(
        SHARES, data={"recipient_id": str(youth.id), "level": "read", "category_id": ""}
    )

    assert response.status_code == 400
    assert "Bitte einen Umfang wählen." in response.text
    assert db_session.scalars(select(InventoryShare)).all() == []


def test_web_refused_category_does_not_preselect_the_whole_inventory(
    client, settings, db_session, group, youth
):
    """After an unknown category the scope shows "Bitte wählen", so a resubmit shares nothing."""
    log_in(client, keeper_of(db_session, group), settings)

    response = client.post(
        SHARES,
        data={"recipient_id": str(youth.id), "level": "write", "category_id": str(uuid.uuid4())},
    )

    assert response.status_code == 400
    assert '<option value="" disabled selected>Bitte wählen</option>' in response.text
    assert '<option value="all" >' in response.text or '<option value="all">' in response.text


def test_deleting_a_category_revokes_its_grants_with_a_history_entry(db_session, group, youth):
    """The grants of a deleted category end with a reason, not silently by the foreign key."""
    category = create_category(db_session, group, "instrument", "Blechblas")
    set_grant(db_session, group, youth.id, ShareLevel.READ, category.id)
    whole = set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.flush()

    delete_category(db_session, category)

    assert [share.id for share in given_grants(db_session, group)] == [whole.id]
    last = events(db_session, group)[-1]
    assert (last.event, last.data["category"]) == ("deleted", "Blechblas")
    assert "gelöscht" in last.note
