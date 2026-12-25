# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of what other modules hold about a person whose data the card index erases (#1152).

Helper cards, loans of the score archive and of the inventory and birthdays of the committee: what
is found, what blocks, what is cleared, for deleting a person and for erasing one who is due. The
club has two groups; whoever erases works in the first one. All people are invented.
"""

# ruff: noqa: F811
import uuid
from collections.abc import Callable
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import add_member, make_group, make_inventory_item, make_score_set, make_user
from tests.helpers import HTMX, log_in, without_ids
from tests.register_link_helpers import give_area, make_club, make_person
from tests.test_mcp_committee_tools import run
from tests.test_mcp_register import GROUP, keeper_setup
from tests.test_mcp_server import idp, mcp_client  # noqa: F401
from tests.test_register_erasure import LEFT, leave
from tests.test_register_people_api import Env, env  # noqa: F401
from tests.test_stored_text import speaking
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.role_admin import Actor, log_detail
from tutti.groups.roles import BOARD_KEY
from tutti.history.anonymous import DELETED_PERSON
from tutti.loans.erasure import OPEN, RETURNED, UNLINKED
from tutti.loans.service import LoanError, issue_loan, record_loan
from tutti.models import (
    CommitteeBirthday,
    Group,
    InventoryItem,
    Loan,
    Membership,
    ObjectEvent,
    PlanningPerson,
    RecipientKind,
    RegisterPerson,
    Role,
    RoleAuditEntry,
    ScoreSet,
)
from tutti.modules import switch_modules
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOANS
from tutti.modules.mitglieder import erasure, people
from tutti.modules.mitglieder.access import SETUP, WRITE
from tutti.modules.mitglieder.disclosure import collect
from tutti.modules.mitglieder.elsewhere import look
from tutti.modules.mitglieder.history import present_person_event
from tutti.modules.mitglieder.membership_sync import sync_person
from tutti.modules.mitglieder.user_link import attach_user, detach_user, unlink_user
from tutti.modules.organisation import helpers, register_link

BORN = date(1956, 7, 14)
API = "/api/v1/g/beispiel/register"
Go = Callable[..., None]


@pytest.fixture
def club(db_session: Session) -> tuple[Group, Group]:
    """Creates the two groups of the club, with every module the tests need.

    :param db_session: Database session of the test.
    :return: The group of whoever erases, and another one.
    """
    first, second = make_club(db_session, "beispiel", "jugend")
    for group in (first, second):
        switch_modules(db_session, group, {"mitglieder", "inventar", "organisation", "ausschuss"})
    db_session.commit()
    return first, second


def anna(db: Session, group: Group, **fields) -> RegisterPerson:  # noqa: ANN003
    """Creates Erika Muster, born 14.07.1956, who left the club long ago.

    :param db: Database session.
    :param group: A group of the club.
    :param fields: ``user`` for a login.
    :return: The person, due for the erasure.
    """
    person = make_person(db, group.account, "5", "Muster", **fields)
    person.birth_date = BORN
    leave(db, group, person, "Ausgetreten", LEFT)
    return person


def context(db: Session, group: Group, *permissions: str) -> GroupContext:
    """Builds the context of whoever erases.

    :param db: Database session.
    :param group: Their group.
    :param permissions: What they may do besides deleting and erasing.
    :return: The context.
    """
    user = make_user(db, "Mitgliederwart")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    return GroupContext(group, user, membership, frozenset({WRITE, SETUP, *permissions}))


def lend(
    db: Session,
    group: Group,
    person: RegisterPerson,
    *,
    kind: str = "inventar.item",
    returned: bool = True,
    membership: Membership | None = None,
    contact: str | None = None,
) -> Loan:
    """Lends something of a group to a person, long ago.

    :param db: Database session.
    :param group: The lending group.
    :param person: The person.
    :param kind: Kind of the object.
    :param returned: Whether it came back.
    :param membership: Lent to them as a member instead of as a person of the card index.
    :param contact: Contact written on the loan.
    :return: The loan, with its events.
    """
    thing = (
        make_inventory_item(db, group, "Tuba")
        if kind == "inventar.item"
        else make_score_set(db, group)
    )
    loan = record_loan(
        db,
        group_id=group.id,
        kind=kind,
        object_id=thing.id,
        recipient="Erika Muster",
        membership_id=membership.id if membership else None,
        register_person_id=None if membership else person.id,
        issued_on=date(2023, 1, 5),
        returned_on=date(2023, 6, 1) if returned else None,
        contact=contact,
    )
    db.commit()
    return loan


def card(db: Session, group: Group, person: RegisterPerson | None, **fields) -> PlanningPerson:  # noqa: ANN003
    """Creates a helper card with phone, email and note.

    :param db: Database session.
    :param group: The group of the card.
    :param person: The person of the card index it is linked to, if any.
    :param fields: More columns.
    :return: The card.
    """
    made = PlanningPerson(
        group_id=group.id,
        first_name="Erika",
        last_name="Muster",
        phone="0151 555",
        email="erika@beispiel.example",
        note="Kann Theke",
        register_person_id=person.id if person else None,
        **fields,
    )
    db.add(made)
    db.commit()
    return made


@pytest.fixture
def go(db_session: Session, settings: Settings) -> Go:
    """Gives the way a person goes, committed.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: Function with the context, the person, how (``delete``, or erased with ``chronicle``
        or without, ``erase``) and the findings to delete altogether.
    """

    def run_it(ctx: GroupContext, person: RegisterPerson, how: str, *remove: str) -> None:
        """Deletes or erases, see above."""
        if how == "delete":
            people.delete_person(db_session, ctx, person, settings, remove)
        else:
            erasure.set_retention(db_session, person.account_id, 24, None, how == "chronicle")
            erasure.erase_person(db_session, ctx, person, settings, remove)
        db_session.commit()
        db_session.expire_all()

    return run_it


WAYS = pytest.mark.parametrize("how", ["delete", "chronicle", "erase"])


@WAYS
def test_a_helper_card_keeps_only_the_name(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str
) -> None:
    """Phone, email and note go in every group of the club, and the sync hands the card out."""
    group, other = club
    person = anna(db_session, group)
    cards = [card(db_session, each, person) for each in club]
    stranger = card(db_session, group, None)
    before = [each.change_seq for each in cards]

    go(context(db_session, group), person, how)

    for made, seq in zip(cards, before, strict=True):
        assert (made.first_name, made.last_name) == ("Erika", "Muster")
        assert (made.phone, made.email, made.note) == (None, None, None)
        assert made.change_seq > seq
    assert stranger.phone == "0151 555", "the same name alone does not make it their card"


@WAYS
def test_a_helper_card_goes_altogether_on_request(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str
) -> None:
    """With the box ticked the card is deleted; an unknown box is refused."""
    group, _other = club
    person = anna(db_session, group)
    made = card(db_session, group, person).id
    ctx = context(db_session, group)

    with pytest.raises(people.RegisterPersonError) as caught:
        go(ctx, person, how, "loans_returned")
    assert caught.value.status == 422
    db_session.rollback()
    go(ctx, person, how, "helpers")

    assert db_session.get(PlanningPerson, made) is None


@WAYS
@pytest.mark.parametrize("kind", ["inventar.item", "noten.score_set"])
def test_an_open_loan_holds_everything_up(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str, kind: str
) -> None:
    """Something still out, also from another group, blocks; nothing is changed until it is back."""
    group, other = club
    person = anna(db_session, group)
    loan = lend(db_session, other, person, kind=kind, returned=False)
    made = card(db_session, group, person)
    ctx = context(db_session, group)

    with pytest.raises(people.RegisterPersonError) as caught:
        go(ctx, person, how)
    module = "Inventar" if kind == "inventar.item" else "Noten"
    assert caught.value.status == 409
    assert f"1 offene Ausleihe ({module})" in str(caught.value)
    assert "als verloren ausgebucht" in str(caught.value)
    assert "Tuba" not in str(caught.value), "without the right to lend nobody learns what it is"
    db_session.rollback()
    db_session.expire_all()
    assert person.erased_on is None
    assert (made.phone, loan.recipient_name) == ("0151 555", "Erika Muster")

    loan.returned_on = date(2026, 1, 1)
    db_session.commit()
    go(ctx, person, how)
    assert (loan.recipient_name, loan.recipient_contact) == (DELETED_PERSON, None)


@WAYS
@pytest.mark.parametrize("kind", ["inventar.item", "noten.score_set"])
def test_a_returned_loan_loses_name_and_contact(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str, kind: str
) -> None:
    """The loan and the history of the object stay, the person does not; others keep their name."""
    group, other = club
    person = anna(db_session, group)
    loan = lend(db_session, other, person, kind=kind, contact="0151 555")
    somebody = lend(db_session, other, make_person(db_session, group.account, "6"), kind=kind)
    seq = other.change_seq

    go(context(db_session, group), person, how)

    assert (loan.recipient_name, loan.recipient_contact) == (DELETED_PERSON, None)
    assert (loan.recipient_register_person_id, loan.recipient_membership_id) == (None, None)
    assert loan.issued_on == date(2023, 1, 5)
    assert somebody.recipient_name == "Erika Muster"
    assert other.change_seq > seq, "the app fetches the object again"
    events = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == loan.object_id)
    ).all()
    assert {each.event for each in events} >= {"loaned", "returned"}
    assert "Muster" not in str([each.data for each in events])
    assert "0151" not in without_ids(str([each.data for each in events]))


@pytest.mark.parametrize("returned", [True, False])
def test_a_loan_of_somebody_who_left_the_group_is_still_theirs(
    db_session: Session, club: tuple[Group, Group], go: Go, returned: bool
) -> None:
    """Members borrow with their login; leaving the group does not make the loan forget them."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    loan = lend(db_session, group, person, membership=membership, returned=returned)
    ctx = context(db_session, group)
    assert [each.found.key for each in look(db_session, ctx, person)] == [
        RETURNED if returned else OPEN
    ]

    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()

    assert (loan.recipient_membership_id, loan.recipient_register_person_id) == (None, person.id)
    if returned:
        go(ctx, person, "chronicle")
        assert loan.recipient_name == DELETED_PERSON
    else:
        with pytest.raises(people.RegisterPersonError, match="1 offene Ausleihe"):
            go(ctx, person, "chronicle")


@pytest.mark.parametrize("by_register", [True, False], ids=["register", "by-hand"])
@pytest.mark.parametrize("returned", [True, False], ids=["returned", "open"])
def test_a_loan_stays_theirs_when_the_login_is_cut(
    db_session: Session, club: tuple[Group, Group], go: Go, returned: bool, by_register: bool
) -> None:
    """Whether the membership ends with the link or the board made it by hand and it stays."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    if by_register:
        give_area(db_session, person, group, date(2020, 1, 1))
        sync_person(db_session, person)
        membership = db_session.scalars(select(Membership).filter_by(user_id=user.id)).one()
    else:
        membership = add_member(db_session, group, user)
    loan = lend(db_session, group, person, membership=membership, returned=returned)
    made = card(db_session, group, None, membership_id=membership.id)
    ctx = context(db_session, group)

    detach_user(db_session, person, Actor.of(ctx.user), group)
    db_session.commit()
    db_session.expire_all()

    assert (loan.recipient_membership_id is None) is by_register
    assert loan.recipient_register_person_id == person.id
    if not returned:
        with pytest.raises(people.RegisterPersonError, match="1 offene Ausleihe"):
            go(ctx, person, "chronicle")
        return
    go(ctx, person, "chronicle")
    assert (loan.recipient_name, loan.recipient_membership_id) == (DELETED_PERSON, None)
    assert (made.phone, made.email, made.note) == (None, None, None)


def test_a_login_linked_to_the_right_person_takes_its_things_along(
    db_session: Session, club: tuple[Group, Group]
) -> None:
    """After a wrong link was corrected, loans and the card belong to the right person only."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    wrong = make_person(db_session, group.account, "7", "Falsch", user=user)
    right = make_person(db_session, group.account, "8", "Muster")
    membership = add_member(db_session, group, user)
    loan = lend(db_session, group, wrong, membership=membership)
    card(db_session, group, None, membership_id=membership.id)
    ctx = context(db_session, group)

    detach_user(db_session, wrong, Actor.of(ctx.user), group)
    attach_user(db_session, right, user, Actor.of(ctx.user), group)
    db_session.commit()
    db_session.expire_all()

    assert loan.recipient_register_person_id is None, "the membership tells it again"
    assert look(db_session, ctx, wrong) == []
    assert [each.found.key for each in look(db_session, ctx, right)] == [RETURNED, "helpers"]


@pytest.mark.parametrize("returned", [True, False], ids=["returned", "open"])
def test_a_member_taken_into_the_card_index_keeps_their_own_things(
    db_session: Session, club: tuple[Group, Group], go: Go, returned: bool
) -> None:
    """A wrong link was cut, then the group of the member switches the card index on."""
    group, other = club
    switch_modules(db_session, other, {"inventar", "organisation"})
    login = make_user(db_session, "Lara Echt")
    wrong = anna(db_session, group, user=login)
    membership = add_member(db_session, other, login)
    loan = lend(db_session, other, wrong, membership=membership, returned=returned)
    made = card(db_session, other, None, membership_id=membership.id)
    ctx = context(db_session, group)
    detach_user(db_session, wrong, Actor.of(ctx.user), group)
    db_session.commit()
    assert [each.found.count for each in look(db_session, ctx, wrong)] == [1, 1]

    switch_modules(db_session, other, {"inventar", "organisation", "mitglieder"})
    db_session.commit()
    db_session.expire_all()

    lara = db_session.scalars(select(RegisterPerson).filter_by(user_id=login.id)).one()
    assert look(db_session, ctx, wrong) == []
    _person, found = collect(db_session, group, wrong.id, lambda _permission: True)
    assert not {section.key for section in found} & {"helpers", "loans"}
    go(ctx, wrong, "delete")
    assert (loan.recipient_name, made.phone, made.note) == (
        "Erika Muster",
        "0151 555",
        "Kann Theke",
    )
    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()
    assert loan.recipient_register_person_id == made.former_register_person_id == lara.id


@pytest.mark.parametrize("by_register", [True, False], ids=["register", "by-hand"])
def test_a_wrong_link_leaves_nothing_behind(
    db_session: Session, club: tuple[Group, Group], go: Go, by_register: bool
) -> None:
    """Whoever cuts a login says that it never was this person: the things are somebody else's."""
    group, _other = club
    login = make_user(db_session, "Lara Echt")
    wrong = anna(db_session, group, user=login)
    if by_register:
        give_area(db_session, wrong, group, date(2020, 1, 1))
        sync_person(db_session, wrong)
        membership = db_session.scalars(select(Membership).filter_by(user_id=login.id)).one()
    else:
        membership = add_member(db_session, group, login)
    loan = lend(db_session, group, wrong, membership=membership, returned=False)
    loan.recipient_name = "Lara Echt"
    made = card(db_session, group, None, membership_id=membership.id)
    ctx = context(db_session, group)

    unlink_user(db_session, ctx, wrong, wrong_link=True)
    db_session.commit()
    db_session.expire_all()

    assert (loan.recipient_register_person_id, made.former_register_person_id) == (None, None)
    assert look(db_session, ctx, wrong) == []
    go(ctx, wrong, "delete")
    assert (loan.recipient_name, made.phone) == ("Lara Echt", "0151 555")


@WAYS
@pytest.mark.parametrize("second", [True, False], ids=["two-cards", "one-card"])
def test_the_card_of_a_former_member_is_still_theirs(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str, second: bool
) -> None:
    """The card shows what is stored on it as before, and is found also next to a linked one."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    made = [card(db_session, group, None, membership_id=membership.id)]
    if second:
        made.append(card(db_session, group, person))

    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()

    row = helpers.person_row(db_session, group, made[0])
    assert (row.register, row.phone, row.name) == (None, "0151 555", "Erika Muster")
    assert made[0].register_person_id is None
    ctx = context(db_session, group)
    assert [each.found.count for each in look(db_session, ctx, person)] == [len(made)]
    go(ctx, person, how)
    assert [(each.last_name, each.phone, each.note) for each in made] == [
        ("Muster", None, None)
    ] * len(made)


def test_a_card_given_to_somebody_else_leaves_the_former_member(
    db_session: Session, club: tuple[Group, Group]
) -> None:
    """Whoever links the card to a person of the card index by hand decides whose it is."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    made = card(db_session, group, None, membership_id=membership.id)
    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()
    daughter = make_person(db_session, group.account, "12", "Tochter")

    register_link.link(db_session, group, made, daughter.id)
    db_session.commit()

    ctx = context(db_session, group)
    assert look(db_session, ctx, person) == []
    assert [each.found.key for each in look(db_session, ctx, daughter)] == ["helpers"]


@pytest.mark.parametrize("left", [True, False], ids=["left", "member"])
def test_the_information_file_names_card_and_loans_of_a_member(
    db_session: Session, club: tuple[Group, Group], left: bool
) -> None:
    """Whatever would be cleared is in the information as well, also without a direct link."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    lend(db_session, group, person, membership=membership)
    card(db_session, group, None, membership_id=membership.id)
    if left:
        db_session.delete(membership)
        db_session.commit()
        db_session.expire_all()

    _person, found = collect(db_session, group, person.id, lambda _permission: True)

    sections = {section.key: section.rows for section in found}
    assert ("phone", "Telefon", "0151 555") in sections["helpers"][0]
    assert len(sections["loans"]) == 1


@WAYS
def test_loans_with_only_the_name_are_named_but_not_changed(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str
) -> None:
    """A typed name may be a namesake: a hint that holds nothing up, entries with the right."""
    group, other = club
    person = anna(db_session, group)
    owner = make_user(db_session, "Xaver Fremd")
    foreign = make_group(db_session, "fremd", account=create_account(db_session, "Fremd", [owner]))
    loans = [lend(db_session, group, person, returned=False), lend(db_session, other, person)]
    loans.append(lend(db_session, foreign, make_person(db_session, foreign.account, "1")))
    for loan, name in zip(loans, ("erika muster", "Erika Muster", "Erika Muster"), strict=True):
        loan.recipient_kind = RecipientKind.TEXT
        loan.recipient_register_person_id = None
        loan.recipient_name = name
    another = lend(db_session, group, person, returned=False)
    another.recipient_register_person_id = None
    another.recipient_name = "Erika Mustermann"
    db_session.commit()

    blind = look(db_session, context(db_session, group), person)
    assert [(each.found.key, each.found.count, each.found.blocks) for each in blind] == [
        (UNLINKED, 2, False)
    ]
    assert "nicht automatisch geändert" in blind[0].found.effect
    assert blind[0].found.details == ()
    ctx = context(db_session, group, "inventar.ausgeben")
    assert "Tuba" in look(db_session, ctx, person)[0].found.details[0]
    person_id = person.id

    go(ctx, person, how)

    assert [loan.recipient_name for loan in loans[:2]] == ["erika muster", "Erika Muster"]
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == person_id, ObjectEvent.event.in_(("erased", "deleted"))
        )
    ).one()
    assert "elsewhere" not in event.data, "nothing was cleared"


@pytest.mark.parametrize("left", [True, False], ids=["left", "member"])
@pytest.mark.parametrize("kind", ["inventar.item", "noten.score_set"])
def test_the_history_of_a_deleted_thing_forgets_a_member(
    db_session: Session, club: tuple[Group, Group], go: Go, kind: str, left: bool
) -> None:
    """The loan went with the thing, only its events still name who had it."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    loan = lend(db_session, group, person, kind=kind, membership=membership)
    thing_id = loan.object_id
    if left:
        db_session.delete(membership)
        db_session.commit()
    db_session.delete(
        db_session.get_one(InventoryItem if kind == "inventar.item" else ScoreSet, thing_id)
    )
    db_session.commit()
    events = select(ObjectEvent).where(ObjectEvent.object_id == thing_id)
    assert "Erika Muster" in str([each.data for each in db_session.scalars(events)])

    go(context(db_session, group), person, "chronicle")

    stored = str([each.data for each in db_session.scalars(events)])
    assert "Muster" not in stored and str(person.id) not in stored
    assert DELETED_PERSON in stored


@pytest.mark.parametrize("by_name", [True, False], ids=["name", "id"])
def test_nothing_is_lent_to_somebody_whose_data_were_erased(
    db_session: Session, club: tuple[Group, Group], go: Go, by_name: bool
) -> None:
    """The name in the chronicle no longer makes somebody a recipient of the card index."""
    group, _other = club
    person = anna(db_session, group)
    ctx = context(db_session, group, "inventar.ausgeben", "mitglieder.lesen")
    go(ctx, person, "chronicle")
    thing = make_inventory_item(db_session, group, "Tuba").id

    if by_name:
        loan = issue_loan(db_session, ctx, ITEM_LOANS, thing, recipient="Erika Muster")
        assert loan.recipient_kind == RecipientKind.TEXT
        assert loan.recipient_register_person_id is None
        return
    with pytest.raises(LoanError, match="Mitgliederkartei"):
        issue_loan(db_session, ctx, ITEM_LOANS, thing, recipient="", register_person_id=person.id)


@pytest.mark.parametrize("returned", [True, False])
def test_an_erased_person_did_not_leave_the_group(
    client: TestClient,
    db_session: Session,
    club: tuple[Group, Group],
    settings: Settings,
    go: Go,
    returned: bool,
) -> None:
    """Next to "Gelöschte Person" the list has no badge, a member who left keeps it."""
    group, _other = club
    user = make_user(db_session, "Erika Muster")
    person = anna(db_session, group, user=user)
    membership = add_member(db_session, group, user)
    lend(db_session, group, person, membership=membership, returned=returned)
    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()
    if returned:
        go(context(db_session, group), person, "chronicle")
    keeper = make_user(db_session, "Ina Inventar")
    add_member(db_session, group, keeper, Role.MEMBER, extra_roles=("inventar",))
    log_in(client, keeper, settings)

    shown = client.get("/g/beispiel/loans", params={"returned": returned}).text

    assert ("Gelöschte Person" in shown) is returned
    assert ("nicht mehr in der Gruppe" in shown) is not returned


@WAYS
def test_a_birthday_goes_when_name_and_day_match(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str
) -> None:
    """Only the entry of the person goes, in every group of the club."""
    group, other = club
    person = anna(db_session, group)
    theirs = [
        CommitteeBirthday(group_id=group.id, name="Erika Muster", day=date(2026, 7, 14), age=70),
        CommitteeBirthday(group_id=other.id, name="erika muster", day=date(2026, 7, 14)),
    ]
    others = [
        CommitteeBirthday(group_id=group.id, name="Erika Muster", day=date(2026, 7, 15)),
        CommitteeBirthday(group_id=group.id, name="Erich Muster", day=date(2026, 7, 14)),
    ]
    db_session.add_all([*theirs, *others])
    db_session.commit()
    kept = {each.id for each in others}

    go(context(db_session, group), person, how)

    assert set(db_session.scalars(select(CommitteeBirthday.id))) == kept


def test_the_findings_name_entries_only_with_the_right(
    db_session: Session, club: tuple[Group, Group]
) -> None:
    """Without the right in the other module there is a number; other groups' entries never show."""
    group, other = club
    person = anna(db_session, group)
    lend(db_session, group, person, returned=False)
    lend(db_session, other, person, returned=False)
    lend(db_session, group, person, kind="noten.score_set")
    card(db_session, group, person)
    db_session.add(CommitteeBirthday(group_id=group.id, name="Erika Muster", day=date(2026, 7, 14)))
    db_session.commit()

    blind = look(db_session, context(db_session, group), person)
    assert [(each.module, each.label, each.found.blocks) for each in blind] == [
        ("noten", "1 zurückgegebene Ausleihe", False),
        ("inventar", "2 offene Ausleihen", True),
        ("organisation", "1 Helferkarte", False),
        ("ausschuss", "1 Geburtstag", False),
    ]
    assert not any(each.found.details for each in blind)

    may = ("inventar.ausgeben", "noten.ausleihen", "organisation.helfer", "ausschuss.lesen")
    seen = {
        each.module: each.found.details
        for each in look(db_session, context(db_session, group, *may), person)
    }
    assert "Tuba" in seen["inventar"][0] and "05.01.2023" in seen["inventar"][0]
    assert seen["inventar"][1:] == ("und 1 weitere",)
    assert "Böhmischer Traum" in seen["noten"][0]
    assert seen["organisation"] == ("Erika Muster: Telefon, E-Mail, Notiz",)
    assert seen["ausschuss"] == ("Erika Muster, 14.07.2026",)


def test_a_module_switched_off_is_cleared_as_well(
    db_session: Session, club: tuple[Group, Group], go: Go
) -> None:
    """Switching a module off keeps its data, so they have to go all the same."""
    group, _other = club
    person = anna(db_session, group)
    loan, made = lend(db_session, group, person, returned=False), card(db_session, group, person)
    switch_modules(db_session, group, {"mitglieder"})
    db_session.commit()
    ctx = context(db_session, group)

    with pytest.raises(people.RegisterPersonError, match="Modul ausgeschaltet"):
        go(ctx, person, "delete")
    db_session.rollback()
    loan.returned_on = date(2026, 1, 1)
    db_session.commit()
    go(ctx, person, "delete")

    assert (loan.recipient_name, made.phone) == (DELETED_PERSON, None)


@WAYS
@pytest.mark.parametrize("wrong", [True, False], ids=["wrong", "left"])
def test_the_word_that_a_link_was_wrong_outlives_the_person(
    db_session: Session, club: tuple[Group, Group], go: Go, how: str, wrong: bool
) -> None:
    """History and audit log tell why an open loan of the login did not block the erasure."""
    group, _other = club
    person = anna(db_session, group, user=make_user(db_session, "Lara Echt"))
    person_id, ctx = person.id, context(db_session, group)

    unlink_user(db_session, ctx, person, wrong_link=wrong)
    db_session.commit()
    go(ctx, person, how)

    told = [
        event.data.get("wrong_link")
        for event in db_session.scalars(select(ObjectEvent).filter_by(object_id=person_id))
        if "login" in event.data
    ]
    assert told == [[False, True] if wrong else None]
    if wrong:
        event = {"wrong_link": [False, True]}
        for language, yes in (("de", "ja"), ("en", "yes")):
            shown = speaking(language, lambda: present_person_event("updated", event))
            assert shown["wrong_link"] == ["", yes]
    entry = db_session.scalars(select(RoleAuditEntry).filter_by(action="register.unlink")).one()
    assert speaking("de", lambda: log_detail(entry)) == (
        "Die Verknüpfung war falsch" if wrong else ""
    )
    assert speaking("en", lambda: log_detail(entry)) == ("The link was wrong" if wrong else "")


def test_the_history_of_the_person_keeps_the_numbers(
    db_session: Session, club: tuple[Group, Group], go: Go
) -> None:
    """The event of the erasure tells how much was cleared, without a name or a thing."""
    group, _other = club
    person = anna(db_session, group)
    lend(db_session, group, person)
    card(db_session, group, person)
    person_id = person.id

    go(context(db_session, group), person, "chronicle")

    event = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == person_id, ObjectEvent.event == "erased")
    ).one()
    assert event.data["elsewhere"] == {"inventar.loans_returned": 1, "organisation.helpers": 1}


def test_the_api_tells_and_does_it(env: Env) -> None:
    """The check names the findings; DELETE refuses with ``in_use``, then takes the card along."""
    person = env.person("1", "Anna", "Beispiel")
    made = card(env.db, env.group, person).id
    loan = lend(env.db, env.group, person, returned=False)
    url = f"{API}/people/{person.id}"

    found = env.client.get(f"{url}/erasure", headers=env.headers).json()
    assert found["blocked"] is True
    assert [each["key"] for each in found["findings"]] == ["loans_open", "helpers"]
    assert [each["removable"] for each in found["findings"]] == [False, True]
    refused = env.client.delete(url, headers=env.headers)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "in_use"

    loan.returned_on = date(2026, 1, 1)
    env.db.commit()
    assert env.client.get(f"{url}/erasure", headers=env.headers).json()["blocked"] is False
    unknown = env.client.delete(f"{url}?remove=alles", headers=env.headers)
    assert unknown.status_code == 422
    assert env.client.delete(f"{url}?remove=helpers", headers=env.headers).status_code == 204
    env.db.expire_all()
    assert env.db.get(PlanningPerson, made) is None
    assert loan.recipient_name == DELETED_PERSON
    listed = env.client.get(f"{url}/erasure", headers=env.headers)
    assert listed.status_code == 404


def test_the_api_erases_who_is_due_with_the_card(env: Env) -> None:
    """The board erases somebody whose period is over and has the helper card deleted."""
    person = env.person("1", "Anna", "Beispiel")
    leave(env.db, env.group, person, "Ausgetreten", LEFT)
    made = card(env.db, env.group, person).id
    env.give(BOARD_KEY)

    assert env.client.get(f"{API}/people/{person.id}/erasure", headers=env.headers).is_success
    url = f"{API}/privacy/{person.id}/erase"
    assert env.client.post(f"{url}?remove=helpers", headers=env.headers).status_code == 204
    env.db.expire_all()
    assert person.erased_on is not None
    assert env.db.get(PlanningPerson, made) is None


def test_the_check_needs_a_right_and_the_own_club(env: Env) -> None:
    """Reading the card index is not enough; people of another club and unknown ones are 404."""
    person = env.person("1", "Anna", "Beispiel")
    foreign = make_person(env.db, env.foreign.account, "9", "Fremd")
    env.db.commit()
    for person_id in (foreign.id, uuid.uuid4()):
        answer = env.client.get(f"{API}/people/{person_id}/erasure", headers=env.headers)
        assert answer.status_code == 404
    env.give(None)
    assert env.client.get(f"{API}/people/{person.id}/erasure", headers=env.headers).status_code in (
        403,
        404,
    )


def test_the_dialog_of_the_sheet(
    client: TestClient, db_session: Session, club: tuple[Group, Group], settings: Settings
) -> None:
    """It loads the findings when it opens; an open loan leaves no button to delete."""
    group, _other = club
    keeper = make_user(db_session, "Mia Wart")
    add_member(db_session, group, keeper, Role.MEMBER, extra_roles=("mitglieder",))
    person = anna(db_session, group)
    made = card(db_session, group, person).id
    loan = lend(db_session, group, person, returned=False)
    log_in(client, keeper, settings)
    base = f"/g/beispiel/register/people/{person.id}"

    page = client.get(base).text
    assert f'hx-get="{base}/erasure"' in page
    blocked = client.get(f"{base}/erasure").text
    assert "Löschen geht noch nicht." in blocked and "1 offene Ausleihe" in blocked
    assert 'type="submit"' not in blocked and 'name="remove"' not in blocked
    assert "Tuba" not in blocked, "the keeper may not lend"

    loan.returned_on = date(2026, 1, 1)
    db_session.commit()
    ready = client.get(f"{base}/erasure").text
    assert 'type="submit"' in ready and 'name="remove" value="helpers"' in ready
    sent = client.post(f"{base}/delete", data={"remove": "helpers"}, follow_redirects=False)
    assert sent.headers["location"] == "/g/beispiel/register/people"
    db_session.expire_all()
    assert db_session.get(PlanningPerson, made) is None


def test_the_dialog_of_the_privacy_page(
    client: TestClient, db_session: Session, club: tuple[Group, Group], settings: Settings
) -> None:
    """The board sees the same before it erases; without the right 403, a foreign person 404."""
    group, _other = club
    board = make_user(db_session, "Bea Vorstand")
    add_member(db_session, group, board, Role.MEMBER, extra_roles=(BOARD_KEY,))
    person = anna(db_session, group)
    lend(db_session, group, person)
    log_in(client, board, settings)
    base = "/g/beispiel/register/privacy"

    assert f'hx-get="{base}/{person.id}/erasure"' in client.get(base).text
    shown = client.get(f"{base}/{person.id}/erasure").text
    assert "1 zurückgegebene Ausleihe" in shown and "Daten löschen" in shown
    assert client.get(f"{base}/{uuid.uuid4()}/erasure").status_code == 404
    sent = client.post(f"{base}/{person.id}/erase", follow_redirects=False)
    assert sent.status_code == 303
    db_session.expire_all()
    assert person.erased_on is not None
    sheet = client.get(f"/g/beispiel/register/people/{person.id}/history", headers=HTMX).text
    assert "Inventar: 1 zurückgegebene Ausleihe" in sheet

    reader = make_user(db_session, "Lena Leser")
    add_member(db_session, group, reader, Role.MEMBER, extra_roles=())
    log_in(client, reader, settings)
    assert client.get(f"{base}/{person.id}/erasure").status_code == 403


def test_the_assistant_tells_but_does_not_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tool names what would be touched and changes nothing."""
    keeper_setup(db_session)
    group = db_session.scalars(select(Group)).one()
    person = make_person(db_session, group.account, "9", "Muster")
    made = card(db_session, group, person)
    with mcp_client(app, settings, db_session, idp) as client:
        told = run(
            client, idp, "check_register_person_erasure", {**GROUP, "person_id": str(person.id)}
        )
    assert told["blocked"] is False
    assert [each["label"] for each in told["findings"]] == ["1 Helferkarte"]
    db_session.expire_all()
    assert made.phone == "0151 555"
