# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the cut of clothing parts (#493), a listed extra field like size and colour.

Covers the default cuts of new clothing categories (service, page "Kategorien", API,
account import), the closed list with the switch "Andere Schnitte erlauben", the filter "Schnitt"
of the item list (web, API, export, labels), the column "Schnitt" of export and Excel import and
the line below a uniform part on the slip. Groups and names are invented (Beispielstadt,
Musterhausen).
"""

import json
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_accounts import exported_archive, second_account
from tests.test_inventar_export import csv_table
from tests.test_inventar_import import book
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import Account, Group, InventoryCategory, InventoryItem, Role, User
from tutti.modules.inventar.excel_import.service import (
    analyze,
    apply_import,
    suggest_columns,
    suggest_plan,
)
from tutti.modules.inventar.export import columns_for
from tutti.modules.inventar.field_values import set_free_fields, set_options
from tutti.modules.inventar.loans import slip_details
from tutti.modules.inventar.service import (
    InventoryError,
    ItemValues,
    create_category,
    create_item,
    ensure_default_categories,
)
from tutti.modules.inventar.types import CUT_OPTIONS, TYPES_BY_KEY

WEB = "/g/beispiel/inventory"
API = "/api/v1/g/beispiel/inventory"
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


def jacket(
    db: Session, group: Group, category: InventoryCategory | None, **details: str
) -> InventoryItem:
    """Creates a uniform jacket through the service, with all checks of the lists.

    :param db: Database session of the test.
    :param group: The group.
    :param category: Its category, ``None`` for none.
    :param details: Extra fields, e.g. ``cut="Herren"``.
    :return: The item.
    """
    item = create_item(
        db,
        group,
        "clothing",
        ItemValues(
            name="Uniformjacke", category_id=category.id if category else None, details=details
        ),
    )
    db.commit()
    return item


def by_name(db: Session, group: Group) -> dict[str, InventoryCategory]:
    """Loads the categories of a group by name, fresh from the database.

    :param db: Database session of the test.
    :param group: The group.
    :return: Categories by name.
    """
    db.expire_all()
    found = db.scalars(select(InventoryCategory).where(InventoryCategory.group_id == group.id))
    return {category.name: category for category in found}


# --- field and defaults -----------------------------------------------------------------------


def test_clothing_has_a_listed_cut_after_size_and_colour() -> None:
    """The cut is the third listed field of clothing, with its plural and the four defaults."""
    fields = TYPES_BY_KEY["clothing"].fields

    assert [f.key for f in fields] == ["size", "colour", "cut"]
    cut = fields[2]
    assert (cut.label, cut.listed, cut.plural) == ("Schnitt", True, "Schnitte")
    assert list(cut.default_options) == ["Herren", "Damen", "Unisex", "Kinder"]
    assert all(not f.default_options for f in fields[:2])


def test_new_categories_of_clothing_list_the_default_cuts_others_none(
    db_session: Session, group: Group
) -> None:
    """Default categories and a new clothing category start with the cuts, instruments do not."""
    ensure_default_categories(db_session, group)
    hats = create_category(db_session, group, "clothing", "Hüte")
    db_session.commit()

    found = by_name(db_session, group)
    assert found["Uniform"].value_options == {"cut": CUTS}
    assert hats.value_options == {"cut": CUTS}
    assert found["Blechblasinstrument"].value_options == {}
    assert found["Uniform"].free_fields == []


def test_a_cut_outside_the_list_is_refused_unless_the_category_allows_others(
    db_session: Session, group: Group
) -> None:
    """The list is closed: "Tailliert" only with ``cut`` in ``free_fields``.

    A listed cut takes the spelling of the list.
    """
    category = create_category(db_session, group, "clothing", "Jacken")
    db_session.commit()

    assert jacket(db_session, group, category, cut="damen").details["cut"] == "Damen"
    with pytest.raises(InventoryError) as error:
        jacket(db_session, group, category, cut="Tailliert")
    assert error.value.field == "details.cut"
    db_session.rollback()

    set_free_fields(category, ["cut"])
    db_session.commit()
    assert jacket(db_session, group, category, cut="Tailliert").details["cut"] == "Tailliert"
    assert by_name(db_session, group)["Jacken"].value_options == {"cut": CUTS}


# --- page "Kategorien" -----------------------------------------------------------------


def test_categories_page_offers_the_default_cuts_for_a_new_clothing_category(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The form that adds a clothing category shows the four cuts as chips and the switch."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/categories/new?area=clothing").text

    form = page[page.index('id="new-name-clothing"') :]
    form = form[: form.index("</form>")]
    for cut in CUTS:
        assert f'name="opt_cut" value="{cut}"' in form
    assert 'id="new-clothing-free-cut"' in page
    assert "Andere Schnitte erlauben" in page


def test_categories_page_stores_the_cuts_sent_with_a_new_category(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The sent chips become the list; a removed default stays out, the switch is stored."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories",
        data={
            "area": "clothing",
            "name": "Westen",
            "opt_cut": ["Herren", "Damen", "Unisex"],
            "new_cut": "Tailliert",
            "free_cut": "1",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    vests = by_name(db_session, group)["Westen"]
    assert vests.value_options == {"cut": ["Herren", "Damen", "Unisex", "Tailliert"]}
    assert vests.free_fields == ["cut"]


# --- API of the categories ----------------------------------------------------------------------


def test_api_names_the_default_cuts_and_a_new_category_starts_with_them(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """GET shows ``default_options``; POST keeps them without ``value_options``.

    With ``value_options`` only the sent lists count.
    """
    headers = auth(idp, keeper)

    listing = client.get(f"{API}/categories", headers=headers).json()
    areas = {area["key"]: area for area in listing["areas"]}
    fields = {field["key"]: field for field in areas["clothing"]["fields"]}
    assert fields["cut"]["listed"] is True
    assert fields["cut"]["default_options"] == CUTS
    assert fields["size"]["default_options"] == []

    plain = client.post(
        f"{API}/categories", json={"area": "clothing", "name": "Hüte"}, headers=headers
    )
    own = client.post(
        f"{API}/categories",
        json={"area": "clothing", "name": "Hosen", "value_options": {"colour": ["Schwarz"]}},
        headers=headers,
    )
    instruments = client.post(
        f"{API}/categories", json={"area": "instrument", "name": "Hörner"}, headers=headers
    )

    assert plain.status_code == 201
    assert plain.json()["value_options"] == {"cut": CUTS}
    assert own.json()["value_options"] == {"colour": ["Schwarz"]}
    assert instruments.json()["value_options"] == {}


# --- list filter --------------------------------------------------------------------------------


def test_list_filters_clothing_by_cut_and_offers_the_filter_only_there(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The select "Schnitt" lists the cuts in use (defaults first), the filter ignores case."""
    make_inventory_item(
        db_session, group, "Herrenjacke", area="clothing", details={"cut": "Herren"}
    )
    make_inventory_item(db_session, group, "Bluse", area="clothing", details={"cut": "Damen"})
    make_inventory_item(db_session, group, "Weste", area="clothing", details={"cut": "Tailliert"})
    make_inventory_item(db_session, group, "Tuba")
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/clothing").text
    filtered = client.get(
        f"{WEB}/clothing", params={"cut": "damen"}, headers={"HX-Target": "inventory-results"}
    ).text
    instruments = client.get(f"{WEB}/instruments", params={"cut": "Herren"}).text

    select_html = page[page.index('id="cut"') :]
    select_html = select_html[: select_html.index("</select>")]
    assert all(f">{cut}</option>" in select_html for cut in ("Herren", "Damen", "Tailliert"))
    assert select_html.index("Herren") < select_html.index("Damen") < select_html.index("Tailliert")
    assert "Bluse" in filtered
    assert "Herrenjacke" not in filtered
    assert "Weste" not in filtered
    assert 'id="cut"' not in instruments
    # Instruments have no cut, the parameter is ignored there
    assert "Tuba" in instruments


def test_api_list_filters_by_cut(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """``cut`` narrows the API list like the page, whatever the case."""
    make_inventory_item(
        db_session, group, "Herrenjacke", area="clothing", details={"cut": "Herren"}
    )
    make_inventory_item(db_session, group, "Bluse", area="clothing", details={"cut": "Damen"})

    response = client.get(
        f"{API}/items", params={"area": "clothing", "cut": "HERREN"}, headers=auth(idp, keeper)
    )

    assert response.status_code == 200
    assert [item["name"] for item in response.json()["items"]] == ["Herrenjacke"]


def test_export_and_labels_take_the_cut_of_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The filter form sends ``cut`` to export and label page; both narrow like the list."""
    make_inventory_item(
        db_session, group, "Herrenjacke", area="clothing", details={"cut": "Herren"}
    )
    make_inventory_item(db_session, group, "Bluse", area="clothing", details={"cut": "Damen"})
    log_in(client, keeper, settings)

    export = client.get(
        f"{WEB}/export", params={"format": "csv", "area": "clothing", "cut": "Damen"}
    )
    labels = client.get(f"{WEB}/labels", params={"area": "clothing", "cut": "Damen"})

    rows = csv_table(export)
    assert [row["Bezeichnung"] for row in rows] == ["Bluse"]
    assert rows[0]["Schnitt"] == "Damen"
    assert labels.status_code == 200
    assert 'name="cut" value="Damen"' in labels.text


# --- export and import --------------------------------------------------------------------------


def test_the_export_column_of_the_cut_is_found_by_the_import() -> None:
    """Every extra field column of an export, "Schnitt" included, maps back to its key."""
    columns = columns_for(TYPES_BY_KEY["clothing"])
    headers = [label for _, label in columns]

    found = suggest_columns(headers, "items")

    by_key = {key: headers[index] for index, key in found.items()}
    assert by_key["details.cut"] == "Schnitt"
    for key, label in columns:
        if key.startswith("details."):
            assert by_key.get(key) == label, key


def test_excel_import_takes_listed_cuts_and_adds_unknown_ones(
    db_session: Session, group: Group
) -> None:
    """A column "Schnitt" fills the cut; a cut the list lacks joins it and is named."""
    ensure_default_categories(db_session, group)
    db_session.commit()
    sheets = book(
        {
            "Uniformen": [
                ["Inventar-Nr.", "Unterkategorie", "Gegenstand", "Schnitt"],
                ["U-0001", "Uniform", "Uniformjacke", "Herren"],
                ["U-0002", "Uniform", "Uniformbluse", "Tailliert"],
            ]
        }
    )

    report = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)

    assert report.errors == 0
    assert [(v.category, v.field, v.value) for v in report.new_values] == [
        ("Uniform", "Schnitt", "Tailliert")
    ]
    apply_import(db_session, group, report, None)
    db_session.commit()
    items = {
        item.number: item
        for item in db_session.scalars(
            select(InventoryItem).where(InventoryItem.group_id == group.id)
        )
    }
    assert items["U-0001"].details["cut"] == "Herren"
    assert items["U-0002"].details["cut"] == "Tailliert"
    assert by_name(db_session, group)["Uniform"].value_options["cut"] == [*CUTS, "Tailliert"]


def test_account_export_keeps_an_emptied_list_of_cuts(
    db_session: Session, settings: Settings
) -> None:
    """An emptied list stays empty after export and import, a changed one stays as it is."""
    account = second_account(db_session, make_user(db_session, "Besitzerin"), "Musterhausen")
    source = make_group(db_session, "musterhausen", "Brassband Musterhausen", account)
    emptied = create_category(db_session, source, "clothing", "Hüte")
    set_options(emptied, "cut", [])
    changed = create_category(db_session, source, "clothing", "Westen")
    set_options(changed, "cut", ["Kinder"])
    db_session.commit()

    archive = exported_archive(db_session, settings, account)
    with zipfile.ZipFile(archive) as opened:
        document = json.loads(opened.read("export.json"))
    entries = document["groups"][0]["modules"]["inventar"]["categories"]
    assert {entry["name"]: entry["value_options"] for entry in entries}["Hüte"] == {
        "colour": [],
        "cut": [],
        "unit": [],
    }
    new_account, _ = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    target = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    found = by_name(db_session, target)
    assert found["Hüte"].value_options == {}
    assert found["Westen"].value_options == {"cut": ["Kinder"]}


def test_account_export_from_before_the_cut_gets_the_default_cuts(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """An export without cuts (written before #493) gives its clothing categories the defaults."""
    document = {
        "format": "tutti-account-export",
        "version": 3,
        "account": {"name": "Handgebaut"},
        "groups": [
            {
                "slug": "neu",
                "name": "Neu",
                "modules": {
                    "inventar": {
                        "categories": [
                            {
                                "id": "c1",
                                "area": "clothing",
                                "name": "Jacken",
                                "value_options": {"colour": ["Schwarz"]},
                            }
                        ],
                        "items": [],
                    }
                },
            }
        ],
    }
    source = tmp_path / "alt.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("export.json", json.dumps(document))

    new_account, _ = import_archive(db_session, settings, source, [make_user(db_session)])
    db_session.commit()

    account = db_session.get(Account, new_account.id)
    assert account is not None
    target = db_session.scalars(select(Group).where(Group.account_id == account.id)).one()
    assert by_name(db_session, target)["Jacken"].value_options == {
        "colour": ["Schwarz"],
        "cut": CUTS,
    }


# --- slip ---------------------------------------------------------------------------------------


def test_slip_names_the_cut_after_the_size(db_session: Session, group: Group) -> None:
    """A uniform part shows its cut like its size, also without one; an instrument has no cut."""
    category = create_category(db_session, group, "clothing", "Jacken")
    full = make_inventory_item(
        db_session, group, "Uniformjacke", area="clothing", details={"size": "50", "cut": "Damen"}
    )
    full.category_id = category.id
    only_cut = make_inventory_item(
        db_session, group, "Krawatte", area="clothing", details={"cut": "Unisex"}
    )
    horn = make_inventory_item(db_session, group, "Tenorhorn")
    horn.serial_number = "MK-1"
    db_session.commit()

    found = slip_details(db_session, group.id, [full.id, only_cut.id, horn.id])

    assert found == {
        full.id: "Größe 50 · Schnitt Damen",
        only_cut.id: "Schnitt Unisex",
        horn.id: "Seriennr. MK-1",
    }


def test_other_group_sees_no_cut_of_an_item_it_does_not_see(
    db_session: Session, group: Group
) -> None:
    """The cut of a foreign item stays off the slip of another group."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_inventory_item(
        db_session, other, "Uniformjacke", area="clothing", details={"cut": "Herren"}
    )
    db_session.commit()

    assert slip_details(db_session, group.id, [foreign.id]) == {}
