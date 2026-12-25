# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for items of the inventory reserved by a project (#453).

A reservation is a real reservation: in its period the item goes out to nobody else, on every way
that issues (the loan form, ``POST /loans``, the item API, "Mehrere ausgeben" as page and API, the
scan page and the scan API). The refusal names project and period. Only holders of
``organisation.schreiben`` or ``inventar.schreiben`` may override it on purpose (with the
confirmation) or cancel it from the item. Stocks reserve units. Cancelled projects block nothing,
another group's reservation of a shared item stays unnamed. Groups and people are invented
(Beispielstadt, Musterhausen).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_project, make_user
from tests.helpers import log_in
from tutti.access import GroupContext, load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.loans.many import IssueLine, issue_many
from tutti.loans.reservations import ReservedError, issue_notice, object_lines
from tutti.loans.service import extend_loan, issue_loan, loan_kind_for
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    Loan,
    Membership,
    ObjectEvent,
    PlanningProject,
    PlanningReservation,
    Role,
    RolePermission,
    User,
)
from tutti.models.inventory import ShareLevel
from tutti.modules.inventar.batch import issue_batch
from tutti.modules.inventar.service import InventoryConflict
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import move_item, set_grant
from tutti.modules.organisation.module_links import (
    ReservationValues,
    create_reservation,
    search_objects,
)
from tutti.modules.organisation.service import PlanningError

ITEM = "inventar.item"
WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"


# --- Fixtures and helpers ------------------------------------------------------------------------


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
    """Creates the group ``beispiel`` with inventory and organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """A member with every standard role, who may override and cancel reservations.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def issuer(db_session: Session, group: Group) -> User:
    """A member who may only read and issue the inventory, not change it or the projects.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, "Ina Ausgabe", ("inventar.lesen", "inventar.ausgeben"))


@pytest.fixture
def tent(db_session: Session, group: Group) -> InventoryItem:
    """A tent of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The item.
    """
    return make_inventory_item(db_session, group, "Festzelt", number="Z-01")


@pytest.fixture
def festival(db_session: Session, group: Group, keeper: User, tent: InventoryItem) -> Reserved:
    """The summer festival in ten days, which reserved the tent for three days.

    :param db_session: Database session of the test.
    :param group: The group.
    :param keeper: Who reserves.
    :param tent: The tent.
    :return: Project and reservation.
    """
    project = make_project(db_session, group, "Sommerfest", event_starts_on=start())
    reservation = reserve(db_session, group, keeper, project, tent)
    return Reserved(project, reservation)


def start() -> date:
    """Returns the first day of the reservation, 10 days ahead, computed at call time."""
    return today() + timedelta(days=10)


def end() -> date:
    """Returns the last day of the reservation, two days after ``start()``."""
    return start() + timedelta(days=2)


def period() -> str:
    """Returns the reservation period as shown in conflict messages."""
    return f"vom {start():%d.%m.%Y} bis {end():%d.%m.%Y}"


class Reserved:
    """A project and its reservation.

    :param project: The project.
    :param reservation: The reservation.
    """

    def __init__(self, project: PlanningProject, reservation: PlanningReservation) -> None:
        """Keeps both.

        :param project: The project.
        :param reservation: The reservation.
        """
        self.project = project
        self.reservation = reservation


def member_with(
    db: Session, group: Group, name: str, permissions: tuple[str, ...], *, only: bool = False
) -> User:
    """Adds a member whose only role holds the given permissions.

    :param db: Database session.
    :param group: The group.
    :param name: Display name.
    :param permissions: Keys of the permissions.
    :param only: Drop the role "Mitglied" too, so the member reads nothing else.
    :return: The user.
    """
    user = make_user(db, name)
    membership: Membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    membership.roles = [role] if only else [*membership.roles, role]
    db.commit()
    return user


def context(db: Session, group: Group, user: User) -> GroupContext:
    """Loads the group context of a user.

    :param db: Database session.
    :param group: The group.
    :param user: The user.
    :return: The context.
    """
    return load_group_context(group.slug, user, db)


def reserve(
    db: Session,
    group: Group,
    user: User,
    project: PlanningProject,
    item: InventoryItem,
    *,
    starts_on: date | None = None,
    ends_on: date | None = None,
    quantity: int = 1,
) -> PlanningReservation:
    """Reserves an item for a project through the service and commits.

    :param db: Database session.
    :param group: The group.
    :param user: Who reserves, with ``organisation.schreiben``.
    :param project: The project.
    :param item: The item.
    :param starts_on: First day, default ``start()``.
    :param ends_on: Last day, default ``end()``.
    :param quantity: Units.
    :return: The reservation.
    """
    row = create_reservation(
        db,
        context(db, group, user),
        project,
        ReservationValues(
            ITEM,
            item.id,
            start() if starts_on is None else starts_on,
            end() if ends_on is None else ends_on,
            quantity,
        ),
    )
    db.commit()
    return row


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def open_loans(db: Session) -> list[Loan]:
    """Lists every open loan.

    :param db: Database session.
    :return: The loans.
    """
    return list(db.scalars(select(Loan).where(Loan.returned_on.is_(None))))


# --- Service --------------------------------------------------------------------------------------


def test_a_reserved_item_does_not_go_out_in_the_period_and_the_refusal_names_it(
    db_session: Session, group: Group, issuer: User, tent: InventoryItem, festival: Reserved
) -> None:
    """Open end or a return inside the period: refused with project and period."""
    ctx = context(db_session, group, issuer)
    kind = loan_kind_for(ctx, ITEM)

    for due in (None, start() + timedelta(days=1)):
        with pytest.raises(ReservedError) as caught:
            issue_loan(db_session, ctx, kind, tent.id, recipient="Paul Gast", due_on=due)
        assert f"Projekt „Sommerfest“ {period()}" in str(caught.value)
        assert caught.value.may_override is False
    assert open_loans(db_session) == []


def test_a_loan_that_ends_before_the_period_goes_out(
    db_session: Session, group: Group, issuer: User, tent: InventoryItem, festival: Reserved
) -> None:
    """Back the day before the reservation starts: nothing in the way."""
    ctx = context(db_session, group, issuer)

    loan = issue_loan(
        db_session,
        ctx,
        loan_kind_for(ctx, ITEM),
        tent.id,
        recipient="Paul Gast",
        due_on=start() - timedelta(days=1),
    )

    assert loan.object_id == tent.id


def test_only_who_may_change_project_or_item_overrides_and_the_history_keeps_it(
    db_session: Session, group: Group, keeper: User, issuer: User, tent: InventoryItem, festival
) -> None:
    """The issuer may not override; the keeper may, and the loan event names the reservation."""
    ctx = context(db_session, group, issuer)
    with pytest.raises(ReservedError, match="Vormerkung übergehen darf nur"):
        issue_loan(
            db_session,
            ctx,
            loan_kind_for(ctx, ITEM),
            tent.id,
            recipient="Paul Gast",
            override_reservation=True,
        )

    keeper_ctx = context(db_session, group, keeper)
    loan = issue_loan(
        db_session,
        keeper_ctx,
        loan_kind_for(keeper_ctx, ITEM),
        tent.id,
        recipient="Paul Gast",
        override_reservation=True,
    )
    db_session.commit()

    assert loan.object_id == tent.id
    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == tent.id, ObjectEvent.event == "loaned")
    ).one()
    [overridden] = event.data["overridden_reservations"]
    assert overridden["title"] == "Sommerfest"


@pytest.mark.parametrize("permissions", [("organisation.schreiben",), ("inventar.schreiben",)])
def test_each_write_permission_alone_allows_the_override(
    db_session: Session, group: Group, tent: InventoryItem, festival: Reserved, permissions: tuple
) -> None:
    """``organisation.schreiben`` or ``inventar.schreiben`` next to issuing is enough."""
    user = member_with(
        db_session, group, "Olga Orga", ("inventar.lesen", "inventar.ausgeben", *permissions)
    )
    ctx = context(db_session, group, user)

    loan = issue_loan(
        db_session,
        ctx,
        loan_kind_for(ctx, ITEM),
        tent.id,
        recipient="Paul Gast",
        override_reservation=True,
    )

    assert loan.object_id == tent.id


def test_a_cancelled_project_blocks_nothing(
    db_session: Session, group: Group, issuer: User, tent: InventoryItem, festival: Reserved
) -> None:
    """Only open projects hold their items."""
    festival.project.status = "cancelled"
    festival.project.closed_on = today()
    db_session.commit()
    ctx = context(db_session, group, issuer)

    loan = issue_loan(db_session, ctx, loan_kind_for(ctx, ITEM), tent.id, recipient="Paul Gast")

    assert loan.object_id == tent.id


def test_the_reservation_blocks_nothing_while_the_organisation_is_off(
    db_session: Session, group: Group, issuer: User, tent: InventoryItem, festival: Reserved
) -> None:
    """The source module switched off: its reservations are ignored."""
    group.enabled_modules = [key for key in group.enabled_modules if key != "organisation"]
    db_session.commit()
    ctx = context(db_session, group, issuer)

    loan = issue_loan(db_session, ctx, loan_kind_for(ctx, ITEM), tent.id, recipient="Paul Gast")

    assert loan.object_id == tent.id


def test_a_stock_keeps_the_reserved_units(
    db_session: Session, group: Group, keeper: User, issuer: User
) -> None:
    """20 chairs, 15 reserved: 5 go out, the sixth is refused with the free units."""
    chairs = make_inventory_item(db_session, group, "Stuhl", area="clothing", quantity=20)
    project = make_project(db_session, group, "Sommerfest", event_starts_on=start())
    reserve(db_session, group, keeper, project, chairs, quantity=15)
    ctx = context(db_session, group, issuer)
    kind = loan_kind_for(ctx, ITEM)

    issue_loan(db_session, ctx, kind, chairs.id, recipient="Paul Gast", quantity=5)
    with pytest.raises(ReservedError, match="nur 0 Einheiten frei"):
        issue_loan(db_session, ctx, kind, chairs.id, recipient="Lea Gast", quantity=1)


def test_reservations_one_after_the_other_need_the_same_units(
    db_session: Session, group: Group, keeper: User, issuer: User
) -> None:
    """10 of 20 chairs in May and again in July: 10 stay free from May to July (#1077)."""
    chairs = make_inventory_item(db_session, group, "Stuhl", area="clothing", quantity=20)
    for name, day in (("Mai", start()), ("Juli", start() + timedelta(days=60))):
        project = make_project(db_session, group, name, event_starts_on=day)
        reserve(db_session, group, keeper, project, chairs, quantity=10, starts_on=day, ends_on=day)
    ctx = context(db_session, group, issuer)
    kind = loan_kind_for(ctx, ITEM)
    until = start() + timedelta(days=90)

    issue_loan(db_session, ctx, kind, chairs.id, recipient="Paul Gast", quantity=10, due_on=until)
    with pytest.raises(ReservedError, match="nur 0 Einheiten frei"):
        issue_loan(db_session, ctx, kind, chairs.id, recipient="Lea", quantity=1, due_on=until)


@pytest.mark.parametrize(("running", "left"), [(5, 2), (9, 1)])
def test_overlapping_reservations_add_up_on_the_busiest_day(
    db_session: Session, group: Group, keeper: User, issuer: User, running: int, left: int
) -> None:
    """10 chairs meet 8 on day 4, or ``running`` ones from before on the first day (#1077)."""
    chairs = make_inventory_item(db_session, group, "Stuhl", area="clothing", quantity=20)
    first = today()
    for name, begin, last, quantity in (
        ("Aufbau", 0, 4, 10),
        ("Fest", 4, 8, 8),
        ("Vorher", -5, 2, running),
    ):
        days = {"starts_on": first + timedelta(begin), "ends_on": first + timedelta(last)}
        project = make_project(db_session, group, name, event_starts_on=first)
        reserve(db_session, group, keeper, project, chairs, quantity=quantity, **days)
    ctx = context(db_session, group, issuer)
    kind = loan_kind_for(ctx, ITEM)
    until = first + timedelta(days=30)

    with pytest.raises(ReservedError, match=f"nur {left} Einheiten frei"):
        issue_loan(
            db_session,
            ctx,
            kind,
            chairs.id,
            recipient="Paul Gast",
            quantity=3,
            issued_on=first,
            due_on=until,
        )


def test_a_reserved_item_does_not_move_to_another_group(
    db_session: Session, group: Group, keeper: User, tent: InventoryItem, festival: Reserved
) -> None:
    """The new group could neither issue it nor cancel the reservation (#1077)."""
    target = make_group(db_session, "jugend", account=group.account)
    db_session.commit()
    case = make_inventory_item(db_session, group, "Kiste", number="K-01")
    add_part(db_session, case, tent)
    db_session.commit()
    with pytest.raises(InventoryConflict, match=f"{tent.number} .*Sommerfest") as refused:
        move_item(db_session, group, case, target)
    assert refused.value.api_code == "reserved"
    assert {case.group_id, tent.group_id} == {group.id}


def test_a_reservation_of_the_target_group_does_not_keep_the_item(
    db_session: Session, group: Group, tent: InventoryItem, festival: Reserved
) -> None:
    """An item moved away earlier goes back to the group that reserved it (#1077)."""
    other = make_group(db_session, "jugend", account=group.account)
    tent.group_id = other.id
    db_session.commit()

    move_item(db_session, other, tent, group)

    assert tent.group_id == group.id


def test_a_shared_item_of_another_group_cannot_be_reserved(
    db_session: Session, group: Group, keeper: User
) -> None:
    """Only own items: a partner's shared item is neither found nor accepted."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    drum = make_inventory_item(db_session, youth, "Jugendtrommel", number="J-01")
    set_grant(db_session, youth, group.id, ShareLevel.ISSUE)
    db_session.commit()
    ctx = context(db_session, group, keeper)
    kind = loan_kind_for(ctx, ITEM)
    project = make_project(db_session, group, "Sommerfest", event_starts_on=start())

    assert drum.id in kind.describe(db_session, group.id, [drum.id])
    assert drum.id not in search_objects(db_session, ctx, kind, "Jugendtrommel")
    with pytest.raises(PlanningError, match="nur eigene Gegenstände") as caught:
        create_reservation(
            db_session, ctx, project, ReservationValues(ITEM, drum.id, start(), end())
        )
    assert caught.value.field == "object_id"


def test_the_owners_reservation_stays_unnamed_for_a_partner_group(
    db_session: Session, group: Group, keeper: User, tent: InventoryItem, festival: Reserved
) -> None:
    """A partner issuing the shared tent sees "eine andere Gruppe" and may not override."""
    youth = make_group(db_session, "jugend", "Jugendkapelle Beispielstadt", account=group.account)
    youth.enabled_modules = [*youth.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    partner = make_user(db_session, "Jonas Jugend")
    add_member(db_session, youth, partner, Role.EDITOR)
    ctx = context(db_session, youth, partner)

    with pytest.raises(ReservedError) as caught:
        issue_loan(
            db_session,
            ctx,
            loan_kind_for(ctx, ITEM),
            tent.id,
            recipient="Paul Gast",
            override_reservation=True,
        )

    assert f"eine andere Gruppe {period()}" in str(caught.value)
    assert "Sommerfest" not in str(caught.value)
    assert caught.value.may_override is False


def test_issue_many_and_scan_batch_skip_the_reserved_item(
    db_session: Session, group: Group, issuer: User, tent: InventoryItem, festival: Reserved
) -> None:
    """ "Mehrere ausgeben" skips it with the reason; the scan list refuses with a problem."""
    ctx = context(db_session, group, issuer)
    kind = loan_kind_for(ctx, ITEM)
    chair = make_inventory_item(db_session, group, "Klappstuhl")

    result = issue_many(
        db_session, ctx, kind, [IssueLine(tent.id), IssueLine(chair.id)], recipient="Paul Gast"
    )

    assert [loan.object_id for loan in result.loans] == [chair.id]
    [skipped] = result.skipped
    assert skipped.object_id == tent.id
    assert "Sommerfest" in skipped.reason
    db_session.rollback()

    batch = issue_batch(db_session, ctx, kind, [tent.id], recipient="Paul Gast")
    [problem] = batch.problems
    assert problem.object_id == tent.id
    assert problem.reserved is False
    assert "Sommerfest" in problem.reason


def test_issuing_names_the_project_the_item_page_only_for_readers(
    db_session: Session, group: Group, keeper: User, tent: InventoryItem, festival
) -> None:
    """Issuing names project and period; the item page only for readers of the organisation."""
    stranger = member_with(
        db_session, group, "Otto Ohne", ("inventar.lesen", "inventar.ausgeben"), only=True
    )
    ctx = context(db_session, group, stranger)
    kind = loan_kind_for(ctx, ITEM)

    notice = issue_notice(db_session, ctx, kind, [tent.id], today())
    [line] = object_lines(db_session, ctx, kind, tent.id, today())

    assert notice.may_override is False
    assert notice.texts == [f"Projekt „Sommerfest“ {period()}"]
    assert line.text == f"Projekt {period()}"
    assert line.url is None
    assert line.may_cancel is False

    keeper_ctx = context(db_session, group, keeper)
    [full] = object_lines(db_session, keeper_ctx, kind, tent.id, today())
    assert "Sommerfest" in full.text
    assert full.url == f"/g/beispiel/organisation/projects/{festival.project.id}"
    assert full.may_cancel is True


# --- Every way that issues ------------------------------------------------------------------------


def test_loan_form_refuses_names_and_offers_the_override(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    keeper: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The form warns before, refuses with 422, and goes out with the confirmation."""
    log_in(client, keeper, settings)
    page = client.get(f"{WEB}/loans/new", params={"kind": ITEM, "object_id": str(tent.id)})
    assert "Vorgemerkt" in page.text
    assert 'name="override_reservation"' in page.text

    data = {"kind": ITEM, "object_id": str(tent.id), "recipient": "Paul Gast"}
    refused = client.post(f"{WEB}/loans", data=data, follow_redirects=False)
    assert refused.status_code == 422
    assert "Sommerfest" in refused.text
    assert period() in refused.text
    assert open_loans(db_session) == []

    done = client.post(
        f"{WEB}/loans", data={**data, "override_reservation": "1"}, follow_redirects=False
    )
    assert done.status_code == 303
    assert len(open_loans(db_session)) == 1


def test_loan_form_offers_no_override_to_a_mere_issuer(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The issuer sees the warning without the checkbox; a forged override is refused."""
    log_in(client, issuer, settings)
    page = client.get(f"{WEB}/loans/new", params={"kind": ITEM, "object_id": str(tent.id)})
    assert "Vorgemerkt" in page.text
    assert 'name="override_reservation"' not in page.text

    refused = client.post(
        f"{WEB}/loans",
        data={
            "kind": ITEM,
            "object_id": str(tent.id),
            "recipient": "Paul Gast",
            "override_reservation": "1",
        },
    )
    assert refused.status_code == 422
    assert "Vormerkung übergehen darf nur" in refused.text
    assert open_loans(db_session) == []


def test_loans_api_answers_409_and_takes_the_override(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """``POST /loans``: 409 naming project and period; only the keeper overrides."""
    body = {"kind": ITEM, "object_id": str(tent.id), "recipient": "Paul Gast"}

    refused = client.post(f"{API}/loans", json=body, headers=auth(idp, issuer))
    forged = client.post(
        f"{API}/loans", json={**body, "override_reservation": True}, headers=auth(idp, issuer)
    )
    done = client.post(
        f"{API}/loans", json={**body, "override_reservation": True}, headers=auth(idp, keeper)
    )

    assert refused.status_code == 409
    assert "Sommerfest" in refused.json()["detail"]["message"]
    assert period() in refused.json()["detail"]["message"]
    assert forged.status_code == 409
    assert done.status_code == 201


def test_item_api_answers_409_and_takes_the_override(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """``POST /inventory/items/{id}/loans`` refuses like the loans API."""
    path = f"{API}/inventory/items/{tent.id}/loans"
    body = {"recipient": "Paul Gast"}

    refused = client.post(path, json=body, headers=auth(idp, issuer))
    done = client.post(path, json={**body, "override_reservation": True}, headers=auth(idp, keeper))

    assert refused.status_code == 409
    assert "Sommerfest" in refused.json()["detail"]["message"]
    assert done.status_code == 201


def test_batch_page_and_api_know_the_reserved_item(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    idp: FakeIdp,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The batch names the reserved item and writes nothing, with the override it goes."""
    chair = make_inventory_item(db_session, group_of(db_session, tent), "Klappstuhl")
    body = {
        "kind": ITEM,
        "recipient": "Paul Gast",
        "items": [{"object_id": str(tent.id)}, {"object_id": str(chair.id)}],
    }

    refused = client.post(f"{API}/loans/batch", json=body, headers=auth(idp, issuer))
    assert refused.status_code == 422
    [problem] = refused.json()["detail"]["problems"]
    assert problem["object_id"] == str(tent.id)
    assert problem["reserved"] is False
    assert "Sommerfest" in problem["error"]
    assert open_loans(db_session) == []

    without = client.post(
        f"{API}/loans/batch",
        json=body | {"items": [{"object_id": str(chair.id)}]},
        headers=auth(idp, issuer),
    )
    assert without.status_code == 201

    log_in(client, keeper, settings)
    page = client.post(
        f"{WEB}/loans/batch",
        data={
            "kind": ITEM,
            "step": "confirm",
            "recipient": "Lea Gast",
            "object_id": [str(tent.id)],
            "override_reservation": "1",
        },
        follow_redirects=False,
    )
    assert page.status_code == 303
    assert {loan.object_id for loan in open_loans(db_session)} == {tent.id, chair.id}


def test_scan_page_and_api_refuse_the_reserved_item(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    idp: FakeIdp,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The scan list shows the reservation, refuses with 422 and goes with the confirmation."""
    api = client.post(
        f"{API}/inventory/loans/batch",
        json={"action": "issue", "items": [{"item_id": str(tent.id)}], "recipient": "Paul Gast"},
        headers=auth(idp, issuer),
    )
    assert api.status_code == 422
    assert "Sommerfest" in str(api.json())

    log_in(client, issuer, settings)
    data = {
        "step": "confirm",
        "mode": "issue",
        "item": [str(tent.id)],
        "recipient": "Paul Gast",
        "issued_on": today().isoformat(),
    }
    refused = client.post(f"{WEB}/inventory/scan", data=data)
    assert refused.status_code == 422
    assert "Vorgemerkt" in refused.text
    assert 'name="override_reservation"' not in refused.text
    assert open_loans(db_session) == []

    log_in(client, keeper, settings)
    offered = client.post(f"{WEB}/inventory/scan", data=data)
    assert 'name="override_reservation"' in offered.text
    done = client.post(
        f"{WEB}/inventory/scan", data={**data, "override_reservation": "1"}, follow_redirects=False
    )
    assert done.status_code == 303
    assert len(open_loans(db_session)) == 1


def group_of(db: Session, item: InventoryItem) -> Group:
    """Reads the primary group of an item.

    :param db: Database session.
    :param item: The item.
    :return: The group.
    """
    return db.get(Group, item.group_id)


# --- Cancelling from the inventory ----------------------------------------------------------------


def test_item_page_lists_the_reservation_and_the_keeper_cancels_it(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    keeper: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The section "Vorgemerkt" links the project; "Aufheben" deletes the reservation."""
    log_in(client, keeper, settings)
    page = client.get(f"{WEB}/inventory/instruments/{tent.id}")
    assert 'id="vormerkungen"' in page.text
    assert f"/organisation/projects/{festival.project.id}" in page.text

    response = client.post(
        f"{WEB}/inventory/instruments/{tent.id}/reservations/{festival.reservation.id}/cancel",
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert db_session.get(PlanningReservation, festival.reservation.id) is None


def test_cancelling_needs_a_write_permission_and_a_reservation_of_the_item(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    issuer: User,
    keeper: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """The issuer gets 403, an unknown reservation or another item 404."""
    path = f"{WEB}/inventory/instruments/{tent.id}/reservations"
    other = make_inventory_item(db_session, group_of(db_session, tent), "Pavillon")
    log_in(client, issuer, settings)
    assert client.post(f"{path}/{festival.reservation.id}/cancel").status_code == 403

    log_in(client, keeper, settings)
    assert client.post(f"{path}/{uuid.uuid4()}/cancel").status_code == 404
    wrong = f"{WEB}/inventory/instruments/{other.id}/reservations/{festival.reservation.id}/cancel"
    assert client.post(wrong).status_code == 404
    assert db_session.get(PlanningReservation, festival.reservation.id) is not None


def test_item_api_lists_and_cancels_reservations(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """``GET`` for readers, ``DELETE`` only with a write permission (403), 204 then."""
    path = f"{API}/inventory/items/{tent.id}/reservations"

    listed = client.get(path, headers=auth(idp, issuer))
    denied = client.delete(f"{path}/{festival.reservation.id}", headers=auth(idp, issuer))
    unknown = client.delete(f"{path}/{uuid.uuid4()}", headers=auth(idp, keeper))
    done = client.delete(f"{path}/{festival.reservation.id}", headers=auth(idp, keeper))

    assert listed.status_code == 200
    [entry] = listed.json()
    assert entry["starts_on"] == start().isoformat()
    assert denied.status_code == 403
    assert unknown.status_code == 404
    assert done.status_code == 204
    assert client.get(path, headers=auth(idp, keeper)).json() == []


# --- Extending into a reservation -----------------------------------------------------------------


def lent_tent(db: Session, group: Group, keeper: User, tent: InventoryItem) -> Loan:
    """Issues the tent until the day before the reservation and commits.

    :param db: Database session.
    :param group: The group.
    :param keeper: Who issues.
    :param tent: The tent.
    :return: The loan.
    """
    ctx = context(db, group, keeper)
    loan = issue_loan(
        db,
        ctx,
        loan_kind_for(ctx, ITEM),
        tent.id,
        recipient="Paul Gast",
        due_on=start() - timedelta(days=1),
    )
    db.commit()
    return loan


def test_extending_into_the_period_is_refused_like_an_issue(
    db_session: Session,
    group: Group,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """Later into the period or open-ended: refused; earlier stays allowed; the keeper overrides."""
    loan = lent_tent(db_session, group, keeper, tent)
    ctx = context(db_session, group, issuer)

    for due in (start(), None):
        with pytest.raises(ReservedError, match="Sommerfest"):
            extend_loan(db_session, ctx, loan, due_on=due, override_reservation=True)
    earlier = start() - timedelta(days=3)
    extend_loan(db_session, ctx, loan, due_on=earlier)
    assert loan.due_on == earlier

    keeper_ctx = context(db_session, group, keeper)
    extend_loan(db_session, keeper_ctx, loan, due_on=end(), override_reservation=True)
    db_session.commit()
    # Pick the event by what it records, not by its position: the extensions of this test run within
    # the same instant, so the order of the rows is not defined (#984)
    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.object_id == tent.id, ObjectEvent.event == "extended")
        .order_by(ObjectEvent.seq)
    ).all()
    overriding = [event for event in events if "overridden_reservations" in event.data]
    assert len(overriding) == 1
    assert overriding[0].data["overridden_reservations"][0]["title"] == "Sommerfest"


def test_a_reservation_that_is_over_does_not_stop_an_extension(
    db_session: Session,
    group: Group,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """Never returned, and the project had to do without: the loan may still go on (#1077)."""
    loan = lent_tent(db_session, group, keeper, tent)
    loan.issued_on, loan.due_on = today() - timedelta(days=30), today() - timedelta(days=20)
    festival.reservation.starts_on = today() - timedelta(days=15)
    festival.reservation.ends_on = today() - timedelta(days=12)
    db_session.commit()

    last_day = today() + timedelta(days=5)
    extend_loan(db_session, context(db_session, group, issuer), loan, due_on=last_day)

    assert loan.due_on == last_day


def test_a_stock_may_extend_its_own_units_into_the_free_rest(
    db_session: Session, group: Group, keeper: User, issuer: User
) -> None:
    """20 chairs, 15 reserved, 5 out: the 5 may stay longer, they are not counted twice."""
    chairs = make_inventory_item(db_session, group, "Stuhl", area="clothing", quantity=20)
    project = make_project(db_session, group, "Sommerfest", event_starts_on=start())
    reserve(db_session, group, keeper, project, chairs, quantity=15)
    ctx = context(db_session, group, issuer)
    loan = issue_loan(
        db_session,
        ctx,
        loan_kind_for(ctx, ITEM),
        chairs.id,
        recipient="Paul Gast",
        quantity=5,
        due_on=start() - timedelta(days=1),
    )

    last_day = end()
    extend_loan(db_session, ctx, loan, due_on=last_day)

    assert loan.due_on == last_day


def test_extend_page_and_apis_refuse_and_take_the_override(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    idp: FakeIdp,
    group: Group,
    keeper: User,
    issuer: User,
    tent: InventoryItem,
    festival: Reserved,
) -> None:
    """Web 422 with the warning, both APIs 409; with the override the keeper extends."""
    loan = lent_tent(db_session, group, keeper, tent)
    later = {"due_on": end().isoformat()}

    log_in(client, issuer, settings)
    form = client.get(f"{WEB}/loans/{loan.id}/extend")
    assert "Vorgemerkt" in form.text
    assert 'name="override_reservation"' not in form.text
    refused = client.post(f"{WEB}/loans/{loan.id}/extend", data=later)
    assert refused.status_code == 422
    assert "Sommerfest" in refused.text

    core = client.post(f"{API}/loans/{loan.id}/extend", json=later, headers=auth(idp, issuer))
    item = client.post(
        f"{API}/inventory/loans/{loan.id}/extend", json=later, headers=auth(idp, issuer)
    )
    forged = client.post(
        f"{API}/loans/{loan.id}/extend",
        json={**later, "override_reservation": True},
        headers=auth(idp, issuer),
    )
    assert (core.status_code, item.status_code, forged.status_code) == (409, 409, 409)
    assert period() in core.json()["detail"]["message"]

    done = client.post(
        f"{API}/inventory/loans/{loan.id}/extend",
        json={**later, "override_reservation": True},
        headers=auth(idp, keeper),
    )
    assert done.status_code == 200

    log_in(client, keeper, settings)
    day_after = end() + timedelta(days=1)
    page = client.post(
        f"{WEB}/loans/{loan.id}/extend",
        data={"due_on": day_after.isoformat(), "override_reservation": "1"},
        follow_redirects=False,
    )
    assert page.status_code == 303
    db_session.refresh(loan)
    assert loan.due_on == day_after
