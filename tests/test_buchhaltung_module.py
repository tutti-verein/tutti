# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Buchhaltung (#691): switch, page, API, permissions and the two roles.

That it runs in one group of an account only is tested in ``test_leading_group.py``.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY, COMMITTEE_KEY, standard_permissions, standard_role
from tutti.models import Group, Role
from tutti.modules import all_permissions, permission_sections, switch_modules

PAGE = "/g/beispiel/accounting"
API = "/api/v1/g/beispiel/accounting"
NAV_LINK = 'href="/g/beispiel/accounting"'
MODULE_PERMISSIONS = {
    "buchhaltung.lesen",
    "buchhaltung.buchen",
    "buchhaltung.festschreiben",
    "buchhaltung.einrichten",
    "buchhaltung.pruefen",
    "buchhaltung.budget",
    "buchhaltung.auslagen",
    "buchhaltung.freigeben",
}
OWN = {"buchhaltung.auslagen"}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    switch_modules(db_session, group, [*group.enabled_modules, "buchhaltung"])
    db_session.commit()
    return group


def accounting_rights(role: str) -> set[str]:
    """Lists the permissions of the module a standard role holds.

    :param role: Key of the role.
    :return: Permission keys starting with ``buchhaltung.``.
    """
    return {key for key in standard_permissions(role) if key.startswith("buchhaltung.")}


def test_module_off_answers_404_in_web_and_api(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A new group starts without the module; page and API are unknown even to the board."""
    group = make_group(db_session, "beispiel")
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    board = make_user(db_session, "Nora")
    add_member(db_session, group, board, Role.EDITOR, extra_roles=(BOARD_KEY,))
    log_in(client, board, settings)

    assert "buchhaltung" not in group.enabled_modules
    assert client.get(PAGE).status_code == 404
    assert client.get(API, headers=bearer(idp.token())).status_code == 404


@pytest.mark.parametrize("role", ["kassier", "kassenpruefer", BOARD_KEY])
def test_readers_open_page_and_menu(
    client: TestClient, settings: Settings, db_session: Session, group: Group, role: str
) -> None:
    """Treasurer, auditor and board see the start page and the entry in the menu."""
    user = make_user(db_session, "Olga")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=(role,))
    log_in(client, user, settings)

    page = client.get(PAGE)

    assert page.status_code == 200
    assert "Erste Schritte" in page.text
    assert NAV_LINK in page.text


@pytest.mark.parametrize("role", [None, COMMITTEE_KEY, "organisation", "mitglieder"])
def test_others_neither_open_the_page_nor_see_the_menu(
    client: TestClient, settings: Settings, db_session: Session, group: Group, role: str | None
) -> None:
    """Members, committee and the keepers of other modules get 403 and no menu entry."""
    user = make_user(db_session, "Paul")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=(role,) if role else ())
    log_in(client, user, settings)

    assert client.get(PAGE).status_code == 403
    assert NAV_LINK not in client.get("/g/beispiel").text


def test_api_info_for_a_reader_and_403_for_a_plain_member(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The API answers with the module info for a reader and 403 for a member."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    membership = api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.get(API, headers=headers).status_code == 403

    membership.roles = [*membership.roles, standard_role(db_session, group.id, "kassier")]
    db_session.commit()
    answer = client.get(API, headers=headers)
    assert answer.status_code == 200
    assert answer.json() == {
        "module": "buchhaltung",
        "scope": "account",
        "legal_entity": group.account.name,
        "several_entities": False,
    }


def test_roles_split_the_work() -> None:
    """The treasurer does everything but audit, the auditor only reads and audits."""
    assert accounting_rights("kassier") == MODULE_PERMISSIONS - {"buchhaltung.pruefen"}
    assert accounting_rights("kassenpruefer") == {"buchhaltung.lesen", "buchhaltung.pruefen"} | OWN
    assert accounting_rights("organisation") == {"buchhaltung.budget"} | OWN
    assert accounting_rights(BOARD_KEY) == MODULE_PERMISSIONS


@pytest.mark.parametrize("role", [Role.MEMBER, Role.EDITOR, COMMITTEE_KEY, "mitglieder"])
def test_everybody_else_only_hands_in_expenses(role: str) -> None:
    """No other role gets at the money of the club; own expenses are open to all."""
    assert accounting_rights(role) == OWN


def test_treasurer_keeps_the_fees_of_the_card_index() -> None:
    """The member records give the treasurer the fees (decision of 14.12.2026), nothing more."""
    held = {
        key
        for key in standard_permissions("kassier")
        if key.startswith("mitglieder.") and key != "mitglieder.selbst"
    }

    assert held == {"mitglieder.lesen", "mitglieder.beitraege"}
    assert not {key for key in standard_permissions("kassenpruefer") if key in held}


def test_locking_and_the_second_approval_are_closed_to_assistants() -> None:
    """What needs a person is blocked for AI assistants, nothing else of the module."""
    blocked = {
        each.key
        for each in all_permissions()
        if each.key.startswith("buchhaltung.") and each.assistant_blocked
    }

    assert blocked == {"buchhaltung.festschreiben", "buchhaltung.freigeben"}


def test_role_administration_offers_the_permissions_while_the_module_is_on(
    db_session: Session, group: Group
) -> None:
    """Own roles can be built from every permission of the module, but only where it is on."""
    offered = {key.key for _label, keys in permission_sections(group) for key in keys}
    other = make_group(db_session, "andere")

    assert offered >= MODULE_PERMISSIONS
    assert not {key.key for _label, keys in permission_sections(other) for key in keys} & (
        MODULE_PERMISSIONS
    )
