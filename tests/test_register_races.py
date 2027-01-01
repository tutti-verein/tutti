# SPDX-License-Identifier: AGPL-3.0-or-later
"""The card index and the pages of the groups at the same moment (#1213).

Whoever changes an area, a function or the login of a person changes the memberships of several
groups. Those groups come first and by id, then the rows of the card index, like everywhere
(``change_seq.py``). Every test lets a request of the card index run into somebody who holds a
group already and then goes on to the next group and to the card index. All people are invented.
"""

import itertools
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import select, text
from sqlalchemy import update as update_rows
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import ObjectDeletedError

from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_user,
)
from tests.race_helpers import race
from tests.register_link_helpers import area_of, give_area, make_person
from tests.test_races import factory  # noqa: F401 - fixture with sessions that really commit
from tutti.access import GroupContext, load_group_context
from tutti.auth.oidc import sign_in
from tutti.change_seq import lock_groups, lock_groups_needed
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.account_deletion import delete_account
from tutti.groups.account_lock import lock_for_move
from tutti.groups.accounts import create_account, move_group
from tutti.groups.role_admin import lock_group
from tutti.groups.roles import standard_role
from tutti.history.service import record_event
from tutti.loans.service import LoanError, issue_loan, record_loan
from tutti.models import (
    Account,
    AccountState,
    Group,
    ListColumnKind,
    Loan,
    Membership,
    MembershipSource,
    ObjectEvent,
    PlanningPerson,
    QuotaMetric,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterPersonFee,
    RegisterValue,
    Role,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOANS
from tutti.modules.mitglieder import erasure, fees, membership_sync, own_lists, people, periods
from tutti.modules.mitglieder.access_links import claim_link, create_link
from tutti.modules.mitglieder.events import next_change
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.membership_sync import (
    adopt_group_members,
    lock_groups_of_people,
    sync_account,
)
from tutti.modules.mitglieder.register import ensure_non_member_statuses
from tutti.modules.mitglieder.sync_worker import run_round
from tutti.modules.mitglieder.user_link import link_user, unlink_user
from tutti.modules.mitglieder.values import update_value
from tutti.modules.noten.loans import LOAN_KIND as SCORE_LOANS
from tutti.quotas.usage import lock_counter

# ruff: noqa: F811 - the fixture is a parameter of the tests

# One worker for all of them, they share the migrated template with ``test_races.py``
pytestmark = pytest.mark.xdist_group("races")


@dataclass
class Club:
    """Ids of a club with two groups, for sessions of their own.

    Anna belongs to both groups and has a function with a role of the lower one, Bert belongs to
    the lower one. Carl has the areas and the function of Anna, but no login yet.
    """

    account: uuid.UUID
    lower: uuid.UUID
    upper: uuid.UUID
    keeper: uuid.UUID
    anna: uuid.UUID
    bert: uuid.UUID
    carl: uuid.UUID
    login: uuid.UUID
    function: uuid.UUID
    other_area: uuid.UUID

    def context(self, db: Session) -> GroupContext:
        """Loads the context of the keeper, who has every right in both groups.

        :param db: Session of the request.
        :return: The context, in the upper group.
        """
        return load_group_context("upper", db.get_one(User, self.keeper), db)

    def person(self, db: Session, person_id: uuid.UUID) -> RegisterPerson:
        """Loads a person as a request of its own does.

        :param db: Session of the request.
        :param person_id: The person.
        :return: The person.
        """
        return db.get_one(RegisterPerson, person_id)

    def area(self, db: Session, group_id: uuid.UUID) -> RegisterValue:
        """Loads the area of a group.

        :param db: Session of the request.
        :param group_id: The group.
        :return: The value.
        """
        return area_of(db, db.get_one(Group, group_id))

    def period(self, db: Session, group_id: uuid.UUID) -> RegisterAreaPeriod:
        """Loads the time Anna belongs to a group.

        :param db: Session of the request.
        :param group_id: The group.
        :return: The period.
        """
        return db.scalars(
            select(RegisterAreaPeriod).filter_by(
                person_id=self.anna, value_id=self.area(db, group_id).id
            )
        ).one()

    def go_on(self, db: Session) -> None:
        """Goes on as a page that holds the lower group: the upper one, then the card index.

        :param db: Session of the request.
        """
        lock_groups(db, [self.upper])
        next_change(db.connection(), self.account)

    def members(self, db: Session, group_id: uuid.UUID) -> set[str]:
        """Names whom the card index made a member.

        :param db: Session for looking.
        :param group_id: The group.
        :return: The names of the logins.
        """
        return set(
            db.scalars(
                select(User.display_name)
                .join(Membership, Membership.user_id == User.id)
                .where(
                    Membership.group_id == group_id,
                    Membership.source == MembershipSource.REGISTER,
                )
            )
        )


@pytest.fixture
def club(factory: sessionmaker) -> Club:
    """Creates the club; the memberships follow the card index already.

    :param factory: Sessions that really commit.
    :return: The ids.
    """
    with factory() as db:
        keeper = make_user(db, "Mitgliederwart")
        groups = [make_group(db, "eins")]
        groups.append(make_group(db, "zwei", account=groups[0].account))
        lower, upper = sorted(groups, key=lambda group: group.id)
        lower.slug, upper.slug = "lower", "upper"
        for group in groups:
            switch_modules(db, group, {"mitglieder", "organisation"})
            add_member(db, group, keeper, Role.EDITOR)
        account = lower.account
        ensure_non_member_statuses(db, account)
        function = RegisterValue(
            account_id=account.id,
            kind=ValueKind.FUNCTION,
            name="Jugendleitung",
            role_id=standard_role(db, lower.id, Role.EDITOR).id,
        )
        other_area = RegisterValue(account_id=account.id, kind=ValueKind.AREA, name="Ohne Gruppe")
        db.add_all([function, other_area])
        db.flush()
        since = today() - timedelta(days=100)
        found = {}
        for number, name in enumerate(["Anna", "Bert", "Carl"], start=1):
            user = make_user(db, name)
            person = make_person(
                db, account, str(number), name, user=user if name != "Carl" else None
            )
            found[name] = person.id
            give_area(db, person, lower, since)
            if name != "Bert":
                give_area(db, person, upper, since)
                db.add(
                    RegisterFunctionPeriod(
                        person_id=person.id, value_id=function.id, valid_from=since
                    )
                )
        db.flush()
        sync_account(db, account)
        # Members of the shift plans, whose groups number it when one of them leaves
        for membership in db.scalars(select(Membership)):
            db.add(
                PlanningPerson(
                    group_id=membership.group_id,
                    last_name=membership.user.display_name,
                    membership_id=membership.id,
                )
            )
        db.commit()
        return Club(
            account=account.id,
            lower=lower.id,
            upper=upper.id,
            keeper=keeper.id,
            anna=found["Anna"],
            bert=found["Bert"],
            carl=found["Carl"],
            login=user.id,
            function=function.id,
            other_area=other_area.id,
        )


def leaving(db: Session, club: Club) -> uuid.UUID:
    """Finds the status of somebody who left.

    :param db: Database session.
    :param club: The club.
    :return: Id of the value.
    """
    return db.scalars(
        select(RegisterValue.id).filter_by(
            account_id=club.account, kind=ValueKind.STATUS, name="Ausgetreten"
        )
    ).one()


def add(db: Session, club: Club, settings: Settings) -> None:
    """Gives Anna the function once more, for a time that begins later."""
    person, start = club.person(db, club.anna), today() + timedelta(days=30)
    periods.add_period(
        db, club.context(db), person, "functions", ref_id=club.function, valid_from=start
    )


def update(db: Session, club: Club, settings: Settings) -> None:
    """Ends the area of the lower group for Anna."""
    changes = {"valid_to": today() - timedelta(days=1)}
    row = club.period(db, club.lower)
    periods.update_period(db, club.context(db), club.person(db, club.anna), "areas", row, changes)


def delete(db: Session, club: Club, settings: Settings) -> None:
    """Deletes the area of the lower group for Anna."""
    row = club.period(db, club.lower)
    periods.delete_period(db, club.context(db), club.person(db, club.anna), "areas", row)


def switch(db: Session, club: Club, settings: Settings) -> None:
    """Moves Anna from the lower group to an area without a group."""
    periods.switch_period(
        db,
        club.context(db),
        club.person(db, club.anna),
        "areas",
        ref_id=club.other_area,
        period_id=club.period(db, club.lower).id,
    )


def leave(db: Session, club: Club, settings: Settings) -> None:
    """Anna leaves the club."""
    ref = leaving(db, club)
    person = club.person(db, club.anna)
    periods.add_period(db, club.context(db), person, "status", ref_id=ref, valid_from=today())


def all_leave(db: Session, club: Club, settings: Settings) -> None:
    """Anna and Bert leave the club in one go."""
    chosen = [club.anna, club.bert]
    results = periods.bulk_assign(db, club.context(db), chosen, "status", leaving(db, club))
    assert [result.ok for result in results] == [True, True]


def end_all(db: Session, club: Club, settings: Settings) -> None:
    """Ends the area of the lower group for Anna and Bert in one go."""
    value, day = club.area(db, club.lower).id, today() - timedelta(days=1)
    results = periods.bulk_end(
        db, club.context(db), [club.anna, club.bert], "areas", value, valid_to=day
    )
    assert [result.ok for result in results] == [True, True]


def link(db: Session, club: Club, settings: Settings) -> None:
    """Links Carl to his login."""
    ctx, person = club.context(db), club.person(db, club.carl)
    with patch("tutti.modules.mitglieder.user_link._offered", lambda db, ctx: User.id.is_not(None)):
        link_user(db, ctx, person, club.login)


def claim(db: Session, club: Club, settings: Settings) -> None:
    """Carl confirms his access link."""
    access = db.scalars(select(RegisterAccessLink)).one()
    claim_link(db, access, db.get_one(User, club.login))


def unlink(db: Session, club: Club, settings: Settings) -> None:
    """Cuts the login of Anna."""
    unlink_user(db, club.context(db), club.person(db, club.anna))


def remove(db: Session, club: Club, settings: Settings) -> None:
    """Deletes Anna."""
    people.delete_person(db, club.context(db), club.person(db, club.anna), settings)


def erase(db: Session, club: Club, settings: Settings) -> None:
    """Erases Anna, whose time is over."""
    person = club.person(db, club.anna)
    with patch.object(erasure, "due_people", lambda db, account_id: [Due(person)]):
        erasure.erase_person(db, club.context(db), person, settings)


@dataclass
class Due:
    """Somebody whose time is over."""

    person: RegisterPerson


def new_role(db: Session, club: Club, settings: Settings) -> None:
    """Lets the function of Anna give a role of the upper group instead."""
    value = db.get_one(RegisterValue, club.function)
    role = standard_role(db, club.upper, Role.EDITOR)
    update_value(db, value, {"role_id": role.id}, club.context(db))


def new_group(db: Session, club: Club, settings: Settings) -> None:
    """Lets the area of the lower group stand for the upper one instead."""
    update_value(db, club.area(db, club.lower), {"group_id": club.upper}, club.context(db))


# What a keeper or a member does, and whom the card index then has in the lower and the upper group
ACTIONS: list[tuple[Callable[[Session, Club, Settings], None], set[str], set[str]]] = [
    (add, {"Anna", "Bert"}, {"Anna"}),
    (update, {"Bert"}, {"Anna"}),
    (delete, {"Bert"}, {"Anna"}),
    (switch, {"Bert"}, {"Anna"}),
    (leave, {"Bert"}, set()),
    (all_leave, set(), set()),
    (end_all, set(), {"Anna"}),
    (link, {"Anna", "Bert", "Carl"}, {"Anna", "Carl"}),
    (claim, {"Anna", "Bert", "Carl"}, {"Anna", "Carl"}),
    (unlink, {"Bert"}, set()),
    (remove, {"Bert"}, set()),
    (erase, {"Bert"}, set()),
    (new_role, {"Anna", "Bert"}, {"Anna"}),
    (new_group, set(), {"Anna", "Bert"}),
]


@pytest.mark.parametrize(
    ("action", "in_lower", "in_upper"), ACTIONS, ids=[each[0].__name__ for each in ACTIONS]
)
def test_the_card_index_takes_the_groups_first(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    action: Callable[[Session, Club, Settings], None],
    in_lower: set[str],
    in_upper: set[str],
) -> None:
    """A change waits for a group before it holds another one or a row of the card index."""
    if action is claim:
        with factory() as db:
            create_link(db, club.context(db), club.person(db, club.carl))
            db.commit()

    _first, second = race(
        factory,
        lambda db: lock_groups(db, [club.lower]),
        lambda db: action(db, club, settings),
        then=club.go_on,
    )

    assert second is None
    with factory() as db:
        assert (club.members(db, club.lower), club.members(db, club.upper)) == (in_lower, in_upper)


def lending(
    factory: sessionmaker, club: Club, what: str, whom: uuid.UUID
) -> Callable[[Session], Loan]:
    """Creates something to lend in the upper group and builds the request that lends it.

    :param factory: Sessions that really commit.
    :param club: The club.
    :param what: ``score_set``, ``item`` or ``stock``.
    :param whom: The person of the card index who gets it.
    :return: The request.
    """
    with factory() as db:
        group = db.get_one(Group, club.upper)
        switch_modules(db, group, {"noten", "inventar", "mitglieder"})
        if what == "score_set":
            kind, thing = SCORE_LOANS, make_score_set(db, group).id
        else:
            quantity = 5 if what == "stock" else 1
            kind, thing = ITEM_LOANS, make_inventory_item(db, group, quantity=quantity).id
        db.commit()
    return lambda db: issue_loan(
        db, club.context(db), kind, thing, recipient="", register_person_id=whom
    )


LENT = pytest.mark.parametrize("what", ["score_set", "item", "stock"])


@LENT
@pytest.mark.parametrize("action", [remove, erase], ids=["remove", "erase"])
def test_a_loan_that_came_first_keeps_the_person(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    what: str,
    action: Callable[[Session, Club, Settings], None],
) -> None:
    """Something goes out to Anna while her data are to go: the club still knows who has it."""
    lend = lending(factory, club, what, club.anna)

    _loan, second = race(factory, lend, lambda db: action(db, club, settings))

    assert isinstance(second, people.RegisterPersonError)
    assert second.status == 409
    with factory() as db:
        assert club.person(db, club.anna).erased_on is None
        loan = db.scalars(select(Loan)).one()
        assert (loan.recipient_name, loan.recipient_register_person_id) == (
            "Erika Anna",
            club.anna,
        )


@LENT
@pytest.mark.parametrize("action", [remove, erase], ids=["remove", "erase"])
def test_nothing_is_lent_to_somebody_who_went_first(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    what: str,
    action: Callable[[Session, Club, Settings], None],
) -> None:
    """Whoever lends waits and learns that the person is gone, also when the chronicle stays."""
    lend = lending(factory, club, what, club.anna)

    _none, second = race(factory, lambda db: action(db, club, settings), lend)

    assert isinstance(second, LoanError)
    assert "Mitgliederkartei" in str(second)
    with factory() as db:
        assert db.scalars(select(Loan)).all() == []


@pytest.mark.parametrize("action", [remove, erase], ids=["remove", "erase"])
def test_somebody_deleted_a_moment_earlier_is_gone(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    action: Callable[[Session, Club, Settings], None],
) -> None:
    """The later of two requests waits and answers 404 (``db_outage``), no error page."""
    _first, second = race(
        factory, lambda db: remove(db, club, settings), lambda db: action(db, club, settings)
    )

    assert isinstance(second, ObjectDeletedError), second


def test_cutting_a_login_waits_for_a_loan_before_it_takes_the_groups(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """Whoever takes something back holds the loan and then the group; the loan names Anna after."""
    with factory() as db:
        user_id = club.person(db, club.anna).user_id
        membership = db.scalars(
            select(Membership).filter_by(user_id=user_id, group_id=club.lower)
        ).one()
        group = db.get_one(Group, club.lower)
        loan_id = record_loan(
            db,
            group_id=group.id,
            kind=ITEM_LOANS.key,
            object_id=make_inventory_item(db, group).id,
            recipient="Anna",
            membership_id=membership.id,
            issued_on=today(),
        ).id
        db.commit()

    _first, second = race(
        factory,
        lambda db: db.execute(select(Loan.id).where(Loan.id == loan_id).with_for_update()).all(),
        lambda db: unlink(db, club, settings),
        then=lambda db: lock_groups(db, [club.lower]),
    )

    assert second is None
    with factory() as db:
        loan = db.get_one(Loan, loan_id)
        assert (loan.recipient_membership_id, loan.recipient_register_person_id) == (
            None,
            club.anna,
        )


def test_taking_members_in_waits_for_a_loan_before_it_takes_the_group(
    factory: sessionmaker, club: Club
) -> None:
    """Their loans may name somebody they were linked to by mistake, that note goes (#1152)."""
    with factory() as db:
        group = db.get_one(Group, club.lower)
        switch_modules(db, group, {"organisation"})
        membership = db.scalars(
            select(Membership).filter_by(user_id=club.keeper, group_id=club.lower)
        ).one()
        loan = record_loan(
            db,
            group_id=group.id,
            kind=ITEM_LOANS.key,
            object_id=make_inventory_item(db, group).id,
            recipient="Mitgliederwart",
            membership_id=membership.id,
            issued_on=today(),
        )
        loan.recipient_register_person_id = club.anna
        db.commit()
        loan_id = loan.id

    _first, second = race(
        factory,
        lambda db: db.execute(select(Loan.id).where(Loan.id == loan_id).with_for_update()).all(),
        lambda db: switch_modules(
            db, db.get_one(Group, club.lower), {"organisation", "mitglieder"}
        ),
        then=lambda db: lock_groups(db, [club.lower]),
    )

    assert second == ["mitglieder"]
    with factory() as db:
        assert db.get_one(Loan, loan_id).recipient_register_person_id is None


def new_club(factory: sessionmaker, club: Club) -> Callable[[Session], None]:
    """Creates another club and builds the move of the lower group to it.

    :param factory: Sessions that really commit.
    :param club: The club the group leaves.
    :return: The request of the app admin.
    """
    with factory() as db:
        target = create_account(db, "Neuer Verein", [db.get_one(User, club.keeper)])
        db.commit()
        target_id = target.id
    return lambda db: move_group(db, db.get_one(Group, club.lower), db.get_one(Account, target_id))


@pytest.mark.parametrize(
    ("action", "in_upper"),
    [(each[0], each[2]) for each in ACTIONS],
    ids=[each[0].__name__ for each in ACTIONS],
)
def test_the_card_index_waits_for_a_move_without_a_group(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    action: Callable[[Session, Club, Settings], None],
    in_upper: set[str],
) -> None:
    """A move comes in first and needs the groups next, so nobody who waits for it holds one."""
    if action is claim:
        with factory() as db:
            create_link(db, club.context(db), club.person(db, club.carl))
            db.commit()
    move = new_club(factory, club)

    _first, second = race(
        factory,
        lambda db: lock_for_move(db, club.account),
        lambda db: action(db, club, settings),
        then=move,
    )

    assert second is None
    with factory() as db:
        assert db.get_one(Group, club.lower).account_id != club.account
        # The members of the group that left are no longer those of the card index
        assert (club.members(db, club.lower), club.members(db, club.upper)) == (set(), in_upper)


@pytest.mark.parametrize("what", ["round", "login"])
def test_the_background_sync_waits_for_a_move_without_a_group(
    factory: sessionmaker, club: Club, settings: Settings, what: str
) -> None:
    """The sync finds something to do in both groups, then one of them has left the club."""
    with factory() as db:
        user = db.get_one(User, db.get_one(RegisterPerson, club.anna).user_id)
        upper = select(Membership).filter_by(user_id=user.id, group_id=club.upper)
        db.delete(db.scalars(upper).one())
        club.period(db, club.lower).valid_to = today() - timedelta(days=1)
        claims, user_id = {"sub": user.oidc_subject, "name": user.display_name}, user.id
        db.commit()
    move = new_club(factory, club)

    def sync(db: Session) -> None:
        """Runs the round of the worker, or signs Anna in.

        :param db: Session of the request.
        """
        if what == "round":
            run_round(factory, settings)
        else:
            sign_in(db, claims, settings)

    race(factory, lambda db: lock_for_move(db, club.account), sync, then=move)

    with factory() as db:
        assert club.members(db, club.upper) == {"Anna"}
        # The group took her along, the card index of the old club no longer throws her out
        stayed = db.scalars(select(Membership).filter_by(user_id=user_id, group_id=club.lower))
        assert stayed.one().source == MembershipSource.MANUAL


def test_locking_the_groups_anew_still_keeps_them_in_the_club(
    factory: sessionmaker, club: Club
) -> None:
    """Giving the groups back frees them, but not the lock a move waits for."""
    found = [{club.upper}, {club.lower, club.upper}, {club.lower, club.upper}]

    def hold(db: Session) -> set[uuid.UUID]:
        """Locks the groups, one of which turns up only after the first try.

        :param db: Session of the request.
        :return: The locked groups.
        """
        with patch.object(membership_sync, "groups_of_people", lambda *args, **more: found.pop(0)):
            return lock_groups_of_people(db, club.account, [club.anna])

    # The move takes nothing else here, so it is this lock it waits for
    first, _second = race(factory, hold, lambda db: lock_for_move(db, club.account))

    assert first == {club.lower, club.upper}
    assert found == []


@pytest.mark.parametrize("what", ["round", "login", "renamed"])
def test_the_background_sync_takes_the_groups_first(
    factory: sessionmaker, club: Club, settings: Settings, what: str
) -> None:
    """The hourly round and the login do the same for what only the calendar changed."""
    # A new membership is made before an old one ends, and a new name takes the groups of today
    begins = club.lower if what == "renamed" else club.upper
    with factory() as db:
        user = db.get_one(User, db.get_one(RegisterPerson, club.anna).user_id)
        db.delete(db.scalars(select(Membership).filter_by(user_id=user.id, group_id=begins)).one())
        if what != "renamed":
            club.period(db, club.lower).valid_to = today() - timedelta(days=1)
        claims = {"sub": user.oidc_subject, "name": user.display_name}
        db.commit()
    if what == "renamed":
        claims["name"] = "Anna Neu"

    def sync(db: Session) -> None:
        """Runs the round of the worker, or signs Anna in.

        :param db: Session of the request.
        """
        if what == "round":
            run_round(factory, settings)
        else:
            sign_in(db, claims, settings)

    # The round logs its errors and goes on, so the memberships tell whether it went through
    race(factory, lambda db: lock_groups(db, [club.lower]), sync, then=club.go_on)

    with factory() as db:
        name = claims["name"]
        assert club.members(db, club.lower) == ({name, "Bert"} if what == "renamed" else {"Bert"})
        assert club.members(db, club.upper) == {name}


@pytest.mark.parametrize("what", ["leave", "all"])
def test_a_group_added_during_the_wait_counts(
    factory: sessionmaker, club: Club, settings: Settings, what: str
) -> None:
    """Bert joins another group a moment before he leaves the club, so he leaves both."""

    def join(db: Session) -> None:
        """Gives Bert the area of the upper group.

        :param db: Session of the request.
        """
        person, ref = club.person(db, club.bert), club.area(db, club.upper).id
        periods.add_period(db, club.context(db), person, "areas", ref_id=ref)

    def go(db: Session) -> None:
        """Bert leaves.

        :param db: Session of the request.
        """
        ref, ctx = leaving(db, club), club.context(db)
        if what == "all":
            periods.bulk_assign(db, ctx, [club.bert], "status", ref, today() + timedelta(days=1))
            return
        day = today() + timedelta(days=1)
        periods.add_period(
            db, ctx, club.person(db, club.bert), "status", ref_id=ref, valid_from=day
        )

    _first, second = race(factory, join, go)

    assert second is None
    with factory() as db:
        ends = db.scalars(select(RegisterAreaPeriod.valid_to).filter_by(person_id=club.bert)).all()
        assert ends == [today(), today()]
        assert club.members(db, club.upper) == {"Anna", "Bert"}


def test_a_lower_group_that_is_needed_later_starts_anew(factory: sessionmaker, club: Club) -> None:
    """Whoever holds the upper group and then needs the lower one gives the upper one back first."""
    found = [{club.upper}, {club.lower, club.upper}, {club.lower, club.upper}]

    _first, second = race(
        factory,
        lambda db: lock_groups(db, [club.lower]),
        lambda db: lock_groups_needed(db, lambda: found.pop(0)),
        then=lambda db: lock_groups(db, [club.upper]),
    )

    assert second == {club.lower, club.upper}


def test_a_simple_change_locks_no_group(factory: sessionmaker, club: Club) -> None:
    """A new name or a status that changes no membership does not wait for the groups."""
    with factory() as page, factory() as db:
        lock_groups(page, [club.lower, club.upper])
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        ctx, person = club.context(db), club.person(db, club.anna)
        people.update_person(db, ctx, person, {"last_name": "Neu"})
        active = db.scalars(
            select(RegisterValue.id).filter_by(kind=ValueKind.STATUS, name="Aktiv")
        ).one()
        periods.add_period(db, ctx, person, "status", ref_id=active)
        # Nobody signs in as Carl, so his areas make no member
        periods.delete_period(
            db,
            ctx,
            club.person(db, club.carl),
            "areas",
            db.scalars(select(RegisterAreaPeriod).filter_by(person_id=club.carl)).first(),
        )
        db.commit()


def note(db: Session, club: Club, kind: str) -> None:
    """Writes an event that refers to the lower group, which nobody needs to hold for that.

    :param db: Session of the request.
    :param club: The club.
    :param kind: What the event is about.
    """
    record_event(
        db,
        group_id=club.lower,
        kind=kind,
        object_id=club.anna,
        event="updated",
        data={"memo": [None, None]},
    )
    db.flush()


def test_changing_roles_does_not_wait_for_a_new_entry(factory: sessionmaker, club: Club) -> None:
    """Rows that merely refer to the group can be added while somebody holds it for its roles.

    Otherwise whoever holds the group would wait for them, and they wait for the group next.
    """
    with factory() as page, factory() as db:
        note(page, club, PERSON_KIND)
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        lock_group(db, db.get_one(Group, club.lower))


@pytest.mark.parametrize(
    ("what", "held"),
    [
        *itertools.product(["move", "delete"], ["account", "groups", "books", "counter"]),
        # A move does not touch the key of the group, so it need not wait for a mere reference
        ("delete", "reference"),
    ],
)
def test_an_account_gives_up_a_group_while_the_card_index_changes(
    factory: sessionmaker, club: Club, settings: Settings, what: str, held: str
) -> None:
    """Moving a group and deleting the account take the groups before the card index, too.

    A change of the card index keeps the groups in the account first. A statement that goes past
    the session does not, so the order of the rows has to fit as well. The books hold the account
    without a group and then write something that refers to one, an upload writes that first, and
    the counter comes before the account.
    """
    with factory() as db:
        target = create_account(db, "Neuer Verein", [db.get_one(User, club.keeper)])
        if what == "delete":
            db.get_one(Account, club.account).state = AccountState.DELETION
        # There since the first upload; a new row would refer to the account and hold it
        lock_counter(db, club.account, QuotaMetric.STORAGE)
        db.commit()
        target_id, name = target.id, db.get_one(Account, club.account).name

    def give_up(db: Session) -> None:
        """Moves the lower group, or deletes the account.

        :param db: Session of the request.
        """
        account = db.get_one(Account, club.account)
        if what == "delete":
            delete_account(db, settings, account, name)
        else:
            move_group(db, db.get_one(Group, club.lower), db.get_one(Account, target_id))

    def hold(db: Session) -> None:
        """Takes the groups of Anna.

        :param db: Session of the request.
        """
        if held == "account":
            assert lock_groups_of_people(db, club.account, [club.anna]) == {club.lower, club.upper}
        elif held == "books":
            lock_books(db, club.account)
        elif held == "counter":
            lock_counter(db, club.account, QuotaMetric.STORAGE)
        elif held == "reference":
            note(db, club, ENTRY_KIND)
        else:
            lock_groups(db, [club.lower, club.upper])

    def change(db: Session) -> None:
        """Ends the area of Anna, holding the groups already.

        :param db: Session of the request.
        """
        if held == "account":
            club.period(db, club.lower).valid_to = today() - timedelta(days=1)
            db.flush()
            return
        if held in ("books", "counter", "reference"):
            lock_books(db, club.account)
            note(db, club, ENTRY_KIND)
            return
        area = club.area(db, club.lower)
        db.execute(update_rows(RegisterValue).filter_by(id=area.id).values(position=7))
        db.execute(update_rows(RegisterPerson).filter_by(id=club.anna).values(memo="Neu"))
        next_change(db.connection(), club.account)

    _first, second = race(factory, hold, give_up, then=change)

    assert second is None
    with factory() as db:
        assert (db.get(Account, club.account) is None) == (what == "delete")


def test_two_new_people_at_once_get_the_next_two_numbers(factory: sessionmaker, club: Club) -> None:
    """Nobody chose the number, so the second one takes the one after it (#1071)."""

    def create(name: str) -> Callable[[Session], str]:
        """Builds the request that adds a person without naming a number.

        :param name: Last name.
        :return: The request, it returns the number.
        """
        values = {"first_name": "Dora", "last_name": name}
        email = [{"kind": "email", "value": "dora@example.org"}]
        return lambda db: (
            people.create_person(db, club.context(db), values, contacts=email).member_number
        )

    assert race(factory, create("Erste"), create("Zweite")) == ("4", "5")

    with factory() as db:
        found = db.scalars(select(RegisterPerson).where(RegisterPerson.first_name == "Dora")).all()
        assert {person.last_name: person.member_number for person in found} == {
            "Erste": "4",
            "Zweite": "5",
        }
        assert all(
            db.scalar(select(RegisterContact.value).filter_by(person_id=person.id))
            for person in found
        )


def test_a_member_taken_in_while_somebody_is_added_gets_the_next_number(
    factory: sessionmaker, club: Club
) -> None:
    """Switching the module on numbers its members, somebody else adds a person meanwhile."""

    def create(db: Session) -> str:
        """Adds a person without naming a number.

        :param db: Session of the request.
        :return: The number.
        """
        return people.create_person(db, club.context(db), {"last_name": "Erste"}).member_number

    def adopt(db: Session) -> int:
        """Takes the members of the upper group in, the keeper has no record yet.

        :param db: Session of the request.
        :return: How many people were added.
        """
        return adopt_group_members(db, db.get_one(Group, club.upper)).people_created

    assert race(factory, create, adopt) == ("4", 1)

    with factory() as db:
        keeper = db.scalars(select(RegisterPerson).filter_by(user_id=club.keeper)).one()
        assert keeper.member_number == "5"


def test_a_chosen_number_that_was_just_taken_is_refused(factory: sessionmaker, club: Club) -> None:
    """Whoever names a number gets that one or an answer, never another one."""

    def create(name: str) -> Callable[[Session], str]:
        """Builds the request that adds a person with the number 9.

        :param name: Last name.
        :return: The request, it returns the number.
        """
        values = {"last_name": name}
        return lambda db: (
            people.create_person(db, club.context(db), values, member_number="9").member_number
        )

    first, second = race(factory, create("Erste"), create("Zweite"))

    assert first == "9"
    assert isinstance(second, people.RegisterPersonError)
    assert (second.status, second.api_code) == (409, "already_exists")


# --- Fees (#1224) -------------------------------------------------------------------------------


@pytest.fixture
def paying(factory: sessionmaker, club: Club) -> tuple[uuid.UUID, uuid.UUID]:
    """Lets Anna and Bert each pay for the other, from a day to come.

    :param factory: Sessions that really commit.
    :param club: The club.
    :return: The ids of the two fees, in the order of their locks.
    """
    with factory() as db:
        kind = fees.create_kind(
            db, club.account, {"name": "Jahresbeitrag", "amount": "60", "rhythm": "yearly"}
        )
        found = []
        for owner, payer in ((club.anna, club.bert), (club.bert, club.anna)):
            values = {
                "fee_kind_id": str(kind.id),
                "valid_from": today() + timedelta(days=30),
                "payer_person_id": str(payer),
            }
            found.append(fees.add_fee(db, club.context(db), club.person(db, owner), values).id)
        db.commit()
    lower, upper = sorted(found)
    return lower, upper


def change_fee(db: Session, club: Club, fee_id: uuid.UUID, what: str = "update") -> None:
    """Changes or removes a fee as the page of the person does.

    :param db: Session of the request.
    :param club: The club.
    :param fee_id: The fee.
    :param what: ``update`` or ``delete``.
    """
    entry = db.get_one(RegisterPersonFee, fee_id)
    owner = club.person(db, entry.person_id)
    if what == "delete":
        fees.delete_fee(db, club.context(db), owner, entry)
    else:
        fees.update_fee(db, club.context(db), owner, entry, {"amount": "70"})


def leave(db: Session, club: Club, *people: uuid.UUID) -> int:
    """Enters that people left, one by one or several in one go.

    :param db: Session of the request.
    :param club: The club.
    :param people: The people.
    :return: How many fees ended.
    """
    ctx, left = club.context(db), leaving(db, club)
    if len(people) > 1:
        results = periods.bulk_assign(db, ctx, people, "status", left, today())
        return sum(len(each.ended_fees) for each in results)
    person = club.person(db, people[0])
    return len(
        periods.add_period(db, ctx, person, "status", ref_id=left, valid_from=today()).ended_fees
    )


def test_a_leaving_needs_no_group_of_somebody_else(factory: sessionmaker, club: Club) -> None:
    """Bert belongs to the lower group only, so somebody at work in the upper one is not asked."""
    with factory() as other:
        lock_groups(other, [club.upper])
        with factory() as db:
            db.execute(text("SET LOCAL lock_timeout = '2s'"))
            leave(db, club, club.bert)
            db.commit()

    with factory() as db:
        assert club.members(db, club.lower) == {"Anna"}


@pytest.mark.parametrize("many", [False, True], ids=["one", "bulk"])
def test_a_leaving_takes_the_fees_before_the_card_index(
    factory: sessionmaker, club: Club, paying: tuple[uuid.UUID, uuid.UUID], many: bool
) -> None:
    """Who has a fee goes on to the other one and to the card index, as an erasure does."""
    lower, upper = paying
    leavers = [club.anna, club.bert] if many else [club.anna]

    def go_on(db: Session) -> None:
        """Takes the second fee, then the change number of the card index."""
        change_fee(db, club, upper)
        next_change(db.connection(), club.account)

    _first, ended = race(
        factory,
        lambda db: change_fee(db, club, lower),
        lambda db: leave(db, club, *leavers),
        then=go_on,
    )

    assert ended == 2
    with factory() as db:
        assert not db.scalars(select(RegisterPersonFee)).all()


@pytest.mark.parametrize("what", ["update", "delete"])
def test_a_fee_that_went_with_a_leaving_is_not_found(
    factory: sessionmaker, club: Club, paying: tuple[uuid.UUID, uuid.UUID], what: str
) -> None:
    """The treasurer has the fee of the child open while the one who pays for it leaves."""
    _first, second = race(
        factory,
        lambda db: leave(db, club, club.anna),
        lambda db: change_fee(db, club, paying[0], what),
        during="DELETE FROM register_person_fees",
    )

    assert isinstance(second, fees.RegisterFeeError) and second.status == 404


def test_a_fee_changed_during_a_leaving_keeps_its_end(
    factory: sessionmaker, club: Club, paying: tuple[uuid.UUID, uuid.UUID]
) -> None:
    """The amount is saved, and the history says from when to when it goes by now."""
    with factory() as db:
        for entry in db.scalars(select(RegisterPersonFee)):
            entry.valid_from = today() - timedelta(days=30)
        db.commit()

    _first, second = race(
        factory,
        lambda db: leave(db, club, club.anna),
        lambda db: change_fee(db, club, paying[0]),
    )

    assert second is None
    with factory() as db:
        entry = db.get_one(RegisterPersonFee, paying[0])
        assert entry.amount == 70 and entry.valid_to == today() - timedelta(days=1)
        last = db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.kind == PERSON_KIND, ObjectEvent.object_id == entry.person_id)
            .order_by(ObjectEvent.seq.desc())
            .limit(1)
        ).one()
        assert all(entry.valid_to.isoformat() in text for text in last.data["fees"])


def test_a_list_saved_twice_at_once_keeps_one_set_of_columns(factory: sessionmaker) -> None:  # noqa: F811
    """A double click replaces the columns twice; the later save wins as a whole (#1439)."""
    viewer = own_lists.ListViewer(restricted=True, fees=True)
    name, city, mobile = (
        own_lists.ColumnSpec(kind)
        for kind in (ListColumnKind.NAME, ListColumnKind.CITY, ListColumnKind.MOBILE)
    )
    with factory() as db:
        group = make_group(db, "beispielstadt", "Stadtkapelle Beispielstadt")
        own_id = own_lists.create_list(
            db, group.account_id, {"name": "Freizeit", "columns": [name]}, viewer
        ).id
        account_id = group.account_id
        db.commit()

    def save(*columns: own_lists.ColumnSpec) -> Callable[[Session], None]:
        """Builds a request that saves the list.

        :param columns: The columns it sends.
        :return: The request.
        """

        def request(db: Session) -> None:
            """Loads the list like the route and saves it.

            :param db: Database session.
            """
            own = own_lists.find_list(db, account_id, own_id)
            assert len(own.columns) == 1
            own_lists.update_list(db, own, {"columns": columns}, viewer)

        return request

    race(factory, save(name, city), save(name, mobile))

    with factory() as db:
        own = own_lists.find_list(db, account_id, own_id)
        assert [column.kind for column in own.columns] == [name.kind, mobile.kind]
