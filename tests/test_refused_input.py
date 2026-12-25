# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for input every route has to survive: a NUL character (#1031), an empty cursor (#1033)."""

import io
from pathlib import Path

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_score_files import make_pdf
from tutti.config import Settings
from tutti.db_outage import REFUSED_TEXT_MESSAGE, TOO_LARGE_MESSAGE, is_refused_text
from tutti.models import Group, Instrument, Role
from tutti.modules import MODULES, switch_modules
from tutti.modules.importer.service import create_job

WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"
SYNC_PATHS = (
    "/sync",
    "/inventory/sync",
    "/organisation/sync",
    "/committee/sync",
    "/register/sync",
    "/accounting/sync",
    "/accounting/my-expenses/sync",
)


def stored_pdfs(settings: Settings) -> list[Path]:
    """Lists every PDF below the data directory.

    :param settings: Settings of the test.
    :return: Paths of the files.
    """
    return list(settings.data_dir.rglob("*.pdf"))


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates a group with every module switched on.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    group = make_group(db_session, "beispiel")
    switch_modules(db_session, group, [module.key for module in MODULES])
    db_session.commit()
    return group


@pytest.fixture
def headers(app: FastAPI, settings: Settings, db_session: Session, group: Group) -> dict[str, str]:
    """Token header of a member with every role.

    :param app: App under test.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


@pytest.mark.parametrize("path", SYNC_PATHS)
def test_an_empty_cursor_starts_a_full_sync(
    client: TestClient, headers: dict[str, str], path: str
) -> None:
    """``since=`` means the same as leaving it out, a damaged cursor still answers 410."""
    empty = client.get(API + path, headers=headers, params={"since": ""})
    assert empty.status_code == 200, empty.text
    assert empty.json() == client.get(API + path, headers=headers).json()
    assert client.get(API + path, headers=headers, params={"since": "kaputt"}).status_code == 410


@pytest.mark.parametrize("path", ["/scores", "/accounting/entries", "/accounting/search"])
def test_a_nul_character_in_a_search_is_refused(
    client: TestClient, headers: dict[str, str], path: str
) -> None:
    """The API answers 422 with a text instead of a server error."""
    response = client.get(API + path, headers=headers, params={"q": "Mar\x00sch"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "invalid",
        "message": REFUSED_TEXT_MESSAGE,
        "errors": [],
    }


def test_a_nul_character_in_a_json_field_is_refused(
    client: TestClient, headers: dict[str, str], db_session: Session, group: Group
) -> None:
    """A text the database cannot store is refused with a message instead of a server error."""
    score_set = make_score_set(db_session, group, "Alter Titel")
    response = client.post(
        f"{API}/scores/{score_set.id}/comments", headers=headers, json={"body": "Mar\x00sch"}
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "invalid",
        "message": REFUSED_TEXT_MESSAGE,
        "errors": [],
    }


@pytest.mark.usefixtures("group")
def test_a_nul_character_in_a_jsonb_column_is_refused(
    client: TestClient, headers: dict[str, str]
) -> None:
    """In JSONB the character arrives escaped and Postgres itself refuses it (22P05)."""
    response = client.put(
        f"{API}/inventory/value-lists/location",
        headers=headers,
        json={"values": ["Probe\x00raum"], "area": None, "manufacturer": None},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "invalid",
        "message": REFUSED_TEXT_MESSAGE,
        "errors": [],
    }


def test_a_refused_form_keeps_no_file(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The form gets its message, and the PDF stored before the commit goes again."""
    score_set = make_score_set(db_session, group, "Beispielmarsch")
    user = make_user(db_session, "Erika Muster")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    trombone = db_session.scalar(select(Instrument).where(Instrument.name == "Posaune"))
    response = client.post(
        f"{WEB}/scores/{score_set.id}/files",
        data={"instrument_id": str(trombone.id), "part": "2\x00"},
        files={"file": ("stimme.pdf", make_pdf(), "application/pdf")},
    )
    assert response.status_code == 422, response.text
    assert f'data-nw-form-error="{REFUSED_TEXT_MESSAGE}"' in response.text
    # In operation get_db ends the session after the error, the test keeps its own open
    db_session.rollback()
    assert stored_pdfs(settings) == []


def test_a_refused_import_keeps_no_file(
    db_session: Session, group: Group, settings: Settings
) -> None:
    """A job that cannot be stored leaves no PDF behind."""
    with pytest.raises(DataError):
        create_job(db_session, settings, group.id, None, "Mar\x00sch.pdf", io.BytesIO(make_pdf()))
    db_session.rollback()
    assert stored_pdfs(settings) == []


def test_a_nul_character_on_a_page_shows_the_error_page(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The web page answers 422 with the message, also for a signed-in member."""
    user = make_user(db_session, "Erika Muster")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    response = client.get(f"{WEB}/scores", params={"q": "\x00"})
    assert response.status_code == 422
    assert REFUSED_TEXT_MESSAGE in response.text


def test_only_nul_characters_count_as_refused_text() -> None:
    """Other data errors (a number out of range) have a message of their own or stay errors."""
    nul = psycopg.DataError("PostgreSQL text fields cannot contain NUL (0x00) bytes")
    escaped = psycopg.errors.UntranslatableCharacter("unsupported Unicode escape sequence")
    too_big = psycopg.errors.NumericValueOutOfRange("integer out of range")
    assert is_refused_text(DataError("SELECT 1", {}, nul))
    assert is_refused_text(DataError("SELECT 1", {}, escaped))
    assert not is_refused_text(DataError("SELECT 1", {}, too_big))
    assert not is_refused_text(ValueError("cannot contain NUL"))


def add_storing_route(app: FastAPI, db: Session, method: str, statement: str, value: str) -> None:
    """Adds a route whose service forgot a limit.

    :param app: App under test.
    :param db: Database session of the test.
    :param method: Method of the route.
    :param statement: What it runs, on a table for a text of three characters and an integer.
    :param value: Value of the parameter ``value``.
    """

    def run() -> None:
        db.execute(text("CREATE TEMP TABLE small (word varchar(3), size integer) ON COMMIT DROP"))
        db.execute(text(statement), {"value": value})

    app.add_api_route("/api/v1/too-large", run, methods=[method])


@pytest.mark.parametrize(
    ("statement", "value", "logged"),
    [
        (
            "INSERT INTO small (word)\n  VALUES (:value)",
            "Alte Kameraden",
            "(SQLSTATE 22001): INSERT INTO small (word) VALUES (%(value)s)",
        ),
        (
            "INSERT INTO small (size) SELECT CAST(:value AS bigint) WHERE 'Erna' <> '' AND 47 > 9",
            "99999999999",
            "(SQLSTATE 22003): INSERT INTO small (size) SELECT CAST(%(value)s AS bigint) "
            "WHERE ? <> ? AND ? > ?",
        ),
    ],
)
def test_a_value_too_large_for_the_database_is_the_fault_of_the_input(
    app: FastAPI,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
    statement: str,
    value: str,
    logged: str,
) -> None:
    """A limit a service forgot answers 422 instead of 500; the log shows where, but no value."""
    add_storing_route(app, db_session, "POST", statement, value)

    answer = TestClient(app).post("/api/v1/too-large")

    assert answer.status_code == 422
    assert answer.json()["detail"]["message"] == TOO_LARGE_MESSAGE
    assert f"Value too large during POST /api/v1/too-large {logged}" in caplog.text
    assert not {value, "Erna", "4711"} & set(caplog.text.replace("'", " ").split())


@pytest.mark.parametrize(
    ("method", "statement"),
    [
        ("GET", "SELECT CAST(:value AS integer)"),
        ("GET", "INSERT INTO small (size) SELECT CAST(:value AS bigint)"),
        ("POST", "SELECT CAST(:value AS integer)"),
    ],
)
def test_a_number_the_server_calculated_stays_an_error(
    app: FastAPI, db_session: Session, method: str, statement: str
) -> None:
    """A sum that grows too large is a mistake in the code and must not look like a wrong input."""
    add_storing_route(app, db_session, method, statement, "99999999999")

    with pytest.raises(DataError, match="out of range"):
        TestClient(app).request(method, "/api/v1/too-large")
