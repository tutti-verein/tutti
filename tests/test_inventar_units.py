# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the units of the inventory as a list per category (#527).

Covers the service ("Stück" always allowed and never listed, a unit outside the list refused
unless the category allows other units or the item had it before, only "Stück" without
category), the page "Kategorien" with the chips "Einheiten", the select of the unit in the item
form and its htmx route, the JSON API (422 at ``unit``) and the Excel import, which adds unknown
units to the list. The default "Stück" is stored in German and only shown translated (#579).
Groups and names are invented (Beispielstadt).
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.helpers import log_in
from tests.test_inventar_field_values import (  # noqa: F401 (fixtures)
    API,
    WEB,
    auth,
    group,
    idp,
    jackets,
    keeper,
    stored,
)
from tests.test_inventar_import import book
from tutti import i18n
from tutti.config import Settings
from tutti.display_text import shown_unit
from tutti.models import Group, InventoryCategory, InventoryItem, User
from tutti.modules.inventar.excel_import.service import analyze, apply_import, suggest_plan
from tutti.modules.inventar.field_values import (
    UNIT_KEY,
    check_value_options,
    options_of,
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


def new_stock(
    db: Session, owner: Group, category: InventoryCategory | None, unit: str | None
) -> InventoryItem:
    """Creates a stock of ties through the service, with all checks.

    :param db: Database session of the test.
    :param owner: The group.
    :param category: Its category, ``None`` for none.
    :param unit: The unit as entered.
    :return: The item.
    """
    return create_item(
        db,
        owner,
        "clothing",
        ItemValues(
            name="Krawatte",
            category_id=category.id if category else None,
            quantity=20,
            unit=unit,
        ),
    )


@pytest.fixture
def pairs(db_session: Session, jackets: InventoryCategory) -> InventoryCategory:  # noqa: F811
    """Gives the category "Jacken" the units "Paar" and "Satz".

    :param db_session: Database session of the test.
    :param jackets: The category.
    :return: The category.
    """
    set_options(jackets, UNIT_KEY, ["Paar", "Satz"])
    db_session.commit()
    return jackets


# --- service ------------------------------------------------------------------------------------


def test_empty_and_stueck_are_always_allowed(
    db_session: Session,
    group: Group,  # noqa: F811
    jackets: InventoryCategory,  # noqa: F811
) -> None:
    """Without a list, an empty unit and any spelling of "Stück" become "Stück"."""
    assert new_stock(db_session, group, jackets, None).unit == "Stück"
    assert new_stock(db_session, group, jackets, " stück ").unit == "Stück"
    assert new_stock(db_session, group, None, "").unit == "Stück"


def test_a_listed_unit_takes_the_spelling_of_the_list(
    db_session: Session,
    group: Group,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """A unit of the list is stored as the list spells it."""
    assert new_stock(db_session, group, pairs, "paar").unit == "Paar"


def test_a_unit_outside_the_list_is_refused_unless_allowed(
    db_session: Session,
    group: Group,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """Another unit is 422 at ``unit``; with ``unit`` in ``free_fields`` it is taken."""
    with pytest.raises(InventoryError) as refused:
        new_stock(db_session, group, pairs, "Meter")
    assert refused.value.field == "unit"
    db_session.rollback()

    set_free_fields(pairs, [UNIT_KEY])
    assert new_stock(db_session, group, pairs, "Meter").unit == "Meter"


def test_without_category_only_stueck(db_session: Session, group: Group) -> None:  # noqa: F811
    """An item without category may not get another unit."""
    with pytest.raises(InventoryError) as refused:
        new_stock(db_session, group, None, "Paar")
    assert refused.value.field == "unit"


def test_an_old_unit_stays_until_it_is_changed(
    db_session: Session,
    group: Group,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """A unit the item had before the list existed stays when the item is saved again."""
    item = new_stock(db_session, group, pairs, "Paar")
    item.unit = "Dutzend"
    db_session.flush()

    update_item(
        db_session,
        item,
        ItemValues(
            name="Krawatte", number=item.number, category_id=pairs.id, quantity=20, unit="Dutzend"
        ),
    )
    assert item.unit == "Dutzend"
    with pytest.raises(InventoryError):
        update_item(
            db_session,
            item,
            ItemValues(
                name="Krawatte", number=item.number, category_id=pairs.id, quantity=20, unit="Kiste"
            ),
        )


def test_stueck_is_never_part_of_a_list(
    db_session: Session,
    jackets: InventoryCategory,  # noqa: F811
) -> None:
    """A list sent with "Stück" drops it, case and spaces aside."""
    assert set_options(jackets, UNIT_KEY, ["Stück", "Paar", " stück"]) == ["Paar"]
    assert check_value_options("clothing", {"unit": ["STÜCK", "Rolle"]}) == {"unit": ["Rolle"]}


def test_imports_learn_units_but_never_stueck(
    db_session: Session,
    group: Group,  # noqa: F811
    jackets: InventoryCategory,  # noqa: F811
) -> None:
    """``extend_lists`` takes any unit and adds it to the list, "Stück" stays out."""
    for unit in ("Rolle", "Stück", "rolle"):
        create_item(
            db_session,
            group,
            "clothing",
            ItemValues(name="Band", category_id=jackets.id, unit=unit),
            extend_lists=True,
        )
    assert options_of(jackets, UNIT_KEY) == ["Rolle"]


# --- pages --------------------------------------------------------------------------------------


def test_categories_page_shows_the_units(
    client: TestClient,
    settings: Settings,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """The page of a category shows its units as chips with the switch for other units."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/categories/{pairs.id}").text

    assert "Einheiten" in page
    assert 'name="opt_unit" value="Paar"' in page
    assert "Andere Einheiten erlauben" in page
    assert "z. B. Meter, Rolle, Paar" in page


def test_categories_page_stores_units_and_the_switch(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    jackets: InventoryCategory,  # noqa: F811
) -> None:
    """New units land in ``value_options["unit"]``, "Stück" not; the switch sets ``free_fields``."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{jackets.id}",
        data={
            "name": "Jacken",
            "prefix": "U",
            "sizes_sent": "1",
            "opt_size": ["48", "50", "52"],
            "opt_colour": ["Dunkelblau"],
            "new_unit": "Paar, Stück",
            "free_unit": "1",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    again = stored(db_session, jackets)
    assert again.value_options["unit"] == ["Paar"]
    assert again.free_fields == ["unit"]


def test_form_offers_stueck_first_then_the_units(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """The htmx route swaps the unit out of band: "Stück" first, the list, "Andere…" if allowed."""
    log_in(client, keeper, settings)

    text = client.get(f"{WEB}/clothing/fields", params={"category_id": str(pairs.id)}).text

    assert 'id="unit-field" hx-swap-oob="true"' in text
    select_html = text.split('name="unit"', 1)[1].split("</select>", 1)[0]
    assert select_html.index(">Stück<") < select_html.index(">Paar<") < select_html.index(">Satz<")
    assert "__other__" not in select_html

    set_free_fields(pairs, [UNIT_KEY])
    db_session.commit()
    freed = client.get(f"{WEB}/clothing/fields", params={"category_id": str(pairs.id)}).text
    assert 'name="unit_other"' in freed


def test_form_saves_a_unit_and_refuses_one_outside_the_list(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """Without JavaScript the select is sent as is; another unit shows an error at the field."""
    log_in(client, keeper, settings)
    form = {"name": "Handschuhe", "category_id": str(pairs.id), "quantity": "4"}

    saved = client.post(f"{WEB}/clothing", data={**form, "unit": "Paar"})
    refused = client.post(f"{WEB}/clothing", data={**form, "unit": "Kiste"})

    assert saved.status_code in (200, 303)
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.name == "Handschuhe")).one()
    assert item.unit == "Paar"
    assert refused.status_code == 400
    assert 'id="unit-error"' in refused.text


def test_shown_unit_translates_only_the_default() -> None:
    """ "Stück" and an empty unit follow the language, a unit of the group stays as entered."""
    token = i18n.set_language("en")
    try:
        assert [shown_unit(u) for u in ("Stück", "stück ", "", None, "Paar")] == [
            "pcs",
            "pcs",
            "pcs",
            "pcs",
            "Paar",
        ]
    finally:
        i18n.reset_language(token)
    token = i18n.set_language("de")
    try:
        assert shown_unit("Stück") == shown_unit(None) == "Stück"
    finally:
        i18n.reset_language(token)


def test_english_pages_show_the_default_unit_translated(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    idp,  # noqa: F811, ANN001
    pairs: InventoryCategory,
) -> None:
    """In English the select and the list show "pcs", the value and the API stay "Stück"."""
    new_stock(db_session, group, pairs, None)
    db_session.commit()
    log_in(client, keeper, settings)
    english = {"Accept-Language": "en"}
    params = {"category_id": str(pairs.id)}

    fields_en = client.get(f"{WEB}/clothing/fields", params=params, headers=english).text
    fields_de = client.get(f"{WEB}/clothing/fields", params=params).text
    listing_en = client.get(f"{WEB}/clothing", headers=english).text
    listing_de = client.get(f"{WEB}/clothing").text
    items = client.get(f"{API}/items", headers={**auth(idp, keeper), **english}).json()

    select_en = fields_en.split('name="unit"', 1)[1].split("</select>", 1)[0]
    assert '<option value="Stück" selected>pcs</option>' in select_en
    assert ">Stück<" not in select_en
    assert '<option value="Stück" selected>Stück</option>' in fields_de
    assert "20 pcs" in listing_en
    assert "20 Stück" not in listing_en
    assert "20 Stück" in listing_de
    stock = db_session.scalars(select(InventoryItem).where(InventoryItem.name == "Krawatte")).one()
    assert stock.unit == "Stück"
    assert {item["unit"] for item in items["items"] if item["name"] == "Krawatte"} == {"Stück"}


def test_english_form_saves_stueck_and_names_it_in_errors(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """The English form stores the option value "Stück"; its error names "pcs (Stück)"."""
    log_in(client, keeper, settings)
    english = {"Accept-Language": "en"}
    form = {"name": "Handschuhe", "category_id": str(pairs.id), "quantity": "4", "unit": "Stück"}

    saved = client.post(f"{WEB}/clothing", data=form, headers=english)
    refused = client.post(
        f"{WEB}/clothing", data={"name": "Fliege", "unit": "Paar"}, headers=english
    )

    assert saved.status_code in (200, 303)
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.name == "Handschuhe")).one()
    assert item.unit == "Stück"
    assert refused.status_code == 400
    error = refused.text.split('id="unit-error"', 1)[1].split("</div>", 1)[0]
    assert "Without a category" in error
    assert "pcs (Stück)" in error


def test_english_loan_pages_show_pcs(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """The loan form and the stock section of the detail page name the default unit in English."""
    stock = new_stock(db_session, group, pairs, None)
    db_session.commit()
    log_in(client, keeper, settings)
    english = {"Accept-Language": "en"}

    form = client.get(
        "/g/beispiel/loans/new",
        params={"kind": "inventar.item", "object_id": stock.id},
        headers=english,
    )
    client.post(
        "/g/beispiel/loans",
        data={
            "kind": "inventar.item",
            "object_id": str(stock.id),
            "recipient": "Frieda Muster",
            "quantity": "4",
        },
        headers=english,
        follow_redirects=False,
    )
    detail = client.get(f"{WEB}/clothing/{stock.id}", headers=english)

    assert "free: 20 of 20 pcs" in " ".join(form.text.split())
    detail_text = " ".join(detail.text.split())
    assert "4 of 20 pcs issued" in detail_text
    assert "20 pcs" in detail_text
    assert "Stück" not in detail_text.split("<main", 1)[-1]


# --- API ----------------------------------------------------------------------------------------


def test_api_checks_the_unit_against_the_list(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    idp,  # noqa: F811, ANN001
    pairs: InventoryCategory,
) -> None:
    """A unit outside the list is 422 at ``unit``; the category API lists the units."""
    headers = auth(idp, keeper)
    item = {"area": "clothing", "name": "Handschuhe", "category_id": str(pairs.id)}

    refused = client.post(f"{API}/items", json={**item, "unit": "Kiste"}, headers=headers)
    created = client.post(f"{API}/items", json={**item, "unit": "paar"}, headers=headers)
    categories = client.get(f"{API}/categories", headers=headers).json()["categories"]

    assert refused.status_code == 422
    assert "Einheit „Kiste“" in refused.text
    assert created.status_code == 201
    assert created.json()["unit"] == "Paar"
    listed = next(c for c in categories if c["id"] == str(pairs.id))
    assert listed["value_options"]["unit"] == ["Paar", "Satz"]


def test_api_error_names_the_stored_default_unit(
    client: TestClient,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    idp,  # noqa: F811, ANN001
) -> None:
    """In English the 422 names "pcs (Stück)", so a client knows to send "Stück" (#579)."""
    headers = auth(idp, keeper)
    item = {"area": "clothing", "name": "Fliege", "unit": "Paar"}

    english = client.post(f"{API}/items", json=item, headers={**headers, "Accept-Language": "en"})
    german = client.post(f"{API}/items", json=item, headers=headers)
    fixed = client.post(f"{API}/items", json={**item, "unit": "Stück"}, headers=headers)

    assert english.status_code == german.status_code == 422
    assert "pcs (Stück)" in english.text
    assert "„Stück“" in german.text
    assert "pcs" not in german.text
    assert fixed.status_code == 201
    assert fixed.json()["unit"] == "Stück"


# --- Excel import -------------------------------------------------------------------------------


def test_excel_import_adds_unknown_units_and_names_them(
    db_session: Session,
    group: Group,  # noqa: F811
    jackets: InventoryCategory,  # noqa: F811
) -> None:
    """An old list with a unit the category lacks goes through; "Stück" is never named."""
    ensure_default_categories(db_session, group)
    sheets = book(
        {
            "Uniformen": [
                ["Inventar-Nr.", "Unterkategorie", "Gegenstand", "Größe", "Einheit"],
                ["U-0001", "Jacken", "Uniformjacke", "50", "Paar"],
                ["U-0002", "Jacken", "Uniformjacke", "52", "Stück"],
            ]
        }
    )

    report = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)

    assert report.errors == 0
    assert [(v.category, v.field, v.value) for v in report.new_values] == [
        ("Jacken", "Einheit", "Paar")
    ]
    apply_import(db_session, group, report, None)
    assert stored(db_session, jackets).value_options["unit"] == ["Paar"]


def test_imports_take_the_spelling_of_the_list(
    db_session: Session,
    group: Group,  # noqa: F811
    pairs: InventoryCategory,
) -> None:
    """An imported unit the list has in another case gets the spelling of the list."""
    item = create_item(
        db_session,
        group,
        "clothing",
        ItemValues(name="Handschuhe", category_id=pairs.id, unit="paar"),
        extend_lists=True,
    )
    assert item.unit == "Paar"
    assert options_of(pairs, UNIT_KEY) == ["Paar", "Satz"]


def test_api_patch_keeps_the_units_when_value_options_leaves_them_out(
    client: TestClient,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    idp,  # noqa: F811, ANN001
    pairs: InventoryCategory,
) -> None:
    """``value_options`` without ``unit`` keeps the units; with ``unit`` it replaces them."""
    headers = auth(idp, keeper)
    url = f"{API}/categories/{pairs.id}"

    kept = client.patch(url, json={"value_options": {"colour": ["Schwarz"]}}, headers=headers)
    replaced = client.patch(url, json={"value_options": {"unit": ["Satz"]}}, headers=headers)

    assert kept.status_code == 200
    assert kept.json()["value_options"]["unit"] == ["Paar", "Satz"]
    assert replaced.status_code == 200
    assert replaced.json()["value_options"] == {"unit": ["Satz"]}


def test_api_patch_to_another_category_keeps_an_old_unit(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    keeper: User,  # noqa: F811
    idp,  # noqa: F811, ANN001
    pairs: InventoryCategory,
) -> None:
    """Moving an item to a category without its unit keeps the unit, sent or left out."""
    headers = auth(idp, keeper)
    other = create_category(db_session, group, "clothing", "Hüte")
    db_session.commit()
    created = client.post(
        f"{API}/items",
        json={
            "area": "clothing",
            "name": "Handschuhe",
            "category_id": str(pairs.id),
            "unit": "Paar",
        },
        headers=headers,
    ).json()
    url = f"{API}/items/{created['id']}"

    left_out = client.patch(url, json={"category_id": str(other.id)}, headers=headers)
    sent = client.patch(url, json={"category_id": str(pairs.id), "unit": "Paar"}, headers=headers)
    back = client.patch(url, json={"category_id": str(other.id), "unit": "Paar"}, headers=headers)

    assert left_out.status_code == 200
    assert left_out.json()["unit"] == "Paar"
    assert sent.status_code == 200
    assert back.status_code == 200
    assert back.json()["unit"] == "Paar"
