# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for issuing and taking back several items at once (#219): batch API and scan lookup.

``POST /api/v1/g/{slug}/inventory/loans/batch`` (``batch_api.py``) writes one loan per item, all
or nothing; ``batch.find_scanned`` turns a scanned text into an item and says why it does not fit
the mode. The tests cover the normal case and the main failure of each behaviour: order and
duplicates, rollback on a problem, the state at the return (for those who may write and for those
who may only issue), parts of sets, rights, grants and the limit of 200 items. Groups and people are
invented (Beispielstadt, Musterhausen).
"""

import uuid
from datetime import timedelta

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
    make_user,
)
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.links.service import link_url, links_for
from tutti.models import (
    Group,
    GroupRole,
    InventoryItem,
    ItemCondition,
    Loan,
    RecipientKind,
    Role,
    RolePermission,
    ShareLevel,
    User,
)
from tutti.modules.inventar.batch import (
    ALREADY_ISSUED,
    ISSUE_MODE,
    NOT_ISSUED_HERE,
    RETURN_MODE,
    UNKNOWN,
    find_scanned,
)
from tutti.modules.inventar.links import ITEM_LINK_KIND
from tutti.modules.inventar.service import retire_item
from tutti.modules.inventar.sets import add_part
from tutti.modules.inventar.sharing import set_grant

KIND = "inventar.item"
BATCH = "/api/v1/g/stadt/inventory/loans/batch"
YOUTH_BATCH = "/api/v1/g/jugend/inventory/loans/batch"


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
def keeper(db_session: Session, group: Group) -> User:
    """A member with every right of the group, including ``inventar.schreiben``.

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


def member_with(db: Session, group: Group, name: str, *permissions: str) -> User:
    """Creates a member whose only role grants exactly the given permissions.

    :param db: Database session, committed at the end.
    :param group: Group to join.
    :param name: Name of the user.
    :param permissions: Permissions of the role.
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


@pytest.fixture
def issuer(db_session: Session, group: Group) -> User:
    """A member who may read and issue but not change items.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    return member_with(db_session, group, "Ausgeber", "inventar.lesen", "inventar.ausgeben")


@pytest.fixture
def reader(db_session: Session, group: Group) -> User:
    """A member who may only read the inventory.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The user.
    """
    return member_with(db_session, group, "Leser", "inventar.lesen")


@pytest.fixture
def items(db_session: Session, group: Group) -> list[InventoryItem]:
    """Three single instruments of the primary group.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: The items in creation order.
    """
    return [make_inventory_item(db_session, group, name) for name in ("Tuba", "Horn", "Posaune")]


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def put_loan(db: Session, group: Group, item: InventoryItem, name: str = "Frieda Muster") -> Loan:
    """Creates an open loan directly in the database.

    :param db: Database session, committed at the end.
    :param group: Group that issued the item.
    :param item: The item.
    :param name: Recipient as written.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=KIND,
        object_id=item.id,
        recipient_kind=RecipientKind.TEXT,
        recipient_name=name,
        issued_on=today() - timedelta(days=3),
    )
    db.add(loan)
    db.commit()
    return loan


def loan_count(db: Session) -> int:
    """Counts all loans in the database.

    :param db: Database session.
    :return: Number of loans.
    """
    return db.scalar(select(func.count()).select_from(Loan)) or 0


def issue_body(*ids: uuid.UUID, **extra: object) -> dict[str, object]:
    """Builds the body of an issuing batch.

    :param ids: Ids of the items in scan order.
    :param extra: More fields that replace the defaults.
    :return: JSON body.
    """
    body: dict[str, object] = {
        "action": "issue",
        "items": [{"item_id": str(item_id)} for item_id in ids],
        "recipient": "Frieda Muster",
    }
    return body | extra


def return_body(*lines: tuple[uuid.UUID, str | None], **extra: object) -> dict[str, object]:
    """Builds the body of a returning batch.

    :param lines: Item id and condition value (or ``None``) per item.
    :param extra: More fields that replace the defaults.
    :return: JSON body.
    """
    body: dict[str, object] = {
        "action": "return",
        "items": [
            {"item_id": str(item_id)} | ({"condition": cond} if cond else {})
            for item_id, cond in lines
        ],
    }
    return body | extra


# --- issuing -------------------------------------------------------------------------------


def test_batch_issues_three_items_in_order_with_recipient_and_dates(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """201, one loan per item in the order sent, recipient, contact and dates taken over."""
    order = [items[2], items[0], items[1]]
    due = today() + timedelta(days=14)

    response = client.post(
        BATCH,
        json=issue_body(
            *(item.id for item in order),
            contact="frieda@example.org",
            issued_on="2026-11-01",
            due_on=due.isoformat(),
            note="Probe",
        ),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    loans = response.json()["loans"]
    assert [loan["object_id"] for loan in loans] == [str(item.id) for item in order]
    assert {loan["recipient_name"] for loan in loans} == {"Frieda Muster"}
    assert {loan["recipient_contact"] for loan in loans} == {"frieda@example.org"}
    assert {loan["issued_on"] for loan in loans} == {"2026-11-01"}
    assert {loan["due_on"] for loan in loans} == {due.isoformat()}
    assert {loan["note"] for loan in loans} == {"Probe"}
    assert loan_count(db_session) == 3


def test_batch_counts_a_repeated_item_id_once(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """The same item twice in the list gives one loan and no error."""
    response = client.post(
        BATCH,
        json=issue_body(items[0].id, items[1].id, items[0].id),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    assert [loan["object_id"] for loan in response.json()["loans"]] == [
        str(items[0].id),
        str(items[1].id),
    ]
    assert loan_count(db_session) == 2


def test_batch_rolls_back_everything_when_one_item_is_issued_already(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """422 names exactly the issued item; the other items get no loan either."""
    put_loan(db_session, group, items[1], "Karl Beispiel")
    before = loan_count(db_session)

    response = client.post(
        BATCH,
        json=issue_body(*(item.id for item in items)),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [(p["object_id"], p["error"]) for p in problems] == [
        (str(items[1].id), "Ist schon ausgegeben.")
    ]
    assert loan_count(db_session) == before


@pytest.mark.parametrize("reason", ["retired", "quantity"])
def test_batch_refuses_a_retired_item_and_too_many_units_without_writing(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
    reason: str,
) -> None:
    """A retired item or more units of a stock than are free is the only problem (#483)."""
    body = issue_body(items[0].id, items[1].id, items[2].id)
    if reason == "retired":
        bad = items[1]
        retire_item(db_session, bad, today(), "verkauft")
        db_session.commit()
    else:
        bad = make_inventory_item(db_session, group, "Notenpulte", quantity=5)
        body = issue_body(items[0].id, bad.id, items[2].id)
        body["items"][1]["quantity"] = 6  # type: ignore[index]

    response = client.post(BATCH, json=body, headers=auth(idp, keeper))

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [p["object_id"] for p in problems] == [str(bad.id)]
    assert problems[0]["error"]
    assert loan_count(db_session) == 0


def test_batch_issue_without_recipient_is_a_validation_error(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """Issuing without a recipient is answered with 422 and writes nothing."""
    body = issue_body(items[0].id)
    del body["recipient"]

    response = client.post(BATCH, json=body, headers=auth(idp, keeper))

    assert response.status_code == 422
    assert loan_count(db_session) == 0


def test_batch_with_more_than_200_items_is_refused(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """201 items in one request give 422 and no loan."""
    ids = [items[0].id, *(uuid.uuid4() for _ in range(200))]

    response = client.post(BATCH, json=issue_body(*ids), headers=auth(idp, keeper))

    assert response.status_code == 422
    assert loan_count(db_session) == 0


# --- taking back ---------------------------------------------------------------------------


def test_batch_return_closes_loans_and_gives_items_the_condition_for_writers(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """Loans are closed with the key per item (#492) and the items take the condition."""
    for item in items:
        put_loan(db_session, group, item)

    response = client.post(
        BATCH,
        json=return_body((items[0].id, "used"), (items[1].id, "defective"), (items[2].id, None)),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    assert [loan["condition_in"] for loan in response.json()["loans"]] == [
        "used",
        "defective",
        None,
    ]
    db_session.expire_all()
    assert all(loan.returned_on is not None for loan in db_session.scalars(select(Loan)))
    assert items[0].condition == ItemCondition.USED
    assert items[1].condition == ItemCondition.DEFECTIVE
    assert items[2].condition is None


def test_batch_takes_german_labels_and_refuses_unknown_conditions_with_422(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """Issue and return take the label of a condition (#492); free text answers 422."""
    put_loan(db_session, group, items[0])
    headers = auth(idp, keeper)

    refused_issue = client.post(
        BATCH, json={**issue_body(items[1].id), "condition": "wie neu"}, headers=headers
    )
    refused_return = client.post(BATCH, json=return_body((items[0].id, "Delle")), headers=headers)
    issued = client.post(
        BATCH, json={**issue_body(items[1].id), "condition": "Sehr gut"}, headers=headers
    )
    returned = client.post(
        BATCH, json=return_body((items[0].id, "Reparaturbedürftig")), headers=headers
    )

    assert (refused_issue.status_code, refused_return.status_code) == (422, 422)
    assert issued.status_code == 201
    assert issued.json()["loans"][0]["condition_out"] == "very_good"
    assert returned.status_code == 201
    assert returned.json()["loans"][0]["condition_in"] == "needs_repair"


def test_batch_return_by_issuer_records_condition_on_loan_but_not_on_item(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    issuer: User,
    items: list[InventoryItem],
) -> None:
    """Without ``inventar.schreiben`` the loan has the condition, the item keeps its old one."""
    items[0].condition = ItemCondition.GOOD
    db_session.commit()
    put_loan(db_session, group, items[0])

    response = client.post(
        BATCH, json=return_body((items[0].id, "used")), headers=auth(idp, issuer)
    )

    assert response.status_code == 201
    assert response.json()["loans"][0]["condition_in"] == "used"
    db_session.expire_all()
    assert items[0].condition == ItemCondition.GOOD


def test_batch_return_of_an_item_that_is_not_issued_is_a_problem(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """422 names the item that is not out; the other loan stays open."""
    open_loan = put_loan(db_session, group, items[0])

    response = client.post(
        BATCH,
        json=return_body((items[0].id, None), (items[1].id, None)),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [(p["object_id"], p["error"]) for p in problems] == [(str(items[1].id), NOT_ISSUED_HERE)]
    db_session.expire_all()
    assert db_session.get(Loan, open_loan.id).returned_on is None


# --- parts ---------------------------------------------------------------------------------


@pytest.fixture
def set_of_two(db_session: Session, group: Group) -> tuple[InventoryItem, InventoryItem]:
    """A main item with one part.

    :param db_session: Database session of the test.
    :param group: The primary group.
    :return: Main item and part.
    """
    main = make_inventory_item(db_session, group, "Trommelset")
    part = make_inventory_item(db_session, group, "Trommelkoffer")
    add_part(db_session, main, part)
    db_session.commit()
    return main, part


def test_batch_issue_with_parts_does_not_issue_a_listed_part_twice(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    set_of_two: tuple[InventoryItem, InventoryItem],
) -> None:
    """Main item and its part in the list: one loan each, the part is reported in ``parts``."""
    main, part = set_of_two

    response = client.post(
        BATCH,
        json=issue_body(main.id, part.id, with_parts=True),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 201
    data = response.json()
    assert [loan["object_id"] for loan in data["loans"]] == [str(main.id)]
    assert [loan["object_id"] for loan in data["parts"]] == [str(part.id)]
    assert data["skipped"] == []
    assert loan_count(db_session) == 2


def test_batch_return_with_parts_takes_the_parts_back_too(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    set_of_two: tuple[InventoryItem, InventoryItem],
) -> None:
    """Returning only the main item with ``with_parts`` closes the loan of the part as well."""
    main, part = set_of_two
    client.post(BATCH, json=issue_body(main.id, with_parts=True), headers=auth(idp, keeper))

    response = client.post(
        BATCH, json=return_body((main.id, None), with_parts=True), headers=auth(idp, keeper)
    )

    assert response.status_code == 201
    data = response.json()
    assert [loan["object_id"] for loan in data["parts"]] == [str(part.id)]
    db_session.expire_all()
    assert all(loan.returned_on is not None for loan in db_session.scalars(select(Loan)))


# --- rights and sharing --------------------------------------------------------------------


def test_batch_is_not_found_for_a_non_member(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    items: list[InventoryItem],
) -> None:
    """A user outside the group gets 404 and nothing is written."""
    stranger = make_user(db_session, "Gerda")

    response = client.post(BATCH, json=issue_body(items[0].id), headers=auth(idp, stranger))

    assert response.status_code == 404
    assert loan_count(db_session) == 0


def test_batch_is_forbidden_without_the_right_to_issue(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    reader: User,
    items: list[InventoryItem],
) -> None:
    """A member without ``inventar.ausgeben`` gets 403."""
    response = client.post(BATCH, json=issue_body(items[0].id), headers=auth(idp, reader))

    assert response.status_code == 403
    assert loan_count(db_session) == 0


def test_batch_treats_an_item_of_another_group_as_a_problem_not_a_crash(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    youth: Group,
    items: list[InventoryItem],
) -> None:
    """An item of a group that shared nothing gives 422 with a problem and no loan."""
    foreign = make_inventory_item(db_session, youth, "Fremde Trompete")

    response = client.post(
        BATCH, json=issue_body(items[0].id, foreign.id), headers=auth(idp, keeper)
    )

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [(p["object_id"], p["error"]) for p in problems] == [(str(foreign.id), UNKNOWN)]
    assert loan_count(db_session) == 0


def test_batch_refuses_a_shared_item_at_level_read(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    group: Group,
    youth: Group,
    youth_keeper: User,
    items: list[InventoryItem],
) -> None:
    """A partner group with a read-only grant may not issue; the problem says so."""
    set_grant(db_session, group, youth.id, ShareLevel.READ)
    db_session.commit()

    response = client.post(
        YOUTH_BATCH,
        json=issue_body(items[0].id),
        headers=auth(idp, youth_keeper),
    )

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert "nicht ausgeben" in problems[0]["error"]
    assert loan_count(db_session) == 0


def test_batch_issues_a_shared_item_at_level_issue(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    group: Group,
    youth: Group,
    youth_keeper: User,
    items: list[InventoryItem],
) -> None:
    """With the level ``issue`` the partner group issues; the loan belongs to the partner."""
    set_grant(db_session, group, youth.id, ShareLevel.ISSUE)
    db_session.commit()

    response = client.post(
        YOUTH_BATCH,
        json=issue_body(items[0].id, items[1].id),
        headers=auth(idp, youth_keeper),
    )

    assert response.status_code == 201
    assert len(response.json()["loans"]) == 2
    assert set(db_session.scalars(select(Loan.group_id))) == {youth.id}


# --- find_scanned --------------------------------------------------------------------------


def test_find_scanned_finds_an_item_by_inventory_number(
    db_session: Session, group: Group, keeper: User, items: list[InventoryItem]
) -> None:
    """The inventory number (also with spaces around it) leads to the item without a problem."""
    ctx = load_group_context(group.slug, keeper, db_session)

    found, problem = find_scanned(db_session, ctx, f"  {items[1].number} ", ISSUE_MODE)

    assert found is not None and found.item.id == items[1].id
    assert problem is None


def test_find_scanned_finds_an_item_by_short_link_address(
    db_session: Session,
    settings: Settings,
    group: Group,
    keeper: User,
    items: list[InventoryItem],
) -> None:
    """The printed address of a QR code leads to the item."""
    code = links_for(db_session, group.id, ITEM_LINK_KIND, [items[0].id])[items[0].id]
    db_session.commit()
    ctx = load_group_context(group.slug, keeper, db_session)

    found, problem = find_scanned(db_session, ctx, link_url(settings, code), ISSUE_MODE)

    assert found is not None and found.item.id == items[0].id
    assert problem is None


def test_find_scanned_reports_an_unknown_text(
    db_session: Session, group: Group, keeper: User, items: list[InventoryItem]
) -> None:
    """A text that is no number and no code gives ``(None, UNKNOWN)``."""
    ctx = load_group_context(group.slug, keeper, db_session)

    assert find_scanned(db_session, ctx, "gibt-es-nicht", ISSUE_MODE) == (None, UNKNOWN)


def test_find_scanned_in_return_mode_says_when_the_item_is_not_issued(
    db_session: Session, group: Group, keeper: User, items: list[InventoryItem]
) -> None:
    """An item that is not out comes back with the reason ``NOT_ISSUED_HERE``."""
    ctx = load_group_context(group.slug, keeper, db_session)

    found, problem = find_scanned(db_session, ctx, items[0].number, RETURN_MODE)

    assert found is not None and found.item.id == items[0].id
    assert problem == NOT_ISSUED_HERE


def test_find_scanned_in_issue_mode_says_when_the_item_is_issued(
    db_session: Session, group: Group, keeper: User, items: list[InventoryItem]
) -> None:
    """An item that is out already comes back with the reason ``ALREADY_ISSUED``."""
    put_loan(db_session, group, items[0])
    ctx = load_group_context(group.slug, keeper, db_session)

    found, problem = find_scanned(db_session, ctx, items[0].number, ISSUE_MODE)

    assert found is not None and found.item.id == items[0].id
    assert problem == ALREADY_ISSUED


# --- parts that cannot go with their set, state of shared items ------------------------------


def test_batch_issue_with_parts_refuses_a_sent_part_that_cannot_go_out(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    keeper: User,
    set_of_two: tuple[InventoryItem, InventoryItem],
) -> None:
    """A retired part sent with its main item gives 422 naming the part; nothing is written."""
    main, part = set_of_two
    retire_item(db_session, part, today(), "verloren")
    db_session.commit()

    response = client.post(
        BATCH,
        json=issue_body(main.id, part.id, with_parts=True),
        headers=auth(idp, keeper),
    )

    assert response.status_code == 422
    problems = response.json()["detail"]["problems"]
    assert [p["object_id"] for p in problems] == [str(part.id)]
    assert "Trommelkoffer" in str(problems[0])
    assert loan_count(db_session) == 0


@pytest.mark.parametrize(
    ("level", "takes_condition"),
    [(ShareLevel.WRITE, True), (ShareLevel.ISSUE, False)],
)
def test_batch_return_by_partner_sets_the_item_condition_only_at_level_write(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    group: Group,
    youth: Group,
    youth_keeper: User,
    items: list[InventoryItem],
    level: ShareLevel,
    takes_condition: bool,
) -> None:
    """The partner issues a shared item and takes it back with a state: the loan always gets it,
    the item only with the level ``write``."""
    set_grant(db_session, group, youth.id, level)
    items[0].condition = ItemCondition.GOOD
    db_session.commit()
    headers = auth(idp, youth_keeper)

    issued = client.post(YOUTH_BATCH, json=issue_body(items[0].id), headers=headers)
    assert issued.status_code == 201

    response = client.post(
        YOUTH_BATCH, json=return_body((items[0].id, "defective")), headers=headers
    )

    assert response.status_code == 201
    assert response.json()["loans"][0]["condition_in"] == "defective"
    db_session.expire_all()
    assert items[0].condition == (
        ItemCondition.DEFECTIVE if takes_condition else ItemCondition.GOOD
    )
