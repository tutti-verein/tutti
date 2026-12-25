# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the task and decision routes of the committee below /api/v1/g/{slug}/committee (#597).

Creating at an item, the suggested due day, changing after closing, the lists with their filters,
the decision book with CSV, replacing, numbers and rights. Everything of a confidential item must
be missing for readers without ``ausschuss.vertraulich``. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_rubric,
)
from tests.race_helpers import delete_while_waiting
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    _meeting_with_items,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.models import CommitteeMeeting, CommitteeSeat, Group, MeetingStatus, Membership, User
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import add_section, close_meeting
from tutti.modules.ausschuss.tasks import TaskValues, create_task


def _close(db: Session, meeting: CommitteeMeeting) -> None:
    """Closes the minutes of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    """
    meeting.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, meeting, db.scalars(select(User)).first(), require_signatures=False)
    db.commit()


def test_create_a_task_with_member_seat_and_name_and_suggest_the_next_meeting(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Three kinds of people; without a due day the answer suggests the next meeting."""
    meeting, _first, _second, (item, _secret, _other) = _meeting_with_items(db_session, group)
    make_committee_meeting(db_session, group, date(2030, 6, 9))
    membership = db_session.scalars(select(Membership)).first()
    seat = CommitteeSeat(group_id=group.id, name="Kassier N.", function="Kassier")
    db_session.add(seat)
    db_session.commit()

    response = client.post(
        f"{BASE}/tasks",
        headers=maintainer,
        json={
            "item_id": str(item.id),
            "title": "Angebot einholen",
            "assignees": [
                {"membership_id": str(membership.id)},
                {"seat_id": str(seat.id), "tentative": True},
                {"name": "Ben Gast"},
            ],
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["due_on"], body["suggested_due"]) == ("open", None, "2030-06-09")
    assert body["meeting_id"] == str(meeting.id)
    assert sorted((a["label"], a["tentative"]) for a in body["assignees"]) == sorted(
        [
            (membership.user.display_name, False),
            ("Kassier (Kassier N.)", True),
            ("Ben Gast", False),
        ]
    )
    stored = client.get(f"{BASE}/tasks", headers=maintainer).json()["items"][0]
    assert stored["due_on"] is None


def test_a_person_is_exactly_one_of_member_seat_or_name(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Two ways at once or none are refused, a seat of another group is too."""
    _meeting, _a, _b, (item, _secret, _c) = _meeting_with_items(db_session, group)
    other = make_group(db_session, "nachbar")
    foreign = CommitteeSeat(group_id=other.id, name="Fremd")
    db_session.add(foreign)
    db_session.commit()
    path = f"{BASE}/tasks"

    for person in ({}, {"name": "A", "seat_id": str(foreign.id)}):
        response = client.post(
            path,
            headers=maintainer,
            json={"item_id": str(item.id), "title": "x", "assignees": [person]},
        )
        assert response.status_code == 422
    response = client.post(
        path,
        headers=maintainer,
        json={"item_id": str(item.id), "title": "x", "assignees": [{"seat_id": str(foreign.id)}]},
    )
    assert response.status_code == 422


def test_task_rights_and_confidential_items(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
    reader: dict[str, str],
) -> None:
    """Reading needs the module, writing the write right; confidential tasks are 404 and absent."""
    _meeting, _a, _b, (item, secret, _c) = _meeting_with_items(db_session, group)
    made = client.post(
        f"{BASE}/tasks",
        headers=maintainer,
        json={"item_id": str(secret.id), "title": "Geheimaufgabe"},
    ).json()
    client.post(
        f"{BASE}/tasks", headers=maintainer, json={"item_id": str(item.id), "title": "Offen"}
    )

    forbidden = client.post(
        f"{BASE}/tasks", headers=reader, json={"item_id": str(item.id), "title": "x"}
    )
    hidden_create = client.post(
        f"{BASE}/tasks", headers=writer, json={"item_id": str(secret.id), "title": "x"}
    )
    hidden_patch = client.patch(f"{BASE}/tasks/{made['id']}", headers=writer, json={"note": "x"})
    hidden_delete = client.delete(f"{BASE}/tasks/{made['id']}", headers=writer)

    assert forbidden.status_code == 403
    assert (hidden_create.status_code, hidden_patch.status_code, hidden_delete.status_code) == (
        404,
        404,
        404,
    )
    for headers, expected in (
        (writer, ["Offen"]),
        (reader, ["Offen"]),
        (maintainer, ["Geheimaufgabe", "Offen"]),
    ):
        titles = [t["title"] for t in client.get(f"{BASE}/tasks", headers=headers).json()["items"]]
        assert sorted(titles) == sorted(expected)


def test_task_after_closing_changes_status_due_note_and_people_but_not_the_title(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Closed minutes lock the title and deleting; ticking off sets completed_at."""
    meeting, _a, _b, (item, _secret, _c) = _meeting_with_items(db_session, group)
    task = client.post(
        f"{BASE}/tasks", headers=maintainer, json={"item_id": str(item.id), "title": "Angebot"}
    ).json()
    _close(db_session, meeting)
    path = f"{BASE}/tasks/{task['id']}"

    changed = client.patch(
        path,
        headers=maintainer,
        json={
            "status": "done",
            "due_on": "2030-07-01",
            "note": "erledigt",
            "assignees": [{"name": "Cora"}],
        },
    )
    retitle = client.patch(path, headers=maintainer, json={"title": "Anders"})
    emptied = client.patch(path, headers=maintainer, json={"status": None})
    deleted = client.delete(path, headers=maintainer)

    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert (body["status"], body["due_on"], body["note"], body["overdue"]) == (
        "done",
        "2030-07-01",
        "erledigt",
        False,
    )
    assert body["completed_at"] is not None
    assert [a["name"] for a in body["assignees"]] == ["Cora"]
    assert retitle.status_code == 409
    assert emptied.status_code == 422
    assert deleted.status_code == 409


def test_task_filters(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Status, overdue, person, name and meeting narrow the list."""
    first, _a, _b, (item, _secret, _c) = _meeting_with_items(db_session, group, date(2020, 1, 8))
    second = make_committee_meeting(db_session, group, date(2020, 2, 12))
    membership = db_session.scalars(select(Membership)).first()
    client.post(
        f"{BASE}/tasks",
        headers=maintainer,
        json={
            "item_id": str(item.id),
            "title": "Überfällig",
            "due_on": "2020-01-20",
            "assignees": [{"membership_id": str(membership.id)}],
        },
    )
    done = client.post(
        f"{BASE}/tasks",
        headers=maintainer,
        json={"item_id": str(item.id), "title": "Fertig", "assignees": [{"name": "Ben"}]},
    ).json()
    client.patch(f"{BASE}/tasks/{done['id']}", headers=maintainer, json={"status": "done"})

    def titles(query: str) -> list[str]:
        """Lists the titles for a query string."""
        found = client.get(f"{BASE}/tasks?{query}", headers=maintainer)
        assert found.status_code == 200, found.text
        return [t["title"] for t in found.json()["items"]]

    assert titles("status=done") == ["Fertig"]
    assert titles("overdue=true") == ["Überfällig"]
    assert titles(f"membership_id={membership.id}") == ["Überfällig"]
    assert titles("name=ben") == ["Fertig"]
    assert titles(f"meeting_id={first.id}") == ["Überfällig", "Fertig"]
    assert titles(f"meeting_id={second.id}") == []
    overdue = client.get(f"{BASE}/tasks?overdue=true", headers=maintainer).json()["items"][0]
    assert overdue["overdue"] is True


def test_decision_is_numbered_on_closing_and_listed_in_the_book(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """No number while the minutes are open; then `year-nnn`; search and filters."""
    meeting, _a, _b, (item, _secret, _other) = _meeting_with_items(
        db_session, group, date(2030, 5, 12)
    )
    rubric = make_rubric(db_session, group, "Finanzen")
    ruled = add_section(db_session, group, meeting, rubric_id=rubric.id)
    other = make_committee_item(db_session, group, ruled, "Kasse")
    created = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={
            "text": "Trommel kaufen",
            "votes_yes": 6,
            "votes_no": 1,
            "amount": "349.9",
            "condition": "erst nach einem zweiten Angebot",
        },
    )
    client.post(
        f"{BASE}/items/{other.id}/decisions", headers=maintainer, json={"text": "Kasse prüfen"}
    )

    assert created.status_code == 201, created.text
    assert created.json()["number"] is None
    assert created.json()["amount"] == "349.90"
    assert created.json()["rubric_name"] == "Vorstand"
    _close(db_session, meeting)

    book = client.get(f"{BASE}/decisions", headers=maintainer).json()["items"]
    assert [d["number"] for d in book] == ["2030-002", "2030-001"]
    for query, expected in (
        ("q=ZWEITEN", ["Trommel kaufen"]),
        ("year=2031", []),
        ("amount_min=300", ["Trommel kaufen"]),
        ("amount_max=300", []),
        (f"rubric_id={rubric.id}", ["Kasse prüfen"]),
        (f"meeting_id={meeting.id}&q=kasse", ["Kasse prüfen"]),
        (f"meeting_id={uuid.uuid4()}", []),
        ("numbered=true&q=kasse", ["Kasse prüfen"]),
    ):
        found = client.get(f"{BASE}/decisions?{query}", headers=maintainer)
        assert [d["text"] for d in found.json()["items"]] == expected, query
        file = client.get(f"{BASE}/decisions.csv?{query}", headers=maintainer).content.decode()
        shown = [text for text in ("Trommel kaufen", "Kasse prüfen") if text in file]
        assert shown == expected, query


def test_decision_csv_and_confidential(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """The CSV and the list leave out decisions of confidential items for a reader without right."""
    meeting, _a, _b, (item, secret, _c) = _meeting_with_items(db_session, group, date(2030, 5, 12))
    client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={"text": "Offen", "amount": "10"},
    )
    hidden = client.post(
        f"{BASE}/items/{secret.id}/decisions", headers=maintainer, json={"text": "Geheimbeschluss"}
    )
    refused = client.post(
        f"{BASE}/items/{secret.id}/decisions", headers=writer, json={"text": "Zugriff"}
    )
    _close(db_session, meeting)

    plain = client.get(f"{BASE}/decisions.csv", headers=writer)
    full = client.get(f"{BASE}/decisions.csv", headers=maintainer)
    listed = client.get(f"{BASE}/decisions", headers=writer).json()["items"]
    patched = client.patch(
        f"{BASE}/decisions/{hidden.json()['id']}", headers=writer, json={"replaces_ids": []}
    )

    assert refused.status_code == 404
    assert plain.status_code == 200
    assert plain.headers["content-type"].startswith("text/csv")
    assert "Geheimbeschluss" not in plain.content.decode("utf-8-sig")
    assert "Geheimbeschluss" in full.content.decode("utf-8-sig")
    assert "2030-001;12.05.2030" in plain.content.decode("utf-8-sig")
    assert [d["text"] for d in listed] == ["Offen"]
    assert patched.status_code == 404


def test_replacing_works_after_closing_and_both_point_at_each_other(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The new decision names the old ones; the old one names the new one; clearing works too."""
    meeting, _a, _b, (item, _secret, other) = _meeting_with_items(
        db_session, group, date(2030, 5, 12)
    )
    old = client.post(
        f"{BASE}/items/{item.id}/decisions", headers=maintainer, json={"text": "Gage 300"}
    ).json()
    _close(db_session, meeting)
    later = make_committee_meeting(db_session, group, date(2030, 6, 9))

    new_item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, later)
    )
    created = client.post(
        f"{BASE}/items/{new_item.id}/decisions",
        headers=maintainer,
        json={"text": "Gage 350", "replaces_ids": [old["id"]]},
    )

    assert created.status_code == 201, created.text
    new = created.json()
    assert [r["number"] for r in new["replaces"]] == ["2030-001"]
    listed = {
        d["id"]: d for d in client.get(f"{BASE}/decisions", headers=maintainer).json()["items"]
    }
    assert listed[old["id"]]["replaced_by"]["id"] == new["id"]
    circle = client.patch(
        f"{BASE}/decisions/{old['id']}", headers=maintainer, json={"replaces_ids": [new["id"]]}
    )
    cleared = client.patch(
        f"{BASE}/decisions/{new['id']}", headers=maintainer, json={"replaces_ids": []}
    )
    locked = client.patch(f"{BASE}/decisions/{old['id']}", headers=maintainer, json={"text": "x"})
    deleted = client.delete(f"{BASE}/decisions/{old['id']}", headers=maintainer)

    assert circle.status_code == 422
    assert [each["field"] for each in circle.json()["detail"]["errors"]] == ["replaces_ids"]
    assert cleared.status_code == 200 and cleared.json()["replaces"] == []
    assert locked.status_code == 409
    assert deleted.status_code == 409


def test_patching_replaces_keeps_links_to_confidential_decisions_and_numbered_ones_stay(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Without the right a PATCH of `replaces_ids` keeps a confidential link; numbered ones: 409."""
    meeting, _a, _b, (item, secret_item, _c) = _meeting_with_items(
        db_session, group, date(2030, 5, 12)
    )
    secret = client.post(
        f"{BASE}/items/{secret_item.id}/decisions", headers=maintainer, json={"text": "Gage"}
    ).json()
    _close(db_session, meeting)
    later = make_committee_meeting(db_session, group, date(2030, 6, 9))
    new_item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, later)
    )
    new = client.post(
        f"{BASE}/items/{new_item.id}/decisions",
        headers=maintainer,
        json={"text": "Gage neu", "replaces_ids": [secret["id"]]},
    ).json()

    cleared = client.patch(
        f"{BASE}/decisions/{new['id']}", headers=writer, json={"replaces_ids": []}
    )
    deleted = client.delete(f"{BASE}/decisions/{secret['id']}", headers=maintainer)

    assert cleared.status_code == 200 and cleared.json()["replaces"] == []
    assert deleted.status_code == 409
    listed = {
        d["id"]: d for d in client.get(f"{BASE}/decisions", headers=maintainer).json()["items"]
    }
    assert [r["id"] for r in listed[new["id"]]["replaces"]] == [secret["id"]]


def test_foreign_objects_are_404(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Items, tasks and decisions of another group are not found."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    meeting = make_committee_meeting(db_session, other)
    db_session.commit()
    _m, _a, _b, (item, _secret, _c) = _meeting_with_items(db_session, group)
    foreign = create_decision(db_session, other, meeting, DecisionValues(text="Fremd"))
    db_session.commit()

    assert (
        client.post(
            f"{BASE}/items/{foreign.id}/decisions", headers=maintainer, json={"text": "x"}
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"{BASE}/decisions/{foreign.id}", headers=maintainer, json={"text": "x"}
        ).status_code
        == 404
    )
    assert client.delete(f"{BASE}/decisions/{foreign.id}", headers=maintainer).status_code == 404
    assert (
        client.patch(
            f"{BASE}/tasks/{foreign.id}", headers=maintainer, json={"note": "x"}
        ).status_code
        == 404
    )
    unknown = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={"text": "x", "replaces_ids": [str(foreign.id)]},
    )
    assert unknown.status_code == 404


@pytest.mark.parametrize("what", ["tasks", "topics"])
@pytest.mark.parametrize("change", [{"title": "Neu"}, {"status": "done"}, None])
def test_what_was_deleted_a_moment_earlier_answers_404(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    what: str,
    change: dict[str, str] | None,
) -> None:
    """Changing or deleting it answers like for an entry that never was there (#1188)."""
    if what == "topics":
        row = make_committee_topic(db_session, group)
    else:
        meeting = make_committee_meeting(db_session, group)
        row = create_task(db_session, group, meeting, TaskValues(title="Halle buchen"))
        db_session.commit()
    path = f"{BASE}/{what}/{row.id}"
    delete_while_waiting(monkeypatch, row)

    if change is None:
        answer = client.delete(path, headers=maintainer)
    else:
        answer = client.patch(path, headers=maintainer, json=change)

    assert answer.status_code == 404, answer.text
