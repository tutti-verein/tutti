# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for kinds and intervals of inspection per category of the inventory (#488).

Covers the service (an item takes kind and interval only from the lists of its category, an
unchanged old value stays, a category without lists inspects nothing), the item form with its
selects and the htmx route ``…/{type_path}/fields``, the detail page, the page "Wartung", the
section "Prüfung" of "Kategorien", inspection records with a kind (web and API), the
JSON API of categories and items, and the way back of the export into the Excel import. Groups
and names are invented (Beispielstadt, Musterhausen).
"""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    Role,
    User,
)
from tutti.modules.inventar.checks import learn_checks, set_checks
from tutti.modules.inventar.excel_import.service import (
    analyze,
    apply_import,
    suggest_columns,
    suggest_plan,
)
from tutti.modules.inventar.export import IMPORT_COLUMNS
from tutti.modules.inventar.maintenance import (
    MaintenanceValues,
    check_states,
    checks_enabled,
    create_record,
    interval_of,
)
from tutti.modules.inventar.service import (
    InventoryError,
    ItemValues,
    create_category,
    create_item,
    update_item,
)
from tutti.table_import import parse_workbook

WEB = "/g/beispiel/inventory"
API = "/api/v1/g/beispiel/inventory"
DGUV = "Elektroprüfung (DGUV V3)"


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
def light(db_session: Session, group: Group) -> InventoryCategory:
    """Creates the technology category "Licht" with two kinds, 12 and 24 months, default 12.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The category.
    """
    category = create_category(
        db_session,
        group,
        "technology",
        "Licht",
        "L",
        12,
        check_kinds=[DGUV, "Sichtprüfung"],
        check_intervals=[12, 24],
    )
    db_session.commit()
    return category


@pytest.fixture
def cases(db_session: Session, group: Group) -> InventoryCategory:
    """Creates the technology category "Koffer" without any inspection.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The category.
    """
    category = create_category(db_session, group, "technology", "Koffer", "K")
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


def new_item(
    db: Session,
    group: Group,
    category: InventoryCategory | None,
    name: str = "Scheinwerfer",
    **values: object,
) -> InventoryItem:
    """Creates a technology item through the service, with all checks.

    :param db: Database session of the test, committed at the end.
    :param group: The group.
    :param category: Category of the item, ``None`` for none.
    :param name: Name of the item.
    :param values: Further fields of ``ItemValues``.
    :return: The item.
    """
    item = create_item(
        db,
        group,
        "technology",
        ItemValues(name=name, category_id=category.id if category else None, **values),
    )
    db.commit()
    return item


# --- service ------------------------------------------------------------------------------------


def test_a_category_without_lists_inspects_nothing(
    db_session: Session, group: Group, cases: InventoryCategory
) -> None:
    """An item of a category without kinds and intervals is never due, never "nie geprüft"."""
    item = new_item(db_session, group, cases, "Transportkoffer", last_checked_on=date(2020, 1, 1))
    loose = new_item(db_session, group, None, "Kabeltrommel")

    assert not checks_enabled(cases)
    assert not checks_enabled(None)
    assert interval_of(item) is None
    states = check_states(db_session, [item, loose])
    for state in states.values():
        assert state.next_check_on is None
        assert not state.never_checked
        assert state.due() is None


def test_a_category_with_lists_takes_kind_and_interval_from_them(
    db_session: Session, group: Group, light: InventoryCategory
) -> None:
    """Kind in the spelling of the list, interval from the list, the default when empty."""
    item = new_item(db_session, group, light, check_kind="sichtprüfung", check_interval_months=24)
    plain = new_item(db_session, group, light, "Verfolger")

    assert item.check_kind == "Sichtprüfung"
    assert interval_of(item) == 24
    assert interval_of(plain) == 12
    assert check_states(db_session, [plain])[plain.id].never_checked


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"check_kind": "Druckprüfung"}, "check_kind"),
        ({"check_interval_months": 6}, "check_interval_months"),
    ],
)
def test_a_value_outside_the_list_is_refused_at_its_field(
    db_session: Session,
    group: Group,
    light: InventoryCategory,
    values: dict[str, object],
    field: str,
) -> None:
    """A kind or interval the category does not list is an error at that field."""
    with pytest.raises(InventoryError) as error:
        new_item(db_session, group, light, **values)

    assert error.value.field == field


def test_without_category_no_new_kind_or_interval_is_taken(
    db_session: Session, group: Group
) -> None:
    """An item without category cannot get a kind or interval."""
    with pytest.raises(InventoryError) as error:
        new_item(db_session, group, None, check_kind=DGUV)

    assert error.value.field == "check_kind"


def test_an_old_value_outside_the_list_stays_until_it_is_changed(
    db_session: Session, group: Group, light: InventoryCategory
) -> None:
    """Kind and interval no longer listed stay when sent unchanged; another value is refused."""
    item = new_item(db_session, group, light)
    item.check_kind = "Alte Prüfung"
    item.check_interval_months = 36
    db_session.commit()
    kept = ItemValues(
        name=item.name,
        number=item.number,
        category_id=light.id,
        check_kind="Alte Prüfung",
        check_interval_months=36,
    )

    update_item(db_session, item, kept)
    db_session.commit()
    assert (item.check_kind, item.check_interval_months) == ("Alte Prüfung", 36)

    with pytest.raises(InventoryError) as error:
        update_item(db_session, item, ItemValues(**{**kept.__dict__, "check_interval_months": 48}))
    assert error.value.field == "check_interval_months"


def test_set_checks_refuses_a_default_outside_the_list_unless_learned(
    db_session: Session, group: Group, cases: InventoryCategory
) -> None:
    """The default must be one of the intervals; ``learn_default`` adds it instead."""
    with pytest.raises(InventoryError) as error:
        set_checks(cases, [], [12], 24)
    assert error.value.field == "check_interval_months"

    set_checks(cases, ["Sichtprüfung", " sichtprüfung "], ["24", 12], 6, learn_default=True)
    assert cases.check_kinds == ["Sichtprüfung"]
    assert cases.check_intervals == [6, 12, 24]
    assert cases.check_interval_months == 6


def test_learn_checks_adds_kind_and_interval_once(
    db_session: Session, group: Group, light: InventoryCategory
) -> None:
    """Imports add a missing kind and interval to the lists, a listed kind keeps its spelling."""
    assert learn_checks(light, "Druckprüfung", 6) == ("Druckprüfung", 6)
    assert learn_checks(light, "druckprüfung", 6) == ("Druckprüfung", 6)

    assert light.check_kinds == [DGUV, "Sichtprüfung", "Druckprüfung"]
    assert light.check_intervals == [6, 12, 24]


def test_an_inspection_record_takes_a_kind_of_the_category_only(
    db_session: Session, group: Group, light: InventoryCategory, cases: InventoryCategory
) -> None:
    """Inspections name a listed kind; other kinds of records drop it; a foreign kind is refused."""
    item = new_item(db_session, group, light)

    def values(kind: MaintenanceKind, check_kind: str) -> MaintenanceValues:
        return MaintenanceValues(
            kind=kind,
            status=MaintenanceStatus.DONE,
            description="Prüfung",
            reported_on=date(2026, 11, 2),
            done_on=date(2026, 11, 2),
            check_kind=check_kind,
        )

    record = create_record(db_session, item, values(MaintenanceKind.INSPECTION, "sichtprüfung"))
    repair = create_record(db_session, item, values(MaintenanceKind.REPAIR, DGUV))
    db_session.commit()
    assert record.check_kind == "Sichtprüfung"
    assert repair.check_kind is None

    with pytest.raises(InventoryError) as error:
        create_record(db_session, item, values(MaintenanceKind.INSPECTION, "Druckprüfung"))
    assert error.value.field == "check_kind"
    db_session.rollback()

    case = new_item(db_session, group, cases, "Koffer")
    with pytest.raises(InventoryError):
        create_record(db_session, case, values(MaintenanceKind.INSPECTION, DGUV))


# --- web: item form and detail -----------------------------------------------------------------


def test_form_shows_no_check_fields_for_a_category_without_checks(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
    cases: InventoryCategory,
) -> None:
    """The htmx route hides the fields for "Koffer" and offers the lists of "Licht"."""
    log_in(client, keeper, settings)

    hidden = client.get(f"{WEB}/technology/fields", params={"category_id": str(cases.id)})
    assert hidden.status_code == 200
    assert 'id="check-fields"' in hidden.text
    assert "Prüfart" not in hidden.text
    assert 'type="hidden" name="check_kind"' in hidden.text

    shown = client.get(
        f"{WEB}/technology/fields",
        params={"category_id": str(light.id), "check_kind": "Sichtprüfung"},
    )
    assert shown.status_code == 200
    assert '<select class="form-select" id="check_kind" name="check_kind"' in shown.text
    assert DGUV in shown.text
    assert '<option value="Sichtprüfung" selected>' in shown.text
    assert "24 Monate" in shown.text
    assert "12 Monate" in shown.text


def test_new_form_without_category_shows_no_check_fields(
    client: TestClient, settings: Settings, group: Group, keeper: User, light: InventoryCategory
) -> None:
    """Before a category is chosen there is nothing to inspect."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/technology/new")

    assert page.status_code == 200
    assert 'id="check-fields"' in page.text
    assert 'for="check_kind"' not in page.text


def test_form_stores_kind_and_interval_and_refuses_a_foreign_one_at_the_field(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """A listed kind and interval are stored; an interval outside the list is a 400 at the field."""
    log_in(client, keeper, settings)
    data = {"name": "Scheinwerfer", "category_id": str(light.id), "quantity": "1"}

    refused = client.post(f"{WEB}/technology", data={**data, "check_interval_months": "6"})
    assert refused.status_code == 400
    assert 'id="check_interval_months-error"' in refused.text

    created = client.post(
        f"{WEB}/technology",
        data={**data, "check_kind": DGUV, "check_interval_months": "24"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == group.id)).one()
    assert (item.check_kind, item.check_interval_months) == (DGUV, 24)

    detail = client.get(f"{WEB}/technology/{item.id}")
    assert "Prüfart" in detail.text
    assert DGUV in detail.text
    assert "24 Monate" in detail.text


def test_detail_of_an_item_without_checks_shows_no_check_facts(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    cases: InventoryCategory,
) -> None:
    """No "Nächste Prüfung", no "Prüfintervall" for a category that inspects nothing."""
    item = new_item(db_session, group, cases, "Transportkoffer", last_checked_on=date(2020, 1, 1))
    log_in(client, keeper, settings)

    detail = client.get(f"{WEB}/technology/{item.id}")

    assert detail.status_code == 200
    assert "Nächste Prüfung" not in detail.text
    assert "Prüfintervall" not in detail.text
    assert "Zuletzt geprüft" not in detail.text


def test_maintenance_page_lists_no_item_of_a_category_without_checks(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
    cases: InventoryCategory,
) -> None:
    """An old item of "Koffer" is not overdue; one of "Licht" checked long ago is."""
    new_item(db_session, group, cases, "Transportkoffer", last_checked_on=date(2020, 1, 1))
    new_item(db_session, group, light, "Verfolger", last_checked_on=date(2020, 1, 1))
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/maintenance")

    assert page.status_code == 200
    assert "Verfolger" in page.text
    assert "Transportkoffer" not in page.text


def test_maintenance_form_offers_the_kinds_only_where_the_category_has_some(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
    cases: InventoryCategory,
) -> None:
    """The select "Prüfart" shows for "Licht" and stores the kind; "Koffer" has none."""
    item = new_item(db_session, group, light)
    case = new_item(db_session, group, cases, "Transportkoffer")
    log_in(client, keeper, settings)

    assert 'id="check_kind"' in client.get(f"{WEB}/technology/{item.id}/maintenance/new").text
    assert 'id="check_kind"' not in client.get(f"{WEB}/technology/{case.id}/maintenance/new").text

    response = client.post(
        f"{WEB}/technology/{item.id}/maintenance",
        data={
            "kind": "inspection",
            "status": "done",
            "description": "Jährliche Prüfung",
            "reported_on": "2026-11-02",
            "done_on": "2026-11-02",
            "check_kind": DGUV,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    record = db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.item_id == item.id)
    ).one()
    assert record.check_kind == DGUV
    assert DGUV in client.get(f"{WEB}/technology/{item.id}").text


# --- web: categories ----------------------------------------------------------------------------


def test_categories_page_stores_kinds_intervals_and_the_default(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """Chips plus new values become the lists, the select "Standard" picks the default."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{light.id}",
        data={
            "name": "Licht",
            "prefix": "L",
            "checks_sent": "1",
            "opt_check_kinds": [DGUV],
            "new_check_kinds": "Funktionstest",
            "opt_check_intervals": ["12"],
            "new_check_intervals": "6, 36",
            "interval": "36",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.expire_all()
    assert light.check_kinds == [DGUV, "Funktionstest"]
    assert light.check_intervals == [6, 12, 36]
    assert light.check_interval_months == 36


def test_categories_page_refuses_an_interval_out_of_range(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """The error shows on the page, nothing is stored."""
    log_in(client, keeper, settings)
    data = {"name": "Licht", "prefix": "L", "checks_sent": "1", "opt_check_intervals": ["12"]}

    wide = client.post(
        f"{WEB}/categories/{light.id}",
        data={**data, "new_check_intervals": "200", "interval": "12"},
    )
    assert wide.status_code == 400
    assert "zwischen 1 und 120" in wide.text
    db_session.expire_all()
    assert light.check_intervals == [12, 24]


def test_saving_without_the_default_in_the_list_clears_the_default(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """A chip of the default removed by the script leaves no default instead of an error."""
    log_in(client, keeper, settings)
    light.check_interval_months = 24
    db_session.commit()

    response = client.post(
        f"{WEB}/categories/{light.id}",
        data={
            "name": "Licht",
            "prefix": "L",
            "checks_sent": "1",
            "opt_check_kinds": [DGUV],
            # The chip "24" is gone, the select still sends the old default
            "opt_check_intervals": ["12"],
            "interval": "24",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.expire_all()
    assert light.check_intervals == [12]
    assert light.check_interval_months is None


def test_removing_the_default_interval_with_its_button_clears_the_default(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """The button × of the default interval takes it out of the list and empties the default."""
    log_in(client, keeper, settings)

    response = client.post(
        f"{WEB}/categories/{light.id}",
        data={
            "name": "Licht",
            "prefix": "L",
            "checks_sent": "1",
            "opt_check_kinds": [DGUV, "Sichtprüfung"],
            "opt_check_intervals": ["12", "24"],
            "interval": "12",
            "remove_check_intervals": "12",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.expire_all()
    assert light.check_intervals == [24]
    assert light.check_interval_months is None


def test_a_new_category_gets_its_lists_and_an_old_form_its_interval(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The add form takes chips; a form without the section learns the interval into the list."""
    log_in(client, keeper, settings)

    for data in (
        {"area": "technology", "name": "Beschallung", "checks_sent": "1", "new_check_kinds": DGUV},
        {"area": "technology", "name": "Kabel", "interval": "24"},
    ):
        response = client.post(f"{WEB}/categories", data=data, follow_redirects=False)
        assert response.status_code == 303

    created = {
        c.name: c
        for c in db_session.scalars(
            select(InventoryCategory).where(InventoryCategory.group_id == group.id)
        )
    }
    assert created["Beschallung"].check_kinds == [DGUV]
    assert created["Beschallung"].check_intervals == []
    assert created["Kabel"].check_intervals == [24]
    assert created["Kabel"].check_interval_months == 24


def test_categories_page_shows_the_section_with_chips(
    client: TestClient, settings: Settings, group: Group, keeper: User, light: InventoryCategory
) -> None:
    """The page of "Licht" shows kinds and intervals of "Licht" as chips and the select."""
    log_in(client, keeper, settings)

    page = client.get(f"{WEB}/categories/{light.id}")

    assert page.status_code == 200
    assert f'name="opt_check_kinds" value="{DGUV}"' in page.text
    assert 'name="opt_check_intervals" value="24"' in page.text
    assert f'id="cat-{light.id}-interval" name="interval"' in page.text


# --- API ---------------------------------------------------------------------------------------


def test_api_categories_read_and_write_the_lists(
    client: TestClient, db_session: Session, group: Group, keeper: User, idp: FakeIdp
) -> None:
    """POST takes lists and default; an old client with only the default gets it as list."""
    headers = auth(idp, keeper)

    created = client.post(
        f"{API}/categories",
        json={
            "area": "technology",
            "name": "Licht",
            "check_kinds": [DGUV],
            "check_intervals": [24, 12],
            "check_interval_months": 12,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["check_kinds"], body["check_intervals"]) == ([DGUV], [12, 24])

    old = client.post(
        f"{API}/categories",
        json={"area": "technology", "name": "Kabel", "check_interval_months": 6},
        headers=headers,
    )
    assert old.json()["check_intervals"] == [6]

    outside = client.post(
        f"{API}/categories",
        json={
            "area": "technology",
            "name": "Ton",
            "check_intervals": [12],
            "check_interval_months": 6,
        },
        headers=headers,
    )
    assert outside.status_code == 422

    patched = client.patch(
        f"{API}/categories/{body['id']}", json={"check_intervals": [24]}, headers=headers
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["check_intervals"] == [24]
    # The default 12 is no longer listed, so it goes
    assert patched.json()["check_interval_months"] is None


def test_api_items_take_kinds_from_the_list_and_show_no_checks_without_lists(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    idp: FakeIdp,
    light: InventoryCategory,
    cases: InventoryCategory,
) -> None:
    """422 outside the list; an item of "Koffer" is never due and never "nie geprüft"."""
    headers = auth(idp, keeper)
    base = {"area": "technology", "name": "Scheinwerfer", "category_id": str(light.id)}

    refused = client.post(
        f"{API}/items", json={**base, "check_kind": "Druckprüfung"}, headers=headers
    )
    assert refused.status_code == 422

    created = client.post(
        f"{API}/items",
        json={**base, "check_kind": DGUV, "check_interval_months": 24},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["check_kind"], item["check_interval_months"]) == (DGUV, 24)
    assert item["checks_enabled"] is True
    assert item["never_checked"] is True

    case = client.post(
        f"{API}/items",
        json={
            "area": "technology",
            "name": "Koffer",
            "category_id": str(cases.id),
            "last_checked_on": "2020-01-01",
        },
        headers=headers,
    ).json()
    assert case["checks_enabled"] is False
    assert case["never_checked"] is False
    assert case["next_check_on"] is None

    patched = client.patch(
        f"{API}/items/{item['id']}", json={"check_interval_months": 6}, headers=headers
    )
    assert patched.status_code == 422


def test_api_inspection_records_carry_the_kind(
    client: TestClient,
    db_session: Session,
    group: Group,
    keeper: User,
    idp: FakeIdp,
    light: InventoryCategory,
) -> None:
    """POST takes a listed kind, a foreign one is 422."""
    item = new_item(db_session, group, light)
    headers = auth(idp, keeper)
    body = {
        "kind": "inspection",
        "status": "done",
        "description": "Jährliche Prüfung",
        "reported_on": "2026-11-02",
        "done_on": "2026-11-02",
    }

    created = client.post(
        f"{API}/items/{item.id}/maintenance", json={**body, "check_kind": DGUV}, headers=headers
    )
    assert created.status_code == 201, created.text
    assert created.json()["check_kind"] == DGUV

    refused = client.post(
        f"{API}/items/{item.id}/maintenance",
        json={**body, "check_kind": "Druckprüfung"},
        headers=headers,
    )
    assert refused.status_code == 422


# --- export and import -------------------------------------------------------------------------


def test_the_export_column_pruefart_is_found_by_the_import() -> None:
    """The column "Prüfart" of the export maps to ``check_kind`` of the import."""
    names = [label for _key, label in IMPORT_COLUMNS]
    assert "Prüfart" in names

    columns = suggest_columns(names, "items")

    assert columns[names.index("Prüfart")] == "check_kind"


def test_export_goes_back_into_a_new_group_with_its_kind(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    light: InventoryCategory,
) -> None:
    """A new group of the same account gets the item with its kind, the category learns it.

    The export has no column for the interval (before #488 neither), so only the kind travels.
    """
    new_item(db_session, group, light, check_kind=DGUV, check_interval_months=24)
    log_in(client, keeper, settings)
    response = client.get(f"{WEB}/export", params={"format": "xlsx"})
    assert response.status_code == 200
    fresh = make_group(db_session, "neu", "Brassband Musterhausen", account=group.account)
    fresh.enabled_modules = [*fresh.enabled_modules, "inventar"]
    db_session.commit()

    sheets = parse_workbook("inventar.xlsx", response.content)
    report = analyze(db_session, fresh, sheets, suggest_plan(sheets), may_issue=False)
    assert report.errors == 0
    assert report.count("create") == 1
    apply_import(db_session, fresh, report, keeper.id)

    item = db_session.scalars(select(InventoryItem).where(InventoryItem.group_id == fresh.id)).one()
    assert item.check_kind == DGUV
    assert item.category is not None
    assert item.category.check_kinds == [DGUV]

    again = analyze(db_session, group, sheets, suggest_plan(sheets), may_issue=False)
    assert again.count("unchanged") == 1
