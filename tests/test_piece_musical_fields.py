# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for tempo, time signature and key of a piece (#388): the score form and detail page,
the history, the stock import and the setlist print view with its played snapshot.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import HTMX, log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    ObjectEvent,
    Piece,
    Role,
    ScoreSet,
    Setlist,
    SetlistEntryKind,
    User,
)
from tutti.modules.noten.catalog.service import (
    INVALID_KEY,
    INVALID_TEMPO,
    INVALID_TIME_SIGNATURE,
    SCORE_SET_KIND,
    InvalidMusicalFieldError,
)
from tutti.modules.noten.setlists.service import (
    SetlistRow,
    deserialize_row,
    mark_played,
    serialize_row,
    setlist_rows,
)
from tutti.modules.noten.stock_import.service import (
    FIELDS,
    TIME_SIGNATURE_AS_DATE,
    Table,
    analyze,
    apply_import,
    musical_values,
    suggest_mapping,
)

SCORES = "/g/beispiel/scores"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt e.V.")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor (Notenwart) of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The editor.
    """
    user = make_user(db_session, "Edda Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``noten.schreiben``.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The member.
    """
    user = make_user(db_session, "Max Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


def form_data(**overrides: str) -> dict[str, str]:
    """Builds the form of a new score set with tempo, time signature and key.

    :param overrides: Fields to replace.
    :return: Form values.
    """
    data = {
        "title": "Neues Stück",
        "status": "complete",
        "tempo": "120",
        "time_signature": "6/8",
        "musical_key": "Eb",
    }
    return {**data, **overrides}


def piece_titled(db: Session, title: str) -> Piece | None:
    """Looks up a piece by its title.

    :param db: Database session.
    :param title: Title of the piece.
    :return: The piece, ``None`` when there is none.
    """
    db.expire_all()
    return db.scalar(select(Piece).where(Piece.title == title))


# --- score form -----------------------------------------------------------------------------


def test_creating_a_score_set_stores_tempo_time_signature_and_key(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """The create form saves the three values on the new piece, the key as its code."""
    log_in(client, editor, settings)

    response = client.post(SCORES, data=form_data(), follow_redirects=False)

    piece = piece_titled(db_session, "Neues Stück")
    assert response.status_code == 303
    assert piece is not None
    assert (piece.tempo_bpm, piece.time_signature, piece.musical_key) == (120, "6/8", "Eb")
    assert piece.musical_key_name == "Es-Dur"


def test_editing_a_score_set_changes_the_values_and_empty_fields_clear_them(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The edit form overwrites the values; blank fields remove them."""
    own = make_score_set(db_session, group, "Marsch")
    log_in(client, editor, settings)
    base = {"title": "Marsch", "status": "complete"}

    client.post(
        f"{SCORES}/{own.id}/edit",
        data={**base, "tempo": "96", "time_signature": "2/4", "musical_key": "F#m"},
    )
    db_session.refresh(own.piece)
    assert (own.piece.tempo_bpm, own.piece.time_signature, own.piece.musical_key) == (
        96,
        "2/4",
        "F#m",
    )

    client.post(
        f"{SCORES}/{own.id}/edit",
        data={**base, "tempo": "", "time_signature": "", "musical_key": ""},
    )
    db_session.refresh(own.piece)
    assert (own.piece.tempo_bpm, own.piece.time_signature, own.piece.musical_key) == (
        None,
        None,
        None,
    )


def test_edit_form_preselects_the_stored_values(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The edit form shows tempo and time signature and preselects the key by its code."""
    own = make_score_set(db_session, group, "Marsch")
    own.piece.tempo_bpm = 88
    own.piece.time_signature = "3/4"
    own.piece.musical_key = "Gm"
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"{SCORES}/{own.id}/edit").text

    assert 'value="88"' in page
    assert 'value="3/4"' in page
    assert '<option value="Gm" selected>g-Moll</option>' in page


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("tempo", "0", INVALID_TEMPO),
        ("tempo", "401", INVALID_TEMPO),
        ("tempo", "abc", INVALID_TEMPO),
        ("time_signature", "3/0", INVALID_TIME_SIGNATURE),
        ("time_signature", "x", INVALID_TIME_SIGNATURE),
        ("musical_key", "H#", INVALID_KEY),
    ],
)
def test_invalid_value_on_create_shows_the_message_and_saves_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    editor: User,
    field: str,
    value: str,
    message: str,
) -> None:
    """A wrong tempo, time signature or key re-renders the form with the German message."""
    log_in(client, editor, settings)

    response = client.post(SCORES, data=form_data(**{field: value}))

    assert response.status_code == 400
    assert message in response.text
    assert piece_titled(db_session, "Neues Stück") is None


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("tempo", "401", INVALID_TEMPO),
        ("time_signature", "x", INVALID_TIME_SIGNATURE),
        ("musical_key", "H#", INVALID_KEY),
    ],
)
def test_invalid_value_on_edit_shows_the_message_and_keeps_the_old_values(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    field: str,
    value: str,
    message: str,
) -> None:
    """A rejected edit leaves tempo, time signature and key as they were."""
    own = make_score_set(db_session, group, "Marsch")
    own.piece.tempo_bpm = 100
    own.piece.time_signature = "4/4"
    own.piece.musical_key = "C"
    db_session.commit()
    log_in(client, editor, settings)

    response = client.post(
        f"{SCORES}/{own.id}/edit", data=form_data(title="Marsch", **{field: value})
    )

    db_session.refresh(own.piece)
    assert response.status_code == 400
    assert message in response.text
    assert (own.piece.tempo_bpm, own.piece.time_signature, own.piece.musical_key) == (
        100,
        "4/4",
        "C",
    )


def test_member_without_write_permission_cannot_save_the_values(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """A member gets 403 on create and edit, and the piece stays unchanged."""
    own = make_score_set(db_session, group, "Marsch")
    log_in(client, member, settings)

    created = client.post(SCORES, data=form_data())
    edited = client.post(f"{SCORES}/{own.id}/edit", data=form_data(title="Marsch"))

    assert created.status_code == 403
    assert edited.status_code == 403
    assert piece_titled(db_session, "Neues Stück") is None
    db_session.refresh(own.piece)
    assert own.piece.tempo_bpm is None


def test_non_member_gets_404_on_the_edit_with_values(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Someone outside the group neither sees nor changes the score set."""
    own = make_score_set(db_session, group, "Marsch")
    stranger = make_user(db_session, "Fremde")
    log_in(client, stranger, settings)

    response = client.post(f"{SCORES}/{own.id}/edit", data=form_data(title="Marsch"))

    assert response.status_code == 404
    db_session.refresh(own.piece)
    assert own.piece.tempo_bpm is None


def test_detail_page_shows_key_time_signature_and_tempo(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """The detail page names the key in German and shows time signature and tempo."""
    own = make_score_set(db_session, group, "Marsch")
    own.piece.tempo_bpm = 120
    own.piece.time_signature = "6/8"
    own.piece.musical_key = "Eb"
    db_session.commit()
    log_in(client, member, settings)

    page = client.get(f"{SCORES}/{own.id}").text

    assert "Es-Dur" in page
    assert "6/8" in page
    assert "120 BPM" in page


def test_detail_page_without_values_shows_no_empty_rows(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """Without the new values the detail page has no rows for them."""
    own = make_score_set(db_session, group, "Marsch")
    log_in(client, member, settings)

    page = client.get(f"{SCORES}/{own.id}").text

    assert "<dt>Tonart</dt>" not in page
    assert "<dt>Taktart</dt>" not in page
    assert "<dt>Tempo</dt>" not in page


def test_changing_the_values_is_recorded_in_the_history(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """One ``updated`` event lists the old and new value of each changed field."""
    own = make_score_set(db_session, group, "Marsch")
    log_in(client, editor, settings)

    client.post(f"{SCORES}/{own.id}/edit", data=form_data(title="Marsch"))

    event = db_session.scalar(
        select(ObjectEvent).where(
            ObjectEvent.kind == SCORE_SET_KIND,
            ObjectEvent.object_id == own.id,
            ObjectEvent.event == "updated",
        )
    )
    assert event is not None
    assert event.data["changes"] == {
        "tempo_bpm": [None, 120],
        "time_signature": [None, "6/8"],
        "musical_key": [None, "Eb"],
    }
    page = client.get(f"{SCORES}/{own.id}/history", headers=HTMX).text
    for label in ("Tempo (BPM)", "Taktart", "Tonart"):
        assert label in page


# --- stock import ---------------------------------------------------------------------------


def table_of(*rows: tuple[str, ...]) -> Table:
    """Builds a table with the headers Titel, Tonart, Taktart and BPM.

    :param rows: Data rows with four cells each.
    :return: The table.
    """
    return Table(headers=("Titel", "Tonart", "Taktart", "BPM"), rows=tuple(rows))


def test_headers_tonart_taktart_and_bpm_are_mapped_automatically() -> None:
    """The three headers are recognized and have a field name in the mapping form."""
    mapping = suggest_mapping(["Titel", "Tonart", "Taktart", "BPM"])

    assert mapping == {"title": 0, "musical_key": 1, "time_signature": 2, "tempo": 3}
    assert {"musical_key", "time_signature", "tempo"} <= set(FIELDS)


@pytest.mark.parametrize(
    ("text", "code"),
    [("B-Dur", "Bb"), ("Es-Dur", "Eb"), ("g-Moll", "Gm"), ("", None)],
)
def test_import_reads_german_keys_into_codes(text: str, code: str | None) -> None:
    """German key names become the stored code; "B" is B flat as in German."""
    values = musical_values({"musical_key": text, "tempo": "96", "time_signature": "4/4"})

    assert values == {"tempo_bpm": 96, "time_signature": "4/4", "musical_key": code}


def test_import_rejects_an_unreadable_cell() -> None:
    """A wrong value raises the error with the German message of the form."""
    with pytest.raises(InvalidMusicalFieldError, match="Tonart"):
        musical_values({"musical_key": "H#"})


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (("Marsch", "H#", "4/4", "100"), INVALID_KEY),
        (("Marsch", "C", "3/0", "100"), INVALID_TIME_SIGNATURE),
        (("Marsch", "C", "4/4", "500"), INVALID_TEMPO),
    ],
)
def test_import_marks_a_row_with_an_invalid_cell_as_error(
    db_session: Session, group: Group, row: tuple[str, ...], message: str
) -> None:
    """The row becomes an error with the message, and nothing is imported from it."""
    table = table_of(row)

    report = analyze(db_session, group.id, group.account_id, table, suggest_mapping(table.headers))

    assert report.rows[0].action == "error"
    assert message in report.rows[0].messages
    assert report.importable == 0


def test_applied_import_stores_the_values_on_the_pieces(db_session: Session, group: Group) -> None:
    """After apply the new pieces carry tempo, time signature and key code."""
    table = table_of(
        ("Radetzky-Marsch", "B-Dur", "2/4", "112"),
        ("Walzer Nr. 1", "g-Moll", "3/4", ""),
        ("Ohne Angaben", "", "", ""),
    )
    report = analyze(db_session, group.id, group.account_id, table, suggest_mapping(table.headers))

    created = apply_import(db_session, group.id, group.account_id, report)

    assert created == 3
    marsch = piece_titled(db_session, "Radetzky-Marsch")
    walzer = piece_titled(db_session, "Walzer Nr. 1")
    leer = piece_titled(db_session, "Ohne Angaben")
    assert (marsch.tempo_bpm, marsch.time_signature, marsch.musical_key) == (112, "2/4", "Bb")
    assert (walzer.tempo_bpm, walzer.time_signature, walzer.musical_key) == (None, "3/4", "Gm")
    assert (leer.tempo_bpm, leer.time_signature, leer.musical_key) == (None, None, None)


# --- setlist print --------------------------------------------------------------------------


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set whose piece has key, time signature and tempo.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The score set.
    """
    own = make_score_set(db_session, group, "Böhmischer Traum")
    own.piece.tempo_bpm = 120
    own.piece.time_signature = "6/8"
    own.piece.musical_key = "Eb"
    db_session.commit()
    return own


@pytest.fixture
def setlist(db_session: Session, group: Group, score_set: ScoreSet) -> Setlist:
    """Creates a setlist with the piece.

    :param db_session: Database session of the test.
    :param group: The group.
    :param score_set: Score set to put on the setlist.
    :return: The setlist.
    """
    result = make_setlist(db_session, group, "Frühjahrskonzert")
    add_piece_entry(db_session, result, score_set)
    return result


def print_page(client: TestClient, setlist: Setlist, query: str = "") -> str:
    """Fetches the print view of the setlist.

    :param client: Logged-in test client.
    :param setlist: Setlist to print.
    :param query: Query string without the question mark.
    :return: HTML of the print view.
    """
    return client.get(f"/g/beispiel/setlists/{setlist.id}/print?{query}").text


def test_print_column_musical_shows_key_time_signature_and_tempo(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """Ticking the column prints the summary line of the piece."""
    log_in(client, member, settings)

    page = print_page(client, setlist, "anpassen=1&spalten=musical")

    assert "Es-Dur · 6/8 · 120 BPM" in page


@pytest.mark.parametrize("variant", ["musiker", "orga", "gema"])
def test_standard_variants_do_not_show_the_musical_column(
    client: TestClient, settings: Settings, setlist: Setlist, member: User, variant: str
) -> None:
    """None of the three variants prints the column."""
    log_in(client, member, settings)

    page = print_page(client, setlist, f"variante={variant}")

    assert "Böhmischer Traum" in page
    assert "Es-Dur" not in page
    assert "120 BPM" not in page
    assert "Tonart · Takt · Tempo" not in page


def test_summary_leaves_out_what_is_unknown() -> None:
    """Only the known parts appear, and a row without any has an empty summary."""
    piece = SetlistEntryKind.PIECE
    assert SetlistRow(kind=piece, musical_key="F#m").musical_summary == "fis-Moll"
    assert SetlistRow(kind=piece, time_signature="2/4", tempo_bpm=90).musical_summary == (
        "2/4 · 90 BPM"
    )
    assert SetlistRow(kind=piece).musical_summary == ""


def test_snapshot_without_the_new_keys_can_still_be_read() -> None:
    """A snapshot written before #388 restores into a row with empty values."""
    old = {"kind": "piece", "text": None, "number": 1, "title": "Alter Marsch"}

    row = deserialize_row(old)

    assert row.title == "Alter Marsch"
    assert (row.tempo_bpm, row.time_signature, row.musical_key) == (None, None, None)
    assert row.musical_summary == ""


def test_mark_played_freezes_the_values(
    db_session: Session, setlist: Setlist, score_set: ScoreSet
) -> None:
    """After playing, later changes of the piece do not alter the snapshot rows."""
    mark_played(db_session, setlist)
    score_set.piece.musical_key = "C"
    score_set.piece.tempo_bpm = 60
    score_set.piece.time_signature = "4/4"
    db_session.commit()

    stored = setlist.played_snapshot["rows"][0]
    row = setlist_rows(setlist)[0]

    assert (stored["tempo_bpm"], stored["time_signature"], stored["musical_key"]) == (
        120,
        "6/8",
        "Eb",
    )
    assert row.musical_summary == "Es-Dur · 6/8 · 120 BPM"
    assert serialize_row(row)["musical_key"] == "Eb"


# --- unlisted key in the form ---------------------------------------------------------------


def test_edit_form_keeps_a_key_the_select_does_not_offer(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A stored "G#" appears as one selected option "Gis-Dur", and saving it unchanged keeps it."""
    own = make_score_set(db_session, group, "Marsch")
    own.piece.musical_key = "G#"
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"{SCORES}/{own.id}/edit").text
    response = client.post(
        f"{SCORES}/{own.id}/edit",
        data={"title": "Marsch", "status": "complete", "musical_key": "G#"},
        follow_redirects=False,
    )

    assert '<option value="G#" selected>Gis-Dur</option>' in page
    assert page.count("Gis-Dur") == 1
    assert response.status_code == 303
    db_session.refresh(own.piece)
    assert own.piece.musical_key == "G#"


def test_edit_form_adds_no_extra_option_for_a_listed_key(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A listed key such as "Eb" is selected once and gets no additional option."""
    own = make_score_set(db_session, group, "Marsch")
    own.piece.musical_key = "Eb"
    db_session.commit()
    log_in(client, editor, settings)

    page = client.get(f"{SCORES}/{own.id}/edit").text

    assert page.count('value="Eb"') == 1
    assert page.count("Es-Dur") == 1
    assert '<option value="Eb" selected>Es-Dur</option>' in page


# --- setlist pages --------------------------------------------------------------------------


def test_setlist_detail_shows_the_summary_in_the_row_of_the_piece(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """The setlist page appends "Es-Dur · 6/8 · 120 BPM" to the line of the piece."""
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert "Böhmischer Traum" in page
    assert "Es-Dur · 6/8 · 120 BPM" in page


def test_setlist_detail_without_values_has_no_dangling_separator(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """Without key, time signature and tempo the line ends after the composer."""
    own = make_score_set(db_session, group, "Schlichter Marsch")
    own.piece.composer = "Beispiel"
    db_session.commit()
    plain = make_setlist(db_session, group, "Ohne Angaben")
    add_piece_entry(db_session, plain, own)
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{plain.id}").text

    assert "<small>Beispiel</small>" in page
    assert "BPM" not in page
    assert "-Dur" not in page


def test_my_folder_shows_the_summary_under_the_title(
    client: TestClient, settings: Settings, setlist: Setlist, member: User
) -> None:
    """Meine Mappe shows the same summary line for the piece."""
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/folder/{setlist.id}").text

    assert "1. Böhmischer Traum" in page
    assert '<small class="d-block">Es-Dur · 6/8 · 120 BPM</small>' in page


def test_my_folder_without_values_has_no_summary_line(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """A piece without the values gets no empty summary element."""
    own = make_score_set(db_session, group, "Schlichter Marsch")
    plain = make_setlist(db_session, group, "Ohne Angaben")
    add_piece_entry(db_session, plain, own)
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/folder/{plain.id}").text

    assert "1. Schlichter Marsch" in page
    assert '<small class="d-block">' not in page


# --- stock import: Excel dates --------------------------------------------------------------


def test_import_reports_a_time_signature_that_excel_turned_into_a_date(
    db_session: Session, group: Group
) -> None:
    """The cell "2026-08-06" (a typed "6/8") is an error with the hint to format as text."""
    table = table_of(("Marsch", "C", "2026-08-06", "100"))

    report = analyze(db_session, group.id, group.account_id, table, suggest_mapping(table.headers))

    assert report.rows[0].action == "error"
    assert TIME_SIGNATURE_AS_DATE in report.rows[0].messages
    assert report.importable == 0
