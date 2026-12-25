# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the score archive: search, filters, form, shared pieces and notes."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import default_account
from tutti.models import Group, Piece, Role, ScoreSet, ScoreSetComment, ScoreSetStatus, User
from tutti.modules.noten.catalog.service import (
    InvalidDurationError,
    ScoreFilters,
    format_duration,
    parse_duration,
    parse_tags,
    search_score_sets,
    suggest_pieces,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` used by the tests.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group the user joins.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group the user joins.
    :return: The member.
    """
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    return user


def titles(db: Session, group: Group, **filters: object) -> list[str]:
    """Searches the score sets of a group and returns the piece titles in result order.

    :param db: Database session.
    :param group: Group to search in.
    :param filters: Fields of ``ScoreFilters``.
    :return: Titles of the found pieces.
    """
    score_sets, _ = search_score_sets(db, group.id, ScoreFilters(**filters))
    return [score_set.piece.title for score_set in score_sets]


@pytest.mark.parametrize(
    ("text", "seconds"), [("3:30", 210), ("4", 240), ("12:05", 725), (" ", None), ("", None)]
)
def test_parse_duration(text: str, seconds: int | None) -> None:
    """Durations are accepted as minutes:seconds or plain minutes, blanks mean none.

    :param text: Input as typed.
    :param seconds: Expected result.
    """
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["3:75", "abc", "1:2:3", "-1"])
def test_parse_duration_rejects_nonsense(text: str) -> None:
    """Invalid seconds, text, extra parts and negative numbers are rejected.

    :param text: Invalid input.
    """
    with pytest.raises(InvalidDurationError):
        parse_duration(text)


def test_format_duration_round_trips() -> None:
    """Formatting gives back the notation the form accepts."""
    assert format_duration(210) == "3:30"
    assert format_duration(65) == "1:05"
    assert format_duration(None) == ""


def test_parse_tags_trims_and_removes_duplicates() -> None:
    """Tags are trimmed, deduplicated and sorted, empty ones are dropped."""
    assert parse_tags(" Marsch, Polka,,Marsch ") == ["Marsch", "Polka"]


def test_search_ignores_case_and_accents(db_session: Session, group: Group) -> None:
    """Umlauts and case do not matter in the search."""
    make_score_set(db_session, group, "Böhmischer Traum")
    make_score_set(db_session, group, "Wiener Blut")

    assert titles(db_session, group, query="bohmischer") == ["Böhmischer Traum"]
    assert titles(db_session, group, query="BÖHMISCHER") == ["Böhmischer Traum"]


def test_search_tolerates_typos(db_session: Session, group: Group) -> None:
    """The trigram similarity finds titles despite a typo."""
    make_score_set(db_session, group, "Böhmischer Traum")

    assert titles(db_session, group, query="Bohmicher") == ["Böhmischer Traum"]


def test_search_covers_composer_and_arranger(db_session: Session, group: Group) -> None:
    """The search looks at composer and arranger too."""
    make_score_set(db_session, group, "Erstes", composer="Ernst Mosch")
    make_score_set(db_session, group, "Zweites", arranger="Franz Watz")
    make_score_set(db_session, group, "Drittes")

    assert titles(db_session, group, query="mosch") == ["Erstes"]
    assert titles(db_session, group, query="watz") == ["Zweites"]


def test_search_treats_like_wildcards_literally(db_session: Session, group: Group) -> None:
    """A percent sign is searched as text and does not match everything."""
    make_score_set(db_session, group, "Marsch")

    assert titles(db_session, group, query="%") == []


def test_search_never_returns_other_groups(db_session: Session, group: Group) -> None:
    """Score sets of other groups never show up."""
    other = make_group(db_session, "andere")
    make_score_set(db_session, other, "Geheimes Stück")

    assert titles(db_session, group, query="Geheimes") == []
    assert titles(db_session, group) == []


def test_filters_by_composer_genre_and_status(db_session: Session, group: Group) -> None:
    """Each filter narrows the list on its own."""
    make_score_set(db_session, group, "A", composer="Mosch", genre="Polka")
    make_score_set(
        db_session,
        group,
        "B",
        composer="Watz",
        genre="Marsch",
        status=ScoreSetStatus.INCOMPLETE,
    )

    assert titles(db_session, group, composer="Mosch") == ["A"]
    assert titles(db_session, group, genre="Marsch") == ["B"]
    assert titles(db_session, group, status=ScoreSetStatus.INCOMPLETE) == ["B"]


def test_results_sort_umlauts_like_german(db_session: Session, group: Group) -> None:
    """Umlauts sort next to their base letter."""
    for title in ["Zug", "Ärger", "Apfel"]:
        make_score_set(db_session, group, title)

    assert titles(db_session, group) == ["Apfel", "Ärger", "Zug"]


def test_list_page_filters_incomplete_for_members(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """The status filter in the query string restricts the result table."""
    make_score_set(db_session, group, "Fertig")
    make_score_set(db_session, group, "Lückenhaft", status=ScoreSetStatus.INCOMPLETE)
    log_in(client, member, settings)

    page = client.get("/g/beispiel/scores", params={"status": "incomplete"}).text

    assert "Lückenhaft" in page
    assert "Fertig" not in page.split('id="score-results"')[1].split("</main>")[0]


def test_live_search_returns_only_results_fragment(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """htmx requests for the results get the table without the page around it."""
    make_score_set(db_session, group, "Treffer")
    log_in(client, member, settings)

    response = client.get(
        "/g/beispiel/scores",
        params={"q": "Treffer"},
        headers={"HX-Request": "true", "HX-Target": "score-results"},
    )

    assert "Treffer" in response.text
    assert "<html" not in response.text


def test_pagination_shows_next_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """More than one page of results shows navigation links."""
    for number in range(51):
        make_score_set(db_session, group, f"Stück {number:02d}")
    log_in(client, member, settings)

    first = client.get("/g/beispiel/scores", params={"per_page": 50}).text
    second = client.get("/g/beispiel/scores", params={"page": 2, "per_page": 50}).text

    assert "51 Notensätze" in first
    assert "Seite 1 von 2" in first
    assert "Weiter" in first
    assert "Weiter" not in second
    assert "Zurück" in second


@pytest.mark.parametrize(
    ("params", "answer"),
    [
        ({"per_page": "²"}, 200),
        ({"per_page": "9" * 5000}, 200),
        ({"page": "99999999999999999999"}, 422),
    ],
)
def test_score_list_with_odd_numbers(
    client: TestClient,
    settings: Settings,
    group: Group,
    member: User,
    params: dict[str, str],
    answer: int,
) -> None:
    """Numbers nobody chose give the default size or are refused, never an error page (#1085)."""
    log_in(client, member, settings)

    assert client.get("/g/beispiel/scores", params=params).status_code == answer


@pytest.mark.parametrize(
    ("per_page", "rows", "pages"), [("10", 10, 3), ("25", 25, 2), ("100", 26, 1)]
)
def test_entries_per_page_can_be_chosen(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    per_page: str,
    rows: int,
    pages: int,
) -> None:
    """10, 25, 50 or 100 entries per page; the links to other pages keep the choice."""
    for number in range(26):
        make_score_set(db_session, group, f"Stück {number:02d}")
    log_in(client, member, settings)

    page = client.get("/g/beispiel/scores", params={"per_page": per_page}).text
    table = page.split("<tbody>")[1].split("</tbody>")[0]

    assert table.count("<tr>") == rows
    if pages > 1:
        assert f"Seite 1 von {pages}" in page
        assert f"per_page={per_page}&page=2" in page
    else:
        assert "Seite 1 von" not in page


@pytest.mark.parametrize("per_page", ["7", "1000", "abc", ""])
def test_unknown_page_size_falls_back_to_25(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    per_page: str,
) -> None:
    """Values outside the offered sizes give the default instead of an error."""
    for number in range(26):
        make_score_set(db_session, group, f"Stück {number:02d}")
    log_in(client, member, settings)

    response = client.get("/g/beispiel/scores", params={"per_page": per_page})

    assert response.status_code == 200
    assert response.text.split("<tbody>")[1].split("</tbody>")[0].count("<tr>") == 25


def test_editor_creates_piece_with_score_set(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Creating a score set also creates its piece with parsed duration and tags."""
    log_in(client, editor, settings)

    response = client.post(
        "/g/beispiel/scores",
        data={
            "title": "Neues Stück",
            "composer": "Ernst Mosch",
            "duration": "3:30",
            "tags": "Polka, Fest",
            "archive_number": "A-1",
            "status": "incomplete",
        },
        follow_redirects=False,
    )

    score_set = db_session.scalar(select(ScoreSet))
    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/scores/{score_set.id}"
    assert score_set.piece.duration_seconds == 210
    assert score_set.piece.tags == ["Fest", "Polka"]
    assert score_set.status == ScoreSetStatus.INCOMPLETE
    assert "Ernst Mosch" in client.get(response.headers["location"]).text


def test_title_is_required(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A blank title shows the form again with an error."""
    log_in(client, editor, settings)

    response = client.post("/g/beispiel/scores", data={"title": "  "})

    assert response.status_code == 400
    assert "Bitte einen Titel" in response.text


def test_invalid_duration_keeps_form_input(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """An invalid duration keeps the input and stores nothing."""
    log_in(client, editor, settings)

    response = client.post("/g/beispiel/scores", data={"title": "Mein Titel", "duration": "lang"})

    assert response.status_code == 400
    assert "Minuten:Sekunden" in response.text
    assert 'value="Mein Titel"' in response.text
    assert db_session.scalar(select(func.count()).select_from(Piece)) == 0


def test_form_keeps_a_stored_duration_it_does_not_take(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A longer duration from before the limit stays while another field changes (#1222)."""
    score_set = make_score_set(db_session, group, "Alter Titel")
    score_set.piece.duration_seconds = 60_000
    db_session.commit()
    log_in(client, editor, settings)
    path = f"/g/beispiel/scores/{score_set.id}/edit"
    form = {"title": "Neuer Titel", "duration": "1000:00"}

    assert client.post(path, data=form, follow_redirects=False).status_code == 303
    longer = client.post(path, data=form | {"duration": "1000:01"})

    assert longer.status_code == 400
    assert "Minuten:Sekunden" in longer.text
    db_session.refresh(score_set.piece)
    assert (score_set.piece.title, score_set.piece.duration_seconds) == ("Neuer Titel", 60_000)


def test_archive_number_is_unique_within_group_only(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Archive numbers are unique per group, other groups may use the same number."""
    make_score_set(db_session, group, "Erstes", archive_number="A-1")
    make_score_set(db_session, make_group(db_session, "andere"), "Anderes", archive_number="B-1")
    log_in(client, editor, settings)

    taken = client.post("/g/beispiel/scores", data={"title": "X", "archive_number": "A-1"})
    free = client.post(
        "/g/beispiel/scores", data={"title": "Y", "archive_number": "B-1"}, follow_redirects=False
    )

    assert taken.status_code == 400
    assert "schon vergeben" in taken.text
    assert free.status_code == 303


def test_a_change_to_a_taken_archive_number_keeps_the_input(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The form comes back with the message, nothing of the change is stored (#1296)."""
    make_score_set(db_session, group, "Erstes", archive_number="A-1")
    score_set = make_score_set(db_session, group, "Zweites", archive_number="A-2")
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/scores/{score_set.id}/edit",
        data={"title": "Neuer Titel", "archive_number": "A-1"},
    )

    assert response.status_code == 400
    assert "schon vergeben" in response.text
    assert 'value="Neuer Titel"' in response.text
    db_session.refresh(score_set)
    assert (score_set.piece.title, score_set.archive_number) == ("Zweites", "A-2")


def test_several_score_sets_may_lack_an_archive_number(db_session: Session, group: Group) -> None:
    """Missing archive numbers do not collide with each other."""
    make_score_set(db_session, group, "A")
    make_score_set(db_session, group, "B")

    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 2


def test_second_group_reuses_existing_piece(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Choosing a suggested piece links to it instead of creating a duplicate."""
    other = make_group(db_session, "andere")
    existing = make_score_set(db_session, other, "Gemeinsames Stück")
    log_in(client, editor, settings)

    page = client.get("/g/beispiel/scores/new", params={"piece_id": str(existing.piece_id)}).text
    assert "Gemeinsames Stück" in page

    client.post("/g/beispiel/scores", data={"piece_id": str(existing.piece_id)})

    assert db_session.scalar(select(func.count()).select_from(Piece)) == 1
    own = db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == group.id))
    assert own.piece_id == existing.piece_id


def test_suggestions_search_the_global_catalog(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Suggestions include pieces that only other groups own."""
    make_score_set(db_session, make_group(db_session, "andere"), "Fliegermarsch")
    log_in(client, editor, settings)

    response = client.get("/g/beispiel/pieces/suggest", params={"title": "flieger"})

    assert "Fliegermarsch" in response.text
    assert "<html" not in response.text


def test_suggestions_do_not_reveal_owning_groups(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Suggestions show the piece but neither the group nor its archive number."""
    other = make_group(db_session, "andere", "Geheime Kapelle")
    make_score_set(db_session, other, "Fliegermarsch", archive_number="GEHEIM-1")
    log_in(client, editor, settings)

    response = client.get("/g/beispiel/pieces/suggest", params={"title": "flieger"})

    assert "Geheime Kapelle" not in response.text
    assert "GEHEIM-1" not in response.text


def test_short_suggestion_query_returns_nothing(db_session: Session, group: Group) -> None:
    """A single letter is too unspecific for suggestions."""
    make_score_set(db_session, group, "Fliegermarsch")

    assert suggest_pieces(db_session, "f", default_account(db_session).id) == []


def test_owning_group_edits_shared_piece(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Piece fields change for all groups, the score set fields only for the own one."""
    other = make_group(db_session, "andere")
    foreign_score_set = make_score_set(db_session, other, "Alter Titel")
    own = make_score_set(db_session, group, piece=foreign_score_set.piece)
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/scores/{own.id}/edit",
        data={"title": "Neuer Titel", "status": "missing"},
        follow_redirects=False,
    )

    db_session.refresh(foreign_score_set)
    db_session.refresh(own)
    assert response.status_code == 303
    assert foreign_score_set.piece.title == "Neuer Titel"
    assert own.status == ScoreSetStatus.MISSING
    assert foreign_score_set.status == ScoreSetStatus.COMPLETE


def test_group_without_score_set_cannot_edit_piece(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A group may only edit pieces it owns a score set of."""
    other = make_group(db_session, "andere")
    foreign_score_set = make_score_set(db_session, other, "Fremdes Stück")
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/scores/{foreign_score_set.id}/edit", data={"title": "Gekapert"}
    )

    db_session.refresh(foreign_score_set.piece)
    assert response.status_code == 404
    assert foreign_score_set.piece.title == "Fremdes Stück"


def test_edit_form_shows_stored_values(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The edit form is filled and warns that piece fields apply to all groups."""
    own = make_score_set(db_session, group, "Gespeichert", archive_number="A-7")
    own.piece.duration_seconds = 90
    own.piece.tags = ["Polka"]
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/scores/{own.id}/edit").text

    assert 'value="Gespeichert"' in page
    assert 'value="A-7"' in page
    assert 'value="1:30"' in page
    assert "gelten für alle Gruppen" in page


def test_deleting_last_score_set_removes_piece(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A piece without any score set left is deleted as well."""
    own = make_score_set(db_session, group, "Einzelstück")
    log_in(client, editor, settings)

    client.post(f"/g/beispiel/scores/{own.id}/delete")

    assert db_session.scalar(select(func.count()).select_from(Piece)) == 0


def test_deleting_score_set_keeps_piece_of_other_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A piece another group still uses survives the deletion."""
    other = make_group(db_session, "andere")
    foreign_score_set = make_score_set(db_session, other, "Gemeinsam")
    own = make_score_set(db_session, group, piece=foreign_score_set.piece)
    log_in(client, editor, settings)

    client.post(f"/g/beispiel/scores/{own.id}/delete")

    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 1
    assert db_session.scalar(select(func.count()).select_from(Piece)) == 1


def test_member_writes_note_and_deletes_only_own(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    editor: User,
) -> None:
    """Members may write notes and delete their own, but not those of others."""
    own = make_score_set(db_session, group)
    foreign_note = ScoreSetComment(score_set_id=own.id, author_id=editor.id, body="Vom Editor")
    db_session.add(foreign_note)
    db_session.commit()
    log_in(client, member, settings)

    client.post(f"/g/beispiel/scores/{own.id}/comments", data={"body": "Tenorhorn 2 fehlt"})
    note = db_session.scalar(select(ScoreSetComment).where(ScoreSetComment.author_id == member.id))
    page = client.get(f"/g/beispiel/scores/{own.id}").text

    assert "Tenorhorn 2 fehlt" in page
    assert "Max" in page
    assert (
        client.post(f"/g/beispiel/scores/{own.id}/comments/{foreign_note.id}/delete").status_code
        == 403
    )

    note_id = note.id
    client.post(f"/g/beispiel/scores/{own.id}/comments/{note_id}/delete")
    assert db_session.get(ScoreSetComment, note_id) is None


def test_editor_deletes_notes_of_others(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    editor: User,
) -> None:
    """Editors may delete every note of the score set."""
    own = make_score_set(db_session, group)
    note = ScoreSetComment(score_set_id=own.id, author_id=member.id, body="Notiz")
    db_session.add(note)
    db_session.commit()
    note_id = note.id
    log_in(client, editor, settings)

    response = client.post(f"/g/beispiel/scores/{own.id}/comments/{note_id}/delete")

    assert response.status_code == 200
    assert db_session.get(ScoreSetComment, note_id) is None


def test_blank_note_is_ignored(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """A note of only whitespace is not stored."""
    own = make_score_set(db_session, group)
    log_in(client, member, settings)

    client.post(f"/g/beispiel/scores/{own.id}/comments", data={"body": "   "})

    assert db_session.scalar(select(func.count()).select_from(ScoreSetComment)) == 0


def test_note_keeps_text_when_author_is_gone(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """Notes of deleted users stay and show a neutral author."""
    author = make_user(db_session, "Ehemalig")
    own = make_score_set(db_session, group)
    db_session.add(ScoreSetComment(score_set_id=own.id, author_id=author.id, body="Bleibt"))
    db_session.commit()
    db_session.delete(author)
    db_session.commit()
    db_session.expire_all()
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/scores/{own.id}").text

    assert "Bleibt" in page
    assert "Ehemaliges Mitglied" in page


def test_invalid_form_input_shows_german_error(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """An unknown status value leads to the German 422 page."""
    log_in(client, editor, settings)

    response = client.post("/g/beispiel/scores", data={"title": "X", "status": "unbekannt"})

    assert response.status_code == 422
    assert "Die Eingabe ist ungültig" in response.text
