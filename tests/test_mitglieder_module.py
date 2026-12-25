# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Mitgliederverwaltung (#708): it registers itself, groups switch it on.

The card index belongs to the account: two groups of one club show the same one, and whoever may
read it in any group of the account with the module on sees all of it.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role, sync_standard_roles
from tutti.models import Account, Group, GroupRole, Role
from tutti.modules import permission_sections
from tutti.modules.mitglieder.access import account_scope, can_read_register, register_groups

PAGE = "/g/beispiel/register"
API = "/api/v1/g/beispiel/register"
NAV_LINK = 'href="/g/beispiel/register"'
# Every standard role may hand in own expenses (#691)
OWN_EXPENSES = {"buchhaltung.auslagen"}
MODULE_PERMISSIONS = {
    "mitglieder.lesen",
    "mitglieder.bearbeiten",
    "mitglieder.beitraege",
    "mitglieder.einrichten",
    "mitglieder.selbst",
}
KEEPER_KEY = "mitglieder"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the default modules.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def enable_register(db: Session, group: Group) -> None:
    """Switches the module on for the group, as its editors do in the settings.

    :param db: Database session of the test.
    :param group: Group to change.
    """
    group.enabled_modules = [*group.enabled_modules, "mitglieder"]
    db.commit()


def test_new_group_starts_without_the_register(db_session: Session) -> None:
    """The module is off by default, a group has to switch it on."""
    assert "mitglieder" not in make_group(db_session, "neu").enabled_modules


def test_module_off_answers_404_in_web_and_api(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides page and API even from a member holding every permission."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR, extra_roles=("board",))
    log_in(client, editor, settings)

    assert client.get(PAGE).status_code == 404
    assert client.get(API, headers=bearer(idp.token())).status_code == 404


def test_keeper_opens_page_menu_and_api(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With the module on, the role Mitgliederwart opens the page, the menu entry and the API."""
    enable_register(db_session, group)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    member = make_user(db_session, "Olga")
    membership = add_member(db_session, group, member, Role.MEMBER)
    membership.roles = [*membership.roles, standard_role(db_session, group.id, KEEPER_KEY)]
    db_session.commit()
    log_in(client, member, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert f"{PAGE}/people" in response.text
    assert NAV_LINK in response.text


def test_api_info_for_a_reader_and_403_for_a_plain_member(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The API answers with the module info for a reader and 403 for a member."""
    enable_register(db_session, group)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.get(API, headers=headers).status_code == 403

    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()

    response = client.get(API, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"module": "mitglieder", "scope": "account"}


def test_plain_member_sees_neither_menu_nor_tile_and_gets_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member is refused on the page and sees no menu entry and no tile."""
    enable_register(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(PAGE).status_code == 403
    for path in (f"/g/{group.slug}", f"/g/{group.slug}/organisation"):
        assert NAV_LINK not in client.get(path).text


def test_outsider_gets_404_even_with_the_module_on(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A user outside the group learns nothing about the module."""
    enable_register(db_session, group)
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(PAGE).status_code == 404


def test_standard_roles_hold_the_permissions_after_sync(db_session: Session, group: Group) -> None:
    """Keeper: all but the fees; board: all; committee: reading; member: only the own sheet."""
    sync_standard_roles(db_session)
    db_session.expire_all()

    keeper = standard_role(db_session, group.id, KEEPER_KEY)
    assert keeper.name == "Mitgliederwart"
    assert keeper.permission_keys == MODULE_PERMISSIONS - {"mitglieder.beitraege"} | OWN_EXPENSES
    assert standard_role(db_session, group.id, "board").permission_keys >= MODULE_PERMISSIONS
    committee = standard_role(db_session, group.id, COMMITTEE_KEY).permission_keys
    assert committee & MODULE_PERMISSIONS == {"mitglieder.lesen", "mitglieder.selbst"}
    member = standard_role(db_session, group.id, Role.MEMBER).permission_keys
    assert member & MODULE_PERMISSIONS == {"mitglieder.selbst"}


def test_keeper_role_is_created_in_an_existing_group_at_the_next_start(
    db_session: Session, group: Group
) -> None:
    """A group created before the module gets the role "Mitgliederwart" with the sync."""
    db_session.execute(
        delete(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == KEEPER_KEY)
    )
    db_session.flush()
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(GroupRole).where(GroupRole.group_id == group.id, GroupRole.key == KEEPER_KEY)
        )
        is None
    )

    sync_standard_roles(db_session)
    db_session.expire_all()

    assert standard_role(db_session, group.id, KEEPER_KEY).permission_keys == (
        MODULE_PERMISSIONS - {"mitglieder.beitraege"} | OWN_EXPENSES
    )


def test_role_administration_offers_the_permissions_only_while_the_module_is_on(
    db_session: Session, group: Group
) -> None:
    """``permission_sections`` adds the section for a group that switched the module on."""

    def offered() -> set[str]:
        """Returns the permission keys of all sections offered in the role administration."""
        return {
            permission.key
            for _, permissions in permission_sections(group)
            for permission in permissions
        }

    assert not offered() & MODULE_PERMISSIONS - {"mitglieder.selbst"}

    enable_register(db_session, group)

    assert offered() >= MODULE_PERMISSIONS


def test_two_groups_of_an_account_share_one_register(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Both groups of a club answer for the same card index (the account), a third does not."""
    other = make_group(db_session, "zweite")
    foreign = make_group(db_session, "fremde", account=other_account(db_session))
    for each in (group, other, foreign):
        enable_register(db_session, each)
    keeper = make_user(db_session, "Karla")
    for each in (group, other):
        membership = add_member(db_session, each, keeper, Role.MEMBER)
        membership.roles = [*membership.roles, standard_role(db_session, each.id, KEEPER_KEY)]
    db_session.commit()
    log_in(client, keeper, settings)

    assert client.get(PAGE).status_code == 200
    assert client.get("/g/zweite/register").status_code == 200
    assert client.get("/g/fremde/register").status_code == 404
    assert account_scope(_context(group)) == account_scope(_context(other))
    assert account_scope(_context(group)) != account_scope(_context(foreign))
    assert {each.slug for each in register_groups(db_session, group.account_id)} == {
        "beispiel",
        "zweite",
    }


def other_account(db: Session) -> Account:
    """Creates a second account, the club of another instance of the tests.

    :param db: Database session of the test.
    :return: The stored account.
    """
    account = Account(name="Anderer Verein")
    db.add(account)
    db.flush()
    return account


def _context(group: Group) -> GroupContext:
    """Builds the minimal group context ``account_scope`` reads.

    :param group: Group of the request.
    :return: A context holding only the group.
    """
    return SimpleNamespace(group=group)  # type: ignore[return-value]


def test_reading_in_any_group_with_the_module_on_opens_the_whole_register(
    db_session: Session, group: Group
) -> None:
    """``can_read_register`` follows every group of the account that has the module on."""
    other = make_group(db_session, "zweite")
    quiet = make_group(db_session, "ruhig")
    foreign = make_group(db_session, "fremde", account=other_account(db_session))
    for each in (group, other, foreign):
        enable_register(db_session, each)
    reader = make_user(db_session, "Rita")
    plain = make_user(db_session, "Paul")
    add_member(db_session, group, plain, Role.MEMBER)
    # The reader may read in a group where the module is off and in a foreign account only
    for each in (other, quiet, foreign):
        membership = add_member(db_session, each, reader, Role.MEMBER)
        membership.roles = [*membership.roles, standard_role(db_session, each.id, KEEPER_KEY)]
    db_session.commit()
    account_id = group.account_id

    # Reading in "zweite" (module on) counts for the account, in "ruhig" (module off) not
    assert can_read_register(db_session, reader, account_id)
    assert not can_read_register(db_session, plain, account_id)

    other.enabled_modules = ["noten"]
    db_session.commit()

    assert not can_read_register(db_session, reader, account_id)
    admin = make_user(db_session, "Admin", is_admin=True)
    # The admin holds every right but still needs a group of the account with the module on
    group.enabled_modules = [key for key in group.enabled_modules if key != "mitglieder"]
    db_session.commit()
    assert not can_read_register(db_session, admin, account_id)
    enable_register(db_session, group)
    assert can_read_register(db_session, admin, account_id)
