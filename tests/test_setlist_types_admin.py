# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the admin page of the setlist types (#853), ``/g/{slug}/admin/setlist-types``.

The page lists the types with the number of setlists, whoever may write in the archive adds,
renames, moves and deletes them; refusals come back as a red toast, a type of another group
answers 404 and a plain member is turned away.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_setlist, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role, SetlistType, User
from tutti.modules.noten.setlists.types import setlist_types

PAGE = "/g/beispiel/admin/setlist-types"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group, client: TestClient, settings: Settings) -> User:
    """Creates an editor of the group and logs them in.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param client: Test client.
    :param settings: Settings of the app.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def names(db: Session, group: Group) -> list[str]:
    """Lists the type names of a group in their order.

    :param db: Database session.
    :param group: Group to look at.
    :return: Names by position.
    """
    db.expire_all()
    return [item.name for item in setlist_types(db, group)]


def post(client: TestClient, path: str, **data: str):
    """Posts a form without following the redirect.

    :param client: Test client.
    :param path: Path to post to.
    :param data: Form fields.
    :return: The response.
    """
    return client.post(path, data=data, follow_redirects=False)


def test_page_lists_types_with_their_setlist_counts(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """The defaults appear in order and the count shows how many setlists use a type."""
    first = setlist_types(db_session, group)[0]
    make_setlist(db_session, group, type=first)
    make_setlist(db_session, group, type=first)
    db_session.commit()

    page = client.get(PAGE)

    assert page.status_code == 200
    assert page.text.index("Konzert") < page.text.index("Probe") < page.text.index("Umzug")
    assert "2 Setlists" in page.text
    assert "Noch nicht verwendet" in page.text


def test_adding_a_type_appends_it(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A new type lands at the end and the user returns to the page."""
    response = post(client, PAGE, name="  Ständchen ")

    assert response.status_code == 303
    assert response.headers["location"] == PAGE
    assert names(db_session, group) == ["Konzert", "Probe", "Umzug", "Ständchen"]


def test_duplicate_name_is_refused_with_a_toast(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A name that exists (ignoring case) changes nothing and shows the message at the field."""
    response = post(client, PAGE, name="probe")

    assert response.status_code == 303
    assert names(db_session, group) == ["Konzert", "Probe", "Umzug"]
    page = client.get(PAGE)
    assert "Es gibt schon einen Typ" in page.text
    assert 'data-field="name"' in page.text


def test_renaming_keeps_the_setlists(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """The setlists follow a renamed type because they point at the row."""
    first = setlist_types(db_session, group)[0]
    setlist = make_setlist(db_session, group, type=first)
    db_session.commit()

    response = post(client, f"{PAGE}/{first.id}", name="Auftritt")

    assert response.status_code == 303
    db_session.expire_all()
    assert db_session.get(SetlistType, first.id).name == "Auftritt"
    assert setlist.type_id == first.id


def test_moving_changes_the_order(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """Down moves a type behind its neighbour, up moves it back."""
    first = setlist_types(db_session, group)[0]
    db_session.commit()

    post(client, f"{PAGE}/{first.id}/move", direction="down")
    assert names(db_session, group) == ["Probe", "Konzert", "Umzug"]
    post(client, f"{PAGE}/{first.id}/move", direction="up")
    assert names(db_session, group) == ["Konzert", "Probe", "Umzug"]


def test_unused_type_is_deleted(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A type no setlist uses disappears and the rest keep their order."""
    last = setlist_types(db_session, group)[2]
    db_session.commit()

    response = post(client, f"{PAGE}/{last.id}/delete")

    assert response.status_code == 303
    assert names(db_session, group) == ["Konzert", "Probe"]


def test_used_type_is_refused(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A type with setlists stays, the message names the count, and the page disables the button."""
    first = setlist_types(db_session, group)[0]
    make_setlist(db_session, group, type=first)
    db_session.commit()

    response = post(client, f"{PAGE}/{first.id}/delete")

    assert response.status_code == 303
    assert names(db_session, group) == ["Konzert", "Probe", "Umzug"]
    page = client.get(PAGE)
    assert "wird noch von 1 Setlists benutzt" in page.text
    assert f'data-bs-target="#delete-type-{first.id}"' not in page.text


def test_last_type_is_refused(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """The only remaining type cannot be deleted."""
    types = setlist_types(db_session, group)
    for item in types[1:]:
        db_session.delete(item)
    db_session.commit()

    response = post(client, f"{PAGE}/{types[0].id}/delete")

    assert response.status_code == 303
    assert names(db_session, group) == ["Konzert"]
    assert "Der letzte Typ kann nicht gelöscht werden." in client.get(PAGE).text


def test_member_without_permission_is_refused(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """A plain member neither sees the page nor changes anything."""
    user = make_user(db_session, "Maria")
    add_member(db_session, group, user, Role.MEMBER)
    first = setlist_types(db_session, group)[0]
    db_session.commit()
    log_in(client, user, settings)

    assert client.get(PAGE).status_code == 403
    assert post(client, PAGE, name="Neu").status_code == 403
    assert post(client, f"{PAGE}/{first.id}/delete").status_code == 403
    assert names(db_session, group) == ["Konzert", "Probe", "Umzug"]


def test_type_of_another_group_is_404(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    """A foreign type id answers 404 and stays untouched."""
    foreign = setlist_types(db_session, make_group(db_session, "anders"))[0]
    db_session.commit()

    assert post(client, f"{PAGE}/{foreign.id}", name="X").status_code == 404
    assert post(client, f"{PAGE}/{foreign.id}/move", direction="up").status_code == 404
    assert post(client, f"{PAGE}/{foreign.id}/delete").status_code == 404
    assert db_session.scalars(select(SetlistType).where(SetlistType.name == "X")).all() == []
