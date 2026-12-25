# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the module Organisation (#441): it registers itself, groups switch it on or off."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in, rights_of_every_role
from tutti.config import Settings
from tutti.groups.roles import standard_role, sync_standard_roles
from tutti.models import Group, Role
from tutti.modules import permission_sections

PAGE = "/g/beispiel/organisation"
NAV_LINK = 'href="/g/beispiel/organisation"'
MODULE_PERMISSIONS = {
    "organisation.lesen",
    "organisation.schreiben",
    "organisation.vorlagen",
    "organisation.eigene",
    "organisation.helfer",
    "organisation.schichten",
    "organisation.feedback",
    "organisation.kasse",
}
MEMBER_PERMISSIONS = {"organisation.lesen", "organisation.eigene"}


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the default modules.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def enable_organisation(db: Session, group: Group) -> None:
    """Switches the module Organisation on for the group, as its editors do in the settings.

    :param db: Database session of the test.
    :param group: Group to change.
    """
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    db.commit()


def test_new_group_starts_without_organisation(db_session: Session) -> None:
    """Organisation is off by default, a group has to switch it on."""
    created = make_group(db_session, "neu")

    assert "organisation" not in created.enabled_modules


def test_module_off_answers_404_even_with_permission(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides its page from an editor who holds every permission."""
    editor = make_user(db_session, "Nora")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    assert client.get(PAGE).status_code == 404


def test_plain_member_sees_the_empty_state_and_the_navigation_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With the module on, a plain member reads the page and sees the sidebar link."""
    enable_organisation(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert "Keine laufenden Projekte." in response.text
    assert NAV_LINK in response.text


def test_organisation_role_alone_opens_the_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Holding only the module role "Organisation", without "Mitglied", opens the page."""
    enable_organisation(db_session, group)
    planner = make_user(db_session, "Olga")
    membership = add_member(db_session, group, planner, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, "organisation")]
    db_session.commit()
    log_in(client, planner, settings)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert NAV_LINK in response.text


def test_outsider_gets_404_even_with_the_module_on(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A user outside the group learns nothing about the module."""
    enable_organisation(db_session, group)
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(PAGE).status_code == 404


def test_standard_roles_hold_the_organisation_permissions_after_sync(
    db_session: Session, group: Group
) -> None:
    """After the sync Organisation holds all its rights and the budgets, Mitglied what it reads.

    The budgets of the bookkeeping (#691) are the only right of another module: whoever runs a
    project sees what it cost.
    """
    sync_standard_roles(db_session)
    db_session.expire_all()

    organisation = standard_role(db_session, group.id, "organisation")
    assert organisation.name == "Organisation"
    assert organisation.permission_keys - rights_of_every_role() == MODULE_PERMISSIONS | {
        "buchhaltung.budget"
    }
    assert (
        standard_role(db_session, group.id, Role.MEMBER).permission_keys & MODULE_PERMISSIONS
        == MEMBER_PERMISSIONS
    )
    assert standard_role(db_session, group.id, "board").permission_keys >= MODULE_PERMISSIONS


def test_member_without_read_permission_gets_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member who holds only organisation.eigene is refused on the start page."""
    enable_organisation(db_session, group)
    member_role = standard_role(db_session, group.id, Role.MEMBER)
    member_role.permissions = [
        held for held in member_role.permissions if held.permission != "organisation.lesen"
    ]
    db_session.commit()
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert (
        "organisation.lesen" not in standard_role(db_session, group.id, Role.MEMBER).permission_keys
    )
    assert "organisation.eigene" in standard_role(db_session, group.id, Role.MEMBER).permission_keys
    assert client.get(PAGE).status_code == 403


def test_api_profile_lists_organisation_only_when_the_group_switched_it_on(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``GET /api/v1/me`` names the module in the group's modules only while it is on."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group)
    headers = bearer(idp.token())

    before = client.get("/api/v1/me", headers=headers).json()["groups"][0]["modules"]
    enable_organisation(db_session, group)
    after = client.get("/api/v1/me", headers=headers).json()["groups"][0]["modules"]

    assert {"key": "organisation", "label": "Organisation"} not in before
    assert {"key": "organisation", "label": "Organisation"} in after


def test_role_administration_offers_the_permissions_only_while_the_module_is_on(
    db_session: Session, group: Group
) -> None:
    """``permission_sections`` adds the section Organisation for a group that switched it on."""

    def offered() -> set[str]:
        """Returns the permission keys of all sections offered in the role administration."""
        return {
            permission.key
            for _, permissions in permission_sections(group)
            for permission in permissions
        }

    assert not offered() & MODULE_PERMISSIONS
    assert "Organisation" not in [label for label, _ in permission_sections(group)]

    enable_organisation(db_session, group)

    assert offered() >= MODULE_PERMISSIONS
    assert "Organisation" in [label for label, _ in permission_sections(group)]


def test_contacts_and_templates_live_in_the_administration(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Setup pages sit under Verwaltung (#572): the module menu keeps only the daily work."""
    enable_organisation(db_session, group)
    planner = make_user(db_session, "Olga")
    membership = add_member(db_session, group, planner, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, "organisation")]
    db_session.commit()
    log_in(client, planner, settings)

    daily = client.get(PAGE).text
    setup = client.get(f"{PAGE}/contacts").text

    # The entry "Verwaltung" itself may lead to the contacts, the first setup page of this role
    for label in ("Kontakte", "Vorlagen"):
        entry = f'<span class="nw-side-label">{label}</span>'
        assert entry not in daily
        assert entry in setup


def test_plain_member_opens_contacts_without_an_administration_entry(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Reading contacts stays with organisation.lesen; the entry needs organisation.helfer."""
    enable_organisation(db_session, group)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    from tutti.models import PlanningContact

    contact = PlanningContact(group_id=group.id, name="Getränke Muster")
    db_session.add(contact)
    db_session.commit()

    for path in (f"{PAGE}/contacts", f"{PAGE}/contacts/{contact.id}"):
        response = client.get(path)
        assert response.status_code == 200
        assert '<span class="nw-side-label">Kontakte</span>' not in response.text


def test_project_from_template_stays_in_the_daily_menu(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Projekt aus Vorlage" creates a project, so the sidebar shows the menus, not Verwaltung."""
    from tutti.models import PlanningTemplate, ProjectKind

    enable_organisation(db_session, group)
    planner = make_user(db_session, "Olga")
    membership = add_member(db_session, group, planner, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, "organisation")]
    template = PlanningTemplate(group_id=group.id, name="Sommerfest", kind=ProjectKind.EVENT)
    db_session.add(template)
    db_session.commit()
    log_in(client, planner, settings)

    page = client.get(f"{PAGE}/templates/{template.id}/use").text
    # A refused form renders the same page again, still in the daily menu
    refused = client.post(f"{PAGE}/templates/{template.id}/projects", data={"name": "Sommerfest"})

    assert refused.status_code == 400
    for shown in (page, refused.text):
        assert '<span class="nw-side-label">Projekte</span>' in shown
        assert '<span class="nw-side-label">Vorlagen</span>' not in shown
