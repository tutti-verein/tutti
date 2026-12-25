# SPDX-License-Identifier: AGPL-3.0-or-later
"""Replacing a whole object needs the version it is based on (#1111): an older one is 409, none is
422, and what does not belong to the content leaves the version alone."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, seen, use_fake_idp
from tests.factories import make_group, make_score_set
from tests.test_score_files import instrument_named, make_pdf
from tutti.api.errors import ApiError
from tutti.api.versions import lock_and_compare
from tutti.config import Settings
from tutti.models import Group, Role, ScoreSet

API = "/api/v1/g/beispiel"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Gives the group ``beispiel``."""
    return make_group(db_session, "beispiel")


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Gives a score set with purchase data."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.purchase_date = date(2026, 3, 1)
    score_set.purchase_cost = Decimal("89.90")
    db_session.commit()
    return score_set


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Lets the app verify the tokens of a fake IdP."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return idp


@pytest.fixture
def headers(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Gives the headers of an editor of the group."""
    api_member(db_session, group, Role.EDITOR)
    return bearer(idp.token())


def refuse_stale(
    client: TestClient, headers: dict[str, str], url: str, target: str, body: dict[str, Any]
) -> None:
    """Checks that a replacement without or with an outdated version changes nothing.

    :param client: Test client of the app.
    :param headers: Authorization header.
    :param url: Address that shows the object.
    :param target: Address the ``PUT`` goes to.
    :param body: Valid content without version.
    """
    before = client.get(url, headers=headers).json()
    assert client.put(target, headers=headers, json=body).status_code == 422
    stale = client.put(target, headers=headers, json={**body, "version": "0" * 16})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "version_conflict"
    assert client.get(url, headers=headers).json() == before


def test_a_score_set_and_its_lineup_are_replaced_with_the_version_only(
    client: TestClient, db_session: Session, headers: dict[str, str], score_set: ScoreSet
) -> None:
    """Fields and lineup share one version, so either save makes the other one outdated."""
    url = f"{API}/scores/{score_set.id}"
    horn = str(instrument_named(db_session, "Horn").id)
    fields = {"title": "Marsch", "composer": "Carl Teike"}
    lineup = {"lines": [{"instrument_id": horn, "parts": ["1", "2"]}]}
    refuse_stale(client, headers, url, url, fields)
    refuse_stale(client, headers, url, f"{url}/lineup", lineup)

    first = seen(client, url, headers)
    saved = client.put(url, headers=headers, json={**fields, **first})
    assert saved.status_code == 200, saved.text
    late = client.put(f"{url}/lineup", headers=headers, json={**lineup, **first})
    assert late.status_code == 409
    now = {"version": saved.json()["version"]}
    filled = client.put(f"{url}/lineup", headers=headers, json={**lineup, **now})
    assert filled.status_code == 200, filled.text
    assert client.put(url, headers=headers, json={**fields, **now}).status_code == 409


def test_files_and_comments_do_not_change_the_version_of_a_score_set(
    client: TestClient, headers: dict[str, str], score_set: ScoreSet
) -> None:
    """Nobody loses a file or a comment through a save of the fields."""
    url = f"{API}/scores/{score_set.id}"
    before = seen(client, url, headers)
    uploaded = client.post(
        f"{url}/files",
        headers=headers,
        data={"label": "Anhang"},
        files={"file": ("x.pdf", make_pdf(1), "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    commented = client.post(f"{url}/comments", headers=headers, json={"body": "Takt 12"})
    assert commented.status_code == 201, commented.text
    assert seen(client, url, headers) == before


def test_a_new_lineup_reaches_the_sync_with_the_new_version(
    client: TestClient, db_session: Session, headers: dict[str, str], score_set: ScoreSet
) -> None:
    """The offline app gets the version it has to send with its next change."""
    url = f"{API}/scores/{score_set.id}"
    full = client.get(f"{API}/sync", headers=headers).json()
    assert [each["version"] for each in full["score_sets"]] == [
        seen(client, url, headers)["version"]
    ]
    horn = str(instrument_named(db_session, "Horn").id)
    saved = client.put(
        f"{url}/lineup",
        headers=headers,
        json={"lines": [{"instrument_id": horn}], **seen(client, url, headers)},
    )
    delta = client.get(f"{API}/sync", headers=headers, params={"since": full["cursor"]}).json()
    assert [each["version"] for each in delta["score_sets"]] == [saved.json()["version"]]


def test_a_lineup_with_the_same_status_reaches_the_sync(
    client: TestClient, db_session: Session, headers: dict[str, str], score_set: ScoreSet
) -> None:
    """The lines alone give the score set a new number, its own row stays as it is."""
    url = f"{API}/scores/{score_set.id}"
    horn, tuba = (str(instrument_named(db_session, name).id) for name in ("Horn", "Tuba"))

    def save(*lines: dict[str, Any]) -> dict[str, Any]:
        """Replaces the lineup and gives the answer."""
        body = {"lines": list(lines), **seen(client, url, headers)}
        saved = client.put(f"{url}/lineup", headers=headers, json=body)
        assert saved.status_code == 200, saved.text
        return saved.json()

    first = save({"instrument_id": horn})
    cursor = client.get(f"{API}/sync", headers=headers).json()["cursor"]
    second = save({"instrument_id": horn}, {"instrument_id": tuba})
    assert first["status"] == second["status"]
    delta = client.get(f"{API}/sync", headers=headers, params={"since": cursor}).json()
    assert [each["version"] for each in delta["score_sets"]] == [second["version"]]


def test_an_object_deleted_before_the_lock_is_not_found(
    db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """Whoever waited for the lock and finds the object gone gets 404, not an error page."""
    other = make_score_set(db_session, group, "Walzer")
    db_session.commit()
    # As if another request had deleted it: this session does not hear of it
    gone = delete(ScoreSet).where(ScoreSet.id == other.id)
    db_session.execute(gone, execution_options={"synchronize_session": False})
    with pytest.raises(ApiError) as refused:
        lock_and_compare(db_session, [group.id], "0" * 16, lambda: other.archive_number or "")
    assert refused.value.status_code == 404


def test_the_version_tells_a_member_nothing_about_the_purchase(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, score_set: ScoreSet
) -> None:
    """Who may not see the price gets a version that does not depend on it."""
    api_member(db_session, group, Role.MEMBER, subject="sub-mitglied")
    api_member(db_session, group, Role.EDITOR, subject="sub-notenwart")
    member, editor = (bearer(idp.token(sub=sub)) for sub in ("sub-mitglied", "sub-notenwart"))
    url = f"{API}/scores/{score_set.id}"
    before = seen(client, url, member), seen(client, url, editor)
    score_set.purchase_cost = Decimal("12.00")
    db_session.commit()
    assert seen(client, url, member) == before[0]
    assert seen(client, url, editor) != before[1]
