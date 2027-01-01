# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of a group with the card index that moves to another account (#1041).

The card index stays with the club. The group keeps its members and their roles, by hand from then
on, and nothing points from one account into the other. All names are invented.
"""

import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import count_queries, log_in
from tests.register_link_helpers import (
    area_of,
    give_area,
    make_club,
    make_person,
    membership_of,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import AccountError, create_account, move_group
from tutti.groups.module_export import (
    CORE_KEY,
    create_module_export,
    module_export_in_group,
    module_export_running,
)
from tutti.groups.role_admin import Actor, create_role
from tutti.history.service import record_event
from tutti.models import (
    Account,
    Group,
    Loan,
    Membership,
    MembershipSource,
    ObjectEvent,
    PlanningPerson,
    RecipientKind,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterValue,
    Role,
    RoleSource,
    User,
    ValueKind,
    membership_roles,
)
from tutti.modules import switch_modules
from tutti.modules.buchhaltung.history import ENTRY_KIND
from tutti.modules.buchhaltung.years import create_fiscal_year
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.membership_sync import sync_account_due, sync_login, sync_person


class Club:
    """A club with two groups; one member of the first holds a role through a function.

    :param db: Database session of the test.
    """

    def __init__(self, db: Session) -> None:
        """Builds the club and brings the memberships up to date.

        :param db: Database session of the test.
        """
        self.db = db
        self.group, self.youth = make_club(db, "kapelle", "jugend")
        self.account: Account = self.group.account
        self.owner = make_user(db, "Vorstandsfrau")
        add_member(db, self.group, self.owner, Role.MEMBER, extra_roles=("board",))
        self.user = make_user(db, "Erika Muster")
        self.person = make_person(db, self.account, "1", user=self.user)
        self.role = create_role(db, self.group, "Kasse", [], Actor.of(self.owner))
        self.function = RegisterValue(
            account_id=self.account.id,
            kind=ValueKind.FUNCTION,
            name="Kassenwart Test",
            role_id=self.role.id,
        )
        db.add(self.function)
        db.flush()
        since = today() - timedelta(days=30)
        for group in (self.group, self.youth):
            give_area(db, self.person, group, since)
        db.add(
            RegisterFunctionPeriod(
                person_id=self.person.id, value_id=self.function.id, valid_from=since
            )
        )
        db.flush()
        sync_person(db, self.person)
        db.commit()
        self.target = create_account(db, "Brassband Musterhausen", [self.owner])

    def members(self, group: Group) -> int:
        """Counts the members of a group.

        :param group: The group.
        :return: Number of memberships.
        """
        return self.db.scalar(
            select(func.count()).select_from(Membership).where(Membership.group_id == group.id)
        )

    def role_source(self, user: User) -> RoleSource | None:
        """Reads where the role "Kasse" of a member comes from.

        :param user: The member.
        :return: The source, ``None`` when the member does not hold the role.
        """
        return self.db.scalar(
            select(membership_roles.c.source)
            .join(Membership, Membership.id == membership_roles.c.membership_id)
            .where(Membership.user_id == user.id, membership_roles.c.role_id == self.role.id)
        )


@pytest.fixture
def club(db_session: Session) -> Club:
    """Builds the club.

    :param db_session: Database session of the test.
    :return: The club.
    """
    return Club(db_session)


def test_members_and_roles_survive_the_move(db_session: Session, club: Club) -> None:
    """Neither the nightly round nor a login throws anybody out of the group that moved."""
    assert membership_of(db_session, club.group, club.user).source == MembershipSource.REGISTER
    assert club.role_source(club.user) == RoleSource.REGISTER
    before = club.members(club.group)

    move_group(db_session, club.group, club.target)
    db_session.commit()
    db_session.expire_all()
    sync_account_due(db_session, today())
    sync_login(db_session, club.user, today())

    assert club.members(club.group) == before
    assert membership_of(db_session, club.group, club.user).source == MembershipSource.MANUAL
    assert club.role_source(club.user) == RoleSource.MANUAL


def test_the_card_index_stays_with_the_old_club(db_session: Session, club: Club) -> None:
    """The module goes off in the group; the other group keeps it, its people and its members."""
    area, function = area_of(db_session, club.group), club.function
    move_group(db_session, club.group, club.target)
    db_session.commit()
    db_session.expire_all()

    assert "mitglieder" not in club.group.enabled_modules
    assert "mitglieder" in club.youth.enabled_modules
    assert area.account_id == function.account_id == club.account.id
    assert (area.group_id, function.role_id) == (None, None)
    assert area_of(db_session, club.youth).group_id == club.youth.id
    assert membership_of(db_session, club.youth, club.user).source == MembershipSource.REGISTER
    assert db_session.scalar(select(RegisterPerson.account_id)) == club.account.id


def test_loans_and_helpers_no_longer_point_at_the_old_club(db_session: Session, club: Club) -> None:
    """The names stay, the links to a person of another club go; the other group keeps its own."""
    for group in (club.group, club.youth):
        db_session.add(
            Loan(
                group_id=group.id,
                kind="noten.score_set",
                object_id=uuid.uuid4(),
                recipient_kind=RecipientKind.REGISTER,
                recipient_register_person_id=club.person.id,
                recipient_name="Erika Muster",
                issued_on=today(),
            )
        )
        db_session.add(
            PlanningPerson(group_id=group.id, last_name="Muster", register_person_id=club.person.id)
        )
    db_session.commit()

    move_group(db_session, club.group, club.target)
    db_session.commit()
    db_session.expire_all()

    loans = {loan.group_id: loan for loan in db_session.scalars(select(Loan))}
    helpers = {helper.group_id: helper for helper in db_session.scalars(select(PlanningPerson))}
    assert loans[club.group.id].recipient_register_person_id is None
    assert loans[club.group.id].recipient_name == "Erika Muster"
    assert helpers[club.group.id].register_person_id is None
    assert loans[club.youth.id].recipient_register_person_id == club.person.id
    assert helpers[club.youth.id].register_person_id == club.person.id


def test_links_go_also_while_the_module_is_off(db_session: Session, club: Club) -> None:
    """A group that had switched the module off is still an area of the card index."""
    area = area_of(db_session, club.group)
    club.group.enabled_modules = [k for k in club.group.enabled_modules if k != "mitglieder"]
    db_session.commit()

    move_group(db_session, club.group, club.target)
    db_session.commit()

    assert area.group_id is None


def test_the_own_account_changes_nothing(db_session: Session, club: Club) -> None:
    """Assigning a group to the account it is in keeps the module and every link."""
    move_group(db_session, club.group, club.account)
    db_session.commit()

    assert "mitglieder" in club.group.enabled_modules
    assert area_of(db_session, club.group).group_id == club.group.id


def test_the_app_admin_reads_what_was_switched_off(
    client: TestClient, db_session: Session, club: Club, settings: Settings
) -> None:
    """The page names the module, otherwise nobody would know why the menu entry is gone."""
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)
    response = client.post(
        f"/admin/accounts/{club.target.id}/groups", data={"group_id": str(club.group.id)}
    )
    assert response.status_code == 200
    assert "die Daten bleiben beim alten Konto: Mitgliederverwaltung" in response.text


def test_the_history_of_club_data_stays_in_the_club(db_session: Session, club: Club) -> None:
    """Names and amounts of the old club never end up in the export of the new one."""
    person, entry, item = club.person.id, uuid.uuid4(), uuid.uuid4()
    for kind, object_id in (
        (PERSON_KIND, person),
        (ENTRY_KIND, entry),
        ("inventar.item", item),
    ):
        record_event(
            db_session,
            group_id=club.group.id,
            kind=kind,
            object_id=object_id,
            event="updated",
            data={"last_name": ["Muster", "Beispiel"]},
        )
    db_session.commit()

    move_group(db_session, club.group, club.target)
    db_session.commit()
    db_session.expire_all()

    groups = {
        event.object_id: event.group_id
        for event in db_session.scalars(
            select(ObjectEvent).where(ObjectEvent.object_id.in_([person, entry, item]))
        )
    }
    assert groups == {person: club.youth.id, entry: club.youth.id, item: club.group.id}


def test_the_history_goes_to_a_group_that_has_the_module(db_session: Session, club: Club) -> None:
    """Not to the first by name, where nobody with the module would look for it."""
    make_group(db_session, "aaa", account=club.account)
    record_event(
        db_session, group_id=club.group.id, kind=PERSON_KIND, object_id=club.person.id, event="note"
    )
    db_session.commit()

    move_group(db_session, club.group, club.target)
    db_session.commit()

    groups = db_session.scalars(
        select(ObjectEvent.group_id).where(ObjectEvent.object_id == club.person.id)
    )
    assert set(groups) == {club.youth.id}


@pytest.fixture
def lonely(db_session: Session, club: Club) -> Group:
    """Builds a club whose only group holds a history of the card index.

    :param db_session: Database session of the test.
    :param club: Club that offers the target account.
    :return: The only group.
    """
    account = create_account(db_session, "Einzelverein", [club.owner])
    group = make_group(db_session, "einzel", account=account)
    switch_modules(db_session, group, ["noten", "mitglieder"])
    record_event(
        db_session, group_id=group.id, kind=PERSON_KIND, object_id=uuid.uuid4(), event="created"
    )
    db_session.commit()
    return group


def test_the_last_group_of_a_club_with_a_card_index_stays(
    db_session: Session, club: Club, lonely: Group
) -> None:
    """Nobody could reach the card index any more; with a second group the move works."""
    account_id = lonely.account_id
    with pytest.raises(AccountError):
        move_group(db_session, lonely, club.target)
    db_session.rollback()
    assert lonely.account_id == account_id
    assert "mitglieder" in lonely.enabled_modules

    make_group(db_session, "zweite", account=lonely.account)
    move_group(db_session, lonely, club.target)
    assert lonely.account_id == club.target.id


@pytest.mark.parametrize("what", ["people", "books"])
def test_data_without_a_history_keep_the_last_group_too(
    db_session: Session, club: Club, what: str
) -> None:
    """Imported people and books without an entry would stay in an account without a group."""
    account = create_account(db_session, "Einzelverein", [club.owner])
    group = make_group(db_session, "einzel", account=account)
    if what == "people":
        make_person(db_session, account, "1")
    else:
        switch_modules(db_session, group, ["buchhaltung"])
        create_fiscal_year(db_session, account.id)
    db_session.commit()
    # Only that the module was switched on (#1458), nothing of the people or books
    kinds = db_session.scalars(select(ObjectEvent.kind).where(ObjectEvent.group_id == group.id))
    assert set(kinds) <= {"gruppe.settings"}

    with pytest.raises(AccountError, match="lege zuerst eine weitere an"):
        move_group(db_session, group, club.target)
    db_session.rollback()

    make_group(db_session, "zweite", account=account)
    move_group(db_session, group, club.target)
    assert group.account_id == club.target.id


def test_books_that_were_only_switched_on_hold_nobody_back(db_session: Session, club: Club) -> None:
    """What the module prepares by itself is nothing anybody would miss."""
    group = make_group(
        db_session, "einzel", account=create_account(db_session, "Einzelverein", [club.owner])
    )
    switch_modules(db_session, group, ["buchhaltung"])
    move_group(db_session, group, club.target)
    assert group.account_id == club.target.id


def test_page_and_api_explain_why_the_last_group_stays(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    club: Club,
    lonely: Group,
    settings: Settings,
) -> None:
    """Both name the way out instead of failing."""
    account_id, group_id, target_id = lonely.account_id, str(lonely.id), club.target.id
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)
    page = client.post(f"/admin/accounts/{target_id}/groups", data={"group_id": group_id})
    assert "lege zuerst eine weitere an" in page.text
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    answer = client.post(
        f"/api/v1/admin/accounts/{target_id}/groups",
        json={"group_id": group_id},
        headers=bearer(idp.token(groups=["tutti-admins"])),
    )
    assert answer.status_code == 409
    assert "lege zuerst eine weitere an" in answer.json()["detail"]["message"]
    db_session.expire_all()
    assert db_session.get_one(Group, uuid.UUID(group_id)).account_id == account_id


def test_exports_built_before_the_move_stay_behind(db_session: Session, club: Club) -> None:
    """A finished ZIP holds data of the old club; the new one neither sees nor waits for it."""
    export = create_module_export(db_session, club.group, CORE_KEY, club.owner, [])
    db_session.commit()
    assert module_export_in_group(db_session, club.group, CORE_KEY, export.id) is not None

    move_group(db_session, club.group, club.target)
    db_session.commit()

    assert module_export_in_group(db_session, club.group, CORE_KEY, export.id) is None
    assert not module_export_running(db_session, club.group, CORE_KEY)


def test_many_people_in_one_flush_cost_no_more_queries(db_session: Session, club: Club) -> None:
    """The listener asks once for all of them which club they are in and where the groups are."""
    account_id, group_id = club.account.id, club.group.id

    def reads(numbers: range) -> int:
        """Writes an event of new people, all in one flush.

        :param numbers: Member numbers of the people.
        :return: How many reads the flush needed.
        """
        account = db_session.get_one(Account, account_id)
        ids = [make_person(db_session, account, str(number)).id for number in numbers]
        db_session.commit()
        # Nothing of the people is loaded, as after a savepoint that was taken back
        db_session.expunge_all()
        group = db_session.get_one(Group, group_id)
        for person_id in ids:
            record_event(
                db_session,
                group_id=group.id,
                kind=PERSON_KIND,
                object_id=person_id,
                event="updated",
            )
        with count_queries(db_session.connection()) as statements:
            db_session.flush()
        return len(statements)

    # The accounts of the people, the lock, the groups
    assert reads(range(10, 12)) == reads(range(20, 40)) == 3
