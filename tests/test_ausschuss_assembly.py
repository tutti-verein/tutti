# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for preparing and recording a general meeting (#755), part 1: model, service and API.

The acceptance cases (late invitation warns with the deadline, an election result lands in the
directory of the offices with a new term, an accepted two-thirds change of the statute gives an
adopted version), motions after the period, the preset template, the member view with only
``ausschuss.satzung``, the separation of groups and the assistant locks. Groups, names and dates
are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer
from tests.factories import make_group
from tests.test_ausschuss_bylaws import sections
from tests.test_ausschuss_offices import (  # noqa: F401 - fixtures and helpers of the offices
    BASE,
    group,
    idp,
    maintainer,
    member,
    office,
    reader,
    seat_for,
)
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeElection,
    CommitteeSeat,
    CommitteeTemplate,
    DecisionKind,
    DecisionResult,
    Group,
    GroupRole,
    Majority,
    MeetingKind,
    MeetingStatus,
    OfficeAppointment,
    QuorumMode,
    RolePermission,
    SeatKind,
)
from tutti.modules.ausschuss import assembly, bylaws
from tutti.modules.ausschuss.assembly import (
    CandidateValues,
    ElectionValues,
    adopt_bylaw_change,
    adopt_election,
    create_assembly_template,
    create_election,
    prepare_elections,
    timeline,
    update_assembly,
)
from tutti.modules.ausschuss.assembly_rules import AssemblyRules
from tutti.modules.ausschuss.common import CommitteeError, Person
from tutti.modules.ausschuss.decisions import DecisionAssembly, DecisionValues, create_decision
from tutti.modules.ausschuss.meetings import MeetingValues, create_meeting, start_meeting
from tutti.modules.ausschuss.quorum import Rules, quorum_of
from tutti.modules.ausschuss.templates import TemplateValues, create_template, update_template

DAY = date(2027, 5, 12)


def _assembly_meeting(db: Session, group: Group, day: date = DAY):  # noqa: ANN202
    """Makes a general meeting from the preset template.

    :param db: Database session.
    :param group: The group.
    :param day: Day of the meeting.
    :return: The meeting, committed.
    """
    template, _created = create_assembly_template(db, group)
    meeting = create_meeting(
        db, group, MeetingValues(day=day, title="Mitgliederversammlung"), template
    )
    db.commit()
    return meeting


def _item(db: Session, group: Group, meeting, index: int = 0):  # noqa: ANN001, ANN202
    """Makes an agenda item in a section of the meeting.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param index: Number of the section.
    :return: The item, committed.
    """
    from tutti.modules.ausschuss.items import ItemValues, create_item

    item = create_item(db, group, assembly_sections(db, meeting)[index], ItemValues(title="Punkt"))
    db.commit()
    return item


# --- Preset template ------------------------------------------------------------------------


def test_the_preset_makes_the_template_with_its_points_and_is_idempotent(
    db_session: Session, group: Group
) -> None:
    """Six rubrics as agenda points, mode ``any``, 14 and 7 days; a second press adds nothing."""
    first, created = create_assembly_template(db_session, group)
    second, created_again = create_assembly_template(db_session, group)
    db_session.commit()

    assert (created, created_again, first.id == second.id) == (True, False, True)
    assert first.kind == MeetingKind.GENERAL_ASSEMBLY
    assert first.quorum_mode == QuorumMode.ANY
    assert (first.notice_days, first.motion_days, first.extraordinary) == (14, 7, False)
    assert first.is_default is False
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(CommitteeTemplate)
            .where(CommitteeTemplate.group_id == group.id)
        )
        == 1
    )
    meeting = _assembly_meeting(db_session, group)
    assert [each.name for each in assembly_sections(db_session, meeting)] == [
        "Begrüßung und Feststellung der Einberufung",
        "Berichte",
        "Entlastung",
        "Wahlen",
        "Anträge",
        "Verschiedenes",
    ]
    assert (meeting.kind, meeting.notice_days, meeting.motion_days) == (
        MeetingKind.GENERAL_ASSEMBLY,
        14,
        7,
    )


def assembly_sections(db: Session, meeting):  # noqa: ANN001, ANN201
    """Lists the sections of a meeting in order.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The sections.
    """
    from tutti.models import CommitteeSection

    return list(
        db.scalars(
            select(CommitteeSection)
            .where(CommitteeSection.meeting_id == meeting.id)
            .order_by(CommitteeSection.position)
        )
    )


def test_the_preset_route_is_idempotent(client: TestClient, group: Group, maintainer: dict) -> None:
    """The button answers `created` once, then hands the same template back."""
    first = client.post(f"{BASE}/templates/general-assembly-default", headers=maintainer)
    second = client.post(f"{BASE}/templates/general-assembly-default", headers=maintainer)

    assert (first.status_code, second.status_code) == (200, 200)
    assert (first.json()["created"], second.json()["created"]) == (True, False)
    assert first.json()["template"]["id"] == second.json()["template"]["id"]
    assert first.json()["template"]["assembly"]["kind"] == "general_assembly"


def test_a_committee_meeting_keeps_the_committee_defaults(
    db_session: Session, group: Group
) -> None:
    """Without a template of the kind a meeting is a sitting of the committee."""
    meeting = create_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), None)

    assert meeting.kind == MeetingKind.COMMITTEE
    assert (meeting.notice_days, meeting.published_on, meeting.voters_present) == (None, None, None)


# --- Acceptance: periods and warnings -------------------------------------------------------


def test_a_late_invitation_warns_with_the_deadline(db_session: Session, group: Group) -> None:
    """Published 11 days before a meeting that needs 14: the warning names 28.04.2027."""
    meeting = _assembly_meeting(db_session, group)
    update_assembly(
        db_session,
        group,
        meeting,
        assembly.details_of(meeting).__class__(
            assembly.details_of(meeting).rules, published_on=date(2027, 5, 1)
        ),
    )
    result = timeline(db_session, meeting, can_confidential=False)

    assert result.notice_deadline == date(2027, 4, 28)
    assert result.motion_deadline == date(2027, 5, 5)
    assert [each.code for each in result.warnings] == ["notice_late"]
    assert "28.04.2027" in result.warnings[0].message


def test_an_invitation_in_time_gives_no_warning(db_session: Session, group: Group) -> None:
    """Published on the last day of the period is in time."""
    meeting = _assembly_meeting(db_session, group)
    details = assembly.details_of(meeting)
    update_assembly(
        db_session, group, meeting, assembly.AssemblyDetails(details.rules, date(2027, 4, 28))
    )

    assert timeline(db_session, meeting, can_confidential=False).warnings == []


def test_without_an_invitation_the_period_runs_out_by_today(
    db_session: Session, group: Group
) -> None:
    """A meeting in ten days with 14 days of notice cannot be called in time any more."""
    meeting = _assembly_meeting(db_session, group, today() + timedelta(days=10))

    result = timeline(db_session, meeting, can_confidential=False)

    assert [each.code for each in result.warnings] == ["notice_overdue"]


def test_the_invitation_cannot_follow_the_meeting(db_session: Session, group: Group) -> None:
    """A day of publication after the meeting is refused."""
    meeting = _assembly_meeting(db_session, group)

    with pytest.raises(CommitteeError):
        update_assembly(
            db_session,
            group,
            meeting,
            assembly.AssemblyDetails(assembly.details_of(meeting).rules, DAY + timedelta(days=1)),
        )


def test_a_late_motion_is_an_urgency_motion(db_session: Session, group: Group) -> None:
    """A motion that came in after the period (05.05.2027) is flagged, one before is not."""
    from tutti.modules.ausschuss.topics import TopicValues, create_topic

    meeting = _assembly_meeting(db_session, group)
    early = create_topic(
        db_session,
        group,
        TopicValues(
            title="Neue Trommel", is_motion=True, received_on=date(2027, 5, 4), wanted_for=DAY
        ),
    )
    late = create_topic(
        db_session,
        group,
        TopicValues(
            title="Eisverkauf",
            is_motion=True,
            received_on=date(2027, 5, 8),
            wanted_for=DAY,
            motion_by="Anna",
        ),
    )
    db_session.commit()

    result = timeline(db_session, meeting, can_confidential=False)

    assert {row.topic.id: row.late for row in result.motions} == {early.id: False, late.id: True}
    assert [(each.code, each.topic_id) for each in result.warnings if each.topic_id] == [
        ("late_motion", late.id)
    ]


def test_a_motion_without_a_day_gets_today(db_session: Session, group: Group) -> None:
    """The day it came in defaults to today for a motion."""
    from tutti.modules.ausschuss.topics import TopicValues, create_topic

    topic = create_topic(db_session, group, TopicValues(title="Antrag", is_motion=True))

    assert topic.received_on == today()


def _bylaw_draft(db: Session, group: Group):  # noqa: ANN202
    """Makes a regulation with a draft that has one section.

    :param db: Database session.
    :param group: The group.
    :return: The draft.
    """
    bylaw = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
    draft = bylaws.create_version(db, bylaw, None, "Fassung 2027")
    bylaws.replace_outline(db, draft, sections(("1", "Name", [("1", "Der Verein heißt X.")])))
    db.commit()
    return draft


def _bylaw_decision(db: Session, group: Group, meeting, draft, **values):  # noqa: ANN001, ANN202
    """Notes a change of the statute with 8 yes and 2 no.

    :param db: Database session.
    :param group: The group.
    :param meeting: The meeting.
    :param draft: The draft the decision adopts.
    :param values: Further ``DecisionValues`` fields.
    :return: The decision.
    """
    decision = create_decision(
        db,
        group,
        meeting,
        DecisionValues(
            text="Satzung neu",
            votes_yes=values.pop("votes_yes", 8),
            votes_no=values.pop("votes_no", 2),
            majority=Majority.TWO_THIRDS,
            assembly=DecisionAssembly(DecisionKind.BYLAW_CHANGE, None, draft.id, False),
            **values,
        ),
    )
    db.commit()
    return decision


def test_a_change_of_the_statute_not_in_the_invitation_warns(
    db_session: Session, group: Group
) -> None:
    """Added after the publication it is not announced; added before it is marked announced."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    before = _bylaw_decision(db_session, group, meeting, draft)
    update_assembly(
        db_session,
        group,
        meeting,
        assembly.AssemblyDetails(assembly.details_of(meeting).rules, date(2027, 4, 20)),
    )
    db_session.commit()
    assert before.announced is True
    assert timeline(db_session, meeting, can_confidential=True).warnings == []

    other = bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    second_draft = bylaws.create_version(db_session, other, None, "GO")
    bylaws.replace_outline(db_session, second_draft, sections(("1", None, [(None, "x")])))
    late = _bylaw_decision(db_session, group, meeting, second_draft)

    codes = [
        (each.code, each.decision_id)
        for each in timeline(db_session, meeting, can_confidential=True).warnings
    ]
    assert codes == [("bylaw_not_announced", late.id)]


# --- Acceptance: elections ------------------------------------------------------------------


def test_the_elections_point_lists_the_due_seats_of_elected_offices_only(
    db_session: Session, group: Group
) -> None:
    """Due on the meeting day: the term ends; an office the committee appoints is left out."""
    obmann = office(db_session, group, "Obmann")
    schriftfuehrer = office(
        db_session, group, "Schriftführer", appointment=OfficeAppointment.APPOINTED
    )
    seat_for(db_session, group, "Anna", obmann, elected_until=date(2027, 4, 1))
    seat_for(db_session, group, "Ben", schriftfuehrer, elected_until=date(2027, 4, 1))
    meeting = _assembly_meeting(db_session, group)

    made = prepare_elections(db_session, group, meeting)
    again = prepare_elections(db_session, group, meeting)

    assert [each.office_name for each in made if each.seat_id] == ["Obmann"]
    assert again == []


def test_an_election_result_lands_in_the_offices_with_a_new_term(
    db_session: Session, group: Group
) -> None:
    """Obmann Anna's term ended; Ben is elected: new seat, ``elected_until`` +2 years, Anna ends."""
    obmann = office(db_session, group, "Obmann", term_years=2)
    old = seat_for(db_session, group, "Anna", obmann, elected_until=date(2027, 4, 1))
    meeting = _assembly_meeting(db_session, group)
    (election,) = prepare_elections(db_session, group, meeting)
    from tutti.modules.ausschuss.assembly import update_election

    update_election(
        db_session,
        group,
        election,
        ElectionValues(
            office_id=obmann.id,
            office_name="Obmann",
            seat_id=old.id,
            accepted=True,
            candidates=[
                CandidateValues(Person(name="Ben"), votes=40, elected=True),
                CandidateValues(Person(name="Carla"), votes=12),
            ],
        ),
    )
    db_session.commit()
    start_meeting(db_session, meeting)

    seat = adopt_election(db_session, group, election)
    db_session.commit()

    assert (seat.name, seat.office_id, seat.kind) == ("Ben", obmann.id, SeatKind.ELECTED)
    assert seat.elected_on == DAY
    assert seat.elected_until == date(2029, 5, 12)
    db_session.refresh(old)
    assert old.active_to == DAY - timedelta(days=1)


def test_adopting_twice_makes_one_seat(db_session: Session, group: Group) -> None:
    """Idempotent, also after the meeting went on: the second call hands back the same seat."""
    kassier = office(db_session, group, "Kassier")
    meeting = _assembly_meeting(db_session, group)
    election = create_election(
        db_session,
        group,
        meeting,
        ElectionValues(
            office_id=kassier.id,
            accepted=True,
            candidates=[CandidateValues(Person(name="Dora"), votes=7, elected=True)],
        ),
    )
    start_meeting(db_session, meeting)
    first = adopt_election(db_session, group, election)
    second = adopt_election(db_session, group, election)
    db_session.commit()

    assert first.id == second.id
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(CommitteeSeat)
            .where(CommitteeSeat.office_id == kassier.id)
        )
        == 1
    )
    with pytest.raises(CommitteeError):
        assembly.delete_election(db_session, election)


def test_an_update_after_a_concurrent_adoption_is_refused(
    db_session: Session, group: Group
) -> None:
    """The election is read again under lock: a stale copy cannot change a taken-over result."""
    from sqlalchemy import update  # noqa: PLC0415

    kassier = office(db_session, group, "Kassier")
    meeting = _assembly_meeting(db_session, group)
    election = create_election(
        db_session,
        group,
        meeting,
        ElectionValues(
            office_id=kassier.id,
            accepted=True,
            candidates=[CandidateValues(Person(name="Dora"), votes=7, elected=True)],
        ),
    )
    start_meeting(db_session, meeting)
    db_session.commit()
    assert election.adopted_at is None  # the copy in the session is stale from here on
    # Another request takes the result over; this session still holds the old copy
    db_session.execute(
        update(CommitteeElection)
        .where(CommitteeElection.id == election.id)
        .values(adopted_at=assembly.utc_now())
        .execution_options(synchronize_session=False)
    )

    with pytest.raises(CommitteeError):
        assembly.update_election(
            db_session, group, election, ElectionValues(office_name="Anderes Amt")
        )


@pytest.mark.parametrize("problem", ["not_started", "no_winner", "not_accepted"])
def test_an_election_is_only_adopted_when_the_conditions_hold(
    db_session: Session, group: Group, problem: str
) -> None:
    """The meeting has to be held, somebody elected and the person accepted."""
    kassier = office(db_session, group, "Kassier")
    meeting = _assembly_meeting(db_session, group)
    candidates = (
        [] if problem == "no_winner" else [CandidateValues(Person(name="Dora"), elected=True)]
    )
    election = create_election(
        db_session,
        group,
        meeting,
        ElectionValues(
            office_id=kassier.id,
            accepted=None if problem == "not_accepted" else (True if candidates else None),
            candidates=candidates,
        ),
    )
    if problem != "not_started":
        start_meeting(db_session, meeting)

    with pytest.raises(CommitteeError):
        adopt_election(db_session, group, election)


def test_an_office_the_committee_appoints_is_no_election(db_session: Session, group: Group) -> None:
    """The general meeting does not elect an appointed office."""
    helper = office(db_session, group, "Zeugwart", appointment=OfficeAppointment.APPOINTED)
    meeting = _assembly_meeting(db_session, group)

    with pytest.raises(CommitteeError):
        create_election(db_session, group, meeting, ElectionValues(office_id=helper.id))


# --- Acceptance: change of the statute ------------------------------------------------------


def test_an_accepted_two_thirds_change_gives_an_adopted_version(
    db_session: Session, group: Group
) -> None:
    """8 to 2 reaches two thirds: the draft is adopted on the day of the meeting."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    decision = _bylaw_decision(db_session, group, meeting, draft)
    start_meeting(db_session, meeting)

    version = adopt_bylaw_change(db_session, group, decision)
    again = adopt_bylaw_change(db_session, group, decision)
    db_session.commit()

    assert (version.status, version.adopted_on, version.decision_id) == (
        BylawStatus.ADOPTED,
        DAY,
        decision.id,
    )
    assert version.adopted_by == "Mitgliederversammlung"
    assert again.id == version.id


def test_a_change_without_the_majority_is_not_adopted(db_session: Session, group: Group) -> None:
    """Votes of 6 to 4 do not reach two thirds even if the decision says accepted."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    decision = _bylaw_decision(
        db_session, group, meeting, draft, votes_yes=6, votes_no=4, result=DecisionResult.ACCEPTED
    )
    start_meeting(db_session, meeting)

    with pytest.raises(CommitteeError):
        adopt_bylaw_change(db_session, group, decision)


def test_a_decision_of_another_kind_cannot_be_adopted(db_session: Session, group: Group) -> None:
    """Only the kind ``bylaw_change`` adopts a version."""
    meeting = _assembly_meeting(db_session, group)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Kaufen"))
    start_meeting(db_session, meeting)

    with pytest.raises(CommitteeError):
        adopt_bylaw_change(db_session, group, decision)


# --- Quorum ---------------------------------------------------------------------------------


def test_a_general_meeting_is_quorate_and_shows_the_heads(
    db_session: Session, group: Group
) -> None:
    """Mode `any` is quorate; `voters_present` is the number shown instead of a list."""
    meeting = _assembly_meeting(db_session, group)
    update_assembly(
        db_session,
        group,
        meeting,
        assembly.AssemblyDetails(assembly.details_of(meeting).rules, None, 37, 4),
    )

    quorum = quorum_of(db_session, meeting)

    assert (quorum.mode, quorum.present, quorum.met) == (QuorumMode.ANY, 37, True)
    assert (meeting.voters_present, meeting.guests) == (37, 4)
    with pytest.raises(CommitteeError):
        update_assembly(
            db_session,
            group,
            meeting,
            assembly.AssemblyDetails(assembly.details_of(meeting).rules, None, -1, None),
        )


# --- API ------------------------------------------------------------------------------------


def test_the_api_carries_kind_rules_timeline_and_head_counts(
    client: TestClient, group: Group, maintainer: dict
) -> None:
    """Create from the preset, patch the publication, read the warning in the GET."""
    template = client.post(f"{BASE}/templates/general-assembly-default", headers=maintainer).json()[
        "template"
    ]
    created = client.post(
        f"{BASE}/meetings",
        headers=maintainer,
        json={"day": DAY.isoformat(), "title": "MV 2027", "template_id": template["id"]},
    )
    assert created.status_code == 201, created.text
    meeting_id = created.json()["id"]
    patched = client.patch(
        f"{BASE}/meetings/{meeting_id}",
        headers=maintainer,
        json={"published_on": "2027-05-01", "voters_present": 31, "guests": 2},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()

    assert body["kind"] == "general_assembly"
    assert (body["published_on"], body["voters_present"], body["guests"]) == ("2027-05-01", 31, 2)
    assert body["assembly"]["timeline"]["notice_deadline"] == "2027-04-28"
    assert [each["code"] for each in body["assembly"]["timeline"]["warnings"]] == ["notice_late"]
    overview = client.get(f"{BASE}/meetings/{meeting_id}/assembly", headers=maintainer).json()
    assert overview["assembly"]["rules"]["notice_days"] == 14


def test_the_api_runs_an_election_from_the_result_to_the_seat(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """Create the result, adopt it, adopt again: one seat; the result is then locked."""
    kassier = office(db_session, group, "Kassier")
    meeting = _assembly_meeting(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    path = f"{BASE}/meetings/{meeting.id}/elections"

    created = client.post(
        path,
        headers=maintainer,
        json={
            "office_id": str(kassier.id),
            "accepted": True,
            "candidates": [{"name": "Dora", "votes": 9, "elected": True}],
        },
    )
    assert created.status_code == 201, created.text
    election_id = created.json()["id"]
    adopted = client.post(f"{path}/{election_id}/adopt", headers=maintainer)
    again = client.post(f"{path}/{election_id}/adopt", headers=maintainer)
    changed = client.patch(f"{path}/{election_id}", headers=maintainer, json={"accepted": False})

    assert adopted.status_code == 200, adopted.text
    assert adopted.json()["adopted"] is True
    assert again.json()["adopted_seat_id"] == adopted.json()["adopted_seat_id"]
    assert changed.status_code == 409
    assert client.delete(f"{path}/{election_id}", headers=maintainer).status_code == 409


def test_the_assistant_cannot_adopt(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """Adopting a result or a change of the statute stays with a person (403 for assistants)."""
    from tutti.modules.ausschuss.access import refuse_assistant

    class _Ctx:
        assistant = True

    with pytest.raises(Exception, match="KI-Assistenten"):
        refuse_assistant(_Ctx(), "Das Übernehmen")  # type: ignore[arg-type]


def test_a_change_of_the_statute_goes_through_the_api(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """A decision with the kind and the draft, then `adopt-bylaw` gives the adopted version."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    item = _item(db_session, group, meeting)
    created = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={
            "text": "Satzung neu",
            "kind": "bylaw_change",
            "bylaw_version_id": str(draft.id),
            "votes_yes": 20,
            "votes_no": 5,
            "majority": "two_thirds",
        },
    )
    assert created.status_code == 201, created.text
    decision_id = created.json()["id"]
    adopted = client.post(f"{BASE}/decisions/{decision_id}/adopt-bylaw", headers=maintainer)

    assert adopted.status_code == 200, adopted.text
    assert adopted.json()["status"] == "adopted"
    assert adopted.json()["adopted_on"] == DAY.isoformat()


def test_a_writer_without_drafts_keeps_the_draft_of_a_change_of_the_statute(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict
) -> None:
    """The unchanged draft passes or is left out; another one answers like a missing one."""
    from tutti.models import Role  # noqa: PLC0415

    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    other = bylaws.create_version(
        db_session,
        bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung"),
        None,
        "B",
    )
    db_session.commit()
    start_meeting(db_session, meeting)
    db_session.commit()
    decision = _bylaw_decision(db_session, group, meeting, draft)
    membership = api_member(db_session, group, Role.MEMBER, subject="sub-writer")
    role = GroupRole(group_id=group.id, name="Schreiber")
    role.permissions = [
        RolePermission(permission=key) for key in ("ausschuss.lesen", "ausschuss.schreiben")
    ]
    db_session.add(role)
    membership.roles = [role]
    db_session.commit()
    headers = bearer(idp.token(sub="sub-writer", email="writer@example.org"))
    url = f"{BASE}/decisions/{decision.id}"

    votes = client.patch(url, headers=headers, json={"votes_yes": 9})
    same = client.patch(url, headers=headers, json={"bylaw_version_id": str(draft.id)})
    foreign = client.patch(url, headers=headers, json={"bylaw_version_id": str(other.id)})
    db_session.refresh(decision)

    assert votes.status_code == 200, votes.text
    assert same.status_code == 200, same.text
    assert foreign.status_code == 422
    assert (decision.votes_yes, decision.bylaw_version_id) == (9, draft.id)


def test_a_discharge_keeps_the_body(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """The discharge decision carries the body that is discharged."""
    meeting = _assembly_meeting(db_session, group)
    item = _item(db_session, group, meeting)
    created = client.post(
        f"{BASE}/items/{item.id}/decisions",
        headers=maintainer,
        json={"text": "Entlastung", "kind": "discharge", "discharge_body": "Vorstand"},
    )

    assert created.status_code == 201, created.text
    assert (created.json()["kind"], created.json()["discharge_body"]) == ("discharge", "Vorstand")


# --- Rights and member view -----------------------------------------------------------------


def _satzung_only(db: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes a member who holds only ``ausschuss.satzung``.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :return: Authorization header.
    """
    from tutti.models import Role

    membership = api_member(db, group, Role.MEMBER, subject="sub-satzung")
    role = GroupRole(group_id=group.id, name="Satzung")
    role.permissions = [RolePermission(permission="ausschuss.satzung")]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub="sub-satzung", email="satzung@example.org"))


def test_a_member_with_only_the_statute_right_reads_the_published_agenda_and_the_minutes(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict
) -> None:
    """Agenda from the day of publication without confidential points; committee meetings 404."""
    meeting = _assembly_meeting(db_session, group)
    committee = create_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), None)
    section = assembly_sections(db_session, meeting)[3]
    from tutti.modules.ausschuss.items import ItemValues, create_item  # noqa: PLC0415

    create_item(db_session, group, section, ItemValues(title="Wahl des Obmanns"))
    create_item(db_session, group, section, ItemValues(title="Personalie", confidential=True))
    db_session.commit()
    headers = _satzung_only(db_session, group, idp)
    base = f"{BASE}/assemblies"

    hidden = client.get(f"{base}/{meeting.id}", headers=headers)
    assert client.get(base, headers=headers).json()["items"] == []
    meeting.published_on = today() - timedelta(days=1)
    db_session.commit()
    shown = client.get(f"{base}/{meeting.id}", headers=headers)

    assert hidden.status_code == 404
    assert shown.status_code == 200, shown.text
    titles = [item["title"] for each in shown.json()["agenda"] for item in each["items"]]
    assert titles == ["Wahl des Obmanns"]
    assert client.get(f"{base}/{committee.id}", headers=headers).status_code == 404
    assert client.get(f"{BASE}/meetings/{meeting.id}", headers=headers).status_code == 403
    listed = client.get(base, headers=headers).json()
    assert [each["id"] for each in listed["items"]] == [str(meeting.id)]
    # The hidden ones do not count, and a page beyond the last is empty
    assert listed["total"] == 1
    beyond = client.get(base, headers=headers, params={"page": 2, "per_page": 1}).json()
    assert (beyond["items"], beyond["total"]) == ([], 1)


def test_the_member_api_hides_confidential_parts_even_from_a_holder_of_the_right(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Reading plus confidential rights still give minutes without the secret item."""
    from tutti.models import Role, User  # noqa: PLC0415
    from tutti.modules.ausschuss.items import ItemValues, create_item  # noqa: PLC0415
    from tutti.modules.ausschuss.meetings import close_meeting  # noqa: PLC0415

    membership = api_member(db_session, group, Role.MEMBER, subject="sub-holder")
    role = GroupRole(group_id=group.id, name="Alles")
    role.permissions = [
        RolePermission(permission=key)
        for key in ("ausschuss.satzung", "ausschuss.lesen", "ausschuss.vertraulich")
    ]
    db_session.add(role)
    membership.roles = [role]
    db_session.commit()
    meeting = _assembly_meeting(db_session, group)
    section = assembly_sections(db_session, meeting)[3]
    create_item(db_session, group, section, ItemValues(title="Offener Punkt"))
    create_item(db_session, group, section, ItemValues(title="Streitfall Meier", confidential=True))
    start_meeting(db_session, meeting)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    close_meeting(
        db_session, meeting, db_session.scalars(select(User)).first(), require_signatures=False
    )
    db_session.commit()
    headers = bearer(idp.token(sub="sub-holder", email="holder@example.org"))

    response = client.get(f"{BASE}/assemblies/{meeting.id}", headers=headers)

    assert response.status_code == 200, response.text
    assert "Offener Punkt" in response.text
    assert "Streitfall Meier" not in response.text


def test_a_foreign_group_answers_404(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """A meeting and an election of another group are not found, with every route."""
    other = make_group(db_session, "anders")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    foreign = _assembly_meeting(db_session, other)
    foreign_election = create_election(
        db_session, other, foreign, ElectionValues(office_name="Obmann")
    )
    db_session.commit()
    own = _assembly_meeting(db_session, group)

    assert (
        client.get(f"{BASE}/meetings/{foreign.id}/assembly", headers=maintainer).status_code == 404
    )
    assert (
        client.get(f"{BASE}/meetings/{foreign.id}/elections", headers=maintainer).status_code == 404
    )
    assert (
        client.patch(
            f"{BASE}/meetings/{own.id}/elections/{foreign_election.id}",
            headers=maintainer,
            json={"accepted": True},
        ).status_code
        == 404
    )
    assert client.get(f"{BASE}/assemblies/{foreign.id}", headers=maintainer).status_code == 404


def test_the_reader_cannot_write_or_adopt(
    client: TestClient, db_session: Session, group: Group, reader: dict
) -> None:
    """Read-only members get 403 on the writing routes."""
    meeting = _assembly_meeting(db_session, group)

    posted = client.post(
        f"{BASE}/meetings/{meeting.id}/elections", headers=reader, json={"office_name": "X"}
    )
    adopted = client.post(f"{BASE}/decisions/{meeting.id}/adopt-bylaw", headers=reader)
    preset = client.post(f"{BASE}/templates/general-assembly-default", headers=reader)

    assert (posted.status_code, adopted.status_code, preset.status_code) == (403, 403, 403)


# --- Model, history, export ----------------------------------------------------------------


def test_the_template_rules_are_copied_into_the_meeting_and_can_differ(
    db_session: Session, group: Group
) -> None:
    """Changing the template later leaves a meeting as it was made."""
    template = create_template(
        db_session,
        group,
        TemplateValues(
            name="MV",
            rules=Rules(quorum_mode=QuorumMode.ANY),
            assembly=AssemblyRules(MeetingKind.GENERAL_ASSEMBLY, 21, "Aushang", 10, True),
        ),
    )
    meeting = create_meeting(db_session, group, MeetingValues(day=DAY, title="MV"), template)
    update_template(
        db_session,
        group,
        template,
        TemplateValues(name="MV", rules=Rules(), assembly=AssemblyRules()),
    )

    assert (meeting.kind, meeting.notice_days, meeting.notice_form, meeting.extraordinary) == (
        MeetingKind.GENERAL_ASSEMBLY,
        21,
        "Aushang",
        True,
    )
    assert template.kind == MeetingKind.COMMITTEE


def test_the_election_leaves_a_trace_in_the_history(db_session: Session, group: Group) -> None:
    """Creating and adopting an election are events of the kind ``ausschuss.election``."""
    from tutti.models import ObjectEvent

    kassier = office(db_session, group, "Kassier")
    meeting = _assembly_meeting(db_session, group)
    election = create_election(
        db_session,
        group,
        meeting,
        ElectionValues(
            office_id=kassier.id,
            accepted=True,
            candidates=[CandidateValues(Person(name="Dora"), elected=True)],
        ),
    )
    start_meeting(db_session, meeting)
    adopt_election(db_session, group, election)
    db_session.commit()

    events = db_session.scalars(
        select(ObjectEvent.event).where(
            ObjectEvent.kind == "ausschuss.election", ObjectEvent.object_id == election.id
        )
    ).all()

    assert sorted(events) == ["adopted", "created"]
    assert db_session.get(CommitteeElection, election.id) is not None
    assert meeting.status == MeetingStatus.RUNNING


def test_the_export_and_import_keep_the_general_meeting(
    db_session: Session, settings: Settings
) -> None:
    """Kind, rules, counts, motions, discharge, elections and candidates survive a round trip."""
    from tests.factories import make_user
    from tests.test_account_ausschuss import build_committee, fingerprint
    from tests.test_account_inventory import new_groups
    from tests.test_accounts import exported_archive
    from tutti.groups.account_import import import_archive
    from tutti.modules.ausschuss.topics import TopicValues, create_topic

    _account, group = build_committee(db_session, settings)
    meeting = _assembly_meeting(db_session, group)
    details = assembly.details_of(meeting)
    update_assembly(
        db_session,
        group,
        meeting,
        assembly.AssemblyDetails(details.rules, date(2027, 4, 20), 33, 3),
    )
    item = _item(db_session, group, meeting)
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Entlastung",
            item_id=item.id,
            assembly=DecisionAssembly(DecisionKind.DISCHARGE, "Vorstand", None, False),
        ),
    )
    fees = bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung")
    fee_draft = bylaws.create_version(db_session, fees, None, "Beitrag 2028")
    bylaws.replace_outline(db_session, fee_draft, sections(("1", "Beitrag", [("1", "Zehn Euro.")])))
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(
            text="Beitrag neu",
            item_id=item.id,
            assembly=DecisionAssembly(DecisionKind.BYLAW_CHANGE, None, fee_draft.id, True),
        ),
    )
    create_topic(
        db_session,
        group,
        TopicValues(
            title="Antrag A", is_motion=True, received_on=date(2027, 5, 8), motion_by="Anna"
        ),
    )
    create_election(
        db_session,
        group,
        meeting,
        ElectionValues(
            office_name="Obmann",
            accepted=True,
            term_starts_on=DAY,
            candidates=[
                CandidateValues(Person(name="Ben"), votes=20, elected=True),
                CandidateValues(Person(name="Carla"), votes=11),
            ],
        ),
    )
    db_session.commit()
    before = fingerprint(db_session, group)
    archive = exported_archive(db_session, settings, _account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    new = new_groups(db_session, new_account)[group.name]
    after = fingerprint(db_session, new)
    assert notes == []
    from tutti.models import CommitteeBylawVersion, CommitteeDecision  # noqa: PLC0415

    imported = db_session.scalar(
        select(CommitteeDecision).where(
            CommitteeDecision.group_id == new.id, CommitteeDecision.text == "Beitrag neu"
        )
    )
    assert imported is not None and imported.announced is True
    version = db_session.get(CommitteeBylawVersion, imported.bylaw_version_id)
    assert version is not None
    assert (version.group_id, version.label) == (new.id, "Beitrag 2028")
    assert imported.bylaw_version_id != fee_draft.id
    for name in (
        "committee_templates",
        "committee_meetings",
        "committee_decisions",
        "committee_topics",
        "committee_elections",
        "committee_election_candidates",
    ):
        assert before[name], name
        assert after[name] == before[name], name


def test_a_general_meeting_template_refuses_a_share_and_shows_no_number_needed(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """Share rules fail with 422 for a general meeting; its quorum never names a "needed" number."""
    refused = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={
            "name": "MV share",
            "sections": [],
            "rules": {"quorum_mode": "share"},
            "assembly": {"kind": "general_assembly"},
        },
    )
    allowed = client.post(
        f"{BASE}/templates",
        headers=maintainer,
        json={
            "name": "MV any",
            "sections": [],
            "rules": {"quorum_mode": "any"},
            "assembly": {"kind": "general_assembly"},
        },
    )
    with pytest.raises(CommitteeError):
        create_template(
            db_session,
            group,
            TemplateValues(
                name="MV direct",
                rules=Rules(),
                assembly=AssemblyRules(MeetingKind.GENERAL_ASSEMBLY),
            ),
        )
    db_session.rollback()
    meeting = create_meeting(
        db_session,
        group,
        MeetingValues(day=DAY, title="MV", assembly=AssemblyRules(MeetingKind.GENERAL_ASSEMBLY)),
        None,
    )
    meeting.voters_present = 40
    quorum = quorum_of(db_session, meeting)

    assert refused.status_code == 422, refused.text
    assert allowed.status_code == 201, allowed.text
    assert (quorum.mode, quorum.required, quorum.met) == (QuorumMode.ANY, 0, True)


def test_the_preset_is_idempotent_by_kind_and_refuses_a_same_named_other_kind(
    client: TestClient, db_session: Session, group: Group, maintainer: dict
) -> None:
    """A second press returns the template; a committee template of that name gives 422."""
    url = f"{BASE}/templates/general-assembly-default"
    clash = create_template(db_session, group, TemplateValues(name="Mitgliederversammlung"))
    db_session.commit()

    refused = client.post(url, headers=maintainer)
    clash.name = "Anders"
    db_session.commit()
    first = client.post(url, headers=maintainer)
    second = client.post(url, headers=maintainer)

    assert refused.status_code == 409, refused.text
    assert (first.json()["created"], second.json()["created"]) == (True, False)
    assert first.json()["template"]["id"] == second.json()["template"]["id"]
