# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the lists of makers, models, locations and shops of the inventory (#490).

Covers the service (closed lists, old values stay, a model needs its maker, imports extend), the
item form with its selects and the htmx route ``…/{type_path}/models``, the pages and forms that
maintain the lists (makers and models on "Kategorien", the page "Standorte"), the shop
list shared by items and score sets, the stocktaking select, the JSON API (422, the list routes),
the Excel import, the account export and import, and the demo seed. Groups and names are invented
(Beispielstadt, Musterhausen).
"""

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tests.test_inventar_import import book
from tests.test_inventar_pages import member_with, shared_editor
from tutti.config import Settings
from tutti.groups.account_export import _value_list_data
from tutti.groups.account_import import _import_value_lists
from tutti.models import Group, InventoryItem, Role, ScoreSet, ShareLevel, User
from tutti.modules.inventar.access import READ
from tutti.modules.inventar.excel_import.service import analyze, apply_import, suggest_plan
from tutti.modules.inventar.service import (
    InventoryError,
    ItemValues,
    create_item,
    update_item,
)
from tutti.modules.inventar.sharing import set_grant
from tutti.purchase import PurchaseValues
from tutti.value_lists import (
    LOCATION,
    MANUFACTURER,
    MODEL,
    SHOP,
    model_scope,
    read_list,
    set_list,
    set_manufacturers,
)

WEB = "/g/beispiel/inventory"
LIST = f"{WEB}/instruments"
API = "/api/v1/g/beispiel/inventory"
MAKER = "Blechwerk Beispiel"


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
def lists(db_session: Session, group: Group) -> None:
    """Fills the lists of the group: two makers with models, two locations, one shop.

    :param db_session: Database session of the test.
    :param group: The group.
    """
    set_manufacturers(db_session, group.id, "instrument", [MAKER, "Holzklang Muster"])
    set_list(db_session, group.id, MODEL, model_scope("instrument", MAKER), ["TH-300", "TH-400"])
    set_list(db_session, group.id, MODEL, model_scope("instrument", "Holzklang Muster"), ["KL-20"])
    set_list(db_session, group.id, LOCATION, "", ["Probenraum", "Lager"])
    set_list(db_session, group.id, SHOP, "", ["Musikhaus Muster"])
    db_session.commit()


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


def horn(db: Session, group: Group, **values: object) -> InventoryItem:
    """Creates an instrument through the service with all checks.

    :param db: Database session of the test.
    :param group: The group.
    :param values: Fields of ``ItemValues`` besides the name.
    :return: The item.
    """
    return create_item(db, group, "instrument", ItemValues(name="Tenorhorn", **values))  # type: ignore[arg-type]


def form(**values: str) -> dict[str, str]:
    """Builds a filled item form, every field sent like a browser does.

    :param values: Values that differ from the defaults.
    :return: Form data.
    """
    return {"name": "Tenorhorn", "number": "", "quantity": "1", "category_id": ""} | values


# --- service ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("lists")
def test_listed_values_are_taken_in_the_spelling_of_the_lists(
    db_session: Session, group: Group
) -> None:
    """Maker, model, location and shop keep the spelling of their list."""
    item = horn(
        db_session,
        group,
        manufacturer="blechwerk  beispiel",
        model="th-300",
        location="probenraum",
        purchase=PurchaseValues(purchase_shop="musikhaus muster"),
    )

    assert (item.manufacturer, item.model, item.location, item.purchase_shop) == (
        MAKER,
        "TH-300",
        "Probenraum",
        "Musikhaus Muster",
    )


@pytest.mark.usefixtures("lists")
@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"manufacturer": "Fremdfabrik"}, "manufacturer"),
        ({"manufacturer": MAKER, "model": "XY-1"}, "model"),
        ({"manufacturer": MAKER, "model": "KL-20"}, "model"),
        ({"model": "TH-300"}, "model"),
        ({"location": "Dachboden"}, "location"),
        ({"purchase": PurchaseValues(purchase_shop="Fremdladen")}, "purchase_shop"),
    ],
)
def test_a_value_outside_its_list_is_refused_at_its_field(
    db_session: Session, group: Group, values: dict[str, object], field: str
) -> None:
    """The lists are closed; the models are those of the chosen maker, and a model needs one."""
    with pytest.raises(InventoryError) as error:
        horn(db_session, group, **values)

    assert error.value.field == field


@pytest.mark.usefixtures("lists")
def test_an_old_value_outside_the_lists_stays_until_it_is_changed(
    db_session: Session, group: Group
) -> None:
    """An item keeps values that left their lists; a changed value must be listed."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300", location="Lager")
    set_manufacturers(db_session, group.id, "instrument", ["Holzklang Muster"])
    set_list(db_session, group.id, LOCATION, "", ["Probenraum"])
    values = ItemValues(
        name="Tenorhorn",
        number=item.number,
        manufacturer=MAKER,
        model="TH-300",
        location="Lager",
        note="geändert",
    )

    update_item(db_session, item, values)

    assert (item.manufacturer, item.model, item.location) == (MAKER, "TH-300", "Lager")
    with pytest.raises(InventoryError) as error:
        update_item(
            db_session, item, ItemValues(name="Tenorhorn", number=item.number, location="Keller")
        )
    assert error.value.field == "location"


@pytest.mark.usefixtures("lists")
def test_a_changed_maker_needs_a_model_of_the_new_maker(db_session: Session, group: Group) -> None:
    """The old model does not follow a new maker, the pair stays only as it was."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300")

    with pytest.raises(InventoryError) as error:
        update_item(
            db_session,
            item,
            ItemValues(
                name="Tenorhorn",
                number=item.number,
                manufacturer="Holzklang Muster",
                model="TH-300",
            ),
        )
    assert error.value.field == "model"

    update_item(
        db_session,
        item,
        ItemValues(
            name="Tenorhorn", number=item.number, manufacturer="Holzklang Muster", model="KL-20"
        ),
    )
    assert (item.manufacturer, item.model) == ("Holzklang Muster", "KL-20")


def test_imports_extend_the_lists_instead_of_refusing(db_session: Session, group: Group) -> None:
    """With ``extend_lists`` unknown values join their lists, a model under its maker."""
    item = create_item(
        db_session,
        group,
        "instrument",
        ItemValues(
            name="Tuba",
            manufacturer="Tonwerk Muster",
            model="TW-1",
            location="Dachboden",
            purchase=PurchaseValues(purchase_shop="Fachhandel Beispiel"),
        ),
        extend_lists=True,
    )

    assert item.model == "TW-1"
    assert read_list(db_session, group.id, MANUFACTURER, "instrument") == ["Tonwerk Muster"]
    assert read_list(db_session, group.id, MODEL, model_scope("instrument", "Tonwerk Muster")) == [
        "TW-1"
    ]
    assert read_list(db_session, group.id, LOCATION) == ["Dachboden"]
    assert read_list(db_session, group.id, SHOP) == ["Fachhandel Beispiel"]


def test_make_inventory_item_needs_no_lists(db_session: Session, group: Group) -> None:
    """The test factory goes through the extending path like a seed."""
    assert make_inventory_item(db_session, group, "Posaune").name == "Posaune"


# --- item form and the route of the models ------------------------------------------------------


@pytest.mark.usefixtures("lists")
def test_form_offers_selects_and_no_free_text(
    client: TestClient, settings: Settings, keeper: User
) -> None:
    """Maker, model, location and shop are selects of the lists, without a text field."""
    log_in(client, keeper, settings)

    page = client.get(f"{LIST}/new").text

    for name in ("manufacturer", "model", "location", "purchase_shop"):
        assert re.search(rf'<select class="form-select"[^>]* id="{name}" name="{name}"', page)
        assert f'<input class="form-control" id="{name}"' not in page
    maker_select = page.split('name="manufacturer"', 1)[1].split("</select>", 1)[0]
    assert f'<option value="{MAKER}"' in maker_select
    assert 'hx-get="/g/beispiel/inventory/instruments/models"' in page
    assert '<option value="Probenraum"' in page
    assert '<option value="Musikhaus Muster"' in page


def test_form_names_the_missing_lists_and_links_to_them(
    client: TestClient, settings: Settings, keeper: User
) -> None:
    """Without lists the form says so and links to the pages that maintain them."""
    log_in(client, keeper, settings)

    page = client.get(f"{LIST}/new").text

    assert "Noch kein Hersteller angelegt." in page
    assert "Erst einen Hersteller wählen." in page
    assert "Noch kein Standort angelegt." in page
    assert "Noch kein Shop angelegt." in page
    assert "/g/beispiel/inventory/categories?area=instrument#makers" in page
    assert "/g/beispiel/inventory/locations" in page
    assert "/g/beispiel/admin/shops" in page


@pytest.mark.usefixtures("lists")
def test_models_route_lists_the_models_of_the_chosen_maker(
    client: TestClient, settings: Settings, keeper: User
) -> None:
    """The htmx route answers with the selects for the maker and drops a foreign model."""
    log_in(client, keeper, settings)

    part = client.get(
        f"{LIST}/models", params={"manufacturer": "Holzklang Muster", "model": "TH-300"}
    )

    assert part.status_code == 200
    model_select = part.text.split('name="model"', 1)[1].split("</select>", 1)[0]
    assert '<option value="KL-20"' in model_select
    assert "TH-300" not in model_select
    none = client.get(f"{LIST}/models", params={"manufacturer": ""}).text
    assert "Erst einen Hersteller wählen." in none


@pytest.mark.usefixtures("lists")
def test_models_route_keeps_the_pair_of_the_item_being_changed(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A model outside its list stays selectable for the item that has it, as "not listed"."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300")
    set_list(db_session, group.id, MODEL, model_scope("instrument", MAKER), ["TH-400"])
    db_session.commit()
    log_in(client, keeper, settings)

    part = client.get(
        f"{LIST}/models", params={"manufacturer": MAKER, "model": "TH-300", "item_id": str(item.id)}
    ).text

    assert "TH-300 (nicht in der Liste)" in part


def test_models_route_is_404_for_outsiders_and_403_without_write_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The route needs ``inventar.schreiben`` like the form; an unknown item is 404."""
    url = f"{LIST}/models"
    log_in(client, member_with(db_session, group, [READ], "Lena Leser"), settings)
    assert client.get(url).status_code == 403

    log_in(client, make_user(db_session, "Nora Nachbar"), settings)
    assert client.get(url).status_code == 404


def test_models_route_shows_nothing_of_another_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The models of another group's maker are unknown here, its items are 404."""
    other = make_group(db_session, "muster")
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    set_manufacturers(db_session, other.id, "instrument", ["Geheimwerk"])
    set_list(db_session, other.id, MODEL, model_scope("instrument", "Geheimwerk"), ["GW-9"])
    foreign = make_inventory_item(db_session, other, "Fremdes Horn")
    db_session.commit()
    log_in(client, keeper, settings)

    part = client.get(f"{LIST}/models", params={"manufacturer": "Geheimwerk"})
    assert "GW-9" not in part.text
    assert client.get(f"{LIST}/models?item_id={foreign.id}").status_code == 404


@pytest.mark.usefixtures("lists")
def test_creating_an_item_takes_listed_values_and_refuses_others(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The form saves listed values and shows a refused value at its field, others stay."""
    log_in(client, keeper, settings)

    refused = client.post(LIST, data=form(manufacturer="Fremdfabrik", location="Lager"))
    assert refused.status_code == 400
    assert "steht nicht in der Liste" in refused.text
    assert "Fremdfabrik (nicht in der Liste)" in refused.text
    assert db_session.scalars(select(InventoryItem)).first() is None

    created = client.post(
        LIST,
        data=form(
            manufacturer=MAKER, model="TH-400", location="Lager", purchase_shop="Musikhaus Muster"
        ),
        follow_redirects=False,
    )
    assert created.status_code == 303
    item = db_session.scalars(select(InventoryItem)).one()
    assert (item.manufacturer, item.model, item.location, item.purchase_shop) == (
        MAKER,
        "TH-400",
        "Lager",
        "Musikhaus Muster",
    )

    shop = client.post(LIST, data=form(purchase_shop="Fremdladen"))
    assert shop.status_code == 400
    assert 'id="purchase_shop-error"' in shop.text
    # What is wrong with the other purchase fields stands at them too (#1260, #1264)
    for day in ("2999-01-01", "0026-01-01"):
        page = client.post(LIST, data=form(purchase_date=day))
        assert page.status_code == 400
        assert page.text.count('class="alert alert-danger"') == 1
        field = page.text.index('name="purchase_date"')
        assert field < page.text.index('id="purchase_date-error"')


@pytest.mark.usefixtures("lists")
def test_editing_shows_an_old_value_as_not_listed_and_keeps_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The form of an item with an old location offers it as "(nicht in der Liste)"."""
    item = horn(db_session, group, location="Lager")
    set_list(db_session, group.id, LOCATION, "", ["Probenraum"])
    db_session.commit()
    log_in(client, keeper, settings)

    page = client.get(f"{LIST}/{item.id}/edit").text
    assert '<option value="Lager" selected>Lager (nicht in der Liste)</option>' in page

    saved = client.post(
        f"{LIST}/{item.id}/edit",
        data=form(number=item.number, location="Lager"),
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.refresh(item)
    assert item.location == "Lager"


# --- pages that maintain the lists --------------------------------------------------------------


def test_categories_tab_saves_makers_and_models(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The tab of an area keeps makers as chips and the models of each maker below them."""
    log_in(client, keeper, settings)

    saved = client.post(
        f"{WEB}/makers",
        data={
            "area": "instrument",
            "opt_manufacturer": [MAKER],
            "new_manufacturer": "Tonwerk Muster, tonwerk muster",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    assert saved.headers["location"].endswith("/inventory/categories?area=instrument#makers")
    assert read_list(db_session, group.id, MANUFACTURER, "instrument") == [MAKER, "Tonwerk Muster"]

    models = client.post(
        f"{WEB}/makers/models",
        data={"area": "instrument", "manufacturer": MAKER, "new_model": "TH-300; TH-400"},
        follow_redirects=False,
    )
    assert models.status_code == 303
    assert models.headers["location"].endswith("#models-1")
    assert read_list(db_session, group.id, MODEL, model_scope("instrument", MAKER)) == [
        "TH-300",
        "TH-400",
    ]
    page = client.get(f"{WEB}/categories", params={"area": "instrument"}).text
    assert "Hersteller und Modelle" in page
    assert 'name="opt_manufacturer" value="Tonwerk Muster"' in page
    assert 'name="opt_model" value="TH-400"' in page
    assert "Modelle von Blechwerk Beispiel" in page


def test_the_button_of_a_chip_removes_the_maker_and_its_models(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    lists: None,
) -> None:
    """Without JavaScript × sends the form; the model list of the removed maker goes with it."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/makers",
        data={
            "area": "instrument",
            "opt_manufacturer": [MAKER, "Holzklang Muster"],
            "remove_manufacturer": MAKER,
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert read_list(db_session, group.id, MANUFACTURER, "instrument") == ["Holzklang Muster"]
    assert read_list(db_session, group.id, MODEL, model_scope("instrument", MAKER)) == []


def test_maker_forms_refuse_what_cannot_be_stored(
    client: TestClient, settings: Settings, group: Group, keeper: User, lists: None
) -> None:
    """A value that is too long is shown with the message, so is a maker off the list or no area."""
    log_in(client, keeper, settings)

    long = client.post(f"{WEB}/makers", data={"area": "instrument", "new_manufacturer": "x" * 201})
    assert long.status_code == 400
    assert "länger als 200 Zeichen" in long.text
    assert 'name="new_manufacturer"' in long.text

    unlisted = client.post(
        f"{WEB}/makers/models",
        data={"area": "instrument", "manufacturer": "Fremdwerk", "new_model": "X"},
    )
    assert unlisted.status_code == 400
    # The area comes from the form: a bad request, not a 404 (like the form of a category)
    for path in ("makers", "makers/models"):
        nowhere = client.post(f"{WEB}/{path}", data={"area": "gibtsnicht"})
        assert nowhere.status_code == 400
        assert "Bitte einen Bereich wählen." in nowhere.text


def test_list_pages_need_the_write_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Reading members get 403, outsiders 404, on the page and on every form."""
    for path in ("locations", "makers", "makers/models"):
        log_in(client, member_with(db_session, group, [READ], f"Lena {path}"), settings)
        assert client.post(f"{WEB}/{path}", data={"area": "instrument"}).status_code == 403
    assert client.get(f"{WEB}/locations").status_code == 403
    log_in(client, make_user(db_session, "Nora Nachbar"), settings)
    assert client.get(f"{WEB}/locations").status_code == 404
    assert client.post(f"{WEB}/makers", data={"area": "instrument"}).status_code == 404


def test_locations_page_keeps_the_chips(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The page lists the locations, saves new ones and removes one with the button ×."""
    log_in(client, keeper, settings)
    assert client.get(f"{WEB}/locations").status_code == 200

    client.post(f"{WEB}/locations", data={"new_location": "Probenraum, Lager"})
    assert read_list(db_session, group.id, LOCATION) == ["Probenraum", "Lager"]
    page = client.get(f"{WEB}/locations").text
    assert 'name="opt_location" value="Lager"' in page
    assert "Standorte" in page

    client.post(
        f"{WEB}/locations",
        data={"opt_location": ["Probenraum", "Lager"], "remove_location": "lager"},
    )
    assert read_list(db_session, group.id, LOCATION) == ["Probenraum"]
    too_long = client.post(f"{WEB}/locations", data={"new_location": "y" * 201})
    assert too_long.status_code == 400


def test_list_pages_highlight_save_only_after_a_change(
    client: TestClient, settings: Settings, group: Group, keeper: User
) -> None:
    """Locations, shops and makers start with an outline save button (#521)."""
    log_in(client, keeper, settings)
    for path in (f"{WEB}/locations", "/g/beispiel/admin/shops", f"{WEB}/categories"):
        page = client.get(path).text
        assert "data-highlight-save" in page, path
        assert 'class="btn btn-outline-secondary" data-save-button' in page, path
        assert "js/save-highlight.js" in page, path

    refused = client.post(f"{WEB}/locations", data={"new_location": "y" * 201}).text
    assert 'class="btn btn-primary" data-save-button' in refused


def test_the_administration_lists_the_new_pages(
    client: TestClient, settings: Settings, group: Group, keeper: User
) -> None:
    """The sidebar of the administration links "Standorte" and "Shops & Händler"."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/locations").text

    assert 'href="/g/beispiel/inventory/locations"' in page
    assert 'href="/g/beispiel/admin/shops"' in page


# --- shop list shared with the score sets ------------------------------------------------------


def test_shop_page_opens_for_either_module_and_is_403_without(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever may write in the inventory or the score archive maintains the one shop list."""
    for permissions in (
        ["inventar.lesen", "inventar.schreiben"],
        ["noten.lesen", "noten.schreiben"],
    ):
        user = member_with(db_session, group, permissions, f"Mit {permissions[1]}")
        log_in(client, user, settings)
        assert client.get("/g/beispiel/admin/shops").status_code == 200
    reader = member_with(db_session, group, ["inventar.lesen", "noten.lesen"], "Lena Leser")
    log_in(client, reader, settings)
    assert client.get("/g/beispiel/admin/shops").status_code == 403
    assert client.post("/g/beispiel/admin/shops", data={"new_shop": "X"}).status_code == 403
    log_in(client, make_user(db_session, "Nora Nachbar"), settings)
    assert client.get("/g/beispiel/admin/shops").status_code == 404


def test_one_shop_list_serves_items_and_score_sets(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A shop saved on the page is chosen on the item form and on the form of a score set."""
    editor = make_user(db_session, "Nele Notenwart")
    add_member(db_session, group, editor, Role.EDITOR)
    score_set = make_score_set(db_session, group, archive_number="A-1")
    log_in(client, keeper, settings)
    saved = client.post(
        "/g/beispiel/admin/shops", data={"new_shop": "Musikhaus Muster, Notenversand Muster"}
    )
    assert saved.status_code == 200 or saved.status_code == 303
    assert read_list(db_session, group.id, SHOP) == ["Musikhaus Muster", "Notenversand Muster"]
    assert '<option value="Notenversand Muster"' in client.get(f"{LIST}/new").text

    log_in(client, editor, settings)
    edit = f"/g/beispiel/scores/{score_set.id}/edit"
    page = client.get(edit).text
    assert '<option value="Notenversand Muster"' in page
    assert (
        'name="purchase_shop"' in page
        and '<input class="form-control" id="purchase_shop"' not in page
    )
    data = {"title": "Böhmischer Traum", "archive_number": "A-1", "status": "complete"}
    refused = client.post(edit, data=data | {"purchase_shop": "Fremdladen"})
    assert refused.status_code == 400
    assert "steht nicht in der Liste" in refused.text
    ok = client.post(
        edit, data=data | {"purchase_shop": "notenversand muster"}, follow_redirects=False
    )
    assert ok.status_code == 303
    db_session.refresh(score_set)
    assert score_set.purchase_shop == "Notenversand Muster"


def test_a_score_set_keeps_an_old_shop_outside_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Saving a score set with its old shop works, the form shows it as not listed."""
    editor = make_user(db_session, "Nele Notenwart")
    add_member(db_session, group, editor, Role.EDITOR)
    score_set = make_score_set(db_session, group, archive_number="A-1")
    score_set.purchase_shop = "Alter Laden"
    db_session.commit()
    log_in(client, editor, settings)
    edit = f"/g/beispiel/scores/{score_set.id}/edit"

    assert "Alter Laden (nicht in der Liste)" in client.get(edit).text
    ok = client.post(
        edit,
        data={
            "title": "Böhmischer Traum",
            "archive_number": "A-1",
            "status": "complete",
            "purchase_shop": "Alter Laden",
        },
        follow_redirects=False,
    )

    assert ok.status_code == 303


# --- stocktaking --------------------------------------------------------------------------------


@pytest.mark.usefixtures("lists")
def test_the_stocktaking_filters_by_a_listed_location(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The start form of a count chooses the location from the list."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/counts").text

    select_html = page.split('name="location"', 1)[1].split("</select>", 1)[0]
    assert '<option value="Probenraum"' in select_html
    assert '<option value="">Alle Standorte</option>' in page


@pytest.mark.usefixtures("lists")
def test_the_stocktaking_form_keeps_the_location_after_an_error(
    client: TestClient, settings: Settings, keeper: User
) -> None:
    """The list spells a location in its case; one outside the list stays selected as such."""
    log_in(client, keeper, settings)

    listed = client.post(f"{WEB}/counts", data={"area": "gibtsnicht", "location": "probenraum"})
    unlisted = client.post(f"{WEB}/counts", data={"area": "gibtsnicht", "location": "Dachboden"})

    assert listed.status_code == unlisted.status_code == 400
    assert '<option value="Probenraum" selected>' in listed.text
    assert '<option value="Dachboden" selected>Dachboden (nicht in der Liste)</option>' in (
        unlisted.text
    )


# --- API ----------------------------------------------------------------------------------------


@pytest.mark.usefixtures("lists")
def test_items_api_refuses_values_outside_the_lists_with_422(
    client: TestClient, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """Creating or changing an item with an unlisted value is 422 at its field, listed is 201."""
    headers = auth(idp, keeper)
    body = {"area": "instrument", "name": "Horn"}

    for extra, field in (
        ({"manufacturer": "Fremdfabrik"}, "manufacturer"),
        ({"location": "Dachboden"}, "location"),
        ({"purchase": {"purchase_shop": "Fremdladen"}}, "purchase.purchase_shop"),
        ({"manufacturer": MAKER, "model": "KL-20"}, "model"),
    ):
        refused = client.post(f"{API}/items", json=body | extra, headers=headers)
        assert refused.status_code == 422, extra
        assert "steht nicht in der Liste" in refused.text
        assert [error["field"] for error in refused.json()["detail"]["errors"]] == [field]
    created = client.post(
        f"{API}/items",
        json=body
        | {
            "manufacturer": MAKER,
            "model": "TH-300",
            "location": "Lager",
            "purchase": {"purchase_shop": "Musikhaus Muster"},
        },
        headers=headers,
    )
    assert created.status_code == 201
    item_id = created.json()["id"]
    patch = client.patch(f"{API}/items/{item_id}", json={"location": "Keller"}, headers=headers)
    assert patch.status_code == 422
    ok = client.patch(f"{API}/items/{item_id}", json={"note": "gut"}, headers=headers)
    assert ok.status_code == 200


def test_value_list_api_reads_and_replaces_the_lists(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp, lists: None
) -> None:
    """GET lists everything, PUT replaces one list and is checked like the pages."""
    headers = auth(idp, keeper)

    got = client.get(f"{API}/value-lists", headers=headers)
    assert got.status_code == 200
    assert {
        (entry["kind"], entry["area"], entry["manufacturer"]): entry["values"]
        for entry in got.json()
    } == {
        ("manufacturer", "instrument", None): [MAKER, "Holzklang Muster"],
        ("model", "instrument", MAKER): ["TH-300", "TH-400"],
        ("model", "instrument", "Holzklang Muster"): ["KL-20"],
        ("location", None, None): ["Probenraum", "Lager"],
    }

    put = client.put(
        f"{API}/value-lists/model",
        json={
            "area": "instrument",
            "manufacturer": "blechwerk beispiel",
            "values": ["TH-500", "th-500"],
        },
        headers=headers,
    )
    assert put.status_code == 200
    assert put.json()["values"] == ["TH-500"]
    assert put.json()["manufacturer"] == MAKER
    place = client.put(f"{API}/value-lists/location", json={"values": ["Keller"]}, headers=headers)
    assert place.json()["values"] == ["Keller"]
    makers = client.put(
        f"{API}/value-lists/manufacturer",
        json={"area": "instrument", "values": ["Holzklang Muster"]},
        headers=headers,
    )
    assert makers.status_code == 200
    assert read_list(db_session, group.id, MODEL, model_scope("instrument", MAKER)) == []


def test_value_list_api_refuses_wrong_requests(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp, lists: None
) -> None:
    """Unknown kind 404, shop here 404, wrong scope or values 422, reading member 403 on PUT."""
    headers = auth(idp, keeper)
    put = client.put

    assert put(f"{API}/value-lists/colour", json={"values": []}, headers=headers).status_code == 404
    assert put(f"{API}/value-lists/shop", json={"values": []}, headers=headers).status_code == 404
    assert (
        put(f"{API}/value-lists/manufacturer", json={"values": []}, headers=headers).status_code
        == 422
    )
    unknown_area = {"area": "gibtsnicht", "values": []}
    assert (
        put(f"{API}/value-lists/manufacturer", json=unknown_area, headers=headers).status_code
        == 422
    )
    no_maker = {"area": "instrument", "manufacturer": "Fremdwerk", "values": ["X"]}
    assert put(f"{API}/value-lists/model", json=no_maker, headers=headers).status_code == 422
    assert (
        put(
            f"{API}/value-lists/location",
            json={"area": "instrument", "values": []},
            headers=headers,
        ).status_code
        == 422
    )
    too_long = {"values": ["x" * 201]}
    assert put(f"{API}/value-lists/location", json=too_long, headers=headers).status_code == 422
    reader = member_with(db_session, group, [READ], "Lena Leser")
    reading = auth(idp, reader)
    assert client.get(f"{API}/value-lists", headers=reading).status_code == 200
    assert (
        put(f"{API}/value-lists/location", json={"values": []}, headers=reading).status_code == 403
    )


def test_shop_api_reads_and_replaces_the_shop_list(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """Every member reads the list, whoever may write in a purchase module replaces it."""
    headers = auth(idp, keeper)

    put = client.put(
        "/api/v1/g/beispiel/shops", json={"values": ["Musikhaus Muster", "x"]}, headers=headers
    )
    assert put.status_code == 200
    assert put.json() == {"values": ["Musikhaus Muster", "x"], "editable": True}
    assert read_list(db_session, group.id, SHOP) == ["Musikhaus Muster", "x"]
    assert (
        client.put(
            "/api/v1/g/beispiel/shops", json={"values": ["y" * 201]}, headers=headers
        ).status_code
        == 422
    )

    member = make_user(db_session, "Mia Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    reading = auth(idp, member)
    got = client.get("/api/v1/g/beispiel/shops", headers=reading)
    assert got.json() == {"values": ["Musikhaus Muster", "x"], "editable": False}
    assert (
        client.put("/api/v1/g/beispiel/shops", json={"values": []}, headers=reading).status_code
        == 403
    )


def test_the_old_suggest_fields_are_gone(
    client: TestClient, settings: Settings, group: Group, keeper: User
) -> None:
    """Maker, model, location and shop have no suggestions any more."""
    log_in(client, keeper, settings)

    for field in (
        "inventar.manufacturer",
        "inventar.model",
        "inventar.location",
        "inventar.purchase_shop",
        "noten.purchase_shop",
    ):
        assert client.get(f"/g/beispiel/suggest/{field}", params={"q": "a"}).status_code == 404


# --- Excel import, account export, seed ---------------------------------------------------------


def test_excel_import_adds_unknown_values_to_the_lists_and_names_them(
    db_session: Session, group: Group
) -> None:
    """An old list with unknown makers, models, locations and shops goes through and is named."""
    set_manufacturers(db_session, group.id, "instrument", [MAKER])
    set_list(db_session, group.id, LOCATION, "", ["Probenraum"])
    sheets = book(
        {
            "Instrumente": [
                ["Inventar-Nr.", "Gegenstand", "Hersteller", "Modell", "Standort", "Händler"],
                ["IN-1", "Tuba", MAKER, "TU-1", "Probenraum", "Fachhandel Beispiel"],
                ["IN-2", "Horn", "Tonwerk Muster", "TW-1", "Dachboden", "fachhandel beispiel"],
            ]
        }
    )

    report = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)

    assert report.errors == 0
    assert report.new_manufacturers == ["Instrumente: Tonwerk Muster"]
    assert report.new_models == [
        "Instrumente · Blechwerk Beispiel: TU-1",
        "Instrumente · Tonwerk Muster: TW-1",
    ]
    assert report.new_locations == ["Dachboden"]
    assert report.new_shops == ["Fachhandel Beispiel"]
    apply_import(db_session, group, report, None)
    assert read_list(db_session, group.id, MANUFACTURER, "instrument") == [MAKER, "Tonwerk Muster"]
    assert read_list(db_session, group.id, MODEL, model_scope("instrument", MAKER)) == ["TU-1"]
    assert read_list(db_session, group.id, LOCATION) == ["Probenraum", "Dachboden"]
    assert read_list(db_session, group.id, SHOP) == ["Fachhandel Beispiel"]


def test_account_export_carries_the_lists(db_session: Session, group: Group, lists: None) -> None:
    """The lists leave with the export and come back in the order they had, before the objects."""
    exported = _value_list_data(db_session, group)
    target = make_group(db_session, "ziel")
    # A former key of an area counts as today's key
    exported.append({"kind": "manufacturer", "scope": "uniform", "values": ["Trachten Beispiel"]})
    exported.append({"kind": "colour", "scope": "", "values": ["Rot"]})
    notes: list[str] = []

    _import_value_lists(db_session, target, exported, notes)

    assert read_list(db_session, target.id, MANUFACTURER, "instrument") == [
        MAKER,
        "Holzklang Muster",
    ]
    assert read_list(db_session, target.id, MODEL, model_scope("instrument", MAKER)) == [
        "TH-300",
        "TH-400",
    ]
    assert read_list(db_session, target.id, LOCATION) == ["Probenraum", "Lager"]
    assert read_list(db_session, target.id, SHOP) == ["Musikhaus Muster"]
    assert read_list(db_session, target.id, MANUFACTURER, "clothing") == ["Trachten Beispiel"]
    assert len(notes) == 1
    # An export before #490 has no lists
    _import_value_lists(db_session, group, None, notes)


def test_imported_lists_are_checked_like_the_pages(db_session: Session, group: Group) -> None:
    """A list with wrong values is skipped with a note."""
    notes: list[str] = []

    _import_value_lists(
        db_session,
        group,
        [
            {"kind": "shop", "scope": "", "values": ["ok", 5]},
            {"kind": "location", "scope": "", "values": ["z" * 300]},
            "text",
        ],
        notes,
    )

    assert read_list(db_session, group.id, SHOP) == []
    assert len(notes) == 2


def test_the_demo_seed_fills_the_lists(db_session: Session, group: Group) -> None:
    """The seed names makers, models, locations and shops, one location leaves the list again."""
    from tutti.seed.inventar import LEFT_OUT_LOCATION, seed_inventory

    seed_inventory(db_session, group)

    assert "Blechwerk Beispiel" in read_list(db_session, group.id, MANUFACTURER, "instrument")
    assert read_list(
        db_session, group.id, MODEL, model_scope("instrument", "Holzklang Muster")
    ) == [
        "KL-20",
        "KL-30",
    ]
    assert LEFT_OUT_LOCATION not in read_list(db_session, group.id, LOCATION)
    assert "Dachboden" in read_list(db_session, group.id, LOCATION)
    assert "Musikhaus Muster" in read_list(db_session, group.id, SHOP)
    garage = db_session.scalars(
        select(InventoryItem).where(InventoryItem.location == LEFT_OUT_LOCATION)
    ).first()
    assert garage is not None
    assert db_session.scalar(select(ScoreSet.id).limit(1)) is None


# --- a model needs its maker (#490) ------------------------------------------------------------


@pytest.mark.usefixtures("lists")
def test_clearing_the_maker_refuses_the_old_model_but_imports_do_not_refuse(
    db_session: Session, group: Group
) -> None:
    """A model without a maker is refused at ``model``, also when it is the item's old model."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300")
    cleared = ItemValues(name="Tenorhorn", number=item.number, manufacturer=None, model="TH-300")

    with pytest.raises(InventoryError) as error:
        update_item(db_session, item, cleared)
    assert error.value.field == "model"

    # Imports never refuse
    update_item(db_session, item, cleared, extend_lists=True)
    assert item.model == "TH-300"


@pytest.mark.usefixtures("lists")
def test_a_legacy_model_without_a_maker_stays_while_unchanged(
    db_session: Session, group: Group
) -> None:
    """An item that never had a maker keeps its old model on save, a new model is refused."""
    item = make_inventory_item(db_session, group, "Altes Horn")
    item.model = "Altmodell"
    db_session.flush()
    keep = ItemValues(name="Altes Horn", number=item.number, model="Altmodell", note="x")

    update_item(db_session, item, keep)
    assert item.model == "Altmodell"
    with pytest.raises(InventoryError) as error:
        update_item(
            db_session,
            item,
            ItemValues(name="Altes Horn", number=item.number, model="Neumodell"),
        )
    assert error.value.field == "model"


@pytest.mark.usefixtures("lists")
def test_api_patch_clearing_the_maker_with_the_old_model_is_422(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """``PATCH`` with ``manufacturer: null`` and the old model is refused at ``model``."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300")
    db_session.commit()
    headers = auth(idp, keeper)

    refused = client.patch(
        f"{API}/items/{item.id}", json={"manufacturer": None, "model": "TH-300"}, headers=headers
    )
    assert refused.status_code == 422
    assert "zuerst einen Hersteller" in refused.text
    cleared = client.patch(
        f"{API}/items/{item.id}", json={"manufacturer": None, "model": None}, headers=headers
    )
    assert cleared.status_code == 200


# --- shared items use the lists of the owner (#490) -------------------------------------------


@pytest.mark.usefixtures("lists")
def test_a_partner_with_level_write_sees_and_is_checked_against_the_owners_lists(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Form, models route and saving use the owner's lists; the partner's own are never shown."""
    item = horn(db_session, group, manufacturer=MAKER, model="TH-300", location="Lager")
    youth, _ = shared_editor(client, settings, db_session, group)
    set_manufacturers(db_session, youth.id, "instrument", ["Jugendwerk"])
    set_list(db_session, youth.id, MODEL, model_scope("instrument", "Jugendwerk"), ["JW-1"])
    set_list(db_session, youth.id, MODEL, model_scope("instrument", MAKER), ["JUGEND-X"])
    set_list(db_session, youth.id, LOCATION, "", ["Jugendkeller"])
    set_list(db_session, youth.id, SHOP, "", ["Jugendshop"])
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    base = f"/g/jugend/inventory/instruments/{item.id}"

    page = client.get(f"{base}/edit").text
    assert MAKER in page and "Holzklang Muster" in page
    assert "Probenraum" in page and "Musikhaus Muster" in page
    for foreign in ("Jugendwerk", "Jugendkeller", "Jugendshop", "JUGEND-X"):
        assert foreign not in page
    models = client.get(
        "/g/jugend/inventory/instruments/models",
        params={"manufacturer": MAKER, "item_id": str(item.id)},
    ).text
    assert "TH-400" in models
    assert "JUGEND-X" not in models and "JW-1" not in models

    refused = client.post(
        f"{base}/edit", data=form(number=item.number, manufacturer=MAKER, location="Jugendkeller")
    )
    assert refused.status_code == 400
    assert "steht nicht in der Liste" in refused.text
    db_session.refresh(item)
    assert item.location == "Lager"
    saved = client.post(
        f"{base}/edit",
        data=form(number=item.number, manufacturer=MAKER, model="TH-400", location="Probenraum"),
        follow_redirects=False,
    )
    assert saved.status_code == 303
    db_session.refresh(item)
    assert (item.model, item.location) == ("TH-400", "Probenraum")


def test_a_partner_gets_no_links_to_the_lists_of_the_owner(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With empty lists the hints name the problem but link to no page of the partner group."""
    item = make_inventory_item(db_session, group, "Tuba")
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()

    page = client.get(f"/g/jugend/inventory/instruments/{item.id}/edit").text

    assert "Noch kein Standort angelegt." in page
    for link in (
        "/g/jugend/inventory/locations",
        "/g/jugend/admin/shops",
        "/g/jugend/inventory/categories",
    ):
        assert link not in page


def test_a_partner_with_level_read_cannot_open_or_save_the_form(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Level read gives no edit form (403) and no saving, also not with the models route."""
    item = make_inventory_item(db_session, group, "Tuba")
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    base = f"/g/jugend/inventory/instruments/{item.id}"

    assert client.get(f"{base}/edit").status_code == 403
    assert client.post(f"{base}/edit", data=form(number=item.number)).status_code == 403
