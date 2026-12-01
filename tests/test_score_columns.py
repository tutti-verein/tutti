# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the score list columns each user chooses under "Mein Profil", and the phone menu."""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Role, User
from tutti.modules.noten.catalog.columns import COLUMN_KEYS, columns_of


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with one fully described score set.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    score_set = make_score_set(
        db_session,
        created,
        "Egerländer Gruß",
        composer="Ernst Mosch",
        arranger="Franz Bummerl",
        genre="Polka",
        archive_number="A-17",
    )
    score_set.piece.publisher = "Verlag Eins"
    score_set.piece.difficulty = "mittel"
    score_set.piece.gema_work_number = "W-4711"
    score_set.piece.duration_seconds = 215
    score_set.storage_location = "Schrank 3"
    db_session.commit()
    return created


def member_of(db: Session, group: Group, name: str = "Max") -> User:
    """Creates a plain member of the group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param name: Display name.
    :return: The member.
    """
    user = make_user(db, name)
    add_member(db, group, user, Role.MEMBER)
    return user


def headers_of(page: str) -> list[str]:
    """Reads the column headers of the score table.

    :param page: Rendered HTML.
    :return: Header texts in order.
    """
    return re.findall(r'<th scope="col">(.*?)</th>', page)


def test_default_without_a_choice_is_composer_and_status(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Who sets nothing sees the former view, with the arranger inside the composer cell."""
    log_in(client, member_of(db_session, group), settings)

    page = client.get("/g/beispiel/scores").text

    assert headers_of(page) == ["Titel", "Komponist", "Status"]
    assert "Ernst Mosch · Arr. Franz Bummerl" in page


def test_chosen_columns_show_in_table_and_phone_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """All ten fields can be ticked; table and phone list show them in the fixed order."""
    user = member_of(db_session, group)
    log_in(client, user, settings)

    response = client.post(
        "/g/beispiel/profile/columns",
        data={"columns": list(reversed(COLUMN_KEYS))},
        follow_redirects=False,
    )
    page = client.get("/g/beispiel/scores").text

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/profile"
    assert headers_of(page) == [
        "Titel",
        "Komponist",
        "Arrangeur",
        "Verlag",
        "Genre",
        "Schwierigkeit",
        "GEMA-Werknummer",
        "Dauer",
        "Tonart",
        "Taktart",
        "Tempo",
        "Status",
        "Archivnummer",
        "Lagerort",
    ]
    for value in ("Verlag Eins", "mittel", "W-4711", "3:35", "A-17", "Schrank 3", "Polka"):
        assert f"<td>{value}</td>" in page
    assert "Archivnummer: A-17" in page
    assert "Ernst Mosch · Arr." not in page


def test_title_only_is_a_choice(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Ticking nothing leaves the title; it does not fall back to the default."""
    user = member_of(db_session, group)
    log_in(client, user, settings)
    client.post("/g/beispiel/profile/columns", data={})

    page = client.get("/g/beispiel/scores").text

    db_session.refresh(user)
    assert user.score_columns == []
    assert headers_of(page) == ["Titel"]
    assert "<td>Ernst Mosch" not in page
    assert "Arr. Franz" not in page


def test_unknown_keys_are_ignored_on_save_and_on_read(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A made-up key is dropped when saving; a stale stored key never breaks the list."""
    user = member_of(db_session, group)
    log_in(client, user, settings)
    client.post("/g/beispiel/profile/columns", data={"columns": ["genre", "nope", "genre"]})
    db_session.refresh(user)
    assert user.score_columns == ["genre"]

    user.score_columns = ["removed", "genre"]
    db_session.commit()

    assert [column.key for column in columns_of(user)] == ["genre"]
    assert headers_of(client.get("/g/beispiel/scores").text) == ["Titel", "Genre"]


def test_reset_goes_back_to_the_default(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The reset button clears the choice."""
    user = member_of(db_session, group)
    log_in(client, user, settings)
    client.post("/g/beispiel/profile/columns", data={"columns": ["genre"]})

    client.post("/g/beispiel/profile/columns", data={"reset": "1", "columns": ["genre"]})

    db_session.refresh(user)
    assert user.score_columns is None
    assert headers_of(client.get("/g/beispiel/scores").text) == ["Titel", "Komponist", "Status"]


def test_choice_of_one_user_does_not_change_another_and_holds_in_all_groups(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The choice sits at the user: other users keep the default, other groups follow it."""
    other_group = make_group(db_session, "muster")
    make_score_set(db_session, other_group, "Fremdes Stück", composer="Jemand")
    chooser = member_of(db_session, group, "Ada")
    add_member(db_session, other_group, chooser, Role.MEMBER)
    other = member_of(db_session, group, "Max")
    log_in(client, chooser, settings)
    client.post("/g/beispiel/profile/columns", data={"columns": ["genre"]})

    assert headers_of(client.get("/g/muster/scores").text) == ["Titel", "Genre"]

    log_in(client, other, settings)
    assert headers_of(client.get("/g/beispiel/scores").text) == ["Titel", "Komponist", "Status"]


def test_non_member_cannot_change_columns_of_a_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The route sits behind the group access: a stranger gets 404 and nothing changes."""
    stranger = make_user(db_session, "Fremd")
    log_in(client, stranger, settings)

    response = client.post("/g/beispiel/profile/columns", data={"columns": ["genre"]})

    db_session.refresh(stranger)
    assert response.status_code == 404
    assert stranger.score_columns is None


def test_profile_page_lists_all_fields_with_the_current_choice(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The profile shows a checkbox per field; the default ticks composer and status."""
    log_in(client, member_of(db_session, group), settings)

    page = client.get("/g/beispiel/profile").text

    assert page.count('name="columns"') == len(COLUMN_KEYS)
    assert re.search(r'id="column-composer"[^>]*checked', page)
    assert re.search(r'id="column-status"[^>]*checked', page)
    assert not re.search(r'id="column-genre"[^>]*checked', page)


def test_profile_page_has_the_phone_menu(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Color mode and logout are on the profile page; the group switch only with several groups."""
    user = member_of(db_session, group)
    log_in(client, user, settings)

    single = client.get("/g/beispiel/profile").text
    assert 'id="phone-mode"' in single
    assert 'action="/auth/logout"' in single
    assert "Gruppe wechseln" not in single

    other_group = make_group(db_session, "muster", "Brassband Musterhausen")
    add_member(db_session, other_group, user, Role.MEMBER)
    multiple = client.get("/g/beispiel/profile").text
    assert "Gruppe wechseln" in multiple
    assert 'href="/g/muster"' in multiple
