# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the sizes of clothing parts in the inventory: web pages and JSON API (#211).

Covers that the page "Größen" is gone (#491), the size and name filters of the list, the size
fields of the categories page and its forms, the JSON routes ``/inventory/sizes``,
``items?size=`` and the size fields of the category routes, and the size suggestions. Groups
and names are invented (Beispielstadt, Musterhausen).
"""

import re
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_loans import put_loan
from tests.test_inventar_pages import member_with
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    User,
)
from tutti.modules.inventar.access import ISSUE, READ
from tutti.modules.inventar.maintenance import MaintenanceValues, create_record
from tutti.modules.inventar.service import create_category
from tutti.modules.inventar.sizes import set_sizes
from tutti.modules.inventar.stats import overview_figures

WEB = "/g/beispiel/inventory"
API = "/api/v1/g/beispiel/inventory"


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
def reader(db_session: Session, group: Group) -> User:
    """Creates a member whose only right is ``inventar.lesen``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [READ], "Lena Leser")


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


def jacket(db: Session, group: Group, size: str, **extra: int) -> InventoryItem:
    """Creates a uniform jacket of a size.

    :param db: Database session of the test.
    :param group: The group.
    :param size: Size of the jacket.
    :param extra: ``quantity`` of the item.
    :return: The item.
    """
    return make_inventory_item(
        db, group, "Uniformjacke", area="clothing", details={"size": size}, **extra
    )


def clothing_category(db: Session, group: Group, name: str = "Jacken") -> InventoryCategory:
    """Creates a clothing category with sizes.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the category.
    :return: The category.
    """
    created = create_category(db, group, "clothing", name)
    set_sizes(created, ["48", "50", "52"])
    db.commit()
    return created


def stored(db: Session, category: InventoryCategory) -> InventoryCategory:
    """Reloads a category from the database.

    :param db: Database session of the test.
    :param category: The category.
    :return: The reloaded category.
    """
    db.expire_all()
    return db.get(InventoryCategory, category.id)  # type: ignore[return-value]


# --- web: no page "Größen" (#491) ------------------------------------------------------------


def test_sizes_page_is_gone_and_the_list_has_no_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """``/inventory/sizes`` no longer exists (#491); the list and the menu do not link to it."""
    jacket(db_session, group, "52")
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing").text

    assert client.get(f"{WEB}/sizes").status_code == 404
    assert f"{WEB}/sizes" not in page
    assert "bi-rulers" not in page


# --- web: list filter ---------------------------------------------------------------------------


def test_clothing_list_filters_by_size_and_offers_the_size_select(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """``?size=52`` lists only items of that size; the select offers the sizes in use."""
    make_inventory_item(db_session, group, "Weste52", area="clothing", details={"size": "52"})
    make_inventory_item(db_session, group, "Weste48", area="clothing", details={"size": "48"})
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/clothing", params={"size": "52"})

    assert response.status_code == 200
    assert "Weste52" in response.text
    assert "Weste48" not in response.text
    assert 'name="size"' in response.text
    assert "<option selected>52</option>" in response.text
    assert "<option >48</option>" in response.text or "<option>48</option>" in response.text


def test_instrument_list_has_no_size_filter(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The list of an area without sizes shows no size select and ignores ``size``."""
    make_inventory_item(db_session, group, "Tuba")
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/instruments", params={"size": "52"})

    assert response.status_code == 200
    assert "Tuba" in response.text
    assert 'name="size"' not in response.text


# --- web: name filter ---------------------------------------------------------------------------


def jacket_stock(db: Session, group: Group) -> InventoryCategory:
    """Sets up jackets: two of 52 (one issued), a children's jacket of 52 and one of 48.

    :param db: Database session of the test.
    :param group: The group.
    :return: The category of all four.
    """
    jackets = clothing_category(db, group)
    items = [
        make_inventory_item(db, group, name, area="clothing", number=number, details={"size": size})
        for name, size, number in [
            ("Uniformjacke", "52", "FREI-52"),
            ("uniformjacke", "52", "AUS-52"),
            ("Uniformjacke Kinder", "52", "KIND-52"),
            ("Uniformjacke", "48", "FREI-48"),
        ]
    ]
    for item in items:
        item.category_id = jackets.id
    db.commit()
    put_loan(db, group, items[1])
    return jackets


def test_list_filters_combine_to_exactly_the_free_pieces_of_one_part_and_size(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Name, category, size and ``status=available`` show the free jacket 52 only."""
    jackets = jacket_stock(db_session, group)
    log_in(client, keeper, settings)
    link = f"{WEB}/clothing?" + urlencode(
        {"name": "uniformjacke", "category": jackets.id, "size": "52", "status": "available"}
    )

    response = client.get(link)

    assert response.status_code == 200
    assert "FREI-52" in response.text
    assert "AUS-52" not in response.text
    assert "KIND-52" not in response.text
    assert "FREI-48" not in response.text


def test_clothing_list_filters_by_exact_name_and_shows_the_note(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """``?name=`` lists the exact name only, with the note, a link to all and a hidden input."""
    make_inventory_item(db_session, group, "Uniformjacke", area="clothing", number="EXAKT-1")
    make_inventory_item(db_session, group, "UNIFORMJACKE ", area="clothing", number="EXAKT-2")
    make_inventory_item(db_session, group, "Uniformjacke Kinder", area="clothing", number="KIND-1")
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/clothing", params={"name": "uniformjacke"})

    assert response.status_code == 200
    assert "EXAKT-1" in response.text
    assert "EXAKT-2" in response.text
    assert "KIND-1" not in response.text
    assert "Nur „uniformjacke“" in response.text
    assert "alle anzeigen" in response.text
    assert re.search(r'<input type="hidden" name="name" value="uniformjacke">', response.text)


def test_clothing_list_without_name_shows_no_note(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Without ``name`` the list has neither the note nor the hidden input."""
    make_inventory_item(db_session, group, "Uniformjacke", area="clothing")
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing").text

    assert "alle anzeigen" not in page
    assert 'type="hidden" name="name"' not in page


def test_api_items_list_filters_by_exact_name(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """``?name=`` returns the exact name whatever the case, not "Uniformjacke Kinder"."""
    make_inventory_item(db_session, group, "Uniformjacke", area="clothing")
    make_inventory_item(db_session, group, " UNIFORMJACKE", area="clothing")
    make_inventory_item(db_session, group, "Uniformjacke Kinder", area="clothing")

    response = client.get(
        f"{API}/items", params={"name": "uniformjacke"}, headers=auth(idp, keeper)
    )

    assert response.status_code == 200
    names = sorted(item["name"].strip() for item in response.json()["items"])
    assert names == ["UNIFORMJACKE", "Uniformjacke"]


# --- web: categories ----------------------------------------------------------------------------


def test_categories_page_shows_size_fields_only_for_the_clothing_area(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The new-category form of clothing has size fields, that of instruments has none."""
    log_in(client, keeper, settings)

    clothing = client.get(f"{WEB}/categories/new?area=clothing").text
    instruments = client.get(f"{WEB}/categories/new?area=instrument").text

    assert 'name="size_label"' not in clothing
    assert 'id="new-clothing-new-size"' in clothing
    assert 'id="new-instrument-new-size"' not in instruments


def test_adding_a_category_stores_sizes(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The form stores the sizes split at commas and lines in their order."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories",
        data={
            "area": "clothing",
            "name": "Westen",
            "sizes": "50, 48\n52; 48",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    created = db_session.query(InventoryCategory).filter_by(name="Westen").one()
    assert created.size_options == ["50", "48", "52"]


def test_changing_a_category_without_size_fields_keeps_the_sizes(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A form that sends no size fields renames the category and keeps the sizes."""
    jackets = clothing_category(db_session, group)
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={"name": "Paradejacken", "prefix": "U"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    again = stored(db_session, jackets)
    assert again.name == "Paradejacken"
    assert again.size_options == ["48", "50", "52"]


def test_changing_a_category_with_empty_size_fields_clears_them(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Sent but empty size fields (the form marks them with sizes_sent) clear the sizes."""
    jackets = clothing_category(db_session, group)
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={"name": "Jacken", "prefix": "U", "sizes": "", "sizes_sent": "1"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    again = stored(db_session, jackets)
    assert not again.size_options


def test_a_too_long_size_rerenders_with_400_and_keeps_the_input(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A size over 20 characters is refused with 400, the typed values stay in the fields."""
    log_in(client, keeper, settings)
    too_long = "x" * 21

    response = client.post(
        f"{WEB}/categories",
        data={
            "area": "clothing",
            "name": "Hüte",
            "sizes": f"56, {too_long}",
        },
    )

    assert response.status_code == 400
    assert "länger als 20 Zeichen" in response.text
    # The sent sizes stay as chips of the refused form
    assert f'name="opt_size" value="{too_long}"' in response.text
    assert 'name="opt_size" value="56"' in response.text
    assert db_session.query(InventoryCategory).filter_by(name="Hüte").count() == 0


def test_categories_page_is_403_without_write_right_and_404_for_non_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group, reader: User
) -> None:
    """Changing categories needs ``inventar.schreiben``; outsiders get 404."""
    jackets = clothing_category(db_session, group)
    log_in(client, reader, settings)

    denied = client.post(
        f"{WEB}/categories/{jackets.id}", data={"name": "X", "sizes": "1"}, follow_redirects=False
    )
    assert denied.status_code == 403
    assert stored(db_session, jackets).size_options == ["48", "50", "52"]

    log_in(client, make_user(db_session, "Nora Nachbar"), settings)
    assert client.post(f"{WEB}/categories", data={"area": "clothing"}).status_code == 404


# --- web: suggestions and start page ------------------------------------------------------------


def test_size_suggestions_list_the_category_sizes_first(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """Listed sizes come first in natural order, then sizes only used on items."""
    clothing_category(db_session, group)
    jacket(db_session, group, "XL")
    jacket(db_session, group, "52")
    log_in(client, keeper, settings)

    response = client.get("/g/beispiel/suggest/inventar.size")

    assert response.status_code == 200
    text = response.text
    assert text.index('value="48"') < text.index('value="50"') < text.index('value="52"')
    assert text.index('value="52"') < text.index('value="XL"')


def test_overview_figure_free_clothing_parts_needs_the_issue_right(
    db_session: Session, group: Group
) -> None:
    """The start page figure counts free pieces, leads to free clothing and needs ``ausgeben``."""
    jacket(db_session, group, "52", quantity=2)

    figures = {figure.key: figure for figure in overview_figures(db_session, group)}
    figure = figures["inventar.sizes_free"]

    assert figure.label == "Bekleidungsteile frei"
    assert figure.value == 2
    assert figure.permission == ISSUE
    # The list of clothing with the filter "verfügbar" (#491)
    assert figure.path == "/inventory/clothing?status=available"


# --- api: sizes ---------------------------------------------------------------------------------


def test_api_sizes_gives_counts_to_the_inventarwart(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """With all rights the rows carry total, free, issued and in repair."""
    jacket(db_session, group, "52", quantity=3)
    put_loan(db_session, group, jacket(db_session, group, "52"))
    create_record(
        db_session,
        jacket(db_session, group, "52"),
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=MaintenanceStatus.OPEN, description="Naht"
        ),
    )
    db_session.commit()

    response = client.get(f"{API}/sizes", headers=auth(idp, keeper))

    assert response.status_code == 200
    body = response.json()
    assert body["area"] == "clothing"
    (row,) = body["groups"][0]["rows"]
    assert row == {
        "name": "Uniformjacke",
        "size": "52",
        "total": 5,
        "free": 3,
        "issued": 1,
        "in_repair": 1,
    }
    assert body["groups"][0]["category_name"] is None
    assert body["groups"][0]["shared"] is False


def test_api_sizes_hides_free_and_issued_without_issue_right(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, reader: User
) -> None:
    """A reader gets the total, but ``free``, ``issued`` and ``in_repair`` are null."""
    jacket(db_session, group, "52", quantity=2)

    response = client.get(f"{API}/sizes", headers=auth(idp, reader))

    assert response.status_code == 200
    (row,) = response.json()["groups"][0]["rows"]
    assert (row["total"], row["free"], row["issued"], row["in_repair"]) == (2, None, None, None)


def test_api_sizes_gives_in_repair_to_whoever_may_issue(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """With ausgeben but without schreiben free, issued and in_repair are all set."""
    jacket(db_session, group, "52")
    issuing = member_with(db_session, group, [READ, ISSUE], "Hans Ausgeber")

    response = client.get(f"{API}/sizes", headers=auth(idp, issuing))

    (row,) = response.json()["groups"][0]["rows"]
    assert (row["free"], row["issued"], row["in_repair"]) == (1, 0, 0)


def test_api_sizes_is_422_for_an_area_without_sizes(
    client: TestClient, idp: FakeIdp, group: Group, keeper: User
) -> None:
    """``area=instrument`` is a validation error."""
    response = client.get(f"{API}/sizes", params={"area": "instrument"}, headers=auth(idp, keeper))

    assert response.status_code == 422


def test_api_sizes_is_404_for_a_non_member(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Someone outside the group gets 404."""
    outsider = make_user(db_session, "Nora Nachbar")

    assert client.get(f"{API}/sizes", headers=auth(idp, outsider)).status_code == 404


def test_api_sizes_is_403_for_a_member_without_inventory_rights(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A member without ``inventar.lesen`` gets 403."""
    nobody = member_with(db_session, group, [], "Karl Keinrecht")

    assert client.get(f"{API}/sizes", headers=auth(idp, nobody)).status_code == 403


# --- api: items and categories ------------------------------------------------------------------


def test_api_items_list_filters_by_size(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """``?size=52`` returns only the items of that size, whatever the case of the query."""
    make_inventory_item(db_session, group, "Weste52", area="clothing", details={"size": "52"})
    make_inventory_item(db_session, group, "Weste48", area="clothing", details={"size": "48"})

    response = client.get(f"{API}/items", params={"size": "52"}, headers=auth(idp, keeper))

    assert response.status_code == 200
    assert [item["name"] for item in response.json()["items"]] == ["Weste52"]


def test_api_post_category_stores_size_options(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """POST with ``size_options`` returns them cleaned and stores them."""
    response = client.post(
        f"{API}/categories",
        json={
            "area": "clothing",
            "name": "Hosen",
            "size_options": ["50", " 48 ", "50"],
        },
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["size_options"] == ["50", "48"]
    created = db_session.query(InventoryCategory).filter_by(name="Hosen").one()
    assert created.size_options == ["50", "48"]


def test_api_patch_category_keeps_left_out_sizes_and_an_empty_list_clears_them(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """PATCH without the size fields keeps them; ``[]`` clears the sizes, ``null`` is refused."""
    jackets = clothing_category(db_session, group)
    url = f"{API}/categories/{jackets.id}"

    kept = client.patch(url, json={"name": "Paradejacken"}, headers=auth(idp, keeper))
    assert kept.status_code == 200
    assert kept.json()["size_options"] == ["48", "50", "52"]

    refused = client.patch(url, json={"size_options": None}, headers=auth(idp, keeper))
    assert refused.status_code == 422
    cleared = client.patch(url, json={"size_options": []}, headers=auth(idp, keeper))
    assert cleared.status_code == 200
    assert cleared.json()["size_options"] == []
    again = stored(db_session, jackets)
    assert not again.size_options


def test_api_post_category_with_sizes_in_an_instrument_area_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """Sizes on an instrument category are refused and nothing is stored."""
    response = client.post(
        f"{API}/categories",
        json={"area": "instrument", "name": "Blech", "size_options": ["M"]},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    assert db_session.query(InventoryCategory).filter_by(name="Blech").count() == 0


def test_api_post_category_with_a_too_long_size_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, keeper: User
) -> None:
    """A size over 20 characters is a validation error."""
    response = client.post(
        f"{API}/categories",
        json={"area": "clothing", "name": "Hüte", "size_options": ["x" * 21]},
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
