# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for setlists: display and edit mode, durations, played snapshots and read-only state."""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    Group,
    Piece,
    Role,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistStatus,
    User,
)
from tutti.modules.noten.setlists.service import (
    count_missing_durations,
    mark_played,
    reopen,
    section_durations,
    setlist_rows,
    total_duration,
)
from tutti.modules.noten.setlists.types import setlist_types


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
    :param group: Group the objects belong to.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The member.
    """
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def setlist(db_session: Session, group: Group) -> Setlist:
    """Creates an empty planned concert setlist.

    :param db_session: Database session of the test.
    :param group: Group the objects belong to.
    :return: The setlist.
    """
    return make_setlist(db_session, group)


def row_titles(setlist: Setlist) -> list[str | None]:
    """Lists the rows of a setlist by title, headings by their text.

    :param setlist: Setlist to read.
    :return: Title or text per row.
    """
    return [row.title or row.text for row in setlist_rows(setlist)]


def test_editor_creates_setlist(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A new setlist is planned and shows its German occasion."""
    log_in(client, editor, settings)
    parade = setlist_types(db_session, group)[2]

    response = client.post(
        "/g/beispiel/setlists",
        data={
            "name": "Sommerfest",
            "kind": "event",
            "type_id": str(parade.id),
            "event_date": "2027-06-12",
            "location": "Beispiel",
        },
        follow_redirects=False,
    )

    created = db_session.scalar(select(Setlist))
    assert response.status_code == 303
    assert created.kind == SetlistKind.EVENT
    assert created.type_id == parade.id
    assert created.event_date == date(2027, 6, 12)
    assert created.status == SetlistStatus.PLANNED
    # A new setlist opens in the edit mode to add the pieces
    assert response.headers["location"].endswith("/edit")
    assert "Umzug" in client.get(response.headers["location"]).text


def test_date_is_optional(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """An empty date field stores no date."""
    log_in(client, editor, settings)

    response = client.post(
        "/g/beispiel/setlists",
        data={"name": "Probe", "event_date": ""},
        follow_redirects=False,
    )

    assert response.status_code == 303
    created = db_session.scalar(select(Setlist))
    assert created.event_date is None
    # Without a type in the form the first type of the group is used
    assert created.type.name == "Konzert"


def test_list_shows_newest_event_first(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """Setlists without date come after all dated ones."""
    make_setlist(db_session, group, "Alt", event_date=date(2026, 1, 1))
    make_setlist(db_session, group, "Neu", event_date=date(2027, 1, 1))
    make_setlist(db_session, group, "Ohne Datum")
    log_in(client, member, settings)

    page = client.get("/g/beispiel/setlists").text

    assert page.index("Neu") < page.index("Alt") < page.index("Ohne Datum")


def save(client: TestClient, setlist: Setlist, entries: list[tuple[str, str]], **fields: str):
    """Posts the edit form like the browser does on "Speichern".

    :param client: Logged-in client.
    :param setlist: Setlist to save.
    :param entries: Pairs of kind (``piece`` or ``heading``) and value, in display order.
    :param fields: Details that differ from the setlist's current ones.
    :return: Response of the save request.
    """
    data = {
        "name": setlist.name,
        "kind": setlist.kind.value,
        "entries": "1",
        "entry_kind": [kind for kind, _ in entries],
        "entry_value": [value for _, value in entries],
        **fields,
    }
    return client.post(f"/g/beispiel/setlists/{setlist.id}/edit", data=data, follow_redirects=False)


def test_edit_mode_saves_details_and_entries_together(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """One save stores name, order, added pieces and headings; pieces are numbered."""
    march = make_score_set(db_session, group, "Marsch")
    polka = make_score_set(db_session, group, "Polka")
    log_in(client, editor, settings)

    response = save(
        client,
        setlist,
        [("piece", str(polka.id)), ("heading", " Pause "), ("piece", str(march.id))],
        name="Sommerkonzert",
    )

    assert response.status_code == 303
    db_session.refresh(setlist)
    assert setlist.name == "Sommerkonzert"
    assert [(row.kind, row.number, row.title, row.text) for row in setlist_rows(setlist)] == [
        (SetlistEntryKind.PIECE, 1, "Polka", None),
        (SetlistEntryKind.HEADING, None, None, "Pause"),
        (SetlistEntryKind.PIECE, 2, "Marsch", None),
    ]


def test_edit_mode_replaces_order_and_removes_lines(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """Lines left out are removed, the rest takes the new order."""
    first = make_score_set(db_session, group, "Erstes")
    second = make_score_set(db_session, group, "Zweites")
    add_piece_entry(db_session, setlist, first)
    add_piece_entry(db_session, setlist, second)
    add_heading_entry(db_session, setlist, "Weg")
    log_in(client, editor, settings)

    save(client, setlist, [("piece", str(second.id)), ("piece", str(first.id))])

    db_session.refresh(setlist)
    assert row_titles(setlist) == ["Zweites", "Erstes"]
    assert db_session.scalar(select(func.count()).select_from(SetlistEntry)) == 2


def test_saving_without_lines_empties_the_setlist(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """When the form carries the entries, an empty list means no entries."""
    add_heading_entry(db_session, setlist, "Weg")
    log_in(client, editor, settings)

    save(client, setlist, [])

    assert db_session.scalar(select(func.count()).select_from(SetlistEntry)) == 0


def test_details_without_entry_marker_keep_the_entries(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """A form without the entry marker only changes the details, never wipes the list."""
    add_heading_entry(db_session, setlist, "Bleibt")
    log_in(client, editor, settings)

    client.post(f"/g/beispiel/setlists/{setlist.id}/edit", data={"name": "Neu", "kind": "event"})

    db_session.refresh(setlist)
    assert setlist.name == "Neu"
    assert row_titles(setlist) == ["Bleibt"]


@pytest.mark.parametrize(
    "entries",
    [
        [("heading", "  ")],
        [("piece", "keine-id")],
        [("piece", str(uuid.uuid4()))],
        [("comment", "x")],
    ],
    ids=["empty heading", "invalid id", "unknown score set", "unknown kind"],
)
def test_invalid_lines_change_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
    entries: list[tuple[str, str]],
) -> None:
    """A broken line answers 400 with the edit page and leaves name and entries as they were."""
    add_heading_entry(db_session, setlist, "Bleibt")
    log_in(client, editor, settings)

    response = save(client, setlist, entries, name="Geändert")

    assert response.status_code == 400
    assert "Nichts wurde gespeichert" in response.text
    db_session.expire_all()
    assert setlist.name == "Frühjahrskonzert"
    assert row_titles(setlist) == ["Bleibt"]


def test_unequal_entry_lists_are_refused(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """Kinds and values must pair up, otherwise nothing is saved."""
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/setlists/{setlist.id}/edit",
        data={"name": "X", "kind": "event", "entries": "1", "entry_kind": ["heading"]},
    )

    assert response.status_code == 400


def test_score_set_of_foreign_group_cannot_be_added(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """A score set of another group is refused and adds nothing."""
    foreign = make_score_set(db_session, make_group(db_session, "andere"), "Fremd")
    log_in(client, editor, settings)

    response = save(client, setlist, [("piece", str(foreign.id))])

    assert response.status_code == 400
    assert db_session.scalar(select(func.count()).select_from(SetlistEntry)) == 0


def test_edit_mode_lists_the_current_entries(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """The edit page carries every line as form fields in the current order."""
    march = make_score_set(db_session, group, "Marsch")
    add_piece_entry(db_session, setlist, march)
    add_heading_entry(db_session, setlist, "Pause")
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}/edit").text

    assert f'name="entry_value" value="{march.id}"' in page
    assert page.index(str(march.id)) < page.index('value="Pause"')
    assert 'name="entries" value="1"' in page
    assert "Speichern" in page


def test_display_mode_has_no_breadcrumbs_and_no_inputs(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """The setlist opens for reading; changes only happen after "Bearbeiten"."""
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Marsch"))
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert "1. Marsch" in page
    assert f'href="/g/beispiel/setlists/{setlist.id}/edit"' in page
    assert "Brotkrumen" not in page
    assert 'name="entry_value"' not in page
    assert "data-drag-handle" not in page


def test_database_refuses_entry_pointing_into_another_group(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """The composite foreign key keeps entries inside their group even without the app."""
    foreign = make_score_set(db_session, make_group(db_session, "andere"), "Fremd")

    with db_session.begin_nested(), pytest.raises(IntegrityError):
        db_session.add(
            SetlistEntry(
                group_id=setlist.group_id,
                setlist_id=setlist.id,
                position=0,
                kind=SetlistEntryKind.PIECE,
                score_set_id=foreign.id,
            )
        )
        db_session.flush()


def test_database_refuses_piece_entry_without_score_set(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """The check constraint requires a score set for piece entries."""
    with db_session.begin_nested(), pytest.raises(IntegrityError):
        db_session.add(
            SetlistEntry(
                group_id=setlist.group_id,
                setlist_id=setlist.id,
                position=0,
                kind=SetlistEntryKind.PIECE,
            )
        )
        db_session.flush()


def test_candidates_come_from_own_group_only(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """The search for pieces to add only shows the own group's score sets."""
    make_score_set(db_session, group, "Eigener Marsch")
    make_score_set(db_session, make_group(db_session, "andere"), "Fremder Marsch")
    log_in(client, editor, settings)

    response = client.get(f"/g/beispiel/setlists/{setlist.id}/candidates", params={"q": "marsch"})

    assert "Eigener Marsch" in response.text
    assert "Fremder Marsch" not in response.text


def test_total_duration_counts_pieces_and_names_gaps(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Pieces without duration are left out of the total and counted separately."""
    with_duration = make_score_set(db_session, group, "Mit Dauer")
    with_duration.piece.duration_seconds = 200
    add_piece_entry(db_session, setlist, with_duration)
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Ohne Dauer"))
    add_heading_entry(db_session, setlist, "Pause")

    rows = setlist_rows(setlist)

    assert total_duration(rows) == 200
    assert count_missing_durations(rows) == 1


def test_detail_page_shows_total_duration(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    setlist: Setlist,
) -> None:
    """The detail page shows the total and how many pieces it leaves out."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.duration_seconds = 210
    add_piece_entry(db_session, setlist, score_set)
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Ohne"))
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert "Gesamtdauer: 3:30" in page
    assert "1 Stück ohne Angabe nicht mitgezählt" in page


def build_two_set_setlist(db: Session, group: Group, setlist: Setlist) -> None:
    """Fills a setlist with an opening piece, "Set 1" (240 s and one gap) and "Set 2" (300 s).

    :param db: Database session of the test.
    :param group: Group the pieces belong to.
    :param setlist: Empty setlist to fill.
    """
    for title, seconds in [("Opener", 60), ("Marsch", 120), ("Walzer", 120), ("Ohne", None)]:
        score_set = make_score_set(db, group, title)
        score_set.piece.duration_seconds = seconds
        if title == "Marsch":
            add_piece_entry(db, setlist, make_score_set(db, group, "Zwischen"))
            add_heading_entry(db, setlist, "Set 1")
        add_piece_entry(db, setlist, score_set)
    add_heading_entry(db, setlist, "Set 2")
    polka = make_score_set(db, group, "Polka")
    polka.piece.duration_seconds = 300
    add_piece_entry(db, setlist, polka)
    add_heading_entry(db, setlist, "Noch nicht importiert: Foo")
    add_heading_entry(db, setlist, "Zugabe")


def test_section_durations_sum_pieces_up_to_the_next_heading(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Each heading sums its pieces, gaps are counted, hint lines and the total stay consistent."""
    build_two_set_setlist(db_session, group, setlist)

    rows = setlist_rows(setlist)
    sections = section_durations(rows)

    assert [(s.text, s.duration_seconds, s.missing_durations, s.piece_count) for s in sections] == [
        (None, 60, 1, 2),
        ("Set 1", 240, 1, 3),
        ("Set 2", 300, 0, 1),
        ("Zugabe", 0, 0, 0),
    ]
    assert sections[0].row_index is None
    assert [rows[s.row_index].text for s in sections[1:]] == ["Set 1", "Set 2", "Zugabe"]
    assert sum(s.duration_seconds for s in sections) == total_duration(rows)
    assert sum(s.missing_durations for s in sections) == count_missing_durations(rows)


def test_section_durations_are_empty_without_headings(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """A setlist without headings has no sections, only the total."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.duration_seconds = 100
    add_piece_entry(db_session, setlist, score_set)

    assert section_durations(setlist_rows(setlist)) == []


def test_hint_line_inside_a_section_keeps_the_following_pieces_in_it(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """A forScore hint line is no section: the pieces after it count for the section before."""
    add_heading_entry(db_session, setlist, "Set 1")
    for seconds in (100, 200):
        score_set = make_score_set(db_session, group, f"Stück {seconds}")
        score_set.piece.duration_seconds = seconds
        add_piece_entry(db_session, setlist, score_set)
        if seconds == 100:
            add_heading_entry(db_session, setlist, "Nicht im Bestand: Foo")

    sections = section_durations(setlist_rows(setlist))

    assert [(s.text, s.duration_seconds, s.piece_count) for s in sections] == [("Set 1", 300, 2)]


def test_played_setlist_sections_come_from_the_snapshot(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Changing a piece after the performance does not change the sections of a played setlist."""
    add_heading_entry(db_session, setlist, "Set 1")
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.duration_seconds = 200
    add_piece_entry(db_session, setlist, score_set)
    mark_played(db_session, setlist)
    score_set.piece.duration_seconds = 999
    db_session.commit()

    sections = section_durations(setlist_rows(setlist))

    assert [(s.text, s.duration_seconds) for s in sections] == [("Set 1", 200)]


def test_detail_page_shows_the_duration_of_each_section(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    setlist: Setlist,
) -> None:
    """The heading shows the section sum and how many pieces it leaves out."""
    build_two_set_setlist(db_session, group, setlist)
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    # "Zugabe" is empty, so only Set 1 and Set 2 show a duration
    assert page.count('class="nw-section-duration"') == 2
    assert "4:00 · 1 Stück ohne Dauer" in page
    assert ">5:00</small>" in page
    assert "setlist_heading" not in page


def test_snapshot_freezes_data_when_set_to_played(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Later changes to pieces and score sets do not alter a played setlist."""
    score_set = make_score_set(
        db_session, group, "Originaltitel", composer="Mosch", archive_number="A-1"
    )
    score_set.piece.duration_seconds = 180
    score_set.piece.gema_work_number = "123"
    add_piece_entry(db_session, setlist, score_set)

    mark_played(db_session, setlist)

    score_set.piece.title = "Geänderter Titel"
    score_set.piece.composer = "Jemand anderes"
    score_set.piece.duration_seconds = 999
    score_set.piece.gema_work_number = "999"
    score_set.archive_number = "B-2"
    db_session.commit()
    db_session.expire_all()

    row = setlist_rows(db_session.get(Setlist, setlist.id))[0]
    assert (row.title, row.composer, row.duration_seconds, row.gema_work_number) == (
        "Originaltitel",
        "Mosch",
        180,
        "123",
    )
    assert row.archive_number == "A-1"


def test_snapshot_keeps_headings_order_and_comments(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """The snapshot keeps headings, numbering and notes."""
    entry = add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Marsch"))
    entry.text = "mit Wiederholung"
    add_heading_entry(db_session, setlist, "Pause")

    mark_played(db_session, setlist)
    db_session.expire_all()

    rows = setlist_rows(db_session.get(Setlist, setlist.id))
    assert [(row.kind, row.number, row.text) for row in rows] == [
        (SetlistEntryKind.PIECE, 1, "mit Wiederholung"),
        (SetlistEntryKind.HEADING, None, "Pause"),
    ]


def test_snapshot_survives_changes_to_the_entries(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Changes to the entries after playing do not reach the snapshot."""
    add_heading_entry(db_session, setlist, "Damals")
    mark_played(db_session, setlist)

    setlist.entries[0].text = "Heute"
    db_session.commit()

    assert row_titles(setlist) == ["Damals"]


def test_reopen_shows_live_data_and_next_played_replaces_snapshot(
    db_session: Session, group: Group, setlist: Setlist
) -> None:
    """Reopening shows live data again, playing again takes a new snapshot."""
    score_set = make_score_set(db_session, group, "Erste Fassung")
    add_piece_entry(db_session, setlist, score_set)
    mark_played(db_session, setlist)
    score_set.piece.title = "Zweite Fassung"
    db_session.commit()

    reopen(db_session, setlist)
    assert setlist.status == SetlistStatus.PLANNED
    assert row_titles(setlist) == ["Zweite Fassung"]

    mark_played(db_session, setlist)
    score_set.piece.title = "Dritte Fassung"
    db_session.commit()
    assert row_titles(setlist) == ["Zweite Fassung"]


def test_played_setlist_is_read_only(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """Every change to a played setlist answers 409."""
    score_set = make_score_set(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    mark_played(db_session, setlist)
    log_in(client, editor, settings)
    base = f"/g/beispiel/setlists/{setlist.id}"

    responses = [
        client.get(f"{base}/edit"),
        client.post(f"{base}/edit", data={"name": "Neu", "kind": "event"}),
        save(client, setlist, [("piece", str(score_set.id))]),
        client.post(f"{base}/played"),
    ]

    assert [response.status_code for response in responses] == [409] * 4
    assert "wieder" in responses[0].text.lower()


def test_played_view_has_no_edit_controls(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """A played setlist offers only reopening and says it shows the old state."""
    add_piece_entry(db_session, setlist, make_score_set(db_session, group))
    mark_played(db_session, setlist)
    log_in(client, editor, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert "/edit" not in page
    assert "Wieder öffnen" in page
    assert "damaligen Stand" in page


def test_member_sees_setlist_without_edit_controls(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    setlist: Setlist,
) -> None:
    """Members see the setlist but no controls to change it."""
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Marsch"))
    log_in(client, member, settings)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}").text

    assert "Marsch" in page
    assert "/edit" not in page
    assert "Weitere Aktionen" not in page


def test_score_set_on_a_setlist_cannot_be_deleted(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """A score set in use answers 409 and names the setlist."""
    score_set = make_score_set(db_session, group)
    add_piece_entry(db_session, setlist, score_set)
    log_in(client, editor, settings)

    response = client.post(f"/g/beispiel/scores/{score_set.id}/delete")

    assert response.status_code == 409
    assert "Frühjahrskonzert" in response.text
    assert db_session.get(ScoreSet, score_set.id) is not None
    assert db_session.get(Piece, score_set.piece_id) is not None


def test_deleting_setlist_frees_its_score_sets(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    setlist: Setlist,
) -> None:
    """After deleting the setlist its score sets can be deleted."""
    score_set = make_score_set(db_session, group)
    score_set_id = score_set.id
    add_piece_entry(db_session, setlist, score_set)
    log_in(client, editor, settings)

    client.post(f"/g/beispiel/setlists/{setlist.id}/delete")
    db_session.expire_all()
    response = client.post(f"/g/beispiel/scores/{score_set_id}/delete", follow_redirects=False)

    assert response.status_code == 303
    assert db_session.scalar(select(func.count()).select_from(SetlistEntry)) == 0
    assert db_session.get(ScoreSet, score_set_id) is None
