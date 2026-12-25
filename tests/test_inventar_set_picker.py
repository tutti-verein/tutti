# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the picker for the parts of a set (#631): candidates, several parts at once, API.

The first part calls ``tutti.modules.inventar.sets`` directly: ``set_candidates`` against the
rules of ``check_part`` and ``add_parts`` with its all-or-nothing. The second part covers the
JSON routes ``part-candidates``, ``parts`` and ``parent_id`` of ``POST /items``, the third the
web form of a new item with ``parent``. Groups and people are invented (Beispielstadt).
"""

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import count_queries, log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    ObjectEvent,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.service import InventoryError, create_category, retire_item
from tutti.modules.inventar.sets import (
    PartsRefused,
    add_part,
    add_parts,
    check_part,
    set_candidates,
)
from tutti.modules.inventar.sharing import ItemFilters, set_grant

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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def numbers(found: list) -> list[str]:
    """Lists the inventory numbers of search results.

    :param found: ``VisibleItem`` list of ``set_candidates``.
    :return: Numbers in the order of the result.
    """
    return [visible.item.number for visible in found]


@pytest.fixture
def mixed(
    db_session: Session, group: Group, youth: Group, main: InventoryItem
) -> dict[str, InventoryItem]:
    """Items that can and cannot join the set of ``main``, one per rule.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :param youth: Partner group that owns one of them.
    :param main: The main item.
    :return: The items by what they are.
    """
    brass = create_category(db_session, group, "instrument", "Blech")
    free = make_inventory_item(db_session, group, "Koffer", number="IN-10")
    free.category = brass
    jacket = make_inventory_item(db_session, group, "Jacke", area="clothing", number="KL-1")
    other_main = make_inventory_item(db_session, group, "Posaune", number="IN-11")
    in_other_set = make_inventory_item(db_session, group, "Dämpfer", number="IN-12")
    has_parts = make_inventory_item(db_session, group, "Tuba", number="IN-13")
    its_part = make_inventory_item(db_session, group, "Tuba-Koffer", number="IN-14")
    retired = make_inventory_item(db_session, group, "Altes Horn", number="IN-15")
    stock = make_inventory_item(db_session, group, "Notenständer", number="IN-16", quantity=5)
    foreign = make_inventory_item(db_session, youth, "Fremdes Horn", number="IN-17")
    add_part(db_session, other_main, in_other_set)
    add_part(db_session, has_parts, its_part)
    retire_item(db_session, retired, date(2026, 1, 1), "kaputt")
    db_session.commit()
    return {
        "free": free,
        "jacket": jacket,
        "other_main": other_main,
        "in_other_set": in_other_set,
        "has_parts": has_parts,
        "its_part": its_part,
        "retired": retired,
        "stock": stock,
        "foreign": foreign,
    }


# --- service ---------------------------------------------------------------------------------


def test_candidates_are_free_single_items_of_the_group(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """Items in a set, main items with parts, retired items, stocks and foreign ones stay out."""
    found, total = set_candidates(db_session, group, main, None, ItemFilters())

    assert numbers(found) == ["IN-10", "KL-1"]
    assert total == 2


def test_candidates_never_offer_what_add_part_refuses(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """For every item of both groups: a candidate if and only if check_part passes."""
    found, _total = set_candidates(db_session, group, main, None, ItemFilters(per_page=100))
    offered = {visible.item.id for visible in found}

    for item in db_session.scalars(select(InventoryItem)):
        try:
            check_part(db_session, main, item)
            accepted = True
        except InventoryError:
            accepted = False
        assert (item.id in offered) == accepted, item.number


def test_candidates_of_a_part_or_a_retired_main_item_are_empty(
    db_session: Session, group: Group, mixed: dict[str, InventoryItem]
) -> None:
    """An item that cannot be a main item (a part, retired, a stock) has no candidates."""
    for key in ("in_other_set", "retired", "stock"):
        found, total = set_candidates(db_session, group, mixed[key], None, ItemFilters())
        assert (found, total) == ([], 0), key


def test_candidates_filter_by_text_area_and_category(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """Search text, area and category narrow the candidates like the item list."""

    def pick(area: str | None = None, **filters: object) -> list[str]:
        found, _total = set_candidates(db_session, group, main, area, ItemFilters(**filters))  # type: ignore[arg-type]
        return numbers(found)

    assert pick(query="koff") == ["IN-10"]
    assert pick(query="kl-1") == ["KL-1"]
    assert pick(area="clothing") == ["KL-1"]
    assert pick(area="instrument") == ["IN-10"]
    assert pick(category_id=mixed["free"].category_id) == ["IN-10"]
    assert pick(query="Tuba") == []


def test_candidates_are_paged(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """The total counts all candidates, the page only its slice."""
    for number in range(20, 32):
        make_inventory_item(db_session, group, f"Pult {number}", number=f"PU-{number}")

    first, total = set_candidates(db_session, group, main, None, ItemFilters(per_page=10))
    second, _total = set_candidates(db_session, group, main, None, ItemFilters(per_page=10, page=2))

    assert total == 14
    assert len(first) == 10 and len(second) == 4
    assert not set(numbers(first)) & set(numbers(second))


def test_add_parts_adds_every_item_and_logs_each(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """All valid items join, in the order given, each with a set_joined event."""
    first, second = mixed["jacket"], mixed["free"]

    added = add_parts(db_session, main, [first.id, second.id, first.id])
    db_session.commit()

    assert [item.id for item in added] == [first.id, second.id]
    assert first.parent_id == main.id and second.parent_id == main.id
    joined = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.event == "set_joined", ObjectEvent.object_id.in_([first.id, second.id])
        )
    ).all()
    assert len(joined) == 2


def test_add_parts_is_all_or_nothing_and_names_every_refused_id(
    db_session: Session, group: Group, main: InventoryItem, mixed: dict[str, InventoryItem]
) -> None:
    """One invalid item keeps the valid ones out; every problem is listed by id."""
    unknown = uuid.uuid4()
    ids = [mixed["free"].id, mixed["in_other_set"].id, mixed["foreign"].id, unknown, main.id]

    with pytest.raises(PartsRefused) as refused:
        add_parts(db_session, main, ids)
    db_session.rollback()

    problems = {problem.object_id: problem for problem in refused.value.problems}
    assert set(problems) == set(ids[1:])
    assert problems[mixed["in_other_set"].id].label == "IN-12"
    assert problems[unknown].label == ""
    db_session.refresh(mixed["free"])
    assert mixed["free"].parent_id is None


def test_add_parts_refuses_an_empty_list(db_session: Session, main: InventoryItem) -> None:
    """Nothing to add is an error at item_ids."""
    with pytest.raises(InventoryError) as error:
        add_parts(db_session, main, [])
    assert error.value.field == "item_ids"


# --- API -------------------------------------------------------------------------------------


def test_api_part_candidates_lists_and_filters(
    client: TestClient,
    idp: FakeIdp,
    keeper: User,
    main: InventoryItem,
    mixed: dict[str, InventoryItem],
) -> None:
    """The route answers the item page shape, narrowed by q, area and category_id."""
    headers = auth(idp, keeper)

    everything = client.get(f"{API}/items/{main.id}/part-candidates", headers=headers)
    assert everything.status_code == 200
    body = everything.json()
    assert [item["number"] for item in body["items"]] == ["IN-10", "KL-1"]
    assert body["total"] == 2 and body["page"] == 1

    by_text = client.get(f"{API}/items/{main.id}/part-candidates?q=jack", headers=headers)
    assert [item["number"] for item in by_text.json()["items"]] == ["KL-1"]
    by_area = client.get(f"{API}/items/{main.id}/part-candidates?area=instrument", headers=headers)
    assert [item["number"] for item in by_area.json()["items"]] == ["IN-10"]
    category = mixed["free"].category_id
    by_category = client.get(
        f"{API}/items/{main.id}/part-candidates?category_id={category}", headers=headers
    )
    assert [item["number"] for item in by_category.json()["items"]] == ["IN-10"]


def test_api_part_candidates_rejects_a_bad_area_and_page_size(
    client: TestClient, idp: FakeIdp, keeper: User, main: InventoryItem
) -> None:
    """Unknown area or page size is 422, like in the item list."""
    headers = auth(idp, keeper)

    assert (
        client.get(f"{API}/items/{main.id}/part-candidates?area=x", headers=headers).status_code
        == 422
    )
    assert (
        client.get(f"{API}/items/{main.id}/part-candidates?per_page=0", headers=headers).status_code
        == 422
    )


def test_api_part_candidates_are_open_to_readers_but_not_to_foreign_groups(
    client: TestClient,
    idp: FakeIdp,
    reader: User,
    youth_keeper: User,
    main: InventoryItem,
) -> None:
    """A reader of the group may look, a member of another group gets 404."""
    assert (
        client.get(f"{API}/items/{main.id}/part-candidates", headers=auth(idp, reader)).status_code
        == 200
    )
    assert (
        client.get(
            f"{API}/items/{main.id}/part-candidates", headers=auth(idp, youth_keeper)
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/g/jugend/inventory/items/{main.id}/part-candidates",
            headers=auth(idp, youth_keeper),
        ).status_code
        == 404
    )


def test_api_part_candidates_of_a_shared_item_answer_403(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    main: InventoryItem,
) -> None:
    """The partner group sees the item through a grant but cannot change its set."""
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()

    response = client.get(
        f"/api/v1/g/jugend/inventory/items/{main.id}/part-candidates",
        headers=auth(idp, youth_keeper),
    )
    assert response.status_code == 403
    post = client.post(
        f"/api/v1/g/jugend/inventory/items/{main.id}/parts",
        json={"item_ids": [str(uuid.uuid4())]},
        headers=auth(idp, youth_keeper),
    )
    assert post.status_code == 403


def test_api_post_parts_adds_several_and_returns_the_main_item(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    mixed: dict[str, InventoryItem],
) -> None:
    """The answer is the main item with the new part_ids; candidates shrink accordingly."""
    ids = [str(mixed["free"].id), str(mixed["jacket"].id)]

    response = client.post(
        f"{API}/items/{main.id}/parts", json={"item_ids": ids}, headers=auth(idp, keeper)
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(main.id)
    assert sorted(response.json()["part_ids"]) == sorted(ids)
    db_session.refresh(mixed["free"])
    assert mixed["free"].parent_id == main.id
    left = client.get(f"{API}/items/{main.id}/part-candidates", headers=auth(idp, keeper))
    assert left.json()["total"] == 0


def test_api_post_parts_is_all_or_nothing_with_a_problem_per_id(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    mixed: dict[str, InventoryItem],
) -> None:
    """422 lists each refused id with number and reason; the valid item is not added."""
    ids = [str(mixed["free"].id), str(mixed["in_other_set"].id), str(mixed["foreign"].id)]

    response = client.post(
        f"{API}/items/{main.id}/parts", json={"item_ids": ids}, headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert {problem["object_id"] for problem in detail["problems"]} == set(ids[1:])
    assert all(problem["error"] for problem in detail["problems"])
    db_session.refresh(mixed["free"])
    assert mixed["free"].parent_id is None


def test_api_post_parts_validates_the_body_and_the_right(
    client: TestClient, idp: FakeIdp, keeper: User, reader: User, main: InventoryItem
) -> None:
    """An empty list is 422, a reader without inventar.schreiben gets 403."""
    assert (
        client.post(
            f"{API}/items/{main.id}/parts", json={"item_ids": []}, headers=auth(idp, keeper)
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/items/{main.id}/parts",
            json={"item_ids": [str(uuid.uuid4())]},
            headers=auth(idp, reader),
        ).status_code
        == 403
    )


def test_api_post_item_with_parent_id_joins_the_set(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
) -> None:
    """A new item with parent_id is a part of that set at once, with the history."""
    response = client.post(
        f"{API}/items",
        json={"area": "instrument", "name": "Mundstück", "parent_id": str(main.id)},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    assert response.json()["parent_id"] == str(main.id)
    created = db_session.get(InventoryItem, uuid.UUID(response.json()["id"]))
    assert created is not None and created.parent_id == main.id
    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == created.id, ObjectEvent.event == "set_joined"
        )
    ).all()
    assert len(events) == 1


def test_api_post_item_with_a_refused_parent_creates_nothing(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    youth: Group,
    keeper: User,
    mixed: dict[str, InventoryItem],
) -> None:
    """A main item that is a part, in another group or unknown gives 422 and no item."""
    before = db_session.scalar(select(func.count(InventoryItem.id)))
    for parent in (mixed["in_other_set"].id, mixed["foreign"].id, uuid.uuid4()):
        response = client.post(
            f"{API}/items",
            json={"area": "instrument", "name": "Neu", "parent_id": str(parent)},
            headers=auth(idp, keeper),
        )
        assert response.status_code == 422
    db_session.expire_all()
    assert db_session.scalar(select(func.count(InventoryItem.id))) == before


# --- web -------------------------------------------------------------------------------------


def test_new_form_passes_parent_on_as_a_hidden_field(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem
) -> None:
    """The form of a new item carries the main item; without it no field appears."""
    log_in(client, keeper, settings)

    with_parent = client.get(f"{WEB}/inventory/instruments/new?parent={main.id}")
    without = client.get(f"{WEB}/inventory/instruments/new")

    assert f'name="parent" value="{main.id}"' in with_parent.text
    assert 'name="parent"' not in without.text


def test_creating_with_parent_joins_the_set_and_keeps_the_new_page(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
) -> None:
    """The new item hangs on the set after saving; the person stays on it and is told the set."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/inventory/instruments",
        data={"name": "Mundstück", "quantity": "1", "parent": str(main.id)},
        follow_redirects=False,
    )

    assert response.status_code == 303
    created = db_session.scalar(select(InventoryItem).where(InventoryItem.name == "Mundstück"))
    assert created is not None and created.parent_id == main.id
    # The new item keeps its page with the label offer (#217) and the message names the set
    assert response.headers["location"].endswith(f"/inventory/instruments/{created.id}?created=1")
    page = client.get(response.headers["location"])
    assert "gehört jetzt zum Satz IN-1 · Tenorhorn" in page.text
    assert f"/inventory/instruments/{main.id}" in page.text


def test_creating_with_a_refused_parent_still_creates_the_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    mixed: dict[str, InventoryItem],
) -> None:
    """A main item that is itself a part, a foreign id or garbage keeps the item, with a warning."""
    log_in(client, keeper, settings)

    for index, parent in enumerate((mixed["in_other_set"].id, mixed["foreign"].id, "kein-uuid")):
        response = client.post(
            f"{WEB}/inventory/instruments",
            data={"name": f"Lose {index}", "quantity": "1", "parent": str(parent)},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "created=1" in response.headers["location"]
        created = db_session.scalar(
            select(InventoryItem).where(InventoryItem.name == f"Lose {index}")
        )
        assert created is not None and created.parent_id is None


def test_creating_with_parent_without_the_right_to_write_is_refused_by_the_route(
    client: TestClient, settings: Settings, reader: User, main: InventoryItem
) -> None:
    """A reader cannot create at all, so the parent field gives nobody more rights."""
    log_in(client, reader, settings)

    response = client.post(
        f"{WEB}/inventory/instruments",
        data={"name": "Mundstück", "quantity": "1", "parent": str(main.id)},
        follow_redirects=False,
    )

    assert response.status_code == 403


# --- web: the picker ---------------------------------------------------------------------


def picker(main: InventoryItem) -> str:
    """Builds the address of the picker of a main item.

    :param main: The main item.
    :return: Path of its ``part-candidates`` page.
    """
    return f"{WEB}/inventory/instruments/{main.id}/part-candidates"


def test_picker_page_lists_only_candidates_with_a_box_each(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem, mixed: dict
) -> None:
    """The page shows what check_part accepts and nothing else, as boxes named item_ids."""
    log_in(client, keeper, settings)

    response = client.get(picker(main))

    assert response.status_code == 200
    for key in ("free", "jacket"):
        assert f'value="{mixed[key].id}"' in response.text
    for key in (
        "other_main",
        "in_other_set",
        "has_parts",
        "its_part",
        "retired",
        "stock",
        "foreign",
    ):
        assert f'value="{mixed[key].id}"' not in response.text
    assert f'value="{main.id}"' not in response.text
    assert "<html" in response.text


def test_picker_htmx_answers_with_a_fragment_and_filters(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem, mixed: dict
) -> None:
    """Modal load and list refresh are fragments; text, area and category narrow the list."""
    log_in(client, keeper, settings)
    modal = client.get(
        picker(main), headers={"HX-Request": "true", "HX-Target": "part-picker-body"}
    )
    lists = client.get(
        f"{picker(main)}?q=Koffer",
        headers={"HX-Request": "true", "HX-Target": "part-picker-pick"},
    )
    by_area = client.get(f"{picker(main)}?in=clothing")
    by_category = client.get(f"{picker(main)}?category={mixed['free'].category_id}")

    assert 'id="part-picker-filters"' in modal.text and "<html" not in modal.text
    assert 'id="part-picker-filters"' not in lists.text and "<html" not in lists.text
    assert f'value="{mixed["free"].id}"' in lists.text
    assert f'value="{mixed["other_main"].id}"' not in lists.text
    assert f'value="{mixed["jacket"].id}"' in by_area.text
    assert f'value="{mixed["free"].id}"' not in by_area.text
    assert f'value="{mixed["free"].id}"' in by_category.text
    assert f'value="{mixed["jacket"].id}"' not in by_category.text


def test_picker_keeps_ticked_items_on_top_while_filtering(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem, mixed: dict
) -> None:
    """A ticked item comes back checked under "Ausgewählt", even when the filter hides it."""
    log_in(client, keeper, settings)

    response = client.get(
        f"{picker(main)}?q=Jacke&item_ids={mixed['free'].id}&item_ids=kein-id",
        headers={"HX-Request": "true", "HX-Target": "part-picker-pick"},
    )

    assert "Ausgewählt (1)" in response.text
    assert f'value="{mixed["free"].id}" checked' in response.text
    assert f'value="{mixed["jacket"].id}">' in response.text


def test_picker_post_adds_several_and_goes_back_to_the_set(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    mixed: dict,
) -> None:
    """Ticked items become parts together, with a message and the anchor of the set section."""
    log_in(client, keeper, settings)
    ids = [str(mixed["free"].id), str(mixed["jacket"].id)]

    response = client.post(picker(main), data={"item_ids": ids}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"/inventory/instruments/{main.id}#satz")
    db_session.expire_all()
    assert mixed["free"].parent_id == main.id and mixed["jacket"].parent_id == main.id
    page = client.get(f"{WEB}/inventory/instruments/{main.id}")
    assert "2 Teile hinzugefügt." in page.text


def test_picker_post_refuses_everything_and_names_each_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    mixed: dict,
) -> None:
    """One bad item adds nothing; the page answers 422 with the reason per item."""
    log_in(client, keeper, settings)
    ids = [str(mixed["free"].id), str(mixed["stock"].id), str(mixed["in_other_set"].id)]

    response = client.post(picker(main), data={"item_ids": ids})

    assert response.status_code == 422
    assert "IN-16:" in response.text and "IN-12:" in response.text
    assert "Es wurde nichts hinzugefügt" in response.text
    db_session.expire_all()
    assert mixed["free"].parent_id is None


def test_picker_post_without_a_tick_asks_for_one(
    client: TestClient, settings: Settings, keeper: User, main: InventoryItem
) -> None:
    """Nothing ticked is a message, not an empty success."""
    log_in(client, keeper, settings)

    response = client.post(picker(main), data={})

    assert response.status_code == 422
    assert "Bitte mindestens einen Gegenstand ankreuzen." in response.text


def test_picker_needs_the_right_to_write_and_a_member_of_the_group(
    client: TestClient,
    settings: Settings,
    keeper: User,
    reader: User,
    youth_keeper: User,
    main: InventoryItem,
    mixed: dict,
) -> None:
    """A reader gets 403, a member of another group 404, for the page and for the POST."""
    data = {"item_ids": [str(mixed["free"].id)]}
    log_in(client, reader, settings)
    assert client.get(picker(main)).status_code == 403
    assert client.post(picker(main), data=data).status_code == 403
    log_in(client, youth_keeper, settings)
    assert client.get(picker(main)).status_code == 404
    assert client.post(picker(main), data=data).status_code == 404


def test_detail_offers_the_picker_only_to_those_who_may_change_the_set(
    client: TestClient, settings: Settings, keeper: User, reader: User, main: InventoryItem
) -> None:
    """Button, modal and the link to create a part appear for the keeper, not for a reader."""
    log_in(client, keeper, settings)
    page = client.get(f"{WEB}/inventory/instruments/{main.id}").text
    assert 'id="part-picker-modal"' in page
    assert f'href="{WEB}/inventory/instruments/{main.id}/part-candidates"' in page
    assert f"/inventory/instruments/new?parent={main.id}" in page
    assert 'name="part_number"' in page

    log_in(client, reader, settings)
    page = client.get(f"{WEB}/inventory/instruments/{main.id}").text
    assert "part-picker-modal" not in page


def test_list_shows_the_set_on_parts_and_main_items(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    main: InventoryItem,
    mixed: dict,
) -> None:
    """A part says "Teil von IN-1", the main item "Satz · 2 Teile"; others show nothing."""
    add_part(db_session, main, mixed["free"])
    add_part(db_session, main, mixed["jacket"])
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/inventory/instruments").text

    # Only the part in this area (the jacket is in another list): table row and card
    assert page.count("Teil von IN-1</a>") == 1  # link in the table
    assert page.count("Teil von IN-1</span>") == 1  # card: no link inside the card link
    assert page.count("Satz · 2 Teile") == 2
    assert "Satz · 1 Teil<" in page  # IN-11 with its damper


def test_list_sends_as_many_queries_for_many_sets_as_for_few(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Parts and main items of a page come in a fixed number of queries (#631)."""
    log_in(client, keeper, settings)

    def add_sets(count: int, offset: int) -> None:
        """Adds main items that each get two parts."""
        for index in range(offset, offset + count):
            set_main = make_inventory_item(db_session, group, f"Horn {index}", number=f"M-{index}")
            for part in range(2):
                piece = make_inventory_item(
                    db_session, group, f"Teil {index}.{part}", number=f"T-{index}-{part}"
                )
                add_part(db_session, set_main, piece)
        db_session.commit()

    add_sets(1, 0)
    # Warm-up: the first request of a session loads things later requests find cached
    client.get(f"{WEB}/inventory/instruments")
    with count_queries(db_session.get_bind()) as few:
        assert client.get(f"{WEB}/inventory/instruments").status_code == 200
    add_sets(8, 1)
    with count_queries(db_session.get_bind()) as many:
        page = client.get(f"{WEB}/inventory/instruments").text

    assert "Satz · 2 Teile" in page
    assert len(few) == len(many)


def test_picker_of_a_shared_item_answers_403_for_the_partner_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    main: InventoryItem,
) -> None:
    """The partner group sees the item through a grant but cannot change its set."""
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    log_in(client, youth_keeper, settings)
    address = f"/g/jugend/inventory/instruments/{main.id}/part-candidates"

    assert client.get(address).status_code == 403
    assert client.post(address, data={"item_ids": [str(uuid.uuid4())]}).status_code == 403
