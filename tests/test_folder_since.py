# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F811 - the folder fixtures are imported and then named as test arguments
"""Tests for the partial folder "only pieces added since a day" (#408, part 5).

Meine Mappe takes the query ``since`` (YYYY-MM-DD) and then holds only the pieces whose
``SetlistEntry.added_at`` lies on or after that local day, a small update for a folder the member
already has. The tests cover the plan (filter, boundary, numbers), the names and cache keys, the
forScore plan (headings), the web routes, the worker path and the API. Entries get an explicit
``added_at``. PDFs are synthetic, clubs and titles are invented (Beispielstadt).
"""

import io
import time as time_module
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session, sessionmaker

from tests.api_helpers import FakeIdp
from tests.factories import make_score_set
from tests.helpers import log_in
from tests.test_folder_exports import (  # noqa: F401 - fixtures and helpers shared with the exports
    API,
    BASE,
    all_jobs,
    background,
    disposition_name,
    factory,
    headers_for,
    idp,
    request_download,
)
from tests.test_folder_toc import TOC_TITLE, own_parts
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    add_part,
    group,
    trumpeter,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.forscore import read_setlist_export
from tutti.models import (
    Group,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    User,
)
from tutti.modules.noten.folder import jobs
from tutti.modules.noten.folder.forscore import (
    MAX_FILE_NAME,
    forscore_cache_key,
    forscore_filename,
    plan_forscore,
)
from tutti.modules.noten.folder.jobs import plan_download
from tutti.modules.noten.folder.service import (
    folder_cache_key,
    folder_filename,
    folder_metadata,
    plan_folder,
)
from tutti.modules.noten.setlists.types import setlist_types

SINCE = date(2026, 11, 1)
SINCE_QUERY = f"since={SINCE.isoformat()}"


def local_moment(day: date, at: time) -> datetime:
    """Builds a timezone-aware timestamp of a local day, as ``to_local`` reads it back.

    :param day: The local day.
    :param at: Local time of day.
    :return: The timestamp.
    """
    return datetime.combine(day, at).astimezone()


def build_folder(
    db: Session, settings: Settings, group: Group, kind: SetlistKind, name: str
) -> Setlist:
    """Builds a folder with an old and a new section; every piece has a trumpet 2 part.

    Entries: heading "Alter Teil", 1 Marsch (a minute before ``SINCE``), heading "Neuer Teil",
    2 Walzer (half a minute after midnight of ``SINCE``, the boundary), 3 Polka (later).

    :param db: Database session, committed at the end.
    :param settings: Settings holding the data directory.
    :param group: Group of the folder.
    :param kind: Concert setlist or repertoire folder.
    :param name: Name of the folder.
    :return: The folder with entries loaded.
    """
    folder = Setlist(
        group_id=group.id,
        name=name,
        kind=kind,
        type=None if kind == SetlistKind.REPERTOIRE else setlist_types(db, group)[0],
    )
    db.add(folder)
    db.commit()
    day_before = SINCE - timedelta(days=1)
    plan: list[tuple[str, str | None, datetime, int]] = [
        ("heading", "Alter Teil", local_moment(day_before, time(12)), 0),
        ("piece", "Marsch", local_moment(day_before, time(23, 59)), 2),
        ("heading", "Neuer Teil", local_moment(SINCE, time(0, 0, 5)), 0),
        ("piece", "Walzer", local_moment(SINCE, time(0, 0, 30)), 3),
        ("piece", "Polka", local_moment(SINCE + timedelta(days=19), time(12)), 1),
    ]
    for position, (what, title, added_at, pages) in enumerate(plan):
        entry = SetlistEntry(
            group_id=group.id,
            setlist_id=folder.id,
            position=position,
            added_at=added_at,
        )
        if what == "heading":
            entry.kind = SetlistEntryKind.HEADING
            entry.text = title
        else:
            score_set = make_score_set(db, group, title or "")
            add_part(db, settings, score_set, "Trompete in B", 2, pages)
            entry.kind = SetlistEntryKind.PIECE
            entry.score_set_id = score_set.id
        db.add(entry)
    db.commit()
    db.refresh(folder)
    return folder


@pytest.fixture
def neu(db_session: Session, settings: Settings, group: Group) -> Setlist:
    """Builds a concert setlist with old and new pieces.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :param group: Group of the test.
    :return: The setlist "Herbstkonzert".
    """
    return build_folder(db_session, settings, group, SetlistKind.EVENT, "Herbstkonzert")


@pytest.fixture
def neu_mappe(db_session: Session, settings: Settings, group: Group) -> Setlist:
    """Builds a repertoire folder with old and new pieces, so it has a table of contents.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :param group: Group of the test.
    :return: The folder "Standardmappe Beispielstadt".
    """
    return build_folder(
        db_session, settings, group, SetlistKind.REPERTOIRE, "Standardmappe Beispielstadt"
    )


def titles_of(response) -> list[str]:  # noqa: ANN001 - httpx response
    """Reads the item titles of a ``.4ss`` response.

    :param response: Response with a forScore setlist.
    :return: Item titles in order.
    """
    return [i.title for i in read_setlist_export(response.content, "x").setlist.items]


# --- plan --------------------------------------------------------------------------------------


def test_plan_with_since_keeps_pieces_added_on_or_after_the_day(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """Pieces of the day itself (even just after midnight) and later stay, earlier ones go."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter), since=SINCE)

    assert [i.score_set.piece.title for i in plan.items] == ["Walzer", "Polka"]
    assert plan.since == SINCE


def test_plan_keeps_the_numbers_of_the_whole_setlist(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The numbers of a partial folder are those of the setlist, not counted from 1."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter), since=SINCE)

    assert [i.number for i in plan.items] == [2, 3]


def test_plan_does_not_count_the_piece_of_the_day_before_the_boundary(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """A piece added at 23:59 the day before is old; moving the day by one brings it in."""
    own = own_parts(db_session, trumpeter)

    later = plan_folder(neu, own, since=SINCE + timedelta(days=1))
    earlier = plan_folder(neu, own, since=SINCE - timedelta(days=1))

    assert [i.number for i in later.items] == [3]
    assert [i.number for i in earlier.items] == [1, 2, 3]


def test_plan_without_since_has_every_piece(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """Without ``since`` the folder is complete, as before."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter))

    assert [i.number for i in plan.items] == [1, 2, 3]
    assert plan.since is None


# --- names, cache keys, metadata ---------------------------------------------------------------


def test_folder_filename_gets_the_since_suffix(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """A partial folder is named ``Mappe_<name>_neu-seit-<YYYY-MM-DD>``, the whole one is not."""
    own = own_parts(db_session, trumpeter)

    whole = folder_filename(plan_folder(neu, own), "pdf")
    partial = folder_filename(plan_folder(neu, own, since=SINCE), "zip")

    assert whole == "Mappe_Herbstkonzert.pdf"
    assert partial == "Mappe_Herbstkonzert_neu-seit-2026-11-01.zip"


def test_forscore_filename_gets_the_since_label(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The forScore name gets " – neu seit TT.MM.JJJJ" so it does not replace the whole setlist."""
    assert forscore_filename(neu, None) == "Herbstkonzert.4ss"
    assert forscore_filename(neu, None, SINCE) == "Herbstkonzert – neu seit 01.11.2026.4ss"


def test_folder_cache_key_differs_with_and_between_days(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The cache key of the merged PDF, the ZIP and the forScore file follows ``since``."""
    own = own_parts(db_session, trumpeter)
    whole = plan_folder(neu, own)
    partial = plan_folder(neu, own, since=SINCE)
    other_day = plan_folder(neu, own, since=SINCE + timedelta(days=1))

    for fmt in ("pdf", "zip"):
        keys = {folder_cache_key(p, fmt) for p in (whole, partial, other_day)}
        assert len(keys) == 3
    forscore_keys = {
        forscore_cache_key(plan_forscore(p, "Beispielstadt")) for p in (whole, partial, other_day)
    }
    assert len(forscore_keys) == 3


def test_same_since_gives_the_same_cache_key(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The key is stable for the same content, otherwise nothing would ever be reused."""
    own = own_parts(db_session, trumpeter)

    assert folder_cache_key(plan_folder(neu, own, since=SINCE), "pdf") == folder_cache_key(
        plan_folder(neu, own, since=SINCE), "pdf"
    )


def test_merged_pdf_metadata_names_the_partial_folder(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The title carries "neu seit <Datum>", the keyword stays the name of the setlist."""
    own = own_parts(db_session, trumpeter)

    whole = folder_metadata(plan_folder(neu, own))
    partial = folder_metadata(plan_folder(neu, own, since=SINCE))

    assert whole.title == "Herbstkonzert"
    assert partial.title == "Herbstkonzert – neu seit 01.11.2026"
    assert partial.keywords == ("Herbstkonzert",)


# --- forScore plan -----------------------------------------------------------------------------


def test_forscore_plan_with_since_has_only_new_pieces(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """Old pieces are not in the items nor in the files of a partial forScore export."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter), since=SINCE)

    export = plan_forscore(plan, "Beispielstadt")

    titles = [i.title for i in export.items]
    assert "Walzer – Trompete in B 2" in titles and "Polka – Trompete in B 2" in titles
    assert not any("Marsch" in t for t in titles)


def test_forscore_plan_drops_a_heading_whose_pieces_are_all_old(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """ "Alter Teil" has only the old march below it and goes; "Neuer Teil" keeps its pieces."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter), since=SINCE)

    titles = [i.title for i in plan_forscore(plan, "Beispielstadt").items]

    assert titles == ["Neuer Teil", "Walzer – Trompete in B 2", "Polka – Trompete in B 2"]


def test_forscore_plan_without_since_keeps_all_headings(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """Without ``since`` every heading stays, also the one above old pieces."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter))

    titles = [i.title for i in plan_forscore(plan, "Beispielstadt").items]

    assert titles == [
        "Alter Teil",
        "Marsch – Trompete in B 2",
        "Neuer Teil",
        "Walzer – Trompete in B 2",
        "Polka – Trompete in B 2",
    ]


def test_forscore_plan_with_since_after_all_pieces_has_no_heading_left(
    db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """A day after every piece leaves no heading without a piece behind."""
    plan = plan_folder(neu, own_parts(db_session, trumpeter), since=date(2027, 1, 1))

    assert plan_forscore(plan, "Beispielstadt").items == ()


def test_forscore_plan_of_a_repertoire_folder_starts_with_the_table_of_contents(
    db_session: Session,
    settings: Settings,
    group: Group,
    trumpeter: User,
    neu_mappe: Setlist,
) -> None:
    """A partial export of a Mappe still has the table of the whole folder as first item."""
    plan = plan_download(
        file_store(settings), group, neu_mappe, own_parts(db_session, trumpeter), SINCE
    )

    titles = [i.title for i in plan_forscore(plan, group.name).items]

    assert titles[0].startswith(TOC_TITLE)
    assert titles[1:] == ["Neuer Teil", "Walzer – Trompete in B 2", "Polka – Trompete in B 2"]


# --- web ---------------------------------------------------------------------------------------


def test_page_with_since_shows_only_the_new_pieces(
    client: TestClient, settings: Settings, trumpeter: User, neu: Setlist
) -> None:
    """The folder page lists the new pieces with their numbers of the whole setlist."""
    log_in(client, trumpeter, settings)

    page = client.get(f"{BASE}/{neu.id}?{SINCE_QUERY}").text
    whole = client.get(f"{BASE}/{neu.id}").text

    assert "2. Walzer" in page and "3. Polka" in page and "Marsch" not in page
    assert "1. Marsch" in whole


def test_download_pdf_with_since_has_only_the_new_parts_and_the_name(
    client: TestClient, settings: Settings, trumpeter: User, neu: Setlist
) -> None:
    """The merged PDF holds the parts of the new pieces and is named after the day."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{neu.id}/download?format=pdf&{SINCE_QUERY}")

    assert response.status_code == 200
    assert "Mappe_Herbstkonzert_neu-seit-2026-11-01.pdf" in disposition_name(response)
    reader = PdfReader(io.BytesIO(response.content))
    assert len(reader.pages) == 3 + 1  # trumpet 2 of the waltz and of the polka
    assert [o.title for o in reader.outline] == ["2. Walzer", "3. Polka"]
    assert "neu seit 01.11.2026" in (reader.metadata.title or "")


def test_forscore_download_with_since_has_only_new_pieces_and_the_name(
    client: TestClient, settings: Settings, trumpeter: User, neu: Setlist
) -> None:
    """The .4ss is named "neu seit" and holds only the new pieces with their files."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{neu.id}/forscore.4ss?pdfs=true&{SINCE_QUERY}")

    assert response.status_code == 200
    assert "neu seit 01.11.2026" in disposition_name(response)
    assert titles_of(response) == [
        "Neuer Teil",
        "Walzer – Trompete in B 2",
        "Polka – Trompete in B 2",
    ]
    read = read_setlist_export(response.content, "x")
    assert [f.metadata.title for f in read.files] == [
        "Walzer – Trompete in B 2",
        "Polka – Trompete in B 2",
    ]


@pytest.mark.parametrize(
    "path",
    ["", "/download", "/forscore.4ss"],
    ids=["page", "download", "forscore"],
)
def test_invalid_since_is_422(
    client: TestClient, settings: Settings, trumpeter: User, neu: Setlist, path: str
) -> None:
    """A value that is no date is refused instead of being taken for "all"."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{neu.id}{path}?since=gestern")

    assert response.status_code == 422


# --- worker ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("background")
def test_background_download_with_since_queues_a_job_with_the_day(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """The job remembers ``since``, so the worker builds the same partial folder."""
    log_in(client, trumpeter, settings)

    request_download(client, neu, f"?{SINCE_QUERY}")

    (job,) = all_jobs(db_session)
    assert job.since == SINCE


@pytest.mark.usefixtures("background")
def test_same_since_request_reuses_the_job_and_one_without_creates_another(
    client: TestClient, settings: Settings, db_session: Session, trumpeter: User, neu: Setlist
) -> None:
    """Same content and day share one job; the whole folder is another job with no day."""
    log_in(client, trumpeter, settings)

    first = request_download(client, neu, f"?{SINCE_QUERY}")
    second = request_download(client, neu, f"?{SINCE_QUERY}")
    whole = request_download(client, neu)

    assert first == second and whole != first
    assert sorted(str(j.since) for j in all_jobs(db_session)) == ["2026-11-01", "None"]


@pytest.mark.usefixtures("background")
def test_worker_builds_only_the_new_pieces_and_the_file_has_the_since_name(
    client: TestClient,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    neu: Setlist,
) -> None:
    """``run_one`` merges the new parts only; the finished file is named "neu seit"."""
    log_in(client, trumpeter, settings)
    page_url = request_download(client, neu, f"?{SINCE_QUERY}")

    assert jobs.run_one(factory, settings) is True
    response = client.get(f"{page_url}/file")

    assert response.status_code == 200
    assert "Mappe_Herbstkonzert_neu-seit-2026-11-01.pdf" in disposition_name(response)
    reader = PdfReader(io.BytesIO(response.content))
    assert [o.title for o in reader.outline] == ["2. Walzer", "3. Polka"]
    assert len(reader.pages) == 4


@pytest.mark.usefixtures("background")
def test_worker_forscore_job_with_since_has_the_since_name(
    client: TestClient,
    settings: Settings,
    factory: sessionmaker[Session],
    trumpeter: User,
    neu: Setlist,
) -> None:
    """A forScore job keeps the day too: only new files, name with "neu seit"."""
    log_in(client, trumpeter, settings)
    response = client.get(
        f"{BASE}/{neu.id}/forscore.4ss?pdfs=true&{SINCE_QUERY}", follow_redirects=False
    )
    assert response.status_code == 303

    jobs.run_one(factory, settings)
    file = client.get(f"{response.headers['location']}/file")

    assert "neu seit 01.11.2026" in disposition_name(file)
    assert [f.metadata.title for f in read_setlist_export(file.content, "x").files] == [
        "Walzer – Trompete in B 2",
        "Polka – Trompete in B 2",
    ]


# --- API ---------------------------------------------------------------------------------------


def test_api_folder_echoes_since_and_lists_only_new_pieces(
    client: TestClient, idp: FakeIdp, trumpeter: User, neu: Setlist
) -> None:
    """The API echoes the day and keeps the numbers of the whole setlist."""
    headers = headers_for(idp, trumpeter)

    partial = client.get(f"{API}/{neu.id}?{SINCE_QUERY}", headers=headers).json()
    whole = client.get(f"{API}/{neu.id}", headers=headers).json()

    assert partial["since"] == "2026-11-01"
    assert [(p["number"], p["title"]) for p in partial["pieces"]] == [(2, "Walzer"), (3, "Polka")]
    assert whole["since"] is None and len(whole["pieces"]) == 3


def test_api_download_and_forscore_with_since(
    client: TestClient, idp: FakeIdp, trumpeter: User, neu: Setlist
) -> None:
    """Download and forScore of the API take ``since`` like the web routes."""
    headers = headers_for(idp, trumpeter)

    pdf = client.get(f"{API}/{neu.id}/download?{SINCE_QUERY}", headers=headers)
    forscore = client.get(f"{API}/{neu.id}/forscore?pdfs=true&{SINCE_QUERY}", headers=headers)

    assert pdf.status_code == 200
    assert [o.title for o in PdfReader(io.BytesIO(pdf.content)).outline] == [
        "2. Walzer",
        "3. Polka",
    ]
    assert forscore.status_code == 200
    assert "neu seit 01.11.2026" in disposition_name(forscore)
    assert titles_of(forscore) == [
        "Neuer Teil",
        "Walzer – Trompete in B 2",
        "Polka – Trompete in B 2",
    ]


def test_api_invalid_since_is_422(
    client: TestClient, idp: FakeIdp, trumpeter: User, neu: Setlist
) -> None:
    """An invalid day is refused by the API too."""
    response = client.get(f"{API}/{neu.id}?since=2026-13-45", headers=headers_for(idp, trumpeter))

    assert response.status_code == 422


# --- review follow-ups -------------------------------------------------------------------------


@pytest.fixture
def berlin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Switches the process to Europe/Berlin, so local day and UTC day differ around midnight.

    :param monkeypatch: Restores ``TZ`` after the test.
    :return: Iterator around the test.
    """
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time_module.tzset()
    yield
    monkeypatch.undo()
    time_module.tzset()


@pytest.mark.usefixtures("berlin")
def test_plan_takes_the_local_day_not_the_utc_day(
    db_session: Session, settings: Settings, group: Group, trumpeter: User
) -> None:
    """23:30 UTC on 31.10. is 00:30 on 01.11. in Berlin, so the piece counts as new since 01.11."""
    folder = Setlist(
        group_id=group.id,
        name="Herbstkonzert",
        kind=SetlistKind.EVENT,
        type=setlist_types(db_session, group)[0],
    )
    db_session.add(folder)
    db_session.commit()
    score_set = make_score_set(db_session, group, "Walzer")
    add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
    db_session.add(
        SetlistEntry(
            group_id=group.id,
            setlist_id=folder.id,
            position=0,
            kind=SetlistEntryKind.PIECE,
            score_set_id=score_set.id,
            added_at=datetime(2026, 10, 31, 23, 30, tzinfo=UTC),
        )
    )
    db_session.commit()
    db_session.refresh(folder)
    own = own_parts(db_session, trumpeter)

    assert [i.number for i in plan_folder(folder, own, since=SINCE).items] == [1]
    assert plan_folder(folder, own, since=SINCE + timedelta(days=1)).items == ()


def test_page_with_empty_since_shows_the_whole_folder(
    client: TestClient, settings: Settings, trumpeter: User, neu_mappe: Setlist
) -> None:
    """A cleared date field sends ``since=``; that means the whole folder, not an error page."""
    log_in(client, trumpeter, settings)

    response = client.get(f"{BASE}/{neu_mappe.id}?since=")

    assert response.status_code == 200
    assert "1. Marsch" in response.text and "3. Polka" in response.text


@pytest.mark.parametrize("path", ["/download", "/forscore.4ss?pdfs=false"])
def test_downloads_with_empty_since_take_the_whole_folder(
    client: TestClient, settings: Settings, trumpeter: User, neu: Setlist, path: str
) -> None:
    """Downloads read an empty ``since`` like the page: the whole folder."""
    log_in(client, trumpeter, settings)
    joiner = "&" if "?" in path else "?"

    response = client.get(f"{BASE}/{neu.id}{path}{joiner}since=")

    assert response.status_code == 200
    assert "neu" not in disposition_name(response)


def test_forscore_filename_keeps_the_since_label_for_a_long_name(neu: Setlist) -> None:
    """A long setlist name is shortened before the label, so the partial name stays distinct."""
    neu.name = "Sehr lange Mappe " * 20

    whole = forscore_filename(neu, None)
    partial = forscore_filename(neu, None, SINCE)

    assert partial.endswith(" – neu seit 01.11.2026.4ss")
    assert partial != whole
    assert len(partial.removesuffix(".4ss")) <= MAX_FILE_NAME
