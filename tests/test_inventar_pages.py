# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the inventory items and categories (#201).

List per area with search, filters and pages, detail page, form with errors at the field,
retiring, restoring, deleting, categories, and how shared items of another group behave.
"""

import re
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import (
    AccountState,
    Group,
    GroupRole,
    InventoryCategory,
    InventoryItem,
    ItemCondition,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import ensure_default_categories
from tutti.modules.inventar.sharing import set_grant

BASE = "/g/beispiel/inventory"
LIST = f"{BASE}/instruments"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "inventar"]
    db_session.commit()
    return group


@pytest.fixture
def keeper(client: TestClient, settings: Settings, db_session: Session, group: Group) -> User:
    """Logs in a member with every right of the group.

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


def member_with(db: Session, group: Group, permissions: list[str], name: str) -> User:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: Group to join.
    :param permissions: Permission keys of the role.
    :param name: Display name.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


def youth_group(db: Session, group: Group) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db: Database session of the test.
    :param group: The first group.
    :return: The second group.
    """
    youth = make_group(db, "jugend", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar"]
    db.commit()
    return youth


def form(**values: str) -> dict[str, str]:
    """Builds a filled item form, every field sent like a browser does.

    :param values: Values that differ from the defaults.
    :return: Form data.
    """
    data = {"name": "Tenorhorn", "number": "", "quantity": "1", "category_id": ""}
    return data | values


# --- list -----------------------------------------------------------------------------------


def test_list_shows_the_items_of_the_area_only(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The list of instruments shows instruments, not the uniforms of the group."""
    make_inventory_item(db_session, group, "Flügelhorn")
    make_inventory_item(db_session, group, "Jacke", area="uniform")

    response = client.get(LIST)

    assert response.status_code == 200
    assert "Flügelhorn" in response.text
    assert "Jacke" not in response.text


def test_list_searches_number_name_and_serial_number(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The search finds items by part of the name or the inventory number."""
    make_inventory_item(db_session, group, "Flügelhorn", number="IN-0007")
    make_inventory_item(db_session, group, "Posaune", number="IN-0008")

    by_name = client.get(LIST, params={"q": "flügel"}).text
    by_number = client.get(LIST, params={"q": "0008"}).text

    assert "Flügelhorn" in by_name and "Posaune" not in by_name
    assert "Posaune" in by_number and "Flügelhorn" not in by_number


def test_search_treats_percent_as_a_plain_character(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A ``%`` in the search is no wildcard, so it does not match every item."""
    make_inventory_item(db_session, group, "Flügelhorn")

    assert "Flügelhorn" not in client.get(LIST, params={"q": "%"}).text


def test_list_filters_by_condition_and_hides_retired_items(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The condition filter narrows the list; retired items only appear with their status."""
    good = make_inventory_item(db_session, group, "Trompete")
    good.condition = ItemCondition.GOOD
    broken = make_inventory_item(db_session, group, "Tuba")
    broken.condition = ItemCondition.DEFECTIVE
    retired = make_inventory_item(db_session, group, "Alte Klarinette")
    retired.retired_on = retired.created_at.date()
    db_session.commit()

    defective = client.get(LIST, params={"condition": "defective"}).text
    in_use = client.get(LIST).text
    only_retired = client.get(LIST, params={"status": "retired"}).text

    assert "Tuba" in defective and "Trompete" not in defective
    assert "Alte Klarinette" not in in_use
    assert "Alte Klarinette" in only_retired and "Tuba" not in only_retired


def test_list_pages_through_the_items(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """With ten per page, the eleventh item is on page two."""
    for number in range(1, 12):
        make_inventory_item(db_session, group, f"Horn {number:02d}", number=f"IN-{number:04d}")

    first = client.get(LIST, params={"per_page": "10"}).text
    second = client.get(LIST, params={"per_page": "10", "page": "2"}).text

    assert "IN-0010" in first and "IN-0011" not in first
    assert "IN-0011" in second


def test_htmx_request_gets_only_the_results(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A request of the filter form gets the table without the page around it."""
    make_inventory_item(db_session, group, "Flügelhorn")

    response = client.get(LIST, headers={"HX-Request": "true", "HX-Target": "inventory-results"})

    assert "Flügelhorn" in response.text
    assert "<html" not in response.text


def test_unknown_area_answers_404(client: TestClient, keeper: User) -> None:
    """Only the fixed areas have a list."""
    assert client.get(f"{BASE}/raketen").status_code == 404


def test_reader_sees_the_list_without_the_new_button(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who may only read gets the list but no link to the form."""
    make_inventory_item(db_session, group, "Flügelhorn")
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    response = client.get(LIST)

    assert response.status_code == 200
    assert "Flügelhorn" in response.text
    assert f'href="{LIST}/new"' not in response.text


# --- detail and form ------------------------------------------------------------------------


def test_create_item_takes_the_next_number_and_shows_its_page(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An empty number becomes the next one of the area, the redirect leads to the new item
    and offers its label (#217)."""
    response = client.post(
        LIST, data=form(manufacturer="Blechwerk", detail_tuning="B"), follow_redirects=False
    )

    item = db_session.scalars(select(InventoryItem)).one()
    assert response.status_code == 303
    assert response.headers["location"] == f"{LIST}/{item.id}?created=1"
    assert item.number == "IN-0001"
    assert item.details == {"tuning": "B"}
    page = client.get(f"{LIST}/{item.id}").text
    assert "Tenorhorn" in page and "Blechwerk" in page


def test_form_shows_the_error_at_the_field_and_keeps_the_values(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A taken number is refused with 400; the other values stay in the form."""
    make_inventory_item(db_session, group, "Tuba", number="IN-0001")

    response = client.post(LIST, data=form(number="in-0001", manufacturer="Blechwerk"))

    assert response.status_code == 400
    assert "Die Inventarnummer in-0001 ist schon vergeben." in response.text
    assert 'value="Blechwerk"' in response.text
    assert "is-invalid" in response.text


def test_form_refuses_a_quantity_that_is_no_number(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The quantity is a whole number."""
    response = client.post(LIST, data=form(quantity="viele"))

    assert response.status_code == 400
    assert "ganze Zahl" in response.text
    assert db_session.scalars(select(InventoryItem)).first() is None


def test_new_form_gives_the_group_its_default_categories(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Opening the form the first time creates the default categories of every area."""
    response = client.get(f"{LIST}/new")

    assert response.status_code == 200
    assert "Blechblasinstrument" in response.text
    assert db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id)
    ).first()


def test_edit_changes_the_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The form saves new values, the number stays when it is sent unchanged."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(
        f"{LIST}/{item.id}/edit",
        data=form(name="Tuba in F", number=item.number, location="Probenraum"),
        follow_redirects=False,
    )

    db_session.refresh(item)
    assert response.status_code == 303
    assert (item.name, item.location) == ("Tuba in F", "Probenraum")


def test_item_of_another_area_is_not_found_under_this_one(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A uniform is no instrument: its id under ``/instruments`` answers 404."""
    jacket = make_inventory_item(db_session, group, "Jacke", area="uniform")

    assert client.get(f"{LIST}/{jacket.id}").status_code == 404
    assert client.get(f"{BASE}/uniforms/{jacket.id}").status_code == 200


def test_item_of_another_group_answers_404(
    client: TestClient, db_session: Session, keeper: User
) -> None:
    """An item of a group that shares nothing stays hidden."""
    other = make_group(db_session, "andere")
    foreign = make_inventory_item(db_session, other, "Fremde Tuba")

    assert client.get(f"{LIST}/{foreign.id}").status_code == 404
    assert client.get(f"{LIST}/{uuid.uuid4()}").status_code == 404


def test_reader_may_not_open_the_form_or_save(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without ``inventar.schreiben`` the form and every change answer 403."""
    item = make_inventory_item(db_session, group, "Tuba")
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    assert client.get(f"{LIST}/{item.id}").status_code == 200
    assert client.get(f"{LIST}/new").status_code == 403
    assert client.post(LIST, data=form()).status_code == 403
    assert client.post(f"{LIST}/{item.id}/edit", data=form()).status_code == 403
    assert client.post(f"{LIST}/{item.id}/retire").status_code == 403
    assert client.post(f"{LIST}/{item.id}/delete").status_code == 403


def test_purchase_data_only_for_those_who_may_write(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The detail page hides the section with the purchase data from readers."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_shop = "Musikhaus Beispiel"
    db_session.commit()
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    assert "Musikhaus Beispiel" not in client.get(f"{LIST}/{item.id}").text


# --- retire, restore, delete ----------------------------------------------------------------


def test_retire_and_restore(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Retiring takes the item out of the list, restoring brings it back."""
    item = make_inventory_item(db_session, group, "Tuba")

    retired = client.post(
        f"{LIST}/{item.id}/retire", data={"reason": "irreparabel"}, follow_redirects=False
    )
    db_session.refresh(item)
    assert retired.status_code == 303
    assert item.retired_reason == "irreparabel" and item.retired_on is not None
    assert "Tuba" not in client.get(LIST).text

    assert client.post(f"{LIST}/{item.id}/restore", follow_redirects=False).status_code == 303
    db_session.refresh(item)
    assert item.retired_on is None


def test_retire_of_an_issued_item_answers_400_and_keeps_the_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """While an open loan exists the item is not retired and the message says why."""
    item = make_inventory_item(db_session, group, "Tuba")
    record_loan(
        db_session,
        group_id=group.id,
        kind=ITEM_KIND,
        object_id=item.id,
        recipient="Erika Muster",
        membership_id=None,
        issued_on=date(2026, 1, 1),
    )
    db_session.commit()

    response = client.post(f"{LIST}/{item.id}/retire", data={"reason": "defekt"})

    assert response.status_code == 400
    assert "ausgegeben" in response.text
    db_session.refresh(item)
    assert item.retired_on is None


def test_retire_refuses_a_day_in_the_future(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Retiring is done, not planned."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(f"{LIST}/{item.id}/retire", data={"retired_on": "2999-01-01"})

    assert response.status_code == 400


def test_delete_removes_the_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An item entered by mistake can be deleted by its group."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(f"{LIST}/{item.id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == LIST
    assert db_session.get(InventoryItem, item.id) is None


# --- shared items ---------------------------------------------------------------------------


def test_shared_item_is_marked_and_read_only_at_level_read(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The other group sees the item with its owner, but may not change it at level read."""
    youth = youth_group(db_session, group)
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    user = make_user(db_session, "Jana")
    add_member(db_session, youth, user, Role.EDITOR)
    log_in(client, user, settings)
    youth_list = "/g/jugend/inventory/instruments"

    listing = client.get(youth_list).text
    edit = client.get(f"{youth_list}/{item.id}/edit")

    assert "Tuba" in listing and group.name in listing
    assert edit.status_code == 403


def test_shared_item_at_level_write_can_be_edited_but_not_deleted(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Level write allows changes; deleting stays with the primary group."""
    youth = youth_group(db_session, group)
    item = make_inventory_item(db_session, group, "Tuba")
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    user = make_user(db_session, "Jana")
    add_member(db_session, youth, user, Role.EDITOR)
    log_in(client, user, settings)
    youth_item = f"/g/jugend/inventory/instruments/{item.id}"

    saved = client.post(
        f"{youth_item}/edit", data=form(name="Tuba", number=item.number, location="Jugendraum")
    )
    deleted = client.post(f"{youth_item}/delete")

    db_session.refresh(item)
    assert saved.status_code == 200  # after the redirect
    assert item.location == "Jugendraum"
    assert deleted.status_code == 403
    assert db_session.get(InventoryItem, item.id) is not None


# --- categories -----------------------------------------------------------------------------


def test_categories_page_adds_renames_and_deletes(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A category can be added, renamed and, while empty, deleted."""
    page = client.get(f"{BASE}/categories")
    assert page.status_code == 200
    assert "Blechblasinstrument" in page.text

    added = client.post(
        f"{BASE}/categories",
        data={"area": "instrument", "name": "Leihinstrumente", "prefix": "li"},
        follow_redirects=False,
    )
    category = db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.name == "Leihinstrumente")
    ).one()
    assert added.status_code == 303
    assert category.number_prefix == "LI"

    renamed = client.post(
        f"{BASE}/categories/{category.id}",
        data={"name": "Schülerinstrumente", "prefix": "SI"},
        follow_redirects=False,
    )
    db_session.refresh(category)
    assert renamed.status_code == 303
    assert category.name == "Schülerinstrumente"

    deleted = client.post(f"{BASE}/categories/{category.id}/delete", follow_redirects=False)
    assert deleted.status_code == 303
    assert db_session.get(InventoryCategory, category.id) is None


def test_category_in_use_is_not_deleted(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """While items are in a category, deleting it answers with the reason."""
    ensure_default_categories(db_session, group)
    category = db_session.scalars(
        select(InventoryCategory).where(InventoryCategory.group_id == group.id).limit(1)
    ).one()
    item = make_inventory_item(db_session, group, "Tuba", area=category.area)
    item.category_id = category.id
    db_session.commit()

    response = client.post(f"{BASE}/categories/{category.id}/delete")

    assert response.status_code == 400
    assert "noch ein Gegenstand" in response.text
    assert db_session.get(InventoryCategory, category.id) is not None


def test_category_name_taken_shows_the_error(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A second category of the same name in an area is refused with 400."""
    client.get(f"{BASE}/categories")

    response = client.post(
        f"{BASE}/categories", data={"area": "instrument", "name": "schlagwerk", "prefix": ""}
    )

    assert response.status_code == 400
    assert "gibt es schon" in response.text


def test_categories_need_the_write_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Readers do not manage categories."""
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)

    assert client.get(f"{BASE}/categories").status_code == 403


def test_seed_gives_the_demo_groups_inventory(db_session: Session, settings: Settings) -> None:
    """Both demo groups start with categories and invented items in several areas."""
    from tutti.seed import seed

    seed(db_session, settings)

    areas = set(db_session.scalars(select(InventoryItem.area)))
    assert {"instrument", "uniform", "event"} <= areas
    assert db_session.scalars(select(InventoryCategory)).first() is not None


# --- read-only account, field errors, grants on one category (#201) --------------------------


def tag_of(html: str, tag: str, element_id: str) -> str:
    """Finds the opening tag of an element by its id.

    :param html: Page.
    :param tag: Tag name, e.g. ``input``.
    :param element_id: Value of the ``id`` attribute.
    :return: The opening tag, empty when the page has none.
    """
    found = re.search(rf'<{tag}\b[^>]*\bid="{element_id}"[^>]*>', html)
    return found.group(0) if found else ""


def category_options(html: str) -> dict[str, str]:
    """Reads the options of the category select of the item form.

    :param html: Page with the form.
    :return: Name of each option by its value; the empty value is the "– ohne –" option.
    """
    select_html = re.search(r'<select[^>]*id="category_id".*?</select>', html, re.S)
    assert select_html is not None
    options = re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', select_html.group(0))
    return {value: name.strip() for value, name in options}


def shared_editor(
    client: TestClient, settings: Settings, db: Session, group: Group
) -> tuple[Group, User]:
    """Creates the second group with a logged-in member who has every right there.

    :param client: Test client.
    :param settings: App settings.
    :param db: Database session of the test.
    :param group: The owner group.
    :return: The second group and the user.
    """
    youth = youth_group(db, group)
    user = make_user(db, "Jana")
    add_member(db, youth, user, Role.EDITOR)
    log_in(client, user, settings)
    return youth, user


def test_read_only_account_opening_the_form_creates_no_categories(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A GET of the new-item form stores nothing for a read-only account."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    response = client.get(f"{LIST}/new")

    assert response.status_code == 200
    assert (
        db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == group.id)
        ).all()
        == []
    )


def test_read_only_account_opening_the_categories_creates_none(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A GET of the category page stores no default categories for a read-only account."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    response = client.get(f"{BASE}/categories")

    assert response.status_code == 200
    assert (
        db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == group.id)
        ).all()
        == []
    )


@pytest.mark.parametrize("level", [ShareLevel.READ, ShareLevel.ISSUE])
def test_retire_and_restore_of_a_shared_item_need_the_level_write(
    client: TestClient, settings: Settings, db_session: Session, group: Group, level: ShareLevel
) -> None:
    """Retiring and restoring a shared item answers 403 below level write; the item stays as is."""
    item = make_inventory_item(db_session, group, "Tuba")
    other = make_inventory_item(db_session, group, "Posaune")
    other.retired_on = other.created_at.date()
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, level)
    db_session.commit()
    youth_list = "/g/jugend/inventory/instruments"

    retire = client.post(f"{youth_list}/{item.id}/retire", data={"reason": "defekt"})
    restore = client.post(f"{youth_list}/{other.id}/restore")

    db_session.refresh(item)
    db_session.refresh(other)
    assert (retire.status_code, restore.status_code) == (403, 403)
    assert item.retired_on is None and item.retired_reason is None
    assert other.retired_on is not None


def test_error_in_an_extra_field_is_shown_at_that_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A too long extra field gives 400 and the message at ``detail_tuning``, not elsewhere."""
    response = client.post(LIST, data=form(detail_tuning="B" * 21))

    assert response.status_code == 400
    html = response.text
    assert "is-invalid" in tag_of(html, "input", "detail_tuning")
    assert "is-invalid" not in tag_of(html, "input", "name")
    assert re.search(r'id="detail_tuning-error">[^<]*höchstens 20 Zeichen', html)
    assert db_session.scalars(select(InventoryItem)).first() is None


def test_quantity_with_a_superscript_digit_is_refused_not_a_server_error(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A ``²`` is no whole number for the form: 400 at the quantity field instead of an error."""
    response = client.post(LIST, data=form(quantity="²"))

    assert response.status_code == 400
    assert "is-invalid" in tag_of(response.text, "input", "quantity")
    assert "ganze Zahl" in response.text
    assert db_session.scalars(select(InventoryItem)).first() is None


def categorised_item(
    db: Session, group: Group
) -> tuple[InventoryItem, InventoryCategory, InventoryCategory]:
    """Creates an instrument in the first of two categories of the group.

    :param db: Database session of the test.
    :param group: The owner group.
    :return: The item, its category and another category of the area.
    """
    ensure_default_categories(db, group)
    first, second = db.scalars(
        select(InventoryCategory)
        .where(InventoryCategory.group_id == group.id, InventoryCategory.area == "instrument")
        .order_by(InventoryCategory.name)
        .limit(2)
    ).all()
    item = make_inventory_item(db, group, "Tuba")
    item.category_id = first.id
    db.commit()
    return item, first, second


def test_grant_on_one_category_offers_only_that_category(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With write on one category the form lists only it; another is refused at its field."""
    item, own, other = categorised_item(db_session, group)
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE, category_id=own.id)
    db_session.commit()
    edit = f"/g/jugend/inventory/instruments/{item.id}/edit"

    options = category_options(client.get(edit).text)
    refused = client.post(
        edit, data=form(name="Tuba", number=item.number, category_id=str(other.id))
    )
    without = client.post(edit, data=form(name="Tuba", number=item.number, category_id=""))

    assert options == {str(own.id): own.name}
    assert refused.status_code == 400
    assert "is-invalid" in tag_of(refused.text, "select", "category_id")
    assert 'id="category_id-error"' in refused.text
    assert without.status_code == 400
    db_session.refresh(item)
    assert item.category_id == own.id


def test_grant_on_the_whole_stock_offers_every_category_and_none(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With write on the whole inventory every category and "– ohne –" can be chosen."""
    item, _, other = categorised_item(db_session, group)
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, ShareLevel.WRITE)
    db_session.commit()
    edit = f"/g/jugend/inventory/instruments/{item.id}/edit"

    options = category_options(client.get(edit).text)
    moved = client.post(
        edit,
        data=form(name="Tuba", number=item.number, category_id=str(other.id)),
        follow_redirects=False,
    )

    owned = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.area == "instrument"
        )
    ).all()
    assert set(options) == {"", *(str(category.id) for category in owned)}
    assert options[""] == "– ohne –"
    assert moved.status_code == 303
    db_session.refresh(item)
    assert item.category_id == other.id
