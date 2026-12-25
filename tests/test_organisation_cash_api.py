# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the cash registers of an event (#698): the same evening as on the pages,
conflicts, uploads and what others get to see."""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.cash_helpers import Festival, make_festival, member_with
from tests.test_inventar_attachments import pdf_bytes
from tutti.config import Settings
from tutti.models import CashRegisterStatus, Membership
from tutti.modules.organisation.access import CASH, READ, WRITE

API = "/api/v1/g/beispiel/organisation"


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Signs tokens for the members.

    :param app: The app.
    :param settings: Settings of the test.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


class Caller:
    """Calls the API as one member."""

    def __init__(self, client: TestClient, idp: FakeIdp, member: Membership) -> None:
        """Signs a token.

        :param client: Test client.
        :param idp: The fake IdP.
        :param member: The member.
        """
        self.client = client
        user = member.user
        self.headers = bearer(idp.token(sub=user.oidc_subject, name=user.display_name))

    def __call__(self, method: str, path: str, status: int = 200, **values: Any) -> Any:
        """Sends a request and checks its status.

        :param method: HTTP method.
        :param path: Path below the module.
        :param status: Expected status.
        :param values: Further arguments of the client.
        :return: The JSON of the answer, the answer itself for anything else.
        """
        answer = self.client.request(method, API + path, headers=self.headers, **values)
        assert answer.status_code == status, answer.text
        return answer.json() if "json" in answer.headers.get("content-type", "") else answer


def test_an_evening_through_the_api(client: TestClient, idp: FakeIdp, fest: Festival) -> None:
    """Set up, count, spend, split, confirm twice, read the sheet, open again, delete."""
    manager = Caller(client, idp, fest.manager)
    counter = Caller(client, idp, fest.counter)
    project = f"/projects/{fest.project.id}/cash-registers"
    assert manager("GET", "/cash-choices")["keeps_books"] is False
    made = manager(
        "POST",
        project,
        201,
        json={
            "name": "Kasse Essen",
            "people": [{"membership_id": str(fest.counter.id)}],
            "lines": [{"text": "Speisen"}, {"text": "Getränke"}],
        },
    )
    path = f"/cash-registers/{made['id']}"
    assert (made["missing"], made["can_manage"], made["can_confirm"]) == ("count", True, False)
    assert [each["id"] for each in counter("GET", "/cash-registers")] == [made["id"]]

    counter("POST", f"{path}/counts", 201, json={"kind": "float", "amount": "100.00"})
    now = counter(
        "POST",
        f"{path}/counts",
        201,
        json={
            "kind": "final",
            "pieces": {"5000": 10, "200": 5},
            "counted_at": "2026-05-02T23:30:00+02:00",
            "people": [{"membership_id": str(fest.counter.id)}, {"name": "Gast"}],
        },
    )
    assert [each["name"] for each in now["counts"][1]["people"]] == ["Zacharias Zähler", "Gast"]
    now = counter("POST", f"{path}/expenses", 201, json={"text": "Eis", "amount": "12.50"})
    assert (now["start"], now["counted"], now["paid"]) == ("100.00", "510.00", "12.50")
    assert (now["earned"], now["income"], now["missing"]) == ("410.00", "422.50", "split")
    expense = f"{path}/expenses/{now['expenses'][0]['id']}"
    now = counter("PUT", f"{expense}/receipt", files={"file": ("eis.pdf", pdf_bytes())})
    receipt = now["expenses"][0]["receipt"]
    assert receipt["content_type"] == "application/pdf"
    assert counter("GET", f"{path}/files/{receipt['id']}").content.startswith(b"%PDF")

    food, drinks = (line["id"] for line in now["lines"])
    shares = [{"line_id": food, "amount": "300"}, {"line_id": drinks, "amount": "122.50"}]
    now = counter("POST", f"{path}/split", json={"shares": shares, "basis": "Strichliste"})
    assert (now["missing"], now["split_basis"], now["can_confirm"]) == (None, "Strichliste", True)
    now = counter("POST", f"{path}/confirm", json={"version": now["version"]})
    assert (now["status"], now["confirmed"], now["can_confirm"]) == ("open", True, False)
    assert [each["counted"] for each in now["confirmations"]] == [True]
    now = manager("POST", f"{path}/confirm", json={"version": now["version"]})
    assert (now["status"], now["can_confirm"]) == ("closed", False)
    assert [line["share"] for line in now["lines"]] == ["300.00", "122.50"]
    assert manager("GET", f"{path}/sheet").content.startswith(b"%PDF")
    assert manager("GET", f"{path}/files/{now['sheet']['id']}").content.startswith(b"%PDF")
    assert manager("GET", f"{path}/events")

    manager("DELETE", path, 409)
    counter("POST", f"{path}/reopen", 403, json={"reason": "Vertauscht"})
    now = manager("POST", f"{path}/reopen", json={"reason": "Vertauscht"})
    assert (now["status"], now["sheet"], now["confirmations"]) == ("open", None, [])
    manager("DELETE", path, 204, params={"version": now["version"]})
    manager("GET", path, 404)


def test_corrections_and_conflicts(client: TestClient, idp: FakeIdp, fest: Festival) -> None:
    """Every part can be corrected; an older version answers 409 and changes nothing."""
    register = fest.register()
    path = f"/cash-registers/{register.id}"
    manager = Caller(client, idp, fest.manager)
    person = [{"name": "Gast"}]
    now = manager(
        "POST",
        f"{path}/counts",
        201,
        json={"kind": "final", "pieces": {"5000": 1}, "people": person},
    )
    now = manager("POST", f"{path}/expenses", 201, json={"text": "Eis", "amount": "1"})
    count, expense = now["counts"][0]["id"], now["expenses"][0]["id"]
    old = now["version"] - 1
    changed = {"kind": "final", "pieces": {"5000": 2}, "people": person}

    for method, target, body in (
        ("PUT", f"/counts/{count}", changed | {"version": old}),
        ("PUT", f"/expenses/{expense}", {"text": "Eis", "amount": "2", "version": old}),
        ("PUT", "", {"name": "Neu", "version": old}),
        ("POST", "/confirm", {"version": old}),
        ("POST", "/split", {"shares": [{"line_id": count, "amount": "1"}], "version": old}),
    ):
        manager(method, path + target, 409, json=body)
    for target in (f"/counts/{count}", f"/expenses/{expense}", ""):
        manager("DELETE", path + target, 409, params={"version": old})

    now = manager("PUT", f"{path}/counts/{count}", json=changed | {"version": now["version"]})
    ice = {"text": "Eis", "amount": "2", "version": now["version"]}
    now = manager("PUT", f"{path}/expenses/{expense}", json=ice)
    assert (now["counted"], now["paid"]) == ("100.00", "2.00")
    now = manager("PUT", path, json={"name": "Bar", "version": now["version"]})
    assert (now["name"], [line["text"] for line in now["lines"]]) == ("Bar", ["Bar"])
    now = manager("DELETE", f"{path}/expenses/{expense}")
    now = manager("DELETE", f"{path}/counts/{count}")
    assert (now["counts"], now["expenses"]) == ([], [])


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "final", "pieces": {"5000": 1}},
        {"kind": "final", "pieces": {"300": 1}, "people": [{"name": "Gast"}]},
        {"kind": "final", "pieces": {"x": 1}, "people": [{"name": "Gast"}]},
        {"kind": "final", "pieces": {"5000": -1}, "people": [{"name": "Gast"}]},
        {"kind": "final", "amount": "5", "people": [{"name": "Gast"}]},
        {"kind": "float", "amount": "5", "counted_at": "2026-05-02T10:00:00"},
        {"kind": "other", "amount": "5"},
    ],
)
def test_counts_that_break_a_rule(
    client: TestClient, idp: FakeIdp, fest: Festival, body: dict[str, Any]
) -> None:
    """Every rule of the service answers 422."""
    register = fest.register()
    Caller(client, idp, fest.counter)(
        "POST", f"/cash-registers/{register.id}/counts", 422, json=body
    )


def test_upload_of_something_else_is_refused(
    client: TestClient, idp: FakeIdp, fest: Festival
) -> None:
    """A receipt is a picture or a PDF."""
    register = fest.register()
    call = Caller(client, idp, fest.counter)
    now = call(
        "POST",
        f"/cash-registers/{register.id}/expenses",
        201,
        json={"text": "Eis", "amount": "1"},
    )
    target = f"/cash-registers/{register.id}/expenses/{now['expenses'][0]['id']}/receipt"
    call("PUT", target, 422, files={"file": ("eis.pdf", b"nothing")})
    assert call("PUT", target, files={"file": ("eis.pdf", pdf_bytes())})["expenses"][0]["receipt"]
    assert call("DELETE", target)["expenses"][0]["receipt"] is None


def test_strangers_find_nothing(client: TestClient, idp: FakeIdp, fest: Festival) -> None:
    """A member who works at no register gets 404 everywhere and an empty own list."""
    register = fest.register()
    fest.count(register)
    call = Caller(client, idp, fest.helper)
    path = f"/cash-registers/{register.id}"

    assert call("GET", "/cash-registers") == []
    call("GET", f"/projects/{fest.project.id}/cash-registers", 404)
    call("GET", "/cash-choices", 403)
    for target in ("", "/sheet", "/events", f"/files/{uuid.uuid4()}"):
        call("GET", path + target, 404)
    call("POST", f"{path}/confirm", 404, json={"version": register.version})
    fest.db.expire_all()
    assert register.status == CashRegisterStatus.OPEN


def test_deleting_a_project_with_registers_needs_the_right(
    client: TestClient, idp: FakeIdp, fest: Festival
) -> None:
    """Whoever may only write projects does not get rid of the money of an event that way."""
    register = fest.register()
    writer = member_with(fest.db, fest.group, "Wilma Wort", READ, WRITE)
    path = f"/projects/{fest.project.id}"

    refused = Caller(client, idp, writer)("DELETE", path, status=403)
    assert "Kassen" in refused["detail"]["message"]

    both = member_with(fest.db, fest.group, "Berta Beides", READ, WRITE, CASH)
    # A person may, also once a register is closed; only an assistant may not (#1124)
    fest.count(register)
    assert fest.confirm(register)
    Caller(client, idp, both)("DELETE", path, status=204)
