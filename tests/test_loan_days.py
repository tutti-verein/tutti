# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nothing goes out or comes back on a day that is still to come (#1077).

Pieces of the inventory and score sets are lent by the same service, so every way in is tried with
both: the forms and the API for one object, for several at once and for a whole handover, and for
the inventory also the page to scan and its batch. Only the planned return lies ahead.
"""

import re
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_user,
)
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Loan, Role

WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"
ITEM = "inventar.item"
SCORES = "noten.score_set"
ISSUE_TEXT = "Die Ausgabe kann nicht in der Zukunft liegen."
RETURN_TEXT = "Die Rückgabe kann nicht in der Zukunft liegen."


def tomorrow() -> str:
    """Gives the first day that is refused.

    :return: The day in ISO form, read when it is needed and not while collecting.
    """
    return (today() + timedelta(days=1)).isoformat()


@pytest.fixture(params=[ITEM, SCORES])
def things(
    request: pytest.FixtureRequest,
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
) -> tuple[str, list[str]]:
    """Creates two things to lend and signs in someone who may lend them, on the web and the API.

    :param request: Kind of the things.
    :param app: The app under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :return: The kind and the ids of the things.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = ["noten", "inventar"]
    user = make_user(db_session, "Nora")
    add_member(db_session, group, user, Role.EDITOR)
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    log_in(client, user, settings)
    client.headers.update(
        bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))
    )
    make = make_inventory_item if request.param == ITEM else make_score_set
    return request.param, [str(make(db_session, group, name).id) for name in ("Eins", "Zwei")]


def loans(db: Session) -> list[tuple[date, date | None, date | None]]:
    """Reads the days of all loans.

    :param db: Database session of the test.
    :return: Issue, planned and real return, in the order of the issue.
    """
    db.expire_all()
    return [
        (loan.issued_on, loan.due_on, loan.returned_on)
        for loan in db.scalars(select(Loan).order_by(Loan.issued_on))
    ]


def assert_refused(answer: Any, field: str, text: str) -> None:
    """Checks that an answer of the API refuses one field.

    :param answer: The answer.
    :param field: Name of the field.
    :param text: The message.
    """
    assert answer.status_code == 422, answer.text
    assert answer.json()["detail"] == {
        "code": "invalid",
        "message": text,
        "errors": [{"field": field, "message": text}],
    }


def assert_at_field(page: Any, field: str, text: str) -> None:
    """Checks that a page shows a message below one field and on top, where a script takes it away.

    :param page: The answer.
    :param field: Name of the field.
    :param text: The message.
    """
    assert page.status_code == 422
    assert f'<div class="invalid-feedback d-block" id="{field}-error">{text}</div>' in page.text
    assert page.text.count(text) == 2
    alert = r'<p [^>]*data-nw-refusal="([^"]+)">(?:<i [^>]*></i>)? ([^<]+)</p>'
    on_top = re.findall(alert, page.text)
    assert on_top == [(f"{field}-error", text)]


def lent(client: TestClient, kind: str, ids: list[str], **values: str) -> list[str]:
    """Lends things in one handover.

    :param client: Client of the test.
    :param kind: Kind of the things.
    :param ids: Their ids.
    :param values: Further fields.
    :return: Ids of the loans.
    """
    body = {"kind": kind, "items": [{"object_id": each} for each in ids], "recipient": "Paul Gast"}
    answer = client.post(f"{API}/loans/batch", json=body | values)
    assert answer.status_code == 201, answer.text
    return [loan["id"] for loan in answer.json()["loans"]]


def test_api_refuses_an_issue_ahead(
    client: TestClient, db_session: Session, things: tuple[str, list[str]]
) -> None:
    """One thing and several at once: 422 at ``issued_on``; a planned return ahead is fine."""
    kind, ids = things
    one = {"kind": kind, "object_id": ids[0], "recipient": "Paul Gast"}
    many = {"kind": kind, "items": [{"object_id": ids[0]}], "recipient": "Paul Gast"}

    ahead = {"issued_on": tomorrow()}
    assert_refused(client.post(f"{API}/loans", json=one | ahead), "issued_on", ISSUE_TEXT)
    assert_refused(client.post(f"{API}/loans/batch", json=many | ahead), "issued_on", ISSUE_TEXT)
    assert loans(db_session) == []

    fine = {"issued_on": today().isoformat(), "due_on": tomorrow()}
    assert client.post(f"{API}/loans", json=one | fine).status_code == 201
    assert loans(db_session) == [(today(), today() + timedelta(days=1), None)]


def test_api_refuses_a_return_ahead(
    client: TestClient, db_session: Session, things: tuple[str, list[str]]
) -> None:
    """One loan and a whole handover: 422 at ``returned_on``, today is fine."""
    first, second = lent(client, *things)
    ahead = {"returned_on": tomorrow()}
    lines = {"lines": [{"loan_id": first}, {"loan_id": second}]}

    for path, body in ((f"{first}/return", {}), (f"{first}/handover", lines)):
        answer = client.post(f"{API}/loans/{path}", json=body | ahead)
        assert_refused(answer, "returned_on", RETURN_TEXT)
    assert [returned for _, _, returned in loans(db_session)] == [None, None]

    answer = client.post(
        f"{API}/loans/{first}/handover", json=lines | {"returned_on": today().isoformat()}
    )
    assert answer.status_code == 200, answer.text
    assert [returned for _, _, returned in loans(db_session)] == [today(), today()]


def test_forms_show_the_message_at_the_day(
    client: TestClient, db_session: Session, things: tuple[str, list[str]]
) -> None:
    """The forms to lend, to take back and to take a handover back say it below the field."""
    kind, ids = things
    form = {"kind": kind, "recipient": "Paul Gast", "issued_on": tomorrow()}
    page = client.post(f"{WEB}/loans", data=form | {"object_id": ids[0]})
    assert_at_field(page, "issued_on", ISSUE_TEXT)
    page = client.post(f"{WEB}/loans/batch", data=form | {"object_id": ids, "step": "confirm"})
    assert_at_field(page, "issued_on", ISSUE_TEXT)
    assert loans(db_session) == []

    first, second = lent(client, kind, ids)
    ahead = {"returned_on": tomorrow()}
    page = client.post(f"{WEB}/loans/{first}/return", data=ahead)
    assert_at_field(page, "returned_on", RETURN_TEXT)
    rows = {"row": [first, second], "take": [first, second], "condition": ["", ""]}
    page = client.post(f"{WEB}/loans/{first}/handover", data=ahead | rows)
    assert_at_field(page, "returned_on", RETURN_TEXT)
    assert [returned for _, _, returned in loans(db_session)] == [None, None]


@pytest.mark.parametrize("things", [ITEM], indirect=True)
def test_inventory_refuses_the_days_everywhere(
    client: TestClient, db_session: Session, things: tuple[str, list[str]]
) -> None:
    """The routes of the inventory, its batch and the page to scan follow the same rule."""
    _, ids = things
    lines = [{"item_id": each} for each in ids]
    issue = {"recipient": "Paul Gast", "issued_on": tomorrow()}
    scan = {"step": "confirm", "item": ids, "condition": ["", ""], "line_note": ["", ""]}

    answer = client.post(f"{API}/inventory/items/{ids[0]}/loans", json=issue)
    assert_refused(answer, "issued_on", ISSUE_TEXT)
    batch = f"{API}/inventory/loans/batch"
    answer = client.post(batch, json=issue | {"action": "issue", "items": lines})
    assert_refused(answer, "issued_on", ISSUE_TEXT)
    page = client.post(f"{WEB}/inventory/scan", data=issue | scan | {"mode": "issue"})
    assert_at_field(page, "issued_on", ISSUE_TEXT)
    assert loans(db_session) == []

    first, _ = lent(client, *things)
    ahead = {"returned_on": tomorrow()}
    answer = client.post(f"{API}/inventory/loans/{first}/return", json=ahead)
    assert_refused(answer, "returned_on", RETURN_TEXT)
    answer = client.post(batch, json=ahead | {"action": "return", "items": lines})
    assert_refused(answer, "returned_on", RETURN_TEXT)
    page = client.post(f"{WEB}/inventory/scan", data=ahead | scan | {"mode": "return"})
    assert_at_field(page, "returned_on", RETURN_TEXT)
    assert [returned for _, _, returned in loans(db_session)] == [None, None]


def test_a_loan_stored_with_an_issue_ahead_comes_back_today(
    client: TestClient, db_session: Session, things: tuple[str, list[str]]
) -> None:
    """Such a loan from before the rule can still be extended and returned, not wait for its day."""
    kind, ids = things
    (loan_id,) = lent(client, kind, ids[:1])
    loan = db_session.get_one(Loan, uuid.UUID(loan_id))
    loan.issued_on = today() + timedelta(days=30)
    db_session.commit()

    due = (today() + timedelta(days=60)).isoformat()
    path = f"{API}/loans/{loan_id}"
    assert client.post(f"{path}/extend", json={"due_on": due}).status_code == 200
    assert client.post(f"{path}/return", json={}).status_code == 200
    assert loans(db_session)[0][2] == today()
