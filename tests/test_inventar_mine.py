# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for "Meine Ausrüstung" (#210): the items issued to the member asking.

A member with only ``inventar.eigene`` (no read permission) sees the open loans whose recipient
is their own membership, on the page, the detail page and the API, with the fields a member may
see and never purchase data, notes or location. The tests also cover the rights (403 for a plain
member, 404 for outsiders and a switched-off module), the sidebar entry and the overview tile.
Groups and people are invented (Beispielstadt).
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.service import record_loan
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    ItemCondition,
    Loan,
    Membership,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import set_grant

WEB = "/g/beispiel/inventory"
MINE = f"{WEB}/mine"
API = "/api/v1/g/beispiel/inventory/mine"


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
    """Creates the group ``beispiel`` with the inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def holder(db_session: Session, group: Group) -> User:
    """Creates a member whose only permission is ``inventar.eigene``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [OWN], "Erika Eigene")


@pytest.fixture
def other(db_session: Session, group: Group) -> User:
    """Creates a second member with only ``inventar.eigene``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, [OWN], "Otto Anderer")


@pytest.fixture
def plain(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``inventar.eigene``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def issue(
    db: Session,
    group: Group,
    item: InventoryItem,
    user: User | None,
    *,
    due_on: date | None = None,
    returned_on: date | None = None,
    condition_out: ItemCondition | None = None,
    free_text: str = "Erika Muster",
) -> None:
    """Issues an item to a member, or to a free-text recipient when no user is given.

    :param db: Database session, committed at the end.
    :param group: Group that issues.
    :param item: The item.
    :param user: Member who gets it, ``None`` for a free-text recipient.
    :param due_on: Planned return.
    :param returned_on: Day of return, ``None`` keeps the loan open.
    :param condition_out: Condition at issue.
    :param free_text: Recipient name when no member is given.
    """
    membership_id = None
    name = free_text
    if user is not None:
        membership_id = db.scalars(
            select(Membership.id).where(
                Membership.group_id == group.id, Membership.user_id == user.id
            )
        ).one()
        name = user.display_name
    loan = record_loan(
        db,
        group_id=group.id,
        kind=ITEM_LOAN_KIND,
        object_id=item.id,
        recipient=name,
        membership_id=membership_id,
        issued_on=today() - timedelta(days=30),
        due_on=due_on,
        returned_on=returned_on,
    )
    loan.condition_out = condition_out
    db.commit()


# --- list -------------------------------------------------------------------------------------


def test_list_shows_only_open_items_issued_to_the_member(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    other: User,
) -> None:
    """The page lists name and number of own open loans, not others', free-text or returned ones."""
    mine = make_inventory_item(db_session, group, "Eigene Tuba", number="IN-0001")
    foreign = make_inventory_item(db_session, group, "Fremde Posaune", number="IN-0002")
    free = make_inventory_item(db_session, group, "Freitext Horn", number="IN-0003")
    back = make_inventory_item(db_session, group, "Zurueck Flöte", number="IN-0004")
    issue(db_session, group, mine, holder)
    issue(db_session, group, foreign, other)
    issue(db_session, group, free, None)
    issue(db_session, group, back, holder, returned_on=today() - timedelta(days=1))
    log_in(client, holder, settings)

    response = client.get(MINE)

    assert response.status_code == 200
    assert "Eigene Tuba" in response.text
    assert "IN-0001" in response.text
    for hidden in ("Fremde Posaune", "IN-0002", "Freitext Horn", "IN-0003", "Zurueck", "IN-0004"):
        assert hidden not in response.text


def test_inventory_start_page_stays_forbidden_with_only_eigene(
    client: TestClient, settings: Settings, group: Group, holder: User
) -> None:
    """``inventar.eigene`` does not replace the read permission: the module start page is 403."""
    log_in(client, holder, settings)

    assert client.get(WEB).status_code == 403


# --- detail -----------------------------------------------------------------------------------


def test_detail_shows_member_fields_and_hides_internal_ones(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """Detail shows maker, size and condition at issue, but no price, note or location."""
    item = make_inventory_item(
        db_session, group, "Galajacke", area="clothing", number="UN-0007", details={"size": "52"}
    )
    item.manufacturer = "Tuchwerk Musterhausen"
    item.purchase_cost = Decimal("1234.56")
    item.note = "Geheime Bemerkung"
    item.location = "Kellerregal Nord"
    db_session.commit()
    issue(db_session, group, item, holder, condition_out=ItemCondition.USED)
    log_in(client, holder, settings)

    response = client.get(f"{MINE}/{item.id}")

    assert response.status_code == 200
    for shown in (
        "Galajacke",
        "UN-0007",
        "Tuchwerk Musterhausen",
        "Größe",
        "52",
        "<dd>Gebraucht</dd>",
    ):
        assert shown in response.text
    # Price forms keep a separator: a bare digit run like "1234" can occur by chance in
    # UUIDs, nonces or tokens and made this test flaky.
    for hidden in (
        "1234,56",
        "1234.56",
        "1.234,56",
        "1,234.56",
        "Geheime Bemerkung",
        "Kellerregal Nord",
    ):
        assert hidden not in response.text


def test_detail_of_foreign_or_returned_item_is_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    other: User,
) -> None:
    """An item issued to someone else and an already returned one answer 404."""
    foreign = make_inventory_item(db_session, group, "Fremde Posaune")
    back = make_inventory_item(db_session, group, "Zurueck Flöte")
    issue(db_session, group, foreign, other)
    issue(db_session, group, back, holder, returned_on=today() - timedelta(days=1))
    log_in(client, holder, settings)

    assert client.get(f"{MINE}/{foreign.id}").status_code == 404
    assert client.get(f"{MINE}/{back.id}").status_code == 404


# --- rights -----------------------------------------------------------------------------------


def test_plain_member_gets_403_on_list_detail_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    plain: User,
) -> None:
    """Without ``inventar.eigene`` list, detail and API answer 403."""
    item = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, item, plain)
    log_in(client, plain, settings)

    web = [client.get(MINE).status_code, client.get(f"{MINE}/{item.id}").status_code]
    api = client.get(API, headers=auth(idp, plain)).status_code

    assert web == [403, 403]
    assert api == 403


def test_non_member_gets_404_on_list_detail_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """Someone outside the group sees the pages and the API as non-existent."""
    item = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, item, holder)
    outsider = make_user(db_session, "Fritz Fremd")
    log_in(client, outsider, settings)

    web = [client.get(MINE).status_code, client.get(f"{MINE}/{item.id}").status_code]
    api = client.get(API, headers=auth(idp, outsider)).status_code

    assert web == [404, 404]
    assert api == 404


def test_switched_off_module_is_404(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """A group without the inventory module answers 404 on page, detail and API."""
    item = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, item, holder)
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()
    log_in(client, holder, settings)

    web = [client.get(MINE).status_code, client.get(f"{MINE}/{item.id}").status_code]
    api = client.get(API, headers=auth(idp, holder)).status_code

    assert web == [404, 404]
    assert api == 404


# --- navigation and tile ----------------------------------------------------------------------


def test_sidebar_has_my_equipment_but_not_the_overview_with_only_eigene(
    client: TestClient, settings: Settings, group: Group, holder: User
) -> None:
    """The sidebar links "Meine Ausrüstung" but not the inventory overview."""
    log_in(client, holder, settings)

    page = client.get("/g/beispiel")

    assert page.status_code == 200
    assert f'href="{MINE}"' in page.text
    assert f'href="{WEB}"' not in page.text


def test_sidebar_hides_my_equipment_from_a_plain_member(
    client: TestClient, settings: Settings, group: Group, plain: User
) -> None:
    """A member without ``inventar.eigene`` gets no entry "Meine Ausrüstung"."""
    log_in(client, plain, settings)

    page = client.get("/g/beispiel")

    assert "Meine Ausrüstung" not in page.text


def test_start_page_asks_for_the_receipt_of_what_was_issued(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """The block "Empfang bestätigen" (#1365) names the item until the member confirms it."""
    log_in(client, holder, settings)
    before = client.get("/g/beispiel")
    item = make_inventory_item(db_session, group, "Tuba")
    issue(db_session, group, item, holder)
    after = client.get("/g/beispiel")

    assert "Empfang bestätigen" not in before.text
    assert "Empfang bestätigen" in after.text and "<strong>Tuba</strong>" in after.text

    db_session.query(Loan).one().confirmed_at = utc_now()
    db_session.commit()
    assert "Empfang bestätigen" not in client.get("/g/beispiel").text


# --- API --------------------------------------------------------------------------------------


def test_api_returns_member_fields_without_internal_ones(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, holder: User
) -> None:
    """The API lists the item with the member fields and none of price, note or location."""
    item = make_inventory_item(
        db_session, group, "Galajacke", area="clothing", number="UN-0007", details={"size": "52"}
    )
    item.purchase_cost = Decimal("99.00")
    item.note = "Geheime Bemerkung"
    item.location = "Kellerregal Nord"
    db_session.commit()
    issue(db_session, group, item, holder, condition_out=ItemCondition.VERY_GOOD)

    response = client.get(API, headers=auth(idp, holder))

    assert response.status_code == 200
    [row] = response.json()
    assert row["item_id"] == str(item.id)
    assert (row["number"], row["name"], row["area"]) == ("UN-0007", "Galajacke", "clothing")
    assert row["details"] == [{"label": "Größe", "value": "52"}]
    assert row["condition_out"] == "very_good"
    assert row["due_on"] is None
    assert row["overdue"] is False
    for forbidden in ("purchase_cost", "note", "location"):
        assert forbidden not in row


def test_api_sorts_by_due_day_and_flags_overdue(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, holder: User
) -> None:
    """Earlier return first, no return day last; only a past return day is overdue."""
    none = make_inventory_item(db_session, group, "Ohne Datum")
    late = make_inventory_item(db_session, group, "Spaet")
    early = make_inventory_item(db_session, group, "Ueberfaellig")
    issue(db_session, group, none, holder)
    issue(db_session, group, late, holder, due_on=today() + timedelta(days=10))
    issue(db_session, group, early, holder, due_on=today() - timedelta(days=3))

    rows = client.get(API, headers=auth(idp, holder)).json()

    assert [row["name"] for row in rows] == ["Ueberfaellig", "Spaet", "Ohne Datum"]
    assert [row["overdue"] for row in rows] == [True, False, False]


# --- several groups and app admins ------------------------------------------------------------


def second_group(db: Session, group: Group, slug: str, name: str) -> Group:
    """Creates a second group of the same account with the inventory switched on.

    :param db: Database session of the test.
    :param group: The first group, which fixes the account.
    :param slug: Slug of the new group.
    :param name: Display name of the new group.
    :return: The group.
    """
    created = make_group(db, slug, name, account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db.commit()
    return created


def join_with_own(db: Session, group: Group, user: User) -> None:
    """Makes an existing user a member of a group with only ``inventar.eigene``.

    :param db: Database session of the test, committed at the end.
    :param group: Group to join.
    :param user: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {user.display_name}")
    role.permissions = [RolePermission(permission=OWN)]
    db.add(role)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()


def test_item_shared_at_level_issue_shows_only_in_the_group_that_issued_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group, holder: User
) -> None:
    """An item of group A shared to B at "issue" and issued by B is listed in B, not in A."""
    youth = second_group(db_session, group, "jugend", "Jugendkapelle Beispielstadt")
    join_with_own(db_session, youth, holder)
    item = make_inventory_item(db_session, group, "Geteilte Trompete", number="IN-0042")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    issue(db_session, youth, item, holder)
    log_in(client, holder, settings)

    in_youth = client.get("/g/jugend/inventory/mine")
    in_owner = client.get(MINE)

    assert in_youth.status_code == 200
    assert "Geteilte Trompete" in in_youth.text
    assert in_owner.status_code == 200
    assert "Geteilte Trompete" not in in_owner.text
    assert client.get(f"/g/jugend/inventory/mine/{item.id}").status_code == 200
    assert client.get(f"{MINE}/{item.id}").status_code == 404


def test_member_of_two_groups_sees_per_group_only_its_own_issued_item(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """Each group, on page and API, shows only the item that group issued to the member."""
    musterhausen = second_group(db_session, group, "musterhausen", "Brassband Musterhausen")
    join_with_own(db_session, musterhausen, holder)
    tuba = make_inventory_item(db_session, group, "Beispiel Tuba", number="IN-0001")
    horn = make_inventory_item(db_session, musterhausen, "Muster Horn", number="MH-0001")
    issue(db_session, group, tuba, holder)
    issue(db_session, musterhausen, horn, holder)
    log_in(client, holder, settings)
    other_web = "/g/musterhausen/inventory/mine"
    other_api = "/api/v1/g/musterhausen/inventory/mine"

    page_a, page_b = client.get(MINE), client.get(other_web)
    api_a = client.get(API, headers=auth(idp, holder)).json()
    api_b = client.get(other_api, headers=auth(idp, holder)).json()

    assert "Beispiel Tuba" in page_a.text and "Muster Horn" not in page_a.text
    assert "Muster Horn" in page_b.text and "Beispiel Tuba" not in page_b.text
    assert [row["name"] for row in api_a] == ["Beispiel Tuba"]
    assert [row["name"] for row in api_b] == ["Muster Horn"]
    assert client.get(f"{MINE}/{horn.id}").status_code == 404
    assert client.get(f"{other_web}/{tuba.id}").status_code == 404


def test_app_admin_without_membership_sees_nothing_issued_to_members(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """An app admin outside the group gets an empty list, no tile and 404 on the detail page."""
    item = make_inventory_item(db_session, group, "Eigene Tuba", number="IN-0001")
    issue(db_session, group, item, holder)
    admin = make_user(db_session, "Anna Admin", is_admin=True)
    log_in(client, admin, settings)

    listing = client.get(MINE)
    start = client.get("/g/beispiel")
    detail = client.get(f"{MINE}/{item.id}")

    assert listing.status_code == 200
    assert "Eigene Tuba" not in listing.text
    assert start.status_code == 200
    assert "Meine Ausrüstung (" not in start.text
    assert detail.status_code == 404
