# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for signing the minutes in Tutti (#756, part 1: model, rules and API).

Covers closing into ``signing`` or straight to ``final``, the signatures of the chair and the keeper
(also on the device of the keeper for a person without an account), reopening with revoked
signatures and the kept version, the checksum and ``verify``, the validation of the drawing, the
locks (only for oneself, never an assistant or the MCP server), the overview "Für mich", the
settings of the group and the isolation of groups. Groups, names and dates are invented.
"""

# ruff: noqa: F811
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.api_helpers import API_SUBJECT, FakeIdp, bearer
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_user,
)
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    _limited,
    group,
    idp,
    maintainer,
)
from tests.test_mcp_committee_tools import api
from tests.test_mcp_committee_write import september
from tests.test_mcp_server import SUBJECT, error_text, mcp_client
from tutti.config import Settings
from tutti.groups.membership import remove_member
from tutti.groups.role_admin import Actor
from tutti.models import (
    CommitteeAttendance,
    CommitteeMeeting,
    CommitteeMeetingVersion,
    CommitteeSettings,
    CommitteeSignature,
    CommitteeTopic,
    Group,
    MeetingKind,
    MeetingStatus,
    Membership,
    ObjectEvent,
    SignatureKind,
    SignatureRole,
    User,
)
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.meetings import (
    close_meeting,
    reopen_meeting,
    start_meeting,
    submit_for_review,
)
from tutti.modules.ausschuss.signature_drawing import MAX_DRAWING, checked_drawing
from tutti.modules.ausschuss.signing import (
    SignatureForbidden,
    awaiting_signature,
    needs_signatures,
    required_signers,
    sign_minutes,
    verify,
)
from tutti.modules.ausschuss.snapshot import build_snapshot, snapshot_checksum

DRAWING = "M 10 10 L 40 52.5 C 60 10 80 90 100 40 Q 120 5 140 40 Z"


def membership_of(db: Session, subject: str) -> Membership:
    """Finds the membership of the user behind a token subject.

    :param db: Database session.
    :param subject: OIDC subject.
    :return: The membership.
    """
    return db.scalars(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(User.oidc_subject == subject)
    ).one()


def reviewed(
    db: Session,
    group: Group,
    *,
    chair: Membership | str | None = None,
    keeper: Membership | str | None = None,
    lines: list[str] | None = None,
) -> CommitteeMeeting:
    """Creates a meeting in ``review`` with a chair and a keeper of the minutes.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param chair: A member, a free-text name or nobody.
    :param keeper: A member, a free-text name or nobody.
    :param lines: Lines to sign; the default lines (chair, minutes) when left out.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db, group)
    for prefix, person in (("chair", chair), ("minutes_by", keeper)):
        if isinstance(person, Membership):
            setattr(meeting, f"{prefix}_membership_id", person.id)
        elif person is not None:
            setattr(meeting, f"{prefix}_name", person)
    if lines is not None:
        meeting.signature_lines = lines
    start_meeting(db, meeting)
    submit_for_review(db, meeting)
    db.commit()
    return meeting


def close(client: TestClient, headers: dict[str, str], meeting: CommitteeMeeting) -> dict[str, Any]:
    """Closes the minutes through the API.

    :param client: Test client.
    :param headers: Authorization header of a member with ``ausschuss.freigeben``.
    :param meeting: The meeting in ``review``.
    :return: The meeting as the API answers.
    """
    response = client.post(
        f"{BASE}/meetings/{meeting.id}/status", headers=headers, json={"status": "final"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def state(client: TestClient, headers: dict[str, str], meeting: CommitteeMeeting) -> dict[str, Any]:
    """Reads the signatures of a meeting.

    :param client: Test client.
    :param headers: Authorization header.
    :param meeting: The meeting.
    :return: The answer of ``GET …/signatures``.
    """
    response = client.get(f"{BASE}/meetings/{meeting.id}/signatures", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def sign(
    client: TestClient,
    headers: dict[str, str],
    meeting: CommitteeMeeting,
    role: str,
    sha: str,
    **extra: Any,
) -> Any:
    """Posts a signature.

    :param client: Test client.
    :param headers: Authorization header.
    :param meeting: The meeting.
    :param role: ``chair`` or ``minutes``.
    :param sha: Checksum of the snapshot seen.
    :param extra: Further fields of the body (``kind``, ``svg``).
    :return: The response.
    """
    body = {"role": role, "snapshot_sha256": sha, "svg": DRAWING, **extra}
    return client.post(f"{BASE}/meetings/{meeting.id}/signatures", headers=headers, json=body)


# --- Closing: signing or final ----------------------------------------------------------------


def test_closing_without_a_named_person_goes_straight_to_final(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Lines to sign but nobody named (or no lines at all) leave nothing to wait for."""
    nobody = reviewed(db_session, group)
    no_lines = reviewed(db_session, group, chair="Ben Vorsitz", lines=[])
    only_other = reviewed(db_session, group, chair="Ben Vorsitz", lines=["other"])

    assert [
        close(client, maintainer, each)["status"] for each in (nobody, no_lines, only_other)
    ] == [
        "final",
        "final",
        "final",
    ]


def test_closing_with_a_named_person_waits_for_the_signatures(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The minutes become ``signing``, locked, with the snapshot and its checksum."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)

    assert close(client, maintainer, meeting)["status"] == "signing"

    db_session.expire_all()
    assert needs_signatures(db_session, meeting) is True
    shown = state(client, maintainer, meeting)
    assert shown["status"] == "signing"
    assert shown["snapshot_sha256"] == snapshot_checksum(meeting.snapshot)
    assert shown["complete"] is False
    assert [
        (each["role"], each["person"], each["signed"], each["on_device"])
        for each in shown["required"]
    ] == [
        ("chair", "Ben Vorsitz", False, True),
        ("minutes", keeper.user.display_name, False, False),
    ]
    assert all(each["can_sign"] for each in shown["required"])
    locked = client.patch(
        f"{BASE}/meetings/{meeting.id}", headers=maintainer, json={"title": "Neu"}
    )
    assert locked.status_code == 409


def test_a_general_meeting_calls_the_chair_the_leader(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The chair line of a general meeting is the leader of the assembly (#755)."""
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    meeting.kind = MeetingKind.GENERAL_ASSEMBLY
    db_session.commit()

    labels = [each.label for each in required_signers(db_session, meeting)]

    assert labels == ["Versammlungsleitung"]


# --- The acceptance: signing on one device, reopening -----------------------------------------


def test_chair_without_account_and_keeper_sign_on_one_device_and_the_minutes_become_final(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The keeper signs for themselves, then for the chair without an account; then ``final``."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    first = sign(client, maintainer, meeting, "chair", sha)
    assert first.status_code == 201, first.text
    assert first.json()["status"] == "signing"
    second = sign(client, maintainer, meeting, "minutes", sha)
    assert second.status_code == 201, second.text

    done = second.json()
    assert done["status"] == "final"
    assert done["complete"] is True
    chair, minutes = done["signatures"]
    assert (chair["role"], chair["person"], chair["on_device_name"]) == (
        "chair",
        "Ben Vorsitz",
        keeper.user.display_name,
    )
    assert (minutes["role"], minutes["on_device_name"]) == ("minutes", None)
    assert chair["drawing"] == minutes["drawing"] == DRAWING
    assert {chair["snapshot_sha256"], minutes["snapshot_sha256"]} == {sha}
    stored = db_session.scalars(select(CommitteeSignature)).all()
    by_role = {each.role: each for each in stored}
    assert by_role[SignatureRole.CHAIR].signed_by_id is None
    assert by_role[SignatureRole.CHAIR].on_device_of_id == keeper.user_id
    assert by_role[SignatureRole.MINUTES].signed_by_id == keeper.user_id
    assert by_role[SignatureRole.MINUTES].on_device_of_id is None
    events = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "signed"
        )
    ).all()
    assert sorted(event.data["role"] for event in events) == ["chair", "minutes"]
    final = client.get(f"{BASE}/meetings/{meeting.id}/verify", headers=maintainer).json()
    assert final["ok"] is True
    assert final["missing"] == []
    assert all(each["matches"] for each in final["signatures"])


def test_reopening_revokes_the_signatures_and_keeps_the_old_version(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Every signature is revoked with the reason, the old text and its signatures stay readable."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    sign(client, maintainer, meeting, "chair", sha)
    sign(client, maintainer, meeting, "minutes", sha)

    reopened = client.post(
        f"{BASE}/meetings/{meeting.id}/status",
        headers=maintainer,
        json={"status": "review", "reason": "Beschluss 2 war falsch"},
    )

    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "review"
    # Minutes that are not closed have no signature page, as on the web
    assert (
        client.get(f"{BASE}/meetings/{meeting.id}/signatures", headers=maintainer).status_code
        == 404
    )
    assert {
        (each.role.value, each.revoked_reason)
        for each in db_session.scalars(
            select(CommitteeSignature).where(CommitteeSignature.meeting_id == meeting.id)
        )
    } == {("chair", "Beschluss 2 war falsch"), ("minutes", "Beschluss 2 war falsch")}
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "reopened"
        )
    ).one()
    assert event.data["snapshot_sha256"] == sha
    assert event.data["revoked_signatures"] == 2
    assert {each["role"] for each in event.data["revoked"]} == {"chair", "minutes"}
    versions = client.get(f"{BASE}/meetings/{meeting.id}/versions", headers=maintainer).json()
    assert [(each["snapshot_sha256"], each["reopened_reason"]) for each in versions] == [
        (sha, "Beschluss 2 war falsch")
    ]
    assert sorted(each["role"] for each in versions[0]["signatures"]) == ["chair", "minutes"]
    old = client.get(
        f"{BASE}/meetings/{meeting.id}/versions/{versions[0]['id']}/minutes", headers=maintainer
    )
    assert old.status_code == 200, old.text
    assert old.json()["meeting"]["status"] == "superseded"
    assert old.json()["meeting"]["snapshot_sha256"] == sha

    # Closing again writes a new snapshot; the signatures are asked again and the old stay revoked
    again = close(client, maintainer, meeting)
    assert again["status"] == "signing"
    new = state(client, maintainer, meeting)
    assert [each["signed"] for each in new["required"]] == [False, False]
    assert len(new["revoked"]) == 2


def test_signing_settings_default_and_the_partial_unique_index(
    db_session: Session, group: Group
) -> None:
    """The database allows one valid signature per role; revoked ones do not count."""
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    close_meeting(db_session, meeting, make_user(db_session), require_signatures=True)
    columns = {
        column["name"]
        for column in inspect(db_session.get_bind()).get_columns("committee_signatures")
    }
    assert {"on_device_of_id", "on_device_name"} <= columns

    def add(revoked: bool = False) -> None:
        """Adds a chair signature of the meeting.

        :param revoked: Whether it is a revoked one.
        """
        from tutti.models.base import utc_now

        db_session.add(
            CommitteeSignature(
                group_id=group.id,
                meeting_id=meeting.id,
                role=SignatureRole.CHAIR,
                name="Ben Vorsitz",
                kind=SignatureKind.CONFIRMED,
                snapshot_sha256="a" * 64,
                revoked_at=utc_now() if revoked else None,
            )
        )
        db_session.flush()

    add(revoked=True)
    add(revoked=True)
    add()
    with pytest.raises(IntegrityError), db_session.begin_nested():
        add()


# --- Who may sign -----------------------------------------------------------------------------


def test_nobody_signs_for_another_person_with_an_account(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """A member with the right to read signs only their own line: 403 for the line of another."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.lesen")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair=chair, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    # The keeper (with every right) cannot sign the line of the chair, who has an account
    refused = sign(client, maintainer, meeting, "chair", sha)
    assert refused.status_code == 403
    assert "für dich selbst" in refused.json()["detail"]["message"]
    shown = state(client, maintainer, meeting)
    assert [(each["role"], each["can_sign"]) for each in shown["required"]] == [
        ("chair", False),
        ("minutes", True),
    ]
    # The chair cannot sign the line of the keeper either, but their own
    assert sign(client, chair_headers, meeting, "minutes", sha).status_code == 403
    own = sign(client, chair_headers, meeting, "chair", sha)
    assert own.status_code == 201, own.text
    assert own.json()["signatures"][0]["on_device_name"] is None
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.SIGNING
    assert sign(client, maintainer, meeting, "minutes", sha).json()["status"] == "final"


def test_a_person_without_an_account_signs_only_on_the_device_of_the_keeper(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """Another reader cannot sign for them; the group can switch the device off."""
    other_headers, _ = _limited(db_session, group, idp, "sub-other", "ausschuss.lesen")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    assert sign(client, other_headers, meeting, "chair", sha).status_code == 403
    assert (
        client.put(
            f"{BASE}/signing-settings",
            headers=maintainer,
            json={"sign_without_drawing": False, "sign_on_device": False},
        ).status_code
        == 200
    )
    switched_off = sign(client, maintainer, meeting, "chair", sha)
    assert switched_off.status_code == 403
    assert state(client, maintainer, meeting)["required"][0]["can_sign"] is False
    assert db_session.scalars(select(CommitteeSignature)).all() == []


def test_a_keeper_without_an_account_cannot_collect_signatures(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """With nobody holding the device a line of a person without an account stays open."""
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper="Frau Schrift")
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    assert sign(client, maintainer, meeting, "chair", sha).status_code == 403
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 403


def test_somebody_not_concerned_sees_nothing(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """Without the right to read and without a line to sign the meeting does not exist (404)."""
    own_headers, _ = _limited(db_session, group, idp, "sub-own", "ausschuss.eigene")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    path = f"{BASE}/meetings/{meeting.id}"

    assert client.get(f"{path}/signatures", headers=own_headers).status_code == 404
    assert client.get(f"{path}/verify", headers=own_headers).status_code == 404
    assert sign(client, own_headers, meeting, "chair", sha).status_code == 404


def test_a_person_with_only_the_own_right_signs_and_sees_the_open_line(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """``ausschuss.eigene`` alone is enough to be asked, to see the line and to sign it."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    meeting = reviewed(db_session, group, chair=chair)
    close(client, maintainer, meeting)

    mine = client.get(f"{BASE}/mine/signatures", headers=chair_headers)
    assert mine.status_code == 200, mine.text
    assert [(each["meeting_id"], each["role"], each["on_device"]) for each in mine.json()] == [
        (str(meeting.id), "chair", False)
    ]
    sha = state(client, chair_headers, meeting)["snapshot_sha256"]
    assert sign(client, chair_headers, meeting, "chair", sha).json()["status"] == "final"
    assert client.get(f"{BASE}/mine/signatures", headers=chair_headers).json() == []


def test_a_signer_without_the_reading_right_reads_the_closed_minutes(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """Whoever has to sign reads what they sign, as on the web page: only while closed, without
    confidential items and without the work of the committee around the meeting (#1352)."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    other_headers, _ = _limited(db_session, group, idp, "sub-own", "ausschuss.eigene")
    none_headers, _ = _limited(db_session, group, idp, "sub-none", "noten.lesen")
    meeting = reviewed(db_session, group, chair=chair)
    foreign = reviewed(db_session, group, chair="Ben Vorsitz")
    path = f"{BASE}/meetings/{meeting.id}/minutes"
    # A stored snapshot with everything the web page leaves out, and a confidential item
    snapshot = build_snapshot(db_session, meeting)
    section = str(uuid.uuid4())
    snapshot["sections"] = [{"id": section, "name": "Berichte", "position": 1, "blocks": []}]
    snapshot["items"] = [
        {
            "id": str(uuid.uuid4()),
            "section_id": section,
            "title": title,
            "position": position,
            "outcome": "done",
            "confidential": title == "Geheim",
        }
        for position, title in enumerate(("Geheim", "Kasse"), start=1)
    ]
    topic = CommitteeTopic(group_id=group.id, title="Neues Zelt")
    db_session.add(topic)
    db_session.commit()
    snapshot["deferred_topics"] = [
        {
            "id": str(topic.id),
            "title": topic.title,
            "description": None,
            "rubric": None,
            "requested_by": None,
            "wanted_for": None,
            "confidential": False,
        }
    ]

    snapshot["tasks"] = [
        {
            "id": str(uuid.uuid4()),
            "meeting_id": str(meeting.id),
            "title": "Zelt bestellen",
            "note": "Nur für den Ausschuss",
            "due_on": None,
            "status": "open",
            "completed_at": None,
            "assignees": [],
            "confidential": False,
        }
    ]
    snapshot["meeting"]["online_url"] = "https://example.org/raum"

    # Not closed yet: only readers
    assert client.get(path, headers=chair_headers).status_code == 403
    assert client.get(path, headers=maintainer).status_code == 200
    close(client, maintainer, meeting)
    close(client, maintainer, foreign)
    db_session.expire_all()
    meeting.snapshot = snapshot
    db_session.commit()

    def read(headers: dict[str, str]) -> dict[str, Any]:
        """Reads the closed minutes."""
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    seen, full = read(chair_headers), read(maintainer)
    shown = state(client, chair_headers, meeting)
    assert seen["meeting"]["snapshot_sha256"] == shown["snapshot_sha256"]
    titles = [each["title"] for part in seen["sections"] for each in part["items"]]
    assert titles == ["Kasse"]
    assert [each["title"] for each in full["deferred_topics"]] == ["Neues Zelt"]
    for key in (
        "appointments",
        "birthdays",
        "links",
        "decision_links",
        "deferred_topics",
        "wanted_topics",
    ):
        assert seen[key] == [], key
    assert [(each["title"], each["note"]) for each in seen["tasks"]] == [("Zelt bestellen", None)]
    assert full["tasks"][0]["note"] == "Nur für den Ausschuss"
    assert (seen["meeting"]["online_url"], full["meeting"]["online_url"]) == (
        None,
        "https://example.org/raum",
    )
    # Everybody else gets the same 403 as before, whether the meeting exists or not
    for headers, meeting_id in (
        (other_headers, meeting.id),
        (none_headers, meeting.id),
        (chair_headers, foreign.id),
        (chair_headers, uuid.uuid4()),
    ):
        response = client.get(f"{BASE}/meetings/{meeting_id}/minutes", headers=headers)
        assert response.status_code == 403
    # Signed: still readable, as on the web. Reopened: the draft is for readers only again
    signed = sign(client, chair_headers, meeting, "chair", shown["snapshot_sha256"])
    assert signed.json()["status"] == "final"
    assert read(chair_headers)["meeting"]["status"] == "final"
    reopened = client.post(
        f"{BASE}/meetings/{meeting.id}/status",
        headers=maintainer,
        json={"status": "review", "reason": "Korrektur"},
    )
    assert reopened.status_code == 200, reopened.text
    assert client.get(path, headers=chair_headers).status_code == 403


def test_the_signatures_say_that_confidential_items_are_missing(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """A signer learns that there is more than they read, not what (#1360)."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    reader_headers, _ = _limited(
        db_session, group, idp, "sub-all", "ausschuss.lesen", "ausschuss.vertraulich"
    )
    meeting = reviewed(db_session, group, chair=chair)
    section = make_committee_section(db_session, group, meeting)
    item = make_committee_item(db_session, group, section, "Ehrung Ben")
    db_session.commit()
    close(client, maintainer, meeting)

    assert state(client, chair_headers, meeting)["confidential_left_out"] is False
    # Flagged after closing: the minutes leave it out from now on, and so says the answer
    item.confidential = True
    db_session.commit()
    shown = state(client, chair_headers, meeting)
    assert shown["confidential_left_out"] is True
    assert "Ehrung" not in str(shown)
    assert state(client, reader_headers, meeting)["confidential_left_out"] is False


def test_a_signer_of_a_general_meeting_sees_head_counts_only(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The names of who came to a general meeting stay with the readers, as on the web (#1352)."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    meeting = reviewed(db_session, group, chair=chair)
    meeting.kind = MeetingKind.GENERAL_ASSEMBLY
    meeting.voters_present = 42
    db_session.add(
        CommitteeAttendance(group_id=group.id, meeting_id=meeting.id, name="Ben Beispiel")
    )
    db_session.commit()
    close(client, maintainer, meeting)

    path = f"{BASE}/meetings/{meeting.id}/minutes"
    seen = client.get(path, headers=chair_headers).json()
    full = client.get(path, headers=maintainer).json()

    assert [each["name"] for each in full["attendance"]] == ["Ben Beispiel"]
    assert seen["attendance"] == []
    assert seen["meeting"]["assembly"]["voters_present"] == 42


def test_the_signatures_say_whether_a_drawing_is_needed(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The setting of the group reaches a signer who may not read the settings (#1352)."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    meeting = reviewed(db_session, group, chair=chair)
    close(client, maintainer, meeting)

    assert client.get(f"{BASE}/signing-settings", headers=chair_headers).status_code == 403
    assert state(client, chair_headers, meeting)["sign_without_drawing"] is False
    db_session.add(CommitteeSettings(group_id=group.id, sign_without_drawing=True))
    db_session.commit()
    assert state(client, chair_headers, meeting)["sign_without_drawing"] is True


def test_the_keeper_is_asked_for_the_lines_on_the_device(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The overview lists the own line and the line of a person without an account."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)

    waiting = awaiting_signature(db_session, group, keeper.user, keeper)

    assert [(each.role.value, each.person, each.on_device) for each in waiting] == [
        ("chair", "Ben Vorsitz", True),
        ("minutes", keeper.user.display_name, False),
    ]
    _, outsider = _limited(db_session, group, idp, "sub-outsider", "ausschuss.eigene")
    assert awaiting_signature(db_session, group, outsider.user, outsider) == []


# --- The checksum -----------------------------------------------------------------------------


def test_a_stale_checksum_is_a_conflict_and_so_is_a_second_signature(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A signature never covers a text the person did not see; each line is signed once."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    stale = sign(client, maintainer, meeting, "minutes", "0" * 64)
    assert stale.status_code == 409
    assert "geändert" in stale.json()["detail"]["message"]
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201
    # The meeting is final now: nothing waits any more
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 409


def test_a_second_signature_of_a_line_in_signing_is_a_conflict(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """While the other line is open the signed one cannot be signed again."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201
    again = sign(client, maintainer, meeting, "minutes", sha)

    assert again.status_code == 409
    assert "schon unterschrieben" in again.json()["detail"]["message"]


def test_nothing_to_sign_before_closing_and_for_other_roles(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Minutes in review wait for nothing; ``other`` and a line without a person have no signer."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper, lines=["minutes", "other", "chair"])
    sha = "a" * 64

    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 404
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert [each["role"] for each in state(client, maintainer, meeting)["required"]] == ["minutes"]
    assert sign(client, maintainer, meeting, "chair", sha).status_code == 422
    assert sign(client, maintainer, meeting, "other", sha).status_code == 422


def test_a_change_of_the_snapshot_in_the_database_shows_in_verify(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """``verify`` compares the stored checksums with the snapshot as stored now."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    sign(client, maintainer, meeting, "chair", sha)
    sign(client, maintainer, meeting, "minutes", sha)
    path = f"{BASE}/meetings/{meeting.id}/verify"
    assert client.get(path, headers=maintainer).json()["ok"] is True

    db_session.execute(
        text(
            "UPDATE committee_meetings SET snapshot = jsonb_set(snapshot, '{meeting,title}', "
            "'\"Heimlich geändert\"') WHERE id = :id"
        ),
        {"id": meeting.id},
    )
    db_session.expire_all()
    checked = client.get(path, headers=maintainer).json()

    assert checked["ok"] is False
    assert checked["snapshot_sha256"] != sha
    assert [each["matches"] for each in checked["signatures"]] == [False, False]
    assert verify(db_session, db_session.get(CommitteeMeeting, meeting.id)).ok is False


def test_the_checksum_does_not_depend_on_the_order_of_keys(
    db_session: Session, group: Group
) -> None:
    """The stored snapshot (JSONB reorders keys) has the checksum computed on closing."""
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    closed = close_meeting(db_session, meeting, make_user(db_session), require_signatures=True)
    before = snapshot_checksum(closed.snapshot)
    db_session.commit()
    db_session.expire_all()

    assert snapshot_checksum(db_session.get(CommitteeMeeting, meeting.id).snapshot) == before


# --- The drawing ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("M 0 0 L 10 5", "M 0 0 L 10 5"),
        ("M0 0L10 5C1 2 3 4 5 6Q1 2 3 4Z", "M 0 0 L 10 5 C 1 2 3 4 5 6 Q 1 2 3 4 Z"),
        ("  M 1.5,2.25 L 3 -4 5 6  ", "M 1.5 2.25 L 3 -4 5 6"),
        ("M 0 0 L 1-1", "M 0 0 L 1 -1"),
    ],
)
def test_a_path_is_taken_in_one_plain_form(given: str, stored: str) -> None:
    """Path data with the allowed commands is normalised."""
    assert checked_drawing(given) == stored


@pytest.mark.parametrize(
    "given",
    [
        None,
        "",
        "   ",
        '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
        "M 0 0 L 1 1 <script>alert(1)</script>",
        'M 0 0 L 1 1" onmouseover="alert(1)',
        "javascript:alert(1)",
        "M 0 0 L 1 1 &#x41;",
        "url(#x)",
        "M 0 0 H 5",
        "m 0 0 l 1 1",
        "M 0 0 A 1 1 0 0 1 5 5",
        "L 1 1",
        "M 0 0 L 10",
        "M 0 0 C 1 2 3 4 5",
        "M L 1 1",
        "M 0 0 Z 5",
        "M 0 0 L 1e5 2",
        "M 0 0 L 1.2.3 4",
        "M 0 0 L 100001 5",
        "M 0 0 L NaN 5",
        "M 0 0 L 1 1\nM 2 2 x",
        "M" + " 1 1" * (MAX_DRAWING // 4),
    ],
)
def test_markup_and_everything_but_path_data_is_refused(given: str | None) -> None:
    """No script, markup, attribute, reference or other command gets through."""
    with pytest.raises(CommitteeError):
        checked_drawing(given)


def test_the_api_refuses_a_bad_drawing_and_stores_nothing(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A drawing with markup is a 422 (and a very long one too), the line stays open."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]

    for bad in ("<script>alert(1)</script>", "M 0 0 L 1 1 <b>", "", None):
        assert sign(client, maintainer, meeting, "minutes", sha, svg=bad).status_code == 422
    assert (
        sign(
            client, maintainer, meeting, "minutes", sha, svg="M 0 0" + " 1" * MAX_DRAWING
        ).status_code
        == 422
    )
    assert db_session.scalars(select(CommitteeSignature)).all() == []
    assert state(client, maintainer, meeting)["complete"] is False


def test_a_confirmation_without_drawing_only_where_the_group_allows_it(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The default needs a drawing; the setting needs the right to maintain the templates."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    path = f"{BASE}/signing-settings"
    writer, _ = _limited(
        db_session, group, idp, "sub-writer", "ausschuss.lesen", "ausschuss.schreiben"
    )

    assert client.get(path, headers=writer).json() == {
        "sign_without_drawing": False,
        "sign_on_device": True,
    }
    assert client.put(path, headers=writer, json={"sign_without_drawing": True}).status_code == 403
    assert (
        sign(client, maintainer, meeting, "minutes", sha, kind="confirmed", svg=None).status_code
        == 422
    )
    put = client.put(path, headers=maintainer, json={"sign_without_drawing": True})
    assert put.json() == {"sign_without_drawing": True, "sign_on_device": True}
    assert db_session.get(CommitteeSettings, group.id).sign_without_drawing is True
    assert sign(client, maintainer, meeting, "minutes", sha, kind="confirmed").status_code == 422
    done = sign(client, maintainer, meeting, "minutes", sha, kind="confirmed", svg=None)

    assert done.status_code == 201, done.text
    assert done.json()["status"] == "final"
    assert (done.json()["signatures"][0]["kind"], done.json()["signatures"][0]["drawing"]) == (
        "confirmed",
        None,
    )


# --- Assistants and the MCP server ------------------------------------------------------------


def test_the_service_refuses_an_assistant(db_session: Session, group: Group) -> None:
    """The second lock: even a service call marked as an assistant never signs."""
    keeper = make_user(db_session, "Frau Schrift")
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    closed = close_meeting(db_session, meeting, keeper, require_signatures=True)

    with pytest.raises(SignatureForbidden):
        sign_minutes(
            db_session,
            group,
            closed,
            keeper,
            role=SignatureRole.CHAIR,
            kind=SignatureKind.DRAWN,
            drawing=DRAWING,
            snapshot_sha256=snapshot_checksum(closed.snapshot),
            assistant=True,
        )


def test_the_mcp_server_never_signs_and_never_sees_a_drawing(
    app: Any, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Through ``call_api`` signing is 403 for the chair themselves, and drawings stay empty."""
    data = september(db_session)
    chair = membership_of(db_session, SUBJECT)
    meeting = data.meeting
    meeting.chair_membership_id = chair.id
    meeting.minutes_by_name = "Frau Schrift"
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
    sha = snapshot_checksum(meeting.snapshot)
    path = f"/committee/meetings/{meeting.id}/signatures"

    with mcp_client(app, settings, db_session, idp) as test_client:
        refused = api(
            test_client,
            idp,
            "POST",
            path,
            body={"role": "chair", "svg": DRAWING, "snapshot_sha256": sha},
        )
        read = api(test_client, idp, "GET", path)
        mine = api(test_client, idp, "GET", "/committee/mine/signatures")

    assert "403" in error_text(refused)
    assert "KI-Assistenten" in error_text(refused)
    assert not read["isError"]
    assert DRAWING not in str(read["content"])
    assert '"drawing": null' in str(read["content"]) or '"drawing":null' in str(read["content"])
    assert not mine["isError"]
    assert "chair" not in str(mine["content"])
    db_session.expire_all()
    assert db_session.get(CommitteeMeeting, meeting.id).status == MeetingStatus.SIGNING
    assert len(db_session.scalars(select(CommitteeSignature)).all()) == 1
    assert db_session.scalar(select(CommitteeMeetingVersion.id)) is None


# --- Isolation of groups ----------------------------------------------------------------------


def test_a_meeting_of_another_group_answers_404_everywhere(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Signatures, verification and versions of a foreign meeting do not exist."""
    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    foreign = reviewed(db_session, other, chair="Ben Vorsitz")
    close_meeting(db_session, foreign, make_user(db_session), require_signatures=True)
    db_session.commit()
    path = f"{BASE}/meetings/{foreign.id}"
    unknown = f"{BASE}/meetings/{uuid.uuid4()}"

    for each in (path, unknown):
        assert client.get(f"{each}/signatures", headers=maintainer).status_code == 404
        assert client.get(f"{each}/verify", headers=maintainer).status_code == 404
        assert client.get(f"{each}/versions", headers=maintainer).status_code == 404
        assert sign(client, maintainer, foreign, "chair", "a" * 64).status_code in (404, 422)
    assert (
        client.post(
            f"{path}/signatures",
            headers=maintainer,
            json={"role": "chair", "svg": DRAWING, "snapshot_sha256": "a" * 64},
        ).status_code
        == 404
    )


def test_reopening_a_meeting_keeps_versions_apart_per_meeting(
    db_session: Session, group: Group
) -> None:
    """The version belongs to its meeting and group and goes with the meeting when it is deleted."""
    user = make_user(db_session, "Frau Schrift")
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    other = reviewed(db_session, group, chair="Ben Vorsitz")
    for each in (meeting, other):
        close_meeting(db_session, each, user, require_signatures=True)
    reopen_meeting(db_session, meeting, "Fehler")

    versions = db_session.scalars(select(CommitteeMeetingVersion)).all()

    assert [(each.meeting_id, each.group_id) for each in versions] == [(meeting.id, group.id)]
    assert versions[0].snapshot_sha256 and versions[0].reopened_reason == "Fehler"


def test_bearer_without_a_membership_is_refused(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """A token of somebody outside the group gets nothing."""
    meeting = reviewed(db_session, group, chair="Ben Vorsitz")
    stranger = bearer(idp.token(sub="sub-stranger", email="stranger@example.org"))

    response = client.get(f"{BASE}/meetings/{meeting.id}/signatures", headers=stranger)

    assert response.status_code in (403, 404)


# --- Drawings only for the own signature, reading rules, versions, field checksums (#756) -----


def test_the_drawing_is_only_given_for_the_own_signature(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """Chair and keeper each see their own drawing; the other one, and a device signature of the
    keeper, show ``null`` to the others."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.lesen")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair=chair, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, chair_headers, meeting, "chair", sha).status_code == 201
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201

    def drawings(headers: dict[str, str]) -> dict[str, str | None]:
        """Reads the drawing per role as the caller sees it."""
        return {
            each["role"]: each["drawing"] for each in state(client, headers, meeting)["signatures"]
        }

    assert drawings(chair_headers) == {"chair": DRAWING, "minutes": None}
    assert drawings(maintainer) == {"chair": None, "minutes": DRAWING}


def test_a_signature_given_on_the_device_shows_its_drawing_to_the_keeper_only(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The keeper held the device for the chair without an account: they see it, others do not;
    after reopening the same holds in ``…/versions``."""
    other_headers, _ = _limited(db_session, group, idp, "sub-other", "ausschuss.lesen")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, maintainer, meeting, "chair", sha).status_code == 201

    mine = state(client, maintainer, meeting)["signatures"][0]
    theirs = state(client, other_headers, meeting)["signatures"][0]
    assert mine["drawing"] == DRAWING
    assert theirs["drawing"] is None

    reopened = client.post(
        f"{BASE}/meetings/{meeting.id}/status",
        headers=maintainer,
        json={"status": "review", "reason": "Korrektur"},
    )
    assert reopened.status_code == 200, reopened.text
    own = client.get(f"{BASE}/meetings/{meeting.id}/versions", headers=maintainer).json()
    foreign = client.get(f"{BASE}/meetings/{meeting.id}/versions", headers=other_headers).json()
    assert own[0]["signatures"][0]["drawing"] == DRAWING
    assert foreign[0]["signatures"][0]["drawing"] is None


def test_signatures_are_only_read_for_closed_minutes_and_revoked_ones_only_by_readers(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """As on the web: 404 in ``review``; a person asked to sign (``ausschuss.eigene``) sees no
    revoked signatures, a reader does."""
    chair_headers, chair = _limited(db_session, group, idp, "sub-chair", "ausschuss.eigene")
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair=chair, keeper=keeper)
    for headers in (maintainer, chair_headers):
        path = f"{BASE}/meetings/{meeting.id}"
        assert client.get(f"{path}/signatures", headers=headers).status_code == 404
        assert client.get(f"{path}/verify", headers=headers).status_code == 404
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, chair_headers, meeting, "chair", sha).status_code == 201
    assert (
        client.post(
            f"{BASE}/meetings/{meeting.id}/status",
            headers=maintainer,
            json={"status": "review", "reason": "Korrektur"},
        ).status_code
        == 200
    )
    close(client, maintainer, meeting)

    assert len(state(client, maintainer, meeting)["revoked"]) == 1
    assert state(client, chair_headers, meeting)["revoked"] == []


def test_two_closings_of_an_unchanged_text_keep_their_signatures_apart(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The same snapshot is closed and reopened twice: each version lists only its own signature."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper, lines=["minutes"])
    for reason in ("Erstens", "Zweitens"):
        close(client, maintainer, meeting)
        sha = state(client, maintainer, meeting)["snapshot_sha256"]
        assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201
        client.post(
            f"{BASE}/meetings/{meeting.id}/status",
            headers=maintainer,
            json={"status": "review", "reason": reason},
        )

    versions = client.get(f"{BASE}/meetings/{meeting.id}/versions", headers=maintainer).json()

    assert [each["reopened_reason"] for each in versions] == ["Zweitens", "Erstens"]
    assert [[sig["revoked_reason"] for sig in each["signatures"]] for each in versions] == [
        ["Zweitens"],
        ["Erstens"],
    ]
    db_session.expire_all()
    rows = db_session.scalars(select(CommitteeSignature)).all()
    assert len({row.meeting_version_id for row in rows}) == 2 and None not in {
        row.meeting_version_id for row in rows
    }


def test_a_changed_signature_shows_in_verify(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The checksum over the fields turns red when the drawing, the person or the time changes."""
    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, keeper=keeper, lines=["minutes"])
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201
    path = f"{BASE}/meetings/{meeting.id}/verify"
    assert client.get(path, headers=maintainer).json()["ok"] is True

    db_session.execute(text("UPDATE committee_signatures SET drawing = 'M 1 1 L 2 2 Z'"))
    db_session.commit()

    shown = client.get(path, headers=maintainer).json()
    assert shown["ok"] is False
    assert [each["matches"] for each in shown["signatures"]] == [False]
    db_session.expire_all()
    check = verify(db_session, meeting).checks[0]
    assert (check.snapshot_matches, check.fields_match) == (True, False)


def test_signatures_stay_valid_when_the_people_leave(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """After a change of the board the minutes of the old one must not count as changed (#1086)."""
    keeper = membership_of(db_session, API_SUBJECT)
    headers, chair = _limited(
        db_session, group, idp, "sub-chair", "ausschuss.lesen", "ausschuss.eigene"
    )
    meeting = reviewed(db_session, group, chair=chair, keeper=keeper)
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, headers, meeting, "chair", sha).status_code == 201
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201
    name, user = chair.user.display_name, chair.user
    user.display_name = "Heißt jetzt anders"
    db_session.commit()

    remove_member(db_session, group, chair, Actor.of(keeper.user))
    db_session.flush()
    db_session.delete(user)
    db_session.commit()

    path = f"{BASE}/meetings/{meeting.id}/verify"
    shown = client.get(path, headers=maintainer).json()
    assert shown["ok"] is True
    # The name under the minutes is the one it was signed with
    assert {each["role"]: each["person"] for each in shown["signatures"]}["chair"] == name


@pytest.mark.parametrize(
    "change",
    [
        "name = 'Jemand Anderes', membership_id = NULL",
        "signer_name = 'Jemand Anderes'",
        "signer_account_ref = NULL",
        "membership_id = (SELECT id FROM memberships WHERE id <> membership_id LIMIT 1)",
        "signed_by_id = (SELECT id FROM users WHERE id <> signed_by_id LIMIT 1)",
    ],
)
def test_a_signature_of_somebody_else_shows_in_verify(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    idp: FakeIdp,
    change: str,
) -> None:
    keeper = membership_of(db_session, API_SUBJECT)
    _limited(db_session, group, idp, "sub-other", "ausschuss.lesen")
    meeting = reviewed(db_session, group, keeper=keeper, lines=["minutes"])
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    assert sign(client, maintainer, meeting, "minutes", sha).status_code == 201

    db_session.execute(text(f"UPDATE committee_signatures SET {change}"))
    db_session.commit()

    path = f"{BASE}/meetings/{meeting.id}/verify"
    assert client.get(path, headers=maintainer).json()["ok"] is False


def test_the_keeper_counts_as_involved_only_while_a_device_signature_is_open(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """Keeper without a line of their own: involved for an open line of a person without an
    account, not when the group switched the device off or the line is signed."""
    from tutti.modules.ausschuss.signing import SigningSettings, involved_user_ids

    keeper = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair="Ben Vorsitz", keeper=keeper, lines=["chair"])
    close(client, maintainer, meeting)
    sha = state(client, maintainer, meeting)["snapshot_sha256"]
    db_session.expire_all()

    assert keeper.user_id in involved_user_ids(db_session, meeting)
    assert keeper.user_id not in involved_user_ids(
        db_session, meeting, SigningSettings(sign_on_device=False)
    )
    assert sign(client, maintainer, meeting, "chair", sha).status_code == 201
    db_session.expire_all()
    assert involved_user_ids(db_session, meeting) == set()


def test_a_missing_signature_is_one_of_the_own_tasks_in_the_api(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The shared list names it with the status ``signing`` (#1063)."""
    chair = membership_of(db_session, API_SUBJECT)
    meeting = reviewed(db_session, group, chair=chair, keeper="Frau Schrift")
    assert close(client, maintainer, meeting)["status"] == "signing"

    answer = client.get(f"/api/v1/g/{group.slug}/mine/tasks", headers=maintainer)

    assert answer.status_code == 200, answer.text
    assert [task["status"] for task in answer.json()["tasks"]] == ["signing"]
