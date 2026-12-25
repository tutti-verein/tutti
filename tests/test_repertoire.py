# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for repertoire folders (#408): pages, alphabetical order, one score set, kind, play."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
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
from tests.test_accounts import exported_archive, second_account
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import (
    Group,
    Piece,
    Role,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    User,
)
from tutti.modules.noten.setlists.ordering import title_sort_key
from tutti.modules.noten.setlists.service import setlist_rows
from tutti.modules.noten.transfer import _import_setlists

DUPLICATE_ERROR = "Jeder Notensatz steht nur einmal in einer Mappe."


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


def make_folder(
    db: Session,
    group: Group,
    name: str = "Marschmappe",
    sort_mode: SetlistSortMode = SetlistSortMode.ALPHABETICAL,
) -> Setlist:
    """Creates a repertoire folder.

    :param db: Database session, committed at the end.
    :param group: Group owning the folder.
    :param name: Name of the folder.
    :param sort_mode: Order of the pieces.
    :return: The new folder.
    """
    folder = Setlist(group_id=group.id, name=name, kind=SetlistKind.REPERTOIRE, sort_mode=sort_mode)
    db.add(folder)
    db.commit()
    return folder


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
        "sort_mode": setlist.sort_mode.value,
        "entries": "1",
        "entry_kind": [kind for kind, _ in entries],
        "entry_value": [value for _, value in entries],
        **fields,
    }
    return client.post(f"/g/beispiel/setlists/{setlist.id}/edit", data=data, follow_redirects=False)


def pieces(score_sets: list[ScoreSet]) -> list[tuple[str, str]]:
    """Turns score sets into piece lines for the edit form.

    :param score_sets: Score sets in the order to send.
    :return: Pairs of ``piece`` and the score set id.
    """
    return [("piece", str(score_set.id)) for score_set in score_sets]


def stored_titles(db: Session, setlist: Setlist) -> list[str | None]:
    """Reads the stored order of a setlist from the database.

    :param db: Database session of the test.
    :param setlist: Setlist to read.
    :return: Title or heading text per entry in stored position order.
    """
    db.expire_all()
    return [row.title or row.text for row in setlist_rows(db.get(Setlist, setlist.id))]


def test_title_sort_key_ignores_case_accents_and_spaces() -> None:
    """Umlauts fold to their base letter, ß to ss, and surrounding spaces do not count."""
    assert title_sort_key("Ärger") == title_sort_key("arger") == "arger"
    assert title_sort_key("Straße") == "strasse"
    assert title_sort_key("  Zebra") == "zebra"
    assert title_sort_key("über") < title_sort_key("Zebra")


def test_editor_creates_repertoire_folder(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A folder drops date and location, keeps the sort mode and opens its edit page."""
    log_in(client, editor, settings)

    response = client.post(
        "/g/beispiel/setlists",
        data={
            "name": "Marschmappe",
            "kind": "repertoire",
            "sort_mode": "alphabetical",
            "event_date": "2027-06-12",
            "location": "Beispielstadt",
        },
        follow_redirects=False,
    )

    created = db_session.scalar(select(Setlist))
    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/setlists/{created.id}/edit"
    assert created.kind == SetlistKind.REPERTOIRE
    assert created.sort_mode == SetlistSortMode.ALPHABETICAL
    assert created.event_date is None
    assert created.location is None


def test_repertoire_list_shows_folders_but_setlist_list_does_not(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Folders appear only on ``/repertoire``, concert setlists only on ``/setlists``."""
    make_folder(db_session, group, "Marschmappe")
    make_setlist(db_session, group, "Sommerkonzert")
    log_in(client, editor, settings)

    folders = client.get("/g/beispiel/repertoire")
    setlists = client.get("/g/beispiel/setlists")

    assert folders.status_code == 200
    assert "Marschmappe" in folders.text
    assert "Sommerkonzert" not in folders.text
    assert "Marschmappe" not in setlists.text
    assert "Sommerkonzert" in setlists.text


def test_new_repertoire_form_needs_write_access(
    client: TestClient, settings: Settings, group: Group, editor: User, member: User
) -> None:
    """The editor gets the form, a plain member only reads the list."""
    log_in(client, member, settings)
    assert client.get("/g/beispiel/repertoire").status_code == 200
    assert client.get("/g/beispiel/repertoire/new").status_code == 403

    log_in(client, editor, settings)
    assert client.get("/g/beispiel/repertoire/new").status_code == 200


def test_alphabetical_folder_sorts_pieces_per_category(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Pieces are sorted by title inside each block, the headings keep their place."""
    folder = make_folder(db_session, group)
    zebra, aerger, arger, beta, marsch, polka = (
        make_score_set(db_session, group, title)
        for title in ("zebra", "Ärger", "Arger", "beta", "Marsch", "Polka")
    )
    log_in(client, editor, settings)

    response = save(
        client,
        folder,
        [
            ("heading", "Märsche"),
            *pieces([zebra, aerger, marsch, arger, beta]),
            ("heading", "Polkas"),
            *pieces([polka]),
        ],
    )

    titles = stored_titles(db_session, folder)
    assert response.status_code == 303
    assert titles[0] == "Märsche"
    # "Ärger" and "Arger" fold to the same key, so their mutual order is not defined
    assert sorted(titles[1:3]) == ["Arger", "Ärger"]
    assert titles[3:] == ["beta", "Marsch", "zebra", "Polkas", "Polka"]


def test_manual_folder_keeps_the_sent_order(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A manual folder stores the pieces in the order the form sent them."""
    folder = make_folder(db_session, group, sort_mode=SetlistSortMode.MANUAL)
    zebra, beta, marsch = (
        make_score_set(db_session, group, t) for t in ("zebra", "beta", "Marsch")
    )
    log_in(client, editor, settings)

    response = save(client, folder, pieces([zebra, beta, marsch]))

    assert response.status_code == 303
    assert stored_titles(db_session, folder) == ["zebra", "beta", "Marsch"]


def test_same_score_set_twice_in_a_folder_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A folder lists a score set once: the save answers 400 and changes nothing."""
    folder = make_folder(db_session, group)
    marsch = make_score_set(db_session, group, "Marsch")
    polka = make_score_set(db_session, group, "Polka")
    add_piece_entry(db_session, folder, polka)
    log_in(client, editor, settings)

    response = save(client, folder, pieces([marsch, marsch]), name="Geändert")

    assert response.status_code == 400
    assert DUPLICATE_ERROR in response.text
    db_session.expire_all()
    assert db_session.get(Setlist, folder.id).name == "Marschmappe"
    assert stored_titles(db_session, folder) == ["Polka"]


def test_concert_setlist_may_list_a_score_set_twice(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A concert setlist keeps allowing the same score set more than once."""
    setlist = make_setlist(db_session, group)
    marsch = make_score_set(db_session, group, "Marsch")
    log_in(client, editor, settings)

    response = save(client, setlist, pieces([marsch, marsch]))

    assert response.status_code == 303
    assert stored_titles(db_session, setlist) == ["Marsch", "Marsch"]


def test_save_keeps_added_at_of_existing_pieces(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A piece that was already in the folder keeps its date, a new one gets about now."""
    folder = make_folder(db_session, group)
    old = make_score_set(db_session, group, "Alt")
    new = make_score_set(db_session, group, "Neu")
    entry = add_piece_entry(db_session, folder, old)
    long_ago = datetime(2020, 1, 2, 3, 4, 5, tzinfo=UTC)
    entry.added_at = long_ago
    db_session.commit()
    log_in(client, editor, settings)

    response = save(client, folder, pieces([old, new]))

    db_session.expire_all()
    added = {
        row.score_set_id: row.added_at
        for row in db_session.scalars(
            select(SetlistEntry).where(SetlistEntry.setlist_id == folder.id)
        )
    }
    assert response.status_code == 303
    assert added[old.id] == long_ago
    assert abs(datetime.now(UTC) - added[new.id]) < timedelta(minutes=5)


def test_renaming_a_piece_resorts_an_alphabetical_folder(db_session: Session, group: Group) -> None:
    """A new title moves the piece in an alphabetical folder, not in manual or concert lists."""
    alphabetical = make_folder(db_session, group, "Alphabetisch")
    manual = make_folder(db_session, group, "Manuell", SetlistSortMode.MANUAL)
    concert = make_setlist(db_session, group, "Konzert")
    alpha, beta, gamma = (make_score_set(db_session, group, t) for t in ("Alpha", "Beta", "Gamma"))
    for setlist in (alphabetical, manual, concert):
        for score_set in (alpha, beta, gamma):
            add_piece_entry(db_session, setlist, score_set)
    assert stored_titles(db_session, alphabetical) == ["Alpha", "Beta", "Gamma"]

    alpha.piece.title = "Zither"
    db_session.commit()

    assert stored_titles(db_session, alphabetical) == ["Beta", "Gamma", "Zither"]
    assert stored_titles(db_session, manual) == ["Zither", "Beta", "Gamma"]
    assert stored_titles(db_session, concert) == ["Zither", "Beta", "Gamma"]


def test_headings_keep_their_place_when_a_piece_is_renamed(
    db_session: Session, group: Group
) -> None:
    """A rename sorts only inside the block between two headings."""
    folder = make_folder(db_session, group)
    add_heading_entry(db_session, folder, "A")
    alpha = make_score_set(db_session, group, "Alpha")
    add_piece_entry(db_session, folder, alpha)
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Beta"))
    add_heading_entry(db_session, folder, "B")
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Delta"))

    alpha.piece.title = "Zither"
    db_session.commit()

    assert stored_titles(db_session, folder) == ["A", "Beta", "Zither", "B", "Delta"]


def test_folder_cannot_be_marked_as_played(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Marking a folder as played answers 409 and leaves it planned."""
    folder = make_folder(db_session, group)
    log_in(client, editor, settings)

    response = client.post(f"/g/beispiel/setlists/{folder.id}/played", follow_redirects=False)

    db_session.expire_all()
    assert response.status_code == 409
    assert db_session.get(Setlist, folder.id).status == SetlistStatus.PLANNED


def test_concert_setlist_can_still_be_marked_as_played(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A concert setlist is played as before."""
    setlist = make_setlist(db_session, group)
    log_in(client, editor, settings)

    response = client.post(f"/g/beispiel/setlists/{setlist.id}/played", follow_redirects=False)

    db_session.expire_all()
    assert response.status_code == 303
    assert db_session.get(Setlist, setlist.id).status == SetlistStatus.PLAYED


def test_folder_cannot_become_a_concert_setlist(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Saving a folder as concert answers 400 and the kind stays repertoire."""
    folder = make_folder(db_session, group)
    log_in(client, editor, settings)

    response = save(client, folder, [], kind="event")

    db_session.expire_all()
    assert response.status_code == 400
    assert "Eine Mappe bleibt eine Mappe" in response.text
    assert db_session.get(Setlist, folder.id).kind == SetlistKind.REPERTOIRE


def test_concert_setlist_cannot_become_a_folder(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Saving a concert setlist as repertoire answers 400 and the kind stays."""
    setlist = make_setlist(db_session, group)
    log_in(client, editor, settings)

    response = save(client, setlist, [], kind="repertoire", sort_mode="alphabetical")

    db_session.expire_all()
    assert response.status_code == 400
    assert "Eine Mappe bleibt eine Mappe" in response.text
    stored = db_session.get(Setlist, setlist.id)
    assert stored.kind == SetlistKind.EVENT
    assert stored.sort_mode == SetlistSortMode.MANUAL


def test_deleting_a_folder_returns_to_the_repertoire_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Deleting a folder removes it and redirects to ``/repertoire``."""
    folder = make_folder(db_session, group)
    folder_id = folder.id
    log_in(client, editor, settings)

    response = client.post(f"/g/beispiel/setlists/{folder_id}/delete", follow_redirects=False)

    db_session.expire_all()
    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/repertoire"
    assert db_session.get(Setlist, folder_id) is None


def test_switching_to_alphabetical_sorts_the_existing_entries(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Saving without the ``entries`` field sorts a manual folder when it becomes alphabetical."""
    folder = make_folder(db_session, group, sort_mode=SetlistSortMode.MANUAL)
    for title in ("Zebra", "Marsch", "Alpha"):
        add_piece_entry(db_session, folder, make_score_set(db_session, group, title))
    assert stored_titles(db_session, folder) == ["Zebra", "Marsch", "Alpha"]
    log_in(client, editor, settings)

    response = client.post(
        f"/g/beispiel/setlists/{folder.id}/edit",
        data={"name": folder.name, "kind": "repertoire", "sort_mode": "alphabetical"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert stored_titles(db_session, folder) == ["Alpha", "Marsch", "Zebra"]


def test_score_set_moved_to_another_piece_resorts_the_folder(
    db_session: Session, group: Group
) -> None:
    """A score set that points to a piece with another title moves in an alphabetical folder."""
    folder = make_folder(db_session, group)
    alpha, beta, gamma = (make_score_set(db_session, group, t) for t in ("Alpha", "Beta", "Gamma"))
    for score_set in (alpha, beta, gamma):
        add_piece_entry(db_session, folder, score_set)

    alpha.piece = Piece(account_id=group.account_id, title="Zither")
    db_session.commit()

    assert stored_titles(db_session, folder) == ["Beta", "Gamma", "Zither"]


def test_account_export_keeps_sort_mode_and_added_at(
    db_session: Session, settings: Settings
) -> None:
    """An alphabetical folder comes back from export and import with sort mode and entry date."""
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Musikverein Beispielstadt")
    group = make_group(db_session, "orchester", "Orchester", account)
    folder = make_folder(db_session, group)
    for title in ("Zebra", "Alpha"):
        add_piece_entry(db_session, folder, make_score_set(db_session, group, title))
    long_ago = datetime(2020, 5, 17, 12, 0, tzinfo=UTC)
    for entry in folder.entries:
        entry.added_at = long_ago
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    new_account, _ = import_archive(db_session, settings, archive, [make_user(db_session, "Neu")])
    db_session.commit()

    new_group = db_session.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    imported = db_session.scalars(select(Setlist).where(Setlist.group_id == new_group.id)).one()
    assert imported.sort_mode == SetlistSortMode.ALPHABETICAL
    assert [e.score_set.piece.title for e in imported.entries] == ["Alpha", "Zebra"]
    assert {e.added_at for e in imported.entries} == {long_ago}


def test_import_of_an_old_export_defaults_to_manual_and_setlist_date(
    db_session: Session, group: Group
) -> None:
    """Without ``sort_mode`` and ``added_at`` the setlist is manual, entries get its creation."""
    score_set = make_score_set(db_session, group, "Alt")

    _import_setlists(
        db_session,
        group,
        [{"name": "Alt", "kind": "event", "entries": [{"kind": "piece", "score_set": "old-1"}]}],
        {"old-1": score_set.id},
    )
    db_session.commit()

    setlist = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).one()
    assert setlist.sort_mode == SetlistSortMode.MANUAL
    assert [e.added_at for e in setlist.entries] == [setlist.created_at]


def test_import_cleans_up_a_folder_with_duplicate_date_and_played_status(
    db_session: Session, group: Group
) -> None:
    """A folder in the archive loses the duplicate, the date and the played status."""
    score_set = make_score_set(db_session, group, "Doppelt")
    line = {"kind": "piece", "score_set": "old-1"}

    _import_setlists(
        db_session,
        group,
        [
            {
                "name": "Mappe",
                "kind": "repertoire",
                "event_date": "2024-06-01",
                "status": "played",
                "entries": [{**line, "position": 0}, {**line, "position": 1}],
            }
        ],
        {"old-1": score_set.id},
    )
    db_session.commit()

    folder = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).one()
    assert [e.score_set_id for e in folder.entries] == [score_set.id]
    assert folder.event_date is None
    assert folder.status == SetlistStatus.PLANNED


@pytest.mark.parametrize("suffix", ["", "/edit"])
def test_folder_pages_mark_repertoire_in_the_menu(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    suffix: str,
) -> None:
    """A folder lives below /setlists, but the menu marks "Repertoire", not "Setlists"."""
    folder = make_folder(db_session, group)
    concert = make_setlist(db_session, group, "Frühjahrskonzert")
    log_in(client, editor, settings)

    folder_page = client.get(f"/g/beispiel/setlists/{folder.id}{suffix}").text
    concert_page = client.get(f"/g/beispiel/setlists/{concert.id}{suffix}").text

    assert 'href="/g/beispiel/repertoire" title="Repertoire" aria-current="page"' in folder_page
    assert 'href="/g/beispiel/setlists" title="Setlists" aria-current="page"' not in folder_page
    assert 'href="/g/beispiel/setlists" title="Setlists" aria-current="page"' in concert_page
