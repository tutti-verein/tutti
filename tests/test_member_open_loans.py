# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the warning about open loans before removing a member and before leaving (#424).

The core lists what a group lent or issued to a member and has not taken back, over score sets and
inventory items, only of this group and of modules it has on. Removing a member with open loans
asks first and lists them, as far as the admin may see who has objects of each kind; with the
confirmation the member goes and the loans stay open. The profile shows a member what to give back
before leaving, and leaving stays possible. Groups and people are invented (Beispielstadt).
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import log_in
from tests.test_inventar_pages import member_with
from tutti.access import GroupContext, all_permission_keys
from tutti.clock import today
from tutti.config import Settings
from tutti.i18n import LANGUAGE_COOKIE
from tutti.loans.kinds import LoanKind
from tutti.loans.service import (
    issue_loan,
    open_loan_counts,
    open_loans_of_member,
    record_loan,
    return_loan,
    summarise_open_loans,
)
from tutti.models import Group, Loan, Membership, Role, ScoreSet, User
from tutti.modules.inventar.access import OWN
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_KIND
from tutti.modules.noten.loans import LOAN_KIND as SCORE_KIND
from tutti.permissions import GROUP_ADMIN

MEMBERS = "/g/beispiel/admin/members"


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
    """Creates a board member, who holds every permission.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Vera Vorstand")
    add_member(db_session, group, user, extra_roles=("board",))
    return user


@pytest.fixture
def holder(db_session: Session, group: Group) -> User:
    """Creates a plain member, who gets objects of the group in the tests.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Hanna Halter")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=())
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")


def membership_of(db: Session, group: Group, user: User) -> Membership:
    """Loads the membership of a user in a group.

    :param db: Database session of the test.
    :param group: The group.
    :param user: The member.
    :return: The membership.
    """
    return db.scalars(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    ).one()


def lend(
    db: Session,
    group: Group,
    kind: LoanKind,
    object_id: object,
    recipient: User,
    *,
    due_on: date | None = None,
) -> Loan:
    """Lends an object of the group to a member through the service.

    The member acts with every permission, so the tests need no extra lender in the group.

    :param db: Database session, committed at the end.
    :param group: The lending group.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param recipient: Member who gets it.
    :param due_on: Planned return.
    :return: The loan.
    """
    ctx = GroupContext(group, recipient, membership_of(db, group, recipient), all_permission_keys())
    loan = issue_loan(
        db,
        ctx,
        kind,
        object_id,  # type: ignore[arg-type]
        recipient=recipient.display_name,
        issued_on=today() - timedelta(days=10),
        due_on=due_on,
    )
    db.commit()
    return loan


def test_open_loans_of_member_lists_both_kinds_of_this_group_only(
    db_session: Session, group: Group, holder: User, score_set: ScoreSet
) -> None:
    """Score sets and items to this member count; returned ones, other people and groups never."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    returned_item = make_inventory_item(db_session, group, "Tuba", number="IN-0013")
    other_item = make_inventory_item(db_session, group, "Flügelhorn", number="IN-0014")
    lend(db_session, group, ITEM_KIND, item.id, holder, due_on=today() + timedelta(days=5))
    lend(db_session, group, SCORE_KIND, score_set.id, holder, due_on=today() + timedelta(days=1))
    back = lend(db_session, group, ITEM_KIND, returned_item.id, holder)
    ctx = GroupContext(
        group, holder, membership_of(db_session, group, holder), all_permission_keys()
    )
    return_loan(db_session, ctx, back)
    other = make_user(db_session, "Otto Anderer")
    add_member(db_session, group, other, Role.MEMBER, extra_roles=())
    lend(db_session, group, ITEM_KIND, other_item.id, other)
    # The same person in a second group, with a loan there
    youth = make_group(db_session, "jugend", account=group.account)
    add_member(db_session, youth, holder, Role.MEMBER, extra_roles=())
    march = make_score_set(db_session, youth, "Jugendmarsch")
    lend(db_session, youth, SCORE_KIND, march.id, holder)
    db_session.commit()

    loans = open_loans_of_member(db_session, group, membership_of(db_session, group, holder))

    assert [entry.label for entry in loans] == ["A-12 Böhmischer Traum", "IN-0012 Tenorhorn"]
    assert [entry.kind.key for entry in loans] == [SCORE_KIND.key, ITEM_KIND.key]
    counts = open_loan_counts(db_session, group)
    assert counts[membership_of(db_session, group, holder).id] == 2
    assert counts[membership_of(db_session, group, other).id] == 1


def test_open_loans_leave_out_modules_the_group_has_off(
    db_session: Session, group: Group, holder: User, score_set: ScoreSet
) -> None:
    """A loan of a switched-off module is neither listed nor counted."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, ITEM_KIND, item.id, holder)
    group.enabled_modules = [key for key in group.enabled_modules if key != "inventar"]
    db_session.commit()

    loans = open_loans_of_member(db_session, group, membership_of(db_session, group, holder))

    assert loans == []
    assert open_loan_counts(db_session, group) == {}


def test_summary_counts_kinds_and_hides_objects_the_viewer_may_not_see(
    db_session: Session, group: Group, holder: User, score_set: ScoreSet
) -> None:
    """Kinds without the permission keep only the number; the phrase names every kind."""
    first = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    second = make_inventory_item(db_session, group, "Uniformjacke", area="clothing", number="U-1")
    lend(db_session, group, SCORE_KIND, score_set.id, holder, due_on=today())
    lend(db_session, group, ITEM_KIND, first.id, holder)
    lend(db_session, group, ITEM_KIND, second.id, holder)
    loans = open_loans_of_member(db_session, group, membership_of(db_session, group, holder))

    summary = summarise_open_loans(loans, lambda kind: kind.key == SCORE_KIND.key)

    assert summary.total == 3
    assert summary.phrase == "1 Notensatz und 2 Gegenstände"
    assert [(entry.kind.key, entry.count, len(entry.loans)) for entry in summary.kinds] == [
        (SCORE_KIND.key, 1, 1),
        (ITEM_KIND.key, 2, 0),
    ]


def test_member_list_marks_members_with_open_loans(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """The list shows the number and leads to the confirmation page instead of a direct post."""
    lend(db_session, group, SCORE_KIND, score_set.id, holder)
    membership = membership_of(db_session, group, holder)
    log_in(client, board, settings)

    page = client.get(MEMBERS).text

    assert "1 noch nicht zurückgegeben" in page
    assert f'href="{MEMBERS}/{membership.id}/remove"' in page


def test_remove_without_confirmation_asks_and_lists_the_open_loans(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """The first post removes nothing and shows the objects with their days."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, SCORE_KIND, score_set.id, holder, due_on=date(2099, 3, 1))
    lend(db_session, group, ITEM_KIND, item.id, holder)
    membership = membership_of(db_session, group, holder)
    log_in(client, board, settings)

    response = client.post(f"{MEMBERS}/{membership.id}/remove")

    assert response.status_code == 200
    question = "Hanna Halter hat noch 1 Notensatz und 1 Gegenstand. Trotzdem entfernen?"
    assert question in response.text
    assert "A-12 Böhmischer Traum" in response.text
    assert "IN-0012 Tenorhorn" in response.text
    assert "zurück bis 01.03.2099" in response.text
    assert 'name="confirm" value="1"' in response.text
    db_session.expire_all()
    assert db_session.get(Membership, membership.id) is not None


def test_confirmed_removal_keeps_the_loans_open_and_says_so(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """With the confirmation the member goes; the loan stays open under the name."""
    loan = lend(db_session, group, SCORE_KIND, score_set.id, holder)
    membership = membership_of(db_session, group, holder)
    log_in(client, board, settings)

    response = client.post(f"{MEMBERS}/{membership.id}/remove", data={"confirm": "1"})

    assert response.status_code == 200
    assert "Hanna Halter entfernt. Noch offen: 1 Notensatz." in response.text
    db_session.expire_all()
    assert db_session.get(Membership, membership.id) is None
    kept = db_session.get(Loan, loan.id)
    assert kept is not None
    assert kept.returned_on is None
    assert kept.recipient_membership_id is None
    assert kept.recipient_name == "Hanna Halter"


def test_remove_without_open_loans_needs_no_confirmation(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
) -> None:
    """A member with nothing of the group is removed right away, as before."""
    membership = membership_of(db_session, group, holder)
    log_in(client, board, settings)

    page = client.get(MEMBERS).text
    response = client.post(f"{MEMBERS}/{membership.id}/remove")

    assert "noch nicht zurückgegeben" not in page
    assert "Mitglied entfernt." in response.text
    db_session.expire_all()
    assert db_session.get(Membership, membership.id) is None


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        ("de", "Welche es sind, sieht nur, wer Gegenstände ausgeben darf."),
        ("en", "Only those who may issue items see which ones they are."),
    ],
)
def test_admin_sees_objects_only_of_kinds_with_loan_right(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    score_set: ScoreSet,
    language: str,
    sentence: str,
) -> None:
    """``gruppe.verwalten`` alone removes, but learns only how many objects of each kind."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, SCORE_KIND, score_set.id, holder)
    lend(db_session, group, ITEM_KIND, item.id, holder)
    admin = member_with(db_session, group, [GROUP_ADMIN, "noten.ausleihen"], "Anna Admin")
    membership = membership_of(db_session, group, holder)
    log_in(client, admin, settings)
    client.cookies.set(LANGUAGE_COOKIE, language)

    page = client.get(f"{MEMBERS}/{membership.id}/remove")

    assert page.status_code == 200
    counted = {"de": "1 Notensatz und 1 Gegenstand", "en": "1 score set and 1 item"}[language]
    assert counted in page.text
    assert "A-12 Böhmischer Traum" in page.text
    assert "IN-0012 Tenorhorn" not in page.text
    # The noun stands in lower case inside the English sentence (#580)
    assert sentence in page.text


def test_board_sees_every_object_on_the_confirmation_page(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """The board holds every permission and so sees the objects of every kind."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, SCORE_KIND, score_set.id, holder)
    lend(db_session, group, ITEM_KIND, item.id, holder)
    membership = membership_of(db_session, group, holder)
    log_in(client, board, settings)

    page = client.get(f"{MEMBERS}/{membership.id}/remove").text

    assert "A-12 Böhmischer Traum" in page
    assert "IN-0012 Tenorhorn" in page
    assert "Welche es sind" not in page


def test_confirmation_page_answers_404_to_outsiders_and_403_without_permission(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
) -> None:
    """Non-members get 404, members without ``gruppe.verwalten`` 403, as on the other routes."""
    membership = membership_of(db_session, group, holder)
    other = make_user(db_session, "Otto Anderer")
    add_member(db_session, group, other, Role.MEMBER, extra_roles=())
    outsider = make_user(db_session, "Fritz Fremd")
    make_group(db_session, "fremd")

    log_in(client, other, settings)
    forbidden = client.get(f"{MEMBERS}/{membership.id}/remove")
    forbidden_post = client.post(f"{MEMBERS}/{membership.id}/remove", data={"confirm": "1"})
    log_in(client, outsider, settings)
    hidden = client.get(f"{MEMBERS}/{membership.id}/remove")

    assert forbidden.status_code == 403
    assert forbidden_post.status_code == 403
    assert hidden.status_code == 404


def test_confirmation_page_of_another_group_is_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
    holder: User,
) -> None:
    """A membership of another group is unknown in the path of this one."""
    youth = make_group(db_session, "jugend", account=group.account)
    stranger = make_user(db_session, "Jana Jung")
    foreign = add_member(db_session, youth, stranger, Role.MEMBER, extra_roles=())
    log_in(client, board, settings)

    assert client.get(f"{MEMBERS}/{foreign.id}/remove").status_code == 404
    assert client.post(f"{MEMBERS}/{foreign.id}/remove", data={"confirm": "1"}).status_code == 404


def test_profile_shows_what_to_give_back_before_leaving(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """A plain member sees own score sets with days, items without ``inventar.eigene`` as number."""
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, SCORE_KIND, score_set.id, holder, due_on=date(2099, 3, 1))
    lend(db_session, group, ITEM_KIND, item.id, holder)
    # Something of another group never shows here
    youth = make_group(db_session, "jugend", account=group.account)
    add_member(db_session, youth, holder, Role.MEMBER, extra_roles=())
    march = make_score_set(db_session, youth, "Jugendmarsch")
    lend(db_session, youth, SCORE_KIND, march.id, holder)
    log_in(client, holder, settings)

    page = client.get("/g/beispiel/profile").text

    assert "Du hast noch 1 Notensatz und 1 Gegenstand von der Gruppe." in page
    assert "A-12 Böhmischer Traum" in page
    assert "zurück bis 01.03.2099" in page
    assert "IN-0012 Tenorhorn" not in page
    assert "Welche es sind, steht auf deinem Ausgabeschein." in page
    assert "Jugendmarsch" not in page
    assert "Trotzdem verlassen" in page


def test_profile_shows_own_items_with_the_permission_of_my_equipment(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
) -> None:
    """With ``inventar.eigene`` the member sees the names of their items; without
    ``noten.lesen`` only the number of score sets, and leaving stays possible."""
    owner = member_with(db_session, group, [OWN], "Erika Eigene")
    item = make_inventory_item(db_session, group, "Tenorhorn", number="IN-0012")
    lend(db_session, group, ITEM_KIND, item.id, owner)
    lend(db_session, group, SCORE_KIND, score_set.id, owner)
    log_in(client, owner, settings)

    page = client.get("/g/beispiel/profile").text
    response = client.post("/g/beispiel/leave")

    assert "IN-0012 Tenorhorn" in page
    assert "A-12 Böhmischer Traum" not in page
    assert "Welche es sind, steht auf deinem Leihschein." in page
    assert "Gib bitte noch 1 Notensatz und 1 Gegenstand zurück." in response.text


def test_loan_of_an_object_the_group_no_longer_finds_shows_the_kind(
    db_session: Session, group: Group, holder: User
) -> None:
    """When ``describe`` no longer finds the object, the entry falls back to the kind's name."""
    membership = membership_of(db_session, group, holder)
    record_loan(
        db_session,
        group_id=group.id,
        kind=SCORE_KIND.key,
        object_id=uuid.uuid4(),
        recipient=holder.display_name,
        membership_id=membership.id,
        issued_on=today(),
    )
    db_session.commit()

    loans = open_loans_of_member(db_session, group, membership)

    assert [(entry.target, entry.label) for entry in loans] == [(None, "Notensatz")]


def test_confirmation_page_keeps_the_owner_checks(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    board: User,
) -> None:
    """The last owner gets 400; an admin without the roles right gets 403 for an owner."""
    board_membership = membership_of(db_session, group, board)
    admin = member_with(db_session, group, [GROUP_ADMIN], "Anna Admin")

    log_in(client, board, settings)
    last_owner = client.get(f"{MEMBERS}/{board_membership.id}/remove")
    log_in(client, admin, settings)
    owner = client.get(f"{MEMBERS}/{board_membership.id}/remove")

    assert last_owner.status_code == 400
    assert owner.status_code == 403


def test_profile_without_open_loans_keeps_the_plain_leave_button(
    client: TestClient, settings: Settings, group: Group, holder: User
) -> None:
    """Without open loans the profile offers leaving as before."""
    log_in(client, holder, settings)

    page = client.get("/g/beispiel/profile").text

    assert "Gruppe verlassen" in page
    assert "Trotzdem verlassen" not in page


def test_leaving_with_open_loans_stays_possible_and_reminds(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    holder: User,
    score_set: ScoreSet,
) -> None:
    """The member leaves; the message names what is still to give back, the loan stays open."""
    loan = lend(db_session, group, SCORE_KIND, score_set.id, holder)
    membership = membership_of(db_session, group, holder)
    log_in(client, holder, settings)

    response = client.post("/g/beispiel/leave")

    assert response.status_code == 200
    assert "Gib bitte noch 1 Notensatz zurück." in response.text
    db_session.expire_all()
    assert db_session.get(Membership, membership.id) is None
    kept = db_session.get(Loan, loan.id)
    assert kept is not None
    assert kept.returned_on is None
