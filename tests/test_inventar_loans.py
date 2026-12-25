# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for issuing inventory items (#209): web forms, JSON routes, rights, sharing and figures.

The loans live in the core (``tutti.loans``), the module Inventar announces the kind
``inventar.item`` and the permission ``inventar.ausgeben`` (role "Inventarwart"). The tests cover
the web forms of the core with items, the checks of the kind (single items only, not retired,
grant level), issuing from a partner group that got the item at the level "issue" (the loan
belongs to the partner, the events to the primary group), the JSON routes below
``/api/v1/g/{slug}/inventory``, the filters and badges of the lists, the offline change number,
moving an item, the figures and the suggestions of recipients. Groups are invented
(Beispielstadt, Musterhausen).
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_user,
)
from tests.helpers import HTMX, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.i18n import LANGUAGE_COOKIE
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    Loan,
    Membership,
    ObjectEvent,
    RecipientKind,
    Role,
    RolePermission,
    ShareLevel,
    UsageDaily,
    User,
)
from tutti.modules.inventar.loans import check_item
from tutti.modules.inventar.service import InventoryConflict, create_category
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import move_item, revoke_grant, set_grant
from tutti.modules.inventar.stats import overview_figures, stat_snapshot

KIND = "inventar.item"
READ = "inventar.lesen"
WEB = "/g/stadt"
API = "/api/v1/g/stadt/inventory"
YOUTH_API = "/api/v1/g/jugend/inventory"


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
    """The primary group of the items, with the module Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group ``stadt``.
    """
    created = make_group(db_session, "stadt", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def youth(db_session: Session, group: Group) -> Group:
    """A second group of the same account with the inventory switched on, the partner group.

    :param db_session: Database session of the test.
    :param group: The primary group, which fixes the account.
    :return: The group ``jugend``.
    """
    created = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def brass(db_session: Session, group: Group) -> Group:
    """A third group of the same account with the inventory switched on, the target of a move.

    :param db_session: Database session of the test.
    :param group: The primary group, which fixes the account.
    :return: The group ``blaeser``.
    """
    created = make_group(db_session, "blaeser", "Brassband Beispielstadt", account=group.account)
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every right of the group, including ``inventar.ausgeben``.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    user = make_user(db_session, "Iris")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def youth_keeper(db_session: Session, youth: Group) -> User:
    """A member of the partner group with every right of that group.

    :param db_session: Database session of the test.
    :param youth: The partner group.
    :return: The user.
    """
    user = make_user(db_session, "Jonas")
    add_member(db_session, youth, user, Role.EDITOR)
    return user


@pytest.fixture
def reader(db_session: Session, group: Group) -> User:
    """A member who may only read the inventory, without ``inventar.ausgeben``.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name="Nur lesen")
    role.permissions = [RolePermission(permission=READ)]
    db_session.add(role)
    user = make_user(db_session, "Lena")
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles = [role]
    db_session.commit()
    return user


@pytest.fixture
def item(db_session: Session, group: Group) -> InventoryItem:
    """A single instrument of the primary group.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Tenorhorn")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def label(item: InventoryItem) -> str:
    """Names an item the way lists of loans do.

    :param item: The item.
    :return: Number and name.
    """
    return f"{item.number} {item.name}"


def put_loan(
    db: Session,
    group: Group,
    item: InventoryItem,
    name: str = "Frieda Muster",
    *,
    issued_on: date | None = None,
    due_on: date | None = None,
    returned_on: date | None = None,
    kind: str = KIND,
    membership: Membership | None = None,
) -> Loan:
    """Creates a loan directly in the database, bypassing the routes.

    :param db: Database session, committed at the end.
    :param group: Group that issued the item.
    :param item: The item (or any object of ``kind``).
    :param name: Recipient as written.
    :param issued_on: Day of issue, ten days ago by default.
    :param due_on: Planned return.
    :param returned_on: Day of return, ``None`` keeps the loan open.
    :param kind: Kind of the loan.
    :param membership: Makes the recipient a member of ``group``.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=kind,
        object_id=item.id,
        recipient_kind=RecipientKind.MEMBER if membership else RecipientKind.TEXT,
        recipient_membership_id=membership.id if membership else None,
        recipient_name=name,
        issued_on=issued_on or today() - timedelta(days=10),
        due_on=due_on,
        returned_on=returned_on,
    )
    db.add(loan)
    db.commit()
    return loan


def events_of(db: Session, item: InventoryItem, event: str) -> list[ObjectEvent]:
    """Reads the history events of one kind for an item, whatever group they belong to.

    :param db: Database session.
    :param item: The item.
    :param event: Name of the event (``loaned``, ``returned``).
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == item.id, ObjectEvent.event == event)
            .order_by(ObjectEvent.seq)
        )
    )


def issue_form(item: InventoryItem, **values: str) -> dict[str, str]:
    """Builds the data of the form to issue an item.

    :param item: The item.
    :param values: Values that replace the defaults.
    :return: Form data.
    """
    return {"kind": KIND, "object_id": str(item.id), "recipient": "Frieda Muster"} | values


def flat(response_text: str) -> str:
    """Collapses the white space of a page, so a badge split over lines can be searched.

    :param response_text: HTML of the page.
    :return: The text with single spaces.
    """
    return " ".join(response_text.split())


# --- web: issue, extend, take back ---------------------------------------------------------


def test_form_is_titled_gegenstand_ausgeben(
    client: TestClient, settings: Settings, keeper: User, item: InventoryItem
) -> None:
    """The core form for an item reads "Gegenstand ausgeben" and names the item."""
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": item.id})

    assert response.status_code == 200
    assert "Gegenstand ausgeben" in response.text
    assert "Tenorhorn" in response.text
    assert "z. B. mit Koffer und Mundstück" in response.text
    assert "Tenorhorn 2 fehlt" not in response.text


@pytest.mark.parametrize(
    ("language", "heading"), [("de", "Gegenstand ausgeben"), ("en", "Issue item")]
)
def test_form_heading_follows_the_language(
    client: TestClient,
    settings: Settings,
    keeper: User,
    item: InventoryItem,
    language: str,
    heading: str,
) -> None:
    """The heading is one phrase per language, "Issue item" and never "issue Item" (#580)."""
    log_in(client, keeper, settings)
    client.cookies.set(LANGUAGE_COOKIE, language)

    response = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": item.id})

    assert response.status_code == 200
    assert f"<h1>{heading}</h1>" in flat(response.text).replace("<h1> ", "<h1>").replace(
        " </h1>", "</h1>"
    )


def test_issuing_stores_the_loan_and_flashes_ausgegeben_an(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """POST stores an open loan of the group, redirects to the item and flashes the message."""
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans", data=issue_form(item), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"/inventory/instruments/{item.id}")
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    assert (loan.group_id, loan.kind, loan.recipient_name) == (group.id, KIND, "Frieda Muster")
    assert loan.returned_on is None
    page = client.get(response.headers["location"])
    assert "Ausgegeben an Frieda Muster." in page.text


def test_extending_and_returning_through_the_core_routes(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Extend sets the new date, return closes the loan today and logs "returned"."""
    loan = put_loan(db_session, group, item)
    log_in(client, keeper, settings)
    new_due = today() + timedelta(days=14)

    extended = client.post(
        f"{WEB}/loans/{loan.id}/extend",
        data={"due_on": new_due.isoformat()},
        follow_redirects=False,
    )
    returned = client.post(f"{WEB}/loans/{loan.id}/return", data={}, follow_redirects=False)

    assert extended.status_code == 303
    assert returned.status_code == 303
    db_session.refresh(loan)
    assert loan.due_on == new_due
    assert loan.returned_on == today()
    assert len(events_of(db_session, item, "returned")) == 1


def test_item_can_be_issued_again_after_the_return(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """After the return the item is free: a second issue succeeds with a new open loan."""
    put_loan(db_session, group, item, returned_on=today())
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans", data=issue_form(item), follow_redirects=False)

    assert response.status_code == 303
    open_loans = db_session.scalar(
        select(func.count())
        .select_from(Loan)
        .where(Loan.object_id == item.id, Loan.returned_on.is_(None))
    )
    assert open_loans == 1


# --- checks of the kind --------------------------------------------------------------------


def test_web_refuses_more_units_than_are_free_with_422(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """21 of 20 chairs do not go out: the form answers 422 with the free units (#483)."""
    chairs = make_inventory_item(db_session, group, "Stühle", area="event", quantity=20)
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans", data=issue_form(chairs, quantity="21"))

    assert response.status_code == 422
    assert "nur noch 20" in response.text
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


def test_web_refuses_a_retired_item_with_422(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    item: InventoryItem,
) -> None:
    """A retired item is not issued: 422 with "ausgesondert", no loan."""
    item.retired_on = today()
    db_session.commit()
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans", data=issue_form(item))

    assert response.status_code == 422
    assert "ausgesondert" in response.text
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


def test_api_refuses_quantity_and_retired_item_with_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """The API answers 422 for more units than are free and for a retired item."""
    chairs = make_inventory_item(db_session, group, "Stühle", area="event", quantity=20)
    item.retired_on = today()
    db_session.commit()
    headers = auth(idp, keeper)

    by_quantity = client.post(
        f"{API}/items/{chairs.id}/loans",
        json={"recipient": "Frieda Muster", "quantity": 21},
        headers=headers,
    )
    retired = client.post(
        f"{API}/items/{item.id}/loans", json={"recipient": "Frieda Muster"}, headers=headers
    )

    assert by_quantity.status_code == 422
    assert "nur noch 20" in by_quantity.json()["detail"]["message"]
    assert retired.status_code == 409


def test_grant_level_read_refuses_issuing_with_422_on_the_web(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    item: InventoryItem,
) -> None:
    """A partner group with the level READ may see the item but not issue it."""
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()
    log_in(client, youth_keeper, settings)

    response = client.post("/g/jugend/loans", data=issue_form(item))

    assert response.status_code == 422
    assert "Die Freigabe erlaubt deiner Gruppe nicht" in response.text
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


@pytest.mark.parametrize(
    ("level", "allowed"),
    [(ShareLevel.READ, False), (ShareLevel.ISSUE, True), (ShareLevel.WRITE, True)],
)
def test_check_item_allows_issuing_only_from_the_level_issue_up(
    db_session: Session,
    group: Group,
    youth: Group,
    item: InventoryItem,
    level: ShareLevel,
    allowed: bool,
) -> None:
    """``check_item`` refuses a grant at READ and accepts ISSUE and WRITE."""
    set_grant(db_session, group, youth.id, level)
    db_session.commit()

    assert (check_item(db_session, youth.id, item.id) is None) is allowed
    assert check_item(db_session, group.id, item.id) is None


# --- issuing from a partner group ----------------------------------------------------------


def test_partner_issue_belongs_to_the_partner_and_is_logged_in_the_primary_group(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    item: InventoryItem,
) -> None:
    """The loan has the partner's group id, loaned and returned stand in the primary history."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    log_in(client, youth_keeper, settings)

    issued = client.post("/g/jugend/loans", data=issue_form(item), follow_redirects=False)
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    returned = client.post(f"/g/jugend/loans/{loan.id}/return", data={}, follow_redirects=False)

    assert issued.status_code == 303
    assert returned.status_code == 303
    assert loan.group_id == youth.id
    [loaned] = events_of(db_session, item, "loaned")
    [back] = events_of(db_session, item, "returned")
    assert loaned.group_id == group.id
    assert back.group_id == group.id
    for written in (loaned, back):
        assert written.data["lending_group"] == "Jugendkapelle Beispielstadt"
        assert not {"recipient_name", "recipient_kind", "recipient_contact"} & set(written.data)
        assert written.note is None


def test_own_loan_event_in_the_primary_group_keeps_the_recipient(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    item: InventoryItem,
) -> None:
    """An issue by the primary group itself logs the recipient and no lending group."""
    log_in(client, keeper, settings)

    client.post(f"{WEB}/loans", data=issue_form(item, note="mit Koffer"))

    [loaned] = events_of(db_session, item, "loaned")
    assert loaned.data["recipient_name"] == "Frieda Muster"
    assert "lending_group" not in loaned.data


def test_reader_of_the_primary_group_sees_only_that_another_group_issued_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    reader: User,
    item: InventoryItem,
) -> None:
    """Without ``inventar.ausgeben`` the page says "Von einer anderen Gruppe ausgegeben."."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    put_loan(db_session, youth, item, "Karla Beispiel")
    log_in(client, reader, settings)

    page = flat(client.get(f"{WEB}/inventory/instruments/{item.id}").text)

    assert "Von einer anderen Gruppe ausgegeben." in page
    assert "Jugendkapelle Beispielstadt" not in page
    assert "Karla Beispiel" not in page


def test_primary_list_hides_the_recipient_of_a_partner_loan(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Even the keeper sees only the badge in the list for an item the partner issued."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    put_loan(db_session, youth, item, "Karla Beispiel")
    log_in(client, keeper, settings)

    page = flat(client.get(f"{WEB}/inventory/instruments").text)

    assert 'aria-hidden="true"></i> ausgegeben' in page
    assert "Karla Beispiel" not in page


def test_primary_group_sees_issued_but_no_name_and_no_button_for_partner_loan(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """The primary group reads "ausgegeben" and who issued it, but neither name nor take-back."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    loan = put_loan(db_session, youth, item, "Karla Beispiel")
    log_in(client, keeper, settings)

    response = client.get(f"{WEB}/inventory/instruments/{item.id}")

    page = flat(response.text)
    assert response.status_code == 200
    assert "ausgegeben" in page
    assert "Ausgegeben durch Jugendkapelle Beispielstadt" in page
    assert "Karla Beispiel" not in page
    assert f"/loans/{loan.id}/return" not in page
    assert "/loans/new" not in page


def test_partner_group_sees_the_name_and_the_buttons_of_its_loan(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    youth_keeper: User,
    item: InventoryItem,
) -> None:
    """The issuing group sees the recipient and can take the item back or extend the loan."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    loan = put_loan(db_session, youth, item, "Karla Beispiel")
    log_in(client, youth_keeper, settings)

    response = client.get(f"/g/jugend/inventory/instruments/{item.id}")

    assert response.status_code == 200
    assert "Karla Beispiel" in response.text
    assert f"/loans/{loan.id}/return" in response.text
    assert f"/loans/{loan.id}/extend" in response.text
    assert "Ausgegeben durch" not in response.text


def test_primary_group_cannot_take_back_a_partner_loan(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """A loan of the partner group is unknown to the primary group: 404, loan stays open."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    loan = put_loan(db_session, youth, item)
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans/{loan.id}/return", data={})

    assert response.status_code == 404
    db_session.refresh(loan)
    assert loan.returned_on is None


def test_primary_group_cannot_issue_an_item_that_the_partner_has_out(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """One open loan per item across groups: the second issue of the owner answers 422."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    put_loan(db_session, youth, item)
    log_in(client, keeper, settings)

    response = client.post(f"{WEB}/loans", data=issue_form(item, recipient="Anna Beispiel"))

    assert response.status_code in (409, 422)
    assert (
        db_session.scalar(select(func.count()).select_from(Loan).where(Loan.group_id == group.id))
        == 0
    )


# --- rights --------------------------------------------------------------------------------


def test_member_without_permission_sees_no_button_and_gets_403_on_the_form(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    reader: User,
    item: InventoryItem,
) -> None:
    """Without ``inventar.ausgeben`` the page has no issue link, form and POST answer 403."""
    log_in(client, reader, settings)

    page = client.get(f"{WEB}/inventory/instruments/{item.id}")
    form = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": item.id})
    posted = client.post(f"{WEB}/loans", data=issue_form(item))

    assert page.status_code == 200
    assert "/loans/new" not in page.text
    assert form.status_code == 403
    assert posted.status_code == 403
    assert db_session.scalar(select(func.count()).select_from(Loan)) == 0


def test_api_member_without_permission_gets_403(
    client: TestClient, idp: FakeIdp, reader: User, item: InventoryItem
) -> None:
    """The API refuses issuing and listing without ``inventar.ausgeben`` with 403."""
    headers = auth(idp, reader)

    issued = client.post(
        f"{API}/items/{item.id}/loans", json={"recipient": "Frieda Muster"}, headers=headers
    )
    listing = client.get(f"{API}/loans", headers=headers)

    assert issued.status_code == 403
    assert listing.status_code == 403


def test_non_member_gets_404_on_web_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    item: InventoryItem,
) -> None:
    """A user outside the group does not learn that the group or the item exists."""
    outsider = make_user(db_session, "Berta")
    headers = auth(idp, outsider)

    api = client.post(
        f"{API}/items/{item.id}/loans", json={"recipient": "Frieda Muster"}, headers=headers
    )
    log_in(client, outsider, settings)
    web = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": item.id})

    assert api.status_code == 404
    assert web.status_code == 404


# --- API -----------------------------------------------------------------------------------


def test_api_issues_an_item_and_answers_409_the_second_time(
    client: TestClient,
    idp: FakeIdp,
    keeper: User,
    item: InventoryItem,
) -> None:
    """POST answers 201 with the loan and the label "<Nummer> <Name>", the second POST 409."""
    headers = auth(idp, keeper)

    first = client.post(
        f"{API}/items/{item.id}/loans", json={"recipient": "Frieda Muster"}, headers=headers
    )
    second = client.post(
        f"{API}/items/{item.id}/loans", json={"recipient": "Anna Beispiel"}, headers=headers
    )

    assert first.status_code == 201
    assert first.json()["object_label"] == label(item)
    assert first.json()["kind"] == KIND
    assert first.json()["recipient_name"] == "Frieda Muster"
    assert first.json()["returned_on"] is None
    assert second.status_code == 409


def test_api_lists_only_item_loans_of_the_group_and_filters_them(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """The list has this group's issues only, filtered by recipient, overdue and returned."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    second = make_inventory_item(db_session, group, "Posaune")
    third = make_inventory_item(db_session, group, "Trompete")
    fourth = make_inventory_item(db_session, group, "Flügelhorn")
    put_loan(db_session, group, item, "Frieda Muster", due_on=today() - timedelta(days=3))
    put_loan(db_session, group, second, "Gerd Beispiel", due_on=today() + timedelta(days=3))
    put_loan(db_session, group, third, "Hanna Muster", returned_on=today())
    put_loan(db_session, youth, fourth, "Karla Beispiel")
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    put_loan(db_session, group, score_set, "Notenleser", kind="noten.score_set")
    headers = auth(idp, keeper)

    def names(**params: object) -> set[str]:
        response = client.get(f"{API}/loans", params=params, headers=headers)
        assert response.status_code == 200
        return {row["recipient_name"] for row in response.json()["items"]}

    assert names() == {"Frieda Muster", "Gerd Beispiel"}
    assert names(recipient="Gerd") == {"Gerd Beispiel"}
    assert names(overdue="true") == {"Frieda Muster"}
    assert names(returned="true") == {"Hanna Muster"}
    assert client.get(f"{API}/loans", headers=headers).json()["total"] == 2


def test_api_returns_extends_and_refuses_a_second_return(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Extend and return answer 200 with the loan, a repeated return answers 409."""
    loan = put_loan(db_session, group, item)
    headers = auth(idp, keeper)
    new_due = (today() + timedelta(days=14)).isoformat()

    extended = client.post(
        f"{API}/loans/{loan.id}/extend", json={"due_on": new_due}, headers=headers
    )
    returned = client.post(f"{API}/loans/{loan.id}/return", json={}, headers=headers)
    again = client.post(f"{API}/loans/{loan.id}/return", json={}, headers=headers)

    assert extended.status_code == 200
    assert extended.json()["due_on"] == new_due
    assert returned.status_code == 200
    assert returned.json()["returned_on"] == today().isoformat()
    assert returned.json()["object_label"] == label(item)
    assert again.status_code == 409


def test_api_item_routes_answer_404_for_other_kinds_and_foreign_groups(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """A score set loan or a loan of another group is unknown under the inventory routes."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    notes_loan = put_loan(db_session, group, score_set, kind="noten.score_set")
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    partner_loan = put_loan(db_session, youth, item)
    headers = auth(idp, keeper)

    for loan in (notes_loan, partner_loan):
        for action in ("return", "extend"):
            response = client.post(f"{API}/loans/{loan.id}/{action}", json={}, headers=headers)
            assert response.status_code == 404, (loan.kind, action)
    db_session.refresh(notes_loan)
    db_session.refresh(partner_loan)
    assert notes_loan.returned_on is None
    assert partner_loan.returned_on is None


# --- ItemOut -------------------------------------------------------------------------------


def test_item_out_shows_issued_until_and_the_loan_to_the_issuing_keeper(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Detail and list carry ``issued``, ``issued_until`` and the loan for who may issue."""
    due = today() + timedelta(days=5)
    put_loan(db_session, group, item, "Frieda Muster", due_on=due)
    free = make_inventory_item(db_session, group, "Posaune")
    headers = auth(idp, keeper)

    detail = client.get(f"{API}/items/{item.id}", headers=headers).json()
    free_detail = client.get(f"{API}/items/{free.id}", headers=headers).json()
    rows = client.get(f"{API}/items", headers=headers).json()["items"]

    assert detail["issued"] is True
    assert detail["issued_until"] == due.isoformat()
    assert detail["loan"]["recipient_name"] == "Frieda Muster"
    assert (free_detail["issued"], free_detail["issued_until"], free_detail["loan"]) == (
        False,
        None,
        None,
    )
    by_name = {row["name"]: row for row in rows}
    assert by_name["Tenorhorn"]["issued"] is True
    assert by_name["Tenorhorn"]["loan"]["recipient_name"] == "Frieda Muster"
    assert by_name["Posaune"]["issued"] is False


def test_item_out_hides_the_loan_from_a_reader(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    reader: User,
    item: InventoryItem,
) -> None:
    """Without ``inventar.ausgeben`` the item shows ``issued`` but not who has it."""
    put_loan(db_session, group, item, "Frieda Muster")

    body = client.get(f"{API}/items/{item.id}", headers=auth(idp, reader)).json()

    assert body["issued"] is True
    assert body["loan"] is None
    assert "Frieda Muster" not in str(body)


def test_item_out_of_a_partner_loan_is_issued_without_loan_for_the_primary_group(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    youth_keeper: User,
    item: InventoryItem,
) -> None:
    """The primary group sees ``issued=true`` and ``loan=null``, the partner sees its loan."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    put_loan(db_session, youth, item, "Karla Beispiel")

    primary = client.get(f"{API}/items/{item.id}", headers=auth(idp, keeper)).json()
    partner = client.get(f"{YOUTH_API}/items/{item.id}", headers=auth(idp, youth_keeper)).json()

    assert primary["issued"] is True
    assert primary["loan"] is None
    assert partner["issued"] is True
    assert partner["loan"]["recipient_name"] == "Karla Beispiel"


# --- lists ---------------------------------------------------------------------------------


def test_web_list_filters_issued_and_available_and_shows_the_badge(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """``status=issued`` shows only issued items, ``available`` the others, the badge names them."""
    make_inventory_item(db_session, group, "Posaune")
    put_loan(db_session, group, item, "Frieda Muster")
    log_in(client, keeper, settings)

    issued = client.get(f"{WEB}/inventory/instruments", params={"status": "issued"})
    available = client.get(f"{WEB}/inventory/instruments", params={"status": "available"})
    everything = client.get(f"{WEB}/inventory/instruments")

    assert "Tenorhorn" in issued.text
    assert "Posaune" not in issued.text
    assert "Posaune" in available.text
    assert "Tenorhorn" not in available.text
    assert "ausgegeben · Frieda Muster" in flat(everything.text)


def test_web_list_badge_hides_the_name_from_a_reader(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    reader: User,
    item: InventoryItem,
) -> None:
    """A reader sees the badge "ausgegeben" in the list, not the recipient."""
    put_loan(db_session, group, item, "Frieda Muster")
    log_in(client, reader, settings)

    response = client.get(f"{WEB}/inventory/instruments")

    page = flat(response.text)
    assert 'aria-hidden="true"></i> ausgegeben' in page
    assert "Frieda Muster" not in page


def test_api_list_filters_issued_and_available(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """The API list takes ``status=issued`` and ``status=available`` like the web list."""
    make_inventory_item(db_session, group, "Posaune")
    put_loan(db_session, group, item)
    headers = auth(idp, keeper)

    issued = client.get(f"{API}/items", params={"status": "issued"}, headers=headers).json()
    available = client.get(f"{API}/items", params={"status": "available"}, headers=headers).json()

    assert [row["name"] for row in issued["items"]] == ["Tenorhorn"]
    assert [row["name"] for row in available["items"]] == ["Posaune"]


def test_returned_item_counts_as_available_again(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """A returned loan no longer makes the item "issued" in the filter."""
    put_loan(db_session, group, item, returned_on=today())
    headers = auth(idp, keeper)

    issued = client.get(f"{API}/items", params={"status": "issued"}, headers=headers).json()
    available = client.get(f"{API}/items", params={"status": "available"}, headers=headers).json()

    assert issued["total"] == 0
    assert available["total"] == 1


# --- offline sync, moving ------------------------------------------------------------------


def test_issuing_and_returning_give_the_item_the_next_change_number(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Both the issue and the return raise ``change_seq`` of the item for the offline sync."""
    start = item.change_seq
    log_in(client, keeper, settings)

    client.post(f"{WEB}/loans", data=issue_form(item))
    db_session.refresh(item)
    after_issue = item.change_seq
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    client.post(f"{WEB}/loans/{loan.id}/return", data={})
    db_session.refresh(item)

    assert after_issue > start
    assert item.change_seq > after_issue


def test_moving_takes_only_loans_of_the_old_primary_group(
    db_session: Session,
    group: Group,
    youth: Group,
    brass: Group,
    item: InventoryItem,
) -> None:
    """``move_item`` re-homes the old group's loans, a partner group's loan keeps its group."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    own_returned = put_loan(db_session, group, item, "Frieda Muster", returned_on=today())
    partner_open = put_loan(db_session, youth, item, "Karla Beispiel")
    # The new group shares with the partner too, else the partner would lose sight of it (#1074)
    set_grant(db_session, brass, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    move_item(db_session, group, item, brass)
    db_session.commit()

    db_session.refresh(own_returned)
    db_session.refresh(partner_open)
    assert own_returned.group_id == brass.id
    assert partner_open.group_id == youth.id


def test_moving_an_item_with_an_open_own_loan_moves_the_loan(
    db_session: Session, group: Group, brass: Group, item: InventoryItem
) -> None:
    """The open loan of the old primary group goes along, so the new group sees who has it."""
    loan = put_loan(db_session, group, item)

    move_item(db_session, group, item, brass)
    db_session.commit()

    db_session.refresh(loan)
    assert loan.group_id == brass.id


def member_of(db: Session, group: Group, name: str = "Mara Beispiel") -> Membership:
    """Adds a plain member to a group, the recipient of a loan to a member.

    :param db: Database session.
    :param group: Group to join.
    :param name: Display name of the new user.
    :return: The membership.
    """
    return add_member(db, group, make_user(db, name), Role.MEMBER)


def test_moving_an_item_issued_to_a_member_is_refused(
    db_session: Session, group: Group, brass: Group, item: InventoryItem
) -> None:
    """An open loan to a member blocks the move: the item stays, the loan is unchanged."""
    loan = put_loan(db_session, group, item, membership=member_of(db_session, group))

    with pytest.raises(InventoryConflict) as error:
        move_item(db_session, group, item, brass)

    assert str(error.value).startswith(item.number)
    assert "an ein Mitglied ausgegeben" in str(error.value)
    db_session.refresh(item)
    db_session.refresh(loan)
    assert item.group_id == group.id
    assert loan.group_id == group.id
    assert loan.returned_on is None


def test_moving_a_main_item_is_refused_while_a_part_is_issued_to_a_member(
    db_session: Session, group: Group, brass: Group, item: InventoryItem
) -> None:
    """A part of the set issued to a member blocks moving the main item, naming the part."""
    part = make_inventory_item(db_session, group, "Mundstück", number="IN-P1")
    add_part(db_session, item, part)
    db_session.commit()
    put_loan(db_session, group, part, membership=member_of(db_session, group))

    with pytest.raises(InventoryConflict) as error:
        move_item(db_session, group, item, brass)

    assert str(error.value).startswith("IN-P1")
    assert "an ein Mitglied ausgegeben" in str(error.value)
    db_session.refresh(item)
    db_session.refresh(part)
    assert (item.group_id, part.group_id) == (group.id, group.id)


def test_item_can_be_moved_after_the_member_loan_was_returned(
    db_session: Session, group: Group, brass: Group, item: InventoryItem
) -> None:
    """Once the loan to a member is returned, the move goes through."""
    loan = put_loan(db_session, group, item, membership=member_of(db_session, group))
    loan.returned_on = today()
    db_session.commit()

    move_item(db_session, group, item, brass)
    db_session.commit()

    db_session.refresh(item)
    assert item.group_id == brass.id


def test_open_member_loan_of_a_partner_group_does_not_block_the_move(
    db_session: Session, group: Group, youth: Group, brass: Group, item: InventoryItem
) -> None:
    """Only loans of the moving group count; a partner that still sees the item keeps its loan."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    set_grant(db_session, brass, youth.id, ShareLevel.ISSUE)
    loan = put_loan(db_session, youth, item, membership=member_of(db_session, youth))

    move_item(db_session, group, item, brass)
    db_session.commit()

    db_session.refresh(item)
    db_session.refresh(loan)
    assert item.group_id == brass.id
    assert loan.group_id == youth.id


# --- figures, counters, suggestions --------------------------------------------------------


def test_overview_figures_and_snapshot_count_open_and_overdue_loans(
    db_session: Session, group: Group, item: InventoryItem
) -> None:
    """Start page figures and nightly snapshot carry ``loans_open`` and ``loans_overdue``."""
    other = make_inventory_item(db_session, group, "Posaune")
    put_loan(db_session, group, item, due_on=today() - timedelta(days=2))
    put_loan(db_session, group, other, due_on=today() + timedelta(days=2))

    figures = {figure.key: figure for figure in overview_figures(db_session, group)}
    snapshot = stat_snapshot(db_session, group)

    assert figures["inventar.loans_open"].value == 2
    assert figures["inventar.loans_overdue"].value == 1
    assert figures["inventar.loans_open"].permission == "inventar.ausgeben"
    assert figures["inventar.loans_overdue"].permission == "inventar.ausgeben"
    assert snapshot["inventar.loans_open"] == 2
    assert snapshot["inventar.loans_overdue"] == 1


def test_start_page_shows_loan_figures_only_with_the_permission_to_issue(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    reader: User,
    item: InventoryItem,
) -> None:
    """The keeper sees "überfällig" on the start page, a plain reader does not."""
    put_loan(db_session, group, item, due_on=today() - timedelta(days=2))

    log_in(client, keeper, settings)
    keeper_page = client.get(f"{WEB}/inventory")
    log_in(client, reader, settings)
    reader_page = client.get(f"{WEB}/inventory")

    assert keeper_page.status_code == 200
    assert "überfällig" in keeper_page.text
    assert reader_page.status_code == 200
    assert "überfällig" not in reader_page.text


def test_issue_and_return_are_counted_per_day(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Issuing bumps ``inventar.loans_out``, taking back ``inventar.loans_returned``."""
    log_in(client, keeper, settings)

    def metric(name: str) -> int:
        return (
            db_session.scalar(
                select(func.sum(UsageDaily.value)).where(
                    UsageDaily.group_id == group.id, UsageDaily.metric == name
                )
            )
            or 0
        )

    client.post(f"{WEB}/loans", data=issue_form(item))
    assert (metric("inventar.loans_out"), metric("inventar.loans_returned")) == (1, 0)
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    client.post(f"{WEB}/loans/{loan.id}/return", data={})

    assert (metric("inventar.loans_out"), metric("inventar.loans_returned")) == (1, 1)


def test_recipient_suggestions_name_members_only_with_the_permission_to_issue(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    reader: User,
    item: InventoryItem,
) -> None:
    """``inventar.loan_recipient`` offers members and earlier recipients, 403 for a reader."""
    put_loan(db_session, group, item, "Frieda Muster", returned_on=today())
    url = f"{WEB}/suggest/inventar.loan_recipient"

    log_in(client, keeper, settings)
    by_member = client.get(url, params={"q": "Iri"})
    by_recipient = client.get(url, params={"q": "Fri"})
    log_in(client, reader, settings)
    refused = client.get(url, params={"q": "Iri"})

    assert by_member.status_code == 200
    assert 'value="Iris"' in by_member.text
    assert 'value="Frieda Muster"' in by_recipient.text
    assert refused.status_code == 403


# --- the core stays as it was --------------------------------------------------------------


def test_score_set_form_still_says_notensatz_ausleihen(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keeper: User
) -> None:
    """The form of score sets keeps its words and its placeholder next to the new kind."""
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    log_in(client, keeper, settings)

    response = client.get(
        f"{WEB}/loans/new", params={"kind": "noten.score_set", "object_id": score_set.id}
    )

    assert response.status_code == 200
    assert "Notensatz ausleihen" in response.text
    assert "z. B. Tenorhorn 2 fehlt" in response.text


# --- revoking grants, labels, messages, history (review follow-ups) -----------------------


def test_revoking_a_grant_is_refused_while_the_partner_has_an_item_out(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """Web flashes the reason, API answers 409, the grant stays; after the return it goes."""
    share = set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    loan = put_loan(db_session, youth, item)
    db_session.commit()
    log_in(client, keeper, settings)

    web = client.post(f"{WEB}/inventory/shares/{share.id}/delete", follow_redirects=True)
    api = client.delete(f"{API}/shares/{share.id}", headers=auth(idp, keeper))

    assert "Die Gruppe hat aus dieser Freigabe noch einen Gegenstand ausgegeben" in web.text
    assert api.status_code == 409
    assert db_session.get(type(share), share.id) is not None
    with pytest.raises(InventoryConflict):
        revoke_grant(db_session, share)

    loan.returned_on = today()
    db_session.commit()
    done = client.delete(f"{API}/shares/{share.id}", headers=auth(idp, keeper))

    assert done.status_code == 204
    assert db_session.get(type(share), share.id) is None


def test_revoking_a_category_grant_ignores_items_of_other_categories(
    db_session: Session, group: Group, youth: Group, item: InventoryItem
) -> None:
    """A loan of an item outside the category does not block revoking the category grant."""
    category = create_category(db_session, group, "instrument", "Blechblas")
    share = set_grant(db_session, group, youth.id, ShareLevel.ISSUE, category.id)
    put_loan(db_session, youth, item)

    revoke_grant(db_session, share)
    db_session.commit()

    assert db_session.get(type(share), share.id) is None


def test_revoking_a_category_grant_is_refused_for_an_issued_item_of_the_category(
    db_session: Session, group: Group, youth: Group, item: InventoryItem
) -> None:
    """A loan of an item inside the category blocks revoking that category grant."""
    category = create_category(db_session, group, "instrument", "Blechblas")
    item.category_id = category.id
    share = set_grant(db_session, group, youth.id, ShareLevel.ISSUE, category.id)
    put_loan(db_session, youth, item)
    db_session.commit()

    with pytest.raises(InventoryConflict):
        revoke_grant(db_session, share)


def test_inventory_keeper_without_noten_right_gets_404_for_a_score_set_loan(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A score set loan of the own group is unknown below the inventory routes: 404, not 403."""
    warden = make_user(db_session, "Wanda")
    add_member(db_session, group, warden, Role.MEMBER, extra_roles=("inventar",))
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    loan = put_loan(db_session, group, score_set, kind="noten.score_set")

    response = client.post(f"{API}/loans/{loan.id}/return", json={}, headers=auth(idp, warden))

    assert response.status_code == 404
    db_session.refresh(loan)
    assert loan.returned_on is None


def test_stat_figures_use_the_words_of_the_inventory_and_noten_keep_theirs() -> None:
    """Inventory says "ausgegeben" and "Ausgaben", Noten stay "ausgeliehen" and "Ausleihen"."""
    from tutti.modules.inventar.stats import STAT_FIGURES
    from tutti.modules.noten.stats import STAT_FIGURES as NOTEN_FIGURES

    inventar = {figure.key: figure.label for figure in STAT_FIGURES}
    noten = {figure.key: figure.label for figure in NOTEN_FIGURES}

    assert inventar["inventar.loans_open"] == "Gegenstände ausgegeben"
    assert inventar["inventar.loans_out"] == "Ausgaben"
    assert noten["noten.loans_open"] == "Notensätze ausgeliehen"
    assert noten["noten.loans_out"] == "Ausleihen"


def test_second_issue_says_schon_ausgegeben_and_score_sets_say_ausgeliehen(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    keeper: User,
    item: InventoryItem,
) -> None:
    """The refusal uses the participle of the kind of the object."""
    put_loan(db_session, group, item)
    score_set = make_score_set(db_session, group, "Böhmischer Traum")
    put_loan(db_session, group, score_set, kind="noten.score_set")
    log_in(client, keeper, settings)

    items = client.post(f"{WEB}/loans", data=issue_form(item, recipient="Anna Beispiel"))
    sets = client.post(
        f"{WEB}/loans",
        data={"kind": "noten.score_set", "object_id": str(score_set.id), "recipient": "Anna"},
    )

    assert "Das ist schon ausgegeben." in items.text
    assert "Das ist schon ausgeliehen." in sets.text


def test_primary_history_names_the_partner_for_issue_extend_and_return(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    youth: Group,
    keeper: User,
    youth_keeper: User,
    item: InventoryItem,
) -> None:
    """The history page of the primary group shows "durch <Partner>" on all three events."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()
    log_in(client, youth_keeper, settings)
    client.post("/g/jugend/loans", data=issue_form(item, recipient="Karla Beispiel"))
    loan = db_session.scalars(select(Loan).where(Loan.object_id == item.id)).one()
    due = (today() + timedelta(days=7)).isoformat()
    client.post(f"/g/jugend/loans/{loan.id}/extend", data={"due_on": due})
    client.post(f"/g/jugend/loans/{loan.id}/return", data={})
    log_in(client, keeper, settings)

    page = flat(client.get(f"{WEB}/inventory/instruments/{item.id}/history", headers=HTMX).text)

    assert page.count("durch Jugendkapelle Beispielstadt") == 3
    assert "Karla Beispiel" not in page
