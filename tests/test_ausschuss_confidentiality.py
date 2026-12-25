# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for "vertraulich" set after the fact (#1087).

An item and its topic carry the same text, and closed minutes keep a copy of both. Setting one of
them confidential has to reach the other and every stored version of the minutes; taking it away
opens only the one somebody chose. The module export is in ``test_module_export_rights.py``. Names
and dates are invented.
"""

import json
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
    make_user,
)
from tests.test_ausschuss_meeting_pages import sign_in
from tests.test_ausschuss_meetings_api import (  # noqa: F401  (fixtures)
    BASE,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    CommitteeItem,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSection,
    CommitteeTopic,
    Group,
    ObjectEvent,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, WRITE
from tutti.modules.ausschuss.agenda import carry_over
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import schedule_topic
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    delete_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.snapshot import snapshot_checksum
from tutti.modules.ausschuss.table_export import committee_tables
from tutti.modules.ausschuss.tasks import TaskValues, create_task, delete_task
from tutti.modules.ausschuss.topics import delete_topic

SECRET = "Kündigung Dirigent"
PAGES = "/g/beispiel/committee"


def close(db: Session, meeting: CommitteeMeeting) -> None:
    """Runs a planned meeting through the minutes to ``final``.

    :param db: Database session, committed at the end.
    :param meeting: The meeting.
    """
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    close_meeting(db, meeting, make_user(db), require_signatures=False)
    db.commit()


def meeting_of(db: Session, item: CommitteeItem) -> CommitteeMeeting:
    """Reads the meeting an item is on the agenda of.

    :param db: Database session.
    :param item: The item.
    :return: The meeting.
    """
    section = db.get_one(CommitteeSection, item.section_id)
    return db.get_one(CommitteeMeeting, section.meeting_id)


def flag_item(client: TestClient, headers: dict[str, str], item: CommitteeItem) -> None:
    """Sets an item confidential over the API.

    :param client: Test client.
    :param headers: Token of somebody who may.
    :param item: The item, not confidential yet.
    """
    response = client.patch(
        f"{BASE}/items/{item.id}",
        headers=headers,
        json={"confidential": True, "version": item.version},
    )
    assert response.status_code == 200, response.text


def planned_topic(
    db: Session,
    group: Group,  # noqa: F811
    *days: date,
) -> tuple[CommitteeTopic, list[CommitteeItem]]:
    """Creates a topic and puts it onto the agenda of one meeting per day.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param days: Days of the meetings.
    :return: The topic and its items in the order of the days.
    """
    topic = make_committee_topic(db, group, SECRET)
    items = []
    for day in days:
        section = make_committee_section(db, group, make_committee_meeting(db, group, day))
        item = make_committee_item(db, group, section, SECRET)
        item.topic_id = topic.id
        items.append(item)
    db.commit()
    return topic, items


def test_an_earlier_version_hides_what_became_confidential(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """The item, its decision and its task leave the old version; the stored one stays as it was."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section, SECRET)
    make_committee_item(db_session, group, section, "Notenschrank")
    create_decision(
        db_session, group, meeting, DecisionValues(text="Abfindung zahlen", item_id=item.id)
    )
    create_task(db_session, group, meeting, TaskValues(title="Anwalt fragen", item_id=item.id))
    close(db_session, meeting)
    reopen_meeting(db_session, meeting, "Punkt muss vertraulich sein")
    db_session.commit()
    version = db_session.scalars(select(CommitteeMeetingVersion)).one()
    path = f"{BASE}/meetings/{meeting.id}/versions/{version.id}/minutes"
    checksum = snapshot_checksum(version.snapshot)
    assert SECRET in client.get(path, headers=reader).text

    flag_item(client, maintainer, item)

    old = client.get(path, headers=reader)
    assert old.status_code == 200
    for hidden in (SECRET, "Abfindung", "Anwalt"):
        assert hidden not in old.text
    assert "Notenschrank" in old.text
    assert SECRET in client.get(path, headers=maintainer).text
    db_session.expire_all()
    assert snapshot_checksum(version.snapshot) == checksum


def test_later_minutes_hide_an_earlier_task_that_became_confidential(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """A task of the item is frozen in the minutes of the next meeting too and goes from there."""
    first = make_committee_meeting(db_session, group, date(2026, 1, 14))
    section = make_committee_section(db_session, group, first)
    item = make_committee_item(db_session, group, section, SECRET)
    create_task(db_session, group, first, TaskValues(title="Anwalt fragen", item_id=item.id))
    second = make_committee_meeting(db_session, group, date(2026, 2, 11))
    close(db_session, second)
    path = f"{BASE}/meetings/{second.id}/minutes"
    assert "Anwalt" in client.get(path, headers=reader).text

    flag_item(client, maintainer, item)

    assert "Anwalt" not in client.get(path, headers=reader).text
    assert "Anwalt" in client.get(path, headers=maintainer).text


def test_topic_and_its_other_items_follow_an_item(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """Topic and the item of the next agenda become confidential, each with an event and version."""
    topic, (item, other) = planned_topic(db_session, group, date(2027, 1, 13), date(2027, 2, 10))
    version = other.version
    assert SECRET in client.get(f"{BASE}/sync", headers=reader).text

    flag_item(client, maintainer, item)

    assert client.get(f"{BASE}/topics/{topic.id}", headers=reader).status_code == 404
    assert SECRET not in client.get(f"{BASE}/sync", headers=reader).text
    db_session.expire_all()
    assert (topic.confidential, item.confidential, other.confidential) == (True, True, True)
    assert other.version > version
    for changed in (topic.id, other.id):
        events = db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == changed, ObjectEvent.event == "updated"
            )
        ).all()
        assert [each.data["changes"] for each in events] == [{"confidential": [False, True]}]


def test_closed_minutes_follow_their_topic_both_ways(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """Closed minutes hide the item of a confidential topic and show it again with the topic.

    The item of the planned meeting stays confidential: somebody can open it there.
    """
    topic, (done, planned) = planned_topic(db_session, group, date(2026, 1, 14), date(2027, 2, 10))
    meeting = meeting_of(db_session, done)
    close(db_session, meeting)
    checksum = snapshot_checksum(meeting.snapshot)
    path = f"{BASE}/meetings/{meeting.id}/minutes"
    assert SECRET in client.get(path, headers=reader).text

    for flag, hidden in ((True, True), (False, False)):
        response = client.patch(
            f"{BASE}/topics/{topic.id}", headers=maintainer, json={"confidential": flag}
        )
        assert response.status_code == 200, response.text
        assert (SECRET not in client.get(path, headers=reader).text) is hidden
        assert SECRET in client.get(path, headers=maintainer).text
        planned_page = client.get(
            f"{BASE}/meetings/{meeting_of(db_session, planned).id}", headers=reader
        )
        assert planned_page.status_code == 200
        assert SECRET not in planned_page.text
        db_session.expire_all()
        assert (done.confidential, planned.confidential) == (flag, True)
        assert snapshot_checksum(meeting.snapshot) == checksum


def test_an_item_confidential_when_closed_stays_so(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
) -> None:
    """Opening the topic does not open an item the closed minutes have as confidential."""
    topic, (done,) = planned_topic(db_session, group, date(2026, 1, 14))
    topic.confidential = done.confidential = True
    close(db_session, meeting_of(db_session, done))
    response = client.patch(
        f"{BASE}/topics/{topic.id}", headers=maintainer, json={"confidential": False}
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert (topic.confidential, done.confidential) == (False, True)


def test_a_deleted_confidential_item_stays_hidden(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """Flagging an item and deleting it then does not bring its text back in the old version."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section, SECRET)
    public = make_committee_item(db_session, group, section, "Notenschrank")
    close(db_session, meeting)
    reopen_meeting(db_session, meeting, "Punkt muss weg")
    db_session.commit()
    version = db_session.scalars(select(CommitteeMeetingVersion)).one()

    item_id = item.id
    flag_item(client, maintainer, item)
    for gone in (item, public):
        db_session.refresh(gone)
        response = client.delete(
            f"{BASE}/items/{gone.id}", headers=maintainer, params={"version": gone.version}
        )
        assert response.status_code == 204, response.text

    path = f"{BASE}/meetings/{meeting.id}/versions/{version.id}/minutes"
    old = client.get(path, headers=reader)
    assert old.status_code == 200
    assert SECRET not in old.text
    assert "Notenschrank" in old.text
    assert item_id in committee_tables(db_session, group).hidden_ids


def test_a_deleted_confidential_topic_stays_hidden(
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """The export hides a deleted topic in stored minutes when it was confidential."""
    secret = make_committee_topic(db_session, group, SECRET, confidential=True)
    public = make_committee_topic(db_session, group, "Notenschrank")
    ids = {secret.id: True, public.id: False}
    for topic in (secret, public):
        delete_topic(db_session, topic)
    hidden = committee_tables(db_session, group).hidden_ids
    assert {each: each in hidden for each in ids} == ids


def test_the_app_gets_closed_minutes_again_without_the_text(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
) -> None:
    """A delta sync brings the minutes that name the item, its task or the topic of the store."""
    first = make_committee_meeting(db_session, group, date(2026, 1, 14))
    section = make_committee_section(db_session, group, first)
    item = make_committee_item(db_session, group, section, SECRET)
    create_task(db_session, group, first, TaskValues(title="Anwalt fragen", item_id=item.id))
    topic = make_committee_topic(db_session, group, "Raum im Rathaus")
    second = make_committee_meeting(db_session, group, date(2026, 2, 11))
    unrelated = make_committee_meeting(db_session, group, date(2025, 2, 12))
    unrelated.imported = True
    close(db_session, second)
    close(db_session, unrelated)

    def sync(since: str) -> dict:
        """Reads the changes since a cursor.

        :param since: The cursor.
        :return: The answer.
        """
        response = client.get(f"{BASE}/sync", headers=reader, params={"since": since})
        assert response.status_code == 200, response.text
        return response.json()

    full = client.get(f"{BASE}/sync", headers=reader).json()
    assert "Anwalt" in json.dumps(full["minutes"])
    assert "Rathaus" in json.dumps(full["minutes"])

    flag_item(client, maintainer, item)
    delta = sync(full["cursor"])
    assert [each["meeting"]["id"] for each in delta["minutes"]] == [str(second.id)]
    assert "Anwalt" not in json.dumps(delta["minutes"])

    response = client.patch(
        f"{BASE}/topics/{topic.id}", headers=maintainer, json={"confidential": True}
    )
    assert response.status_code == 200, response.text
    delta = sync(delta["cursor"])
    assert [each["meeting"]["id"] for each in delta["minutes"]] == [str(second.id)]
    assert "Rathaus" not in json.dumps(delta["minutes"])


def test_the_next_agenda_takes_the_flag_of_the_topic(
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """An open item whose topic is confidential is not carried over as a public one."""
    topic, (origin,) = planned_topic(db_session, group, date(2026, 1, 14))
    topic.confidential = True
    close(db_session, meeting_of(db_session, origin))
    following = make_committee_meeting(db_session, group, date(2026, 2, 11))
    created = carry_over(db_session, group, following, [origin.id], can_confidential=True)
    assert [each.confidential for each in created] == [True]


def test_a_writer_without_the_right_does_not_get_an_item_of_a_confidential_topic(
    client: TestClient,
    db_session: Session,
    group: Group,  # noqa: F811
    writer: dict[str, str],  # noqa: F811
) -> None:
    """The readable item of a confidential topic is neither offered nor taken without the right."""
    topic, (origin,) = planned_topic(db_session, group, date(2026, 1, 14))
    topic.confidential = True
    following = make_committee_meeting(db_session, group, date(2026, 2, 11))
    db_session.commit()
    path = f"{BASE}/meetings/{following.id}/carry-over"
    assert client.get(path, headers=writer).json() == []
    response = client.post(path, headers=writer, json={"item_ids": [str(origin.id)]})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("way", ["meeting", "task"])
def test_a_deleted_confidential_task_stays_hidden_in_other_minutes(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
    maintainer: dict[str, str],  # noqa: F811
    reader: dict[str, str],  # noqa: F811
    way: str,
) -> None:
    """Deleting the task or its whole meeting does not bring the task back in later minutes.

    The task was put on the item after the later minutes were closed, so they name only the task.
    """
    first = make_committee_meeting(db_session, group, date(2026, 1, 14))
    section = make_committee_section(db_session, group, first)
    item = make_committee_item(db_session, group, section, SECRET)
    task = create_task(db_session, group, first, TaskValues(title="Anwalt fragen"))
    second = make_committee_meeting(db_session, group, date(2026, 2, 11))
    close(db_session, second)
    task.item_id = item.id
    db_session.commit()
    cursor = client.get(f"{BASE}/sync", headers=reader).json()["cursor"]
    path = f"{BASE}/meetings/{second.id}/minutes"
    assert "Anwalt" in client.get(path, headers=reader).text

    flag_item(client, maintainer, item)
    delta = client.get(f"{BASE}/sync", headers=reader, params={"since": cursor}).json()
    assert [each["meeting"]["id"] for each in delta["minutes"]] == [str(second.id)]
    db_session.expire_all()
    if way == "meeting":
        delete_meeting(db_session, first, file_store(settings))
    else:
        delete_task(db_session, task)
    db_session.commit()

    assert "Anwalt" not in client.get(path, headers=reader).text
    assert "Anwalt" in client.get(path, headers=maintainer).text


def test_taking_the_flag_away_opens_only_the_chosen_one(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """The page says that the other one stays confidential, for the item and for the topic."""
    meeting = make_committee_meeting(db_session, group, date(2027, 1, 13))
    section = make_committee_section(db_session, group, meeting)
    topic = make_committee_topic(db_session, group, SECRET, confidential=True)
    item = schedule_topic(db_session, group, topic, section)
    topic.status = "requested"
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, CONFIDENTIAL)

    page = client.post(
        f"{PAGES}/meetings/{meeting.id}/items/{item.id}",
        data={"title": SECRET, "version": str(item.version)},
    )
    assert "Das Thema dazu bleibt vertraulich." in page.text
    db_session.expire_all()
    assert (item.confidential, topic.confidential) == (False, True)

    item.confidential = True
    db_session.commit()
    page = client.post(f"{PAGES}/topics/{topic.id}", data={"title": SECRET})
    assert "In offenen Protokollen bleiben seine Punkte vertraulich" in page.text
    db_session.expire_all()
    assert (item.confidential, topic.confidential) == (True, False)


def test_changing_a_decision_never_moves_it_away_from_its_confidential_item(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,  # noqa: F811
) -> None:
    """The dialog sends the item as a hidden field; an empty one would make the text public."""
    meeting = make_committee_meeting(db_session, group)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section, SECRET, confidential=True)
    values = DecisionValues(text="Abfindung zahlen", item_id=item.id)
    decision = create_decision(db_session, group, meeting, values)
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE, CONFIDENTIAL)

    response = client.post(
        f"{PAGES}/decisions/{decision.id}", data={"text": "Abfindung ablehnen", "item": ""}
    )

    assert response.status_code == 200
    db_session.refresh(decision)
    assert (decision.text, decision.item_id) == ("Abfindung ablehnen", item.id)
