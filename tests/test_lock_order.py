# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pairs of requests that once took the same locks in a different order.

The order is written down in ``change_seq.py`` (#1221, #1227, #1241, #1247). Each test lets one
request run into another one that goes on to what the first one may hold already, or that changes
what the first one has read. Nobody waits for the network or draws a preview while holding a group.
All people are invented.
"""

import uuid
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_inventory_item,
    make_user,
)
from tests.helpers import log_in
from tests.race_helpers import race
from tests.test_ausschuss_documents import pdf_bytes
from tests.test_races import SLUG, factory, make_club  # noqa: F401 - with a fixture
from tests.test_register_races import (  # noqa: F401 - with a fixture
    Club,
    claim,
    club,
    end_all,
    leaving,
    unlink,
)
from tutti.access import GroupContext, all_permission_keys, load_group_context
from tutti.attachment_files import PreparedFile, prepare_file
from tutti.auth import oidc
from tutti.change_seq import lock_groups
from tutti.clock import now, today
from tutti.config import Settings
from tutti.db import get_db, lock_row
from tutti.groups import account_deletion
from tutti.groups.account_deletion import delete_account
from tutti.groups.accounts import AccountError, create_account, move_group
from tutti.groups.membership import check_removal, leave_group, remove_member
from tutti.groups.role_admin import Actor, lock_group, set_member_roles
from tutti.groups.roles import BOARD_KEY, standard_role
from tutti.loans.service import issue_loan, loan_in_group, return_loan
from tutti.models import (
    Account,
    AccountState,
    AttachmentKind,
    CommitteeDocument,
    CommitteeItem,
    CommitteeMeeting,
    ContactKind,
    FieldKind,
    Group,
    GroupRole,
    HonourBasis,
    HonourState,
    Loan,
    MeetingStatus,
    Membership,
    MembershipSource,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterContact,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    RolePermission,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.ausschuss import documents
from tutti.modules.buchhaltung.setup import lock_books
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOANS
from tutti.modules.mitglieder import (
    erasure,
    honours,
    moving,
    people,
    periods,
    relations,
    user_link,
)
from tutti.modules.mitglieder.access import WRITE
from tutti.modules.mitglieder.access_links import claim_link, create_link, revoke_link
from tutti.modules.mitglieder.events import lock_people
from tutti.modules.mitglieder.fields import update_field
from tutti.modules.mitglieder.membership_sync import sync_account
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.user_link import UserLinkError
from tutti.modules.mitglieder.values import RegisterValueError, create_value, update_value

# ruff: noqa: F811 - the fixtures are parameters of the tests

# One worker for all of them, they share the migrated template with ``test_races.py``
pytestmark = pytest.mark.xdist_group("races")


# --- The card index: the people before the club (#1227) ------------------------------------------


def rename_value(db: Session, club: Club) -> None:
    """Renames the area Anna, Bert and Carl belong to."""
    update_value(db, club.area(db, club.lower), {"name": "Jugend"}, club.context(db))


def rename_field(db: Session, club: Club) -> None:
    """Renames a field Anna, Bert and Carl have a value of."""
    update_field(db, db.scalars(select(RegisterField)).one(), {"name": "Hut"})


def all_active(db: Session, club: Club) -> None:
    """Gives everybody a status in one go."""
    active = select(RegisterValue.id).filter_by(kind=ValueKind.STATUS, name="Aktiv")
    chosen = [club.anna, club.bert, club.carl]
    results = periods.bulk_assign(db, club.context(db), chosen, "status", db.scalars(active).one())
    assert all(result.ok for result in results)


def all_end(db: Session, club: Club) -> None:
    """Ends the area of the lower group for everybody in one go."""
    value, day = club.area(db, club.lower).id, today() - timedelta(days=1)
    chosen = [club.anna, club.bert, club.carl]
    results = periods.bulk_end(db, club.context(db), chosen, "areas", value, valid_to=day)
    assert all(result.ok for result in results)


@pytest.mark.parametrize("many", [all_active, all_end, rename_value, rename_field])
def test_a_change_of_many_people_and_one_of_them(
    factory: sessionmaker, club: Club, many: Callable[[Session, Club], None]
) -> None:
    """Who changes many people has all of them before the club, not one after the other."""
    with factory() as db:
        field = RegisterField(
            account_id=club.account, name="Mütze", kind=FieldKind.TEXT, choices=[]
        )
        db.add(field)
        db.flush()
        chosen = [club.anna, club.bert, club.carl]
        for person_id in chosen:
            db.add(RegisterFieldValue(person_id=person_id, field_id=field.id, value="58"))
        db.commit()
    # The last one in either order: as asked for, or by id
    last = club.carl if many in (all_active, all_end) else max(chosen)

    def one(db: Session) -> None:
        """Changes one of the people.

        :param db: Session of the request.
        """
        people.update_person(db, club.context(db), club.person(db, last), {"memo": "Neu"})

    _first, second = race(factory, lambda db: many(db, club), one, during="UPDATE accounts")

    assert second is None or isinstance(second, RegisterPerson), second
    with factory() as db:
        assert db.get_one(RegisterPerson, last).memo == "Neu"


def test_a_group_takes_its_members_in_while_one_of_them_changes(
    factory: sessionmaker, club: Club
) -> None:
    """Switching the card index on has all records of the members before it adds a new one."""
    with factory() as db:
        third = make_group(db, "drei", account=db.get_one(Account, club.account))
        for user in (make_user(db, "Aaron"), db.get_one(User, club.person(db, club.bert).user_id)):
            add_member(db, third, user, Role.MEMBER)
        db.commit()
        third_id = third.id

    def switch_on(db: Session) -> None:
        """Switches the module on: Aaron gets a record, Bert has one.

        :param db: Session of the request.
        """
        assert switch_modules(db, db.get_one(Group, third_id), {"mitglieder"}) == ["mitglieder"]

    def change(db: Session) -> None:
        """Changes Bert.

        :param db: Session of the request.
        """
        people.update_person(db, club.context(db), club.person(db, club.bert), {"memo": "Neu"})

    _first, second = race(factory, switch_on, change, during="UPDATE accounts")

    assert second is None, second
    with factory() as db:
        assert db.get_one(RegisterPerson, club.bert).memo == "Neu"
        assert len(db.scalars(select(RegisterPerson)).all()) == 4


@pytest.mark.parametrize(
    ("first_does", "second_does", "planned", "left"),
    [
        ("plan", "plan", False, 409),
        ("award", "award", False, 409),
        ("plan", "award", False, 2),
        ("award", "unplan", True, 409),
    ],
)
def test_two_selections_of_honours_with_the_same_people(
    factory: sessionmaker, club: Club, first_does: str, second_does: str, planned: bool, left: int
) -> None:
    """Both have all their people before the first honour; the later one sees what is left."""
    year = today().year
    with factory() as db:
        active = select(RegisterValue.id).filter_by(kind=ValueKind.STATUS, name="Aktiv")
        value_id, since = db.scalars(active).one(), date(year - 10, 1, 1)
        for person_id in (club.anna, club.bert):
            db.add(RegisterStatusPeriod(person_id=person_id, value_id=value_id, valid_from=since))
        honour = honours.create_honour(
            db, club.account, "Zehn Jahre", basis=HonourBasis.MEMBER_YEARS, years=10
        )
        pairs = [honours.Pair(person_id, honour.id) for person_id in (club.anna, club.bert)]
        entry_ids = []
        if planned:
            made = honours.plan_honours(db, club.context(db), club.account, year, pairs)
            # Taken back in the order of their ids, so awarded the other way round
            made.sort(key=lambda entry: entry.id, reverse=True)
            entry_ids = [entry.id for entry in made]
            pairs = [honours.Pair(entry.person_id, honour.id) for entry in made]
        db.commit()

    def give(db: Session, what: str, chosen: list[honours.Pair]) -> int:
        """Plans, awards or takes back a selection.

        :param db: Session of the request.
        :param what: What is done.
        :param chosen: The pairs in the order they were sent in.
        :return: How many.
        """
        ctx = club.context(db)
        if what == "plan":
            return len(honours.plan_honours(db, ctx, club.account, year, chosen))
        if what == "unplan":
            return honours.unplan_honours(db, ctx, club.account, entry_ids)
        return len(honours.award_honours(db, ctx, club.account, year, chosen, today()))

    first, second = race(
        factory,
        lambda db: give(db, first_does, pairs),
        lambda db: give(db, second_does, pairs[::-1]),
        during=f"{'UPDATE' if planned else 'INSERT INTO'} register_person_honours",
    )

    assert first == 2
    assert getattr(second, "status", second) == left, second
    with factory() as db:
        states = db.scalars(select(RegisterPersonHonour.state)).all()
        assert states == [HonourState.PLANNED if second_does == "plan" else HonourState.AWARDED] * 2


def test_a_person_is_deleted_while_an_external_one_is_related(
    factory: sessionmaker, club: Club
) -> None:
    """The new relation refers to the person after the new one has taken the club (#1247)."""
    with factory() as db:
        kind = RegisterValue(account_id=club.account, kind=ValueKind.RELATION, name="Mutter")
        db.add(kind)
        db.commit()
        kind_id = kind.id

    def relate(db: Session) -> None:
        """Enters the mother of Carl, who is not in the card index.

        :param db: Session of the request.
        """
        ctx, person = club.context(db), club.person(db, club.carl)
        other = relations.create_external(db, ctx, person, "Doris", "Beispiel")
        relations.add_relation(db, ctx, person, other, kind_id)

    _first, second = race(
        factory,
        relate,
        lambda db: people.delete_person(db, club.context(db), club.person(db, club.carl)),
        during="UPDATE accounts",
    )

    assert second is None, second
    with factory() as db:
        assert db.get(RegisterPerson, club.carl) is None


def test_somebody_who_just_got_a_value_is_locked_before_it_is_renamed(
    factory: sessionmaker, club: Club
) -> None:
    """Who has a value is read again after the wait, and then all are locked together."""
    with factory() as db:
        since = today() - timedelta(days=9)
        db.add(RegisterAreaPeriod(person_id=club.anna, value_id=club.other_area, valid_from=since))
        db.commit()

    def give(db: Session) -> None:
        """Holds Anna and gives Carl the value as well.

        :param db: Session of the request.
        """
        lock_row(db, club.person(db, club.anna))
        db.add(
            RegisterAreaPeriod(person_id=club.carl, value_id=club.other_area, valid_from=today())
        )

    asked = []

    def rename(db: Session) -> None:
        """Renames the value and notes who is locked for it.

        :param db: Session of the request.
        """
        ctx, value = club.context(db), db.get_one(RegisterValue, club.other_area)

        def lock(session: Session, person_ids: set[uuid.UUID], **options: bool) -> None:
            """Locks as usual.

            :param session: The session.
            :param person_ids: The people.
            :param options: The rest.
            """
            asked.append(set(person_ids))
            lock_people(session, person_ids, **options)

        with patch.object(moving, "lock_people", lock):
            update_value(db, value, {"name": "Jugend"}, ctx)

    _first, second = race(factory, give, rename)

    assert second is None, second
    assert asked[0] == {club.anna}
    assert {club.anna, club.carl} in asked


@pytest.mark.parametrize("what", ["contact", "period"])
def test_a_person_and_a_row_of_the_person_change(
    factory: sessionmaker, club: Club, what: str
) -> None:
    """A new row of a person takes the person before the club, like a change of the person."""

    def change(db: Session) -> None:
        """Changes the person.

        :param db: Session of the request.
        """
        people.update_person(db, club.context(db), club.person(db, club.carl), {"memo": "Neu"})

    def add_row(db: Session) -> None:
        """Adds a contact or a time.

        :param db: Session of the request.
        """
        if what == "contact":
            value = "carl@example.org"
            db.add(RegisterContact(person_id=club.carl, kind=ContactKind.EMAIL, value=value))
            db.flush()
            return
        person, ref = club.person(db, club.carl), club.other_area
        periods.add_period(db, club.context(db), person, "areas", ref_id=ref)

    _first, second = race(factory, change, add_row, during="UPDATE register_people")

    assert second is None


def test_a_guardian_is_deleted_while_the_child_and_the_guardian_change(
    factory: sessionmaker, club: Club
) -> None:
    """The child gets a new number with the deletion, so it is locked in its turn (#1425)."""
    child, guardian = sorted((club.anna, club.carl))
    with factory() as db:
        kind = RegisterValue(
            account_id=club.account, kind=ValueKind.RELATION, name="Vormund", guardian=True
        )
        db.add(kind)
        db.flush()
        db.add(
            RegisterRelation(
                account_id=club.account,
                person_a_id=guardian,
                kind_value_id=kind.id,
                person_b_id=child,
            )
        )
        db.commit()

    _first, second = race(
        factory,
        lambda db: lock_row(db, club.person(db, child)),
        lambda db: people.delete_person(db, club.context(db), club.person(db, guardian)),
        then=lambda db: lock_row(db, club.person(db, guardian)),
    )

    assert second is None, second
    with factory() as db:
        assert db.get(RegisterPerson, guardian) is None
        assert db.get(RegisterPerson, child) is not None


def test_a_new_profile_picture_while_the_person_changes(factory: sessionmaker, club: Club) -> None:
    """The picture takes the person before the club, like a change of the person (#1425)."""

    def change(db: Session) -> None:
        """Changes Anna.

        :param db: Session of the request.
        """
        people.update_person(db, club.context(db), club.person(db, club.anna), {"memo": "Neu"})

    def picture(db: Session) -> None:
        """Gives the login of Anna a picture.

        :param db: Session of the request.
        """
        user = db.get_one(User, club.person(db, club.anna).user_id)
        user.picture_sha256, user.picture_type = "a" * 64, "png"

    _first, second = race(factory, change, picture, during="UPDATE register_people")

    assert second is None, second


# --- The access link after the person (#1227) ----------------------------------------------------


def test_a_link_is_used_while_the_person_is_held(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """Who has the person goes on to the links, so using a link takes the person first."""
    with factory() as db:
        create_link(db, club.context(db), club.person(db, club.carl))
        db.commit()

    _first, second = race(
        factory,
        lambda db: lock_row(db, club.person(db, club.carl)),
        lambda db: claim(db, club, settings),
        then=lambda db: revoke_link(db, club.context(db), club.person(db, club.carl)),
    )

    assert isinstance(second, UserLinkError) and second.status == 404, second
    with factory() as db:
        assert club.person(db, club.carl).user_id is None


def test_a_new_link_is_made_while_the_old_one_is_used(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """A new link takes the person first, too; the old one is no longer good then."""
    with factory() as db:
        old, _token = create_link(db, club.context(db), club.person(db, club.carl))
        db.commit()
        old_id = old.id

    def use(db: Session) -> None:
        """Uses the old link.

        :param db: Session of the request.
        """
        claim_link(db, db.get_one(RegisterAccessLink, old_id), db.get_one(User, club.login))

    _first, second = race(
        factory,
        lambda db: create_link(db, club.context(db), club.person(db, club.carl)),
        use,
        during="UPDATE register_access_links",
    )

    assert isinstance(second, UserLinkError) and second.status == 404, second


def test_an_access_link_is_made_while_the_account_is_deleted(
    factory: sessionmaker, club: Club, settings: Settings, doomed: tuple[uuid.UUID, str]
) -> None:
    """The deletion waits before its first row, not for the record while it holds the account."""
    with factory() as db:
        # Nobody needs the right to hand out a role then
        db.execute(delete(RegisterFunctionPeriod).filter_by(person_id=club.carl))
        db.commit()

    def invite(db: Session) -> None:
        """Makes a link; the request began before the account was marked.

        :param db: Session of the request.
        """
        keeper = db.scalars(
            select(Membership).filter_by(user_id=club.keeper, group_id=club.upper)
        ).one()
        ctx = GroupContext(keeper.group, keeper.user, keeper, all_permission_keys())
        create_link(db, ctx, club.person(db, club.carl))

    _first, second = race(
        factory,
        invite,
        lambda db: delete_account(db, settings, db.get_one(Account, club.account), doomed[1]),
        during="UPDATE register_access_links",
    )

    assert not isinstance(second, Exception), second
    with factory() as db:
        assert db.get(Account, club.account) is None


@pytest.mark.parametrize("how", ["keeper", "link"])
def test_a_login_cut_a_moment_earlier_is_not_linked_again_without_the_right(
    factory: sessionmaker, club: Club, settings: Settings, how: str
) -> None:
    """Linking the login a person has changes nothing, unless it was cut during the wait."""
    with factory() as db:
        helper = make_user(db, "Karteihilfe")
        add_member(db, db.get_one(Group, club.upper), helper, Role.MEMBER)
        login = db.get_one(User, club.person(db, club.anna).user_id)
        access = RegisterAccessLink(
            account_id=club.account,
            person_id=club.anna,
            token_hash="0" * 64,
            created_by_id=helper.id,
            expires_at=now() + timedelta(days=1),
        )
        db.add(access)
        db.commit()
        helper_id, login_id, link_id = helper.id, login.id, access.id

    def again(db: Session) -> None:
        """Links the login Anna had; nobody who does it may hand out the role she gets.

        :param db: Session of the request.
        """
        if how == "link":
            claim_link(db, db.get_one(RegisterAccessLink, link_id), db.get_one(User, login_id))
            return
        full = load_group_context("upper", db.get_one(User, helper_id), db)
        ctx = GroupContext(full.group, full.user, full.membership, frozenset({WRITE}))
        person = club.person(db, club.anna)
        with patch(
            "tutti.modules.mitglieder.user_link._offered", lambda db, ctx: User.id.is_not(None)
        ):
            user_link.link_user(db, ctx, person, login_id)

    _first, second = race(factory, lambda db: unlink(db, club, settings), again)

    assert isinstance(second, UserLinkError) and second.status == 403, second
    with factory() as db:
        assert club.person(db, club.anna).user_id is None


def test_a_login_cut_a_moment_earlier_is_only_linked_when_it_is_on_offer(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """The login of the sheet itself may be picked, but not when it was cut during the wait."""
    with factory() as db:
        login_id = club.person(db, club.anna).user_id

    def again(db: Session) -> None:
        """Links the login Anna had, which is not on offer for new links.

        :param db: Session of the request.
        """
        ctx, person = club.context(db), club.person(db, club.anna)
        with patch(
            "tutti.modules.mitglieder.user_link._offered", lambda db, ctx: User.id.is_(None)
        ):
            user_link.link_user(db, ctx, person, login_id)

    _first, second = race(factory, lambda db: unlink(db, club, settings), again)

    assert isinstance(second, UserLinkError) and second.status == 404, second


# --- Erasing somebody who comes back (#1227) -----------------------------------------------------


@pytest.mark.parametrize("keep", [True, False], ids=["chronicle", "nothing"])
@pytest.mark.parametrize("who", ["carl", "anna"])
def test_somebody_who_came_back_a_moment_earlier_is_not_erased(
    factory: sessionmaker, club: Club, settings: Settings, who: str, keep: bool
) -> None:
    """The time is over when the page is loaded, but not any more when the wait is."""
    person_id = getattr(club, who)
    with factory() as db:
        long_ago = today() - timedelta(days=9000)
        db.add(
            RegisterStatusPeriod(
                person_id=person_id, value_id=leaving(db, club), valid_from=long_ago
            )
        )
        erasure.set_retention(db, club.account, 12, None, keep)
        db.commit()
        assert [entry.person.id for entry in erasure.due_people(db, club.account)] == [person_id]

    def come_back(db: Session) -> None:
        """Gives the person a status of a member again.

        :param db: Session of the request.
        """
        active = select(RegisterValue.id).filter_by(kind=ValueKind.STATUS, name="Aktiv")
        ref, person = db.scalars(active).one(), club.person(db, person_id)
        periods.add_period(db, club.context(db), person, "status", ref_id=ref)

    def erase(db: Session) -> None:
        """Erases the person.

        :param db: Session of the request.
        """
        erasure.erase_person(db, club.context(db), club.person(db, person_id), settings)

    _first, second = race(factory, come_back, erase)

    assert isinstance(second, RegisterPersonError) and second.status == 409, second
    with factory() as db:
        assert club.person(db, person_id).last_name == who.capitalize()


@pytest.mark.parametrize("keep", [True, False], ids=["on", "off"])
def test_the_chronicle_setting_counts_as_it_is_after_the_wait(
    factory: sessionmaker, club: Club, settings: Settings, keep: bool
) -> None:
    """A board that has just chosen to keep the chronicle does not lose the record for good."""
    with factory() as db:
        value_id, long_ago = leaving(db, club), today() - timedelta(days=9000)
        db.add(RegisterStatusPeriod(person_id=club.carl, value_id=value_id, valid_from=long_ago))
        erasure.set_retention(db, club.account, 12, None, not keep)
        db.commit()

    def choose(db: Session) -> None:
        """Changes the setting while the record is held.

        :param db: Session of the request.
        """
        lock_row(db, club.person(db, club.carl))
        erasure.set_retention(db, club.account, 12, None, keep)

    def erase(db: Session) -> None:
        """Erases the person; the page has read the setting already.

        :param db: Session of the request.
        """
        ctx, shown = club.context(db), db.get_one(RegisterSettings, club.account)
        assert shown.keep_chronicle is not keep
        erasure.erase_person(db, ctx, club.person(db, club.carl), settings)

    _first, second = race(factory, choose, erase)

    assert not isinstance(second, Exception), second
    with factory() as db:
        assert (db.get(RegisterPerson, club.carl) is not None) == keep


# --- Deleting an account (#1227) -----------------------------------------------------------------


@pytest.fixture
def doomed(factory: sessionmaker, club: Club) -> tuple[uuid.UUID, str]:
    """Marks the club for deletion; one other account is left.

    :param factory: Sessions that really commit.
    :param club: The club.
    :return: Id of the other account, name of the club.
    """
    with factory() as db:
        other = create_account(db, "Anderer Verein", [db.get_one(User, club.keeper)])
        account = db.get_one(Account, club.account)
        account.state = AccountState.DELETION
        db.commit()
        assert len(db.scalars(select(Account)).all()) == 2
        return other.id, account.name


def test_a_deletion_does_not_wait_for_the_work_of_other_clubs(
    factory: sessionmaker, club: Club, settings: Settings, doomed: tuple[uuid.UUID, str]
) -> None:
    """Another club books and refers to its account all the time; that is none of its business."""
    other_id, name = doomed
    with factory() as busy, factory() as db:
        busy.add(RegisterValue(account_id=other_id, kind=ValueKind.AREA, name="Neu"))
        busy.flush()
        lock_books(busy, other_id)
        db.execute(text("SET lock_timeout = '2s'"))
        delete_account(db, settings, db.get_one(Account, club.account), name)
        db.commit()
        busy.commit()
    with factory() as db:
        assert db.scalars(select(Account.id)).all() == [other_id]


def test_the_last_two_accounts_do_not_go_at_the_same_time(
    factory: sessionmaker, club: Club, settings: Settings, doomed: tuple[uuid.UUID, str]
) -> None:
    """Each deletion keeps the other account, so the second one sees that only one is left."""
    other_id, name = doomed

    def delete_other(db: Session) -> None:
        """Deletes the other account, but does not commit yet.

        :param db: Session of the request.
        """
        account_deletion._hold(db, other_id)
        db.execute(delete(Account).where(Account.id == other_id))

    _first, second = race(
        factory,
        delete_other,
        lambda db: delete_account(db, settings, db.get_one(Account, club.account), name),
    )

    assert isinstance(second, AccountError), second
    with factory() as db:
        assert db.scalars(select(Account.id)).all() == [club.account]


def test_a_deletion_gives_up_when_somebody_is_always_in_the_way(
    factory: sessionmaker,
    club: Club,
    settings: Settings,
    doomed: tuple[uuid.UUID, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It says so after a number of rounds, instead of starting anew for ever."""
    monkeypatch.setattr(account_deletion, "MAX_ROUNDS", 1)
    _first, second = race(
        factory,
        lambda db: lock_books(db, club.account),
        lambda db: delete_account(db, settings, db.get_one(Account, club.account), doomed[1]),
    )

    assert isinstance(second, AccountError) and str(second) == account_deletion.IN_USE, second
    with factory() as db:
        assert db.get(Account, club.account) is not None


# --- Signing in (#1227) --------------------------------------------------------------------------


def test_nothing_is_held_while_the_picture_of_a_login_is_fetched(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """A new name takes the groups of the member; a slow provider must not hold them up."""
    with factory() as db:
        user = db.get_one(User, club.person(db, club.anna).user_id)
        claims, user_id = {"sub": user.oidc_subject, "name": "Anna Neu"}, user.id
    asked = []

    def fetch(user: User, *args: object) -> None:
        """Takes everything the login may hold, instead of asking the provider.

        :param user: Who signs in.
        :param args: The rest.
        """
        asked.append(user.display_name)
        user.picture_source = "idp"
        with factory() as other:
            other.execute(text("SET LOCAL lock_timeout = '2s'"))
            lock_groups(other, [club.lower, club.upper])
            other.execute(select(User.id).filter_by(id=user_id).with_for_update())

    with patch.object(oidc, "refresh_picture", fetch), factory() as db:
        oidc.sign_in(db, claims, settings)

    assert asked == ["Anna Neu"]
    with factory() as db:
        user = db.get_one(User, user_id)
        assert (user.display_name, user.picture_source) == ("Anna Neu", "idp")


# --- An area of a group that moves away (#1226) --------------------------------------------------


@pytest.mark.parametrize("what", ["area", "new area", "new function"])
def test_a_value_does_not_point_at_a_group_that_just_moved_away(
    factory: sessionmaker, club: Club, what: str
) -> None:
    """The account of the group is read once no move is under way any more."""
    with factory() as db:
        target = create_account(db, "Neuer Verein", [db.get_one(User, club.keeper)])
        role_id = standard_role(db, club.lower, Role.EDITOR).id
        db.commit()
        target_id = target.id

    def point(db: Session) -> None:
        """Lets a value point at the group, or at a role of it.

        :param db: Session of the request.
        """
        ctx = club.context(db)
        # The page of the lists shows the groups to choose from
        assert db.get_one(Group, club.lower).account_id == club.account
        if what == "area":
            value = db.get_one(RegisterValue, club.other_area)
            update_value(db, value, {"group_id": club.lower}, ctx)
        elif what == "new area":
            create_value(db, club.account, ValueKind.AREA, "Neu", group_id=club.lower, ctx=ctx)
        else:
            create_value(db, club.account, ValueKind.FUNCTION, "Neu", role_id=role_id, ctx=ctx)

    _first, second = race(
        factory,
        lambda db: move_group(db, db.get_one(Group, club.lower), db.get_one(Account, target_id)),
        point,
    )

    assert isinstance(second, RegisterValueError) and second.status == 404, second
    with factory() as db:
        assert not db.scalars(select(RegisterValue).filter_by(group_id=club.lower)).all()
        pointing = select(RegisterValue).filter_by(account_id=club.account, role_id=role_id)
        assert not db.scalars(pointing).all()


# --- Loans of somebody who leaves (#1221) --------------------------------------------------------


@pytest.mark.parametrize(
    "how", ["leaves", "removed", "area ends", "area moves", "all end", "unlinked", "round"]
)
def test_a_loan_comes_back_while_its_member_leaves(
    factory: sessionmaker, club: Club, settings: Settings, how: str
) -> None:
    """The end of a membership takes the loans before the group, as a return does."""
    by_hand = how in ("leaves", "removed")
    with factory() as db:
        group = db.get_one(Group, club.lower)
        switch_modules(db, group, {"mitglieder", "organisation", "inventar"})
        if by_hand:
            user_id = add_member(db, group, make_user(db, "Dora")).user_id
        else:
            user_id = club.person(db, club.anna).user_id
        member = db.scalars(
            select(Membership).filter_by(group_id=club.lower, user_id=user_id)
        ).one()
        item = make_inventory_item(db, group, "Tuba")
        keeper = db.get_one(User, club.keeper)
        ctx = load_group_context("lower", keeper, db)
        loan = issue_loan(
            db, ctx, ITEM_LOANS, item.id, recipient="Mitglied", membership_id=member.id
        )
        if how == "round":
            club.period(db, club.lower).valid_to = today() - timedelta(days=1)
        db.commit()
        loan_id, member_id = loan.id, member.id

    def take(db: Session) -> tuple[GroupContext, Loan]:
        """Loads the loan for a return, which locks it.

        :param db: Session of the request.
        :return: The context and the loan.
        """
        ctx = load_group_context("lower", db.get_one(User, club.keeper), db)
        return ctx, loan_in_group(db, ctx, loan_id)[0]

    def end(db: Session) -> None:
        """Ends the membership.

        :param db: Session of the request.
        """
        if by_hand:
            group, member = db.get_one(Group, club.lower), db.get_one(Membership, member_id)
            if how == "leaves":
                leave_group(db, group, member)
            else:
                check_removal(db, group, member, may_remove_owner=True)
                remove_member(db, group, member, Actor.of(db.get_one(User, club.keeper)))
        elif how == "area ends":
            ctx, person = club.context(db), club.person(db, club.anna)
            changes = {"valid_to": today() - timedelta(days=1)}
            row = club.period(db, club.lower)
            periods.update_period(db, ctx, person, "areas", row, changes)
        elif how == "area moves":
            update_value(db, club.area(db, club.lower), {"group_id": None}, club.context(db))
        elif how == "all end":
            end_all(db, club, settings)
        elif how == "unlinked":
            unlink(db, club, settings)
        else:
            sync_account(db, db.get_one(Account, club.account))

    _first, second = race(factory, take, end, then=lambda db: return_loan(db, *take(db)))

    assert second is None, second
    with factory() as db:
        loan = db.get_one(Loan, loan_id)
        assert (loan.returned_on, loan.recipient_membership_id) == (today(), None)
        assert db.get(Membership, member_id) is None


def test_a_loan_made_during_the_wait_counts(factory: sessionmaker, club: Club) -> None:
    """Whoever leaves holds the loan made a moment earlier as well before the group."""
    found: list[set[uuid.UUID]] = []
    with factory() as db:
        group = db.get_one(Group, club.lower)
        switch_modules(db, group, {"mitglieder", "organisation", "inventar"})
        member_id = add_member(db, group, make_user(db, "Dora")).id
        item_id = make_inventory_item(db, group, "Tuba").id
        db.commit()

    def lend(db: Session) -> uuid.UUID:
        """Hands the item to the member.

        :param db: Session of the request.
        :return: Id of the loan.
        """
        ctx = load_group_context("lower", db.get_one(User, club.keeper), db)
        return issue_loan(
            db, ctx, ITEM_LOANS, item_id, recipient="Dora", membership_id=member_id
        ).id

    def leave(db: Session) -> None:
        """The member leaves; notes which loans it locks.

        :param db: Session of the request.
        """
        with patch("tutti.change_seq._lock_loans", lambda session, ids: found.append(set(ids))):
            leave_group(db, db.get_one(Group, club.lower), db.get_one(Membership, member_id))

    loan_id, second = race(factory, lend, leave)

    assert second is None, second
    assert {loan_id} in found


# --- What is known of a member after the wait (#1241) --------------------------------------------


@pytest.mark.parametrize(
    ("how", "meanwhile", "expected"),
    [
        ("leave", "taken over", {"web": 303, "api": 409}),
        ("remove", "taken over", {"web": 400, "api": 409}),
        ("remove", "owner", {"web": 403, "api": 403}),
        ("remove", "roles right lost", {"web": 403, "api": 403}),
        ("remove", "admin right lost", {"web": 403, "api": 403}),
        ("leave", "gone", {"web": 404, "api": 404}),
        ("remove", "gone", {"web": 404, "api": 404}),
    ],
)
@pytest.mark.parametrize("way", ["web", "api"])
def test_the_end_of_a_membership_goes_by_what_is_true_after_the_wait(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    way: str,
    how: str,
    meanwhile: str,
    expected: dict[str, int],
) -> None:
    """Neither the member nor the caller is judged by what the request read at its beginning."""
    with factory() as db:
        group, iris = make_club(db)
        caller = api_member(db, group)
        owner = db.scalars(select(GroupRole).filter_by(group_id=group.id, key=BOARD_KEY)).one()
        admin = GroupRole(group_id=group.id, name="Aufnahme")
        admin.permissions = [RolePermission(permission="gruppe.verwalten")]
        db.add(admin)
        caller.roles = [admin]
        # Else the request may wait there already, before it has read anything
        caller.last_seen_on = today()
        if meanwhile == "roles right lost":
            caller.roles.append(owner)
        dora = add_member(db, group, make_user(db, "Dora"), Role.MEMBER)
        if meanwhile == "roles right lost":
            dora.roles.append(owner)
        db.commit()
        target_id = (caller if how == "leave" else dora).id
        caller_id, group_id, iris_id = caller.id, group.id, iris.id
        user_id, admin_id, owner_role = caller.user_id, admin.id, owner.id
        member_role = standard_role(db, group.id, Role.MEMBER).id

    def change(db: Session) -> None:
        """Changes the member or the caller a moment earlier.

        :param db: Session of the other request.
        """
        group, target = db.get_one(Group, group_id), db.get_one(Membership, target_id)
        actor = Actor.of(db.get_one(User, iris_id))
        if meanwhile == "taken over":
            lock_group(db, group)
            assert switch_modules(db, group, {"mitglieder"}) == ["mitglieder"]
            assert target.source == MembershipSource.REGISTER
        elif meanwhile == "gone":
            check_removal(db, group, target, may_remove_owner=True)
            remove_member(db, group, target, actor)
        elif meanwhile == "owner":
            set_member_roles(db, group, target, {owner_role}, actor)
        else:
            left = {admin_id} if meanwhile == "roles right lost" else {member_role}
            set_member_roles(db, group, db.get_one(Membership, caller_id), left, actor)

    client, headers = signed_in(app, factory, settings, user_id, way)

    def end(db: Session) -> int:
        """Sends the request, which works in a session of its own.

        :param db: Unused session of the helper.
        :return: Status code of the answer.
        """
        if way == "web":
            page = f"admin/members/{target_id}/remove" if how == "remove" else "leave"
            return client.post(f"/g/{SLUG}/{page}").status_code
        if how == "leave":
            return client.post(f"/api/v1/g/{SLUG}/leave", headers=headers).status_code
        return client.delete(f"/api/v1/g/{SLUG}/members/{target_id}", headers=headers).status_code

    _first, second = race(factory, change, end)

    assert second == expected[way], second
    with factory() as db:
        assert (db.get(Membership, target_id) is None) == (meanwhile == "gone")


# --- Uploads of the committee (#1227) ------------------------------------------------------------


@pytest.mark.parametrize("meanwhile", ["nothing", "confidential", "closed", "deleted"])
@pytest.mark.parametrize("way", ["web", "api"])
def test_a_file_of_the_committee_is_read_before_the_group_is_held(
    app: FastAPI, factory: sessionmaker, settings: Settings, way: str, meanwhile: str
) -> None:
    """Drawing the preview holds up nobody, and what changes meanwhile counts."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        user = committee_writer(db, group)
        meeting = make_committee_meeting(db, group)
        item = make_committee_item(db, group, make_committee_section(db, group, meeting))
        meeting_id, item_id, group_id, user_id = meeting.id, item.id, group.id, user.id

    def change(db: Session) -> None:
        """Lets somebody else change what the upload is for.

        :param db: Session of the other request, which holds the group.
        """
        if meanwhile == "confidential":
            db.get_one(CommitteeItem, item_id).confidential = True
        elif meanwhile == "closed":
            db.get_one(CommitteeMeeting, meeting_id).status = MeetingStatus.FINAL
        elif meanwhile == "deleted":
            db.delete(db.get_one(CommitteeMeeting, meeting_id))

    target = f"/meetings/{meeting_id}/documents"
    fields = {"item" if way == "web" else "item_id": str(item_id)}
    status, seen = send_file(app, factory, settings, user_id, group_id, way, target, fields, change)

    refused = {"nothing": None, "confidential": 404, "closed": 409, "deleted": 404}[meanwhile]
    done = 303 if way == "web" else 201
    if way == "web" and meanwhile == "closed":
        refused = 303  # Back to the page with a message
    assert (seen, status) == (1, refused or done)
    with factory() as db:
        stored = db.scalars(select(CommitteeDocument)).all()
        assert len(stored) == (1 if meanwhile == "nothing" else 0)
        files = [path for path in settings.data_dir.rglob("*") if path.suffix in (".pdf", ".jpg")]
        assert len(files) == 2 * len(stored)


@pytest.mark.parametrize("way", ["web", "api"])
def test_old_minutes_are_read_before_the_group_is_held(
    app: FastAPI, factory: sessionmaker, settings: Settings, way: str
) -> None:
    """The same goes for the file of minutes that are taken over."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        user_id, group_id = committee_writer(db, group).id, group.id
    fields = {"day": "2020-03-04", "title": "Sitzung März 2020"}

    status, seen = send_file(
        app, factory, settings, user_id, group_id, way, "/meetings/import", fields, lambda db: None
    )

    assert (seen, status) == (1, 303 if way == "web" else 201)
    with factory() as db:
        document = db.scalars(select(CommitteeDocument)).one()
        assert document.meeting_id == db.scalars(select(CommitteeMeeting.id)).one()
        assert (settings.data_dir / documents.file_key(document)).is_file()


@pytest.mark.parametrize(
    ("path", "lost", "refused"),
    [
        ("documents", "schreiben", 403),
        ("documents", "vertraulich", 404),
        ("documents", "membership", 404),
        ("import", "schreiben", 403),
        ("import", "vertraulich", 403),
        ("import", "freigeben", None),
    ],
)
@pytest.mark.parametrize("way", ["web", "api"])
def test_a_right_taken_away_while_the_file_is_read_counts(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    way: str,
    path: str,
    lost: str,
    refused: int | None,
) -> None:
    """The rights are those after the lock, and nothing is left of a refused file."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        user = committee_writer(db, group, "vertraulich", "freigeben")
        meeting = make_committee_meeting(db, group)
        item = make_committee_item(db, group, make_committee_section(db, group, meeting))
        item.confidential = lost == "vertraulich"
        db.commit()
        meeting_id, item_id, group_id, user_id = meeting.id, item.id, group.id, user.id

    def take_away(db: Session) -> None:
        """Takes the right or the membership away.

        :param db: Session of the other request, which holds the group.
        """
        if lost == "membership":
            db.execute(delete(Membership).filter_by(user_id=user_id, group_id=group_id))
        else:
            db.execute(delete(RolePermission).filter_by(permission=f"ausschuss.{lost}"))

    if path == "documents":
        target = f"/meetings/{meeting_id}/documents"
        fields = {"item" if way == "web" else "item_id": str(item_id)}
    else:
        target = "/meetings/import"
        fields = {"day": "2020-03-04", "title": "Sitzung März 2020"}
        if lost == "vertraulich":
            fields["confidential"] = "1"
    status, seen = send_file(
        app, factory, settings, user_id, group_id, way, target, fields, take_away
    )

    assert (seen, status) == (1, refused or (303 if way == "web" else 201))
    with factory() as db:
        stored = db.scalars(select(CommitteeDocument)).all()
        files = [path for path in settings.data_dir.rglob("*") if path.suffix in (".pdf", ".jpg")]
        assert (len(stored), len(files)) == ((0, 0) if refused else (1, 2))
        if not refused:
            imported = db.get_one(CommitteeMeeting, stored[0].meeting_id)
            assert imported.status == MeetingStatus.REVIEW


def committee_writer(db: Session, group: Group, *more: str) -> User:
    """Adds the member behind the token of the tests, who writes but sees nothing confidential.

    :param db: Database session, committed.
    :param group: The group.
    :param more: Further rights of the committee.
    :return: The user.
    """
    member = api_member(db, group)
    role = GroupRole(group_id=group.id, name="Schriftführung")
    rights = ["lesen", "schreiben", *more]
    role.permissions = [RolePermission(permission=f"ausschuss.{right}") for right in rights]
    db.add(role)
    member.roles = [role]
    db.commit()
    return member.user


def signed_in(
    app: FastAPI, factory: sessionmaker, settings: Settings, user_id: uuid.UUID, way: str
) -> tuple[TestClient, dict[str, str]]:
    """Signs somebody in, each of whose requests has a session of its own, as in production.

    :param app: App under test.
    :param factory: Sessions that really commit.
    :param settings: Settings of the app.
    :param user_id: Who signs in; for the API the user behind the token of the tests.
    :param way: ``web`` or ``api``.
    :return: The client and the headers of its requests.
    """

    def own_session() -> Iterator[Session]:
        """Opens the session of one request.

        :return: Iterator yielding the session.
        """
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = own_session
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    client = TestClient(app, follow_redirects=False)
    if way == "api":
        return client, bearer(idp.token())
    with factory() as db:
        log_in(client, db.get_one(User, user_id), settings)
    return client, {}


def send_file(
    app: FastAPI,
    factory: sessionmaker,
    settings: Settings,
    user_id: uuid.UUID,
    group_id: uuid.UUID,
    way: str,
    path: str,
    fields: dict[str, str],
    change: Callable[[Session], None],
) -> tuple[int, int]:
    """Uploads a PDF while somebody else takes the group just as the preview is drawn.

    :param app: App under test.
    :param factory: Sessions that really commit.
    :param settings: Settings of the app.
    :param user_id: Who uploads.
    :param group_id: The group.
    :param way: ``web`` or ``api``.
    :param path: Path below the committee.
    :param fields: The other fields of the form.
    :param change: What the other request changes.
    :return: Status code and how many files were prepared.
    """
    seen = []

    def prepare(content: bytes, kind: AttachmentKind) -> PreparedFile:
        """Prepares the file after another request has changed something in the group.

        :param content: The bytes.
        :param kind: Kind of the document.
        :return: The prepared file.
        """
        seen.append(kind)
        with factory() as other:
            other.execute(text("SET LOCAL lock_timeout = '2s'"))
            lock_groups(other, [group_id])
            change(other)
            other.commit()
        return prepare_file(content, kind)

    client, headers = signed_in(app, factory, settings, user_id, way)
    base = f"{'/api/v1' if way == 'api' else ''}/g/{SLUG}/committee"
    name = "files" if way == "web" and path != "/meetings/import" else "file"
    with patch.object(documents, "prepare_file", prepare):
        answer = client.post(
            base + path,
            data=fields,
            files={name: ("angebot.pdf", pdf_bytes(), "application/pdf")},
            headers=headers,
        )
    return answer.status_code, len(seen)
