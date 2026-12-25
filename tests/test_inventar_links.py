# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the short links, QR codes and labels of inventory items (#217).

Covers resolving items for the links of the core (``links.py``), the QR section on the detail
page, the redirect of ``/l/{code}`` and the JSON resolve route, the code following an item that is
moved or deleted, the label page, PDF and preview, the JSON label route, ``short_code`` in the
item API and scanning an address in a stocktaking. Groups and names are invented (Beispielstadt,
Musterhausen).
"""

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import form, member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.links.service import link_for
from tutti.models import (
    AccountState,
    Group,
    InventoryCategory,
    InventoryItem,
    ObjectLink,
    Role,
    ShareLevel,
    User,
)
from tutti.modules.inventar.counts import SCAN_FOUND, scan, start_count
from tutti.modules.inventar.labels import LabelSelection, selected_items
from tutti.modules.inventar.links import (
    ITEM_LINK_KIND,
    code_of_scan,
    item_target,
    resolve_items,
    scanned_item,
)
from tutti.modules.inventar.service import (
    ItemValues,
    create_item,
    delete_item,
    ensure_default_categories,
    retire_item,
)
from tutti.modules.inventar.sharing import move_item, set_grant

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
LIST = "/g/beispiel/inventory/instruments"
LABELS = "/g/beispiel/inventory/labels"
API = "/api/v1/g/beispiel/inventory"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` (Stadtkapelle Beispielstadt) with the inventory on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory on.

    :param db_session: Database session of the test.
    :param group: The first group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member of ``beispiel`` with every right.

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


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify tokens against a fake IdP.

    :param app: App under test.
    :param settings: App settings.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def api(idp: FakeIdp) -> dict[str, str]:
    """Returns the header of the default token.

    :param idp: The fake IdP.
    :return: Authorization header.
    """
    return bearer(idp.token())


def link_of(db: Session, item: InventoryItem) -> ObjectLink | None:
    """Reads the stored short link of an item.

    :param db: Database session of the test.
    :param item: The item.
    :return: The link, ``None`` for none.
    """
    db.expire_all()
    return db.scalar(
        select(ObjectLink).where(ObjectLink.kind == ITEM_LINK_KIND, ObjectLink.object_id == item.id)
    )


def code_for(db: Session, group: Group, item: InventoryItem) -> str:
    """Creates the short link of an item and commits.

    :param db: Database session of the test.
    :param group: Primary group of the item.
    :param item: The item.
    :return: The code.
    """
    code = link_for(db, group.id, ITEM_LINK_KIND, item.id)
    db.commit()
    assert code is not None
    return code


def login_member(
    client: TestClient, settings: Settings, db: Session, group: Group, name: str
) -> User:
    """Makes a user a full member of a group and logs in as that user.

    :param client: Test client.
    :param settings: App settings.
    :param db: Database session of the test.
    :param group: Group to join.
    :param name: Display name.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def page_count(pdf: bytes) -> int:
    """Counts the pages of a PDF.

    :param pdf: PDF file.
    :return: Number of pages.
    """
    with pymupdf.open("pdf", pdf) as document:
        return document.page_count


# --- resolve_items and item_target ----------------------------------------------------------


def test_resolve_items_finds_own_and_retired_items_but_not_those_of_other_groups(
    db_session: Session, group: Group, youth: Group
) -> None:
    """Own items are found, retired ones too; an item of another group is left out."""
    own = make_inventory_item(db_session, group, "Tuba", number="IN-1")
    old = make_inventory_item(db_session, group, "Horn", number="IN-2")
    retire_item(db_session, old, today(), "verkauft")
    foreign = make_inventory_item(db_session, youth, "Posaune", number="JU-1")
    db_session.commit()

    found = resolve_items(db_session, group.id, [own.id, old.id, foreign.id])

    assert set(found) == {own.id, old.id}


def test_item_target_describes_path_number_name_and_label_lines(
    db_session: Session, group: Group
) -> None:
    """The target holds the page and API paths, number, name, category and size lines."""
    ensure_default_categories(db_session, group)
    category = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.area == "clothing"
        )
    ).first()
    assert category is not None
    jacket = create_item(
        db_session,
        group,
        "clothing",
        ItemValues(name="Jacke", number="UN-7", category_id=category.id, details={"size": "52"}),
        extend_lists=True,
    )
    db_session.commit()

    target = resolve_items(db_session, group.id, [jacket.id])[jacket.id]

    assert target.path == f"/inventory/clothing/{jacket.id}"
    assert target.api_path == f"/inventory/items/{jacket.id}"
    assert target.number == "UN-7"
    assert target.label == "Jacke"
    assert "Größe 52" in target.lines
    assert len(target.lines) == 2
    assert target.lines[0] == jacket.category.name
    assert item_target(jacket) == target


# --- detail page ----------------------------------------------------------------------------


def test_detail_page_shows_qr_and_creates_exactly_one_link_that_stays(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The first visit of an own item creates its link; the QR image uses the code, a second
    visit keeps it."""
    item = make_inventory_item(db_session, group, "Tuba")

    first = client.get(f"{LIST}/{item.id}")
    link = link_of(db_session, item)

    assert first.status_code == 200
    assert link is not None
    assert link.group_id == group.id
    assert f"/l/{link.code}/qr.svg" in first.text
    assert "Etikett drucken" in first.text
    assert f"/inventory/labels?id={item.id}" in first.text

    second = client.get(f"{LIST}/{item.id}")
    links = db_session.scalars(select(ObjectLink).where(ObjectLink.object_id == item.id)).all()

    assert f"/l/{link.code}/qr.svg" in second.text
    assert [stored.code for stored in links] == [link.code]


def test_reader_sees_the_qr_but_no_label_link(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with only inventar.lesen sees the QR section, the label link needs
    inventar.schreiben."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    response = client.get(f"{LIST}/{item.id}")

    assert response.status_code == 200
    assert "/qr.svg" in response.text
    assert "/inventory/labels?id=" not in response.text
    assert "Etikett drucken" not in response.text


def test_shared_item_shows_no_qr_and_creates_no_link(
    client: TestClient, settings: Settings, db_session: Session, group: Group, youth: Group
) -> None:
    """A partner group sees a shared item without QR section; no link is stored."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    login_member(client, settings, db_session, youth, "Jonas")

    response = client.get(f"/g/jugend/inventory/instruments/{item.id}")

    assert response.status_code == 200
    assert "qr-code" not in response.text
    assert "/qr.svg" not in response.text
    assert link_of(db_session, item) is None


def test_read_only_account_creates_no_link_on_the_detail_page(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """In a read-only account opening the page stores no short link."""
    item = make_inventory_item(db_session, group, "Tuba")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    response = client.get(f"{LIST}/{item.id}")

    assert response.status_code == 200
    assert link_of(db_session, item) is None


def test_creating_an_item_redirects_with_created_and_offers_the_label(
    client: TestClient, keeper: User
) -> None:
    """The redirect after the form carries ``?created=1``; that page offers printing the label,
    a plain visit does not."""
    response = client.post(LIST, data=form(name="Tenorhorn"), follow_redirects=False)

    location = response.headers["location"]
    assert response.status_code == 303
    assert location.endswith("?created=1")
    created = client.get(location)
    assert "ist angelegt" in created.text
    assert "Etikett drucken" in created.text
    assert "ist angelegt" not in client.get(location.split("?")[0]).text


# --- /l/{code} and the API route -------------------------------------------------------------


def test_code_redirects_a_member_of_the_owner_group_to_the_item_page(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``/l/<code>`` leads a member of the owner group to the item page with 303."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)

    response = client.get(f"/l/{code}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/inventory/instruments/{item.id}"


def test_code_answers_404_for_partner_group_member_and_outsider(
    client: TestClient, settings: Settings, db_session: Session, group: Group, youth: Group
) -> None:
    """A member of a partner group only, who sees the item through a grant, and a stranger of
    another account get 404."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    code = code_for(db_session, group, item)
    login_member(client, settings, db_session, youth, "Jonas")

    partner = client.get(f"/l/{code}", follow_redirects=False)

    account = create_account(db_session, "Musterhausen", [make_user(db_session, "Berta")])
    db_session.commit()
    make_group(db_session, "muster", "Brassband Musterhausen", account=account)
    log_in(client, make_user(db_session, "Fremd"), settings)
    outsider = client.get(f"/l/{code}", follow_redirects=False)

    assert partner.status_code == 404
    assert outsider.status_code == 404


def test_code_answers_403_for_an_owner_member_without_inventar_lesen(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member of the owner group without inventar.lesen gets 403."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)
    log_in(client, member_with(db_session, group, [], "Nina"), settings)

    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 403


def test_code_answers_404_when_the_inventory_module_is_off(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """With the module switched off the code answers 404."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()

    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 404


def test_api_resolves_the_code_to_the_item(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """GET /api/v1/links/<code> names kind, label of the kind and API path of the item."""
    api_member(db_session, group, Role.EDITOR)
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)

    response = client.get(f"/api/v1/links/{code}", headers=api)

    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "inventar.item"
    assert body["kind_label"] == "Gegenstand"
    assert body["api_path"] == f"/api/v1/g/beispiel/inventory/items/{item.id}"


# --- deleting and moving ---------------------------------------------------------------------


def test_deleting_an_item_through_the_page_removes_its_link(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Deleting an item deletes its short link, the code answers 404 afterwards."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)

    response = client.post(f"{LIST}/{item.id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert link_of(db_session, item) is None
    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 404


def test_delete_item_in_the_service_removes_the_link(db_session: Session, group: Group) -> None:
    """``delete_item`` plus flush leaves no link behind."""
    item = make_inventory_item(db_session, group, "Tuba")
    code_for(db_session, group, item)

    delete_item(db_session, item)
    db_session.flush()

    assert db_session.scalars(select(ObjectLink)).all() == []


def test_moving_an_item_takes_its_link_to_the_new_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, youth: Group
) -> None:
    """After ``move_item`` the link belongs to the new group and its code opens the item for
    a member of that group."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)

    move_item(db_session, group, item, youth)
    db_session.commit()

    link = link_of(db_session, item)
    assert link is not None
    assert link.code == code
    assert link.group_id == youth.id
    login_member(client, settings, db_session, youth, "Jonas")
    response = client.get(f"/l/{code}", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == f"/g/jugend/inventory/instruments/{item.id}"


# --- label pages -----------------------------------------------------------------------------


def test_label_page_answers_404_to_an_outsider_and_403_without_schreiben(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Non-members get 404, a reader gets 403."""
    log_in(client, make_user(db_session, "Fremd"), settings)
    outsider = client.get(LABELS)
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)
    reader = client.get(LABELS)

    assert outsider.status_code == 404
    assert reader.status_code == 403


def test_label_page_lists_only_own_items_of_the_area_and_not_shared_ones(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
) -> None:
    """The area filter selects own instruments; clothing and items shared by a partner are
    left out."""
    make_inventory_item(db_session, group, "Eigene Tuba", number="IN-1")
    make_inventory_item(db_session, group, "Eigene Jacke", area="clothing", number="UN-1")
    make_inventory_item(db_session, youth, "Geteiltes Horn", number="JU-1")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    response = client.get(LABELS, params={"area": "instrument"})

    assert response.status_code == 200
    assert "Eigene Tuba" in response.text
    assert "Eigene Jacke" not in response.text
    assert "Geteiltes Horn" not in response.text


def test_label_page_for_a_shared_item_id_reports_no_own_items(
    client: TestClient, settings: Settings, db_session: Session, group: Group, youth: Group
) -> None:
    """Choosing only a shared item gives the message that nothing own was selected."""
    shared = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    login_member(client, settings, db_session, youth, "Jonas")

    response = client.get("/g/jugend/inventory/labels", params={"id": str(shared.id)})

    assert response.status_code == 200
    assert "Keine eigenen Gegenstände in dieser Auswahl." in response.text


def test_number_range_narrows_in_natural_order(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """IN-9 comes before IN-10, and the range excludes IN-11 and IN-8."""
    for number in ("IN-11", "IN-10", "IN-9", "IN-8"):
        make_inventory_item(db_session, group, f"Gerät {number}", number=number)

    chosen = selected_items(
        db_session, group, LabelSelection(area="instrument", number_from="IN-9", number_to="IN-10")
    )
    page = client.get(
        LABELS, params={"area": "instrument", "number_from": "IN-9", "number_to": "IN-10"}
    )

    assert [item.number for item in chosen] == ["IN-9", "IN-10"]
    assert "Gerät IN-10" in page.text
    assert "Gerät IN-11" not in page.text
    assert "Gerät IN-8" not in page.text


def test_label_pdf_is_a_pdf_and_creates_the_codes(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The PDF route returns a PDF and stores a link for every printed item."""
    items = [make_inventory_item(db_session, group, f"Gerät {n}") for n in range(2)]

    response = client.get(
        "/g/beispiel/inventory/labels.pdf", params=[("id", str(i.id)) for i in items]
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert page_count(response.content) == 1
    assert all(link_of(db_session, item) is not None for item in items)


def test_label_pdf_and_preview_for_an_empty_selection(client: TestClient, keeper: User) -> None:
    """Nothing selected: the PDF answers 422, the preview 204."""
    assert client.get("/g/beispiel/inventory/labels.pdf").status_code == 422
    assert client.get(f"{LABELS}/preview.png").status_code == 204


def test_label_preview_is_a_png(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The preview of a selection is a PNG image."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.get(f"{LABELS}/preview.png", params={"id": str(item.id)})

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(PNG_MAGIC)


def test_label_pdf_and_preview_answer_403_in_a_read_only_account(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Drawing labels would store codes, which a read-only account takes no more."""
    item = make_inventory_item(db_session, group, "Tuba")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    params = {"id": str(item.id)}
    assert client.get("/g/beispiel/inventory/labels.pdf", params=params).status_code == 403
    assert client.get(f"{LABELS}/preview.png", params=params).status_code == 403
    assert link_of(db_session, item) is None


def test_list_form_sends_checked_rows_or_its_filters_to_the_label_page(
    client: TestClient, db_session: Session, group: Group, youth: Group, keeper: User
) -> None:
    """The list binds a checkbox per own row to its filter form, which also carries the area;
    the label page prints the checked rows, otherwise the filtered own items."""
    tuba = make_inventory_item(db_session, group, "Tuba", number="IN-1")
    make_inventory_item(db_session, group, "Tenorhorn", number="IN-2")
    shared = make_inventory_item(db_session, youth, "Geteiltes Horn", number="JU-1")
    set_grant(db_session, youth, group.id, ShareLevel.READ)
    db_session.commit()

    page = client.get(LIST).text
    assert f'name="id" value="{tuba.id}" form="inventory-filters"' in page
    assert f'value="{shared.id}" form="inventory-filters"' not in page
    assert '<input type="hidden" name="area" value="instrument">' in page
    assert 'formaction="/g/beispiel/inventory/labels"' in page

    # As the browser sends the form with one checked row: filters come along but do not count
    checked = client.get(LABELS, params={"area": "instrument", "q": "", "id": str(tuba.id)})
    assert "Tuba" in checked.text and "Tenorhorn" not in checked.text
    filtered = client.get(LABELS, params={"area": "instrument", "q": "Tenor"})
    assert "Tenorhorn" in filtered.text and "Tuba" not in filtered.text


# --- label API -------------------------------------------------------------------------------


def test_api_label_pdf_for_item_ids(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """POST with ``item_ids`` returns a PDF and creates the links."""
    api_member(db_session, group, Role.EDITOR)
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(f"{API}/labels", json={"item_ids": [str(item.id)]}, headers=api)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert page_count(response.content) == 1
    assert link_of(db_session, item) is not None


def test_api_label_answers_422_for_an_unknown_area_and_an_empty_selection(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """An unknown area and a selection without own items are 422; ``q`` narrows the items."""
    api_member(db_session, group, Role.EDITOR)

    unknown = client.post(f"{API}/labels", json={"area": "raketen"}, headers=api)
    empty = client.post(f"{API}/labels", json={"area": "instrument"}, headers=api)
    make_inventory_item(db_session, group, "Tuba")
    found = client.post(f"{API}/labels", json={"q": "tuba"}, headers=api)
    missed = client.post(f"{API}/labels", json={"q": "horn"}, headers=api)
    old_name = client.post(f"{API}/labels", json={"query": "horn"}, headers=api)

    assert unknown.status_code == 422
    assert empty.status_code == 422
    assert (found.status_code, missed.status_code) == (200, 422)
    # The name before #1285 is refused, not passed over: that would print a label for everything
    assert [each["field"] for each in old_name.json()["detail"]["errors"]] == ["query"]


def test_api_label_answers_403_without_schreiben_and_404_for_outsiders(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """A reader gets 403, a non-member 404."""
    reader = member_with(db_session, group, ["inventar.lesen"], "Lena")
    outsider = make_user(db_session, "Fremd")

    denied = client.post(
        f"{API}/labels", json={}, headers=bearer(idp.token(sub=reader.oidc_subject))
    )
    hidden = client.post(
        f"{API}/labels", json={}, headers=bearer(idp.token(sub=outsider.oidc_subject))
    )

    assert denied.status_code == 403
    assert hidden.status_code == 404


# --- short_code in the item API ----------------------------------------------------------------


def test_api_get_item_returns_and_creates_short_code_for_an_own_item(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """GET of an own item creates its code and returns it; a second GET returns the same."""
    api_member(db_session, group, Role.EDITOR)
    item = make_inventory_item(db_session, group, "Tuba")

    first = client.get(f"{API}/items/{item.id}", headers=api).json()
    link = link_of(db_session, item)

    assert link is not None
    assert first["short_code"] == link.code
    assert client.get(f"{API}/items/{item.id}", headers=api).json()["short_code"] == link.code


def test_api_get_item_has_no_short_code_for_a_shared_item(
    client: TestClient, db_session: Session, group: Group, youth: Group, api: dict[str, str]
) -> None:
    """A partner group sees ``short_code`` null and no link is stored."""
    api_member(db_session, youth, Role.EDITOR)
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    response = client.get(f"/api/v1/g/jugend/inventory/items/{item.id}", headers=api)

    assert response.status_code == 200
    assert response.json()["short_code"] is None
    assert link_of(db_session, item) is None


def test_api_list_shows_existing_codes_but_creates_none(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """The list carries the code of an item that has one and leaves the others without."""
    api_member(db_session, group, Role.EDITOR)
    coded = make_inventory_item(db_session, group, "Tuba", number="IN-1")
    plain = make_inventory_item(db_session, group, "Horn", number="IN-2")
    code = code_for(db_session, group, coded)

    response = client.get(f"{API}/items", headers=api)

    by_id = {entry["id"]: entry["short_code"] for entry in response.json()["items"]}
    assert by_id == {str(coded.id): code, str(plain.id): None}
    assert link_of(db_session, plain) is None


# --- scanning ----------------------------------------------------------------------------------


def test_code_of_scan_reads_address_bare_code_and_refuses_garbage() -> None:
    """An address, with a query too, and a bare code give the stored form; other text gives
    ``None``."""
    assert code_of_scan("https://x.example/l/abcde-fghjk?x=1") == "ABCDEFGHJK"
    assert code_of_scan("abcde-fghjk") == "ABCDEFGHJK"
    assert code_of_scan("IN-0001") is None
    assert code_of_scan("https://x.example/l/nonsense") is None


def test_scanned_item_finds_the_own_item_by_address_and_by_bare_code(
    db_session: Session, group: Group
) -> None:
    """Both forms lead to the own item, not marked as shared."""
    item = make_inventory_item(db_session, group, "Tuba")
    code = code_for(db_session, group, item)

    by_address = scanned_item(db_session, group, f"https://x.example/l/{code}")
    by_code = scanned_item(db_session, group, code.lower())

    assert by_address is not None and by_address.item.id == item.id and not by_address.shared
    assert by_code is not None and by_code.item.id == item.id


def test_scanned_item_reads_a_bare_text_that_is_an_inventory_number_as_a_number(
    db_session: Session, group: Group
) -> None:
    """Numbers come first: a bare text equal to an own inventory number is no code, an address
    with that text is."""
    numbered = make_inventory_item(db_session, group, "Tuba", number="ABCDEFGHJK")
    other = make_inventory_item(db_session, group, "Horn", number="IN-2")
    db_session.add(
        ObjectLink(code="ABCDEFGHJK", group_id=group.id, kind=ITEM_LINK_KIND, object_id=other.id)
    )
    db_session.commit()

    assert scanned_item(db_session, group, "ABCDEFGHJK") is None
    by_address = scanned_item(db_session, group, "https://x.example/l/ABCDEFGHJK")
    assert by_address is not None and by_address.item.id == other.id
    assert numbered.id != other.id


def test_scanned_item_finds_a_shared_item_for_a_partner_group(
    db_session: Session, group: Group, youth: Group
) -> None:
    """A partner group resolves the address of a shared item, marked as shared."""
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    code = code_for(db_session, group, item)

    found = scanned_item(db_session, youth, f"https://x.example/l/{code}")

    assert found is not None
    assert found.item.id == item.id
    assert found.shared


def test_count_scan_with_the_address_checks_off_the_item(db_session: Session, group: Group) -> None:
    """Scanning the short link of an own item on the list counts it as found."""
    item = make_inventory_item(db_session, group, "Tuba", number="IN-1")
    code = code_for(db_session, group, item)
    count = start_count(db_session, group, None, None, None)

    entry, outcome = scan(db_session, count, f"https://x.example/l/{code}", None)

    assert outcome == SCAN_FOUND
    assert entry.number == "IN-1"
    assert entry.counted_quantity == 1


def test_api_count_scan_accepts_the_address(
    client: TestClient, db_session: Session, group: Group, api: dict[str, str]
) -> None:
    """POST scan with the address as ``inventory_number`` checks off the item."""
    api_member(db_session, group, Role.EDITOR)
    item = make_inventory_item(db_session, group, "Tuba", number="IN-1")
    code = code_for(db_session, group, item)
    count = start_count(db_session, group, None, None, None)
    db_session.commit()

    response = client.post(
        f"{API}/counts/{count.id}/scan",
        json={"inventory_number": f"https://x.example/l/{code}"},
        headers=api,
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "found"
