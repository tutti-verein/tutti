# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the standard role "Ausschuss" (#658): every module right, no group administration."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.access import load_group_context
from tutti.config import Settings
from tutti.groups.roles import (
    COMMITTEE_KEY,
    standard_permissions,
    standard_role,
    sync_standard_roles,
)
from tutti.i18n import read_catalogs
from tutti.models import GroupRole, Role, RolePermission, User
from tutti.modules import MODULES, group_admin_sections
from tutti.permissions import CORE_PERMISSIONS, GROUP_ADMIN, ROLES_ADMIN


def committee_member(db: Session, slug: str = "beispiel") -> tuple[User, str]:
    """Creates a group with all modules on and a member who only holds the committee role.

    :param db: Database session of the test.
    :param slug: Slug of the group.
    :return: The user and the group slug.
    """
    group = make_group(db, slug)
    group.enabled_modules = [module.key for module in MODULES]
    user = make_user(db)
    add_member(db, group, user, Role.MEMBER, extra_roles=(COMMITTEE_KEY,))
    return user, slug


def test_committee_holds_every_module_permission_and_no_group_right() -> None:
    """All module permissions, also the extra ones, and nothing of the core."""
    module_keys = {p.key for module in MODULES for p in module.permissions}
    core_keys = {p.key for p in CORE_PERMISSIONS}

    held = standard_permissions(COMMITTEE_KEY)

    assert held == module_keys - {
        p.key for module in MODULES for p in module.permissions if not p.for_committee
    }
    assert not held & core_keys
    assert not any(key.startswith("gruppe.") for key in held)
    assert {"inventar.freigeben", "import.verwenden", "organisation.schichten"} <= held
    # The member records keep their write, fee and setup rights from the committee (#708), but it
    # reads and keeps its own master sheet like every member
    assert {"mitglieder.lesen", "mitglieder.selbst"} <= held
    assert not held & {"mitglieder.bearbeiten", "mitglieder.beitraege", "mitglieder.einrichten"}


def test_committee_gets_the_rights_of_a_module_added_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later module (e.g. with confidential rights) reaches the committee without a change."""
    from tutti.modules import ModuleSpec
    from tutti.permissions import Permission

    later = ModuleSpec(
        key="ausschuss",
        label="Ausschuss",
        description="Später.",
        load_routers=lambda: [],
        permissions=(
            Permission("ausschuss.lesen", "Lesen"),
            Permission("ausschuss.vertraulich", "Vertraulich"),
        ),
        read_permission="ausschuss.lesen",
    )
    monkeypatch.setattr("tutti.modules.MODULES", (*MODULES, later))

    assert {"ausschuss.vertraulich"} <= standard_permissions(COMMITTEE_KEY)


def test_new_group_has_the_committee_role(db_session: Session) -> None:
    """A new group starts with the role "Ausschuss" and its derived rights."""
    group = make_group(db_session)

    role = standard_role(db_session, group.id, COMMITTEE_KEY)

    assert role.name == "Ausschuss"
    assert role.permission_keys == standard_permissions(COMMITTEE_KEY)


def test_english_name_is_committee() -> None:
    """The role name goes through the translation catalog."""
    assert read_catalogs("en")["Ausschuss"].string == "Committee"


def test_sync_creates_the_role_in_an_existing_group_and_restores_rights(
    db_session: Session,
) -> None:
    """An older group gets the role at the next start; removed rights come back (like Vorstand)."""
    group = make_group(db_session)
    db_session.delete(standard_role(db_session, group.id, COMMITTEE_KEY))
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()
    role = standard_role(db_session, group.id, COMMITTEE_KEY)
    assert role.permission_keys == standard_permissions(COMMITTEE_KEY)

    role.permissions = [RolePermission(permission="noten.lesen")]
    db_session.commit()
    sync_standard_roles(db_session)
    db_session.commit()
    db_session.expire_all()
    assert standard_role(db_session, group.id, COMMITTEE_KEY).permission_keys == (
        standard_permissions(COMMITTEE_KEY)
    )


def test_sync_renames_the_committee_role_when_the_name_is_taken(db_session: Session) -> None:
    """A group's own role "Ausschuss" keeps its name, the standard role is marked."""
    group = make_group(db_session)
    db_session.delete(standard_role(db_session, group.id, COMMITTEE_KEY))
    db_session.flush()
    db_session.add(GroupRole(group_id=group.id, name="Ausschuss"))
    db_session.commit()

    sync_standard_roles(db_session)
    db_session.commit()

    assert standard_role(db_session, group.id, COMMITTEE_KEY).name == "Ausschuss (Standard)"
    names = db_session.scalars(select(GroupRole.name).where(GroupRole.group_id == group.id)).all()
    assert "Ausschuss" in names


def test_committee_member_may_use_every_module(db_session: Session) -> None:
    """Read and write rights of every module, no group right, no group menu."""
    user, slug = committee_member(db_session)
    ctx = load_group_context(slug, user, db_session)

    for module in MODULES:
        assert {p.key for p in module.permissions if p.for_committee} <= ctx.permissions
    assert not ctx.can(GROUP_ADMIN) and not ctx.can(ROLES_ADMIN)
    sections = group_admin_sections(ctx, f"/g/{slug}/admin")
    assert "group" not in [section.key for section in sections]
    urls = [link.url for section in sections for link in section.links]
    for page in ("settings", "members", "roles"):
        assert f"/g/{slug}/admin/{page}" not in urls


def test_committee_member_is_refused_in_the_group_administration_web(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Settings, members and roles answer 403; the module pages open."""
    user, slug = committee_member(db_session)
    db_session.commit()
    log_in(client, user, settings)

    for page in ("settings", "members", "roles", "roles/log"):
        assert client.get(f"/g/{slug}/admin/{page}").status_code == 403, page
    for page in ("scores", "inventory", "organisation", "admin/imports"):
        assert client.get(f"/g/{slug}/{page}").status_code == 200, page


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


def test_committee_member_is_refused_in_the_group_administration_api(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """Roles and members of the API answer 403, module endpoints work including a write."""
    user, slug = committee_member(db_session)
    db_session.commit()
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))
    base = f"/api/v1/g/{slug}"

    for path in ("/roles", "/roles/log", "/members", "/permissions"):
        assert client.get(base + path, headers=headers).status_code == 403, path
    assert client.post(base + "/roles", headers=headers, json={}).status_code == 403
    assert client.get(f"{base}/scores", headers=headers).status_code == 200
    created = client.post(f"{base}/organisation/projects", headers=headers, json={"name": "Fest"})
    assert created.status_code == 201
