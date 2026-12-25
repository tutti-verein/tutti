# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the lists of values per category of the inventory: sizes and colours (#485).

Covers the service (a size or colour outside the list of the category is refused unless the
category names the field in ``free_fields`` or the item had the value before), the page
"Kategorien" with its chips and the switches "Andere Größen/Farben erlauben", the
item form with
its selects and the htmx route ``…/{type_path}/fields``, the JSON API of categories and items,
and the Excel import, which adds unknown sizes to the list. Groups and names are invented
(Beispielstadt, Musterhausen).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_import import book
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.models import Group, InventoryCategory, InventoryItem, Role, User
from tutti.modules.inventar.access import READ
from tutti.modules.inventar.excel_import.service import analyze, apply_import, suggest_plan
from tutti.modules.inventar.field_values import (
    MAX_OPTIONS,
    check_listed,
    learn_values,
    missing_values,
    set_free_fields,
    set_options,
)
from tutti.modules.inventar.service import (
    InventoryError,
    ItemValues,
    create_category,
    create_item,
    ensure_default_categories,
    update_item,
)
from tutti.modules.inventar.sizes import set_sizes
from tutti.modules.inventar.types import CUT_OPTIONS

WEB = "/g/beispiel/inventory"
API = "/api/v1/g/beispiel/inventory"
# Cuts every new clothing category lists (#493)
CUTS = list(CUT_OPTIONS)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt) with the inventory on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart with all rights of the module.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Ida Inventarwart")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("inventar",))
    return user


@pytest.fixture
def jackets(db_session: Session, group: Group) -> InventoryCategory:
    """Creates the clothing category "Jacken" with sizes 48 to 52 and two colours, no free sizes.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The category.
    """
    category = create_category(db_session, group, "clothing", "Jacken")
    set_sizes(category, ["48", "50", "52"])
    set_options(category, "colour", ["Dunkelblau", "Schwarz"])
    db_session.commit()
    return category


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


def new_jacket(
    db: Session, group: Group, category: InventoryCategory | None, **details: str
) -> InventoryItem:
    """Creates a uniform jacket through the service, with all checks.

    :param db: Database session of the test.
    :param group: The group.
    :param category: Its category, ``None`` for none.
    :param details: Extra fields such as ``size`` and ``colour``.
    :return: The item.
    """
    return create_item(
        db,
        group,
        "clothing",
        ItemValues(
            name="Uniformjacke", category_id=category.id if category else None, details=details
        ),
    )


def stored(db: Session, category: InventoryCategory) -> InventoryCategory:
    """Reloads a category from the database.

    :param db: Database session of the test.
    :param category: The category.
    :return: The reloaded category.
    """
    db.expire_all()
    return db.get(InventoryCategory, category.id)  # type: ignore[return-value]


# --- service ------------------------------------------------------------------------------------


def test_a_listed_size_is_taken_in_the_spelling_of_the_list(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """A size of the list is accepted whatever the case and stored as the list spells it."""
    set_sizes(jackets, ["S", "M"])

    item = new_jacket(db_session, group, jackets, size="m")

    assert item.details["size"] == "M"


def test_a_size_outside_the_list_is_refused_without_free_fields(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """Without ``size`` in ``free_fields`` the service refuses another size at ``details.size``."""
    with pytest.raises(InventoryError) as error:
        new_jacket(db_session, group, jackets, size="58")

    assert error.value.field == "details.size"
    assert "Jacken" in str(error.value)


def test_a_size_outside_the_list_is_taken_with_free_fields(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """With ``size`` in ``free_fields`` the category takes any size; the list does not change."""
    set_free_fields(jackets, ["size"])

    item = new_jacket(db_session, group, jackets, size="58")

    assert item.details["size"] == "58"
    assert jackets.size_options == ["48", "50", "52"]


def test_an_old_size_outside_the_list_stays_until_it_is_changed(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """A size the item had stays when other fields change; another foreign size is refused."""
    set_free_fields(jackets, ["size"])
    item = new_jacket(db_session, group, jackets, size="58")
    set_free_fields(jackets, [])

    update_item(
        db_session,
        item,
        ItemValues(
            name="Paradejacke", number=item.number, category_id=jackets.id, details={"size": "58"}
        ),
    )
    assert (item.name, item.details["size"]) == ("Paradejacke", "58")

    with pytest.raises(InventoryError) as error:
        update_item(
            db_session,
            item,
            ItemValues(
                name="Paradejacke",
                number=item.number,
                category_id=jackets.id,
                details={"size": "60"},
            ),
        )
    assert error.value.field == "details.size"


def test_without_category_no_new_size_but_an_old_one_stays(
    db_session: Session, group: Group
) -> None:
    """Without a category a new size is refused; ``check_listed`` keeps the previous one."""
    with pytest.raises(InventoryError) as error:
        new_jacket(db_session, group, None, size="50")
    assert error.value.field == "details.size"
    assert "Kategorie" in str(error.value)

    assert check_listed(None, "clothing", {"size": "50"}, {"size": "50"}) == {"size": "50"}


def test_a_colour_outside_the_list_is_refused_without_free_colour(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """Without ``colour`` in ``free_fields`` another colour is refused at ``details.colour``."""
    with pytest.raises(InventoryError) as error:
        new_jacket(db_session, group, jackets, colour="Bordeaux")

    assert error.value.field == "details.colour"


def test_a_colour_outside_the_list_is_taken_with_free_colour(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """With ``colour`` in ``free_fields`` any colour goes; the list and the sizes stay closed."""
    set_free_fields(jackets, ["colour"])

    item = new_jacket(db_session, group, jackets, colour="Bordeaux")

    assert item.details["colour"] == "Bordeaux"
    assert jackets.value_options == {"colour": ["Dunkelblau", "Schwarz"], "cut": CUTS}
    with pytest.raises(InventoryError) as error:
        new_jacket(db_session, group, jackets, size="58")
    assert error.value.field == "details.size"


def test_an_old_colour_outside_the_list_stays_until_it_is_changed(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """A colour the item had stays after the switch is off; another foreign colour is refused."""
    set_free_fields(jackets, ["colour"])
    item = new_jacket(db_session, group, jackets, colour="Bordeaux")
    set_free_fields(jackets, [])

    update_item(
        db_session,
        item,
        ItemValues(
            name="Paradejacke",
            number=item.number,
            category_id=jackets.id,
            details={"colour": "Bordeaux"},
        ),
    )
    assert (item.name, item.details["colour"]) == ("Paradejacke", "Bordeaux")

    with pytest.raises(InventoryError) as error:
        update_item(
            db_session,
            item,
            ItemValues(
                name="Paradejacke",
                number=item.number,
                category_id=jackets.id,
                details={"colour": "Grün"},
            ),
        )
    assert error.value.field == "details.colour"


def test_without_category_no_colour_is_taken(db_session: Session, group: Group) -> None:
    """Without a category no field is free, so a colour is refused as well."""
    with pytest.raises(InventoryError) as error:
        new_jacket(db_session, group, None, colour="Grün")

    assert error.value.field == "details.colour"


def test_set_free_fields_keeps_form_order_and_refuses_unknown_keys(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """``set_free_fields`` stores keys once in form order; unknown keys fail at ``free_fields``."""
    assert set_free_fields(jackets, ["colour", "size", "colour"]) == ["size", "colour"]
    assert jackets.free_fields == ["size", "colour"]

    for bad in (["material"], [1]):
        with pytest.raises(InventoryError) as error:
            set_free_fields(jackets, bad)  # type: ignore[list-item]
        assert error.value.field == "free_fields"


def test_removing_a_size_from_the_list_changes_no_item(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """Items keep a size the list no longer has."""
    item = new_jacket(db_session, group, jackets, size="52")

    set_sizes(jackets, ["48", "50"])
    db_session.commit()

    db_session.expire_all()
    assert db_session.get(InventoryItem, item.id).details["size"] == "52"


def test_learn_values_adds_missing_values_once(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """Imports add sizes and colours the lists lack at their end, a listed one is no news."""
    details = {"size": "54", "colour": "schwarz"}

    assert [(f.key, v) for f, v in missing_values(jackets, "clothing", details)] == [("size", "54")]
    added = learn_values(jackets, "clothing", {"size": "54", "colour": "Bordeaux"})

    assert [(f.key, v) for f, v in added] == [("size", "54"), ("colour", "Bordeaux")]
    assert jackets.size_options == ["48", "50", "52", "54"]
    assert jackets.value_options == {"colour": ["Dunkelblau", "Schwarz", "Bordeaux"], "cut": CUTS}


def test_extend_lists_takes_any_size_and_adds_it_to_the_list(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """``create_item(extend_lists=True)`` adds an unknown size to the list instead of refusing."""
    item = create_item(
        db_session,
        group,
        "clothing",
        ItemValues(name="Jacke", category_id=jackets.id, details={"size": "60"}),
        extend_lists=True,
    )

    assert item.details["size"] == "60"
    assert jackets.size_options[-1] == "60"


def test_value_lists_are_checked_like_sizes(db_session: Session, group: Group) -> None:
    """Too long colours and lists for fields the area lacks are refused."""
    jackets = create_category(db_session, group, "clothing", "Jacken")
    brass = create_category(db_session, group, "instrument", "Blech")

    with pytest.raises(InventoryError) as error:
        set_options(jackets, "colour", ["x" * 101])
    assert error.value.field == "value_options.colour"
    with pytest.raises(InventoryError):
        set_options(brass, "colour", ["Gold"])
    with pytest.raises(InventoryError):
        set_free_fields(brass, ["size"])
    assert set_options(jackets, "colour", [" Rot ", "rot", "Blau"]) == ["Rot", "Blau"]


def test_the_value_of_other_is_never_a_list_value(db_session: Session, group: Group) -> None:
    """``__other__`` is the option "Andere…" of the form, so no list may hold it."""
    jackets = create_category(db_session, group, "clothing", "Jacken")

    with pytest.raises(InventoryError) as error:
        set_options(jackets, "size", ["48", "__other__"])
    assert error.value.field == "size_options"


# --- web: categories ----------------------------------------------------------------------------


def test_categories_page_stores_chips_new_values_and_the_switch(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """The chips keep their order, new values come last, the switch turns on other sizes."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={
            "name": "Jacken",
            "prefix": "U",
            "sizes_sent": "1",
            "opt_size": ["52", "48"],
            "new_size": "54, 56",
            "opt_colour": ["Schwarz"],
            "new_colour": "Bordeaux",
            "free_size": "1",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    again = stored(db_session, jackets)
    assert again.size_options == ["52", "48", "54", "56"]
    assert again.value_options == {"colour": ["Schwarz", "Bordeaux"]}
    assert again.free_fields == ["size"]


def test_categories_page_stores_the_switch_of_the_colour_alone(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """``free_colour=1`` stores only ``colour`` in ``free_fields``; the size stays closed."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={
            "name": "Jacken",
            "prefix": "U",
            "sizes_sent": "1",
            "opt_size": ["48", "50", "52"],
            "opt_colour": ["Dunkelblau", "Schwarz"],
            "free_colour": "1",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert stored(db_session, jackets).free_fields == ["colour"]


def test_the_button_of_a_chip_removes_the_value_without_javascript(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """× sends ``remove_size``: the value leaves the list, the page returns to the category."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={
            "name": "Jacken",
            "prefix": "U",
            "sizes_sent": "1",
            "opt_size": ["48", "50", "52"],
            "opt_colour": ["Dunkelblau", "Schwarz"],
            "remove_size": "50",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    # Back on the page of the category (#509)
    assert response.headers["location"] == f"{WEB}/categories/{jackets.id}"
    again = stored(db_session, jackets)
    assert again.size_options == ["48", "52"]
    assert again.value_options == {"colour": ["Dunkelblau", "Schwarz"]}
    assert again.free_fields == []


def test_categories_page_shows_chips_and_switch_for_clothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """Each value is a chip with a button ×; the switch is there for clothing only."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/categories/{jackets.id}").text

    assert 'name="opt_size" value="50"' in page
    assert 'name="opt_colour" value="Schwarz"' in page
    assert 'name="remove_size" value="50"' in page
    assert f'id="cat-{jackets.id}-free-size"' in page
    assert f'id="cat-{jackets.id}-free-colour"' in page
    assert page.count('class="nw-cat-free"') == 1  # styled as 44 px switches (#500)
    assert "Andere Größen erlauben" in page
    assert "Andere Farben erlauben" in page
    new = client.get(f"{WEB}/categories/new?area=clothing").text
    assert 'id="new-clothing-free-size"' in new
    assert 'id="new-clothing-free-colour"' in new
    # Instruments list no extra field, only the unit every area lists (#527)
    instrument = client.get(f"{WEB}/categories/new?area=instrument").text
    assert "new-instrument-free-size" not in instrument
    assert 'id="new-instrument-free-unit"' in instrument
    assert "js/inventory-tags.js" in page


# --- web: item form and the route of the fields -------------------------------------------------


def test_form_offers_the_values_of_the_category_and_other_only_where_allowed(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """Sizes and colours without "Andere…"; ``free_fields`` adds it to the field named there."""
    log_in(client, keeper, settings)

    fields = client.get(f"{WEB}/clothing/fields", params={"category_id": str(jackets.id)})

    assert fields.status_code == 200
    text = fields.text
    size_select = text.split('name="detail_size"', 1)[1].split("</select>", 1)[0]
    colour_select = text.split('name="detail_colour"', 1)[1].split("</select>", 1)[0]
    assert '<option value="50"' in size_select
    assert "__other__" not in size_select
    assert '<option value="Schwarz"' in colour_select
    assert "__other__" not in colour_select
    assert 'name="detail_colour_other"' not in text
    assert 'name="detail_size_other"' not in text
    assert ">Größe<" in text

    set_free_fields(jackets, ["size"])
    db_session.commit()
    freed = client.get(f"{WEB}/clothing/fields", params={"category_id": str(jackets.id)}).text
    assert 'name="detail_size_other"' in freed
    freed_colour = freed.split('name="detail_colour"', 1)[1].split("</select>", 1)[0]
    assert "__other__" not in freed_colour


def test_form_without_category_asks_to_choose_one(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The new form starts without category: the size says to choose one first."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing/new").text

    assert "Erst Kategorie wählen." in page
    assert 'hx-get="/g/beispiel/inventory/clothing/fields"' in page


def test_form_names_the_missing_list_of_each_field(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A category without lists links its page as "Größen …" and "Farben … anlegen"."""
    empty = create_category(db_session, group, "clothing", "Westen")
    db_session.commit()
    log_in(client, keeper, settings)

    page = " ".join(client.get(f"{WEB}/clothing/fields?category_id={empty.id}").text.split())

    assert "Die Kategorie hat noch keine Größen." in page
    assert "Die Kategorie hat noch keine Farben." in page
    assert "Größen unter Kategorien anlegen" in page
    assert "Farben unter Kategorien anlegen" in page
    # The link opens the page of the category (#509)
    assert f'href="/g/beispiel/inventory/categories/{empty.id}"' in page


def test_form_shows_an_old_size_as_not_listed_and_keeps_it_on_saving(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """An old size outside the list is the chosen option; saving the form keeps it."""
    set_free_fields(jackets, ["size"])
    item = new_jacket(db_session, group, jackets, size="58")
    set_free_fields(jackets, [])
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing/{item.id}/edit").text
    assert '<option value="58" selected>58 (nicht in der Liste)</option>' in page

    saved = client.post(
        f"{WEB}/clothing/{item.id}/edit",
        data={
            "name": "Uniformjacke",
            "number": item.number,
            "category_id": str(jackets.id),
            "quantity": "1",
            "detail_size": "58",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.expire_all()
    assert db_session.get(InventoryItem, item.id).details["size"] == "58"


def test_form_refuses_a_foreign_size_at_the_field_and_takes_other_colours(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    jackets: InventoryCategory,
) -> None:
    """A size outside the list is a 400 at the size; "Andere…" for the colour needs its switch."""
    log_in(client, keeper, settings)
    data = {"name": "Uniformjacke", "category_id": str(jackets.id), "quantity": "1"}

    refused = client.post(f"{WEB}/clothing", data={**data, "detail_size": "58"})
    assert refused.status_code == 400
    assert 'id="detail_size-error"' in refused.text

    closed = client.post(
        f"{WEB}/clothing",
        data={
            **data,
            "detail_size": "50",
            "detail_colour": "__other__",
            "detail_colour_other": "Bordeaux",
        },
    )
    assert closed.status_code == 400
    assert 'id="detail_colour-error"' in closed.text

    set_free_fields(jackets, ["colour"])
    db_session.commit()
    created = client.post(
        f"{WEB}/clothing",
        data={
            **data,
            "detail_size": "50",
            "detail_colour": "__other__",
            "detail_colour_other": "Bordeaux",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    assert item.details == {"size": "50", "colour": "Bordeaux"}


def test_fields_route_is_404_for_non_members_and_403_without_write_right(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    jackets: InventoryCategory,
) -> None:
    """The route needs ``inventar.schreiben`` like the form; outsiders get 404."""
    url = f"{WEB}/clothing/fields"
    log_in(client, member_with(db_session, group, [READ], "Lena Leser"), settings)
    assert client.get(url).status_code == 403

    log_in(client, make_user(db_session, "Nora Nachbar"), settings)
    assert client.get(url).status_code == 404


def test_fields_route_shows_nothing_of_another_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
) -> None:
    """A category of another group counts as none, an item of another group is 404."""
    other = make_group(db_session, "muster")
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    foreign = create_category(db_session, other, "clothing", "Fremde Jacken")
    set_sizes(foreign, ["XXL-Geheim"])
    foreign_item = make_inventory_item(db_session, other, "Fremde Jacke", area="clothing")
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing/fields", params={"category_id": str(foreign.id)})
    assert page.status_code == 200
    assert "XXL-Geheim" not in page.text
    assert "Erst Kategorie wählen." in page.text

    item_url = f"{WEB}/clothing/fields?item_id={foreign_item.id}"
    assert client.get(item_url).status_code == 404


# --- API ----------------------------------------------------------------------------------------


def test_api_reads_and_writes_free_fields_and_value_options(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """POST and PATCH store switch and lists, GET shows them with the field properties."""
    headers = auth(idp, keeper)

    created = client.post(
        f"{API}/categories",
        json={
            "area": "clothing",
            "name": "Hüte",
            "size_options": ["56", "58"],
            "free_fields": ["size"],
            "value_options": {"colour": ["Schwarz", "schwarz", "Grau"]},
        },
        headers=headers,
    )
    assert created.status_code == 201
    body = created.json()
    assert body["free_fields"] == ["size"]
    assert body["value_options"] == {"colour": ["Schwarz", "Grau"]}
    fields = {field["key"]: field for field in body["fields"]}
    assert fields["size"]["listed"] is True
    assert fields["colour"]["listed"] is True
    assert "free" not in fields["size"]

    patched = client.patch(
        f"{API}/categories/{body['id']}",
        json={"free_fields": [], "value_options": {}},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["free_fields"] == []
    assert patched.json()["value_options"] == {}
    assert patched.json()["size_options"] == ["56", "58"]

    wrong = client.patch(
        f"{API}/categories/{body['id']}",
        json={"value_options": {"tuning": ["B"]}},
        headers=headers,
    )
    assert wrong.status_code == 422


def test_api_free_fields_are_written_and_unknown_keys_are_422(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """POST and PATCH store ``free_fields``: absent keeps, null clears, an unknown key is 422."""
    headers = auth(idp, keeper)

    created = client.post(
        f"{API}/categories",
        json={"area": "clothing", "name": "Hüte", "free_fields": ["colour"]},
        headers=headers,
    )
    assert created.status_code == 201
    body = created.json()
    assert body["free_fields"] == ["colour"]
    url = f"{API}/categories/{body['id']}"

    kept = client.patch(url, json={"name": "Hüte neu"}, headers=headers)
    assert kept.json()["free_fields"] == ["colour"]
    both = client.patch(url, json={"free_fields": ["colour", "size"]}, headers=headers)
    assert both.json()["free_fields"] == ["size", "colour"]
    refused = client.patch(url, json={"free_fields": None}, headers=headers)
    assert refused.status_code == 422
    cleared = client.patch(url, json={"free_fields": []}, headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["free_fields"] == []

    wrong_post = client.post(
        f"{API}/categories",
        json={"area": "clothing", "name": "Mützen", "free_fields": ["material"]},
        headers=headers,
    )
    wrong_patch = client.patch(url, json={"free_fields": ["material"]}, headers=headers)
    in_instruments = client.post(
        f"{API}/categories",
        json={"area": "instrument", "name": "Blech", "free_fields": ["size"]},
        headers=headers,
    )
    assert wrong_post.status_code == 422
    assert wrong_patch.status_code == 422
    assert in_instruments.status_code == 422


def test_api_refuses_a_colour_outside_the_list_without_free_colour(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    idp: FakeIdp,
    jackets: InventoryCategory,
) -> None:
    """A foreign colour is 422 at ``details.colour``, a listed one 201, free after the switch."""
    headers = auth(idp, keeper)
    item = {"area": "clothing", "name": "Jacke", "category_id": str(jackets.id)}

    refused = client.post(
        f"{API}/items", json={**item, "details": {"colour": "Grün"}}, headers=headers
    )
    listed = client.post(
        f"{API}/items", json={**item, "details": {"colour": "Schwarz"}}, headers=headers
    )
    client.patch(
        f"{API}/categories/{jackets.id}", json={"free_fields": ["colour"]}, headers=headers
    )
    freed = client.post(
        f"{API}/items", json={**item, "details": {"colour": "Grün"}}, headers=headers
    )

    assert refused.status_code == 422
    assert "Farbe" in refused.json()["detail"]["message"]
    assert listed.status_code == 201
    assert freed.status_code == 201


def test_api_refuses_a_size_outside_the_list_with_422(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    idp: FakeIdp,
    jackets: InventoryCategory,
) -> None:
    """Creating an item with a size the category does not list is 422, a listed one 201."""
    headers = auth(idp, keeper)
    item = {"area": "clothing", "name": "Jacke", "category_id": str(jackets.id)}

    refused = client.post(f"{API}/items", json={**item, "details": {"size": "58"}}, headers=headers)
    created = client.post(f"{API}/items", json={**item, "details": {"size": "50"}}, headers=headers)

    assert refused.status_code == 422
    assert created.status_code == 201


# --- Excel import -------------------------------------------------------------------------------


def test_excel_import_adds_unknown_sizes_to_the_list_and_names_them(
    db_session: Session, group: Group, jackets: InventoryCategory
) -> None:
    """An old list with a size the category lacks goes through; the report names the size."""
    ensure_default_categories(db_session, group)
    sheets = book(
        {
            "Uniformen": [
                ["Inventar-Nr.", "Unterkategorie", "Gegenstand", "Größe", "Farbe / Ausführung"],
                ["U-0001", "Jacken", "Uniformjacke", "58", "Schwarz"],
                ["U-0002", "Jacken", "Uniformjacke", "50", "Bordeaux"],
            ]
        }
    )

    report = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)

    assert report.errors == 0
    assert [(v.category, v.field, v.value) for v in report.new_values] == [
        ("Jacken", "Größe", "58"),
        ("Jacken", "Farbe / Ausführung", "Bordeaux"),
    ]
    apply_import(db_session, group, report, None)
    again = stored(db_session, jackets)
    assert again.size_options == ["48", "50", "52", "58"]
    assert again.value_options["colour"] == ["Dunkelblau", "Schwarz", "Bordeaux"]


def test_excel_import_names_no_value_for_a_list_that_is_full(
    db_session: Session, group: Group
) -> None:
    """A list with MAX_OPTIONS values, or one the report fills up, names no further new value."""
    ensure_default_categories(db_session, group)
    full = create_category(db_session, group, "clothing", "Jacken")
    set_options(full, "colour", [f"Farbe {n}" for n in range(MAX_OPTIONS)])
    room = create_category(db_session, group, "clothing", "Hosen")
    set_options(room, "colour", [f"Farbe {n}" for n in range(MAX_OPTIONS - 1)])
    db_session.commit()
    sheets = book(
        {
            "Uniformen": [
                ["Inventar-Nr.", "Unterkategorie", "Gegenstand", "Farbe / Ausführung"],
                ["U-0001", "Jacken", "Uniformjacke", "Neon"],
                ["U-0002", "Hosen", "Uniformhose", "Erste"],
                ["U-0003", "Hosen", "Uniformhose", "Zweite"],
            ]
        }
    )

    report = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)

    assert report.errors == 0
    # Jacken is full, Hosen has room for one value only: the first one is named, the second not
    assert [(v.category, v.value) for v in report.new_values] == [("Hosen", "Erste")]
