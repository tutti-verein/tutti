# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for keeping and closing the committee minutes (#595): services and API.

Status steps and their rights, the attendance in one go, the item with result and outcome and its
409 with both versions, the checklist, the next meeting, and the minutes as one document that
stays the same once closed. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_rubric,
    make_template,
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
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeAttendance,
    CommitteeItemLink,
    CommitteeMeeting,
    CommitteeSection,
    CommitteeTopic,
    Group,
    ItemOutcome,
    MeetingStatus,
    Membership,
    TopicStatus,
)
from tutti.modules.ausschuss.common import CommitteeError, MeetingLocked, Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.loading import rubric_in_group
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    start_meeting,
    submit_for_review,
    update_meeting,
)
from tutti.modules.ausschuss.minutes import (
    ReleaseRequired,
    change_status,
    checks,
)
from tutti.modules.ausschuss.rubrics import rename_rubric
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task

DAY = date(2030, 5, 12)


def _meeting(db: Session, group: Group):  # noqa: ANN202
    """Makes a meeting with one section and two items.

    :param db: Database session.
    :param group: The group.
    :return: Meeting, section and items.
    """
    meeting = make_committee_meeting(db, group, DAY)
    section = make_committee_section(db, group, meeting, "Vorstand")
    return (
        meeting,
        section,
        make_committee_item(db, group, section, "Probenlokal"),
        make_committee_item(db, group, section, "Personalfall", confidential=True),
    )


def _status(client: TestClient, headers: dict, meeting, status: str, **extra):  # noqa: ANN001, ANN202
    """Posts a status change.

    :param client: Test client.
    :param headers: Authorization header.
    :param meeting: The meeting.
    :param status: Wanted status.
    :param extra: More fields of the body.
    :return: The response.
    """
    return client.post(
        f"{BASE}/meetings/{meeting.id}/status", headers=headers, json={"status": status, **extra}
    )


def test_status_walks_forward_and_back_with_write_right(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """planned, running, review and the steps back need only ausschuss.schreiben."""
    meeting = make_committee_meeting(db_session, group, DAY)

    walked = [
        _status(client, writer, meeting, name).json()["status"]
        for name in ("running", "planned", "running", "review", "running")
    ]

    assert walked == ["running", "planned", "running", "review", "running"]


def test_closing_and_reopening_need_the_release_right(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Without ausschuss.freigeben closing is 403, an impossible step is 422."""
    meeting = make_committee_meeting(db_session, group, DAY)
    _status(client, writer, meeting, "running")
    _status(client, writer, meeting, "review")

    closing = _status(client, writer, meeting, "final")
    skipping = _status(client, writer, make_committee_meeting(db_session, group, DAY), "review")

    assert closing.status_code == 403
    assert skipping.status_code == 422


def test_reopening_closed_minutes_needs_the_release_right(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """A writer without ausschuss.freigeben gets 403 for reopening, the minutes stay closed."""
    meeting = make_committee_meeting(db_session, group, DAY)
    meeting.status = MeetingStatus.FINAL
    meeting.snapshot = {"version": 2}
    db_session.commit()

    reopening = _status(client, writer, meeting, "review", reason="Tippfehler")

    assert reopening.status_code == 403
    db_session.refresh(meeting)
    assert meeting.status == MeetingStatus.FINAL


def test_closing_freezes_the_meeting_and_reopening_needs_a_reason(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Final is read-only (409) with a snapshot; reopening asks for the reason and drops it."""
    meeting, section, item, _secret = _meeting(db_session, group)
    for name in ("running", "review"):
        _status(client, maintainer, meeting, name)

    closed = _status(client, maintainer, meeting, "final")
    locked = client.patch(
        f"{BASE}/items/{item.id}", headers=maintainer, json={"version": 0, "result": "x"}
    )
    attendance = client.put(
        f"{BASE}/meetings/{meeting.id}/attendances", headers=maintainer, json={"entries": []}
    )
    without_reason = _status(client, maintainer, meeting, "review")
    reopened = _status(client, maintainer, meeting, "review", reason="Tippfehler im Beschluss")

    assert closed.json()["status"] == "final"
    assert locked.status_code == 409
    assert attendance.status_code == 409
    assert without_reason.status_code == 422
    assert reopened.json()["status"] == "review"
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).snapshot is None


def test_next_meeting_is_planned_while_closing_and_linked(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The next meeting takes the template and points back with previous_meeting_id."""
    meeting = make_committee_meeting(db_session, group, DAY)
    template = make_template(db_session, group, (make_rubric(db_session, group, "Kasse"),))
    for name in ("running", "review"):
        _status(client, maintainer, meeting, name)

    response = _status(
        client,
        maintainer,
        meeting,
        "final",
        next_meeting={"day": "2030-06-09", "template_id": str(template.id)},
    )

    assert response.status_code == 200, response.text
    following = db_session.scalar(
        select(CommitteeMeeting).where(CommitteeMeeting.day == date(2030, 6, 9))
    )
    assert following.previous_meeting_id == meeting.id
    assert following.template_id == template.id


def test_next_meeting_before_this_one_rolls_closing_back(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A next meeting that is not later is 422 and the minutes stay in review."""
    meeting = make_committee_meeting(db_session, group, DAY)
    for name in ("running", "review"):
        _status(client, maintainer, meeting, name)

    response = _status(client, maintainer, meeting, "final", next_meeting={"day": "2030-05-01"})

    assert response.status_code == 422
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.REVIEW


def test_next_meeting_only_when_closing(db_session: Session, group: Group) -> None:
    """Asking for a next meeting on another step is refused."""
    from tutti.modules.ausschuss.minutes import NextMeeting

    meeting = make_committee_meeting(db_session, group, DAY)
    user = make_user(db_session, "Anna Beispiel")

    with pytest.raises(CommitteeError):
        change_status(
            db_session,
            group,
            meeting,
            MeetingStatus.RUNNING,
            user,
            can_release=True,
            next_meeting=NextMeeting(date(2030, 7, 1)),
        )
    with pytest.raises(ReleaseRequired):
        meeting.status = MeetingStatus.REVIEW
        change_status(db_session, group, meeting, MeetingStatus.FINAL, user, can_release=False)


def test_attendances_replace_the_list_with_guests(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Members and guests are set, people left out are removed, duplicates are 422."""
    meeting = make_committee_meeting(db_session, group, DAY)
    member = db_session.scalars(select(Membership)).first()
    url = f"{BASE}/meetings/{meeting.id}/attendances"
    first = client.put(
        url,
        headers=writer,
        json={
            "entries": [
                {"membership_id": str(member.id), "status": "present"},
                {"name": "Frau Gast", "status": "guest"},
            ]
        },
    )
    second = client.put(
        url,
        headers=writer,
        json={"entries": [{"membership_id": str(member.id), "status": "online"}]},
    )
    twice = client.put(
        url,
        headers=writer,
        json={"entries": [{"name": "A", "status": "guest"}, {"name": "A", "status": "present"}]},
    )
    stranger = client.put(
        url,
        headers=writer,
        json={
            "entries": [
                {"membership_id": "00000000-0000-0000-0000-000000000001", "status": "present"}
            ]
        },
    )

    assert [e["status"] for e in first.json()] == ["present", "guest"]
    assert [(e["status"]) for e in second.json()] == ["online"]
    assert db_session.scalars(select(CommitteeAttendance)).all().__len__() == 1
    assert twice.status_code == 422
    assert stranger.status_code == 422


def test_item_result_and_outcome_in_one_change_and_conflict_shows_both(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """result and outcome save under one version; a stale version is 409 with the current item."""
    meeting, _section, item, _secret = _meeting(db_session, group)
    url = f"{BASE}/items/{item.id}"

    saved = client.patch(
        url, headers=writer, json={"version": 0, "result": "Zugestimmt", "outcome": "done"}
    )
    stale = client.patch(url, headers=writer, json={"version": 0, "result": "Mein Text"})

    assert saved.json()["outcome"] == "done"
    assert saved.json()["version"] >= 1
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["code"] == "version_conflict" and detail["message"]
    assert detail["current"]["result"] == "Zugestimmt"
    assert detail["submitted"] == {"result": "Mein Text"}


def test_deferred_outcome_lands_in_the_topic_store(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Postponing through the patch makes a deferred topic, like defer_item."""
    _meeting_, _section, item, _secret = _meeting(db_session, group)

    response = client.patch(
        f"{BASE}/items/{item.id}", headers=writer, json={"version": 0, "outcome": "deferred"}
    )

    assert response.json()["outcome"] == "deferred"
    topic = db_session.scalar(select(CommitteeTopic).where(CommitteeTopic.title == "Probenlokal"))
    assert topic.status == TopicStatus.DEFERRED


def test_header_data_can_be_set_while_running(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Begin, end, chair by name and minute taker by member are patched; off-quarter is 422."""
    meeting = make_committee_meeting(db_session, group, DAY)
    member = db_session.scalars(select(Membership)).first()
    _status(client, writer, meeting, "running")

    ok = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=writer,
        json={
            "start_time": "19:00",
            "end_time": "21:15",
            "chair_name": "Herr Vorsitz",
            "minutes_by_membership_id": str(member.id),
        },
    )
    odd = client.patch(f"{BASE}/meetings/{meeting.id}", headers=writer, json={"end_time": "21:07"})

    assert ok.json()["chair"]["name"] == "Herr Vorsitz"
    assert ok.json()["minutes_by"]["membership_id"] == str(member.id)
    assert ok.json()["end_time"] == "21:15"
    assert odd.status_code == 422


def test_checks_list_open_points_and_hide_confidential_ones(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Items without result, tasks without person and no next meeting; counted per reader."""
    meeting, _section, item, secret = _meeting(db_session, group)
    create_task(db_session, group, meeting, TaskValues(title="Lokal besichtigen"))
    create_task(
        db_session,
        group,
        meeting,
        TaskValues(title="Mit Name", assignees=(AssigneeValues(Person(name="Herr Muster")),)),
    )
    db_session.commit()
    url = f"{BASE}/meetings/{meeting.id}/checks"

    full = {c["code"]: c for c in client.get(url, headers=maintainer).json()}
    plain = {c["code"]: c for c in client.get(url, headers=writer).json()}

    assert set(full) == {"items_without_result", "tasks_without_person", "no_next_meeting"}
    assert sorted(full["items_without_result"]["ids"]) == sorted([str(item.id), str(secret.id)])
    assert plain["items_without_result"]["ids"] == [str(item.id)]
    assert len(full["tasks_without_person"]["ids"]) == 1
    make_committee_meeting(db_session, group, date(2030, 6, 9))
    assert "no_next_meeting" not in {c.code for c in checks(db_session, meeting, True)}


def test_minutes_hide_confidential_and_number_without_gap(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """The one-piece minutes carry numbers, results and outcomes; secrets are left out."""
    meeting, section, item, secret = _meeting(db_session, group)
    last = make_committee_item(db_session, group, section, "Kassenbericht")
    client.patch(
        f"{BASE}/items/{last.id}",
        headers=writer,
        json={"version": 0, "result": "ok", "outcome": "done"},
    )
    url = f"{BASE}/meetings/{meeting.id}/minutes"

    full = client.get(url, headers=maintainer).json()
    plain = client.get(url, headers=writer).json()

    assert [i["number"] for i in full["sections"][0]["items"]] == [1, 2, 3]
    assert [(i["number"], i["title"]) for i in plain["sections"][0]["items"]] == [
        (1, "Probenlokal"),
        (2, "Kassenbericht"),
    ]
    assert plain["sections"][0]["items"][1]["result"] == "ok"
    assert plain["meeting"]["status"] == "planned"
    assert plain["meeting"]["snapshot_sha256"] is None


def test_closed_minutes_stay_the_same_after_renames_and_moved_dates(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Acceptance: renaming a rubric or member and moving an appointment change nothing."""
    rubric = make_rubric(db_session, group, "Vorstand")
    template = make_template(db_session, group, (rubric,))
    meeting = make_committee_meeting(db_session, group, DAY, template=template)
    section = db_session.scalars(select(CommitteeSection)).first()
    item = make_committee_item(db_session, group, section, "Probenlokal")
    member = add_member(db_session, group, make_user(db_session, "Alter Name"))
    db_session.add(
        CommitteeAppointment(
            group_id=group.id,
            title="Frühlingsfest",
            starts_on=date(2030, 5, 20),
            status=AppointmentStatus.ACCEPTED,
        )
    )
    db_session.commit()
    client.put(
        f"{BASE}/meetings/{meeting.id}/attendances",
        headers=maintainer,
        json={"entries": [{"membership_id": str(member.id), "status": "present"}]},
    )
    client.patch(f"{BASE}/items/{item.id}", headers=maintainer, json={"version": 0, "result": "Ja"})
    section_block = section
    section_block.blocks = ["appointments"]
    db_session.commit()
    for name in ("running", "review", "final"):
        assert _status(client, maintainer, meeting, name).status_code == 200
    before = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()

    rename_rubric(db_session, group, rubric_in_group(db_session, group, rubric.id), "Leitung")
    member.user.display_name = "Neuer Name"
    appointment = db_session.scalars(select(CommitteeAppointment)).first()
    appointment.starts_on = date(2030, 9, 1)
    appointment.title = "Herbstfest"
    db_session.commit()
    with pytest.raises(MeetingLocked):
        update_meeting(db_session, group, meeting, MeetingValues(day=date(2030, 5, 19), title="X"))
    db_session.rollback()
    after = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=maintainer).json()

    assert after == before
    assert before["attendance"][0]["name"] == "Alter Name"
    assert before["sections"][0]["name"] == "Vorstand"
    assert before["appointments"][0]["title"] == "Frühlingsfest"
    assert before["meeting"]["snapshot_sha256"]


def _version_one_snapshot(meeting: CommitteeMeeting) -> dict:
    """Builds a snapshot the way version 1 wrote it: no section ids, texts or links to items.

    :param meeting: The meeting the snapshot belongs to.
    :return: The snapshot with two rubrics, three items, a decision and a task.
    """
    return {
        "version": 1,
        "meeting": {
            "id": str(meeting.id),
            "title": "Sitzung",
            "day": "2030-05-12",
            "starts_at": None,
            "ends_at": None,
            "location": None,
            "chair": None,
            "minutes_by": None,
        },
        "attendance": [],
        "sections": [
            {"id": str(uuid.uuid4()), "name": "Vorstand", "position": 0},
            {"id": str(uuid.uuid4()), "name": "Kasse", "position": 1},
        ],
        "items": [
            {
                "id": str(uuid.uuid4()),
                "section": section,
                "title": title,
                "version": 1,
                "outcome": "done",
                "confidential": False,
            }
            for section, title in (("Vorstand", "A"), ("Vorstand", "B"), ("Kasse", "C"))
        ],
        "decisions": [
            {
                "id": str(uuid.uuid4()),
                "number": "2030/1",
                "text": "Kaufen",
                "result": "accepted",
                "votes_yes": None,
                "votes_no": None,
                "votes_abstain": None,
                "amount": None,
                "condition": None,
                "confidential": False,
            }
        ],
        "tasks": [
            {
                "id": str(uuid.uuid4()),
                "meeting_id": str(meeting.id),
                "title": "Aufgabe",
                "due_on": None,
                "status": "open",
                "completed_at": None,
                "confidential": False,
                "assignees": [],
            }
        ],
        "appointments": [],
        "birthdays": [],
        "links": [],
    }


def test_snapshot_of_the_first_layout_is_read_without_errors(
    client: TestClient, db_session: Session, group: Group, writer: dict[str, str]
) -> None:
    """Items find their rubric by name and the fields version 1 lacks are empty (API 200)."""
    meeting = make_committee_meeting(db_session, group, DAY)
    meeting.status = MeetingStatus.FINAL
    meeting.snapshot = _version_one_snapshot(meeting)
    db_session.commit()

    answer = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=writer)

    assert answer.status_code == 200
    sections = answer.json()["sections"]
    assert [[i["title"] for i in section["items"]] for section in sections] == [["A", "B"], ["C"]]
    assert sections[0]["items"][0]["preparation"] is None
    assert sections[0]["items"][0]["outcome"] == "done"
    assert answer.json()["decisions"][0]["item_id"] is None
    # "2030/1" of an old snapshot is delivered as in the decision book; the snapshot stays as it is
    assert answer.json()["decisions"][0]["number"] == "2030-001"
    assert db_session.get(CommitteeMeeting, meeting.id).snapshot["decisions"][0]["number"] == (
        "2030/1"
    )
    assert answer.json()["tasks"][0]["note"] is None


def test_closed_minutes_leave_out_everything_of_confidential_items(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """Without ausschuss.vertraulich a closed snapshot has no decisions, tasks or links of them."""
    # The titles of linked projects show only where the organisation is on (#772)
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    meeting, section, item, secret = _meeting(db_session, group)
    last = make_committee_item(db_session, group, section, "Kassenbericht")
    create_decision(db_session, group, meeting, DecisionValues(text="Offen", item_id=item.id))
    create_decision(db_session, group, meeting, DecisionValues(text="Geheim", item_id=secret.id))
    create_task(db_session, group, meeting, TaskValues(title="Offene Aufgabe", item_id=item.id))
    create_task(db_session, group, meeting, TaskValues(title="Geheime Aufgabe", item_id=secret.id))
    for linked in (item, secret):
        db_session.add(
            CommitteeItemLink(
                group_id=group.id,
                item_id=linked.id,
                kind="organisation.project",
                ref_id=uuid.uuid4(),
                label=f"Projekt von {linked.title}",
            )
        )
    db_session.commit()
    for name in ("running", "review", "final"):
        assert _status(client, maintainer, meeting, name).status_code == 200
    url = f"{BASE}/meetings/{meeting.id}/minutes"

    full = client.get(url, headers=maintainer).json()
    plain = client.get(url, headers=writer).json()

    assert [i["number"] for i in full["sections"][0]["items"]] == [1, 2, 3]
    assert [(i["number"], i["title"]) for i in plain["sections"][0]["items"]] == [
        (1, "Probenlokal"),
        (2, last.title),
    ]
    assert {d["text"] for d in plain["decisions"]} == {"Offen"}
    assert {t["title"] for t in plain["tasks"]} == {"Offene Aufgabe"}
    # The writer holds no ``organisation.lesen``: the link stays, its title does not (#772)
    assert [link["label"] for link in plain["links"]] == ["Verknüpftes Projekt"]
    assert len(full["decisions"]) == 2
    assert len(full["links"]) == 2
    assert "Geheim" not in str(plain)


def test_minutes_closed_late_leave_out_what_came_later(db_session: Session, group: Group) -> None:
    """January closed in November: no task and no topic of the meetings after it (#1089)."""
    old = make_committee_meeting(db_session, group, date(2026, 1, 14))
    before = make_committee_meeting(db_session, group, date(2025, 12, 3))
    after = make_committee_meeting(db_session, group, date(2026, 11, 11))
    create_task(db_session, group, before, TaskValues(title="Aufgabe aus dem Dezember"))
    create_task(db_session, group, after, TaskValues(title="Aufgabe aus dem November"))
    early = make_committee_topic(db_session, group, "Thema aus dem Februar")
    early.created_at = datetime(2026, 2, 1, 12, tzinfo=UTC)
    late = make_committee_topic(db_session, group, "Thema aus dem Dezember 2026")
    late.created_at = datetime(2026, 12, 1, 12, tzinfo=UTC)
    section = make_committee_section(db_session, group, old)
    item = make_committee_item(db_session, group, section, "Vertagter Punkt")
    item.outcome = ItemOutcome.DEFERRED
    db_session.flush()
    start_meeting(db_session, old)
    submit_for_review(db_session, old)
    close_meeting(db_session, old, make_user(db_session), require_signatures=False)
    db_session.commit()

    frozen = old.snapshot
    assert [task["title"] for task in frozen["tasks"]] == ["Aufgabe aus dem Dezember"]
    assert [topic["title"] for topic in frozen["wanted_topics"]] == ["Thema aus dem Februar"]
    # The topic of the postponed item is written only now and still belongs here
    assert [topic["title"] for topic in frozen["deferred_topics"]] == ["Vertagter Punkt"]
