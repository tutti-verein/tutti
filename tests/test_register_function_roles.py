# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the roles that functions of the card index give (#714).

A running function period whose value points at a role gives the linked member that role while it
runs (``membership_roles.source = register``) and takes it away when it ends. Covers the sync and
its triggers, manual roles that stay, the last owner who keeps a role, the refusals on the role
and member pages and in the API, the switch-off of the module, the audit log, the export and the
demo seed. All names are invented.
"""

from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.register_link_helpers import (
    give_area,
    keeper_context,
    make_club,
    make_person,
    membership_of,
)
from tutti.access import ROLES_ADMIN, GroupContext
from tutti.api.groups import refused
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.core_tables import core_tables
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    RoleProblem,
    create_role,
    log_detail,
    remove_role_member,
    set_member_roles,
)
from tutti.groups.roles import standard_role
from tutti.models import (
    Account,
    AccountState,
    Group,
    GroupRole,
    MembershipSource,
    RegisterFunctionPeriod,
    RegisterPerson,
    RegisterValue,
    Role,
    RoleAuditEntry,
    RoleSource,
    User,
    ValueKind,
    membership_roles,
)
from tutti.modules import member_sheet_links, switch_modules
from tutti.modules.mitglieder import periods
from tutti.modules.mitglieder.access import READ, WRITE
from tutti.modules.mitglieder.membership_sync import (
    kept_roles,
    sync_account,
    sync_account_due,
    sync_person,
)
from tutti.modules.mitglieder.user_link import unlink_user
from tutti.modules.mitglieder.values import update_value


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


def day() -> date:
    """Returns the local day at call time, never at import (#807)."""
    return today()


class Setup:
    """A club with one group, a linked member with a register membership and a function.

    :param db: Database session of the test.
    """

    def __init__(self, db: Session) -> None:
        """Builds the club: group, role "Kasse", function "Kassier(in)", linked person.

        :param db: Database session of the test.
        """
        self.db = db
        (self.group,) = make_club(db, "kapelle")
        self.account: Account = self.group.account
        self.user = make_user(db, "Erika Muster")
        self.person = make_person(db, self.account, "1", user=self.user)
        give_area(db, self.person, self.group, day() - timedelta(days=100))
        self.owner = make_user(db, "Vorstandsfrau")
        self.owner_membership = add_member(
            db, self.group, self.owner, Role.MEMBER, extra_roles=("board",)
        )
        self.role = create_role(db, self.group, "Kasse", [], Actor.of(self.owner))
        self.function = self.make_function("Kassier(in)", self.role)
        db.commit()
        sync_person(db, self.person)

    def make_function(self, name: str, role: GroupRole | None) -> RegisterValue:
        """Creates a function value, optionally pointing at a role.

        :param name: Name of the function.
        :param role: The role it gives, ``None`` for none.
        :return: The value.
        """
        # The default lists of the module may have the function already
        value = self.db.scalar(
            select(RegisterValue).where(
                RegisterValue.account_id == self.account.id,
                RegisterValue.kind == ValueKind.FUNCTION,
                RegisterValue.name == name,
            )
        )
        if value is None:
            value = RegisterValue(account_id=self.account.id, kind=ValueKind.FUNCTION, name=name)
            self.db.add(value)
        value.role_id = role.id if role else None
        self.db.flush()
        return value

    def hold(
        self,
        value: RegisterValue | None = None,
        valid_from: date | None = None,
        valid_to: date | None = None,
        person: RegisterPerson | None = None,
    ) -> RegisterFunctionPeriod:
        """Gives a person a function for a time, without any sync.

        :param value: The function, "Kassier(in)" by default.
        :param valid_from: Start day, 30 days ago by default.
        :param valid_to: End day, ``None`` while it runs.
        :param person: The person, the member by default.
        :return: The period.
        """
        period = RegisterFunctionPeriod(
            person_id=(person or self.person).id,
            value_id=(value or self.function).id,
            valid_from=valid_from or day() - timedelta(days=30),
            valid_to=valid_to,
        )
        self.db.add(period)
        self.db.flush()
        return period

    def roles(self, user: User | None = None) -> dict[str, RoleSource]:
        """Reads the role names of a member with their source, fresh from the database.

        :param user: The user, the linked member by default.
        :return: Source by role name.
        """
        membership = membership_of(self.db, self.group, user or self.user)
        rows = self.db.execute(
            select(GroupRole.name, membership_roles.c.source)
            .join(membership_roles, membership_roles.c.role_id == GroupRole.id)
            .where(membership_roles.c.membership_id == membership.id)
        )
        return {name: RoleSource(source) for name, source in rows}

    def audit(self, action: str) -> list[RoleAuditEntry]:
        """Lists the audit entries of one action in the group, oldest first.

        :param action: Action key.
        :return: The entries.
        """
        return list(
            self.db.scalars(
                select(RoleAuditEntry)
                .where(RoleAuditEntry.group_id == self.group.id, RoleAuditEntry.action == action)
                .order_by(RoleAuditEntry.at)
            )
        )

    def rights_version(self) -> int:
        """Reads the counter that invalidates cached rights of the group.

        :return: ``groups.rights_version`` fresh from the database.
        """
        self.db.expire_all()
        return self.db.scalar(select(Group.rights_version).where(Group.id == self.group.id))


def test_a_running_function_gives_its_role_as_register_role(db_session: Session) -> None:
    env = Setup(db_session)
    before = env.rights_version()
    env.hold()

    result = sync_person(db_session, env.person)

    assert (result.roles_added, result.roles_removed) == (1, 0)
    assert env.roles() == {"Mitglied": RoleSource.MANUAL, "Kasse": RoleSource.REGISTER}
    assert env.rights_version() > before
    (entry,) = env.audit("member.role_added")
    assert entry.subject == "Erika Muster"
    assert entry.detail_data == {"role": "Kasse", "function": "Kassier(in)"}
    assert log_detail(entry) == "Kasse (aus Funktion Kassier(in))"
    # Idempotent: a second run changes nothing and writes nothing
    assert not sync_person(db_session, env.person).changed
    assert len(env.audit("member.role_added")) == 1


def test_a_function_that_ended_yesterday_removes_the_role_in_the_daily_round(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    env.hold(valid_from=day() - timedelta(days=30), valid_to=day() + timedelta(days=1))
    sync_person(db_session, env.person)
    assert "Kasse" in env.roles()
    before = env.rights_version()

    # The last day still counts, the day after does not: only the calendar changed
    assert not sync_account_due(db_session, day() + timedelta(days=1)).changed
    result = sync_account_due(db_session, day() + timedelta(days=2))

    assert result.roles_removed == 1
    assert env.roles() == {"Mitglied": RoleSource.MANUAL}
    assert env.rights_version() > before
    (entry,) = env.audit("member.role_removed")
    assert entry.detail_data == {"role": "Kasse", "function": "Kassier(in)"}


def test_a_future_function_gives_nothing_until_it_starts(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold(valid_from=day() + timedelta(days=3))

    assert not sync_account_due(db_session, day()).changed
    assert env.roles() == {"Mitglied": RoleSource.MANUAL}

    assert sync_account_due(db_session, day() + timedelta(days=3)).roles_added == 1
    assert env.roles()["Kasse"] == RoleSource.REGISTER


def test_a_manual_role_stays_when_the_function_with_the_same_role_ends(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    membership = membership_of(db_session, env.group, env.user)
    set_member_roles(
        db_session,
        env.group,
        membership,
        [*(role.id for role in membership.roles), env.role.id],
        Actor.of(env.owner),
    )
    period = env.hold(valid_to=None)
    db_session.commit()

    # The role is held by hand already: manual wins, nothing is added or logged
    assert not sync_person(db_session, env.person).changed
    assert env.roles()["Kasse"] == RoleSource.MANUAL

    period.valid_to = day() - timedelta(days=1)
    result = sync_person(db_session, env.person)

    assert (result.roles_added, result.roles_removed) == (0, 0)
    assert env.roles() == {"Mitglied": RoleSource.MANUAL, "Kasse": RoleSource.MANUAL}
    assert not env.audit("member.role_removed")


def test_a_manual_role_removed_by_hand_while_the_function_runs_comes_back(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    membership = membership_of(db_session, env.group, env.user)
    set_member_roles(
        db_session,
        env.group,
        membership,
        [*(role.id for role in membership.roles), env.role.id],
        Actor.of(env.owner),
    )
    env.hold()
    sync_person(db_session, env.person)
    assert env.roles()["Kasse"] == RoleSource.MANUAL

    remove_role_member(db_session, env.group, env.role, membership, Actor.of(env.owner))
    assert "Kasse" not in env.roles()
    result = sync_person(db_session, env.person)

    assert result.roles_added == 1
    assert env.roles()["Kasse"] == RoleSource.REGISTER


def test_the_last_owner_keeps_the_role_and_the_person_sheet_can_list_it(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    board = standard_role(db_session, env.group.id, "board")
    chair = env.make_function("1. Vorsitzende(r)", board)
    # The board of the group is the member alone: the owner of the setup steps down first
    owner_membership = membership_of(db_session, env.group, env.owner)
    db_session.delete(owner_membership)
    period = env.hold(chair)
    db_session.commit()
    sync_person(db_session, env.person)
    assert env.roles()["Vorstand"] == RoleSource.REGISTER

    period.valid_to = day() - timedelta(days=1)
    result = sync_person(db_session, env.person)

    assert (result.roles_removed, result.roles_kept) == (0, 1)
    assert env.roles()["Vorstand"] == RoleSource.REGISTER
    (kept,) = kept_roles(db_session, env.person)
    assert (kept.group_name, kept.role_name, kept.functions) == (
        "Kapelle",
        "Vorstand",
        ("1. Vorsitzende(r)",),
    )
    assert "Vorstand" in kept.message and "Kapelle" in kept.message

    # With a second owner the role goes at the next round
    other = make_user(db_session, "Zweiter Vorstand")
    add_member(db_session, env.group, other, Role.MEMBER, extra_roles=("board",))
    result = sync_person(db_session, env.person)

    assert result.roles_removed == 1
    assert "Vorstand" not in env.roles()
    assert kept_roles(db_session, env.person) == []


def test_a_member_without_any_role_left_gets_the_member_role_back(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold(valid_to=None)
    sync_person(db_session, env.person)
    # The board took "Mitglied" away by hand, only the register role is left
    db_session.execute(
        membership_roles.delete().where(
            membership_roles.c.membership_id == membership_of(db_session, env.group, env.user).id,
            membership_roles.c.source == RoleSource.MANUAL,
        )
    )
    db_session.commit()
    assert env.roles() == {"Kasse": RoleSource.REGISTER}
    db_session.execute(
        RegisterFunctionPeriod.__table__.update().values(valid_to=day() - timedelta(days=1))
    )

    sync_person(db_session, env.person)

    assert env.roles() == {"Mitglied": RoleSource.MANUAL}


def test_only_register_memberships_get_roles(db_session: Session) -> None:
    env = Setup(db_session)
    # A manual member of the same group, linked to a person with a running function
    manual_user = make_user(db_session, "Hans Beispiel")
    manual_person = make_person(db_session, env.account, "2", user=manual_user)
    add_member(db_session, env.group, manual_user, Role.MEMBER, extra_roles=())
    give_area(db_session, manual_person, env.group, day() - timedelta(days=5))
    env.hold(person=manual_person)
    db_session.commit()

    result = sync_account(db_session, env.account, day())

    assert result.roles_added == 0
    assert env.roles(manual_user) == {"Mitglied": RoleSource.MANUAL}
    assert membership_of(db_session, env.group, manual_user).source == MembershipSource.MANUAL


def test_a_role_of_a_group_without_the_module_is_not_given(db_session: Session) -> None:
    env = Setup(db_session)
    (other,) = make_club(db_session, "orchester", module=False)
    other.account_id = env.account.id
    db_session.flush()
    role = create_role(db_session, other, "Kasse", [], Actor.of(env.owner))
    value = env.make_function("Beirat", role)
    env.hold(value)
    db_session.commit()

    assert sync_person(db_session, env.person).roles_added == 0


def test_period_changes_through_the_service_sync_at_once(db_session: Session) -> None:
    env = Setup(db_session)
    # Giving a function with a role needs the right to give the role (#1047)
    rights = frozenset({WRITE, ROLES_ADMIN})
    ctx = GroupContext(env.group, env.owner, env.owner_membership, rights)

    added = periods.add_period(
        db_session, ctx, env.person, "functions", ref_id=env.function.id, valid_from=day()
    )
    assert env.roles()["Kasse"] == RoleSource.REGISTER

    row = periods.find_period(db_session, env.person, "functions", added.period.id)
    periods.update_period(
        db_session,
        ctx,
        env.person,
        "functions",
        row,
        {"valid_from": day() - timedelta(days=5), "valid_to": day() - timedelta(days=1)},
    )
    assert "Kasse" not in env.roles()

    periods.update_period(db_session, ctx, env.person, "functions", row, {"valid_to": None})
    assert env.roles()["Kasse"] == RoleSource.REGISTER
    periods.delete_period(db_session, ctx, env.person, "functions", row)
    assert "Kasse" not in env.roles()


def test_pointing_a_function_at_another_role_moves_the_holders(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    schrift = create_role(db_session, env.group, "Schrift", [], Actor.of(env.owner))
    db_session.commit()

    update_value(db_session, env.function, {"role_id": schrift.id})

    assert env.roles() == {"Mitglied": RoleSource.MANUAL, "Schrift": RoleSource.REGISTER}
    update_value(db_session, env.function, {"role_id": None})
    assert env.roles() == {"Mitglied": RoleSource.MANUAL}


def test_unlinking_the_login_ends_the_membership_and_with_it_the_roles(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    ctx = keeper_context(db_session, env.group)

    unlink_user(db_session, ctx, env.person)

    assert membership_of(db_session, env.group, env.user) is None
    # The role of the other member is not touched
    assert env.roles(env.owner) == {"Mitglied": RoleSource.MANUAL, "Vorstand": RoleSource.MANUAL}


def test_switching_the_module_off_makes_the_register_roles_manual(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    assert env.roles()["Kasse"] == RoleSource.REGISTER

    switch_modules(db_session, env.group, set())

    assert env.roles() == {"Mitglied": RoleSource.MANUAL, "Kasse": RoleSource.MANUAL}
    assert membership_of(db_session, env.group, env.user).source == MembershipSource.MANUAL


def test_register_roles_cannot_be_removed_by_hand_in_the_service(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    membership = membership_of(db_session, env.group, env.user)
    member_role = standard_role(db_session, env.group.id, Role.MEMBER)

    for attempt in (
        lambda: remove_role_member(
            db_session, env.group, env.role, membership, Actor.of(env.owner)
        ),
        lambda: set_member_roles(
            db_session, env.group, membership, [member_role.id], Actor.of(env.owner)
        ),
    ):
        try:
            attempt()
        except RoleError as error:
            assert error.problem == RoleProblem.REGISTER_ROLE
        else:
            raise AssertionError("the register role was removed")
    # Adding another role by hand keeps the register role
    extra = create_role(db_session, env.group, "Extra", [], Actor.of(env.owner))
    set_member_roles(
        db_session,
        env.group,
        membership,
        [member_role.id, env.role.id, extra.id],
        Actor.of(env.owner),
    )
    assert env.roles() == {
        "Mitglied": RoleSource.MANUAL,
        "Kasse": RoleSource.REGISTER,
        "Extra": RoleSource.MANUAL,
    }


def test_the_role_page_refuses_to_remove_a_register_role(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    membership = membership_of(db_session, env.group, env.user)
    db_session.commit()
    log_in(client, env.owner, settings)
    base = f"/g/{env.group.slug}/admin"

    response = client.post(
        f"{base}/roles/{env.role.id}/members/{membership.id}/delete", follow_redirects=False
    )
    page = client.get(response.headers["location"])

    assert response.status_code == 303
    assert "Diese Rolle kommt aus der Mitgliederverwaltung" in page.text
    assert env.roles()["Kasse"] == RoleSource.REGISTER


def test_the_member_roles_form_keeps_the_register_roles(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    membership = membership_of(db_session, env.group, env.user)
    member_role = standard_role(db_session, env.group.id, Role.MEMBER)
    extra = create_role(db_session, env.group, "Extra", [], Actor.of(env.owner))
    db_session.commit()
    log_in(client, env.owner, settings)
    base = f"/g/{env.group.slug}/admin/members/{membership.id}/roles"

    # A disabled checkbox is not sent, the form names only the other roles
    saved = client.post(base, data={"role": [str(member_role.id), str(extra.id)]})

    assert saved.status_code in (200, 303)
    assert env.roles() == {
        "Mitglied": RoleSource.MANUAL,
        "Kasse": RoleSource.REGISTER,
        "Extra": RoleSource.MANUAL,
    }


def test_a_register_member_cannot_be_removed_in_a_group_with_the_module(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    env = Setup(db_session)
    membership = membership_of(db_session, env.group, env.user)
    assert membership.source == MembershipSource.REGISTER
    manual_user = make_user(db_session, "Hans Beispiel")
    manual = add_member(db_session, env.group, manual_user, Role.MEMBER, extra_roles=())
    db_session.commit()
    log_in(client, env.owner, settings)
    base = f"/g/{env.group.slug}/admin/members"

    refused = client.post(f"{base}/{membership.id}/remove")
    asked = client.get(f"{base}/{membership.id}/remove")
    removed = client.post(f"{base}/{manual.id}/remove", follow_redirects=False)

    assert refused.status_code == asked.status_code == 400
    assert "Kommt aus der Mitgliederverwaltung" in refused.text
    assert membership_of(db_session, env.group, env.user) is not None
    assert removed.status_code == 303
    assert membership_of(db_session, env.group, manual_user) is None


def test_the_api_names_the_register_roles_and_refuses_to_remove_them(
    client: TestClient, idp: FakeIdp, settings: Settings, db_session: Session
) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    membership = membership_of(db_session, env.group, env.user)
    member_role = standard_role(db_session, env.group.id, Role.MEMBER)
    db_session.commit()
    headers = bearer(idp.token(sub=env.owner.oidc_subject, email=env.owner.email, groups=[]))
    base = f"/api/v1/g/{env.group.slug}/members"

    listed = {row["id"]: row for row in client.get(base, headers=headers).json()}
    refused = client.put(
        f"{base}/{membership.id}/roles", headers=headers, json={"role_ids": [str(member_role.id)]}
    )

    assert listed[str(membership.id)]["register_role_ids"] == [str(env.role.id)]
    assert listed[str(env.owner_membership.id)]["register_role_ids"] == []
    assert refused.status_code == 409
    assert "Mitgliederverwaltung" in refused.json()["detail"]["message"]
    kept = client.put(
        f"{base}/{membership.id}/roles",
        headers=headers,
        json={"role_ids": [str(member_role.id), str(env.role.id)]},
    )
    assert kept.status_code == 200
    assert kept.json()["register_role_ids"] == [str(env.role.id)]


def test_the_export_names_the_source_of_each_role(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold()
    sync_person(db_session, env.person)
    db_session.commit()

    tables = {table.name: table for table in core_tables(db_session, env.group).tables}
    table = tables["member_roles"]
    mine = {
        row["role_name"]: row["source"]
        for row in table.rows
        if row["display_name"] == "Erika Muster"
    }

    assert "source" in [column.key for column in table.columns]
    assert mine == {"Mitglied": "manual", "Kasse": "register"}


def test_a_read_only_account_gets_no_new_role_and_no_standard_role_back(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    period = env.hold()
    sync_person(db_session, env.person)
    # The member holds the function role only, as if the board had taken the base role away
    membership = membership_of(db_session, env.group, env.user)
    db_session.execute(
        membership_roles.delete().where(
            membership_roles.c.membership_id == membership.id,
            membership_roles.c.source == RoleSource.MANUAL,
        )
    )
    period.valid_to = day() - timedelta(days=1)
    env.account.state = AccountState.READ_ONLY
    db_session.commit()

    result = sync_person(db_session, env.person)

    assert result.roles_removed == 1
    assert env.roles() == {}
    assert env.audit("member.roles") == []


def test_a_read_only_account_gets_no_role_from_a_new_function(db_session: Session) -> None:
    env = Setup(db_session)
    env.hold()
    env.account.state = AccountState.READ_ONLY
    db_session.commit()

    assert sync_person(db_session, env.person).roles_added == 0
    assert env.roles() == {"Mitglied": RoleSource.MANUAL}


@pytest.mark.parametrize("problem", RoleProblem)
def test_every_role_problem_has_an_answer(problem: RoleProblem) -> None:
    """A problem nobody thought of would end in a 500 (#714)."""
    answer = refused(RoleError(problem))

    assert answer.status_code in {404, 409, 422}
    assert answer.detail["code"] and answer.detail["message"]


def test_member_sheet_links_only_for_readers_of_the_card_index(db_session: Session) -> None:
    env = Setup(db_session)
    membership = membership_of(db_session, env.group, env.user)
    reader = GroupContext(env.group, env.owner, env.owner_membership, frozenset({READ}))
    other = GroupContext(env.group, env.owner, env.owner_membership, frozenset())

    links = member_sheet_links(db_session, reader, {membership.id})

    assert links == {membership.id: f"/g/{env.group.slug}/register/people/{env.person.id}"}
    assert member_sheet_links(db_session, other, {membership.id}) == {}


def test_one_pass_serves_all_holders_when_the_role_of_a_function_changes(
    db_session: Session,
) -> None:
    env = Setup(db_session)
    second_user = make_user(db_session, "Hans Beispiel")
    second = make_person(db_session, env.account, "2", user=second_user)
    give_area(db_session, second, env.group, day() - timedelta(days=100))
    env.hold(person=second)
    env.hold()
    sync_person(db_session, env.person)
    sync_person(db_session, second)
    schrift = create_role(db_session, env.group, "Schrift", [], Actor.of(env.owner))
    db_session.commit()

    update_value(db_session, env.function, {"role_id": schrift.id})

    assert env.roles() == {"Mitglied": RoleSource.MANUAL, "Schrift": RoleSource.REGISTER}
    assert env.roles(second_user) == {"Mitglied": RoleSource.MANUAL, "Schrift": RoleSource.REGISTER}
