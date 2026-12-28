# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the offline sync of the committee, GET /api/v1/g/{slug}/committee/sync (#601).

Covers the full sync with pages, deltas after changes and deletions, the change numbers and
deletion records the mapper events of ``tutti.modules.ausschuss.events`` give, expired and damaged
cursors, the purge of old deletion records, closed minutes as a whole and the rights of callers.
Confidential objects never travel, not even to a caller with ``ausschuss.vertraulich``; an item
that becomes confidential comes as a deletion, one that becomes public again as a change. Changes
go through the services, as the routes make them. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import copy
import json
import uuid
from dataclasses import replace
from datetime import date, time, timedelta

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
    make_project,
)
from tests.helpers import count_queries
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    _limited,
    _meeting_with_items,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.change_sync import CHANGES_RETENTION, Cursor
from tutti.config import Settings
from tutti.models import (
    CommitteeAttendance,
    CommitteeMeeting,
    CommitteeSeat,
    CommitteeSyncDeletion,
    CommitteeTopic,
    Group,
    MeetingStatus,
    Membership,
    RolePermission,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.appointments import AppointmentValues, create_appointment
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision, update_decision
from tutti.modules.ausschuss.documents import add_link, delete_document
from tutti.modules.ausschuss.items import ItemValues, delete_item, update_item
from tutti.modules.ausschuss.meetings import add_section, close_meeting
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, snapshot_checksum
from tutti.modules.ausschuss.sync import purge_deleted
from tutti.modules.ausschuss.tasks import (
    AssigneeValues,
    TaskValues,
    create_task,
    delete_task,
    update_task,
)
from tutti.modules.ausschuss.topics import TopicValues, update_topic
from tutti.modules.organisation.service import MilestoneValues, create_milestone

URL = "/api/v1/g/beispiel/committee/sync"
DAY = date(2030, 5, 12)
KEYS = ("meetings", "topics", "items", "decisions", "tasks", "documents", "appointments")
# The key of the answer for each kind of a deletion record
LISTS = {
    "meeting": "meetings",
    "topic": "topics",
    "item": "items",
    "decision": "decisions",
    "task": "tasks",
    "document": "documents",
    "appointment": "appointments",
}


def pull(client: TestClient, headers: dict[str, str], since: str | None = None, **params) -> dict:
    """Calls the sync endpoint and expects 200.

    :param client: Test client.
    :param headers: Token header.
    :param since: Cursor or ``None`` for a full sync.
    :param params: Further query parameters.
    :return: The JSON answer.
    """
    query = {**params, **({"since": since} if since else {})}
    response = client.get(URL, headers=headers, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def settle(client: TestClient, headers: dict[str, str]) -> str:
    """Runs a full sync to its end and returns the cursor for deltas.

    :param client: Test client.
    :param headers: Token header.
    :return: Cursor after the last page.
    """
    body = pull(client, headers)
    while body["has_more"]:
        body = pull(client, headers, body["cursor"])
    return body["cursor"]


def ids(body: dict, key: str) -> set[str]:
    """Collects the ids of one list of an answer.

    :param body: JSON answer.
    :param key: Name of the list, e.g. ``tasks``.
    :return: Ids as text.
    """
    return {entry["id"] for entry in body[key]}


def deleted_of(body: dict) -> set[tuple[str, str]]:
    """Collects the deletions of an answer.

    :param body: JSON answer.
    :return: Pairs of kind and id as text.
    """
    return {(entry["kind"], entry["id"]) for entry in body["deleted"]}


def expect_expired(client: TestClient, headers: dict[str, str], since: str) -> None:
    """Expects 410 with the code that makes the app sync in full.

    :param client: Test client.
    :param headers: Token header.
    :param since: The cursor to send.
    """
    response = client.get(URL, headers=headers, params={"since": since})
    assert response.status_code == 410, response.text
    assert response.json()["detail"]["code"] == "cursor_expired"


def close(db: Session, meeting) -> None:  # noqa: ANN001
    """Closes the minutes of a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    """
    meeting.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, meeting, db.scalars(select(User)).first(), require_signatures=False)
    db.commit()


def a_world(db: Session, group: Group) -> dict:
    """Makes a meeting with public and confidential content of every kind.

    :param db: Database session.
    :param group: The group.
    :return: The objects by name; the ``secret_*`` ones hang at the confidential item.
    """
    meeting, first, second, (item, secret, other) = _meeting_with_items(db, group)
    decision = create_decision(
        db, group, meeting, DecisionValues(text="Wir kaufen", item_id=item.id)
    )
    secret_decision = create_decision(
        db, group, meeting, DecisionValues(text="Kündigung", item_id=secret.id)
    )
    task = create_task(db, group, meeting, TaskValues(title="Angebot", item_id=item.id))
    secret_task = create_task(db, group, meeting, TaskValues(title="Brief", item_id=secret.id))
    document = add_link(db, meeting, "https://example.org/liste", item=item, title="Liste")
    secret_document = add_link(db, meeting, "https://example.org/geheim", item=secret)
    topic = make_committee_topic(db, group, "Jugendkonzert")
    secret_topic = make_committee_topic(db, group, "Personalplanung", confidential=True)
    appointment = create_appointment(
        db, group, AppointmentValues(title="Sommerfest", starts_on=date(2030, 7, 6))
    )
    db.commit()
    return {
        "meeting": meeting,
        "item": item,
        "secret": secret,
        "other": other,
        "decision": decision,
        "secret_decision": secret_decision,
        "task": task,
        "secret_task": secret_task,
        "document": document,
        "secret_document": secret_document,
        "topic": topic,
        "secret_topic": secret_topic,
        "appointment": appointment,
    }


def test_full_sync_lists_every_kind_in_pages_parents_first(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Pages of two list every kind once, parents (meeting, topic, item) before their contents."""
    world = a_world(db_session, group)

    seen: dict[str, list[str]] = {key: [] for key in KEYS}
    order: list[str] = []
    body = pull(client, writer, limit=2)
    pages = 1
    while True:
        assert body["full"] is True
        assert body["deleted"] == []
        for key in KEYS:
            seen[key] += [entry["id"] for entry in body[key]]
            order += [key] * len(body[key])
        if not body["has_more"]:
            break
        body = pull(client, writer, body["cursor"], limit=2)
        pages += 1

    assert pages == 4
    assert seen["meetings"] == [str(world["meeting"].id)]
    assert set(seen["items"]) == {str(world["item"].id), str(world["other"].id)}
    assert seen["decisions"] == [str(world["decision"].id)]
    assert seen["tasks"] == [str(world["task"].id)]
    assert seen["documents"] == [str(world["document"].id)]
    assert seen["topics"] == [str(world["topic"].id)]
    assert seen["appointments"] == [str(world["appointment"].id)]
    assert order == sorted(order, key=KEYS.index)
    assert all(len(set(found)) == len(found) for found in seen.values())
    assert body["cursor"]
    assert pull(client, writer, body["cursor"])["full"] is False


def test_objects_come_as_rows_with_what_the_app_needs(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Sections, attendance, people of a task, the item's meeting and a link without a file."""
    world = a_world(db_session, group)
    membership = db_session.scalars(select(Membership)).first()
    seat = CommitteeSeat(group_id=group.id, name="Kassier N.", function="Kassier")
    db_session.add(seat)
    db_session.flush()
    db_session.add(
        CommitteeAttendance(
            group_id=group.id, meeting_id=world["meeting"].id, membership_id=membership.id
        )
    )
    create_task(
        db_session,
        group,
        world["meeting"],
        TaskValues(
            title="Kasse prüfen",
            item_id=world["other"].id,
            assignees=(
                AssigneeValues(seat_id=seat.id, tentative=True),
                AssigneeValues(person=Person(name="Ben Gast")),
            ),
        ),
    )
    db_session.commit()

    body = pull(client, maintainer)

    meeting = body["meetings"][0]
    assert [section["name"] for section in meeting["sections"]] == ["Vorstand", "Finanzen"]
    assert [entry["display_name"] for entry in meeting["attendance"]] == ["Api User"]
    assert meeting["status"] == "planned"
    item = next(each for each in body["items"] if each["id"] == str(world["other"].id))
    assert item["meeting_id"] == str(world["meeting"].id)
    assert item["section_id"] == meeting["sections"][1]["id"]
    task = next(each for each in body["tasks"] if each["title"] == "Kasse prüfen")
    assert sorted((a["label"], a["tentative"]) for a in task["assignees"]) == [
        ("Ben Gast", False),
        ("Kassier (Kassier N.)", True),
    ]
    document = body["documents"][0]
    assert (document["url"], document["file_path"]) == ("https://example.org/liste", None)
    assert body["appointments"][0]["title"] == "Sommerfest"


def test_delta_lists_changes_and_new_objects_only(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """After a full sync a delta has what changed, new objects included, and nothing else."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)
    assert pull(client, writer, cursor)["items"] == []

    update_item(
        db_session,
        group,
        world["item"],
        ItemValues(title="Probenlokal neu", result="Beschlossen"),
        None,
    )
    new_task = create_task(db_session, group, world["meeting"], TaskValues(title="Neu"))
    db_session.commit()
    body = pull(client, writer, cursor)

    assert body["full"] is False
    assert ids(body, "items") == {str(world["item"].id)}
    assert body["items"][0]["title"] == "Probenlokal neu"
    assert ids(body, "tasks") == {str(new_task.id)}
    assert ids(body, "meetings") == set()
    assert body["deleted"] == []
    # The next call with the new cursor is empty
    assert pull(client, writer, body["cursor"])["items"] == []


def test_a_change_of_a_person_of_the_meeting_numbers_the_meeting(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Attendance and sections are part of the meeting: changing one of them renumbers it."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)

    make_committee_section(db_session, group, world["meeting"], "Verschiedenes")
    body = pull(client, writer, cursor)

    assert ids(body, "meetings") == {str(world["meeting"].id)}
    assert [section["name"] for section in body["meetings"][0]["sections"]][-1] == "Verschiedenes"


def test_deletions_come_with_their_kind(
    client: TestClient,
    db_session: Session,
    group: Group,
    writer: dict[str, str],
    settings: Settings,
) -> None:
    """A deleted task, document and item shows as deleted, a document of a deleted item stays."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)

    delete_task(db_session, world["task"])
    delete_document(db_session, settings, world["document"])
    delete_item(db_session, world["other"])
    db_session.commit()
    body = pull(client, writer, cursor)

    assert deleted_of(body) == {
        ("task", str(world["task"].id)),
        ("document", str(world["document"].id)),
        ("item", str(world["other"].id)),
    }
    assert all(body[key] == [] for key in ("tasks", "documents"))


def test_deleting_an_item_numbers_its_documents_and_decisions(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """The database empties the item of its decisions, tasks and documents: they are changed."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)

    delete_item(db_session, world["item"])
    db_session.commit()
    # The database emptied the item of the documents behind the session's back
    db_session.expire_all()
    body = pull(client, writer, cursor)

    assert deleted_of(body) == {("item", str(world["item"].id))}
    assert ids(body, "decisions") == {str(world["decision"].id)}
    assert ids(body, "tasks") == {str(world["task"].id)}
    assert ids(body, "documents") == {str(world["document"].id)}
    assert body["documents"][0]["item_id"] is None


def test_confidential_objects_are_missing_even_for_the_holder_of_the_right(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Items, topics, decisions, tasks and documents of confidential items stay online."""
    world = a_world(db_session, group)
    assert client.get("/api/v1/g/beispiel/committee/tasks", headers=maintainer).json()

    body = pull(client, maintainer)

    text = json.dumps(body)
    for word in ("Personalfall", "Kündigung", "Brief", "geheim", "Personalplanung"):
        assert word not in text
    for key in ("secret", "secret_decision", "secret_task", "secret_document", "secret_topic"):
        assert str(world[key].id) not in text
    assert str(world["item"].id) in text
    assert world["secret"].confidential is True
    # No deletion record either: the app never had them
    assert body["deleted"] == []


def test_an_item_that_becomes_confidential_is_deleted_for_everybody_and_comes_back(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """The flag takes the item and what hangs at it away, taking it off brings them as changes."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)
    item = world["item"]

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=True), None)
    db_session.commit()
    gone = pull(client, writer, cursor)

    assert deleted_of(gone) == {
        ("item", str(item.id)),
        ("decision", str(world["decision"].id)),
        ("task", str(world["task"].id)),
        ("document", str(world["document"].id)),
    }
    assert all(gone[key] == [] for key in ("items", "decisions", "tasks", "documents"))

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=False), None)
    db_session.commit()
    back = pull(client, writer, gone["cursor"])

    assert back["deleted"] == []
    assert ids(back, "items") == {str(item.id)}
    assert ids(back, "decisions") == {str(world["decision"].id)}
    assert ids(back, "tasks") == {str(world["task"].id)}
    assert ids(back, "documents") == {str(world["document"].id)}


def test_an_app_that_missed_both_flips_gets_the_object_and_no_deletion(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Confidential and public again before the next sync: the change is the newer state."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)
    item = world["item"]

    for flag in (True, False):
        update_item(db_session, group, item, ItemValues(title=item.title, confidential=flag), None)
        db_session.commit()
    body = pull(client, writer, cursor)

    assert ids(body, "items") == {str(item.id)}
    assert body["deleted"] == []


def test_a_topic_that_becomes_confidential_is_deleted(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A topic follows its own flag."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)
    topic = world["topic"]

    update_topic(db_session, group, topic, TopicValues(title=topic.title, confidential=True))
    db_session.commit()
    body = pull(client, writer, cursor)

    assert deleted_of(body) == {("topic", str(topic.id))}
    assert body["topics"] == []


def test_deleting_a_confidential_item_leaves_no_record(
    client: TestClient,
    db_session: Session,
    group: Group,
    writer: dict[str, str],
    settings: Settings,
) -> None:
    """Nobody learns that something confidential was deleted."""
    world = a_world(db_session, group)
    delete_task(db_session, world["secret_task"])
    delete_document(db_session, settings, world["secret_document"])
    db_session.commit()
    cursor = settle(client, writer)

    delete_item_of = world["secret"]
    delete_decision_id = world["secret_decision"]
    db_session.delete(delete_decision_id)
    db_session.flush()
    delete_item(db_session, delete_item_of)
    db_session.commit()
    body = pull(client, writer, cursor)

    assert body["deleted"] == []
    assert db_session.scalars(select(CommitteeSyncDeletion)).all() == []


def test_closed_minutes_come_as_a_whole_without_confidential_parts(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A closed meeting brings its minutes, for a holder of the confidential right as well."""
    world = a_world(db_session, group)
    before = pull(client, maintainer)
    assert before["minutes"] == []
    cursor = before["cursor"]

    close(db_session, world["meeting"])
    body = pull(client, maintainer, cursor)

    assert ids(body, "meetings") == {str(world["meeting"].id)}
    assert body["meetings"][0]["status"] == "final"
    assert len(body["minutes"]) == 1
    minutes = body["minutes"][0]
    assert minutes["meeting"]["id"] == str(world["meeting"].id)
    assert minutes["meeting"]["snapshot_sha256"]
    titles = [item["title"] for section in minutes["sections"] for item in section["items"]]
    assert sorted(titles) == ["Kassenbericht", "Probenlokal"]
    assert [d["text"] for d in minutes["decisions"]] == ["Wir kaufen"]
    assert [t["title"] for t in minutes["tasks"]] == ["Angebot"]
    text = json.dumps(body)
    for word in ("Personalfall", "Kündigung", "Brief", "geheim"):
        assert word not in text
    # The decision got its number on closing and the sync shows it
    assert body["decisions"][0]["number"] == f"{DAY.year}-001"


def test_minutes_of_a_reopened_meeting_are_gone_with_its_status(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A meeting that is no longer closed comes without minutes, the status tells the app."""
    world = a_world(db_session, group)
    close(db_session, world["meeting"])
    cursor = settle(client, writer)

    world["meeting"].status = MeetingStatus.REVIEW
    db_session.commit()
    body = pull(client, writer, cursor)

    assert body["meetings"][0]["status"] == "review"
    assert body["minutes"] == []


def test_a_member_without_the_read_right_gets_403_and_the_cursor_of_a_change_of_rights_expires(
    client: TestClient, db_session: Session, group: Group, idp, writer: dict[str, str]
) -> None:
    """Losing ``ausschuss.lesen`` is 403; any change of the rights makes old cursors expire."""
    a_world(db_session, group)
    cursor = settle(client, writer)
    membership = db_session.scalars(
        select(Membership).join(User).where(User.oidc_subject == "sub-writer")
    ).one()
    role = membership.roles[0]

    role.permissions.append(RolePermission(permission="ausschuss.freigeben"))
    db_session.commit()
    expect_expired(client, writer, cursor)
    fresh = settle(client, writer)
    assert pull(client, writer, fresh)["deleted"] == []

    role.permissions = [RolePermission(permission="ausschuss.eigene")]
    db_session.commit()
    assert client.get(URL, headers=writer).status_code == 403
    assert client.get(URL, headers=writer, params={"since": fresh}).status_code == 403


def test_removing_the_role_with_the_right_expires_the_cursor_too(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A member whose roles change (here: none left) has to start over, and is refused."""
    cursor = settle(client, writer)
    membership = db_session.scalars(
        select(Membership).join(User).where(User.oidc_subject == "sub-writer")
    ).one()

    membership.roles = []
    db_session.commit()

    assert client.get(URL, headers=writer, params={"since": cursor}).status_code in (403, 410)
    assert client.get(URL, headers=writer).status_code == 403


def test_a_caller_without_a_membership_or_in_another_group_gets_404(
    client: TestClient, db_session: Session, group: Group, idp, writer: dict[str, str]
) -> None:
    """A foreign group and a group with the module off are 404, nothing of another group leaks."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    meeting = make_committee_meeting(db_session, other, DAY, title="Fremde Sitzung")
    make_committee_item(db_session, other, make_committee_section(db_session, other, meeting))
    a_world(db_session, group)

    foreign = client.get("/api/v1/g/nachbar/committee/sync", headers=writer)
    body = pull(client, writer)

    assert foreign.status_code == 404
    assert "Fremde Sitzung" not in json.dumps(body)
    group.enabled_modules = [name for name in group.enabled_modules if name != "ausschuss"]
    db_session.commit()
    assert client.get(URL, headers=writer).status_code == 404


def test_a_damaged_or_future_cursor_expires(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A number from the future of the group and unreadable cursors are refused."""
    a_world(db_session, group)
    now = Cursor.decode(settle(client, writer))

    for cursor in (
        replace(now, seq=now.seq + 1000).encode(),
        "kaputt",
        "e30",
        replace(now, mode="full", kind="task", last_id="keine-uuid").encode(),
    ):
        expect_expired(client, writer, cursor)


def test_a_cursor_from_before_the_floor_expires(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A cursor older than ``groups.change_floor`` needs a full sync."""
    a_world(db_session, group)
    cursor = settle(client, writer)
    db_session.refresh(group)
    group.change_floor = group.change_seq + 1
    group.change_seq = group.change_seq + 5
    db_session.commit()

    expect_expired(client, writer, cursor)


def test_old_deletion_records_are_purged_and_raise_the_floor(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Records older than the retention go, a cursor before them expires, newer ones stay."""
    world = a_world(db_session, group)
    cursor = settle(client, writer)
    delete_task(db_session, world["task"])
    db_session.commit()
    record = db_session.scalars(select(CommitteeSyncDeletion)).one()
    record.deleted_at = utc_now() - CHANGES_RETENTION - timedelta(days=1)
    db_session.commit()

    purge_deleted(db_session, group)
    db_session.commit()

    assert db_session.scalars(select(CommitteeSyncDeletion)).all() == []
    db_session.refresh(group)
    assert group.change_floor == record.change_seq
    expect_expired(client, writer, cursor)


def test_the_sync_sends_a_fixed_number_of_queries(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """More meetings, items, tasks with people and documents do not mean more queries."""
    world = a_world(db_session, group)
    membership = db_session.scalars(select(Membership)).first()

    def statements() -> int:
        """Counts the reads of a full sync.

        :return: Number of SELECT statements.
        """
        with count_queries(db_session.get_bind()) as seen:
            pull(client, writer)
        return len(seen)

    def add_meeting(number: int) -> None:
        """Adds a meeting with an item, a decision, a link and a task for a member, a free name
        and a seat held by a member.

        :param number: Counter that keeps days and titles apart.
        """
        seat = CommitteeSeat(
            group_id=group.id,
            membership_id=membership.id,
            function=f"Amt {number}",
            position=number,
        )
        db_session.add(seat)
        db_session.flush()
        meeting = make_committee_meeting(db_session, group, DAY + timedelta(days=number + 1))
        section = make_committee_section(db_session, group, meeting, f"Rubrik {number}")
        item = make_committee_item(db_session, group, section, f"Punkt {number}")
        create_decision(
            db_session, group, meeting, DecisionValues(text=f"B{number}", item_id=item.id)
        )
        create_task(
            db_session,
            group,
            meeting,
            TaskValues(
                title=f"A{number}",
                item_id=item.id,
                assignees=(
                    AssigneeValues(person=Person(membership_id=membership.id)),
                    AssigneeValues(person=Person(name="X")),
                    AssigneeValues(seat_id=seat.id),
                ),
            ),
        )
        add_link(db_session, meeting, f"https://example.org/{number}", item=item)

    # The baseline holds one of each kind, so only the growth is measured
    add_meeting(0)
    db_session.commit()
    close(db_session, world["meeting"])
    few = statements()
    for number in range(1, 6):
        add_meeting(number)
    db_session.commit()
    for meeting in db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.id != world["meeting"].id).limit(3)
    ).all():
        close(db_session, meeting)

    # Each of the three minutes closed since looks up its topics at the end as they are today
    # (#795); what is confidential by now is read once for all of them (#1087)
    assert statements() <= few + 3


def test_me_names_the_module_and_the_rights_of_the_committee(
    client: TestClient, group: Group, maintainer: dict[str, str], reader: dict[str, str]
) -> None:
    """``/me`` lists the module ``ausschuss`` and the rights the app needs to show or hide parts."""
    rights = {
        "ausschuss.lesen",
        "ausschuss.schreiben",
        "ausschuss.freigeben",
        "ausschuss.vertraulich",
        "ausschuss.vorlagen",
        "ausschuss.eigene",
    }

    full = client.get("/api/v1/me", headers=maintainer).json()["groups"][0]

    assert any(module["key"] == "ausschuss" for module in full["modules"])
    assert rights <= set(full["permissions"])
    assert client.get("/api/v1/me", headers=reader).json()["groups"][0]["permissions"] == [
        "ausschuss.lesen"
    ]


@pytest.mark.parametrize("signed_later", [False, True], ids=["final", "signing"])
def test_minutes_show_the_times_of_appointments_without_seconds(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    signed_later: bool,
) -> None:
    """Open, closed and replaced minutes and the sync write ``17:00``; the snapshot stays (#1348).

    The snapshot keeps the seconds because its checksum covers them.
    """
    meeting = a_world(db_session, group)["meeting"]
    add_section(db_session, group, meeting, name="Termine", blocks=(BLOCK_APPOINTMENTS,))
    create_appointment(
        db_session,
        group,
        AppointmentValues(
            title="Platzkonzert",
            starts_on=date(2030, 7, 20),
            starts_at=time(17),
            ends_at=time(18, 30),
            meeting_at=time(16, 15),
        ),
    )
    db_session.commit()
    base = f"/api/v1/g/beispiel/committee/meetings/{meeting.id}"

    def times(minutes: dict) -> dict[str, tuple]:
        keys = ("start_time", "end_time", "meeting_time")
        return {each["title"]: tuple(each[key] for key in keys) for each in minutes["appointments"]}

    def read(path: str) -> dict:
        response = client.get(f"{base}{path}", headers=maintainer)
        assert response.status_code == 200, response.text
        return response.json()

    expected = {"Sommerfest": (None, None, None), "Platzkonzert": ("17:00", "18:30", "16:15")}
    assert times(read("/minutes")) == expected

    meeting.status = MeetingStatus.REVIEW
    db_session.flush()
    user = db_session.scalars(select(User)).first()
    close_meeting(db_session, meeting, user, require_signatures=signed_later)
    db_session.commit()
    stored = copy.deepcopy(meeting.snapshot)
    assert "17:00:00" in [each["starts_at"] for each in stored["appointments"]]

    assert times(read("/minutes")) == expected
    assert [times(each) for each in pull(client, maintainer)["minutes"]] == [expected]
    db_session.refresh(meeting)
    assert meeting.snapshot == stored
    assert read("/minutes")["meeting"]["snapshot_sha256"] == snapshot_checksum(stored)

    reopened = client.post(
        f"{base}/status", headers=maintainer, json={"status": "review", "reason": "Tippfehler"}
    )
    assert reopened.status_code == 200, reopened.text
    versions = read("/versions")
    assert times(read(f"/versions/{versions[0]['id']}/minutes")) == expected


def test_closed_minutes_of_the_sync_leave_out_birthdays_but_keep_the_links(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Birthdays stay online, the links to projects travel with the minutes (#772)."""
    # The titles of linked projects show only where the organisation is on (#772)
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    world = a_world(db_session, group)
    close(db_session, world["meeting"])
    meeting = world["meeting"]
    snapshot = dict(meeting.snapshot)
    snapshot["birthdays"] = [
        {
            "id": str(uuid.uuid4()), "name": "Erika Beispiel", "day": "2030-06-01", "age": 60,
            "member_kind": None, "gift_amount": None, "serenade": None, "visitors": None,
            "done": None,
        }
    ]  # fmt: skip
    snapshot["links"] = [
        {
            "item_id": str(world["item"].id), "kind": "project", "ref_id": "p1",
            "label": "Sommerfest", "taken_at": None, "status_snapshot": None,
            "confidential": False,
        }
    ]  # fmt: skip
    meeting.snapshot = snapshot
    db_session.commit()

    body = pull(client, maintainer)
    online = client.get(
        f"/api/v1/g/beispiel/committee/meetings/{meeting.id}/minutes", headers=maintainer
    ).json()

    assert len(body["minutes"]) == 1
    assert body["minutes"][0]["birthdays"] == []
    assert [link["label"] for link in body["minutes"][0]["links"]] == ["Sommerfest"]
    assert "Erika Beispiel" not in json.dumps(body)
    assert [b["name"] for b in online["birthdays"]] == ["Erika Beispiel"]
    assert [link["label"] for link in online["links"]] == ["Sommerfest"]


def test_topics_at_the_end_of_the_minutes_follow_the_flag_of_today(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A topic confidential or gone since closing is missing in the sync, online only a gone one."""
    world = a_world(db_session, group)
    kept = make_committee_topic(db_session, group, "Jugendkonzert")
    flipped = make_committee_topic(db_session, group, "Später vertraulich")
    gone = make_committee_topic(db_session, group, "Später gelöscht")

    def entry(topic: CommitteeTopic) -> dict:
        """Describes a topic as the snapshot of the closing wrote it, public then."""
        return {
            "id": str(topic.id), "title": topic.title, "description": None, "rubric": None,
            "requested_by": None, "wanted_for": None, "confidential": False,
        }  # fmt: skip

    close(db_session, world["meeting"])
    snapshot = dict(world["meeting"].snapshot)
    snapshot["deferred_topics"] = [entry(kept), entry(flipped), entry(gone)]
    snapshot["wanted_topics"] = [entry(flipped), entry(kept)]
    world["meeting"].snapshot = snapshot
    flipped.confidential = True
    db_session.delete(gone)
    db_session.commit()

    body = pull(client, maintainer)
    online = client.get(
        f"/api/v1/g/beispiel/committee/meetings/{world['meeting'].id}/minutes",
        headers=maintainer,
    ).json()

    minutes = body["minutes"][0]
    assert [t["title"] for t in minutes["deferred_topics"]] == ["Jugendkonzert"]
    assert [t["title"] for t in minutes["wanted_topics"]] == ["Jugendkonzert"]
    assert "Später" not in json.dumps(body)
    # Online a topic deleted since is gone too (#795); one flagged confidential stays for the right
    assert [t["title"] for t in online["deferred_topics"]] == [
        "Jugendkonzert",
        "Später vertraulich",
    ]


def test_moving_a_decision_or_task_to_a_confidential_item_deletes_it_for_the_app(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A move from a public item (or none) to a confidential one leaves a deletion record."""
    world = a_world(db_session, group)
    meeting, secret = world["meeting"], world["secret"]
    loose = create_task(db_session, group, meeting, TaskValues(title="Ohne Punkt"))
    db_session.commit()
    cursor = settle(client, writer)

    update_decision(
        db_session, world["decision"], DecisionValues(text="Wir kaufen", item_id=secret.id)
    )
    update_task(db_session, group, world["task"], TaskValues(title="Angebot", item_id=secret.id))
    update_task(db_session, group, loose, TaskValues(title="Ohne Punkt", item_id=secret.id))
    db_session.commit()
    body = pull(client, writer, cursor)

    assert deleted_of(body) == {
        ("decision", str(world["decision"].id)),
        ("task", str(world["task"].id)),
        ("task", str(loose.id)),
    }
    assert body["decisions"] == [] and body["tasks"] == []

    # Back to a public item: an ordinary change, no record; between confidential items: nothing
    update_task(
        db_session, group, world["task"], TaskValues(title="Angebot", item_id=world["item"].id)
    )
    update_task(db_session, group, loose, TaskValues(title="Ohne Punkt", item_id=world["other"].id))
    db_session.commit()
    back = pull(client, writer, body["cursor"])
    assert back["deleted"] == []
    assert ids(back, "tasks") == {str(world["task"].id), str(loose.id)}
    update_task(db_session, group, world["task"], TaskValues(title="Angebot", item_id=secret.id))
    db_session.commit()
    again = pull(client, writer, back["cursor"])
    assert deleted_of(again) == {("task", str(world["task"].id))}


def test_a_flip_of_an_item_renumbers_the_decisions_it_replaced(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """``replaced_by_id`` of an older decision shows the replacement only while it is public."""
    world = a_world(db_session, group)
    item = world["item"]
    older = create_decision(
        db_session, group, world["meeting"], DecisionValues(text="Alt", item_id=world["other"].id)
    )
    older.replaced_by_id = world["decision"].id
    db_session.commit()
    first = pull(client, writer)
    assert next(d for d in first["decisions"] if d["id"] == str(older.id))["replaced_by_id"] == str(
        world["decision"].id
    )

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=True), None)
    db_session.commit()
    hidden = pull(client, writer, first["cursor"])
    assert ids(hidden, "decisions") == {str(older.id)}
    assert hidden["decisions"][0]["replaced_by_id"] is None

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=False), None)
    db_session.commit()
    shown = pull(client, writer, hidden["cursor"])
    older_again = next(d for d in shown["decisions"] if d["id"] == str(older.id))
    assert older_again["replaced_by_id"] == str(world["decision"].id)


def test_an_object_that_became_confidential_between_listing_and_loading_is_deleted(
    client: TestClient,
    db_session: Session,
    group: Group,
    writer: dict[str, str],
    monkeypatch,  # noqa: ANN001
) -> None:
    """The sync lists, then the item turns confidential: it is not loaded and reported deleted."""
    from tutti.modules.ausschuss import sync_api

    world = a_world(db_session, group)
    item = world["item"]
    real = sync_api.changes_since

    def listing_then_flip(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        """Lists as usual, then another request makes the item confidential."""
        page = real(*args, **kwargs)
        item.confidential = True
        db_session.flush()
        return page

    monkeypatch.setattr(sync_api, "changes_since", listing_then_flip)

    body = pull(client, writer)

    assert str(item.id) not in ids(body, "items")
    assert ("item", str(item.id)) in deleted_of(body)
    assert str(world["decision"].id) not in ids(body, "decisions")
    assert ("decision", str(world["decision"].id)) in deleted_of(body)


def test_links_to_projects_travel_with_items_and_decisions_and_number_them(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Linking, unlinking and taking over a state renumber the item or decision (#772)."""
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    world = a_world(db_session, group)
    project = make_project(db_session, group, "Gartenfest")
    create_milestone(db_session, group, project, MilestoneValues("Aufbau", date(2030, 6, 11)))
    db_session.commit()
    cursor = settle(client, maintainer)
    api = "/api/v1/g/beispiel/committee"

    made = client.post(
        f"{api}/items/{world['item'].id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    client.post(
        f"{api}/decisions/{world['decision'].id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    body = pull(client, maintainer, cursor)

    assert made.status_code == 201
    assert ids(body, "items") == {str(world["item"].id)}
    assert ids(body, "decisions") == {str(world["decision"].id)}
    item = body["items"][0]
    assert [link["label"] for link in item["links"]] == ["Gartenfest"]
    assert item["links"][0]["project_id"] == str(project.id)
    assert [link["label"] for link in body["decisions"][0]["links"]] == ["Gartenfest"]

    cursor = body["cursor"]
    # The state is taken over while the meeting runs
    world["meeting"].status = MeetingStatus.RUNNING
    db_session.commit()
    client.post(
        f"{api}/items/{world['item'].id}/links/{made.json()['id']}/status/adopt",
        headers=maintainer,
        json={},
    )
    adopted = pull(client, maintainer, cursor)
    assert adopted["items"][0]["links"][0]["taken_at"] is not None
    assert adopted["items"][0]["result"]

    cursor = adopted["cursor"]
    client.delete(f"{api}/items/{world['item'].id}/links/{made.json()['id']}", headers=maintainer)
    removed = pull(client, maintainer, cursor)
    assert removed["items"][0]["links"] == []


def test_links_in_the_sync_show_no_project_without_organisation_read(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str], idp
) -> None:
    """Without ``organisation.lesen`` only "Verknüpftes Projekt" travels (#772)."""
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    world = a_world(db_session, group)
    project = make_project(db_session, group, "Gartenfest")
    db_session.commit()
    client.post(
        f"/api/v1/g/beispiel/committee/items/{world['item'].id}/links",
        headers=maintainer,
        json={"project_id": str(project.id)},
    )
    plain, _membership = _limited(db_session, group, idp, "sub-plain", "ausschuss.lesen")

    body = pull(client, plain)

    link = next(entry for entry in body["items"] if entry["links"])["links"][0]
    assert link["label"] == "Verknüpftes Projekt"
    assert link["project_id"] is None and link["visible"] is False and link["adopted"] is None
    assert "Gartenfest" not in json.dumps(body)
