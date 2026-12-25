# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for groups, member management, profiles and instruments."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.groups.service import slugify
from tutti.models import (
    Group,
    Instrument,
    InstrumentSynonym,
    MemberInstrument,
    Membership,
    Role,
)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Stadtkapelle Beispielstadt e.V.", "stadtkapelle-beispielstadt-e-v"),
        ("Brassband Musterhausen", "brassband-musterhausen"),
        ("Blaskapelle Müßig", "blaskapelle-muessig"),
        ("  Über  ", "ueber"),
    ],
)
def test_slugify_handles_german_names(name: str, slug: str) -> None:
    """Umlauts and ß are transliterated, other characters become hyphens.

    :param name: Group name as entered.
    :param slug: Expected slug.
    """
    assert slugify(name) == slug


def test_base_instrument_list_is_available_after_migration(db_session: Session) -> None:
    """The migration seeds the usual brass band instruments."""
    names = db_session.scalars(select(Instrument.name)).all()

    assert {"Flügelhorn", "Horn", "Althorn", "Posaune", "Partitur/Direktion"} <= set(names)


def test_admin_creates_group_and_can_open_it(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The creating admin becomes its editor, otherwise the new group would answer 404."""
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(
        "/admin/groups", data={"name": "Stadtkapelle Beispielstadt e.V."}, follow_redirects=False
    )

    group = db_session.scalar(select(Group))
    assert response.headers["location"] == "/g/stadtkapelle-beispielstadt-e-v/admin/members"
    assert group.name == "Stadtkapelle Beispielstadt e.V."
    assert client.get("/g/stadtkapelle-beispielstadt-e-v/admin/members").status_code == 200
    membership = db_session.scalar(select(Membership).where(Membership.group_id == group.id))
    assert membership.role == Role.EDITOR


def test_regular_user_cannot_create_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Only OIDC admins may create groups."""
    log_in(client, make_user(db_session), settings)

    assert client.get("/admin/groups/new").status_code == 403
    assert client.post("/admin/groups", data={"name": "X"}).status_code == 403


def test_editor_cannot_create_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Running a group gives no right to create another one, only app admins create groups."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    form = client.get("/admin/groups/new")
    creation = client.post("/admin/groups", data={"name": "Neue Band"})

    assert form.status_code == 403
    assert creation.status_code == 403
    assert "/admin/groups/new" not in client.get("/").text
    assert db_session.scalar(select(func.count()).select_from(Group)) == 1


def test_group_slug_must_be_unique(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A taken slug shows the form again with an error."""
    make_group(db_session, "beispiel")
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post("/admin/groups", data={"name": "Beispiel"})

    assert response.status_code == 400
    assert "nicht verfügbar" in response.text


def test_home_lists_only_own_groups(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The start page hides groups the user is not in."""
    own = make_group(db_session, "eigene", "Eigene Gruppe")
    make_group(db_session, "andere", "Andere Gruppe")
    user = make_user(db_session)
    add_member(db_session, own, user)
    log_in(client, user, settings)

    page = client.get("/").text

    assert "Eigene Gruppe" in page
    assert "Andere Gruppe" not in page


def test_admin_reaches_every_group_of_the_instance(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app admin opens and sees every group, also without membership."""
    own = make_group(db_session, "beispiel", "Beispiel")
    make_group(db_session, "fremd", "Fremd")
    admin = make_user(db_session, is_admin=True)
    add_member(db_session, own, admin)
    log_in(client, admin, settings)

    assert client.get("/g/beispiel").status_code == 200
    assert client.get("/g/fremd").status_code == 200
    assert client.get("/g/fremd/admin/members").status_code == 200
    assert "Fremd" in client.get("/").text


def test_admin_without_membership_has_no_profile_and_cannot_leave(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """There is no membership to show or end, the group itself stays reachable."""
    make_group(db_session, "fremd", "Fremd")
    admin = make_user(db_session, is_admin=True)
    log_in(client, admin, settings)

    page = client.get("/g/fremd")

    assert page.status_code == 200
    assert 'href="/g/fremd/profile"' not in page.text
    assert "als App-Admin hast du alle Rechte" in page.text
    assert client.get("/g/fremd/profile").status_code == 404
    assert client.post("/g/fremd/leave").status_code == 404
    assert db_session.scalar(select(Membership).where(Membership.user_id == admin.id)) is None


def test_member_does_not_see_groups_they_do_not_belong_to(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without the admin group only the own groups are listed and reachable."""
    own = make_group(db_session, "beispiel", "Beispiel")
    make_group(db_session, "fremd", "Fremd")
    user = make_user(db_session)
    add_member(db_session, own, user, Role.EDITOR)
    log_in(client, user, settings)

    assert client.get("/g/fremd").status_code == 404
    assert "Fremd" not in client.get("/").text


def test_editor_changes_role_and_removes_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Editors run the group, including roles and members."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    log_in(client, editor, settings)

    editor_role = standard_role(db_session, group.id, Role.EDITOR)
    client.post(f"/g/beispiel/admin/members/{member.id}/roles", data={"role": str(editor_role.id)})
    db_session.refresh(member)
    assert member.role == Role.EDITOR

    client.post(f"/g/beispiel/admin/members/{member.id}/remove")
    assert db_session.get(Membership, member.id) is None


def test_removed_member_loses_access_immediately(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Access is checked on every request, not cached in the session."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    membership = add_member(db_session, group, user)
    log_in(client, user, settings)
    assert client.get("/g/beispiel").status_code == 200

    db_session.delete(membership)
    db_session.commit()

    assert client.get("/g/beispiel").status_code == 404


def test_admin_role_does_not_exist_in_a_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """App admin comes only from the IdP, a group knows only editor and member."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    member = add_member(db_session, group, make_user(db_session, "Neu"))
    log_in(client, editor, settings)

    promotion = client.post(f"/g/beispiel/admin/members/{member.id}/roles", data={"role": "admin"})

    db_session.refresh(member)
    page = client.get("/g/beispiel/admin/members").text
    assert promotion.status_code == 422
    assert member.role == Role.MEMBER
    assert 'value="admin"' not in page


@pytest.mark.parametrize("slug", ["beispiel-editor", "admins"])
def test_group_slug_names_no_idp_group(
    client: TestClient, settings: Settings, db_session: Session, slug: str
) -> None:
    """The IdP grants no memberships, so slugs that read like its groups are free.

    :param slug: Slug that used to clash with an editor or admin group of the IdP.
    """
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(
        "/admin/groups", data={"name": "Beispiel", "slug": slug}, follow_redirects=False
    )

    assert response.status_code == 303
    assert db_session.scalar(select(Group).where(Group.slug == slug)) is not None


def test_member_maintains_own_instruments(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Members add and remove their instruments, adding twice keeps one entry."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    membership = add_member(db_session, group, user)
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Horn"))
    log_in(client, user, settings)

    client.post(
        "/g/beispiel/profile/instruments",
        data={"instrument_id": str(instrument.id), "tuning": "F", "part": "2"},
    )
    client.post(
        "/g/beispiel/profile/instruments",
        data={"instrument_id": str(instrument.id), "tuning": "F", "part": "2"},
    )

    own = db_session.scalars(
        select(MemberInstrument).where(MemberInstrument.membership_id == membership.id)
    ).all()
    assert [(entry.instrument_id, entry.tuning, entry.part) for entry in own] == [
        (instrument.id, "F", "2")
    ]
    assert "Horn in F 2" in client.get("/g/beispiel/profile").text

    client.post(f"/g/beispiel/profile/instruments/{own[0].id}/delete")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MemberInstrument)
            .where(MemberInstrument.membership_id == membership.id)
        )
        == 0
    )


def test_editor_adds_instrument_and_synonym(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """New instruments land at the end of their section and get synonyms."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    client.post("/g/beispiel/admin/instruments", data={"name": "Sousaphon"})
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Sousaphon"))
    client.post(
        f"/g/beispiel/admin/instruments/{instrument.id}/synonyms", data={"synonym": "Sousa"}
    )

    db_session.refresh(instrument)
    assert [entry.synonym for entry in instrument.synonyms] == ["Sousa"]
    ebass = db_session.scalar(select(Instrument).where(Instrument.name == "E-Bass"))
    assert instrument.sort_order == ebass.sort_order + 10


def test_duplicate_instrument_and_synonym_are_rejected(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Names and synonyms are unique, synonyms regardless of case."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Tuba"))
    log_in(client, editor, settings)

    duplicate_name = client.post("/g/beispiel/admin/instruments", data={"name": "Tuba"})
    duplicate_synonym = client.post(
        f"/g/beispiel/admin/instruments/{instrument.id}/synonyms", data={"synonym": "FLUGELHORN"}
    )

    assert duplicate_name.status_code == 409
    assert duplicate_synonym.status_code == 409


def test_instrument_in_use_cannot_be_deleted(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An instrument a member plays cannot be deleted."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    membership = add_member(db_session, group, user)
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Posaune"))
    db_session.add(MemberInstrument(membership_id=membership.id, instrument_id=instrument.id))
    db_session.commit()
    admin = make_user(db_session, "Admin", is_admin=True)
    add_member(db_session, group, admin)
    log_in(client, admin, settings)

    response = client.post(f"/admin/instruments/{instrument.id}/delete")

    assert response.status_code == 409
    assert "noch verwendet" in response.text
    assert db_session.get(Instrument, instrument.id) is not None


def test_admin_renames_and_removes_synonym(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """App admins rename instruments and drop synonyms in the app administration."""
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Pauken"))
    synonym = db_session.scalar(
        select(InstrumentSynonym).where(InstrumentSynonym.instrument_id == instrument.id)
    )
    synonym_id = synonym.id
    log_in(client, make_user(db_session, is_admin=True), settings)

    client.post(f"/admin/instruments/{instrument.id}/rename", data={"name": "Kesselpauken"})
    client.post(f"/admin/instruments/{instrument.id}/synonyms/{synonym_id}/delete")

    db_session.refresh(instrument)
    assert instrument.name == "Kesselpauken"
    assert db_session.get(InstrumentSynonym, synonym_id) is None


def test_manipulated_numbers_give_a_clean_error(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Too long input in the part field leads to the 422 page, not a crash."""
    group = make_group(db_session, "beispiel")
    admin = make_user(db_session)
    add_member(db_session, group, admin, Role.EDITOR)
    instrument = db_session.scalar(select(Instrument).limit(1))
    log_in(client, admin, settings)

    own_instrument = client.post(
        "/g/beispiel/profile/instruments",
        data={"instrument_id": str(instrument.id), "part": "x" * 21},
    )

    assert own_instrument.status_code == 422


def test_app_admin_holds_every_right_as_plain_member(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The admin group gives every right in every group, whatever role is stored."""
    group = make_group(db_session, "beispiel")
    admin = make_user(db_session, is_admin=True)
    add_member(db_session, group, admin)
    log_in(client, admin, settings)

    assert client.get("/g/beispiel").status_code == 200
    assert client.get("/g/beispiel/admin/members").status_code == 200
    assert client.get("/g/beispiel/admin/settings").status_code == 200


def test_tutti_runs_the_score_archive_but_not_the_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The Notenwart role holds the rights of the score archive, the group is run by the board."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR, extra_roles=())
    log_in(client, user, settings)

    assert client.get("/g/beispiel/scores/new").status_code == 200
    assert client.get("/g/beispiel/admin/members").status_code == 403
    assert client.get("/g/beispiel/admin/settings").status_code == 403
    assert client.get("/g/beispiel/admin/roles").status_code == 403


def test_board_runs_the_group_and_writes_scores(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The board reaches settings, members and roles and may write scores too (26.11.2026)."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session)
    add_member(db_session, group, user, extra_roles=("board",))
    log_in(client, user, settings)

    assert client.get("/g/beispiel/admin/members").status_code == 200
    assert client.get("/g/beispiel/admin/settings").status_code == 200
    assert client.get("/g/beispiel/admin/roles").status_code == 200
    assert client.get("/g/beispiel/scores/new").status_code == 200


def test_editor_runs_the_group_but_not_the_global_instrument_list(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Editors reach members and settings, renaming a shared instrument stays with app admins."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    instrument = db_session.scalar(select(Instrument).where(Instrument.name == "Tuba"))
    log_in(client, editor, settings)

    rename = client.post(f"/admin/instruments/{instrument.id}/rename", data={"name": "Basstuba"})

    assert client.get("/g/beispiel/admin/members").status_code == 200
    assert client.get("/g/beispiel/admin/settings").status_code == 200
    assert client.get("/g/beispiel/admin/instruments").status_code == 200
    assert rename.status_code == 403
    db_session.refresh(instrument)
    assert instrument.name == "Tuba"
