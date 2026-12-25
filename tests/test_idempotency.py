# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the header ``Idempotency-Key``: a request sent again is carried out once (#1061)."""

import threading
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group, make_score_set, make_user
from tests.test_score_files import make_pdf
from tutti.api import idempotency
from tutti.api.idempotency import KEEP, STILL_RUNNING, Claim, RepeatedRequestError, claim
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    IdempotencyKey,
    Membership,
    Role,
    ScoreFile,
    ScoreSet,
    ScoreSetComment,
    User,
)
from tutti.models.base import utc_now

BASE = "/api/v1/g/beispiel"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def headers(idp: FakeIdp, db_session: Session, group: Group) -> dict[str, str]:
    """Signs an editor in and gives the request a key.

    :param idp: The fake IdP.
    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: Token and ``Idempotency-Key``.
    """
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token()) | {"Idempotency-Key": str(uuid.uuid4())}


@pytest.fixture
def comments(db_session: Session, group: Group) -> str:
    """Creates a score set.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: Path of its comments.
    """
    return f"{BASE}/scores/{make_score_set(db_session, group, 'Marsch').id}/comments"


def count(db: Session, model: type) -> int:
    """Counts the rows of a table.

    :param db: Database session.
    :param model: The model.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model))


def test_sent_again_a_request_gets_the_first_answer(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    first = client.post(comments, json={"body": "Takt 12"}, headers=headers)
    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert "idempotency-replayed" not in first.headers
    assert again.headers["idempotency-replayed"] == "true"
    assert again.headers["content-type"] == "application/json"
    assert count(db_session, ScoreSetComment) == 1


def test_without_a_key_nothing_changes(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    del headers["Idempotency-Key"]
    for _ in range(2):
        assert client.post(comments, json={"body": "Ja"}, headers=headers).status_code == 201

    assert count(db_session, ScoreSetComment) == 2
    assert count(db_session, IdempotencyKey) == 0


def test_the_order_of_the_fields_does_not_matter(
    client: TestClient, db_session: Session, headers: dict[str, str]
) -> None:
    kind = headers | {"Content-Type": "application/json"}
    bodies = ('{"title": "Marsch", "composer": "Egner"}', '{"composer":"Egner","title":"Marsch"}')
    first, again = (client.post(f"{BASE}/scores", content=body, headers=kind) for body in bodies)

    assert first.status_code == again.status_code == 201, first.text
    assert first.json()["id"] == again.json()["id"]
    assert count(db_session, ScoreSet) == 1


def test_deleting_twice_answers_the_same(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    token = {"Authorization": headers["Authorization"]}
    made = client.post(comments, json={"body": "Weg damit"}, headers=token).json()
    first, again = (client.delete(f"{comments}/{made['id']}", headers=headers) for _ in range(2))

    assert first.status_code == again.status_code == 204
    assert again.content == b""
    assert again.headers["idempotency-replayed"] == "true"


def test_an_upload_sent_again_is_stored_once(
    client: TestClient, db_session: Session, group: Group, headers: dict[str, str]
) -> None:
    path = f"{BASE}/scores/{make_score_set(db_session, group, 'Marsch').id}/files"
    pdf = make_pdf()

    def send(name: str) -> tuple[int, object]:
        """Uploads the PDF.

        :param name: File name.
        :return: Status and JSON.
        """
        answer = client.post(
            path,
            files={"file": (name, pdf, "application/pdf")},
            data={"role": "score"},
            headers=headers,
        )
        return answer.status_code, answer.json()

    first, again = send("partitur.pdf"), send("partitur.pdf")

    assert first[0] == 201, first
    assert first == again
    assert count(db_session, ScoreFile) == 1
    assert send("andere.pdf")[0] == 422


def test_the_key_of_another_request_is_refused(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    client.post(comments, json={"body": "Takt 12"}, headers=headers)
    other = client.post(comments, json={"body": "Takt 13"}, headers=headers)

    assert other.status_code == 422
    assert other.json()["detail"]["code"] == "idempotency_key_reused"
    assert count(db_session, ScoreSetComment) == 1


@pytest.mark.parametrize("key", ["", "x" * 129, "mit\ttab"])
def test_an_unusable_key_is_refused(
    client: TestClient, headers: dict[str, str], comments: str, key: str
) -> None:
    answer = client.post(comments, json={"body": "Ja"}, headers=headers | {"Idempotency-Key": key})

    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "idempotency_key_invalid"


def test_a_refused_request_gives_its_key_back(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    refused = client.post(comments, json={"body": "  "}, headers=headers)
    corrected = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert refused.status_code == 422
    assert corrected.status_code == 201


def test_reading_needs_no_key(client: TestClient, db_session: Session, headers: dict[str, str]):
    for _ in range(2):
        answer = client.get(f"{BASE}/scores", headers=headers)
        assert answer.status_code == 200
        assert "idempotency-replayed" not in answer.headers

    assert count(db_session, IdempotencyKey) == 0


def test_keys_of_two_users_do_not_meet(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    headers: dict[str, str],
    comments: str,
) -> None:
    api_member(db_session, group, subject="sub-other")
    other = headers | bearer(idp.token(sub="sub-other", email="other@example.org"))
    ids = {
        client.post(comments, json={"body": "Ja"}, headers=each).json()["id"]
        for each in (headers, other)
    }

    assert len(ids) == 2


def test_after_leaving_the_group_the_answer_is_hidden(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    client.post(comments, json={"body": "Takt 12"}, headers=headers)
    for membership in db_session.scalars(select(Membership)).all():
        db_session.delete(membership)
    db_session.commit()

    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert again.status_code == 404


def test_the_stored_answer_and_key_are_not_readable(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    client.post(comments, json={"body": "Vertraulich"}, headers=headers)
    row = db_session.scalars(select(IdempotencyKey)).one()

    assert "Vertraulich" not in row.answer_token
    assert headers["Idempotency-Key"] not in (row.key_hash, row.fingerprint)


@pytest.mark.parametrize(
    ("status_code", "age", "code"),
    [
        (None, timedelta(), "request_in_progress"),
        (None, STILL_RUNNING, "request_already_done"),
        (201, timedelta(), "request_already_done"),
    ],
)
def test_a_request_without_a_stored_answer_is_not_repeated(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    comments: str,
    status_code: int | None,
    age: timedelta,
    code: str,
) -> None:
    client.post(comments, json={"body": "Takt 12"}, headers=headers)
    row = db_session.scalars(select(IdempotencyKey)).one()
    row.status_code, row.answer_token = status_code, None
    row.created_at = utc_now() - age
    db_session.commit()

    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == code
    assert ("retry-after" in again.headers) == (code == "request_in_progress")
    assert count(db_session, ScoreSetComment) == 1


def test_after_a_new_secret_an_old_answer_counts_as_lost(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    comments: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.post(comments, json={"body": "Takt 12"}, headers=headers)
    monkeypatch.setattr(app.state.settings.secret_key, "_secret_value", "another-secret" * 4)

    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert again.json()["detail"]["code"] == "request_already_done"


def test_a_failure_while_storing_does_not_cost_the_answer(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    comments: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args: object) -> None:
        """Fails like a database that went away."""
        raise OperationalError("UPDATE", {}, Exception("gone"))

    monkeypatch.setattr(Claim, "_store", fail)
    first = client.post(comments, json={"body": "Takt 12"}, headers=headers)
    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert first.status_code == 201
    assert again.json()["detail"]["code"] == "request_in_progress"
    assert count(db_session, ScoreSetComment) == 1


def test_a_large_answer_is_sent_but_not_stored(
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    comments: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(idempotency, "MAX_ANSWER_BYTES", 10)
    first = client.post(comments, json={"body": "Takt 12"}, headers=headers)
    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert first.json()["body"] == "Takt 12"
    assert again.json()["detail"]["code"] == "request_already_done"


@pytest.mark.parametrize("saved", [False, True])
def test_after_a_server_error_the_request_can_be_sent_again(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    headers: dict[str, str],
    comments: str,
    monkeypatch: pytest.MonkeyPatch,
    saved: bool,
) -> None:
    """The first request of the day must not save its key alone: ``mark_seen`` commits (#1061)."""
    membership = db_session.scalars(select(Membership)).one()
    membership.last_seen_on = today() - timedelta(days=1)
    db_session.commit()
    commit = Session.commit

    def failing_commit(session: Session) -> None:
        """Loses the database at the commit of the comment, before or after it was saved."""
        # Asking the database also finds a comment that was flushed before the commit
        if count(session, ScoreSetComment):
            if saved:
                commit(session)
            else:
                session.rollback()
            raise OperationalError("COMMIT", {}, Exception("gone"), connection_invalidated=True)
        commit(session)

    monkeypatch.setattr(Session, "commit", failing_commit)
    lost = client.post(comments, json={"body": "Takt 12"}, headers=headers)
    # What closing the session of the request does
    db_session.rollback()
    monkeypatch.setattr(Session, "commit", commit)
    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert lost.status_code == 503
    assert again.status_code == (409 if saved else 201)
    assert count(db_session, ScoreSetComment) == 1


def test_an_expired_key_counts_as_new(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    client.post(comments, json={"body": "Takt 12"}, headers=headers)
    db_session.scalars(select(IdempotencyKey)).one().created_at = utc_now() - KEEP - timedelta(1)
    db_session.commit()

    again = client.post(comments, json={"body": "Takt 12"}, headers=headers)

    assert "idempotency-replayed" not in again.headers
    assert count(db_session, ScoreSetComment) == 2


def test_expired_keys_are_removed(
    client: TestClient, db_session: Session, headers: dict[str, str], comments: str
) -> None:
    client.post(comments, json={"body": "Alt"}, headers=headers)
    db_session.scalars(select(IdempotencyKey)).one().created_at = utc_now() - KEEP - timedelta(1)
    db_session.commit()

    client.post(comments, json={"body": "Neu"}, headers=headers | {"Idempotency-Key": "neu"})

    assert count(db_session, IdempotencyKey) == 1


# --- two requests at once, on connections of their own ---------------------------------------


def request_of(app: FastAPI) -> Request:
    """Builds a writing request with a key.

    :param app: The app whose settings count.
    :return: The request.
    """
    return Request(
        {
            "type": "http",
            "app": app,
            "method": "POST",
            "scheme": "http",
            "server": ("test", 80),
            "path": "/api/v1/g/beispiel/scores",
            "query_string": b"",
            "headers": [(b"idempotency-key", b"twice")],
        }
    )


@pytest.mark.parametrize("first_ends", ["commit", "rollback", "stays"])
def test_a_request_waits_for_the_first_one_with_its_key(
    app: FastAPI, migrated_engine: Engine, monkeypatch: pytest.MonkeyPatch, first_ends: str
) -> None:
    """The second request sees the first answer, takes its place, or is told to come back."""
    monkeypatch.setattr(idempotency, "WAIT_FOR_FIRST", "500ms" if first_ends == "stays" else "20s")
    outcome: list[object] = []
    with Session(migrated_engine, expire_on_commit=False) as first:
        user = make_user(first, "Doppelt")
        first.commit()
        try:
            request = request_of(app)
            claim(request, first, user, "content")

            def second_request() -> None:
                """Sends the same request on another connection."""
                with Session(migrated_engine) as second:
                    try:
                        claim(request_of(app), second, user, "content")
                        outcome.append("carried out")
                    except RepeatedRequestError as error:
                        outcome.append(error.body)
                    except HTTPException as error:
                        outcome.append(error.detail["code"])

            thread = threading.Thread(target=second_request)
            thread.start()
            if first_ends == "stays":
                thread.join(20)
            else:
                thread.join(0.3)
                assert thread.is_alive()
                if first_ends == "commit":
                    first.commit()
                else:
                    first.rollback()
                thread.join(20)
            assert not thread.is_alive()
        finally:
            first.rollback()
            first.execute(delete(User).where(User.id == user.id))
            first.commit()

    expected = {
        "commit": "request_in_progress",
        "rollback": "carried out",
        "stays": "request_in_progress",
    }
    assert outcome == [expected[first_ends]]
