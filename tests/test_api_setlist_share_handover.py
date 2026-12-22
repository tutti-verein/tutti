# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F401, F811
"""Tests of the public link of a setlist and the return of a handover in the API (#925).

Both come from functions the web pages call too (``grant_share``/``revoke_share`` and
``return_handover``), so the tests check what the API adds: the answers and codes, the rights and
that a foreign group's objects stay out of reach.
"""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import make_group, make_score_set, make_setlist
from tests.test_api_noten import BASE, auth, editor, group, idp, member
from tests.test_loan_slip import SCORE_KIND, put_loan
from tutti.clock import today
from tutti.models import Group, Loan, User
from tutti.models.base import utc_now

# --- Public link of a setlist ----------------------------------------------------------------


def test_editor_creates_reads_and_revokes_the_link(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """A link has an address, replaces the earlier one and can be revoked."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    headers = auth(idp, editor)
    path = f"{BASE}/setlists/{setlist.id}/share"

    before = client.get(path, headers=headers)
    first = client.put(path, json={"show_recordings": True}, headers=headers)
    second = client.put(path, json={"expires_on": "2099-01-31"}, headers=headers)
    revoked = client.delete(path, headers=headers)
    after = client.get(path, headers=headers)

    assert before.json() == {
        "active": False,
        "url": None,
        "expires_at": None,
        "show_recordings": False,
    }
    assert first.status_code == 200
    assert first.json()["active"] is True
    assert first.json()["url"].startswith("http") and "/s/" in first.json()["url"]
    assert first.json()["show_recordings"] is True
    assert second.json()["url"] != first.json()["url"]
    assert second.json()["expires_at"].startswith("2099-01-31")
    assert second.json()["show_recordings"] is False
    assert revoked.status_code == 204
    assert after.json()["active"] is False


def test_the_link_works_on_the_public_page_until_it_is_revoked(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The address of the API is the one the public page answers on."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    headers = auth(idp, editor)
    path = f"{BASE}/setlists/{setlist.id}/share"
    url = client.put(path, json={}, headers=headers).json()["url"]
    public = "/s/" + url.rsplit("/s/", 1)[1]

    shown = client.get(public)
    client.delete(path, headers=headers)
    gone = client.get(public)

    assert shown.status_code == 200
    assert gone.status_code == 404


def test_a_plain_member_may_not_touch_the_link(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User
) -> None:
    """The link is a secret of those who share: reading, creating and revoking need the right."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    headers = auth(idp, member)
    path = f"{BASE}/setlists/{setlist.id}/share"

    assert client.get(path, headers=headers).status_code == 403
    assert client.put(path, json={}, headers=headers).status_code == 403
    assert client.delete(path, headers=headers).status_code == 403


# --- Handover --------------------------------------------------------------------------------


def three_loans(db: Session, group: Group) -> list[Loan]:
    """Lends three score sets to the same person on the same day, one handover.

    :param db: Database session of the test.
    :param group: Group that lends.
    :return: The loans in the order they were made.
    """
    return [
        put_loan(db, group, make_score_set(db, group, f"Marsch {number}").id)
        for number in (1, 2, 3)
    ]


def test_handover_lists_what_is_out_and_takes_back_the_chosen(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """Two of three objects come back with their own state; the third stays out."""
    loans = three_loans(db_session, group)
    headers = auth(idp, editor)
    path = f"{BASE}/loans/{loans[0].id}/handover"

    listed = client.get(path, headers=headers)
    taken = client.post(
        path,
        json={
            "note": "Beim Chor",
            "lines": [
                {"loan_id": str(loans[0].id), "condition": "good"},
                {"loan_id": str(loans[1].id), "condition": "needs_repair"},
            ],
        },
        headers=headers,
    )
    still = client.get(path, headers=headers)

    assert [item["id"] for item in listed.json()] == [str(loan.id) for loan in loans]
    assert taken.status_code == 200
    assert [(item["id"], item["condition_in"]) for item in taken.json()] == [
        (str(loans[0].id), "good"),
        (str(loans[1].id), "needs_repair"),
    ]
    assert all(item["returned_on"] == today().isoformat() for item in taken.json())
    assert [item["id"] for item in still.json()] == [str(loans[2].id)]


def test_a_return_without_an_open_line_is_422_and_changes_nothing(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """Lines that name no open loan of the handover are ignored; none left is an error."""
    loans = three_loans(db_session, group)
    stranger = put_loan(db_session, group, make_score_set(db_session, group, "Fremd").id, name="Y")
    headers = auth(idp, editor)
    path = f"{BASE}/loans/{loans[0].id}/handover"

    response = client.post(path, json={"lines": [{"loan_id": str(stranger.id)}]}, headers=headers)
    empty = client.post(path, json={"lines": []}, headers=headers)

    assert response.status_code == 422
    assert empty.status_code == 422
    db_session.expire_all()
    assert all(loan.returned_on is None for loan in [*loans, stranger])


def test_a_loan_of_another_group_is_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The handover of another group's loan does not exist for this member."""
    other = make_group(db_session, "fremd", "Fremd")
    foreign = put_loan(db_session, other, make_score_set(db_session, other, "Marsch").id)
    headers = auth(idp, editor)
    path = f"{BASE}/loans/{foreign.id}/handover"

    assert client.get(path, headers=headers).status_code == 404
    assert (
        client.post(path, json={"lines": [{"loan_id": str(foreign.id)}]}, headers=headers)
    ).status_code == 404


def test_an_expired_link_counts_as_none(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The public page answers 404 for it, so the API does not call it active."""
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    headers = auth(idp, editor)
    path = f"{BASE}/setlists/{setlist.id}/share"
    client.put(path, json={}, headers=headers)
    setlist.share_expires_at = utc_now() - timedelta(days=1)
    db_session.commit()

    shown = client.get(path, headers=headers).json()

    assert shown == {"active": False, "url": None, "expires_at": None, "show_recordings": False}


def test_a_refused_line_takes_nothing_back(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """One refused return leaves the valid line open too: all or nothing."""
    loans = three_loans(db_session, group)
    headers = auth(idp, editor)
    path = f"{BASE}/loans/{loans[0].id}/handover"

    response = client.post(
        path,
        json={
            "lines": [
                {"loan_id": str(loans[0].id)},
                # More units than a single score set has
                {"loan_id": str(loans[1].id), "quantity": 5},
            ]
        },
        headers=headers,
    )

    assert response.status_code == 422
    db_session.expire_all()
    assert all(loan.returned_on is None for loan in loans)
