# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the printed parts musicians still need (#1467).

The work list of the Notenwart, the own requests of a member, the dialogs on the page of a score
set and in "Meine Mappe", the PDF to print, and who may do what.
"""

import io
import re
import uuid
from html import escape
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session

from tests.factories import add_piece_entry, make_group, make_setlist, make_user
from tests.helpers import count_queries, log_in
from tests.part_request_helpers import Band, ask, make_band, stored
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.models import PartRequest, PartRequestStatus, Setlist
from tutti.modules.noten.part_requests import download, service

BASE = "/g/beispiel/part-requests"
MINE = f"{BASE}/mine"


@pytest.fixture
def band(db_session: Session, settings: Settings) -> Band:
    """Creates the group of the tests.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :return: The group with its people.
    """
    return make_band(db_session, settings)


@pytest.fixture
def nora(client: TestClient, band: Band, settings: Settings) -> TestClient:
    """Logs the Notenwart in.

    :param client: Client of the app.
    :param band: The group of the tests.
    :param settings: Settings of the app.
    :return: The client.
    """
    log_in(client, band.nora.user, settings)
    return client


@pytest.fixture
def theo(client: TestClient, band: Band, settings: Settings) -> TestClient:
    """Logs the trumpeter in.

    :param client: Client of the app.
    :param band: The group of the tests.
    :param settings: Settings of the app.
    :return: The client.
    """
    log_in(client, band.theo.user, settings)
    return client


@pytest.fixture
def setlist(db_session: Session, band: Band) -> Setlist:
    """Creates a setlist with the march, the polka and the march as encore.

    :param db_session: Database session of the test.
    :param band: The group of the tests.
    :return: The setlist.
    """
    setlist = make_setlist(db_session, band.group, "Frühjahrskonzert")
    for score_set in (band.march, band.polka, band.march):
        add_piece_entry(db_session, setlist, score_set)
    db_session.expire_all()
    return setlist


def test_the_notenwart_works_through_the_list(
    nora: TestClient, db_session: Session, band: Band
) -> None:
    """Note a part, print it, lay it ready, hand it over."""
    assert "Niemand wartet auf Noten." in nora.get(BASE).text
    data = {"person_name": "Theo Trompeter", "title": "Marsch (A-1)", "reason": "lost"}
    page = nora.post(BASE, data={**data, "note": "Bitte bald"})
    assert page.url.path == BASE and "1 Stimme eingetragen." in page.text
    assert "Trompete in B 2 · " in page.text and "Bitte bald" in page.text
    assert stored(db_session) == [("Theo Trompeter", "Marsch", "open")]

    (link,) = set(re.findall(r'href="([^"]*print\.pdf[^"]*)"', page.text))
    printed = nora.get(link)
    assert printed.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(printed.content))
    assert len(reader.pages) == 2
    assert [each.title for each in reader.outline] == ["Theo Trompeter – Marsch, Trompete in B 2"]

    (row,) = db_session.query(PartRequest)
    one = {"id": str(row.id)}
    page = nora.post(f"{BASE}/status", data={**one, "status": "ready", "answer": "Im Schrank"})
    assert "1 Anfrage geändert." in page.text and "Im Schrank" in page.text
    page = nora.post(f"{BASE}/status", data={**one, "status": "handed_over"})
    assert "Niemand wartet auf Noten." in page.text
    assert "Marsch" in nora.get(f"{BASE}?which=handed_over").text


def test_actions_keep_the_view(nora: TestClient, db_session: Session, band: Band) -> None:
    """The filters of the list are in the address of its forms and come back after an action."""
    first, second = ask(db_session, band, band.march, "Freier Titel")
    page = nora.get(f"{BASE}?which=all&sort=piece&q=theo").text
    view = "which=all&amp;sort=piece&amp;q=theo"
    assert f"{BASE}/status?{view}" in page and f"{BASE}/{first.id}/delete?{view}" in page
    done = nora.post(f"{BASE}/{first.id}/delete?which=all&sort=piece&q=theo")
    assert done.url.query == b"which=all&sort=piece&q=theo" and "Anfrage gelöscht." in done.text
    assert "Keine Anfrage gefunden." in nora.get(f"{BASE}?q=gibtesnicht").text
    assert "keine PDF im Archiv" in nora.get(BASE).text
    assert [title for _n, title, _s in stored(db_session)] == [second.title]


def test_several_at_once(nora: TestClient, db_session: Session, band: Band) -> None:
    """The bar changes and prints the selection; the form token stays out of the address."""
    rows = [*ask(db_session, band, band.march), *ask(db_session, band, band.march, of="Anna")]
    rows += ask(db_session, band, "Freier Titel")
    ids = {"id": [str(row.id) for row in rows]}
    # Above the groups: below them the bar would only show at the end of a long list
    listed = nora.get(BASE).text
    assert listed.index('class="nw-selbar"') < listed.index('class="nw-section"')
    sent = nora.post(f"{BASE}/print", data={**ids, "csrf_token": "x"}, follow_redirects=False)
    target = sent.headers["location"]
    assert target.startswith(f"{BASE}/print.pdf?id=") and "csrf" not in target
    assert nora.get(target).status_code == 200

    page = nora.post(f"{BASE}/status", data={**ids, "status": "ready"})
    assert "3 Anfragen geändert." in page.text
    assert {status for _name, _title, status in stored(db_session)} == {"ready"}
    assert "mindestens eine Anfrage" in nora.post(f"{BASE}/print", data={}).text
    assert "mindestens eine Anfrage" in nora.post(f"{BASE}/status", data={"status": "open"}).text


def test_printing_without_or_with_too_much(
    nora: TestClient, db_session: Session, band: Band, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a PDF there is nothing to print, too much at once is refused."""
    march, free = ask(db_session, band, band.march, "Freier Titel")
    assert nora.get(f"{BASE}/print.pdf?id={free.id}").status_code == 409
    monkeypatch.setattr(download, "SYNC_MAX_BYTES", 1)
    assert nora.get(f"{BASE}/print.pdf?id={march.id}").status_code == 409


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"person_name": " "}, "wer die Noten braucht"),
        ({"title": ""}, "Stück"),
        ({"instrument_id": "x"}, "Das Instrument gibt es nicht."),
        ({"note": "x" * 501}, "Bemerkung"),
    ],
)
def test_a_refused_entry_says_why(
    nora: TestClient, db_session: Session, changes: dict[str, str], message: str
) -> None:
    """The page comes back with the reason and nothing is stored."""
    data = {"person_name": "Theo Trompeter", "title": "Marsch", "reason": "lost", **changes}
    page = nora.post(BASE, data=data)
    assert page.url.path == BASE and message in page.text
    assert stored(db_session) == []


def test_declining_needs_a_word(nora: TestClient, db_session: Session, band: Band) -> None:
    """The musician reads why there is no part."""
    (row,) = ask(db_session, band, band.march)
    data = {"id": str(row.id), "status": "declined"}
    assert "warum es nicht geht" in nora.post(f"{BASE}/status", data=data).text
    assert stored(db_session)[0][2] == "open"


def test_a_refusal_leads_back_to_the_same_address(
    nora: TestClient, db_session: Session, band: Band
) -> None:
    """``modal-retry.js`` opens a dialog again on exactly the address it was sent from."""
    (row,) = ask(db_session, band, band.march)
    filters = "q=&which=pending&sort=person"
    page = nora.get(f"{BASE}?{filters}").text
    assert f'action="{BASE}/status?{escape(filters)}"' in page
    assert f'name="query" value="{escape(filters)}"' in page
    refused = {"id": str(row.id), "status": "declined"}
    answer = nora.post(f"{BASE}/status?{filters}", data=refused, follow_redirects=False)
    assert answer.headers["location"] == f"{BASE}?{filters}"
    data = {"person_name": "", "title": "Marsch", "reason": "lost", "query": filters}
    answer = nora.post(BASE, data=data, follow_redirects=False)
    assert answer.headers["location"] == f"{BASE}?{filters}"


def test_a_member_asks_and_takes_back(theo: TestClient, db_session: Session, band: Band) -> None:
    """The own list shows state and answer; only an open request can be taken back."""
    assert "Du hast nichts angefragt." in theo.get(MINE).text
    page = theo.post(MINE, data={"title": "Alter Walzer", "reason": "no_printer"})
    assert page.url.path == MINE and "Alter Walzer" in page.text
    (row,) = db_session.query(PartRequest)
    assert (row.membership_id, row.part_label) == (band.theo.id, "Trompete in B 2")
    assert row.created_by_id == band.theo.user_id

    page = theo.post(f"{MINE}/{row.id}/withdraw")
    assert "Anfrage zurückgezogen." in page.text and stored(db_session) == []

    (row,) = ask(db_session, band, band.march)
    service.set_status(db_session, band.group, [row.id], PartRequestStatus.READY, "Im Schrank")
    db_session.commit()
    page = theo.get(MINE).text
    assert "Notenwart: Im Schrank" in page and "/withdraw" not in page
    assert "schon bearbeitet" in theo.post(f"{MINE}/{row.id}/withdraw").text


def test_a_member_cannot_ask_for_others_or_open_the_list(
    theo: TestClient, db_session: Session, band: Band
) -> None:
    """The list belongs to the Notenwart; a name in the own form changes nothing."""
    (row,) = ask(db_session, band, band.polka, of="Aushilfe Anna")
    one = {"id": str(row.id), "status": "ready"}
    answers = [
        theo.get(BASE),
        theo.post(BASE, data={"person_name": "X", "title": "Y", "reason": "lost"}),
        theo.post(f"{BASE}/status", data=one),
        theo.post(f"{BASE}/{row.id}/delete"),
        theo.post(f"{BASE}/print", data=one),
        theo.get(f"{BASE}/print.pdf?id={row.id}"),
    ]
    assert {each.status_code for each in answers} == {403}
    assert theo.post(f"{MINE}/{row.id}/withdraw").status_code == 404
    theo.post(MINE, data={"title": "Walzer", "reason": "lost", "person_name": "Aushilfe Anna"})
    assert ("Theo Trompeter", "Walzer", "open") in stored(db_session)


def test_another_group_sees_nothing(
    client: TestClient, db_session: Session, band: Band, settings: Settings
) -> None:
    """Requests and score sets of another group do not exist, in no form."""
    (row,) = ask(db_session, band, band.march)
    other = make_group(db_session, "andere", "Brassband Musterhausen")
    log_in(client, make_user(db_session, "Adele Admin", is_admin=True), settings)
    base = f"/g/{other.slug}/part-requests"
    data = {"person_name": "X", "reason": "lost", "back": "scores", "back_id": str(row.id)}
    answers = [
        client.post(f"{base}/{row.id}/delete"),
        client.get(f"{base}/print.pdf?id={row.id}"),
        client.post(base, data={**data, "score_set": str(band.march.id)}),
    ]
    assert {each.status_code for each in answers} == {404}
    assert client.get(f"{base}/mine").status_code == 404
    page = client.post(f"{base}/status", data={"id": str(row.id), "status": "ready"})
    assert "gibt es nicht mehr" in page.text and stored(db_session)[0][2] == "open"
    # A title of the other group finds nothing here either
    client.post(base, data={"person_name": "X", "title": "Marsch (A-1)", "reason": "lost"})
    made = db_session.query(PartRequest).filter_by(group_id=other.id).one()
    assert made.score_set_id is None


def test_the_page_of_a_score_set_asks_for_the_own_part(
    theo: TestClient, db_session: Session, band: Band
) -> None:
    """The button leads back to the page, which then says that a part is on its way."""
    path = f"/g/beispiel/scores/{band.march.id}"
    page = theo.get(path).text
    assert "Papiernoten anfragen" in page and "Papiernoten angefragt" not in page
    assert 'name="person_name"' not in page and f'action="{MINE}"' in page
    data = {"reason": "lost", "back": "scores", "back_id": str(band.march.id)}
    data["score_set"] = str(band.march.id)
    page = theo.post(MINE, data=data)
    assert page.url.path == path and "Papiernoten angefragt" in page.text
    page = theo.post(MINE, data=data)
    assert page.url.path == path and "schon angefragt" in page.text
    assert len(stored(db_session)) == 1


def test_the_notenwart_notes_a_part_on_the_page_of_a_score_set(
    nora: TestClient, db_session: Session, band: Band
) -> None:
    """The dialog asks for the musician and offers the parts of the score set."""
    path = f"/g/beispiel/scores/{band.march.id}"
    page = nora.get(path).text
    assert "Fehlende Noten eintragen" in page and 'name="person_name"' in page
    horn = instrument_named(db_session, "Horn")
    assert f'value="{horn.id}:F:"' in page
    data = {
        "person_name": "Aushilfe Anna",
        "reason": "lost",
        "back": "scores",
        "back_id": str(band.march.id),
        "score_set": str(band.march.id),
        "part_key": f"{horn.id}:F:",
    }
    assert nora.post(BASE, data=data).url.path == path
    (row,) = db_session.query(PartRequest)
    assert (row.name, row.part_label) == ("Aushilfe Anna", "Horn in F")
    page = nora.post(BASE, data={**data, "part_key": "kaputt"})
    assert page.url.path == path and "Diese Stimme gibt es nicht." in page.text


def test_the_folder_asks_for_several_pieces(
    theo: TestClient, db_session: Session, band: Band, setlist: Setlist
) -> None:
    """A piece twice in the setlist is asked for once; what is asked for is marked."""
    path = f"/g/beispiel/folder/{setlist.id}"
    assert "schon angefragt" not in theo.get(path).text
    data = {"reason": "no_printer", "back": "folder", "back_id": str(setlist.id)}
    page = theo.post(MINE, data=data)
    assert page.url.path == path and "mindestens ein Stück" in page.text
    sets = [str(each.id) for each in (band.march, band.polka, band.march)]
    page = theo.post(MINE, data={**data, "score_set": sets})
    assert page.url.path == path and "2 Stimmen eingetragen." in page.text
    assert page.text.count("schon angefragt") == 3
    assert [title for _n, title, _s in stored(db_session)] == ["Marsch", "Polka"]


def test_the_folder_of_a_part_is_noted_for_somebody(
    nora: TestClient, db_session: Session, band: Band, setlist: Setlist
) -> None:
    """The Notenwart looks at the folder of the horn and notes it for a substitute."""
    key = f"{instrument_named(db_session, 'Horn').id}:F:"
    path = f"/g/beispiel/folder/{setlist.id}"
    page = nora.get(path, params={"part": key}).text
    assert 'name="person_name"' in page and 'name="query" value="part=' in page
    data = {
        "person_name": "Aushilfe Anna",
        "reason": "never_received",
        "back": "folder",
        "back_id": str(setlist.id),
        "query": urlencode({"part": key, "since": "2026-01-01"}),
        "part_key": key,
        "score_set": [str(band.march.id), str(band.polka.id)],
    }
    page = nora.post(BASE, data=data)
    assert page.url.path == path and page.url.params["part"] == key
    assert {row.part_label for row in db_session.query(PartRequest)} == {"Horn in F"}


def test_start_page_and_overview_point_to_the_requests(
    client: TestClient, db_session: Session, band: Band, settings: Settings
) -> None:
    """ "Für mich" shows the Notenwart what is open and the member how far their parts are."""
    (row,) = ask(db_session, band, band.march)
    log_in(client, band.nora.user, settings)
    page = client.get("/g/beispiel/").text
    assert BASE in page and "Theo Trompeter" in page
    log_in(client, band.theo.user, settings)
    assert MINE in client.get("/g/beispiel/").text
    service.set_status(db_session, band.group, [row.id], PartRequestStatus.HANDED_OVER)
    db_session.commit()
    assert "Marsch" not in client.get("/g/beispiel/").text


def test_the_lists_need_the_same_queries_for_many_rows(
    client: TestClient, db_session: Session, band: Band, settings: Settings
) -> None:
    """No query per row, neither for the Notenwart nor for the member."""

    def queries(path: str) -> int:
        """Counts the queries of a page.

        :param path: The page.
        :return: Their number.
        """
        db_session.expire_all()
        with count_queries(db_session.get_bind()) as found:
            assert client.get(path).status_code == 200
        return len(found)

    ask(db_session, band, band.march)
    counts = {}
    for person, path in ((band.nora, BASE), (band.theo, MINE)):
        log_in(client, person.user, settings)
        client.get(path)
        counts[path] = queries(path)
    ask(db_session, band, band.polka, *(f"Titel {number}" for number in range(8)))
    ask(db_session, band, band.march, band.polka, of="Aushilfe Anna")
    for person, path in ((band.nora, BASE), (band.theo, MINE)):
        log_in(client, person.user, settings)
        assert queries(path) <= counts[path] + 1


def test_an_unknown_request_is_404(nora: TestClient) -> None:
    """Ids nobody has answer like those of another group; the selection only gives a hint."""
    unknown = uuid.uuid4()
    assert nora.post(f"{BASE}/{unknown}/delete").status_code == 404
    data = {"id": str(unknown), "status": "ready"}
    assert "gibt es nicht mehr" in nora.post(f"{BASE}/status", data=data).text


def test_the_piece_is_no_number_of_pieces_in_english(nora: TestClient) -> None:
    """ "Stück" of the inventory is "pcs", the field of the dialog is a piece of music."""
    page = nora.get(BASE, headers={"Accept-Language": "en"}).text
    assert '<label class="form-label" for="request-piece">Piece</label>' in page
    assert ">Piece</option>" in page and "pcs" not in page
