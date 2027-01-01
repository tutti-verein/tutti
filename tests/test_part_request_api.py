# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the printed parts musicians still need (#1467)."""

import io
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.part_request_helpers import Band, ask, make_band, stored
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.models import PartRequestStatus, Role
from tutti.modules.noten.part_requests import service

BASE = "/api/v1/g/beispiel/part-requests"


@pytest.fixture
def band(db_session: Session, settings: Settings) -> Band:
    """Creates the group of the tests.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :return: The group with its people.
    """
    return make_band(db_session, settings)


@pytest.fixture
def api(client: TestClient, app: FastAPI, settings: Settings) -> TestClient:
    """Signs every request with the token of the default API user.

    :param client: Client of the app.
    :param app: The app.
    :param settings: Settings of the app.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    client.headers.update(bearer(idp.token()))
    return client


def test_the_notenwart_notes_lists_and_hands_over(
    api: TestClient, db_session: Session, band: Band
) -> None:
    """The whole way of a part: entered, listed with its PDF, printed, ready, deleted."""
    api_member(db_session, band.group, Role.EDITOR, extra_roles=())
    items = [{"score_set_id": str(band.march.id)}, {"title": "Alter Walzer", "part": "1"}]
    body = {"membership_id": str(band.theo.id), "items": items, "reason": "lost"}
    made = api.post(BASE, json=body)
    assert made.status_code == 201
    march, walzer = made.json()
    assert (march["person_name"], march["part_label"]) == ("Theo Trompeter", "Trompete in B 2")
    assert march["created_by_name"] == "Api User" and march["status"] == "open"
    assert [each["page_count"] for each in march["files"]] == [2] and walzer["files"] == []
    assert api.get(march["files"][0]["download_path"]).status_code == 200

    page = api.get(BASE, params={"q": "marsch", "sort": "piece"}).json()
    assert page["total"] == 1 and page["items"] == [march]
    assert api.get(BASE, params={"membership_id": str(band.nora.id)}).json()["total"] == 0

    printed = api.get(f"{BASE}/print.pdf", params={"request_ids": [march["id"], walzer["id"]]})
    assert len(PdfReader(io.BytesIO(printed.content)).pages) == 2
    empty = api.get(f"{BASE}/print.pdf", params={"request_ids": walzer["id"]})
    assert (empty.status_code, empty.json()["detail"]["code"]) == (409, "nothing_to_download")

    change = {"ids": [march["id"]], "status": "ready", "answer": "Im Schrank"}
    (ready,) = api.post(f"{BASE}/status", json=change).json()
    assert (ready["status"], ready["answer"]) == ("ready", "Im Schrank")
    assert api.delete(f"{BASE}/{walzer['id']}").status_code == 204
    assert stored(db_session) == [("Theo Trompeter", "Marsch", "ready")]


def test_a_member_asks_reads_and_takes_back(
    api: TestClient, db_session: Session, band: Band
) -> None:
    """A member without instrument in the profile asks without naming a part."""
    api_member(db_session, band.group)
    ask(db_session, band, band.polka)
    body = {"items": [{"score_set_id": str(band.march.id)}], "reason": "no_printer"}
    made = api.post(f"{BASE}/mine", json={**body, "note": "Kein Drucker"})
    assert made.status_code == 201
    (row,) = made.json()
    assert (row["instrument_id"], row["part_label"], row["files"]) == (None, None, [])
    again = api.post(f"{BASE}/mine", json=body)
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "already_exists")
    assert api.get(f"{BASE}/mine").json()["items"] == [row]
    assert api.delete(f"{BASE}/mine/{row['id']}").status_code == 204
    assert api.get(f"{BASE}/mine").json()["total"] == 0


def test_what_was_worked_on_cannot_be_taken_back(
    api: TestClient, db_session: Session, band: Band
) -> None:
    """409 ``closed`` once the part is ready, 404 for the request of somebody else."""
    me = api_member(db_session, band.group)
    (mine,) = ask(db_session, band, band.march, of=me)
    (other,) = ask(db_session, band, band.march)
    service.set_status(db_session, band.group, [mine.id], PartRequestStatus.READY)
    db_session.commit()
    closed = api.delete(f"{BASE}/mine/{mine.id}")
    assert (closed.status_code, closed.json()["detail"]["code"]) == (409, "closed")
    assert api.delete(f"{BASE}/mine/{other.id}").status_code == 404


def test_the_list_is_for_the_notenwart(api: TestClient, db_session: Session, band: Band) -> None:
    """A member gets 403, somebody without membership 404."""
    (row,) = ask(db_session, band, band.march)
    body = {"person_name": "X", "items": [{"title": "Y"}], "reason": "lost"}

    def statuses() -> set[int]:
        """Calls every route of the Notenwart.

        :return: The status codes.
        """
        return {
            api.get(BASE).status_code,
            api.post(BASE, json=body).status_code,
            api.post(f"{BASE}/status", json={"ids": [str(row.id)], "status": "ready"}).status_code,
            api.get(f"{BASE}/print.pdf", params={"request_ids": str(row.id)}).status_code,
            api.delete(f"{BASE}/{row.id}").status_code,
        }

    assert statuses() == {404} and api.get(f"{BASE}/mine").status_code == 404
    api_member(db_session, band.group)
    assert statuses() == {403} and api.get(f"{BASE}/mine").status_code == 200


def test_bad_input_names_the_field(api: TestClient, db_session: Session, band: Band) -> None:
    """422 with the place of the item, and nothing is stored."""
    api_member(db_session, band.group, Role.EDITOR, extra_roles=())
    good = {"title": "Walzer"}
    trumpet = str(instrument_named(db_session, "Trompete").id)
    cases = [
        ({"items": []}, "items"),
        ({"items": [good, {"title": " "}]}, "items.1.title"),
        ({"items": [good, {"score_set_id": str(uuid.uuid4())}]}, "items.1.score_set_id"),
        ({"items": [{**good, "instrument_id": str(uuid.uuid4())}]}, "items.0.instrument_id"),
        ({"items": [{**good, "instrument_id": trumpet, "part": "x" * 99}]}, "items.0.part"),
        ({"items": [good], "person_name": " "}, "person_name"),
        ({"items": [good], "membership_id": str(uuid.uuid4())}, "membership_id"),
        ({"items": [good], "note": "x" * 501}, "note"),
    ]
    for changes, field in cases:
        answer = api.post(BASE, json={"person_name": "Anna", "reason": "lost", **changes})
        assert answer.status_code == 422, (field, answer.text)
        assert field in answer.text
    assert stored(db_session) == []

    (row,) = ask(db_session, band, band.march)
    declined = api.post(f"{BASE}/status", json={"ids": [str(row.id)], "status": "declined"})
    assert declined.status_code == 422 and "answer" in declined.text
    unknown = {"ids": [str(row.id), str(uuid.uuid4())], "status": "ready"}
    assert api.post(f"{BASE}/status", json=unknown).status_code == 404
    assert stored(db_session)[0][2] == "open"


def test_the_blocks_of_the_start_page_have_the_requests(
    api: TestClient, db_session: Session, band: Band
) -> None:
    """The app shows "Für mich" from the same blocks as the page."""
    me = api_member(db_session, band.group, Role.EDITOR, extra_roles=())
    ask(db_session, band, band.march)
    ask(db_session, band, "Walzer", of=me)
    blocks = {
        each["key"]: each["total"]
        for each in api.get("/api/v1/g/beispiel/mine/blocks").json()["blocks"]
    }
    wanted = {key: total for key, total in blocks.items() if "part-requests" in key}
    assert wanted == {"part-requests": 2, "my-part-requests": 1}
