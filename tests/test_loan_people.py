# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the open loans per person (#433): overview, page of a person, API and rights.

A member is one person by membership, whatever name the loans stored; free-text recipients are
one person per name and contact, a member who left is a person of their own. Only kinds the user
may lend count: an Inventarwart without ``noten.ausleihen`` sees no scores. Pages and API answer
404 to outsiders and for foreign ids, 403 without any lending permission. The anchor loan of a
member leads to the page of the member. Groups and people are invented (Beispielstadt).
"""

import re
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, InventoryItem, Loan, Membership, RecipientKind, Role, User
from tutti.modules.inventar.access import ISSUE, READ, WRITE

WEB = "/g/beispiel/loans/people"
API = "/api/v1/g/beispiel/loans/people"
ITEM = "inventar.item"
SCORES = "noten.score_set"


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
    """Creates the group ``beispiel`` with scores and inventory switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def board(db_session: Session, group: Group) -> User:
    """Creates a member with every standard role, who lends scores and items.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def keeper(db_session: Session, group: Group) -> User:
    """Creates an Inventarwart who issues items and reads scores, but may not lend them.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    return member_with(db_session, group, ["noten.lesen", READ, WRITE, ISSUE], "Ines Inventar")


@pytest.fixture
def plain(db_session: Session, group: Group) -> User:
    """Creates a plain member who may lend nothing.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Mia Mitglied")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


@pytest.fixture
def erika(db_session: Session, group: Group) -> Membership:
    """Creates the member Erika, the recipient of most loans.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: Her membership.
    """
    return add_member(db_session, group, make_user(db_session, "Erika Muster"), Role.MEMBER)


def lend(
    db: Session,
    group: Group,
    kind: str,
    object_id: uuid.UUID,
    *,
    membership: Membership | None = None,
    name: str = "Paul Gast",
    contact: str | None = None,
    left: bool = False,
    issued_on: date | None = None,
    due_on: date | None = None,
    returned_on: date | None = None,
    confirmed: bool = False,
    issued_by: User | None = None,
) -> Loan:
    """Creates a loan directly in the database.

    :param db: Database session, committed at the end.
    :param group: Lending group.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param membership: Recipient member, ``None`` for free text or a member who left.
    :param name: Name as stored on the loan.
    :param contact: Contact of a free-text recipient.
    :param left: Stores a member recipient whose membership is gone.
    :param issued_on: Day of issue, ten days ago by default.
    :param due_on: Planned return.
    :param returned_on: Day of return, ``None`` keeps it open.
    :param confirmed: Whether the member confirmed it in the app.
    :param issued_by: Who issued it.
    :return: The loan.
    """
    member = membership is not None or left
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=kind,
        object_id=object_id,
        recipient_kind=RecipientKind.MEMBER if member else RecipientKind.TEXT,
        recipient_membership_id=membership.id if membership else None,
        recipient_name=name,
        recipient_contact=contact,
        issued_on=issued_on or today() - timedelta(days=10),
        issued_by_id=issued_by.id if issued_by else None,
        due_on=due_on,
        returned_on=returned_on,
        confirmed_at=datetime.now(UTC) if confirmed else None,
    )
    db.add(loan)
    db.commit()
    return loan


def item(db: Session, group: Group, name: str) -> InventoryItem:
    """Creates an instrument of the group.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the item.
    :return: The item.
    """
    return make_inventory_item(db, group, name)


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def by_name(items: list[dict[str, object]]) -> dict[tuple[object, object], dict[str, object]]:
    """Indexes people of the API by name and contact.

    :param items: ``items`` of a page.
    :return: The people.
    """
    return {(entry["name"], entry["contact"]): entry for entry in items}


@pytest.fixture
def lent(db_session: Session, group: Group, erika: Membership, board: User) -> dict[str, Loan]:
    """Lends scores and items to Erika, two free-text people and a member who left.

    Erika has an overdue score set and two unconfirmed items of one handover plus a confirmed
    one; her loans stored an old name. "Paul Gast" is two people, with and without contact.

    :return: The loans by a short name.
    """
    db = db_session
    scores = make_score_set(db, group, "Böhmischer Traum", archive_number="A-12")
    other = make_score_set(db, group, "Abendlied", archive_number="A-13")
    day = today() - timedelta(days=5)
    return {
        "erika_scores": lend(
            db,
            group,
            SCORES,
            scores.id,
            membership=erika,
            name="Erika Alt",
            due_on=today() - timedelta(days=1),
        ),
        "erika_tuba": lend(
            db,
            group,
            ITEM,
            item(db, group, "Tuba").id,
            membership=erika,
            name="Erika Alt",
            issued_on=day,
            issued_by=board,
        ),
        "erika_horn": lend(
            db,
            group,
            ITEM,
            item(db, group, "Horn").id,
            membership=erika,
            name="Erika Alt",
            issued_on=day,
            issued_by=board,
        ),
        "erika_jacket": lend(
            db,
            group,
            ITEM,
            item(db, group, "Jacke").id,
            membership=erika,
            confirmed=True,
            name="Erika Muster",
        ),
        "paul_contact": lend(
            db,
            group,
            ITEM,
            item(db, group, "Trommel").id,
            contact="0151 000000",
        ),
        "paul": lend(db, group, SCORES, other.id),
        "left": lend(
            db,
            group,
            ITEM,
            item(db, group, "Becken").id,
            left=True,
            name="Alte Bekannte",
        ),
    }


# --- overview ---------------------------------------------------------------------------------


def test_overview_counts_open_overdue_and_unconfirmed_per_person(
    client: TestClient, idp: FakeIdp, board: User, lent: dict[str, Loan]
) -> None:
    """Members count by membership, free text by name and contact, a member who left apart."""
    response = client.get(API, headers=auth(idp, board))

    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 4
    people = by_name(page["items"])
    erika = people[("Erika Muster", None)]
    assert (erika["open"], erika["overdue"], erika["unconfirmed"]) == (4, 1, 2)
    assert erika["kind"] == "member" and erika["membership_id"] is not None
    assert people[("Paul Gast", "0151 000000")]["open"] == 1
    assert people[("Paul Gast", None)]["open"] == 1
    assert people[("Paul Gast", None)]["anchor_loan_id"] == str(lent["paul"].id)
    left = people[("Alte Bekannte", None)]
    assert left["member_left"] is True and left["membership_id"] is None


def test_overview_filters_by_name_and_overdue(
    client: TestClient, idp: FakeIdp, board: User, lent: dict[str, Loan]
) -> None:
    """The search reads the shown name, the switch keeps people with an overdue loan."""
    found = client.get(API, params={"q": "gast"}, headers=auth(idp, board)).json()
    late = client.get(API, params={"overdue": "true"}, headers=auth(idp, board)).json()

    assert found["total"] == 2
    assert {entry["name"] for entry in found["items"]} == {"Paul Gast"}
    assert [entry["name"] for entry in late["items"]] == ["Erika Muster"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [({}, 6), ({"q": "gast"}, 4), ({"overdue": "true"}, 4), ({"q": "gast", "overdue": "true"}, 3)],
)
def test_overview_pages_have_no_gaps_and_no_doubles(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    board: User,
    erika: Membership,
    params: dict[str, str],
    expected: int,
) -> None:
    """Small pages add up to the whole list, also for names that differ only in case."""
    late = today() - timedelta(days=1)
    people = [
        ("Paul Gast", late),
        ("paul gast", None),
        ("PAUL GAST", late),
        ("Paula Gast", late),
        ("Otto Ober", None),
    ]
    for number, (name, due_on) in enumerate(people):
        lend(
            db_session,
            group,
            ITEM,
            item(db_session, group, f"Horn {number}").id,
            name=name,
            due_on=due_on,
        )
    lend(db_session, group, ITEM, item(db_session, group, "Tuba").id, membership=erika, due_on=late)
    headers = auth(idp, board)

    whole = client.get(API, params={**params, "per_page": 200}, headers=headers).json()
    seen = []
    for number in range(1, expected // 2 + 2):
        page = client.get(API, params={**params, "per_page": 2, "page": number}, headers=headers)
        assert page.json()["total"] == expected
        seen += [(entry["name"], entry["membership_id"]) for entry in page.json()["items"]]

    assert whole["total"] == expected
    assert seen == [(entry["name"], entry["membership_id"]) for entry in whole["items"]]
    assert len(set(seen)) == expected


def test_overview_leaves_out_scores_without_permission_to_lend_them(
    client: TestClient, idp: FakeIdp, keeper: User, lent: dict[str, Loan]
) -> None:
    """An Inventarwart sees items only; Paul without contact has scores only and is missing."""
    people = by_name(client.get(API, headers=auth(idp, keeper)).json()["items"])

    assert ("Paul Gast", None) not in people
    erika = people[("Erika Muster", None)]
    assert (erika["open"], erika["overdue"]) == (3, 0)


def test_overview_page_lists_people_with_links(
    client: TestClient,
    settings: Settings,
    board: User,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """The page names everyone and links members by membership, others by their anchor loan."""
    log_in(client, board, settings)

    response = client.get(WEB)

    assert response.status_code == 200
    assert f"{WEB}/members/{erika.id}" in response.text
    assert f"{WEB}/loans/{lent['paul'].id}" in response.text
    assert "Alte Bekannte" in response.text
    assert "nicht mehr in der Gruppe" in response.text


def test_loans_of_other_groups_are_not_counted(
    client: TestClient, idp: FakeIdp, db_session: Session, board: User, group: Group
) -> None:
    """A loan belongs to the group that lent it; another group of the account stays apart."""
    youth = make_group(db_session, "jugend", account=group.account)
    lend(db_session, youth, SCORES, make_score_set(db_session, youth, "Fremd").id, name="Jo")

    page = client.get(API, headers=auth(idp, board)).json()

    assert page["total"] == 0


# --- page of a person -------------------------------------------------------------------------


def test_member_page_groups_loans_by_kind_with_current_name(
    client: TestClient,
    settings: Settings,
    board: User,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """The page shows the current name, one section per kind, badges and the return links."""
    log_in(client, board, settings)

    response = client.get(f"{WEB}/members/{erika.id}")

    assert response.status_code == 200
    text = response.text
    assert "<h1>Erika Muster</h1>" in text
    assert "Notensätze" in text and "Gegenstände" in text
    assert "Böhmischer Traum" in text and "Tuba" in text and "Jacke" in text
    assert "überfällig" in text
    assert "nicht bestätigt" in text and "bestätigt" in text
    assert f"/loans/{lent['erika_tuba'].id}/return" in text
    # Tuba and horn went out together: one button takes the handover back
    assert re.search(r"/loans/[0-9a-f-]+/handover", text)
    assert "Paul Gast" not in text


def test_member_page_without_loans_is_empty(
    client: TestClient, settings: Settings, board: User, erika: Membership
) -> None:
    """A member who has nothing still has a page."""
    log_in(client, board, settings)

    response = client.get(f"{WEB}/members/{erika.id}")

    assert response.status_code == 200
    assert "Nichts ausgeliehen." in response.text


def test_free_text_people_with_and_without_contact_are_apart(
    client: TestClient, idp: FakeIdp, board: User, lent: dict[str, Loan]
) -> None:
    """The anchor of Paul without contact shows his scores, not the drum of Paul with contact."""
    response = client.get(f"{API}/loans/{lent['paul'].id}", headers=auth(idp, board))

    assert response.status_code == 200
    body = response.json()
    assert body["person"] == {
        "kind": "text",
        "membership_id": None,
        "name": "Paul Gast",
        "contact": None,
        "member_left": False,
    }
    assert [loan["id"] for loan in body["loans"]] == [str(lent["paul"].id)]


def test_member_who_left_has_a_page_of_their_own(
    client: TestClient, settings: Settings, board: User, lent: dict[str, Loan]
) -> None:
    """Loans of a member who left are found through the anchor, by stored name."""
    log_in(client, board, settings)

    response = client.get(f"{WEB}/loans/{lent['left'].id}")

    assert response.status_code == 200
    assert "Alte Bekannte" in response.text
    assert "Becken" in response.text
    assert "Tuba" not in response.text


def test_anchor_of_a_member_leads_to_the_member(
    client: TestClient,
    settings: Settings,
    board: User,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """The page answers with a redirect, the API with the member."""
    log_in(client, board, settings)

    response = client.get(f"{WEB}/loans/{lent['erika_tuba'].id}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"{WEB}/members/{erika.id}"


def test_api_anchor_of_a_member_returns_the_member(
    client: TestClient, idp: FakeIdp, board: User, erika: Membership, lent: dict[str, Loan]
) -> None:
    """Without redirect: the anchor answers like the route of the member."""
    by_anchor = client.get(f"{API}/loans/{lent['erika_tuba'].id}", headers=auth(idp, board))
    by_member = client.get(f"{API}/members/{erika.id}", headers=auth(idp, board))

    assert by_anchor.status_code == 200
    assert by_anchor.json() == by_member.json()
    assert by_member.json()["person"]["name"] == "Erika Muster"
    assert by_member.json()["total"] == 4


def test_anchor_taken_back_still_names_the_person(
    client: TestClient, idp: FakeIdp, db_session: Session, board: User, group: Group
) -> None:
    """A bookmarked page keeps working after the anchor came back."""
    back = lend(
        db_session,
        group,
        SCORES,
        make_score_set(db_session, group, "Marsch").id,
        returned_on=today(),
    )
    still = lend(db_session, group, ITEM, item(db_session, group, "Pauke").id)

    response = client.get(f"{API}/loans/{back.id}", headers=auth(idp, board))

    assert response.status_code == 200
    assert [loan["id"] for loan in response.json()["loans"]] == [str(still.id)]


def test_person_page_leaves_out_scores_without_permission(
    client: TestClient, idp: FakeIdp, keeper: User, erika: Membership, lent: dict[str, Loan]
) -> None:
    """The Inventarwart sees Erika's items only."""
    body = client.get(f"{API}/members/{erika.id}", headers=auth(idp, keeper)).json()

    assert {loan["kind"] for loan in body["loans"]} == {ITEM}
    assert body["total"] == 3


# --- rights -----------------------------------------------------------------------------------


def test_outsider_gets_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """Someone who is no member of the group learns nothing."""
    outsider = make_user(db_session, "Otto Außen")
    log_in(client, outsider, settings)

    for path in ("", f"/members/{erika.id}", f"/loans/{lent['paul'].id}"):
        assert client.get(WEB + path).status_code == 404, path


def test_member_without_permission_gets_403(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    plain: User,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """A plain member may lend nothing, so the pages and the API refuse."""
    log_in(client, plain, settings)

    assert client.get(WEB).status_code == 403
    assert client.get(f"{WEB}/members/{erika.id}").status_code == 403
    assert client.get(f"{WEB}/loans/{lent['paul'].id}").status_code == 403
    assert client.get(API, headers=auth(idp, plain)).status_code == 403


def test_anchor_of_a_kind_without_permission_gets_403(
    client: TestClient, settings: Settings, keeper: User, lent: dict[str, Loan]
) -> None:
    """The anchor is checked like any loan: scores need the permission to lend scores."""
    log_in(client, keeper, settings)

    assert client.get(f"{WEB}/loans/{lent['paul'].id}").status_code == 403


def test_foreign_membership_and_loan_get_404(
    client: TestClient, idp: FakeIdp, db_session: Session, board: User
) -> None:
    """Ids of another group are not found in the path of this one."""
    other = make_group(db_session, "fremd")
    stranger = add_member(db_session, other, make_user(db_session, "Fremde"), Role.MEMBER)
    loan = lend(db_session, other, SCORES, make_score_set(db_session, other, "Fremd").id)

    assert client.get(f"{API}/members/{stranger.id}", headers=auth(idp, board)).status_code == 404
    assert client.get(f"{API}/loans/{loan.id}", headers=auth(idp, board)).status_code == 404


def test_people_routes_are_not_read_as_a_loan_id(
    client: TestClient, settings: Settings, idp: FakeIdp, board: User
) -> None:
    """The routers of the people come first, so ``people`` never reaches ``{loan_id}`` (422)."""
    log_in(client, board, settings)

    assert client.get(API, headers=auth(idp, board)).status_code == 200
    assert client.get(WEB).status_code == 200


# --- navigation and list ----------------------------------------------------------------------


def test_sidebar_marks_by_person_and_not_the_loans(
    client: TestClient, settings: Settings, board: User
) -> None:
    """Below "Ausgeliehen" the entry "Nach Person" is the marked one on its pages."""
    log_in(client, board, settings)

    text = client.get(WEB).text

    assert re.search(rf'href="{WEB}" title="Nach Person" aria-current="page"', text)
    assert not re.search(r'href="/g/beispiel/loans" title="Ausgeliehen" aria-current', text)


def test_sidebar_hides_by_person_without_permission(
    client: TestClient, settings: Settings, plain: User
) -> None:
    """Who may lend nothing sees neither entry."""
    log_in(client, plain, settings)

    text = client.get("/g/beispiel").text

    assert "Nach Person" not in text


def test_list_of_loans_links_names_to_the_person(
    client: TestClient,
    settings: Settings,
    board: User,
    erika: Membership,
    lent: dict[str, Loan],
) -> None:
    """In "Ausgeliehen" each name leads to the page of the person, the head to the overview."""
    log_in(client, board, settings)

    text = client.get("/g/beispiel/loans").text

    assert f'href="{WEB}/members/{erika.id}"' in text
    assert f'href="{WEB}/loans/{lent["paul"].id}"' in text
    assert f'href="{WEB}"' in text
