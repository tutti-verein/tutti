# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for renaming the slug of a group; the old slug keeps redirecting (#830)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.service import SlugError, rename_group_slug
from tutti.models import AccountState, Group, GroupSlugAlias, Role, User

SETTINGS_SLUG = "/g/{slug}/admin/settings/slug"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group to join.
    :return: The user.
    """
    user = make_user(db_session, "Ed")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def rename(client: TestClient, old: str, new: str, confirm: bool = True):  # noqa: ANN201
    """Posts the rename form.

    :param client: Logged-in client.
    :param old: Current slug of the group.
    :param new: Slug as entered.
    :param confirm: Whether the confirmation box is ticked.
    :return: Response without following redirects.
    """
    data = {"slug": new} | ({"confirm": "1"} if confirm else {})
    return client.post(SETTINGS_SLUG.format(slug=old), data=data, follow_redirects=False)


def test_rename_redirects_and_old_url_forwards_for_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The editor renames; GET gets 302, POST 307, the query string stays."""
    log_in(client, editor, settings)

    response = rename(client, "beispiel", "neu")

    assert response.status_code == 303
    assert response.headers["location"] == "/g/neu/admin/settings"
    assert [alias.slug for alias in group.slug_aliases] == ["beispiel"]
    assert client.get("/g/neu/admin/settings").status_code == 200
    old_get = client.get("/g/beispiel/admin/settings?x=1", follow_redirects=False)
    assert old_get.status_code == 302
    assert old_get.headers["location"] == "/g/neu/admin/settings?x=1"
    old_post = client.post("/g/beispiel/admin/settings/modules", follow_redirects=False)
    assert old_post.status_code == 307
    assert old_post.headers["location"] == "/g/neu/admin/settings/modules"
    assert client.get("/g/beispiel", follow_redirects=False).headers["location"] == "/g/neu"


def test_old_slug_is_404_for_outsiders_and_anonymous(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Nobody without access learns that the group once had another slug."""
    rename_group_slug(db_session, group, "neu")
    db_session.commit()

    anonymous = client.get("/g/beispiel", follow_redirects=False)
    assert anonymous.status_code in (303, 200)
    assert "location" not in anonymous.headers or "/g/neu" not in anonymous.headers["location"]
    log_in(client, make_user(db_session, "Fremd"), settings)
    unknown = client.get("/g/gibtsnicht", follow_redirects=False)
    outsider = client.get("/g/beispiel", follow_redirects=False)
    assert outsider.status_code == unknown.status_code == 404
    assert outsider.text.replace("beispiel", "x") == unknown.text.replace("gibtsnicht", "x")


def test_collisions_with_slug_or_alias_of_another_group_are_rejected(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Another group's slug and its former slug stay blocked."""
    other = make_group(db_session, "andere")
    rename_group_slug(db_session, other, "andere-neu")
    db_session.commit()
    log_in(client, editor, settings)

    assert rename(client, "beispiel", "andere-neu").status_code == 400
    assert rename(client, "beispiel", "andere").status_code == 400
    assert group.slug == "beispiel"


def test_renaming_back_to_an_own_alias_removes_it(db_session: Session, group: Group) -> None:
    """The group may take a former slug back; the alias row goes, the other slug becomes one."""
    rename_group_slug(db_session, group, "neu")
    assert rename_group_slug(db_session, group, "beispiel") == "beispiel"
    db_session.commit()

    assert [alias.slug for alias in group.slug_aliases] == ["neu"]
    assert db_session.scalars(select(GroupSlugAlias.slug)).all() == ["neu"]


def test_slug_is_normalised_and_empty_or_unchanged_is_handled(
    db_session: Session, group: Group
) -> None:
    """Same normalisation as at creation; nothing usable is an error, the same slug a no-op."""
    assert rename_group_slug(db_session, group, "Neue Kapelle!") == "neue-kapelle"
    with pytest.raises(SlugError):
        rename_group_slug(db_session, group, "!!!")
    assert rename_group_slug(db_session, group, "neue-kapelle") == "neue-kapelle"
    assert len(group.slug_aliases) == 1


def test_confirmation_is_required(
    client: TestClient, settings: Settings, group: Group, editor: User
) -> None:
    """Without the ticked box nothing changes."""
    log_in(client, editor, settings)

    assert rename(client, "beispiel", "neu", confirm=False).status_code == 400
    assert group.slug == "beispiel"


def test_member_without_group_right_cannot_rename(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member is turned away like from the settings page itself."""
    member = make_user(db_session, "Mia")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    expected = client.get("/g/beispiel/admin/settings").status_code
    assert expected in (403, 404)
    assert rename(client, "beispiel", "neu").status_code == expected
    assert group.slug == "beispiel"


def test_new_group_cannot_take_an_alias_slug(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The app admin creating a group with a former slug gets the error."""
    rename_group_slug(db_session, group, "neu")
    admin = make_user(db_session, "Admin", is_admin=True)
    db_session.commit()
    log_in(client, admin, settings)

    response = client.post("/admin/groups", data={"name": "Alt", "slug": "beispiel"})

    assert response.status_code == 400
    assert db_session.scalar(select(Group).where(Group.slug == "beispiel")) is None


def test_web_path_below_the_old_slug_redirects_for_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A deeper web path keeps its rest when it forwards."""
    log_in(client, editor, settings)
    rename(client, "beispiel", "neu")

    response = client.get("/g/beispiel/profile", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "/g/neu/profile"


@pytest.fixture
def idp(client: TestClient, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param client: Client of the app under test.
    :param settings: Settings of the app.
    :return: The fake IdP that signs tokens.
    """
    fake = FakeIdp()
    use_fake_idp(client.app, settings, fake)
    return fake


def test_api_old_slug_redirects_with_the_api_prefix(
    client: TestClient, db_session: Session, group: Group, editor: User, idp: FakeIdp
) -> None:
    """With a Bearer token: 302 for reading, 307 for writing, the path keeps ``/api/v1``."""
    rename_group_slug(db_session, group, "neu")
    db_session.commit()
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email, groups=[]))

    read = client.get("/api/v1/g/beispiel/scores?x=1", headers=headers, follow_redirects=False)
    write = client.post(
        "/api/v1/g/beispiel/roles", headers=headers, json={}, follow_redirects=False
    )

    assert read.status_code == 302
    assert read.headers["location"] == "/api/v1/g/neu/scores?x=1"
    assert write.status_code == 307
    assert write.headers["location"] == "/api/v1/g/neu/roles"
    assert client.get("/api/v1/g/neu/scores", headers=headers).status_code == 200


def test_old_slug_of_an_account_in_deletion_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The hidden group of an account in deletion does not forward."""
    rename_group_slug(db_session, group, "neu")
    group.account.state = AccountState.DELETION
    db_session.commit()
    log_in(client, editor, settings)

    assert client.get("/g/beispiel", follow_redirects=False).status_code == 404


def test_read_only_account_cannot_rename(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Renaming is a write: a read-only account gets 403 and keeps its slug."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)

    assert rename(client, "beispiel", "neu").status_code == 403
    assert group.slug == "beispiel"


def test_lost_race_for_the_slug_is_a_normal_form_error(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the database refuses at the flush, the form shows the usual message with 400."""
    log_in(client, editor, settings)

    real_flush = Session.flush

    def refuse(self: Session, *args: object, **kwargs: object) -> None:
        """Fails like a unique constraint hit by a concurrent rename, once the slug is changed.

        :param self: Session being flushed.
        :raises IntegrityError: When the renamed group is pending.
        """
        if any(isinstance(row, Group) and row.slug == "neu" for row in self.dirty):
            raise IntegrityError("flush", {}, Exception("duplicate key"))
        real_flush(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Session, "flush", refuse)
    response = rename(client, "beispiel", "neu")
    monkeypatch.undo()

    assert response.status_code == 400
    assert "nicht verfügbar" in response.text
    db_session.expire_all()
    assert db_session.scalar(select(Group.slug).where(Group.id == group.id)) == "beispiel"
