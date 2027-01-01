# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools for meetings of the committee beyond planning and minutes (#864).

Covers the tools of ``committee_meeting_tools.py`` against the real API of the test app, as
``tests/test_mcp_committee_write.py`` does: reads answer, a dry run changes nothing in the
database, a real run writes, errors of the API (closed minutes, ``refuse_assistant``, a sitting
that is no general meeting) come through. Groups and names are invented.
"""

# ruff: noqa: F811
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.test_ausschuss_signing import DRAWING, membership_of
from tests.test_mcp_committee_tools import run
from tests.test_mcp_committee_write import September, september
from tests.test_mcp_server import (
    SUBJECT,
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    token,
)
from tutti.config import Settings
from tutti.mcp_server import paging
from tutti.models import (
    CommitteeAttendance,
    CommitteeDecision,
    CommitteeElection,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSignature,
    CommitteeTemplate,
    MeetingStatus,
    SignatureKind,
    SignatureRole,
)
from tutti.modules.ausschuss.assembly import create_assembly_template
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    close_meeting,
    create_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.snapshot import snapshot_checksum

GROUP = {"group": "beispielstadt"}


def args(data: September, **extra: Any) -> dict[str, Any]:
    """Builds the arguments of a meeting tool.

    :param data: The meeting of the tests.
    :param extra: Further arguments.
    :return: Group, meeting id and the rest.
    """
    return {**GROUP, "meeting_id": str(data.meeting.id), **extra}


def meeting_row(db: Session, data: September) -> CommitteeMeeting:
    """Reloads the meeting.

    :param db: Database session.
    :param data: The meeting of the tests.
    :return: The meeting as stored now.
    """
    db.expire_all()
    return db.get(CommitteeMeeting, data.meeting.id)


def assembly_meeting(db: Session, data: September) -> CommitteeMeeting:
    """Makes a general meeting for the group of the tests.

    :param db: Database session, committed at the end.
    :param data: The meeting of the tests (for the group).
    :return: The meeting.
    """
    template, _created = create_assembly_template(db, data.group)
    meeting = create_meeting(
        db,
        data.group,
        MeetingValues(day=date(2027, 6, 1), title="Mitgliederversammlung"),
        template,
    )
    db.commit()
    return meeting


def test_reads_answer(app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp) -> None:
    """Minutes, versions, checks, suggestions, documents and the lists of a quiet group."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        minutes = run(client, idp, "get_minutes", args(data))
        versions = run(client, idp, "list_minutes_versions", args(data))
        checks = run(client, idp, "get_meeting_checks", args(data))
        suggestions = run(client, idp, "suggest_meeting_topics", args(data))
        documents = run(client, idp, "list_meeting_documents", args(data))
        assemblies = run(client, idp, "list_assemblies", GROUP)
        due = run(client, idp, "get_elections_due", GROUP)
        mine = run(client, idp, "list_my_signatures", GROUP)
        no_signatures = call_tool(client, token(idp), "get_signatures", args(data))
    assert minutes["meeting"]["title"] == "Sitzung September"
    assert versions == {"count": 0, "versions": []}
    assert checks["count"] >= 1
    assert suggestions["count"] == 0 and documents["count"] == 0
    assert assemblies["count"] == 0
    assert "seats" in due
    assert mine["count"] == 0 and "Assistent" in mine["hint"]
    assert "404" in error_text(no_signatures) and "Unterschriften" in error_text(no_signatures)


def test_all_general_meetings_are_listed(
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API gives the general meetings in pages, the tool reads them to the end (#1275)."""
    data = september(db_session)
    wanted = {str(assembly_meeting(db_session, data).id) for _ in range(2)}
    monkeypatch.setattr(paging, "MAX_PER_PAGE", 1)
    with mcp_client(app, settings, db_session, idp) as client:
        listed = run(client, idp, "list_assemblies", GROUP)
    assert {row["id"] for row in listed["assemblies"]} == wanted and listed["count"] == 2


def test_update_meeting_dry_run_writes_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A dry run shows before and after, the real run changes the meeting."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "update_meeting", args(data, title="Neuer Titel", chair="Toni"))
        assert meeting_row(db_session, data).title == "Sitzung September"
        empty = call_tool(client, token(idp), "update_meeting", args(data))
        unclear = run(client, idp, "update_meeting", args(data, chair="Max"))
        wrong = call_tool(
            client,
            token(idp),
            "update_meeting",
            args(data, start_time="19:10", dry_run=False),
        )
        written = run(
            client,
            idp,
            "update_meeting",
            args(data, title="Neuer Titel", chair="Toni", dry_run=False),
        )
    assert plan["dry_run"] and plan["would_change"]["title"]["to"] == "Neuer Titel"
    assert "Nichts zu ändern" in error_text(empty)
    assert unclear["written"] is False and "question" in unclear
    assert "422" in error_text(wrong)
    assert written["written"] and meeting_row(db_session, data).title == "Neuer Titel"
    assert meeting_row(db_session, data).chair_membership_id is not None


def test_update_meeting_changes_the_rules_of_a_planned_meeting(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The dry run shows each rule from and to; a started meeting is refused like by the API."""
    data = september(db_session)
    general = assembly_meeting(db_session, data)
    casting = {"rules": {"casting_vote": True}}
    share = {**GROUP, "meeting_id": str(general.id), "rules": {"quorum_mode": "share"}}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "update_meeting", args(data, **casting))
        assert meeting_row(db_session, data).casting_vote is False
        written = run(client, idp, "update_meeting", args(data, **casting, dry_run=False))
        assert meeting_row(db_session, data).casting_vote is True
        planned_share = call_tool(client, token(idp), "update_meeting", share)
        real_share = call_tool(client, token(idp), "update_meeting", {**share, "dry_run": False})
        start_meeting(db_session, meeting_row(db_session, data))
        db_session.commit()
        started = call_tool(client, token(idp), "update_meeting", args(data, **casting))
        real = call_tool(client, token(idp), "update_meeting", args(data, **casting, dry_run=False))
    assert plan["would_change"] == {"rules": {"casting_vote": {"from": False, "to": True}}}
    assert written["written"] is True
    assert "422" in error_text(planned_share) and "422" in error_text(real_share)
    assert "409" in error_text(started) and "409" in error_text(real)


def test_cancel_reinstate_and_delete(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Dry runs change nothing; real runs cancel, reinstate and delete."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "cancel_meeting", args(data))
        assert meeting_row(db_session, data).status == MeetingStatus.PLANNED
        wrong = call_tool(client, token(idp), "reinstate_meeting", args(data))
        run(client, idp, "cancel_meeting", args(data, dry_run=False))
        assert meeting_row(db_session, data).status == MeetingStatus.CANCELLED
        run(client, idp, "reinstate_meeting", args(data, dry_run=False))
        assert meeting_row(db_session, data).status == MeetingStatus.PLANNED
        drop = run(client, idp, "delete_meeting", args(data))
        assert meeting_row(db_session, data) is not None
        run(client, idp, "delete_meeting", args(data, dry_run=False))
        gone = call_tool(client, token(idp), "get_minutes", args(data))
    assert plan["would_cancel"]["title"] == "Sitzung September"
    assert "409" in error_text(wrong)
    assert drop["items"] == 3 and drop["written"] is False
    assert db_session.get(CommitteeMeeting, data.meeting.id) is None
    assert "404" in error_text(gone)


@pytest.mark.parametrize("kept_by", ["version", "number"])
def test_a_meeting_closed_once_is_not_deleted(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, kept_by: str
) -> None:
    """The dry run names the refusal of the API: closed once or a numbered decision (#1112)."""
    data = september(db_session)
    meeting = data.meeting
    if kept_by == "version":
        db_session.add(
            CommitteeMeetingVersion(
                group_id=meeting.group_id,
                meeting_id=meeting.id,
                snapshot={},
                snapshot_sha256="0" * 64,
                reopened_reason="Korrektur",
            )
        )
    else:
        db_session.add(
            CommitteeDecision(
                group_id=meeting.group_id, meeting_id=meeting.id, text="Ja", year=2027, number=7
            )
        )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        answers = [
            call_tool(client, token(idp), "delete_meeting", args(data, dry_run=dry))
            for dry in (True, False)
        ]
    for answer in answers:
        assert "409" in error_text(answer) and "nicht gelöscht werden" in error_text(answer)
    assert meeting_row(db_session, data) is not None


def test_attendances_replace_the_list(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Names resolve over the line-up, the dry run names added and removed, an unclear name asks."""
    data = september(db_session)
    entries = [
        {"name": "Anna", "status": "present"},
        {"name": "Toni", "status": "excused"},
        {"name": "Gast Fremd", "status": "guest"},
    ]
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "set_attendances", args(data, entries=entries))
        assert not list(db_session.scalars(select(CommitteeAttendance)))
        unclear = run(
            client,
            idp,
            "set_attendances",
            args(data, entries=[{"name": "Max", "status": "present"}]),
        )
        written = run(client, idp, "set_attendances", args(data, entries=entries, dry_run=False))
        mine = call_tool(
            client,
            token(idp),
            "set_my_attendance",
            args(data, status="present", dry_run=False),
        )
    db_session.expire_all()
    names = {entry["name"] for entry in written["attendance"]}
    assert plan["dry_run"] and "Gast Fremd" in plan["added"]
    assert "question" in unclear
    assert written["written"] and "Gast Fremd" in names
    assert len(list(db_session.scalars(select(CommitteeAttendance)))) == 3
    assert "422" in error_text(mine)


def test_status_steps_and_the_lock(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Running and review work; closing is no value of the tool; closed minutes answer 403/409."""
    data = september(db_session)
    with mcp_client(app, settings, db_session, idp) as client:
        wrong = call_tool(client, token(idp), "set_meeting_status", args(data, status="review"))
        plan = run(client, idp, "set_meeting_status", args(data, status="running"))
        assert meeting_row(db_session, data).status == MeetingStatus.PLANNED
        run(client, idp, "set_meeting_status", args(data, status="running", dry_run=False))
        run(client, idp, "set_meeting_status", args(data, status="review", dry_run=False))
        assert meeting_row(db_session, data).status == MeetingStatus.REVIEW
        final = call_tool(client, token(idp), "set_meeting_status", args(data, status="final"))
        row = meeting_row(db_session, data)
        row.status = MeetingStatus.FINAL
        db_session.commit()
        locked_dry = call_tool(
            client, token(idp), "set_meeting_status", args(data, status="running")
        )
        reopened = call_tool(
            client,
            token(idp),
            "set_meeting_status",
            args(data, status="review", dry_run=False),
        )
        edited = call_tool(
            client, token(idp), "update_meeting", args(data, title="X", dry_run=False)
        )
    assert "409" in error_text(wrong)
    assert plan["would_change"]["status"] == {"from": "planned", "to": "running"}
    assert final["isError"]
    assert "403" in error_text(locked_dry) and "KI-Assistenten" in error_text(locked_dry)
    assert "403" in error_text(reopened) and "KI-Assistenten" in error_text(reopened)
    assert "409" in error_text(edited)
    assert meeting_row(db_session, data).status == MeetingStatus.FINAL


def test_order_and_save_as_template(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Ordering checks ids in the dry run; a template is made only by the real run."""
    data = september(db_session)
    section_id = str(data.items[0].section_id)
    reversed_items = [str(item.id) for item in reversed(data.items)]
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "order_meeting", args(data, items={section_id: reversed_items}))
        unknown = call_tool(
            client,
            token(idp),
            "order_meeting",
            args(data, items={section_id: [section_id]}),
        )
        nothing = call_tool(client, token(idp), "order_meeting", args(data))
        run(
            client,
            idp,
            "order_meeting",
            args(data, items={section_id: reversed_items}, dry_run=False),
        )
        before = len(list(db_session.scalars(select(CommitteeTemplate))))
        template_plan = run(client, idp, "save_meeting_as_template", args(data, name="Vorlage X"))
        assert len(list(db_session.scalars(select(CommitteeTemplate)))) == before
        made = run(
            client,
            idp,
            "save_meeting_as_template",
            args(data, name="Vorlage X", dry_run=False),
        )
        read = run(client, idp, "get_meeting", args(data))
    assert plan["items"]["Allgemeines"][0] == "Jahresfest"
    assert "404" in error_text(unknown) and "Nichts zu ordnen" in error_text(nothing)
    assert template_plan["written"] is False and made["template"]["name"] == "Vorlage X"
    assert [item["title"] for item in read["agenda"][0]["items"]][0] == "Jahresfest"


def test_elections_of_a_general_meeting(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Create, change and delete a result; a committee sitting and two elected are refused."""
    data = september(db_session)
    general = assembly_meeting(db_session, data)
    path = {**GROUP, "meeting_id": str(general.id)}
    candidates = [
        {"name": "Dora Beispiel", "votes": 9, "elected": True},
        {"name": "Emil Muster", "votes": 3},
    ]
    with mcp_client(app, settings, db_session, idp) as client:
        prep = run(client, idp, "get_assembly_preparation", path)
        sitting = call_tool(
            client,
            token(idp),
            "create_election",
            {**args(data), "office_name": "Kassier", "candidates": candidates},
        )
        two = call_tool(
            client,
            token(idp),
            "create_election",
            {
                **path,
                "office_name": "Kassier",
                "candidates": [
                    {"name": "A", "elected": True},
                    {"name": "B", "elected": True},
                ],
            },
        )
        plan = run(
            client,
            idp,
            "create_election",
            {**path, "office_name": "Kassier", "candidates": candidates},
        )
        assert db_session.scalars(select(CommitteeElection)).first() is None
        made = run(
            client,
            idp,
            "create_election",
            {**path, "office_name": "Kassier", "candidates": candidates, "dry_run": False},
        )
        election_id = made["election"]["id"]
        listed = run(client, idp, "list_elections", path)
        one = run(client, idp, "list_elections", {**path, "election_id": election_id})
        changed_plan = run(
            client,
            idp,
            "update_election",
            {**path, "election_id": election_id, "accepted": True},
        )
        changed = run(
            client,
            idp,
            "update_election",
            {**path, "election_id": election_id, "accepted": True, "dry_run": False},
        )
        drop = run(client, idp, "delete_election", {**path, "election_id": election_id})
        assert db_session.scalars(select(CommitteeElection)).first() is not None
        run(client, idp, "delete_election", {**path, "election_id": election_id, "dry_run": False})
        missing = call_tool(
            client, token(idp), "list_elections", {**path, "election_id": election_id}
        )
        adopt = call_tool(
            client,
            token(idp),
            "call_api",
            {
                "method": "POST",
                "path": f"/committee/meetings/{general.id}/elections/{election_id}/adopt",
                "group": "beispielstadt",
            },
        )
        prepared = run(client, idp, "prepare_elections", path)
    assert prep["assembly"]["rules"]["kind"] == "general_assembly"
    assert "422" in error_text(sitting) and "Mitgliederversammlung" in error_text(sitting)
    assert "422" in error_text(two)
    assert plan["would_create"]["candidates"][0]["name"] == "Dora Beispiel"
    assert listed["count"] == 1 and one["election"]["id"] == election_id
    assert changed_plan["would_change"]["accepted"]["to"] is True
    assert changed["election"]["accepted"] is True
    assert drop["would_delete"]["office"] == "Kassier"
    assert "404" in error_text(missing)
    assert "403" in error_text(adopt)
    assert prepared["written"] is False
    assert db_session.scalars(select(CommitteeElection)).first() is None


def test_signatures_in_signing_hide_the_drawing_and_verify(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Minutes in signing list their lines without drawings and say that a confidential item is
    missing, never which (#1360); verify answers."""
    data = september(db_session)
    chair = membership_of(db_session, SUBJECT)
    meeting = data.meeting
    meeting.chair_membership_id = chair.id
    meeting.minutes_by_name = "Frau Schrift"
    # The member may read it (role Ausschuss), the assistant never
    data.items[0].confidential = True
    secret = data.items[0].title
    start_meeting(db_session, meeting)
    submit_for_review(db_session, meeting)
    close_meeting(db_session, meeting, chair.user, require_signatures=True)
    db_session.add(
        CommitteeSignature(
            group_id=data.group.id,
            meeting_id=meeting.id,
            role=SignatureRole.MINUTES,
            name="Frau Schrift",
            on_device_of_id=chair.user_id,
            on_device_name=chair.user.display_name,
            kind=SignatureKind.DRAWN,
            drawing=DRAWING,
            snapshot_sha256=snapshot_checksum(meeting.snapshot),
        )
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        plain = call_tool(client, token(idp), "get_signatures", args(data))
        checked = run(client, idp, "get_signatures", args(data, verify=True))
    assert not plain["isError"]
    assert DRAWING not in str(plain["content"])
    assert DRAWING not in str(checked)
    assert checked["signatures"] and checked["verify"]
    assert checked["signatures"]["confidential_left_out"] is True
    assert secret not in str(checked)


def test_own_attendance_dry_run_and_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A person of the line-up answers; the dry run checks the state of the minutes."""
    data = september(db_session)
    chair = membership_of(db_session, SUBJECT)
    db_session.add(
        CommitteeAttendance(
            group_id=data.group.id,
            meeting_id=data.meeting.id,
            membership_id=chair.id,
            status="expected",
        )
    )
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "set_my_attendance", args(data, status="online"))
        stored = db_session.scalars(select(CommitteeAttendance)).one()
        assert stored.status == "expected"
        written = run(client, idp, "set_my_attendance", args(data, status="online", dry_run=False))
        meeting_row(db_session, data).status = MeetingStatus.REVIEW
        db_session.commit()
        late = call_tool(client, token(idp), "set_my_attendance", args(data, status="present"))
        meeting_row(db_session, data).status = MeetingStatus.FINAL
        db_session.commit()
        locked = call_tool(client, token(idp), "set_my_attendance", args(data, status="present"))
    db_session.expire_all()
    assert plan["dry_run"] and plan["would_set"] == "online"
    assert written["written"] and written["attendance"]["status"] == "online"
    assert db_session.scalars(select(CommitteeAttendance)).one().status == "online"
    assert "409" in error_text(late)
    assert "409" in error_text(locked)


def test_imported_minutes_do_not_go_back_to_running(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Taken-over minutes refuse planned and running already in the dry run, as the API does."""
    data = september(db_session)
    meeting = meeting_row(db_session, data)
    meeting.imported = True
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        dry = call_tool(client, token(idp), "set_meeting_status", args(data, status="running"))
        real = call_tool(
            client, token(idp), "set_meeting_status", args(data, status="running", dry_run=False)
        )
    assert "409" in error_text(dry) and "übernommene" in error_text(dry)
    assert "422" in error_text(real)


def test_closed_minutes_refuse_delete_and_elections(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """In signing and final, deleting a meeting and every election tool are refused, dry or real."""
    data = september(db_session)
    general = assembly_meeting(db_session, data)
    path = {**GROUP, "meeting_id": str(general.id)}
    candidates = [{"name": "Dora Beispiel", "votes": 9, "elected": True}]
    with mcp_client(app, settings, db_session, idp) as client:
        made = run(
            client,
            idp,
            "create_election",
            {**path, "office_name": "Kassier", "candidates": candidates, "dry_run": False},
        )
        election = {**path, "election_id": made["election"]["id"]}
        for status in (MeetingStatus.SIGNING, MeetingStatus.FINAL):
            general.status = status
            data.meeting.status = status
            db_session.commit()
            attempts = []
            for dry in (True, False):
                attempts += [
                    call_tool(client, token(idp), "delete_meeting", {**args(data), "dry_run": dry}),
                    call_tool(
                        client,
                        token(idp),
                        "create_election",
                        {**path, "office_name": "Wart", "candidates": candidates, "dry_run": dry},
                    ),
                    call_tool(
                        client,
                        token(idp),
                        "update_election",
                        {**election, "accepted": True, "dry_run": dry},
                    ),
                    call_tool(client, token(idp), "delete_election", {**election, "dry_run": dry}),
                ]
            for attempt in attempts:
                assert attempt["isError"], (status, attempt)
                assert any(code in error_text(attempt) for code in ("403", "409")), attempt
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, data.meeting.id) is not None
    assert len(list(db_session.scalars(select(CommitteeElection)))) == 1


def test_prepare_elections_real_run(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """With dry_run=false the rows for the seats due are made."""
    data = september(db_session)
    general = assembly_meeting(db_session, data)
    path = {**GROUP, "meeting_id": str(general.id)}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "prepare_elections", path)
        before = len(list(db_session.scalars(select(CommitteeElection))))
        real = run(client, idp, "prepare_elections", {**path, "dry_run": False})
    db_session.expire_all()
    after = len(list(db_session.scalars(select(CommitteeElection))))
    assert plan["written"] is False
    assert real["written"] is True
    assert after - before == len(real["made"])


def test_assembly_invitation_is_read_as_data_with_the_text(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """The tool gives facts and the finished text of a general meeting, and 404 for a sitting."""
    data = september(db_session)
    general = assembly_meeting(db_session, data)
    general.location = "Vereinsheim Beispielstadt"
    db_session.commit()
    with mcp_client(app, settings, db_session, idp) as client:
        invitation = run(
            client, idp, "get_assembly_invitation", {**GROUP, "meeting_id": str(general.id)}
        )
        sitting = call_tool(client, token(idp), "get_assembly_invitation", args(data))

    assert invitation["location"] == "Vereinsheim Beispielstadt"
    assert invitation["text"].startswith("Einladung zur ordentlichen Mitgliederversammlung")
    assert "404" in error_text(sitting)
