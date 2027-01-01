# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for appointments, invitations and birthdays of the committee (#596).

Services (status rules, order, hints, blocks, retention) and the routes below
/api/v1/g/{slug}/committee. Groups, names and dates are invented.
"""

import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import (
    make_committee_meeting,
    make_group,
    make_project,
)
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    Group,
    GroupRole,
    MeetingStatus,
    ObjectEvent,
    Role,
    RolePermission,
    Serenade,
)
from tutti.modules.ausschuss.appointments import (
    OVERLAP,
    SAME_WEEKEND,
    AppointmentValues,
    block_appointments,
    create_appointment,
    overlap_hints,
    set_appointment_status,
    set_reply_sent,
    update_appointment,
    values_from,
)
from tutti.modules.ausschuss.appointments_api import block_birthday_out
from tutti.modules.ausschuss.birthdays import (
    BirthdayValues,
    block_birthdays,
    create_birthday,
    purge_old_birthdays,
)
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS, build_snapshot

BASE = "/api/v1/g/beispiel/committee"
DAY = date(2027, 5, 12)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def _member(db: Session, group: Group, idp: FakeIdp, subject: str, *keys: str) -> dict[str, str]:
    """Makes a member with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param subject: OIDC subject.
    :param keys: Permission keys.
    :return: Authorization header.
    """
    membership = api_member(db, group, Role.MEMBER, subject=subject)
    role = GroupRole(group_id=group.id, name=f"Rolle {subject}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub=subject, email=f"{subject}@example.org"))


@pytest.fixture
def writer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Reads and writes the committee, may not read the organisation.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP.
    :return: Authorization header.
    """
    return _member(db_session, group, idp, "sub-w", "ausschuss.lesen", "ausschuss.schreiben")


@pytest.fixture
def planner(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Reads and writes the committee and reads the organisation.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP.
    :return: Authorization header.
    """
    return _member(
        db_session,
        group,
        idp,
        "sub-p",
        "ausschuss.lesen",
        "ausschuss.schreiben",
        "organisation.lesen",
    )


@pytest.fixture
def reader(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Only reads the committee.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP.
    :return: Authorization header.
    """
    return _member(db_session, group, idp, "sub-r", "ausschuss.lesen")


def _appointment(
    db: Session, group: Group, title: str, starts_on: date, **values: object
) -> CommitteeAppointment:
    """Creates an appointment through the service.

    :param db: Database session.
    :param group: The group.
    :param title: Title.
    :param starts_on: First day.
    :param values: Further ``AppointmentValues``.
    :return: The appointment.
    """
    made = create_appointment(
        db, group, AppointmentValues(title=title, starts_on=starts_on, **values)
    )
    db.commit()
    return made


# --- Services: status ------------------------------------------------------------------------


def test_own_date_is_accepted_and_invitation_starts_open(db_session: Session, group: Group) -> None:
    own = _appointment(db_session, group, "Frühschoppen", DAY)
    invitation = _appointment(
        db_session, group, "Fest", DAY, origin=AppointmentOrigin.INVITATION, host="Nachbarkapelle"
    )

    assert own.status == AppointmentStatus.ACCEPTED
    assert invitation.status == AppointmentStatus.OPEN


def test_own_date_cannot_be_polled_and_reply_needs_a_decided_invitation(
    db_session: Session, group: Group
) -> None:
    own = _appointment(db_session, group, "Frühschoppen", DAY)
    invitation = _appointment(db_session, group, "Fest", DAY, origin=AppointmentOrigin.INVITATION)

    with pytest.raises(CommitteeError):
        set_appointment_status(db_session, group, own, AppointmentStatus.POLLING)
    with pytest.raises(CommitteeError):
        set_reply_sent(db_session, group, invitation, True)
    set_appointment_status(db_session, group, invitation, AppointmentStatus.ACCEPTED)
    set_reply_sent(db_session, group, invitation, True)

    assert invitation.reply_sent is True


def test_changing_the_decision_resets_the_reply(db_session: Session, group: Group) -> None:
    invitation = _appointment(
        db_session,
        group,
        "Fest",
        DAY,
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.ACCEPTED,
        reply_sent=True,
    )

    set_appointment_status(db_session, group, invitation, AppointmentStatus.DECLINED)

    assert invitation.reply_sent is False
    events = db_session.scalars(
        select(ObjectEvent.event)
        .where(ObjectEvent.object_id == invitation.id)
        .order_by(ObjectEvent.seq)
    ).all()
    assert events[-1] == "status"


def test_values_are_checked(db_session: Session, group: Group) -> None:
    with pytest.raises(CommitteeError):
        create_appointment(
            db_session, group, AppointmentValues(title="X", starts_on=DAY, starts_at=time(10, 7))
        )
    with pytest.raises(CommitteeError):
        create_appointment(
            db_session,
            group,
            AppointmentValues(title="X", starts_on=DAY, ends_on=DAY - timedelta(days=1)),
        )
    with pytest.raises(CommitteeError):
        create_appointment(
            db_session,
            group,
            AppointmentValues(title="X", starts_on=DAY, project_id=None, host="x" * 201),
        )


def test_project_of_another_group_or_without_right_is_refused(
    db_session: Session, group: Group
) -> None:
    mine = make_project(db_session, group, "Sommerfest")
    other = make_group(db_session, "fremd")
    foreign = make_project(db_session, other, "Fremdes Fest")

    with pytest.raises(CommitteeError):
        create_appointment(
            db_session,
            group,
            AppointmentValues(title="X", starts_on=DAY, project_id=foreign.id),
            may_link_project=True,
        )
    with pytest.raises(CommitteeError):
        create_appointment(
            db_session,
            group,
            AppointmentValues(title="X", starts_on=DAY, project_id=mine.id),
            may_link_project=False,
        )
    linked = create_appointment(
        db_session,
        group,
        AppointmentValues(title="X", starts_on=DAY, project_id=mine.id),
        may_link_project=True,
    )
    update_appointment(db_session, group, linked, values_from(linked), keep_project=True)

    assert linked.link_id == mine.id
    assert linked.link_kind == "organisation.project"


# --- Services: order, hints, blocks ----------------------------------------------------------


def test_order_follows_the_first_day_over_the_turn_of_the_year(
    db_session: Session, group: Group
) -> None:
    from tutti.modules.ausschuss.appointments import list_appointments

    _appointment(db_session, group, "Neujahrskonzert", date(2028, 1, 6))
    _appointment(db_session, group, "Weihnachtsmarkt", date(2027, 12, 27), ends_on=date(2028, 1, 2))
    _appointment(db_session, group, "Silvester", date(2027, 12, 31), starts_at=time(20, 0))
    _appointment(db_session, group, "Adventssingen", date(2027, 12, 12))

    titles = [a.title for a in list_appointments(db_session, group)]
    reaching = [a.title for a in list_appointments(db_session, group, first=date(2028, 1, 1))]

    assert titles == ["Adventssingen", "Weihnachtsmarkt", "Silvester", "Neujahrskonzert"]
    assert reaching == ["Weihnachtsmarkt", "Neujahrskonzert"]


def test_hints_for_overlap_and_the_same_weekend(db_session: Session, group: Group) -> None:
    saturday = date(2027, 6, 5)
    a = _appointment(
        db_session, group, "Vormittag", saturday, starts_at=time(10, 0), ends_at=time(12, 0)
    )
    b = _appointment(
        db_session, group, "Mittag", saturday, starts_at=time(11, 0), ends_at=time(13, 0)
    )
    c = _appointment(
        db_session, group, "Abend", saturday + timedelta(days=1), starts_at=time(18, 0)
    )
    d = _appointment(db_session, group, "Dienstag", saturday + timedelta(days=3))
    gone = _appointment(
        db_session,
        group,
        "Abgesagt",
        saturday,
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.DECLINED,
    )

    pairs = {(h.first.id, h.second.id): h.kind for h in overlap_hints([a, b, c, d, gone])}

    assert pairs[(a.id, b.id)] == OVERLAP
    assert pairs[(a.id, c.id)] == SAME_WEEKEND
    assert not any(d.id in pair or gone.id in pair for pair in pairs)


def test_block_shows_accepted_dates_ahead_and_every_undecided_invitation(
    db_session: Session, group: Group
) -> None:
    meeting = make_committee_meeting(db_session, group, DAY)
    ahead = _appointment(db_session, group, "Konzert", DAY + timedelta(days=30))
    running = _appointment(
        db_session, group, "Zeltlager", DAY - timedelta(days=1), ends_on=DAY + timedelta(days=2)
    )
    _appointment(db_session, group, "Vorbei", DAY - timedelta(days=10))
    accepted = _appointment(
        db_session,
        group,
        "Zugesagte Einladung",
        DAY + timedelta(days=40),
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.ACCEPTED,
    )
    polling = _appointment(
        db_session,
        group,
        "Abfrage",
        DAY + timedelta(days=400),
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.POLLING,
    )
    _appointment(
        db_session,
        group,
        "Abgelehnt",
        DAY + timedelta(days=5),
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.DECLINED,
    )

    shown = block_appointments(db_session, meeting)

    assert [a.id for a in shown] == [running.id, ahead.id, accepted.id, polling.id]


def test_birthdays_run_until_the_next_meeting_or_six_weeks(
    db_session: Session, group: Group
) -> None:
    meeting = make_committee_meeting(db_session, group, DAY)
    inside = create_birthday(db_session, group, BirthdayValues(name="Anna", day=DAY))
    later = create_birthday(
        db_session, group, BirthdayValues(name="Berta", day=DAY + timedelta(days=41))
    )
    create_birthday(db_session, group, BirthdayValues(name="Clara", day=DAY + timedelta(days=42)))
    create_birthday(db_session, group, BirthdayValues(name="Davor", day=DAY - timedelta(days=1)))
    db_session.commit()

    assert [b.id for b in block_birthdays(db_session, meeting)] == [inside.id, later.id]

    following = make_committee_meeting(db_session, group, DAY + timedelta(days=14))

    assert [b.id for b in block_birthdays(db_session, meeting)] == [inside.id]
    assert following.status == MeetingStatus.PLANNED


def test_birthdays_are_deleted_a_year_after_their_day(db_session: Session, group: Group) -> None:
    day = DAY
    create_birthday(db_session, group, BirthdayValues(name="Alt", day=day - timedelta(days=366)))
    young = create_birthday(
        db_session, group, BirthdayValues(name="Jung", day=day - timedelta(days=300))
    )
    db_session.commit()

    assert purge_old_birthdays(db_session, day) == 1

    assert db_session.scalars(select(CommitteeBirthday.id)).all() == [young.id]


def test_birthday_kinds_and_amounts_are_checked(db_session: Session, group: Group) -> None:
    ok = create_birthday(
        db_session,
        group,
        BirthdayValues(
            name="Anna", day=DAY, member_kind="Ehrenmitglied", gift_amount=Decimal("30")
        ),
    )

    assert ok.member_kind == "honorary"
    assert ok.gift_amount == Decimal("30.00")
    with pytest.raises(CommitteeError):
        create_birthday(db_session, group, BirthdayValues(name="X", day=DAY, member_kind="König"))
    with pytest.raises(CommitteeError):
        create_birthday(db_session, group, BirthdayValues(name="X", day=DAY, age=200))


# --- Snapshot --------------------------------------------------------------------------------


def test_closed_minutes_keep_the_state_of_the_blocks(
    db_session: Session, group: Group, client: TestClient, idp: FakeIdp
) -> None:
    from tutti.modules.ausschuss.meetings import add_section

    headers = bearer(idp.token())
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    meeting = make_committee_meeting(db_session, group, DAY)
    add_section(
        db_session, group, meeting, name="Termine", blocks=(BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS)
    )
    invitation = _appointment(
        db_session,
        group,
        "Fest der Nachbarn",
        DAY + timedelta(days=20),
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.POLLING,
    )
    create_birthday(db_session, group, BirthdayValues(name="Anna", day=DAY + timedelta(days=3)))
    db_session.commit()
    live = client.get(f"{BASE}/meetings/{meeting.id}", headers=headers).json()
    assert live["sections"][0]["appointments"][0]["status"] == "polling"
    assert live["sections"][0]["birthdays"][0]["name"] == "Anna"
    for step in ("running", "review", "final"):
        answer = client.post(
            f"{BASE}/meetings/{meeting.id}/status", headers=headers, json={"status": step}
        )
        assert answer.status_code == 200, answer.text

    set_appointment_status(db_session, group, invitation, AppointmentStatus.ACCEPTED)
    invitation.title = "Umbenannt"
    db_session.commit()
    other = make_committee_meeting(db_session, group, DAY + timedelta(days=14), title="B")
    add_section(db_session, group, other, name="Termine", blocks=(BLOCK_APPOINTMENTS,))
    db_session.commit()

    closed = client.get(f"{BASE}/meetings/{meeting.id}", headers=headers).json()
    later = client.get(f"{BASE}/meetings/{other.id}", headers=headers).json()
    assert closed["sections"][0]["appointments"] == live["sections"][0]["appointments"]
    assert closed["sections"][0]["appointments"][0]["title"] == "Fest der Nachbarn"
    assert later["sections"][0]["appointments"][0]["status"] == "accepted"
    assert later["sections"][0]["appointments"][0]["title"] == "Umbenannt"


# --- API -------------------------------------------------------------------------------------


def test_api_appointments_round_trip(client: TestClient, group: Group, writer: dict) -> None:
    created = client.post(
        f"{BASE}/appointments",
        headers=writer,
        json={
            "title": "Straßenfest",
            "origin": "invitation",
            "host": "Stadt",
            "starts_on": "2027-12-30",
            "ends_on": "2028-01-02",
            "start_time": "14:00",
            "terms": "Gage 300 Euro",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "open" and body["project"] is None and body["start_time"] == "14:00"

    patched = client.patch(
        f"{BASE}/appointments/{body['id']}", headers=writer, json={"status": "accepted"}
    )
    assert patched.json()["status"] == "accepted"
    sent = client.patch(
        f"{BASE}/appointments/{body['id']}", headers=writer, json={"reply_sent": True}
    )
    assert sent.json()["reply_sent"] is True
    listed = client.get(
        f"{BASE}/appointments",
        headers=writer,
        params={"status": "accepted", "starts_on": "2028-01-01"},
    ).json()["items"]
    assert [a["id"] for a in listed] == [body["id"]]
    assert (
        client.get(f"{BASE}/appointments", headers=writer, params={"ends_on": "2027-12-01"}).json()[
            "items"
        ]
        == []
    )
    assert client.delete(f"{BASE}/appointments/{body['id']}", headers=writer).status_code == 204
    assert client.get(f"{BASE}/appointments", headers=writer).json()["items"] == []


def test_api_refuses_wrong_values_and_readers_cannot_write(
    client: TestClient, group: Group, writer: dict, reader: dict
) -> None:
    bad = client.post(
        f"{BASE}/appointments",
        headers=writer,
        json={"title": "X", "starts_on": "2027-06-01", "status": "polling"},
    )
    assert bad.status_code == 422
    nothing = client.patch(
        f"{BASE}/appointments/00000000-0000-0000-0000-000000000000",
        headers=writer,
        json={"title": "Y"},
    )
    assert nothing.status_code == 404
    forbidden = client.post(
        f"{BASE}/appointments", headers=reader, json={"title": "X", "starts_on": "2027-06-01"}
    )
    assert forbidden.status_code == 403
    assert client.get(f"{BASE}/appointments", headers=reader).status_code == 200
    assert client.get(f"{BASE}/birthdays", headers=reader).status_code == 200
    assert (
        client.post(
            f"{BASE}/birthdays", headers=reader, json={"name": "A", "day": "2027-06-01"}
        ).status_code
        == 403
    )


def test_project_is_named_only_with_the_right_to_read_the_organisation(
    client: TestClient, db_session: Session, group: Group, writer: dict, planner: dict, reader: dict
) -> None:
    project = make_project(db_session, group, "Sommerfest")

    refused = client.post(
        f"{BASE}/appointments",
        headers=writer,
        json={"title": "X", "starts_on": "2027-06-01", "project_id": str(project.id)},
    )
    created = client.post(
        f"{BASE}/appointments",
        headers=planner,
        json={"title": "X", "starts_on": "2027-06-01", "project_id": str(project.id)},
    )

    assert refused.status_code == 422
    assert created.json()["project"] == {"id": str(project.id), "name": "Sommerfest"}
    seen = client.get(f"{BASE}/appointments", headers=reader).json()["items"][0]
    assert seen["project"] is None
    # A writer without the right keeps the link when changing something else
    client.patch(
        f"{BASE}/appointments/{created.json()['id']}", headers=writer, json={"title": "Neu"}
    )
    again = client.get(f"{BASE}/appointments", headers=planner).json()["items"][0]
    assert again["title"] == "Neu" and again["project"]["name"] == "Sommerfest"
    cleared = client.patch(
        f"{BASE}/appointments/{created.json()['id']}", headers=planner, json={"project_id": None}
    )
    assert cleared.json()["project"] is None


def test_api_birthdays_round_trip(client: TestClient, group: Group, writer: dict) -> None:
    created = client.post(
        f"{BASE}/birthdays",
        headers=writer,
        json={
            "name": "Hanna Beispiel",
            "day": "2027-06-01",
            "age": 60,
            "member_kind": "supporting",
            "gift_amount": "30",
            "serenade": "wanted",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["gift_amount"] == "30.00" and body["serenade"] == "wanted"
    patched = client.patch(f"{BASE}/birthdays/{body['id']}", headers=writer, json={"done": True})
    assert patched.json()["done"] is True and patched.json()["age"] == 60
    invalid = client.patch(
        f"{BASE}/birthdays/{body['id']}", headers=writer, json={"member_kind": "König"}
    )
    assert invalid.status_code == 422
    client.post(f"{BASE}/birthdays", headers=writer, json={"name": "Bo", "day": "2027-07-01"})

    def names(**params: Any) -> tuple[list[str], int]:
        """Reads a page of the list."""
        page = client.get(f"{BASE}/birthdays", headers=writer, params=params).json()
        return [row["name"] for row in page["items"]], page["total"]

    assert names(starts_on="2027-06-02") == (["Bo"], 1)
    assert names(ends_on="2027-06-30") == (["Hanna Beispiel"], 1)
    assert names(per_page=1) == (["Hanna Beispiel"], 2)
    assert names(per_page=1, page=2) == (["Bo"], 2) and names(per_page=1, page=3) == ([], 2)
    assert client.delete(f"{BASE}/birthdays/{body['id']}", headers=writer).status_code == 204


def test_the_change_log_names_no_birthday(db_session: Session, group: Group) -> None:
    """It tells that one was entered (#1458), but no name may outlive the retention."""
    birthday = create_birthday(
        db_session, group, BirthdayValues(name="Anna", day=DAY, serenade=Serenade.WANTED)
    )
    db_session.commit()

    (event,) = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.object_id == birthday.id)
    ).all()
    assert (event.event, event.data) == ("created", {"object_type": "birthday"})


def test_api_status_change_keeps_a_reply_sent_along(
    client: TestClient, db_session: Session, group: Group, writer: dict
) -> None:
    """``reply_sent`` is reset by a new decision unless the request sends it too."""
    invitation = _appointment(
        db_session,
        group,
        "Fest",
        DAY,
        origin=AppointmentOrigin.INVITATION,
        status=AppointmentStatus.ACCEPTED,
        reply_sent=True,
    )
    url = f"{BASE}/appointments/{invitation.id}"

    kept = client.patch(url, headers=writer, json={"status": "declined", "reply_sent": True})
    assert (kept.json()["status"], kept.json()["reply_sent"]) == ("declined", True)

    reset = client.patch(url, headers=writer, json={"status": "accepted"})
    assert (reset.json()["status"], reset.json()["reply_sent"]) == ("accepted", False)


def test_api_writer_without_organisation_cannot_change_the_project_link(
    client: TestClient, db_session: Session, group: Group, writer: dict, planner: dict
) -> None:
    """Without ``organisation.lesen`` a ``project_id`` is ignored, also ``null``."""
    project = make_project(db_session, group, "Sommerfest")
    created = client.post(
        f"{BASE}/appointments",
        headers=planner,
        json={"title": "X", "starts_on": "2027-06-01", "project_id": str(project.id)},
    ).json()
    url = f"{BASE}/appointments/{created['id']}"

    for value in (None, str(uuid.uuid4())):
        answer = client.patch(url, headers=writer, json={"project_id": value})
        assert answer.status_code == 200, answer.text
    db_session.expire_all()
    stored = db_session.get(CommitteeAppointment, uuid.UUID(created["id"]))
    assert stored.link_id == project.id


def test_birthdays_leave_with_the_housekeeping_and_never_enter_closed_minutes(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A birthday shows while the meeting is open; closing leaves it out, later it is deleted."""
    from tutti.modules.ausschuss import MODULE
    from tutti.modules.ausschuss.meetings import add_section

    headers = bearer(idp.token())
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    meeting = make_committee_meeting(db_session, group, DAY)
    add_section(db_session, group, meeting, name="Termine", blocks=(BLOCK_BIRTHDAYS,))
    create_birthday(db_session, group, BirthdayValues(name="Anna", day=DAY + timedelta(days=3)))
    db_session.commit()
    for step in ("running", "review"):
        answer = client.post(
            f"{BASE}/meetings/{meeting.id}/status", headers=headers, json={"status": step}
        )
        assert answer.status_code == 200, answer.text
    review = client.get(f"{BASE}/meetings/{meeting.id}/minutes", headers=headers).json()
    assert [entry["name"] for entry in review["birthdays"]] == ["Anna"]
    answer = client.post(
        f"{BASE}/meetings/{meeting.id}/status", headers=headers, json={"status": "final"}
    )
    assert answer.status_code == 200, answer.text

    monkeypatch.setattr("tutti.clock.today", lambda: DAY + timedelta(days=3 + 366))
    assert MODULE.housekeeping is not None
    assert MODULE.housekeeping(db_session, settings) == 1

    assert db_session.scalars(select(CommitteeBirthday.id)).all() == []
    closed = client.get(f"{BASE}/meetings/{meeting.id}", headers=headers).json()
    assert closed["sections"][0]["birthdays"] == []
    db_session.refresh(meeting)
    assert meeting.snapshot is not None
    assert meeting.snapshot["birthdays"] == [] and "Anna" not in str(meeting.snapshot)


def test_minutes_closed_with_birthdays_keep_them(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """Minutes closed before #1112 stay as they are: signatures cover their snapshot."""
    from tutti.modules.ausschuss.meetings import add_section

    headers = bearer(idp.token())
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    meeting = make_committee_meeting(db_session, group, DAY)
    add_section(db_session, group, meeting, name="Termine", blocks=(BLOCK_BIRTHDAYS,))
    create_birthday(db_session, group, BirthdayValues(name="Anna", day=DAY + timedelta(days=3)))
    db_session.commit()
    meeting.snapshot = build_snapshot(db_session, meeting)
    meeting.status = MeetingStatus.FINAL
    db_session.commit()

    closed = client.get(f"{BASE}/meetings/{meeting.id}", headers=headers).json()

    assert [entry["name"] for entry in closed["sections"][0]["birthdays"]] == ["Anna"]


def test_closed_minutes_keep_the_words_of_their_time() -> None:
    """A snapshot from before the fixed kinds of membership is still readable (#1063)."""
    entry = {
        "id": str(uuid.uuid4()),
        "name": "Anna",
        "day": "2025-05-03",
        "age": 60,
        "member_kind": "Ehrenmitglied",
        "gift_amount": None,
        "serenade": None,
        "visitors": None,
        "done": None,
    }

    assert block_birthday_out(entry).member_kind == "Ehrenmitglied"
