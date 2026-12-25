# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the topic store of the committee (#598): services, closing, suggestions, API.

A postponed item becomes a topic that is suggested for the next meeting; topics are taken onto
the agenda several at once; the course of a topic shows items, decisions and tasks without
anything confidential for readers without the right. Groups and names are invented.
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
    make_user,
)
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    TopicStatus,
)
from tutti.modules.ausschuss.agenda import carry_over
from tutti.modules.ausschuss.common import CommitteeError, MeetingLocked
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import defer_item, set_item_outcome
from tutti.modules.ausschuss.meetings import close_meeting, reopen_meeting
from tutti.modules.ausschuss.minutes import minutes
from tutti.modules.ausschuss.tasks import TaskValues, create_task
from tutti.modules.ausschuss.topic_planning import (
    SuggestionReason,
    suggestions,
    take_into_meeting,
    topic_history,
)
from tutti.modules.ausschuss.topics import (
    TopicValues,
    create_topic,
    delete_topic,
    list_topics,
    set_topic_status,
)


def _close(db: Session, meeting) -> None:  # noqa: ANN001
    """Closes the minutes of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    """
    meeting.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, meeting, make_user(db, "Anna Beispiel"), require_signatures=False)
    db.commit()


def test_deferred_item_becomes_a_topic_and_is_suggested_for_the_next_meeting(
    db_session: Session, group: Group
) -> None:
    """Acceptance: an item deferred in meeting A is suggested for meeting B, without doubling."""
    first = make_committee_meeting(db_session, group, date(2030, 5, 12))
    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, first), "Sommerfest"
    )
    topic = db_session.get(CommitteeTopic, defer_item(db_session, item).topic_id)
    second = make_committee_meeting(db_session, group, date(2030, 6, 9))
    db_session.commit()
    _close(db_session, first)

    found = suggestions(db_session, group, second, False)

    assert [(each.topic.id, each.reason) for each in found] == [
        (topic.id, SuggestionReason.DEFERRED)
    ]
    assert db_session.scalars(select(CommitteeTopic)).all() == [topic]
    assert topic.status == TopicStatus.DEFERRED
    snapshot = minutes(db_session, first, False)
    assert [entry["title"] for entry in snapshot["deferred_topics"]] == ["Sommerfest"]


def test_closing_settles_topics_without_a_second_one(db_session: Session, group: Group) -> None:
    """A deferred item with a topic keeps it; a done item finishes its topic; an open one waits."""
    meeting = make_committee_meeting(db_session, group, date(2030, 5, 12))
    section = make_committee_section(db_session, group, meeting)
    topics = [make_committee_topic(db_session, group, f"T{n}") for n in range(3)]
    items = take_into_meeting(
        db_session, group, meeting, [t.id for t in topics], can_confidential=True
    )
    # Outcomes set behind the services' back, as an import would
    items[0].outcome = ItemOutcome.DEFERRED
    items[1].outcome = ItemOutcome.DONE
    unlinked = make_committee_item(db_session, group, section, "Ohne Thema")
    unlinked.outcome = ItemOutcome.DEFERRED
    db_session.commit()

    _close(db_session, meeting)

    assert [t.status for t in topics] == [
        TopicStatus.DEFERRED,
        TopicStatus.DONE,
        TopicStatus.SCHEDULED,
    ]
    created = db_session.get(CommitteeItem, unlinked.id).topic_id
    assert db_session.get(CommitteeTopic, created).status == TopicStatus.DEFERRED
    assert len(db_session.scalars(select(CommitteeTopic)).all()) == 4


def test_reclosing_an_old_meeting_keeps_what_a_later_one_settled(
    db_session: Session, group: Group
) -> None:
    """Deferred in A, done in B: reopening and closing A again leaves the topic ``done``."""
    first = make_committee_meeting(db_session, group, date(2030, 5, 12))
    item = make_committee_item(
        db_session, group, make_committee_section(db_session, group, first), "Sommerfest"
    )
    topic = db_session.get(CommitteeTopic, defer_item(db_session, item).topic_id)
    second = make_committee_meeting(db_session, group, date(2030, 6, 9))
    db_session.commit()
    _close(db_session, first)
    [later] = take_into_meeting(db_session, group, second, [topic.id], can_confidential=True)
    set_item_outcome(db_session, later, ItemOutcome.DONE, None)
    db_session.commit()
    _close(db_session, second)
    assert topic.status == TopicStatus.DONE

    reopen_meeting(db_session, first, "Korrektur")
    db_session.commit()
    _close(db_session, first)

    assert db_session.get(CommitteeTopic, topic.id).status == TopicStatus.DONE


def test_a_carried_over_item_does_not_block_its_topic(db_session: Session, group: Group) -> None:
    """The origin stays ``open`` in closed minutes; closing the later meeting still settles."""
    first = make_committee_meeting(db_session, group, date(2030, 5, 12))
    topic = make_committee_topic(db_session, group, "Ausflug")
    [origin] = take_into_meeting(db_session, group, first, [topic.id], can_confidential=True)
    second = make_committee_meeting(db_session, group, date(2030, 6, 9))
    db_session.commit()
    _close(db_session, first)
    [carried] = carry_over(db_session, group, second, [origin.id], can_confidential=True)
    # Outcome set behind the services' back, as an import would
    carried.outcome = ItemOutcome.DONE
    db_session.commit()
    assert origin.outcome == ItemOutcome.OPEN

    _close(db_session, second)

    assert db_session.get(CommitteeTopic, topic.id).status == TopicStatus.DONE


def test_a_cancelled_meeting_does_not_hold_back_closing_and_is_left_out_of_the_course(
    db_session: Session, group: Group
) -> None:
    """An item in a cancelled later meeting neither blocks settling nor shows in the course."""
    first = make_committee_meeting(db_session, group, date(2030, 5, 12))
    topic = make_committee_topic(db_session, group, "Ausflug")
    [item] = take_into_meeting(db_session, group, first, [topic.id], can_confidential=True)
    cancelled = make_committee_meeting(db_session, group, date(2030, 6, 9))
    later = make_committee_item(
        db_session, group, make_committee_section(db_session, group, cancelled), "Nochmal"
    )
    later.topic_id = topic.id
    cancelled.status = MeetingStatus.CANCELLED
    item.outcome = ItemOutcome.DONE
    db_session.commit()

    _close(db_session, first)

    assert db_session.get(CommitteeTopic, topic.id).status == TopicStatus.DONE
    days = [entry.meeting.day for entry in topic_history(db_session, topic, True)]
    assert days == [date(2030, 5, 12)]


def test_suggestions_put_wanted_first_and_skip_later_months(
    db_session: Session, group: Group
) -> None:
    """Wanted for the day, then the month, then the longest waiting; a later month is held back."""
    meeting = make_committee_meeting(db_session, group, date(2030, 9, 15))

    def new(title: str, wanted: date | None = None) -> CommitteeTopic:
        topic = create_topic(db_session, group, TopicValues(title=title, wanted_for=wanted))
        db_session.commit()
        return topic

    month = new("Monat", date(2030, 9, 1))
    exact = new("Tag", date(2030, 9, 15))
    later = new("Später", date(2030, 10, 1))
    plain = new("Ohne Wunsch")
    waiting = new("Zurückgestellt")
    waiting.status = TopicStatus.DEFERRED
    db_session.commit()

    found = suggestions(db_session, group, meeting, False)

    assert [(e.topic.title, e.reason.value) for e in found] == [
        ("Tag", "wanted"),
        ("Monat", "wanted"),
        ("Zurückgestellt", "deferred"),
        ("Ohne Wunsch", "open"),
    ]
    assert later not in [e.topic for e in found] and month and exact and plain


def test_take_several_topics_into_sections_of_their_rubric(
    db_session: Session, group: Group
) -> None:
    """Rubric topics land in their section, others in `Sonstiges`; status and rules hold."""
    meeting = make_committee_meeting(db_session, group, date(2030, 5, 12))
    rubric = make_rubric(db_session, group, "Finanzen")
    with_rubric = create_topic(db_session, group, TopicValues(title="Budget", rubric_id=rubric.id))
    without = make_committee_topic(db_session, group, "Verschiedenes")
    again = make_committee_topic(db_session, group, "Noch eins")
    db_session.commit()

    items = take_into_meeting(
        db_session, group, meeting, [with_rubric.id, without.id, again.id], can_confidential=False
    )

    names = {i.id: db_session.get(CommitteeSection, i.section_id).name for i in items}
    assert [names[i.id] for i in items] == ["Finanzen", "Sonstiges", "Sonstiges"]
    assert {t.status for t in (with_rubric, without, again)} == {TopicStatus.SCHEDULED}
    with pytest.raises(CommitteeError):
        take_into_meeting(db_session, group, meeting, [without.id], can_confidential=False)
    with pytest.raises(CommitteeError):
        take_into_meeting(db_session, group, meeting, [], can_confidential=False)
    done = make_committee_meeting(db_session, group, date(2030, 4, 1))
    done.status = MeetingStatus.REVIEW
    db_session.commit()
    fresh = make_committee_topic(db_session, group, "Neu")
    with pytest.raises(CommitteeError):
        take_into_meeting(db_session, group, done, [fresh.id], can_confidential=False)
    done.status = MeetingStatus.FINAL
    with pytest.raises(MeetingLocked):
        take_into_meeting(db_session, group, done, [fresh.id], can_confidential=False)


def test_history_lists_items_decisions_and_tasks_newest_first_without_confidential(
    db_session: Session, group: Group
) -> None:
    """Course of a topic over two meetings; a confidential item is missing without the right."""
    topic = make_committee_topic(db_session, group, "Sommerfest")
    old = make_committee_meeting(db_session, group, date(2030, 3, 3))
    new = make_committee_meeting(db_session, group, date(2030, 5, 5))
    [first] = take_into_meeting(db_session, group, old, [topic.id], can_confidential=False)
    set_item_outcome(db_session, first, ItemOutcome.DEFERRED, None)
    [second] = take_into_meeting(db_session, group, new, [topic.id], can_confidential=False)
    secret = make_committee_item(
        db_session,
        group,
        make_committee_section(db_session, group, new, "Geheim"),
        "Intern",
        confidential=True,
    )
    secret.topic_id = topic.id
    create_decision(db_session, group, new, DecisionValues(text="Beschlossen", item_id=second.id))
    create_task(db_session, group, new, TaskValues(title="Anfragen", item_id=second.id))
    create_decision(db_session, group, new, DecisionValues(text="Heimlich", item_id=secret.id))
    db_session.commit()

    full = topic_history(db_session, topic, True)
    limited = topic_history(db_session, topic, False)

    assert [e.meeting.day for e in full] == [date(2030, 5, 5), date(2030, 5, 5), date(2030, 3, 3)]
    assert [e.meeting.day for e in limited] == [date(2030, 5, 5), date(2030, 3, 3)]
    assert [d.text for e in limited for d in e.decisions] == ["Beschlossen"]
    assert [t.title for t in limited[0].tasks] == ["Anfragen"]


def test_list_filters_by_status_rubric_and_month(db_session: Session, group: Group) -> None:
    """Without a status the list shows what is not done; confidential topics need the right."""
    rubric = make_rubric(db_session, group, "Musik")
    a = create_topic(
        db_session, group, TopicValues(title="A", rubric_id=rubric.id, wanted_for=date(2030, 9, 1))
    )
    b = create_topic(db_session, group, TopicValues(title="B", confidential=True))
    done = make_committee_topic(db_session, group, "C")
    done.status = TopicStatus.DONE
    db_session.commit()

    assert [t.id for t in list_topics(db_session, group, False)] == [a.id]
    assert {t.id for t in list_topics(db_session, group, True)} == {a.id, b.id}
    assert [t.id for t in list_topics(db_session, group, True, rubric_id=rubric.id)] == [a.id]
    assert [t.id for t in list_topics(db_session, group, True, wanted_month=date(2030, 9, 20))] == [
        a.id
    ]
    assert [t.id for t in list_topics(db_session, group, True, statuses=(TopicStatus.DONE,))] == [
        done.id
    ]


# --- API -------------------------------------------------------------------------------------


def test_topic_api_crud_and_submitter(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Create notes the caller, patch changes only what is sent, delete keeps the item."""
    created = client.post(
        f"{BASE}/topics", headers=writer, json={"title": "Ausflug", "wanted_for": "2030-09-01"}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "requested"
    assert body["requested_by"]["membership_id"] is not None
    path = f"{BASE}/topics/{body['id']}"

    patched = client.patch(path, headers=writer, json={"description": "Bus mieten"})
    assert patched.json()["title"] == "Ausflug"
    assert patched.json()["requested_by"] == body["requested_by"]
    assert client.patch(path, headers=writer, json={"title": None}).status_code == 422
    assert client.patch(path, headers=writer, json={"status": "deferred"}).status_code == 422
    assert client.patch(path, headers=writer, json={"status": "done"}).json()["status"] == "done"
    assert client.get(f"{BASE}/topics", headers=writer).json()["items"] == []
    assert (
        client.get(f"{BASE}/topics?status=done", headers=writer).json()["items"][0]["id"]
        == body["id"]
    )
    assert client.get(f"{BASE}/topics?wanted_month=2030-09&status=done", headers=writer).json()[
        "items"
    ]
    assert client.get(f"{BASE}/topics?wanted_month=2030-13", headers=writer).status_code == 422
    other_rubric = f"{BASE}/topics?status=done&rubric_id={uuid.uuid4()}"
    assert client.get(other_rubric, headers=writer).json()["items"] == []

    assert client.delete(path, headers=writer).status_code == 204
    assert client.get(path, headers=writer).status_code == 404


def test_a_scheduled_topic_cannot_be_set_by_hand(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A topic on an agenda answers 409 for `requested` and `done`; the tick shows only before."""
    meeting = make_committee_meeting(db_session, group, date(2030, 9, 15))
    topic = make_committee_topic(db_session, group, "Eingeplant")
    take_into_meeting(db_session, group, meeting, [topic.id], can_confidential=True)
    db_session.commit()
    path = f"{BASE}/topics/{topic.id}"

    for status in ("requested", "done"):
        assert client.patch(path, headers=writer, json={"status": status}).status_code == 409
    assert db_session.get(CommitteeTopic, topic.id).status == TopicStatus.SCHEDULED
    with pytest.raises(CommitteeError):
        set_topic_status(db_session, topic, TopicStatus.DONE)


def test_topic_api_rights_confidential_and_foreign_group(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
    reader: dict[str, str],
) -> None:
    """Reading needs the module, writing the write right; confidential ones are 404 or 403."""
    secret = client.post(
        f"{BASE}/topics", headers=maintainer, json={"title": "Personal", "confidential": True}
    ).json()
    open_topic = client.post(f"{BASE}/topics", headers=maintainer, json={"title": "Offen"}).json()
    other = make_group(db_session, "nachbar")
    foreign = make_committee_topic(db_session, other, "Fremd")

    assert client.post(f"{BASE}/topics", headers=reader, json={"title": "x"}).status_code == 403
    assert (
        client.post(
            f"{BASE}/topics", headers=writer, json={"title": "x", "confidential": True}
        ).status_code
        == 403
    )
    assert [t["title"] for t in client.get(f"{BASE}/topics", headers=writer).json()["items"]] == [
        "Offen"
    ]
    assert len(client.get(f"{BASE}/topics", headers=maintainer).json()["items"]) == 2
    assert client.get(f"{BASE}/topics/{secret['id']}", headers=reader).status_code == 404
    assert client.patch(f"{BASE}/topics/{secret['id']}", headers=writer, json={}).status_code == 404
    assert client.delete(f"{BASE}/topics/{secret['id']}", headers=writer).status_code == 404
    assert client.get(f"{BASE}/topics/{foreign.id}", headers=maintainer).status_code == 404
    assert client.get(f"{BASE}/topics/{open_topic['id']}", headers=reader).status_code == 200
    assert (
        client.post(
            f"{BASE}/topics", headers=maintainer, json={"title": "x", "rubric_id": str(foreign.id)}
        ).status_code
        == 404
    )


def test_topic_api_suggestions_take_in_and_history(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Suggest, take several in at once, then read the course; errors map to 404 and 422."""
    meeting = make_committee_meeting(db_session, group, date(2030, 9, 15))
    secret = client.post(
        f"{BASE}/topics", headers=maintainer, json={"title": "Geheim", "confidential": True}
    ).json()
    wanted = client.post(
        f"{BASE}/topics", headers=maintainer, json={"title": "Wunsch", "wanted_for": "2030-09-01"}
    ).json()
    plain = client.post(f"{BASE}/topics", headers=maintainer, json={"title": "Alt"}).json()
    suggest = f"{BASE}/meetings/{meeting.id}/topic-suggestions"

    assert [(s["title"], s["reason"]) for s in client.get(suggest, headers=writer).json()] == [
        ("Wunsch", "wanted"),
        ("Alt", "open"),
    ]
    assert len(client.get(suggest, headers=maintainer).json()) == 3

    path = f"{BASE}/meetings/{meeting.id}/topics"
    assert client.post(path, headers=writer, json={"topic_ids": [secret["id"]]}).status_code == 404
    assert client.post(path, headers=writer, json={"topic_ids": []}).status_code == 422
    response = client.post(path, headers=writer, json={"topic_ids": [plain["id"], wanted["id"]]})
    assert response.status_code == 201, response.text
    assert [i["title"] for i in response.json()] == ["Alt", "Wunsch"]
    assert all(i["topic_id"] for i in response.json())
    assert client.post(path, headers=writer, json={"topic_ids": [wanted["id"]]}).status_code == 409

    detail = client.get(f"{BASE}/topics/{wanted['id']}", headers=writer).json()
    assert detail["status"] == "scheduled"
    assert [h["item_title"] for h in detail["history"]] == ["Wunsch"]


def test_topic_routes_answer_404_when_the_module_is_off(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A group without the committee module answers 404 for every topic route."""
    group.enabled_modules = [m for m in group.enabled_modules if m != "ausschuss"]
    db_session.commit()

    assert client.get(f"{BASE}/topics", headers=maintainer).status_code == 404
    assert client.post(f"{BASE}/topics", headers=maintainer, json={"title": "x"}).status_code == 404


def _closed_with_wished_topics(
    db: Session, group: Group
) -> tuple[CommitteeMeeting, CommitteeTopic]:
    """Closes a meeting with three wished topics and changes two of them afterwards (#795).

    :param db: Database session.
    :param group: The group.
    :return: The closed meeting and the topic flagged confidential after closing.
    """
    meeting = make_committee_meeting(db, group, date(2030, 5, 12))
    secret = create_topic(db, group, TopicValues(title="Später vertraulich"))
    gone = create_topic(db, group, TopicValues(title="Später gelöscht"))
    create_topic(db, group, TopicValues(title="Bleibt öffentlich"))
    db.commit()
    _close(db, meeting)
    secret.confidential = True
    delete_topic(db, gone)
    db.commit()
    return meeting, secret


def test_minutes_api_follows_the_topics_as_they_are_now(
    client: TestClient,
    db_session: Session,
    group: Group,
    reader: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """Topics deleted or flagged confidential after closing leave the minutes (#795).

    Without the right both are missing; with it only the deleted one. The snapshot with its
    checksum stays as stored.
    """
    meeting, _secret = _closed_with_wished_topics(db_session, group)
    stored = dict(meeting.snapshot)
    path = f"{BASE}/meetings/{meeting.id}/minutes"

    seen = client.get(path, headers=reader).json()["wanted_topics"]
    allowed = client.get(path, headers=maintainer).json()["wanted_topics"]

    assert [each["title"] for each in seen] == ["Bleibt öffentlich"]
    assert sorted(each["title"] for each in allowed) == ["Bleibt öffentlich", "Später vertraulich"]
    db_session.refresh(meeting)
    assert meeting.snapshot == stored


def test_version_minutes_api_follows_the_topics_as_they_are_now(
    client: TestClient,
    db_session: Session,
    group: Group,
    reader: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """An earlier version of reopened minutes is filtered like the current ones (#795)."""
    meeting, _secret = _closed_with_wished_topics(db_session, group)
    reopen_meeting(db_session, meeting, "Korrektur")
    db_session.commit()
    version = client.get(f"{BASE}/meetings/{meeting.id}/versions", headers=maintainer).json()[0]
    path = f"{BASE}/meetings/{meeting.id}/versions/{version['id']}/minutes"

    seen = client.get(path, headers=reader).json()["wanted_topics"]
    allowed = client.get(path, headers=maintainer).json()["wanted_topics"]

    assert [each["title"] for each in seen] == ["Bleibt öffentlich"]
    assert sorted(each["title"] for each in allowed) == ["Bleibt öffentlich", "Später vertraulich"]


def test_minutes_api_ignores_topic_ids_of_another_group(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
) -> None:
    """A topic id of another group in the snapshot never shows in the minutes (#795)."""
    meeting, _secret = _closed_with_wished_topics(db_session, group)
    other_group = make_group(db_session, "fremd-795", "Fremd")
    foreign = create_topic(db_session, other_group, TopicValues(title="Fremdes Thema"))
    db_session.commit()
    snapshot = dict(meeting.snapshot)
    snapshot["wanted_topics"] = [
        *snapshot["wanted_topics"],
        {"id": str(foreign.id), "title": foreign.title, "confidential": False},
    ]
    meeting.snapshot = snapshot
    db_session.commit()

    titles = [
        each["title"]
        for each in client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()[
            "wanted_topics"
        ]
    ]

    assert "Fremdes Thema" not in titles
    assert "Bleibt öffentlich" in titles
