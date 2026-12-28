# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the committee in the personal calendar subscription (#604).

The four kinds (own tasks with a due day, general meetings, meetings, accepted dates) through the
secret link, as a calendar fetches it: what an entry holds and what never leaves, confidential
items above all, the rights checked anew at every fetch, a UID that survives a move, and entries
that disappear when they are done, called off or declined. General meetings are for every member,
with less in the entry and only once the invitation is out (#1223). Then the choice on the page
and over the API (through the MCP server: ``tests/test_mcp_core_tools.py``). Groups, names and
dates are invented.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_group,
    make_user,
)
from tests.test_ausschuss_meeting_pages import sign_in
from tests.test_ausschuss_meetings_api import _limited, idp  # noqa: F401 - fixture of the tokens
from tests.test_ausschuss_mine import a_task
from tests.test_calendar_feed import unfolded
from tutti.calendar_feed.service import FEED_PREFIX, feed_of, make_feed, offered_kinds
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    AttendanceStatus,
    CommitteeMeeting,
    CommitteeTaskStatus,
    Group,
    MeetingKind,
    MeetingStatus,
    Membership,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss.appointments import (
    AppointmentValues,
    create_appointment,
    set_appointment_status,
)
from tutti.modules.ausschuss.assembly import AssemblyDetails, details_of, update_assembly
from tutti.modules.ausschuss.assembly_rules import AssemblyRules
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    cancel_meeting,
    create_meeting,
    reinstate_meeting,
    reschedule_meeting,
    set_attendance,
)
from tutti.modules.ausschuss.tasks import set_task_status

PAGE = "/g/beispiel/profile/calendar"
READ = "ausschuss.lesen"
OWN = "ausschuss.eigene"
CONFIDENTIAL = "ausschuss.vertraulich"
TASKS = "ausschuss.tasks"
ASSEMBLIES = "ausschuss.assemblies"
MEETINGS = "ausschuss.meetings"
APPOINTMENTS = "ausschuss.appointments"
ALL = (TASKS, ASSEMBLIES, MEETINGS, APPOINTMENTS)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "ausschuss"]
    db_session.commit()
    return created


@pytest.fixture
def reader(client: TestClient, settings: Settings, db_session: Session, group: Group) -> Membership:
    """Logs in a member of the committee, who may also see confidential items.

    :return: The membership.
    """
    return sign_in(client, settings, db_session, group, READ, OWN, CONFIDENTIAL)


def link(db: Session, member: Membership, kinds: Sequence[str] = ALL) -> str:
    """Makes the calendar link of a member with these kinds.

    :param db: Database session, committed.
    :param member: The member.
    :param kinds: Chosen kinds.
    :return: Path of the feed.
    """
    _feed, token = make_feed(db, member.user, offered_kinds(db, member.user), kinds)
    db.commit()
    return f"{FEED_PREFIX}/{token}.ics"


def fetch(client: TestClient, path: str) -> str:
    """Fetches a feed like a calendar.

    :param client: Test client.
    :param path: Path of the feed.
    :return: The iCal text, unfolded.
    """
    response = client.get(path)
    assert response.status_code == 200
    return unfolded(response.text)


def utc(day: date, at: time) -> str:
    """Writes a local time of the club as the feed does.

    :param day: The day.
    :param at: Time of day on the clock of the installation.
    :return: The value in UTC.
    """
    return f"{datetime.combine(day, at).astimezone().astimezone(UTC):%Y%m%dT%H%M%SZ}"


def grant(db: Session, member: Membership, *keys: str) -> None:
    """Gives the only role of a member exactly these permissions.

    :param db: Database session, committed.
    :param member: The member.
    :param keys: Permission keys.
    """
    member.roles[0].permissions = [RolePermission(permission=key) for key in keys]
    db.commit()


# --- Tasks --------------------------------------------------------------------------------------


def test_only_own_open_tasks_with_a_due_day_are_in_the_feed(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """An own task is an all-day entry with its title and a link; nothing of others or the text."""
    other = add_member(db_session, group, make_user(db_session, "Olga Andere"), Role.MEMBER)
    due = today() + timedelta(days=5)
    task = a_task(db_session, group, reader, other, title="Angebot einholen", due_on=due)
    task.note = "Streng geheime Notiz"
    a_task(db_session, group, other, title="Fremde Aufgabe", due_on=due)
    a_task(db_session, group, reader, title="Ohne Frist")
    db_session.commit()

    text = fetch(client, link(db_session, reader, [TASKS]))

    assert text.count("BEGIN:VEVENT") == 1
    assert f"UID:ausschuss-task-{task.id}@" in text
    assert "SUMMARY:Angebot einholen" in text
    assert f"DTSTART;VALUE=DATE:{due:%Y%m%d}" in text
    assert "CATEGORIES:Stadtkapelle Beispielstadt" in text
    assert f"/g/beispiel/committee/mine#task-{task.id}" in text
    for hidden in ("Fremde Aufgabe", "Ohne Frist", "geheime", "Olga", "Streit um die Kasse"):
        assert hidden not in text


@pytest.mark.parametrize("closed", [CommitteeTaskStatus.DONE, CommitteeTaskStatus.DROPPED])
def test_a_moved_task_keeps_its_uid_and_a_closed_one_disappears(
    client: TestClient,
    db_session: Session,
    group: Group,
    reader: Membership,
    closed: CommitteeTaskStatus,
) -> None:
    """The new due day moves the one entry; done and dropped tasks leave the feed."""
    day = today() + timedelta(days=3)
    task = a_task(db_session, group, reader, due_on=day)
    path = link(db_session, reader, [TASKS])
    before = fetch(client, path)

    task.due_on = day + timedelta(days=7)
    db_session.commit()
    after = fetch(client, path)
    set_task_status(db_session, task, closed, reader.user)
    db_session.commit()

    uid = f"UID:ausschuss-task-{task.id}@"
    assert before.count(uid) == 1 and after.count(uid) == 1
    assert f"DTSTART;VALUE=DATE:{day:%Y%m%d}" not in after
    assert f"DTSTART;VALUE=DATE:{day + timedelta(days=7):%Y%m%d}" in after
    assert "BEGIN:VEVENT" not in fetch(client, path)


def test_a_confidential_item_leaves_no_trace_in_the_feed(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Even the one responsible, holding the right, gets the same feed as without such a task."""
    meeting = make_committee_meeting(db_session, group, today() + timedelta(days=2))
    # A section is on the agenda everybody reads, so adding one may show as a change
    section = make_committee_section(db_session, group, meeting)
    # The feed writes whole seconds: only an old stamp shows for sure that the meeting was touched
    long_ago = datetime(2026, 1, 5, 12, tzinfo=UTC)
    db_session.execute(
        update(CommitteeMeeting)
        .where(CommitteeMeeting.id == meeting.id)
        .values(updated_at=long_ago)
    )
    db_session.commit()
    path = link(db_session, reader)
    before = client.get(path)

    make_committee_item(db_session, group, section, "Kündigung", confidential=True)
    a_task(
        db_session,
        group,
        reader,
        confidential=True,
        title="Gespräch führen",
        due_on=today() + timedelta(days=3),
        # Long ago, so its own meeting is no entry either
        meeting_day=today() - timedelta(days=200),
    )
    after = client.get(path)

    assert "LAST-MODIFIED:20260105T120000Z" in before.text
    assert after.text == before.text
    assert after.headers["etag"] == before.headers["etag"]


def test_a_task_that_becomes_confidential_leaves_the_feed(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """The flag of the item counts at the moment of the fetch."""
    from tutti.models import CommitteeItem

    task = a_task(db_session, group, reader, due_on=today())
    path = link(db_session, reader, [TASKS])
    assert "Angebot einholen" in fetch(client, path)

    db_session.get(CommitteeItem, task.item_id).confidential = True
    db_session.commit()

    assert "BEGIN:VEVENT" not in fetch(client, path)


# --- Meetings -----------------------------------------------------------------------------------


def test_meetings_carry_title_time_and_place_only(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """A meeting is timed when its start is known; people, online link and agenda stay in Tutti."""
    day = today() + timedelta(days=9)
    timed = create_meeting(
        db_session,
        group,
        MeetingValues(
            day=day,
            title="Ausschusssitzung",
            starts_at=time(19, 30),
            ends_at=time(21),
            location="Probelokal",
            online_url="https://meet.example.org/geheimer-raum",
            chair=Person(name="Vera Vorstand"),
            minutes_by=Person(name="Sven Schrift"),
        ),
        None,
    )
    all_day = make_committee_meeting(db_session, group, day + timedelta(days=1), title="Klausurtag")
    old = make_committee_meeting(db_session, group, today() - timedelta(days=60), title="Lang her")
    section = make_committee_section(db_session, group, timed)
    make_committee_item(db_session, group, section, "Neue Uniformen")
    db_session.commit()

    text = fetch(client, link(db_session, reader, [MEETINGS]))

    assert f"UID:ausschuss-meeting-{timed.id}@" in text
    assert f"DTSTART:{utc(day, time(19, 30))}\r\nDTEND:{utc(day, time(21))}" in text
    assert "LOCATION:Probelokal" in text
    assert f"/g/beispiel/committee/meetings/{timed.id}" in text
    assert f"UID:ausschuss-meeting-{all_day.id}@" in text
    assert f"DTSTART;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}" in text
    assert f"{old.id}" not in text
    for hidden in ("Vera", "Sven", "geheimer-raum", "Neue Uniformen"):
        assert hidden not in text


def test_a_moved_meeting_moves_and_a_cancelled_one_disappears(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """The meeting keeps its UID on another day and leaves the feed once it is called off."""
    day = today() + timedelta(days=4)
    meeting = make_committee_meeting(db_session, group, day)
    path = link(db_session, reader, [MEETINGS])
    before = fetch(client, path)

    reschedule_meeting(db_session, group, meeting, day + timedelta(days=14))
    db_session.commit()
    after = fetch(client, path)
    cancel_meeting(db_session, meeting)
    db_session.commit()

    uid = f"UID:ausschuss-meeting-{meeting.id}@"
    assert before.count(uid) == 1 and after.count(uid) == 1
    assert f"DTSTART;VALUE=DATE:{day:%Y%m%d}" not in after
    assert "BEGIN:VEVENT" not in fetch(client, path)


def test_a_meeting_the_member_excused_themselves_from_is_left_out(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Only the own excuse counts, and saying yes again brings the meeting back."""
    other = add_member(db_session, group, make_user(db_session, "Olga Andere"), Role.MEMBER)
    meeting = make_committee_meeting(db_session, group, today() + timedelta(days=4))
    path = link(db_session, reader, [MEETINGS])

    def answer(person: Membership, status: AttendanceStatus) -> str:
        """Notes an answer and fetches the feed.

        :param person: Who answers.
        :param status: The answer.
        :return: The feed.
        """
        set_attendance(db_session, group, meeting, Person(membership_id=person.id), status)
        db_session.commit()
        return fetch(client, path)

    assert f"{meeting.id}" in answer(other, AttendanceStatus.EXCUSED)
    assert f"{meeting.id}" not in answer(reader, AttendanceStatus.EXCUSED)
    assert f"{meeting.id}" in answer(reader, AttendanceStatus.PRESENT)


def test_minutes_taken_over_are_no_entry(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """A meeting from before Tutti is history, also when it was last week (#603)."""
    meeting = make_committee_meeting(db_session, group, today() - timedelta(days=7))
    meeting.imported = True
    db_session.commit()

    assert "BEGIN:VEVENT" not in fetch(client, link(db_session, reader, [MEETINGS]))


# --- General meetings ---------------------------------------------------------------------------


@pytest.fixture
def plain(client: TestClient, settings: Settings, db_session: Session, group: Group) -> Membership:
    """Logs in a member whose role grants nothing at all.

    :return: The membership.
    """
    return sign_in(client, settings, db_session, group)


def an_assembly(
    db: Session,
    group: Group,
    day: date,
    *,
    published_on: date | None = None,
    title: str = "Ordentliche Mitgliederversammlung",
) -> CommitteeMeeting:
    """Plans a general meeting with everything a calendar must not show.

    :param db: Database session, committed.
    :param group: The group.
    :param day: Day of the meeting.
    :param published_on: Day the invitation was published, ``None`` for not yet.
    :param title: Title.
    :return: The meeting.
    """
    meeting = create_meeting(
        db,
        group,
        MeetingValues(
            day=day,
            title=title,
            starts_at=time(19),
            ends_at=time(22),
            location="Gasthaus Krone",
            online_url="https://meet.example.org/geheimer-raum",
            chair=Person(name="Vera Vorstand"),
            minutes_by=Person(name="Sven Schrift"),
        ),
        None,
    )
    rules = AssemblyRules(MeetingKind.GENERAL_ASSEMBLY, 14, "Amtsblatt", 7)
    update_assembly(db, group, meeting, AssemblyDetails(rules, published_on))
    section = make_committee_section(db, group, meeting, "Wahlen im Vorstand")
    make_committee_item(db, group, section, "Entlastung der Kasse")
    make_committee_item(db, group, section, "Streit um die Kasse", confidential=True)
    db.commit()
    return meeting


def publish(db: Session, group: Group, meeting: CommitteeMeeting, day: date | None) -> None:
    """Notes the day the invitation was published.

    :param db: Database session, committed.
    :param group: The group.
    :param meeting: The general meeting.
    :param day: The day, ``None`` takes it back.
    """
    update_assembly(db, group, meeting, AssemblyDetails(details_of(meeting).rules, day))
    db.commit()


def test_every_member_gets_a_general_meeting_with_title_time_and_place_only(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """Without any right the entry has no link, no text, no people and nothing of the agenda."""
    day = today() + timedelta(days=20)
    meeting = an_assembly(db_session, group, day, published_on=today())
    make_committee_meeting(db_session, group, day, title="Ausschusssitzung")
    create_appointment(db_session, group, AppointmentValues("Ständchen", day))
    a_task(db_session, group, plain, due_on=day)
    db_session.commit()
    path = link(db_session, plain, [ASSEMBLIES])
    # As if the rights were lost after the choice
    feed_of(db_session, plain.user).kinds = list(ALL)
    db_session.commit()

    text = fetch(client, path)

    lines = text.split("BEGIN:VEVENT")[1].split("END:VEVENT")[0].strip().splitlines()
    assert text.count("BEGIN:VEVENT") == 1
    assert [line.partition(":")[0] for line in lines] == [
        "UID",
        "DTSTAMP",
        "DTSTART",
        "DTEND",
        "SUMMARY",
        "LOCATION",
        "CATEGORIES",
    ]
    assert f"UID:ausschuss-meeting-{meeting.id}@" in text
    assert "SUMMARY:Ordentliche Mitgliederversammlung" in text
    assert f"DTSTART:{utc(day, time(19))}\r\nDTEND:{utc(day, time(22))}" in text
    assert "LOCATION:Gasthaus Krone" in text
    for hidden in ("/committee", "http", "Vera", "Sven", "Wahlen", "Kasse", "Amtsblatt"):
        assert hidden not in text

    # Work of the committee on it leaves no trace, not even a time
    meeting.online_url = "https://meet.example.org/anderer-raum"
    meeting.updated_at += timedelta(hours=1)
    db_session.commit()
    assert fetch(client, path) == text


def test_a_member_without_any_right_finds_the_page_in_the_profile(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """The general meetings alone are a reason to offer it, as long as the module is on (#1364)."""
    entry = f'href="{PAGE}"'
    assert entry in client.get("/g/beispiel/profile").text

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert entry not in client.get("/g/beispiel/profile").text


def test_a_general_meeting_shows_from_the_day_its_invitation_is_published(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """While it is prepared, or announced for a later day, members outside do not know of it."""
    meeting = an_assembly(db_session, group, today() + timedelta(days=30))
    path = link(db_session, plain, [ASSEMBLIES])
    assert "BEGIN:VEVENT" not in fetch(client, path)

    publish(db_session, group, meeting, today() + timedelta(days=1))
    assert "BEGIN:VEVENT" not in fetch(client, path)

    publish(db_session, group, meeting, today())
    assert f"UID:ausschuss-meeting-{meeting.id}@" in fetch(client, path)

    publish(db_session, group, meeting, None)
    assert "BEGIN:VEVENT" not in fetch(client, path)


def test_a_reader_gets_a_general_meeting_while_it_is_prepared_and_with_a_link(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """The committee plans with it; without the right the published one stays, minus the link."""
    meeting = an_assembly(db_session, group, today() + timedelta(days=30))
    path = link(db_session, reader)
    uid = f"UID:ausschuss-meeting-{meeting.id}@"
    page = f"/g/beispiel/committee/meetings/{meeting.id}"
    text = fetch(client, path)
    assert text.count(uid) == 1 and page in text
    for hidden in ("geheimer-raum", "Vera", "Sven", "Wahlen", "Kasse", "Amtsblatt"):
        assert hidden not in text

    grant(db_session, reader, OWN)
    assert "BEGIN:VEVENT" not in fetch(client, path)

    publish(db_session, group, meeting, today())
    text = fetch(client, path)
    assert text.count(uid) == 1 and "/committee" not in text


def test_a_called_off_general_meeting_disappears_and_a_reinstated_one_comes_back(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """Nobody keeps an evening free for a meeting that does not take place."""
    day = today() + timedelta(days=20)
    meeting = an_assembly(db_session, group, day, published_on=today())
    path = link(db_session, plain, [ASSEMBLIES])
    assert f"DTSTART:{utc(day, time(19))}" in fetch(client, path)

    cancel_meeting(db_session, meeting)
    db_session.commit()
    assert "BEGIN:VEVENT" not in fetch(client, path)

    reinstate_meeting(db_session, meeting)
    reschedule_meeting(db_session, group, meeting, day + timedelta(days=7))
    db_session.commit()
    text = fetch(client, path)
    assert text.count(f"UID:ausschuss-meeting-{meeting.id}@") == 1
    assert f"DTSTART:{utc(day + timedelta(days=7), time(19))}" in text


def test_past_general_meetings_follow_the_rules_of_the_other_meetings(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """Closed minutes make one public, a month later it leaves; taken-over ones never show."""
    closed = an_assembly(db_session, group, today() - timedelta(days=5), title="Letzte Woche")
    closed.status = MeetingStatus.FINAL
    old = today() - timedelta(days=60)
    an_assembly(db_session, group, old, published_on=old, title="Lang her")
    imported = an_assembly(
        db_session, group, today() - timedelta(days=3), published_on=old, title="Aus dem Archiv"
    )
    imported.imported = True
    db_session.commit()

    text = fetch(client, link(db_session, plain, [ASSEMBLIES]))

    assert text.count("BEGIN:VEVENT") == 1 and "SUMMARY:Letzte Woche" in text


def test_a_general_meeting_ends_with_the_module_and_the_membership(
    client: TestClient, db_session: Session, group: Group, plain: Membership
) -> None:
    """Switched off the module gives nothing and offers nothing; other groups never do."""
    foreign = make_group(db_session, "fremd", "Brassband Musterhausen")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    day = today() + timedelta(days=20)
    an_assembly(db_session, foreign, day, published_on=today(), title="Fremde Versammlung")
    an_assembly(db_session, group, day, published_on=today())
    path = link(db_session, plain, [ASSEMBLIES])
    text = fetch(client, path)
    assert text.count("BEGIN:VEVENT") == 1 and "Fremde" not in text

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert "BEGIN:VEVENT" not in fetch(client, path)
    assert offered_kinds(db_session, plain.user) == []

    # Still in some group, but no longer in this one
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    other = make_group(db_session, "dritte", "Exampleton Community Band")
    add_member(db_session, other, plain.user, Role.MEMBER)
    db_session.delete(plain)
    db_session.commit()
    assert "BEGIN:VEVENT" not in fetch(client, path)


def test_an_app_admin_gets_the_general_meetings_of_their_own_groups_only(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Administering a group is no membership, and only roles give the link (#1046)."""
    admin = make_user(db_session, "Ada Admin", is_admin=True)
    home = make_group(db_session, "daheim", "Brassband Musterhausen")
    add_member(db_session, home, admin, Role.MEMBER)
    day = today() + timedelta(days=20)
    meeting = an_assembly(db_session, group, day, published_on=today())
    assert ASSEMBLIES not in [kind.key for kind in offered_kinds(db_session, admin)]
    _feed, token = make_feed(db_session, admin, offered_kinds(db_session, admin))
    feed_of(db_session, admin).kinds = [ASSEMBLIES, MEETINGS]
    db_session.commit()
    path = f"{FEED_PREFIX}/{token}.ics"
    assert "BEGIN:VEVENT" not in fetch(client, path)

    member = add_member(db_session, group, admin, Role.MEMBER)
    db_session.commit()
    text = fetch(client, path)
    assert text.count("BEGIN:VEVENT") == 1
    assert "/committee/" not in text

    grant(db_session, member, READ)
    text = fetch(client, path)
    assert text.count("BEGIN:VEVENT") == 1
    assert f"/g/beispiel/committee/meetings/{meeting.id}" in text


def test_general_meetings_are_a_choice_of_their_own(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Sittings and general meetings are chosen apart, and none of them stands in twice."""
    day = today() + timedelta(days=20)
    an_assembly(db_session, group, day, published_on=today())
    make_committee_meeting(db_session, group, day, title="Ausschusssitzung")
    path = link(db_session, reader, [ASSEMBLIES])

    def shown(*kinds: str) -> list[str]:
        """Chooses kinds on the page and fetches the feed.

        :param kinds: Chosen kinds.
        :return: Titles in the feed.
        """
        client.post(f"{PAGE}/kinds", data={"kinds": list(kinds)})
        lines = fetch(client, path).splitlines()
        return [line.removeprefix("SUMMARY:") for line in lines if line.startswith("SUMMARY:")]

    assert shown(ASSEMBLIES) == ["Ordentliche Mitgliederversammlung"]
    assert shown(MEETINGS) == ["Ausschusssitzung"]
    assert shown(MEETINGS, ASSEMBLIES) == ["Ausschusssitzung", "Ordentliche Mitgliederversammlung"]
    assert shown() == []


# --- Dates --------------------------------------------------------------------------------------


def test_only_accepted_dates_are_in_the_feed(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Own dates and accepted invitations show; open, declined and called-off ones do not."""
    day = today() + timedelta(days=20)
    own = create_appointment(
        db_session, group, AppointmentValues("Probenwochenende", day, day + timedelta(days=2))
    )
    invitation = create_appointment(
        db_session,
        group,
        AppointmentValues(
            "Bezirksmusikfest",
            day,
            starts_at=time(10),
            ends_at=time(18),
            host="Vereinsvorsitzende Helga Gast",
            location="Musterhausen",
            meeting_point="Bei Familie Privat",
            meeting_at=time(9),
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.ACCEPTED,
            terms="Gage 300 Euro",
            note="Unter uns",
        ),
    )
    for status in (AppointmentStatus.OPEN, AppointmentStatus.POLLING, AppointmentStatus.DECLINED):
        create_appointment(
            db_session,
            group,
            AppointmentValues(
                f"Einladung {status}", day, origin=AppointmentOrigin.INVITATION, status=status
            ),
        )
    db_session.commit()
    path = link(db_session, reader, [APPOINTMENTS])

    text = fetch(client, path)

    assert text.count("BEGIN:VEVENT") == 2
    assert f"UID:ausschuss-appointment-{own.id}@" in text
    # The end of an all-day entry is the day after
    assert f"DTEND;VALUE=DATE:{day + timedelta(days=3):%Y%m%d}" in text
    assert f"UID:ausschuss-appointment-{invitation.id}@" in text
    assert f"DTSTART:{utc(day, time(10))}\r\nDTEND:{utc(day, time(18))}" in text
    assert "LOCATION:Musterhausen" in text
    for hidden in ("Einladung", "Helga", "Privat", "Gage", "Unter uns"):
        assert hidden not in text

    set_appointment_status(db_session, group, invitation, AppointmentStatus.DECLINED)
    set_appointment_status(db_session, group, own, AppointmentStatus.CANCELLED)
    db_session.commit()
    assert "BEGIN:VEVENT" not in fetch(client, path)


def test_times_that_do_not_make_a_span_still_give_a_valid_entry(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Several days without an end keep all their days; an end at the start lasts an hour."""
    day = today() + timedelta(days=20)
    create_appointment(
        db_session,
        group,
        AppointmentValues("Konzertreise", day, day + timedelta(days=1), starts_at=time(8)),
    )
    create_appointment(
        db_session, group, AppointmentValues("Übergabe", day, starts_at=time(12), ends_at=time(12))
    )
    db_session.commit()

    text = fetch(client, link(db_session, reader, [APPOINTMENTS]))

    assert (
        f"DTSTART;VALUE=DATE:{day:%Y%m%d}\r\n"
        f"DTEND;VALUE=DATE:{day + timedelta(days=2):%Y%m%d}" in text
    )
    assert f"DTSTART:{utc(day, time(12))}\r\nDTEND:{utc(day, time(13))}" in text


# --- Rights -------------------------------------------------------------------------------------


def test_rights_are_checked_at_every_fetch(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """Each kind goes with its right; the module switched off and leaving end all of them."""
    a_task(
        db_session,
        group,
        reader,
        due_on=today(),
        meeting_day=today() + timedelta(days=1),
    )
    create_appointment(db_session, group, AppointmentValues("Ständchen", today()))
    db_session.commit()
    path = link(db_session, reader)
    text = fetch(client, path)
    assert all(shown in text for shown in ("Angebot", "Ausschusssitzung", "Ständchen"))

    grant(db_session, reader, OWN)
    text = fetch(client, path)
    assert "Angebot" in text
    assert "Ausschusssitzung" not in text and "Ständchen" not in text

    grant(db_session, reader, READ)
    text = fetch(client, path)
    assert "Angebot" not in text
    assert "Ausschusssitzung" in text and "Ständchen" in text

    grant(db_session, reader, READ, OWN)
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert "BEGIN:VEVENT" not in fetch(client, path)

    db_session.delete(reader)
    db_session.commit()
    assert client.get(path).status_code == 404


def test_nothing_of_another_group_is_in_the_feed(
    client: TestClient, db_session: Session, group: Group, reader: Membership
) -> None:
    """The committee of a group the member is not in stays out."""
    foreign = make_group(db_session, "fremd", "Brassband Musterhausen")
    foreign.enabled_modules = [*foreign.enabled_modules, "ausschuss"]
    db_session.commit()
    make_committee_meeting(db_session, foreign, today(), title="Fremde Sitzung")
    create_appointment(db_session, foreign, AppointmentValues("Fremder Termin", today()))
    db_session.commit()

    assert "BEGIN:VEVENT" not in fetch(client, link(db_session, reader))


# --- Choice -------------------------------------------------------------------------------------


def test_a_new_link_starts_with_the_defaults_and_the_page_offers_what_the_rights_allow(
    client: TestClient, db_session: Session, reader: Membership
) -> None:
    """The committee sees four kinds, a plain member the tasks and general meetings, the default."""
    assert client.post(f"{PAGE}/link").status_code == 200
    page = client.get(PAGE).text
    for key in ALL:
        assert f'value="{key}"' in page
    assert f'value="{TASKS}" checked' in page
    assert f'value="{ASSEMBLIES}" checked' in page
    assert f'value="{MEETINGS}" checked' not in page
    assert f'value="{APPOINTMENTS}" checked' not in page

    chosen = client.post(f"{PAGE}/kinds", data={"kinds": [MEETINGS]}, follow_redirects=False)
    assert chosen.status_code == 303
    assert f'value="{MEETINGS}" checked' in client.get(PAGE).text

    client.post(f"{PAGE}/delete")
    grant(db_session, reader, OWN)
    client.post(f"{PAGE}/link")
    page = client.get(PAGE).text
    assert f'value="{TASKS}" checked' in page
    assert f'value="{ASSEMBLIES}" checked' in page
    assert MEETINGS not in page and APPOINTMENTS not in page
    refused = client.post(f"{PAGE}/kinds", data={"kinds": [MEETINGS]})
    assert refused.status_code == 400


def test_the_api_offers_and_takes_the_kinds_of_the_committee(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp,  # noqa: F811
) -> None:
    """``/me/calendar`` names the four kinds with their labels; a new link takes the defaults."""
    api = "/api/v1/me/calendar"
    headers, anna = _limited(db_session, group, idp, "sub-anna", READ, OWN)

    offered = client.get(api, headers=headers).json()["kinds"]
    made = client.post(api, headers=headers)
    chosen = client.put(f"{api}/kinds", json={"kinds": list(ALL)}, headers=headers)
    grant(db_session, anna, OWN)
    refused = client.put(f"{api}/kinds", json={"kinds": [APPOINTMENTS]}, headers=headers)

    assert [(kind["key"], kind["label"]) for kind in offered] == [
        (TASKS, "Meine Aufgaben aus Sitzungen mit Frist"),
        (ASSEMBLIES, "Mitgliederversammlungen"),
        (MEETINGS, "Sitzungen des Ausschusses"),
        (APPOINTMENTS, "Zugesagte Termine des Ausschusses"),
    ]
    assert made.status_code == 201
    assert [kind["key"] for kind in made.json()["kinds"] if kind["selected"]] == [TASKS, ASSEMBLIES]
    assert all(kind["selected"] for kind in chosen.json()["kinds"])
    assert refused.status_code == 422
