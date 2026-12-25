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

from tests.factories import add_member, list_values, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tutti.clock import today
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
    """The list of instruments shows instruments, not the clothing of the group."""
    make_inventory_item(db_session, group, "Flügelhorn")
    make_inventory_item(db_session, group, "Jacke", area="clothing")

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
    list_values(db_session, group, manufacturer="Blechwerk")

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
    list_values(db_session, group, manufacturer="Blechwerk")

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


def test_new_form_locks_the_sections_until_name_and_category(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A new item marks the sections after the first block for the lock script (#514).

    Editing an item locks nothing.
    """
    response = client.get(f"{LIST}/new")

    assert "data-lock-until-category" in response.text
    assert response.text.count("data-locked-section") == 4
    assert "js/inventory-form-lock.js" in response.text

    item = make_inventory_item(db_session, group, "Tuba")
    edit = client.get(f"{LIST}/{item.id}/edit")
    assert "data-lock-until-category" not in edit.text


def test_edit_changes_the_item(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The form saves new values, the number stays when it is sent unchanged."""
    item = make_inventory_item(db_session, group, "Tuba")
    list_values(db_session, group, location="Probenraum")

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
    jacket = make_inventory_item(db_session, group, "Jacke", area="clothing")

    assert client.get(f"{LIST}/{jacket.id}").status_code == 404
    assert client.get(f"{BASE}/clothing/{jacket.id}").status_code == 200


def test_former_path_of_clothing_redirects_permanently_with_the_query(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``/uniforms`` (before #494) answers 308 to ``/clothing``, rest of path and query kept."""
    jacket = make_inventory_item(db_session, group, "Jacke", area="clothing")

    listing = client.get(f"{BASE}/uniforms?size=52&status=available", follow_redirects=False)
    detail = client.get(f"{BASE}/uniforms/{jacket.id}/edit", follow_redirects=False)

    assert listing.status_code == 308
    assert listing.headers["location"] == f"{BASE}/clothing?size=52&status=available"
    assert detail.status_code == 308
    assert detail.headers["location"] == f"{BASE}/clothing/{jacket.id}/edit"
    assert client.get(f"{BASE}/uniforms/{jacket.id}").status_code == 200


def test_former_path_keeps_the_method_of_a_form_sent_from_an_old_page(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A form posted to the former path is redirected with 308, so it arrives as POST."""
    response = client.post(f"{BASE}/uniforms", data=form(name="Poloshirt"), follow_redirects=False)

    assert response.status_code == 308
    assert response.headers["location"] == f"{BASE}/clothing"
    client.post(f"{BASE}/uniforms", data=form(name="Poloshirt"))
    created = db_session.scalars(select(InventoryItem).where(InventoryItem.name == "Poloshirt"))
    assert [item.area for item in created] == ["clothing"]


def test_former_path_answers_404_to_a_non_member(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The redirect comes after the group access: a stranger learns nothing from it."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    item = uuid.uuid4()
    attachment = uuid.uuid4()
    paths = [
        f"{BASE}/uniforms",
        f"{BASE}/uniforms/{item}",
        # Routes that name the area before the group access must not redirect either
        f"{BASE}/uniforms/{item}/attachments/{attachment}/file",
        f"{BASE}/uniforms/{item}/attachments/{attachment}/preview",
    ]

    for path in paths:
        assert client.get(path, follow_redirects=False).status_code == 404, path


def test_former_path_redirect_encodes_the_path(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Encoded characters in the path stay encoded in ``Location`` (no 500, no "?" smuggled in)."""
    response = client.get(f"{BASE}/uniforms/%E2%82%AC%3Fx", follow_redirects=False)

    assert response.status_code == 308
    assert response.headers["location"] == f"{BASE}/clothing/%E2%82%AC%3Fx"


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
    # The error page sends modal-retry.js back to the dialog, the message goes to the field (#790)
    assert "data-nw-form-error=" in response.text
    assert 'data-field="retired_on"' in response.text


@pytest.mark.parametrize("text", ["bald", "2026-02-30", " 2026-01-02"])
def test_retire_refuses_what_is_no_day(
    client: TestClient, db_session: Session, group: Group, keeper: User, text: str
) -> None:
    """The message stands at the field of the dialog, the item stays."""
    item = make_inventory_item(db_session, group, "Tuba")

    response = client.post(f"{LIST}/{item.id}/retire", data={"retired_on": text})

    assert response.status_code == 400
    assert "Bitte ein gültiges Datum eingeben." in response.text
    assert 'data-field="retired_on"' in response.text
    db_session.refresh(item)
    assert item.retired_on is None


def test_retire_takes_the_day_and_today_for_an_empty_field(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The day of the dialog counts, a field with nothing but spaces means today."""
    for text, day in (("2026-01-02", date(2026, 1, 2)), ("  ", today())):
        item = make_inventory_item(db_session, group, f"Tuba {day}")
        client.post(f"{LIST}/{item.id}/retire", data={"retired_on": text})
        db_session.refresh(item)
        assert item.retired_on == day


def test_detail_offers_the_retire_dialog_with_the_write_permission(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The action bar has the button and the dialog posts to the retire route (#482)."""
    item = make_inventory_item(db_session, group, "Tuba")

    page = client.get(f"{LIST}/{item.id}").text

    assert 'data-bs-target="#retire-modal"' in page
    assert f'action="{LIST}/{item.id}/retire"' in page
    assert 'id="aussondern"' not in page


def test_detail_hides_the_retire_button_without_write_permission_or_when_retired(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Readers and retired items get neither button nor dialog."""
    item = make_inventory_item(db_session, group, "Tuba")
    gone = make_inventory_item(db_session, group, "Alte Tuba", number="IN-9999")
    gone.retired_on = date(2026, 1, 1)
    db_session.commit()
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)
    assert "retire-modal" not in client.get(f"{LIST}/{item.id}").text

    log_in(
        client,
        member_with(db_session, group, ["inventar.schreiben", "inventar.lesen"], "Wal"),
        settings,
    )
    assert "retire-modal" not in client.get(f"{LIST}/{gone.id}").text


def test_detail_disables_the_retire_button_while_the_item_is_issued(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An open loan turns the button into a disabled one with the reason, no dialog."""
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

    page = client.get(f"{LIST}/{item.id}").text

    assert "Erst zurücknehmen" in page
    assert 'disabled aria-describedby="retire-blocked-hint"' in page
    assert "retire-modal" not in page


@pytest.mark.parametrize(
    ("level", "offered"),
    [(ShareLevel.READ, False), (ShareLevel.ISSUE, False), (ShareLevel.WRITE, True)],
)
def test_detail_of_a_shared_item_offers_retiring_only_with_the_level_write(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    level: ShareLevel,
    offered: bool,
) -> None:
    """The partner group sees the retire button and dialog only with level write (#482)."""
    item = make_inventory_item(db_session, group, "Tuba")
    youth, _ = shared_editor(client, settings, db_session, group)
    set_grant(db_session, group, youth.id, level)
    db_session.commit()

    page = client.get(f"/g/jugend/inventory/instruments/{item.id}").text

    assert ('data-bs-target="#retire-modal"' in page) is offered
    assert ('id="retire-modal"' in page) is offered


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
    # The lists of the owner apply to a shared item (#490)
    list_values(db_session, group, location="Jugendraum")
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
    """A category is added, renamed, deleted: saving leads to its page, deleting to its tab."""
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
    assert added.headers["location"] == f"{BASE}/categories/{category.id}"
    assert category.number_prefix == "LI"

    renamed = client.post(
        f"{BASE}/categories/{category.id}",
        data={"name": "Schülerinstrumente", "prefix": "SI"},
        follow_redirects=False,
    )
    db_session.refresh(category)
    assert renamed.status_code == 303
    assert renamed.headers["location"] == f"{BASE}/categories/{category.id}"
    assert category.name == "Schülerinstrumente"

    deleted = client.post(f"{BASE}/categories/{category.id}/delete", follow_redirects=False)
    assert deleted.status_code == 303
    assert deleted.headers["location"] == f"{BASE}/categories?area=instrument"
    assert db_session.get(InventoryCategory, category.id) is None


def _current_tab(html: str) -> str | None:
    """Reads the area of the tab marked as the current page on "Kategorien".

    :param html: The rendered page.
    :return: Key of the area in the link with ``aria-current``, ``None`` without one.
    """
    found = re.search(r'href="[^"]*/categories\?area=([a-z_]+)" aria-current="page"', html)
    return found.group(1) if found else None


def test_categories_page_shows_one_area_per_tab(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Each tab shows the categories of its area only, without a query the first area (#489)."""
    first = client.get(f"{BASE}/categories")
    technology = client.get(f"{BASE}/categories?area=technology")

    assert first.status_code == technology.status_code == 200
    assert _current_tab(first.text) == "instrument"
    assert "Blechblasinstrument" in first.text
    assert "Beschallung" not in first.text
    assert _current_tab(technology.text) == "technology"
    assert "Beschallung" in technology.text
    assert "Blechblasinstrument" not in technology.text
    # Every area has its tab, "Neue Kategorie" leads to the form of the area shown
    for key in ("instrument", "clothing", "office", "technology", "event", "other"):
        assert f"/categories?area={key}" in technology.text
    assert f'href="{BASE}/categories/new?area=technology"' in technology.text


def test_categories_page_with_an_unknown_area_is_404(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """An unknown area in the query answers 404 like the page "Größen"."""
    assert client.get(f"{BASE}/categories?area=nothing").status_code == 404


def test_changing_a_category_returns_to_its_page(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """Saving a category leads to its page, which names the area (#509)."""
    ensure_default_categories(db_session, group)
    db_session.commit()
    light = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Licht"
        )
    ).one()

    response = client.post(
        f"{BASE}/categories/{light.id}",
        data={"name": "Lichttechnik", "prefix": "TE"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{BASE}/categories/{light.id}"


def test_errors_show_on_the_page_of_the_category(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A refused change, deletion or new category renders its form page with the error (#509)."""
    ensure_default_categories(db_session, group)
    light = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Licht"
        )
    ).one()
    item = make_inventory_item(db_session, group, "Scheinwerfer", area="technology")
    item.category_id = light.id
    db_session.commit()

    renamed = client.post(
        f"{BASE}/categories/{light.id}", data={"name": "beschallung", "prefix": "TE"}
    )
    deleted = client.post(f"{BASE}/categories/{light.id}/delete")
    added = client.post(
        f"{BASE}/categories", data={"area": "event", "name": "bestuhlung", "prefix": ""}
    )

    assert renamed.status_code == deleted.status_code == added.status_code == 400
    assert "gibt es schon" in renamed.text
    assert 'value="beschallung"' in renamed.text
    assert f'action="{BASE}/categories/{light.id}"' in renamed.text
    assert "noch ein Gegenstand" in deleted.text
    assert f'action="{BASE}/categories/{light.id}"' in deleted.text
    assert "gibt es schon" in added.text
    assert 'name="area" value="event"' in added.text
    assert 'value="bestuhlung"' in added.text
    assert "Blechblasinstrument" not in renamed.text + deleted.text + added.text


def test_unknown_area_of_a_new_category_shows_the_first_tab(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A new category with an unknown area is refused above the list of the first area."""
    ensure_default_categories(db_session, group)
    db_session.commit()

    response = client.post(
        f"{BASE}/categories", data={"area": "nothing", "name": "x", "prefix": ""}
    )

    assert response.status_code == 400
    assert _current_tab(response.text) == "instrument"
    assert "Bitte einen Bereich wählen." in response.text


def test_categories_list_shows_name_prefix_and_number_of_items(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The list is a table with a link to the page of each category and the makers below (#509)."""
    ensure_default_categories(db_session, group)
    light = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Licht"
        )
    ).one()
    for name in ("Scheinwerfer", "Dimmer"):
        make_inventory_item(db_session, group, name, area="technology").category_id = light.id
    db_session.commit()

    page = " ".join(client.get(f"{BASE}/categories?area=technology").text.split())

    row = f'<a href="{BASE}/categories/{light.id}">Licht</a></td>'
    assert f'{row} <td>{light.number_prefix}</td> <td class="text-end">2</td>' in page
    assert f'href="{BASE}/categories/new?area=technology"' in page
    assert "Hersteller und Modelle" in page
    # The forms moved to the page of the category
    assert 'name="opt_check_kinds"' not in page
    assert 'name="prefix"' not in page


def test_category_page_shows_the_form_with_back_link_and_delete(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A category page has the form, a link back to its tab, and delete only when empty (#509)."""
    ensure_default_categories(db_session, group)
    light = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Licht"
        )
    ).one()
    db_session.commit()

    page = client.get(f"{BASE}/categories/{light.id}").text

    assert 'value="Licht"' in page
    assert f'action="{BASE}/categories/{light.id}"' in page
    assert f'href="{BASE}/categories?area=technology"' in page
    assert f'action="{BASE}/categories/{light.id}/delete"' in page
    assert 'name="checks_sent"' in page

    make_inventory_item(db_session, group, "Scheinwerfer", area="technology").category_id = light.id
    db_session.commit()
    busy = client.get(f"{BASE}/categories/{light.id}").text

    assert "Löschen erst möglich" in busy
    assert "/delete" not in busy


def test_category_page_highlights_save_only_after_a_change(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """The save button starts as outline and is marked for save-highlight.js (#510)."""
    ensure_default_categories(db_session, group)
    light = db_session.scalars(
        select(InventoryCategory).where(
            InventoryCategory.group_id == group.id, InventoryCategory.name == "Licht"
        )
    ).one()
    db_session.commit()

    page = client.get(f"{BASE}/categories/{light.id}").text

    assert "data-highlight-save" in page
    assert 'class="btn btn-outline-secondary" data-save-button' in page
    assert "js/save-highlight.js" in page


def test_new_category_page_is_the_form_of_the_area(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """``/categories/new`` shows the empty form of the area; an unknown area is a 404 (#509)."""
    page = client.get(f"{BASE}/categories/new?area=technology").text

    assert 'name="area" value="technology"' in page
    assert f'action="{BASE}/categories"' in page
    assert f'href="{BASE}/categories?area=technology"' in page
    assert client.get(f"{BASE}/categories/new?area=nothing").status_code == 404


def test_category_pages_of_other_groups_and_readers_are_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """A foreign or unknown category id is a 404, a reader gets 403 (#509)."""
    other = make_group(db_session, "fremd", account=group.account)
    foreign = InventoryCategory(
        group_id=other.id, area="instrument", name="Fremd", number_prefix="FR"
    )
    own = InventoryCategory(group_id=group.id, area="instrument", name="Eigen", number_prefix="EI")
    db_session.add_all([foreign, own])
    db_session.commit()

    assert client.get(f"{BASE}/categories/{foreign.id}").status_code == 404
    assert client.get(f"{BASE}/categories/{uuid.uuid4()}").status_code == 404
    log_in(client, member_with(db_session, group, ["inventar.lesen"], "Lea"), settings)
    assert client.get(f"{BASE}/categories/new").status_code == 403
    assert client.get(f"{BASE}/categories/{own.id}").status_code == 403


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


def test_detail_of_a_retired_item_lets_the_reason_badge_wrap(
    client: TestClient, db_session: Session, group: Group, keeper: User
) -> None:
    """A long retirement reason sits in a wrapping badge, so the page stays in width (#646)."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.retired_on = date(2026, 12, 8)
    item.retired_reason = "Bei der Inventur am 08.12.2026 nicht gefunden"
    db_session.commit()

    page = client.get(f"{LIST}/{item.id}").text

    assert re.search(r'class="nw-badge nw-badge-warn nw-badge-wrap">[^<]*Bei der Inventur', page)
