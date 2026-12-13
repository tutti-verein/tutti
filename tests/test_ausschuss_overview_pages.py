# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start page and the search page of the committee (#600).

Rights (200, 403, 404, module off), the cards of the start page with their empty states, the
button "Thema einreichen" only for writers, the search form with filters and pages, the excerpt
escaped by the template and, the main point, nothing confidential on either page for a reader
without ``ausschuss.vertraulich``: not in a list, not in a number, not in an excerpt. Groups, names
and dates are invented.
"""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import make_committee_meeting, make_group
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tests.test_ausschuss_search import World, build_world
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, WRITE
from tutti.modules.ausschuss.items import ItemValues, create_item
from tutti.modules.ausschuss.meetings import add_section
from tutti.modules.ausschuss.topics import TopicValues, create_topic

BASE = "/g/beispiel/committee"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def world(db_session: Session, group: Group) -> World:
    """Builds the minutes of the search tests (a confidential item, decision, task and topic).

    :return: The meetings and rubrics.
    """
    return build_world(db_session, group)


@pytest.fixture
def reader(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who may read, without the right for confidential items.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ)
    return client


def trusted(client: TestClient, settings: Settings, db_session: Session, group: Group):
    """Gives a second client a member who may read and see confidential items.

    :return: The logged-in client.
    """
    other = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Vertraut", READ, CONFIDENTIAL)
    log_in(other, user, settings)
    return other


def hits(text: str) -> int:
    """Reads the number of hits a search page names.

    :param text: Body of the page.
    :return: The number, 0 when the page names none.
    """
    found = re.search(r"(\d+) Treffer", text)
    return int(found.group(1)) if found else 0


# --- Rights -----------------------------------------------------------------------------------


@pytest.mark.parametrize("tail", ["", "/search", "/search?q=Dach"])
def test_pages_follow_the_read_right_and_the_module_switch(
    client: TestClient, settings: Settings, db_session: Session, group: Group, tail: str
) -> None:
    """A reader gets 200, a plain member 403, a stranger and a group with the module off 404."""
    sign_in(client, settings, db_session, group, READ)
    assert client.get(f"{BASE}{tail}").status_code == 200

    plain = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Ohne Recht")
    log_in(plain, user, settings)
    assert plain.get(f"{BASE}{tail}").status_code == 403

    stranger = TestClient(client.app)
    elsewhere = make_group(db_session, "anderswo")
    elsewhere.enabled_modules = [*elsewhere.enabled_modules, "ausschuss"]
    other, _membership = with_permissions(db_session, elsewhere, "Fremd", READ)
    log_in(stranger, other, settings)
    assert stranger.get(f"{BASE}{tail}").status_code == 404

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}{tail}").status_code == 404


def test_the_menu_has_the_search_after_the_overview(reader: TestClient) -> None:
    """The module menu lists "Suche" right behind "Übersicht"."""
    body = reader.get(BASE).text

    assert f'href="{BASE}/search"' in body
    assert body.index(f'href="{BASE}"') < body.index(f'href="{BASE}/search"')


# --- Start page -------------------------------------------------------------------------------


def test_a_group_without_meetings_shows_friendly_empty_states(reader: TestClient) -> None:
    """Every card says what is missing instead of staying blank; the search box is on top."""
    body = reader.get(BASE).text

    for text in (
        "Keine Sitzung geplant.",
        "Keine Aufgabe ist überfällig.",
        "Alle Einladungen sind beantwortet.",
        "In dieser Zeit hat niemand Geburtstag.",
        "Noch kein Protokoll ist abgeschlossen.",
        "Alle Protokolle sind abgeschlossen.",
        "Es wartet kein eingereichtes Thema.",
    ):
        assert text in body, text
    assert f'action="{BASE}/search"' in body
    assert "Thema einreichen" not in body


def test_the_start_page_shows_the_next_meeting_with_its_agenda(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """The next planned meeting comes with title, day and its items; an older one does not."""
    meeting = make_committee_meeting(
        db_session, group, today() + timedelta(days=9), title="Sitzung im Mai"
    )
    make_committee_meeting(db_session, group, today() + timedelta(days=40), title="Später")
    section = add_section(db_session, group, meeting, name="Musik")
    create_item(db_session, group, section, ItemValues(title="Neue Marschbücher"))
    db_session.commit()

    body = reader.get(BASE).text

    assert "Sitzung im Mai" in body
    assert "Später" not in body
    assert "Neue Marschbücher" in body
    assert f"{BASE}/meetings/{meeting.id}#item-" in body


def test_only_a_writer_gets_the_button_and_the_dialog_to_submit_a_topic(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The button opens the dialog of the page "Themen"; a reader sees neither."""
    sign_in(client, settings, db_session, group, READ)
    assert "topic-modal" not in client.get(BASE).text

    writer = TestClient(client.app)
    user, _member = with_permissions(db_session, group, "Schreibt", READ, WRITE)
    log_in(writer, user, settings)
    body = writer.get(BASE).text

    assert 'data-bs-target="#topic-modal"' in body
    assert 'id="topic-modal"' in body
    assert f'data-return="{BASE}"' in body
    assert "committee-topics.js" in body


def test_confidential_things_are_missing_from_the_start_page_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Agenda item and topic count are left out for a reader, shown to one with the right."""
    meeting = make_committee_meeting(
        db_session, group, today() + timedelta(days=3), title="Sitzung im Juni"
    )
    section = add_section(db_session, group, meeting, name="Vorstand")
    create_item(db_session, group, section, ItemValues(title="Offener Punkt"))
    create_item(
        db_session, group, section, ItemValues(title="Vertrauliche Kündigung", confidential=True)
    )
    create_topic(db_session, group, TopicValues(title="Vertrauliches Thema", confidential=True))
    create_topic(db_session, group, TopicValues(title="Gewöhnliches Thema"))
    db_session.commit()
    sign_in(client, settings, db_session, group, READ)

    plain = client.get(BASE).text
    allowed = trusted(client, settings, db_session, group).get(BASE).text

    assert "Offener Punkt" in plain
    assert "Vertrauliche Kündigung" not in plain
    assert "1 Thema wartet" in plain
    assert "Vertrauliche Kündigung" in allowed
    assert "2 Themen warten" in allowed


# --- Search page ------------------------------------------------------------------------------


def test_the_search_without_a_text_shows_the_empty_form(reader: TestClient) -> None:
    """No text: the form, the filters and a hint, no list."""
    body = reader.get(f"{BASE}/search").text

    assert "Was suchst du?" in body
    assert 'name="q"' in body
    assert 'name="year"' in body
    assert 'name="rubric"' in body
    assert "Treffer" not in body


def test_a_word_of_an_old_minute_is_found_with_kind_status_year_and_link(
    reader: TestClient, world: World
) -> None:
    """The list names the kind, the meeting, the status and links to the minutes."""
    body = reader.get(f"{BASE}/search?q=Dachsanierung").text

    assert hits(body) >= 2
    assert "Beschluss" in body
    assert "Punkt" in body
    assert "Abgeschlossen" in body
    assert "Sitzung im März 2024" in body
    assert f"{BASE}/meetings/{world.old.id}/minutes#item-" in body
    assert "<mark>" in body


def test_nothing_found_says_so(reader: TestClient, world: World) -> None:
    """A word nobody wrote gives the hint instead of a list."""
    body = reader.get(f"{BASE}/search?q=Kaffeemaschine").text

    assert "Nichts gefunden." in body
    assert "Kaffeemaschine" in body
    assert 'class="nw-hit"' not in body


def test_the_excerpt_is_escaped_and_only_the_found_word_is_marked(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Markup in a minute stays text; the only tag the page adds is ``mark``."""
    meeting = make_committee_meeting(db_session, group, today() + timedelta(days=2))
    section = add_section(db_session, group, meeting, name="Vorstand")
    create_item(
        db_session,
        group,
        section,
        ItemValues(
            title="Skriptpunkt <script>alert(1)</script>",
            preparation="Das Wort Zimtstern steht neben <i>kursiv</i> und a < b > c.",
        ),
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ)

    body = client.get(f"{BASE}/search?q=Zimtstern").text

    assert "<script>alert" not in body
    assert "<i>kursiv" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "<mark>Zimtstern</mark>" in body


def test_a_query_with_markup_is_echoed_escaped(reader: TestClient, world: World) -> None:
    """The text typed comes back in the field and in the hint without becoming markup."""
    body = reader.get(f"{BASE}/search", params={"q": '"><script>alert(1)</script>'}).text

    assert "<script>alert" not in body
    assert "&lt;script&gt;" in body


def test_the_pages_cover_all_hits_without_overlap(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Twenty-five hits make two pages with links forward and back; too far shows the last."""
    meeting = make_committee_meeting(db_session, group, today() + timedelta(days=5))
    section = add_section(db_session, group, meeting, name="Vorstand")
    for number in range(25):
        create_item(db_session, group, section, ItemValues(title=f"Pagwort Nummer {number:02d}"))
    db_session.commit()

    first = reader.get(f"{BASE}/search?q=Pagwort").text
    second = reader.get(f"{BASE}/search?q=Pagwort&page=2").text
    beyond = reader.get(f"{BASE}/search?q=Pagwort&page=99").text
    nonsense = reader.get(f"{BASE}/search?q=Pagwort&page=abc").text

    assert hits(first) == 25
    assert first.count('class="nw-hit"') == 20
    assert second.count('class="nw-hit"') == 5
    assert "Seite 1 von 2" in first
    assert "page=2" in first
    assert "Weiter" in first
    assert "Zurück" not in first
    assert "Seite 2 von 2" in second
    assert "Zurück" in second
    assert "Weiter" not in second
    titles_first = set(re.findall(r"Nummer \d\d", first))
    titles_second = set(re.findall(r"Nummer \d\d", second))
    assert len(titles_first) == 20
    assert len(titles_second) == 5
    assert not titles_first & titles_second
    assert "Seite 2 von 2" in beyond
    assert "Seite 1 von 2" in nonsense


def test_the_filters_year_and_rubric_narrow_the_hits_and_keep_the_text(
    reader: TestClient, world: World
) -> None:
    """The year takes the meetings of that year, the rubric its sections; both stay selected."""
    everything = reader.get(f"{BASE}/search?q=Dach").text
    in_2024 = reader.get(f"{BASE}/search?q=Dach&year=2024").text
    in_2030 = reader.get(f"{BASE}/search?q=Dach&year=2030").text
    money = reader.get(f"{BASE}/search?q=Dach&rubric={world.finanzen.id}").text
    board = reader.get(f"{BASE}/search?q=Dach&rubric={world.vorstand.id}&year=2030").text

    assert "Dachfest planen" in everything
    assert "Dachfest planen" not in in_2024
    assert "Dachsanierung" in in_2024
    assert "Dachsanierung" not in in_2030
    assert "Dachfest planen" in in_2030
    assert hits(money) == 0
    assert "Dachfest planen" in board
    assert f'value="{world.vorstand.id}" selected' in board
    assert 'value="2030" selected' in board
    assert 'value="Dach"' in board


def test_a_filter_that_does_not_fit_is_switched_off_with_a_hint(
    reader: TestClient, db_session: Session, world: World
) -> None:
    """A foreign rubric, a made-up id and a wild year do not break the page."""
    foreign = make_group(db_session, "anderswo")
    from tests.factories import make_rubric

    strange = make_rubric(db_session, foreign, "Fremd")

    for params in (
        f"q=Dach&rubric={strange.id}",
        "q=Dach&rubric=kein-id",
        "q=Dach&year=17",
        "q=Dach&year=abc",
    ):
        response = reader.get(f"{BASE}/search?{params}")
        assert response.status_code == 200, params
        assert "der Filter ist aus." in response.text, params
        assert hits(response.text) >= 1, params


def test_a_very_long_text_is_cut(reader: TestClient, world: World) -> None:
    """The text is cut to the length the service takes, the page still answers."""
    response = reader.get(f"{BASE}/search", params={"q": "Dach " * 500})

    assert response.status_code == 200


# --- Confidential ----------------------------------------------------------------------------


def test_confidential_hits_are_neither_listed_nor_counted_without_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group, world: World
) -> None:
    """The word of the confidential item finds only the public part; the right adds the rest."""
    sign_in(client, settings, db_session, group, READ)
    allowed = trusted(client, settings, db_session, group)

    plain = client.get(f"{BASE}/search?q=Zeppelin").text
    trusting = allowed.get(f"{BASE}/search?q=Zeppelin").text

    assert hits(plain) == 0
    assert "Nichts gefunden." in plain
    for secret in ("Personalie Dirigent", "Abfindung", "Gehaltsstreit", "Zeppelinvertrag"):
        assert secret not in plain, secret
    for shown in ("Personalie Dirigent", "Abfindung", "Zeppelinvertrag"):
        assert shown in trusting, shown
    assert hits(trusting) >= 3


def test_a_shared_word_gives_the_same_number_as_without_the_confidential_item(
    client: TestClient, settings: Settings, db_session: Session, group: Group, world: World
) -> None:
    """ "Probenraum" is in a public and a confidential item: the total shows only the public one."""
    sign_in(client, settings, db_session, group, READ)
    allowed = trusted(client, settings, db_session, group)

    plain = client.get(f"{BASE}/search?q=Probenraum").text
    trusting = allowed.get(f"{BASE}/search?q=Probenraum").text

    assert hits(plain) == 1
    assert hits(trusting) == 2
    assert "Personalie Dirigent" not in plain
    assert "Personalie Dirigent" in trusting


def test_typos_and_filters_do_not_reveal_confidential_hits_either(
    reader: TestClient, world: World
) -> None:
    """A typo of the secret word, the year and the rubric show nothing of it."""
    for params in (
        "q=Zepelin",
        "q=Zeppelin&year=2024",
        f"q=Zeppelin&rubric={world.vorstand.id}",
        "q=Abfindung",
    ):
        body = reader.get(f"{BASE}/search?{params}").text
        assert hits(body) == 0, params
        assert "Abfindung für" not in body, params
        assert "Personalie" not in body, params
