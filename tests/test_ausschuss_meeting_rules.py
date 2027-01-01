# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the rules of procedure of a planned meeting (#1449).

``PATCH /committee/meetings/{id}`` with ``rules``, the dialog "Regeln" of the page and taking the
rules over from the template: agenda and attendance stay, a meeting that runs or is closed refuses
(409), the right is ``ausschuss.vorlagen`` and not ``ausschuss.schreiben``, a general meeting takes
no share of the members. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer
from tests.factories import (
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_template,
)
from tests.test_ausschuss_offices import (  # noqa: F401 - fixtures of the offices
    BASE,
    group,
    idp,
    maintainer,
)
from tests.test_ausschuss_offices_web import BASE as WEB
from tests.test_ausschuss_quorum_web import sign_in
from tutti.config import Settings
from tutti.models import (
    AttendanceStatus,
    CommitteeAttendance,
    CommitteeItem,
    CommitteeMeeting,
    DecisionResult,
    Group,
    GroupRole,
    MeetingKind,
    MeetingStatus,
    ObjectEvent,
    QuorumMode,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.access import READ, TEMPLATES, WRITE
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import CastingVote, DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import (
    cancel_meeting,
    reinstate_meeting,
    set_attendance,
    start_meeting,
)

DAY = date(2027, 5, 12)
FIXED = "Nur bei einer geplanten Sitzung lassen sich die Regeln ändern."
# The dialog as the browser sends it for a meeting with the default rules
FORM = {
    "quorum_mode": "share",
    "quorum_share": "1/2",
    "quorum_numerator": "1",
    "quorum_denominator": "2",
    "online_counts": "1",
    "default_majority": "simple",
    "signature_lines": ["chair", "minutes"],
}


def with_keys(db: Session, group: Group, idp: FakeIdp, *keys: str) -> dict[str, str]:
    """Makes an API user a member whose only role holds exactly the given permissions.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param keys: Permission keys.
    :return: Authorization header.
    """
    subject = f"sub-{'-'.join(keys)}"
    membership = api_member(db, group, Role.MEMBER, subject=subject)
    role = GroupRole(group_id=group.id, name=f"Rolle {subject}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub=subject, email=f"{len(keys)}@example.org"))


def general_assembly(db: Session, group: Group) -> CommitteeMeeting:
    """Makes a planned general meeting.

    :param db: Database session.
    :param group: The group.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db, group, DAY, title="Mitgliederversammlung")
    meeting.kind = MeetingKind.GENERAL_ASSEMBLY
    meeting.quorum_mode = QuorumMode.ANY
    db.commit()
    return meeting


def changes(db: Session, meeting: CommitteeMeeting) -> list[dict]:
    """Reads the changes the history of a meeting names.

    :param db: Database session.
    :param meeting: The meeting.
    :return: ``changes`` of every event ``updated``.
    """
    events = db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == meeting.id, ObjectEvent.event == "updated"
        )
    )
    return [event.data["changes"] for event in events]


# --- API ------------------------------------------------------------------------------------


def test_the_casting_vote_is_switched_on_and_agenda_and_attendance_stay(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Only the rule sent changes, and the history names it with old and new value."""
    meeting = make_committee_meeting(db_session, group, DAY)
    make_committee_item(db_session, group, make_committee_section(db_session, group, meeting))
    set_attendance(db_session, group, meeting, Person(name="Dora"), AttendanceStatus.EXCUSED)
    db_session.commit()
    before = client.get(f"{BASE}/meetings/{meeting.id}", headers=maintainer).json()

    answer = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"rules": {"casting_vote": True, "quorum_denominator": 3}},
    )

    assert answer.status_code == 200
    after = answer.json()
    assert after["rules"] == {**before["rules"], "casting_vote": True, "quorum_denominator": 3}
    assert after["sections"] == before["sections"] and before["items"] == 1
    assert after["attendance"] == before["attendance"] and len(before["attendance"]) == 1
    assert changes(db_session, meeting) == [
        {"casting_vote": [False, True], "quorum_share": ["1/2", "1/3"]}
    ]


@pytest.mark.parametrize("status", ["running", "review", "signing", "final", "cancelled"])
def test_a_meeting_that_is_not_planned_refuses_new_rules(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    status: str,
) -> None:
    """409 in every other status, nothing else of the request is written either."""
    meeting = make_committee_meeting(db_session, group, DAY)
    meeting.status = MeetingStatus(status)
    db_session.commit()

    answer = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"rules": {"casting_vote": True}, "location": "Vereinsheim"},
    )

    assert answer.status_code == 409
    db_session.expire_all()
    assert meeting.casting_vote is False and meeting.location != "Vereinsheim"


def test_the_rules_need_the_right_of_the_templates(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """``ausschuss.schreiben`` changes all but the rules, ``ausschuss.vorlagen`` only them."""
    meeting = make_committee_meeting(db_session, group, DAY)
    writer = with_keys(db_session, group, idp, READ, WRITE)
    keeper = with_keys(db_session, group, idp, READ, TEMPLATES)
    reader = with_keys(db_session, group, idp, READ)
    url = f"{BASE}/meetings/{meeting.id}"
    rules, title = {"rules": {"casting_vote": True}}, {"title": "Neu"}

    assert client.patch(url, headers=writer, json=rules).status_code == 403
    assert client.patch(url, headers=writer, json=rules | title).status_code == 403
    assert client.patch(url, headers=keeper, json=title).status_code == 403
    assert client.patch(url, headers=keeper, json=rules | title).status_code == 403
    assert client.patch(url, headers=keeper, json={}).status_code == 403
    assert client.patch(url, headers=reader, json=rules).status_code == 403
    db_session.expire_all()
    assert meeting.casting_vote is False and meeting.title != "Neu"

    assert client.patch(url, headers=writer, json=title).status_code == 200
    assert client.patch(url, headers=keeper, json=rules).status_code == 200
    db_session.expire_all()
    assert meeting.casting_vote is True and meeting.title == "Neu"


def test_a_general_meeting_takes_no_share_of_the_members(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """422 at the field, also when the same request makes the meeting a general one."""
    general = general_assembly(db_session, group)
    sitting = make_committee_meeting(db_session, group, DAY)
    share = {"rules": {"quorum_mode": "share"}}

    refused = client.patch(f"{BASE}/meetings/{general.id}", headers=maintainer, json=share)
    both = client.patch(
        f"{BASE}/meetings/{sitting.id}",
        headers=maintainer,
        json={**share, "assembly": {"kind": "general_assembly"}},
    )
    casting = client.patch(
        f"{BASE}/meetings/{general.id}", headers=maintainer, json={"rules": {"casting_vote": True}}
    )

    assert refused.status_code == both.status_code == 422
    assert "rules.quorum_mode" in refused.text
    assert casting.status_code == 200 and casting.json()["rules"]["quorum_mode"] == "any"


def test_a_share_above_one_is_refused(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """The same checks as for a template: numerator and denominator together."""
    meeting = make_committee_meeting(db_session, group, DAY)

    answer = client.patch(
        f"{BASE}/meetings/{meeting.id}",
        headers=maintainer,
        json={"rules": {"quorum_numerator": 3}},
    )

    assert answer.status_code == 422 and "rules.quorum_numerator" in answer.text


def test_a_used_casting_vote_stays_in_a_meeting_that_is_planned_again(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """Switching it off would leave the decision against the rules; every other rule changes."""
    meeting = make_committee_meeting(db_session, group, DAY)
    meeting.casting_vote = True
    start_meeting(db_session, meeting)
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Neue Notenständer",
            result=DecisionResult.ACCEPTED,
            votes_yes=4,
            votes_no=4,
            casting_vote=CastingVote(used=True, result=DecisionResult.ACCEPTED),
        ),
    )
    cancel_meeting(db_session, meeting)
    reinstate_meeting(db_session, meeting)
    db_session.commit()
    url = f"{BASE}/meetings/{meeting.id}"

    refused = client.patch(url, headers=maintainer, json={"rules": {"casting_vote": False}})
    other = client.patch(url, headers=maintainer, json={"rules": {"chair_from_offices": True}})

    assert refused.status_code == 409 and "Stichentscheid" in refused.text
    assert other.status_code == 200 and other.json()["rules"]["casting_vote"] is True


# --- Page -----------------------------------------------------------------------------------


def test_the_dialog_saves_the_rules_of_the_meeting(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page offers the dialog, saving changes this meeting and leaves the template."""
    template = make_template(db_session, group)
    meeting = make_committee_meeting(db_session, group, DAY, template=template)
    keeper = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    url = f"{WEB}/meetings/{meeting.id}"

    page = keeper.get(url).text
    assert f'action="{url}/rules"' in page
    assert "Die Regeln stimmen mit der Vorlage „Ausschusssitzung“ überein." in page
    assert f'action="{url}/rules/template"' not in page
    saved = keeper.post(f"{url}/rules", data={**FORM, "casting_vote": "1"}, follow_redirects=True)

    db_session.expire_all()
    assert "Regeln der Sitzung gespeichert." in saved.text
    assert meeting.casting_vote is True and template.casting_vote is False
    assert changes(db_session, meeting) == [{"casting_vote": [False, True]}]
    history = keeper.get(f"{url}/history").text
    assert "Stichentscheid der Leitung" in history


def test_the_rules_are_taken_over_from_the_template(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A changed template leaves the meeting alone until somebody takes its rules over."""
    template = make_template(db_session, group)
    meeting = make_committee_meeting(db_session, group, DAY, template=template)
    keeper = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    url = f"{WEB}/meetings/{meeting.id}"
    keeper.post(
        f"{WEB}/templates/{template.id}/rules",
        data={**FORM, "quorum_share": "2/3", "casting_vote": "1"},
    )
    db_session.expire_all()
    assert meeting.casting_vote is False and meeting.quorum_denominator == 2

    assert "hat inzwischen andere Regeln." in keeper.get(url).text
    saved = keeper.post(f"{url}/rules/template", follow_redirects=True)

    db_session.expire_all()
    assert "Regeln aus der Vorlage übernommen." in saved.text
    assert "stimmen mit der Vorlage" in saved.text
    assert meeting.casting_vote is True
    assert (meeting.quorum_numerator, meeting.quorum_denominator) == (2, 3)


def test_a_general_meeting_takes_the_rules_of_a_committee_template_without_the_share(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The mode stays "any", and saving the dialog keeps that people online count."""
    template = make_template(db_session, group)
    template.casting_vote = True
    template.quorum_denominator = 3
    meeting = general_assembly(db_session, group)
    meeting.template_id = template.id
    db_session.commit()
    keeper = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    url = f"{WEB}/meetings/{meeting.id}"

    assert '<input type="hidden" name="online_counts" value="1">' in keeper.get(url).text
    keeper.post(f"{url}/rules/template")

    db_session.expire_all()
    assert meeting.casting_vote is True and meeting.quorum_mode == QuorumMode.ANY
    # The share has no effect here, so it is no change
    assert changes(db_session, meeting) == [{"casting_vote": [False, True]}]
    assert "stimmen mit der Vorlage" in keeper.get(url).text


def test_without_a_template_nothing_is_taken_over(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The dialog does not mention a template, and the route says why it does nothing."""
    meeting = make_committee_meeting(db_session, group, DAY)
    keeper = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    url = f"{WEB}/meetings/{meeting.id}"

    page = keeper.get(url).text
    assert "Regeln der Sitzung" in page and "mit der Vorlage" not in page
    refused = keeper.post(f"{url}/rules/template", follow_redirects=True)

    assert "Zu dieser Sitzung gibt es keine Vorlage mehr." in refused.text


def test_a_running_or_cancelled_meeting_offers_no_dialog(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page has no dialog any more, and a dialog opened before is refused."""
    keeper = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    running = make_committee_meeting(db_session, group, DAY)
    start_meeting(db_session, running)
    cancelled = make_committee_meeting(db_session, group, DAY)
    cancel_meeting(db_session, cancelled)
    db_session.commit()

    for meeting in (running, cancelled):
        url = f"{WEB}/meetings/{meeting.id}"
        assert 'id="rules-modal"' not in keeper.get(url).text
        refused = keeper.post(
            f"{url}/rules", data={**FORM, "casting_vote": "1"}, follow_redirects=True
        )
        assert FIXED in refused.text
    db_session.expire_all()
    assert not running.casting_vote and not cancelled.casting_vote


def test_the_dialog_needs_the_right_of_the_templates(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever only writes sees no dialog and gets 403 on both routes."""
    meeting = make_committee_meeting(db_session, group, DAY)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    url = f"{WEB}/meetings/{meeting.id}"

    assert 'id="rules-modal"' not in writer.get(url).text
    assert writer.post(f"{url}/rules", data=FORM).status_code == 403
    assert writer.post(f"{url}/rules/template").status_code == 403


def test_a_meeting_of_another_group_is_not_found(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """404 on both routes, nothing is written."""
    foreign = make_committee_meeting(db_session, make_group(db_session, "fremd"), DAY)
    keeper = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)
    url = f"{WEB}/meetings/{foreign.id}"

    assert keeper.post(f"{url}/rules", data={**FORM, "casting_vote": "1"}).status_code == 404
    assert keeper.post(f"{url}/rules/template").status_code == 404
    db_session.expire_all()
    assert foreign.casting_vote is False
    assert db_session.scalar(select(func.count()).select_from(CommitteeItem)) == 0
    assert db_session.scalar(select(func.count()).select_from(CommitteeAttendance)) == 0
