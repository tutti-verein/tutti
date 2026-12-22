# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages "Termine" and "Geburtstage" and the building blocks of the committee (#596).

Rights (200, 403, 404, module off), the projects shown only to readers of the organisation, the
forms with their refusals, switching the status, and the blocks on the page of a meeting and of
its minutes, live and from the snapshot. Groups, names and dates are invented.
"""

from datetime import date, time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_meeting,
    make_group,
    make_project,
)
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import sign_in, with_permissions
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeMeeting,
    Group,
    MeetingStatus,
    Serenade,
)
from tutti.modules.ausschuss.access import READ, WRITE
from tutti.modules.ausschuss.appointments import AppointmentValues, create_appointment
from tutti.modules.ausschuss.birthdays import BirthdayValues, create_birthday
from tutti.modules.ausschuss.meetings import add_section
from tutti.modules.ausschuss.minutes import change_status
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS

BASE = "/g/beispiel/committee"
APPOINTMENTS = f"{BASE}/appointments"
BIRTHDAYS = f"{BASE}/birthdays"
DAY = date(2027, 5, 12)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Ausschuss and Organisation switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss", "organisation"]
    db_session.commit()
    return group


@pytest.fixture
def writer(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who reads and writes the committee but may not read the organisation.

    :return: The logged-in client.
    """
    sign_in(client, settings, db_session, group, READ, WRITE)
    return client


def make_invitation(
    db: Session, group: Group, title: str = "Weinfest", **values: object
) -> CommitteeAppointment:
    """Creates an invitation that is not decided on.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param title: Title.
    :param values: Further fields of ``AppointmentValues``.
    :return: The invitation.
    """
    fields = {"starts_on": today().replace(year=today().year + 1), **values}
    appointment = create_appointment(
        db,
        group,
        AppointmentValues(title=title, origin=AppointmentOrigin.INVITATION, **fields),  # type: ignore[arg-type]
    )
    db.commit()
    return appointment


def make_birthday(db: Session, group: Group, name: str = "Hanna Beispiel") -> CommitteeBirthday:
    """Creates a birthday ahead.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param name: Name of the person.
    :return: The birthday.
    """
    birthday = create_birthday(
        db, group, BirthdayValues(name=name, day=today().replace(year=today().year + 1), age=60)
    )
    db.commit()
    return birthday


# --- Access -----------------------------------------------------------------------------------


def test_pages_open_for_a_reader_without_buttons(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A reader sees dates and birthdays, but no form and no status button."""
    make_invitation(db_session, group)
    make_birthday(db_session, group)
    sign_in(client, settings, db_session, group, READ)

    page = client.get(APPOINTMENTS)
    assert page.status_code == 200
    assert "Weinfest" in page.text
    assert "new-appointment-modal" not in page.text
    assert '<button name="status"' not in page.text
    page = client.get(BIRTHDAYS)
    assert page.status_code == 200
    assert "Hanna Beispiel" in page.text
    assert "new-birthday-modal" not in page.text
    assert f'href="{APPOINTMENTS}"' in client.get(BASE).text


def test_plain_member_gets_403_and_module_off_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without the read permission 403, a group without the module 404."""
    sign_in(client, settings, db_session, group, WRITE)
    assert client.get(APPOINTMENTS).status_code == 403
    assert client.get(BIRTHDAYS).status_code == 403
    group.enabled_modules = [k for k in group.enabled_modules if k != "ausschuss"]
    db_session.commit()
    assert client.get(APPOINTMENTS).status_code == 404


def test_writing_needs_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Every form answers 403 for a reader and changes nothing."""
    invitation = make_invitation(db_session, group)
    birthday = make_birthday(db_session, group)
    sign_in(client, settings, db_session, group, READ)

    assert (
        client.post(APPOINTMENTS, data={"title": "X", "starts_on": "2027-06-01"}).status_code == 403
    )
    assert client.post(f"{APPOINTMENTS}/{invitation.id}", data={"title": "X"}).status_code == 403
    assert (
        client.post(
            f"{APPOINTMENTS}/{invitation.id}/status", data={"status": "accepted"}
        ).status_code
        == 403
    )
    assert client.post(f"{APPOINTMENTS}/{invitation.id}/delete").status_code == 403
    assert client.post(BIRTHDAYS, data={"name": "X", "day": "2027-06-01"}).status_code == 403
    assert client.post(f"{BIRTHDAYS}/{birthday.id}/done", data={"done": "1"}).status_code == 403
    assert client.post(f"{BIRTHDAYS}/{birthday.id}/delete").status_code == 403
    db_session.expire_all()
    assert db_session.get(CommitteeAppointment, invitation.id).status == AppointmentStatus.OPEN
    assert db_session.get(CommitteeBirthday, birthday.id) is not None


def test_objects_of_another_group_answer_404(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """An appointment or birthday of another group is not found, however it is reached."""
    foreign = make_group(db_session, "fremd")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    appointment = make_invitation(db_session, foreign, "Fremd")
    birthday = make_birthday(db_session, foreign, "Fremde Person")

    for path, data in (
        (f"{APPOINTMENTS}/{appointment.id}", {"title": "X", "starts_on": "2027-06-01"}),
        (f"{APPOINTMENTS}/{appointment.id}/status", {"status": "accepted"}),
        (f"{APPOINTMENTS}/{appointment.id}/delete", {}),
        (f"{BIRTHDAYS}/{birthday.id}", {"name": "X", "day": "2027-06-01"}),
        (f"{BIRTHDAYS}/{birthday.id}/done", {"done": "1"}),
        (f"{BIRTHDAYS}/{birthday.id}/delete", {}),
    ):
        assert writer.post(path, data=data).status_code == 404, path
    assert "Fremd" not in writer.get(APPOINTMENTS).text
    assert "Fremde Person" not in writer.get(BIRTHDAYS).text


def test_project_is_shown_and_linkable_only_with_the_right(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The name of a project and its selection show only for a reader of the organisation."""
    project = make_project(db_session, group, "Sommerfest Beispielstadt")
    create_appointment(
        db_session,
        group,
        AppointmentValues(
            title="Auftritt",
            starts_on=today().replace(year=today().year + 1),
            project_id=project.id,
        ),
        may_link_project=True,
    )
    db_session.commit()
    sign_in(client, settings, db_session, group, READ, WRITE)
    page = client.get(APPOINTMENTS)
    assert "Sommerfest Beispielstadt" not in page.text
    assert 'name="project"' not in page.text
    appointment = db_session.scalar(select(CommitteeAppointment))
    # Saving without the right keeps the link; naming a project is refused
    client.post(
        f"{APPOINTMENTS}/{appointment.id}",
        data={"title": "Auftritt neu", "starts_on": "2027-07-01", "project": str(project.id)},
    )
    db_session.expire_all()
    assert db_session.get(CommitteeAppointment, appointment.id).link_id == project.id

    client.cookies.clear()
    user, _membership = with_permissions(
        db_session, group, "Organisatorin", READ, WRITE, "organisation.lesen"
    )
    log_in(client, user, settings)
    page = client.get(APPOINTMENTS)
    assert "Sommerfest Beispielstadt" in page.text
    assert 'name="project"' in page.text


# --- Forms ------------------------------------------------------------------------------------


def test_create_change_and_delete_an_own_date(writer: TestClient, db_session: Session) -> None:
    """An own date is accepted from the start and can be changed and deleted."""
    response = writer.post(
        APPOINTMENTS,
        data={
            "origin": "own",
            "title": "Sommerkonzert",
            "starts_on": "2027-07-03",
            "starts_at": "17:00",
            "location": "Stadtpark",
            "meeting_point": "Probelokal",
            "meeting_at": "15:45",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    created = db_session.scalar(select(CommitteeAppointment))
    assert created.status == AppointmentStatus.ACCEPTED
    assert created.starts_at == time(17, 0)
    assert created.meeting_at == time(15, 45)

    writer.post(
        f"{APPOINTMENTS}/{created.id}",
        data={"title": "Sommerkonzert II", "starts_on": "2027-07-04", "ends_on": "2027-07-05"},
    )
    db_session.expire_all()
    changed = db_session.get(CommitteeAppointment, created.id)
    assert (changed.title, changed.ends_on) == ("Sommerkonzert II", date(2027, 7, 5))
    assert changed.status == AppointmentStatus.ACCEPTED

    writer.post(f"{APPOINTMENTS}/{created.id}/delete")
    assert db_session.scalar(select(CommitteeAppointment)) is None


def test_refused_entries_come_back_as_a_toast_and_save_nothing(
    writer: TestClient, db_session: Session
) -> None:
    """A missing title, a crooked time, a wrong period and a wrong kind are refused."""
    for data, message in (
        ({"title": "", "starts_on": "2027-07-03"}, "Titel"),
        ({"title": "X", "starts_on": ""}, "ersten Tag"),
        ({"title": "X", "starts_on": "2027-07-03", "starts_at": "17:07"}, "15 Minuten"),
        ({"title": "X", "starts_on": "2027-07-03", "ends_on": "2027-07-01"}, "Ende"),
        ({"title": "X", "starts_on": "2027-07-03", "origin": "party"}, "Termin oder Einladung"),
        ({"title": "X", "starts_on": "kein Datum"}, "Datum"),
    ):
        response = writer.post(APPOINTMENTS, data=data, follow_redirects=True)
        assert response.status_code == 200
        assert message in response.text, data
    assert db_session.scalar(select(CommitteeAppointment)) is None


def test_status_buttons_decide_an_invitation_and_the_answer(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """An invitation goes through its statuses; the answer sent falls back with a new decision."""
    invitation = make_invitation(db_session, group)
    url = f"{APPOINTMENTS}/{invitation.id}/status"

    writer.post(url, data={"status": "polling"})
    writer.post(url, data={"status": "accepted"})
    writer.post(url, data={"reply_sent": "1"})
    db_session.expire_all()
    stored = db_session.get(CommitteeAppointment, invitation.id)
    assert (stored.status, stored.reply_sent) == (AppointmentStatus.ACCEPTED, True)

    writer.post(url, data={"status": "declined"})
    db_session.expire_all()
    stored = db_session.get(CommitteeAppointment, invitation.id)
    assert (stored.status, stored.reply_sent) == (AppointmentStatus.DECLINED, False)

    # An answer to something undecided and an unknown status are refused
    writer.post(url, data={"status": "open"})
    refused = writer.post(url, data={"reply_sent": "1"}, follow_redirects=True)
    assert "Antwort" in refused.text
    writer.post(url, data={"status": "maybe"})
    db_session.expire_all()
    assert db_session.get(CommitteeAppointment, invitation.id).status == AppointmentStatus.OPEN


def test_an_own_date_cannot_be_declined(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Nobody decides over an own date: it only is called off."""
    own = create_appointment(db_session, group, AppointmentValues(title="Probe", starts_on=DAY))
    db_session.commit()
    url = f"{APPOINTMENTS}/{own.id}/status"
    writer.post(url, data={"status": "declined"})
    db_session.expire_all()
    assert db_session.get(CommitteeAppointment, own.id).status == AppointmentStatus.ACCEPTED
    writer.post(url, data={"status": "cancelled"})
    db_session.expire_all()
    assert db_session.get(CommitteeAppointment, own.id).status == AppointmentStatus.CANCELLED


def test_status_returns_only_to_a_local_page_of_the_committee(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """``return_to`` is followed below the committee only; anything else goes back to the list."""
    invitation = make_invitation(db_session, group)
    url = f"{APPOINTMENTS}/{invitation.id}/status"
    meeting_page = f"{BASE}/meetings/{invitation.id}#appointment-1"

    ok = writer.post(
        url, data={"status": "polling", "return_to": meeting_page}, follow_redirects=False
    )
    assert ok.headers["location"] == meeting_page
    for bad in ("https://evil.example/", "//evil.example", "/g/fremd/committee/x", "/\\evil"):
        response = writer.post(
            url, data={"status": "open", "return_to": bad}, follow_redirects=False
        )
        assert response.headers["location"] == APPOINTMENTS, bad


def test_filters_and_the_folded_past(writer: TestClient, db_session: Session, group: Group) -> None:
    """The default lists dates ahead; the filter "Alles" adds the past ones in a folded block."""
    create_appointment(
        db_session, group, AppointmentValues(title="Altes Fest", starts_on=date(2020, 5, 1))
    )
    make_invitation(db_session, group, "Neues Fest")
    db_session.commit()

    ahead = writer.get(APPOINTMENTS)
    assert "Neues Fest" in ahead.text
    assert "Altes Fest" not in ahead.text
    everything = writer.get(f"{APPOINTMENTS}?period=all")
    assert "Altes Fest" in everything.text
    assert "<details" in everything.text
    only_open = writer.get(f"{APPOINTMENTS}?status=accepted&period=all")
    assert "Neues Fest" not in only_open.text
    assert "Altes Fest" in only_open.text
    # An unknown filter value is ignored instead of failing
    assert writer.get(f"{APPOINTMENTS}?status=x&period=x").status_code == 200


def test_close_dates_show_a_hint(writer: TestClient, db_session: Session, group: Group) -> None:
    """Dates on one weekend carry the hint; a date over New Year sorts at its first day."""
    saturday = date(2099, 1, 3)
    create_appointment(db_session, group, AppointmentValues(title="Konzert", starts_on=saturday))
    make_invitation(db_session, group, "Fest", starts_on=date(2099, 1, 4))
    make_invitation(
        db_session,
        group,
        "Jahreswechsel",
        starts_on=date(2098, 12, 29),
        ends_on=date(2099, 1, 2),
    )
    page = writer.get(f"{APPOINTMENTS}?period=all").text
    assert "Am selben Wochenende wie „Konzert“" in page or "Überschneidung mit „Konzert“" in page
    assert page.index("Jahreswechsel") < page.index("Konzert") < page.index(">Fest<")


def test_birthdays_forms_tick_and_delete(writer: TestClient, db_session: Session) -> None:
    """A birthday is created with a decimal comma, changed, ticked off and deleted."""
    writer.post(
        BIRTHDAYS,
        data={
            "name": "Otto Muster",
            "day": "2027-08-01",
            "age": "80",
            "member_kind": "Ehrenmitglied",
            "gift_amount": "50,5",
            "serenade": "wanted",
            "visitors": "Vorsitz",
        },
    )
    birthday = db_session.scalar(select(CommitteeBirthday))
    assert (birthday.age, birthday.member_kind, str(birthday.gift_amount)) == (
        80,
        "honorary",
        "50.50",
    )
    assert birthday.serenade == Serenade.WANTED

    writer.post(f"{BIRTHDAYS}/{birthday.id}", data={"name": "Otto M.", "day": "2027-08-02"})
    writer.post(f"{BIRTHDAYS}/{birthday.id}/done", data={"done": "1"})
    db_session.expire_all()
    changed = db_session.get(CommitteeBirthday, birthday.id)
    assert (changed.name, changed.day, changed.done) == ("Otto M.", date(2027, 8, 2), True)
    # Changing the entry keeps the tick
    writer.post(f"{BIRTHDAYS}/{birthday.id}", data={"name": "Otto M.", "day": "2027-08-02"})
    db_session.expire_all()
    assert db_session.get(CommitteeBirthday, birthday.id).done is True

    writer.post(f"{BIRTHDAYS}/{birthday.id}/delete")
    assert db_session.scalar(select(CommitteeBirthday)) is None


def test_a_thousands_dot_in_the_amount_of_a_gift(writer: TestClient, db_session: Session) -> None:
    """A dot between the thousands is read right, with and without a comma (#1013)."""
    for name, amount in (("Eins", "1.000"), ("Zwei", "1.234,50")):
        writer.post(BIRTHDAYS, data={"name": name, "day": "2027-08-01", "gift_amount": amount})
    stored = {
        row.name: str(row.gift_amount) for row in db_session.scalars(select(CommitteeBirthday))
    }
    assert stored == {"Eins": "1000.00", "Zwei": "1234.50"}


def test_refused_birthdays_save_nothing(writer: TestClient, db_session: Session) -> None:
    """A missing name or day, a wrong age, amount, kind or serenade are refused."""
    for data in (
        {"name": "", "day": "2027-08-01"},
        {"name": "X", "day": ""},
        {"name": "X", "day": "2027-08-01", "age": "alt"},
        {"name": "X", "day": "2027-08-01", "age": "200"},
        {"name": "X", "day": "2027-08-01", "gift_amount": "viel"},
        {"name": "X", "day": "2027-08-01", "member_kind": "Gast"},
        {"name": "X", "day": "2027-08-01", "serenade": "laut"},
    ):
        response = writer.post(BIRTHDAYS, data=data, follow_redirects=True)
        assert response.status_code == 200
    assert db_session.scalar(select(CommitteeBirthday)) is None


# --- Building blocks --------------------------------------------------------------------------


def meeting_with_blocks(db: Session, group: Group, day: date = DAY) -> CommitteeMeeting:
    """Creates a meeting with a section that holds both building blocks.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param day: Day of the meeting.
    :return: The meeting.
    """
    meeting = make_committee_meeting(db, group, day, title=f"Sitzung {day}")
    add_section(db, group, meeting, name="Vorstand", blocks=(BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS))
    db.commit()
    return meeting


def test_blocks_show_on_the_meeting_and_the_minutes_page(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The page of a meeting and its minutes list dates ahead, open invitations and birthdays."""
    meeting = meeting_with_blocks(db_session, group)
    create_appointment(
        db_session, group, AppointmentValues(title="Sommerkonzert", starts_on=date(2027, 6, 5))
    )
    make_invitation(db_session, group, "Weinfest", starts_on=date(2027, 9, 1))
    create_birthday(db_session, group, BirthdayValues(name="Hanna Beispiel", day=date(2027, 5, 20)))
    create_birthday(db_session, group, BirthdayValues(name="Spät Dran", day=date(2028, 1, 1)))
    db_session.commit()

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text
    for text in ("Sommerkonzert", "Weinfest", "Hanna Beispiel"):
        assert text in page
    assert "Spät Dran" not in page
    assert '<button name="status"' in page

    writer.post(f"{BASE}/meetings/{meeting.id}/minutes/status", data={"status": "running"})
    minutes = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    for text in ("Sommerkonzert", "Weinfest", "Hanna Beispiel"):
        assert text in minutes


def test_reader_sees_blocks_without_buttons(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without ``ausschuss.schreiben`` the blocks are read-only."""
    meeting = meeting_with_blocks(db_session, group)
    make_invitation(db_session, group, "Weinfest", starts_on=date(2027, 9, 1))
    sign_in(client, settings, db_session, group, READ)
    page = client.get(f"{BASE}/meetings/{meeting.id}").text
    assert "Weinfest" in page
    assert '<button name="status"' not in page
    assert 'name="done"' not in page


def test_block_status_button_returns_to_the_meeting(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """Switching an invitation in the block comes back to the meeting page."""
    meeting = meeting_with_blocks(db_session, group)
    invitation = make_invitation(db_session, group, "Weinfest", starts_on=date(2027, 9, 1))
    page = writer.get(f"{BASE}/meetings/{meeting.id}").text
    assert (
        f'name="return_to" value="{BASE}/meetings/{meeting.id}#appointment-{invitation.id}"' in page
    )

    response = writer.post(
        f"{APPOINTMENTS}/{invitation.id}/status",
        data={"status": "accepted", "return_to": f"{BASE}/meetings/{meeting.id}"},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{BASE}/meetings/{meeting.id}"


def test_invitation_accepted_in_meeting_a_shows_as_date_in_meeting_b_and_a_keeps_its_state(
    writer: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The acceptance of the issue: B shows the new state, the closed minutes of A the old one."""
    from tests.factories import make_user

    meeting_a = meeting_with_blocks(db_session, group, date(2027, 5, 12))
    invitation = make_invitation(db_session, group, "Weinfest", starts_on=date(2027, 9, 1))
    user = make_user(db_session, "Schriftführer")
    for status in (MeetingStatus.RUNNING, MeetingStatus.REVIEW, MeetingStatus.FINAL):
        change_status(db_session, group, meeting_a, status, user, can_release=True)
    db_session.commit()
    assert meeting_a.snapshot["appointments"][0]["status"] == "open"

    meeting_b = meeting_with_blocks(db_session, group, date(2027, 6, 9))
    writer.post(f"{APPOINTMENTS}/{invitation.id}/status", data={"status": "accepted"})

    live = writer.get(f"{BASE}/meetings/{meeting_b.id}").text
    assert "Weinfest" in live
    assert "Zugesagt" in live
    closed = writer.get(f"{BASE}/meetings/{meeting_a.id}").text
    assert "Weinfest" in closed
    assert "Zugesagt" not in closed
    assert '<button name="status"' not in closed
    closed_minutes = writer.get(f"{BASE}/meetings/{meeting_a.id}/minutes").text
    assert "Weinfest" in closed_minutes
    assert "Zugesagt" not in closed_minutes
    assert '<button name="status"' not in closed_minutes

    # Deleting the invitation later leaves the closed minutes as they were
    writer.post(f"{APPOINTMENTS}/{invitation.id}/delete")
    assert "Weinfest" in writer.get(f"{BASE}/meetings/{meeting_a.id}").text


def test_actions_return_to_the_page_with_its_filter(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """The forms of the list carry the current query, so a filter survives an action."""
    invitation = make_invitation(db_session, group)
    birthday = make_birthday(db_session, group)

    page = writer.get(f"{APPOINTMENTS}?period=all&status=open").text
    assert f"{APPOINTMENTS}?period=all&amp;status=open#appointment-{invitation.id}" in page
    assert (
        f"{BIRTHDAYS}?period=all#birthday-{birthday.id}"
        in writer.get(f"{BIRTHDAYS}?period=all").text
    )

    target = f"{APPOINTMENTS}?period=all#appointment-{invitation.id}"
    moved = writer.post(
        f"{APPOINTMENTS}/{invitation.id}/status",
        data={"status": "polling", "return_to": target},
        follow_redirects=False,
    )
    assert moved.headers["location"] == target


def test_ticking_a_birthday_with_an_unreadable_kind_is_refused(
    writer: TestClient, db_session: Session, group: Group
) -> None:
    """A stored kind the rules no longer accept turns the tick into a refusal, not an error page."""
    birthday = make_birthday(db_session, group)
    birthday.member_kind = "Gönner"
    db_session.commit()

    response = writer.post(
        f"{BIRTHDAYS}/{birthday.id}/done", data={"done": "1"}, follow_redirects=True
    )

    assert response.status_code == 200
    assert "Mitgliedschaft" in response.text
    db_session.expire_all()
    assert db_session.get(CommitteeBirthday, birthday.id).done is False
