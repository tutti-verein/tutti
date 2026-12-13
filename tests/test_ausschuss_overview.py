# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start page of the committee (#600): service, figures and its API route.

The next meeting with its agenda, the member's own open tasks, overdue tasks, invitations without a
decision, birthdays up to the next meeting, the latest closed minutes and open drafts. Nothing
confidential may show without ``ausschuss.vertraulich``, in no list and in no total; the figures
count meetings, tasks and decisions only and leave out what is confidential. Groups, names and
dates are invented.
"""

# ruff: noqa: F811
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    make_committee_meeting,
    make_group,
    make_user,
)
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    BASE,
    _limited,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeMeeting,
    Group,
    MeetingStatus,
    Membership,
)
from tutti.modules.ausschuss import MODULE
from tutti.modules.ausschuss.appointments import AppointmentValues, create_appointment
from tutti.modules.ausschuss.birthdays import BirthdayValues, create_birthday
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
from tutti.modules.ausschuss.items import ItemValues, create_item
from tutti.modules.ausschuss.meetings import add_section, close_meeting
from tutti.modules.ausschuss.overview import find_next_meeting, overview
from tutti.modules.ausschuss.stats import counts, overview_figures, stat_snapshot
from tutti.modules.ausschuss.tasks import AssigneeValues, TaskValues, create_task


class World:
    """The meetings the tests look at."""

    soon: CommitteeMeeting
    later: CommitteeMeeting
    closed: CommitteeMeeting
    review: CommitteeMeeting


def build_world(db: Session, group: Group, membership: Membership) -> World:
    """Builds meetings, items, tasks, decisions, invitations and birthdays.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param membership: Member who carries two of the tasks, one of them of a confidential item.
    :return: The meetings.
    """
    now = today()
    world = World()
    world.closed = make_committee_meeting(db, group, now - timedelta(days=30), title="Vergangene")
    section = add_section(db, group, world.closed, name="Vorstand")
    shown = create_item(db, group, section, ItemValues(title="Alter Punkt", result="Erledigt."))
    hidden = create_item(
        db, group, section, ItemValues(title="Geheimer alter Punkt", confidential=True)
    )
    create_decision(db, group, world.closed, DecisionValues(text="Beschluss A", item_id=shown.id))
    create_decision(
        db, group, world.closed, DecisionValues(text="Geheimbeschluss", item_id=hidden.id)
    )
    me = AssigneeValues(person=Person(membership_id=membership.id))
    create_task(
        db,
        group,
        world.closed,
        TaskValues(
            title="Heute fällig vor Tagen",
            due_on=now - timedelta(days=3),
            item_id=shown.id,
            assignees=(me,),
        ),
    )
    create_task(
        db,
        group,
        world.closed,
        TaskValues(
            title="Geheim überfällig",
            due_on=now - timedelta(days=9),
            item_id=hidden.id,
            assignees=(me,),
        ),
    )
    create_task(
        db,
        group,
        world.closed,
        TaskValues(title="Noch nicht fällig", due_on=now + timedelta(days=20), item_id=shown.id),
    )
    world.closed.status = MeetingStatus.REVIEW
    db.flush()
    close_meeting(db, world.closed, make_user(db), require_signatures=False)

    world.review = make_committee_meeting(db, group, now - timedelta(days=5), title="In Durchsicht")
    world.review.status = MeetingStatus.REVIEW

    world.soon = make_committee_meeting(db, group, now + timedelta(days=10), title="Nächste")
    board = add_section(db, group, world.soon, name="Vorstand")
    money = add_section(db, group, world.soon, name="Finanzen")
    create_item(db, group, board, ItemValues(title="Probenlokal"))
    create_item(db, group, board, ItemValues(title="Personalfall", confidential=True))
    create_item(db, group, money, ItemValues(title="Kassenbericht"))
    world.later = make_committee_meeting(db, group, now + timedelta(days=40), title="Später")

    create_appointment(
        db,
        group,
        AppointmentValues(
            title="Einladung Nachbarverein",
            starts_on=now + timedelta(days=30),
            origin=AppointmentOrigin.INVITATION,
        ),
    )
    create_appointment(
        db,
        group,
        AppointmentValues(
            title="Beantwortet",
            starts_on=now + timedelta(days=31),
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.ACCEPTED,
        ),
    )
    create_appointment(
        db,
        group,
        AppointmentValues(
            title="Vorbei",
            starts_on=now - timedelta(days=4),
            origin=AppointmentOrigin.INVITATION,
        ),
    )
    create_birthday(db, group, BirthdayValues(name="Erika Beispiel", day=now + timedelta(days=4)))
    create_birthday(
        db, group, BirthdayValues(name="Nach der Sitzung", day=now + timedelta(days=12))
    )
    db.commit()
    return world


@pytest.fixture
def world(db_session: Session, group: Group, maintainer: dict[str, str]) -> World:
    """Builds the meetings, tasks and appointments; the API user carries two tasks.

    :param db_session: Database session of the test.
    :param group: The group with the module on.
    :param maintainer: Makes the API user a member of the committee.
    :return: The meetings.
    """
    return build_world(db_session, group, db_session.scalars(select(Membership)).first())


def context(group: Group, member: Membership, *, confidential: bool) -> GroupContext:
    """Builds the group context of a reader for the service.

    :param group: The group.
    :param member: The membership of the reader.
    :param confidential: Whether the reader holds ``ausschuss.vertraulich``.
    :return: A context that holds the right to read, and the confidential one when asked.
    """
    rights = {"ausschuss.lesen", "ausschuss.eigene"}
    if confidential:
        rights.add("ausschuss.vertraulich")
    return GroupContext(
        group=group, user=member.user, membership=member, permissions=frozenset(rights)
    )


def test_next_meeting_is_the_planned_one_nearest_with_visible_items_only(
    client: TestClient,
    group: Group,
    world: World,
    writer: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """The agenda shows the items of the reader, numbered without gap; the right shows all."""
    plain = client.get(f"{BASE}/overview", headers=writer).json()["next_meeting"]
    full = client.get(f"{BASE}/overview", headers=maintainer).json()["next_meeting"]

    assert plain["meeting"]["title"] == "Nächste"
    assert plain["meeting"]["items"] == 2
    assert [
        (s["name"], [(i["number"], i["title"]) for i in s["items"]]) for s in plain["sections"]
    ] == [
        ("Vorstand", [(1, "Probenlokal")]),
        ("Finanzen", [(2, "Kassenbericht")]),
    ]
    assert "Personalfall" not in str(plain)
    assert full["meeting"]["items"] == 3
    assert [i["title"] for s in full["sections"] for i in s["items"]] == [
        "Probenlokal",
        "Personalfall",
        "Kassenbericht",
    ]


def test_a_running_meeting_comes_first_and_a_called_off_one_never(
    db_session: Session, group: Group, world: World
) -> None:
    """A meeting that runs is the next one; planned ones in the past and called-off ones are not."""
    assert find_next_meeting(db_session, group).id == world.soon.id
    world.soon.status = MeetingStatus.CANCELLED
    db_session.commit()
    assert find_next_meeting(db_session, group).id == world.later.id
    world.review.status = MeetingStatus.RUNNING
    db_session.commit()
    assert find_next_meeting(db_session, group).id == world.review.id


def test_a_running_meeting_in_the_past_does_not_empty_the_birthday_stretch(
    client: TestClient, db_session: Session, group: Group, world: World, reader: dict[str, str]
) -> None:
    """A meeting that still runs from an earlier day leaves the stretch at the fallback span."""
    world.review.status = MeetingStatus.RUNNING
    db_session.commit()

    body = client.get(f"{BASE}/overview", headers=reader).json()

    assert body["next_meeting"]["meeting"]["title"] == "In Durchsicht"
    assert body["birthdays_until"] == (today() + timedelta(weeks=6)).isoformat()
    assert "Erika Beispiel" in [entry["name"] for entry in body["birthdays"]]


def test_without_any_meeting_the_overview_is_empty_but_answers(
    client: TestClient, group: Group, reader: dict[str, str]
) -> None:
    """A group without meetings gets empty lists and zeros, and six weeks of birthdays."""
    body = client.get(f"{BASE}/overview", headers=reader).json()

    assert body["next_meeting"] is None and body["last_minutes"] is None
    assert body["drafts"] == [] and body["overdue_tasks"] == [] and body["own_tasks"] == []
    assert (body["open_total"], body["overdue_total"], body["own_total"]) == (0, 0, 0)
    assert body["birthdays_until"] == (today() + timedelta(weeks=6)).isoformat()


def test_overdue_tasks_and_totals_leave_out_the_confidential_ones(
    client: TestClient,
    group: Group,
    world: World,
    writer: dict[str, str],
    maintainer: dict[str, str],
) -> None:
    """The list and the totals of the reader without the right do not contain the secret task."""
    plain = client.get(f"{BASE}/overview", headers=writer).json()
    full = client.get(f"{BASE}/overview", headers=maintainer).json()

    assert [task["title"] for task in plain["overdue_tasks"]] == ["Heute fällig vor Tagen"]
    assert (plain["overdue_total"], plain["open_total"]) == (1, 2)
    assert [task["title"] for task in full["overdue_tasks"]] == [
        "Geheim überfällig",
        "Heute fällig vor Tagen",
    ]
    assert (full["overdue_total"], full["open_total"]) == (2, 3)
    assert "Geheim" not in str(plain)
    assert plain["overdue_tasks"][0]["assignees"] == ["Api User"]


def test_own_tasks_are_those_of_the_member_without_confidential_ones(
    client: TestClient,
    group: Group,
    world: World,
    maintainer: dict[str, str],
    writer: dict[str, str],
) -> None:
    """The member sees their open tasks; the writer, who carries none, sees none."""
    mine = client.get(f"{BASE}/overview", headers=maintainer).json()
    other = client.get(f"{BASE}/overview", headers=writer).json()

    assert [task["title"] for task in mine["own_tasks"]] == [
        "Geheim überfällig",
        "Heute fällig vor Tagen",
    ]
    assert mine["own_total"] == 2
    assert (other["own_tasks"], other["own_total"]) == ([], 0)


def test_the_own_tasks_of_a_member_without_the_right_skip_the_secret_one(
    db_session: Session, group: Group, world: World
) -> None:
    """The member who carries a confidential task does not get it on the start page without the
    right (the page "Für mich" still shows it to them)."""
    membership = db_session.scalars(select(Membership)).first()
    page = overview(db_session, context(group, membership, confidential=False))
    full = overview(db_session, context(group, membership, confidential=True))

    assert [task.title for task in page.own_tasks] == ["Heute fällig vor Tagen"]
    assert page.own_total == 1
    assert full.own_total == 2


def test_invitations_birthdays_last_minutes_and_drafts(
    client: TestClient, group: Group, world: World, writer: dict[str, str]
) -> None:
    """Undecided invitations ahead, birthdays up to the next meeting, latest closed minutes."""
    body = client.get(f"{BASE}/overview", headers=writer).json()

    assert [entry["title"] for entry in body["invitations"]] == ["Einladung Nachbarverein"]
    assert [entry["name"] for entry in body["birthdays"]] == ["Erika Beispiel"]
    assert body["birthdays_until"] == (today() + timedelta(days=10)).isoformat()
    closed = body["last_minutes"]
    assert closed["meeting"]["id"] == str(world.closed.id)
    assert (closed["meeting"]["items"], closed["decisions"], closed["tasks"]) == (1, 1, 2)
    assert [draft["title"] for draft in body["drafts"]] == ["In Durchsicht"]
    assert body["topics_requested"] == 0


def test_last_minutes_count_what_the_reader_sees(
    client: TestClient, group: Group, world: World, maintainer: dict[str, str]
) -> None:
    """With the right the closed minutes show the items, decisions and tasks of the secret item."""
    closed = client.get(f"{BASE}/overview", headers=maintainer).json()["last_minutes"]

    assert (closed["meeting"]["items"], closed["decisions"], closed["tasks"]) == (2, 2, 3)


def test_the_overview_needs_the_read_right_and_the_module(
    client: TestClient, db_session: Session, group: Group, world: World, idp, reader: dict[str, str]
) -> None:
    """403 without the read right, 404 for an outsider, a foreign group and the module off."""
    own, _membership = _limited(db_session, group, idp, "sub-own", "ausschuss.eigene")
    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()

    assert client.get(f"{BASE}/overview", headers=reader).status_code == 200
    assert client.get(f"{BASE}/overview", headers=own).status_code == 403
    assert client.get("/api/v1/g/fremd/committee/overview", headers=reader).status_code == 404
    assert client.get(f"{BASE}/overview").status_code == 401
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(f"{BASE}/overview", headers=reader).status_code == 404


# --- Figures --------------------------------------------------------------------------------


def test_figures_count_without_what_is_confidential_or_called_off(
    db_session: Session, group: Group, world: World
) -> None:
    """Meetings of the year, open and overdue tasks and decisions; secrets do not count."""
    called_off = make_committee_meeting(db_session, group, today(), title="Abgesagt")
    called_off.status = MeetingStatus.CANCELLED
    db_session.commit()

    values = counts(db_session, group)

    # Meetings of this year that were not called off; the ones 30, 5 days ago and ahead may fall
    # into the last or the next year around New Year, so count them the same way
    in_year = [
        meeting
        for meeting in db_session.scalars(select(CommitteeMeeting))
        if meeting.status != MeetingStatus.CANCELLED and meeting.day.year == today().year
    ]
    assert values["ausschuss.meetings_year"] == len(in_year)
    assert values["ausschuss.tasks_open"] == 2
    assert values["ausschuss.tasks_overdue"] == 1
    assert values["ausschuss.decisions_year"] == sum(
        1 for meeting in in_year if meeting.id == world.closed.id
    )
    assert stat_snapshot(db_session, group) == values


def test_figures_are_numbers_with_links_and_no_people(
    db_session: Session, group: Group, world: World
) -> None:
    """The start page figures carry keys, labels and links, only counts."""
    figures = overview_figures(db_session, group)

    assert [figure.key for figure in figures] == [
        "ausschuss.meetings_year",
        "ausschuss.tasks_open",
        "ausschuss.tasks_overdue",
        "ausschuss.decisions_year",
    ]
    assert all(isinstance(figure.value, int) and figure.permission is None for figure in figures)
    assert [figure.key for figure in figures] == [figure.key for figure in MODULE.stat_figures]
    assert MODULE.overview_figures is overview_figures and MODULE.stat_snapshot is stat_snapshot
    assert "Geheim" not in str(figures)


def test_the_nightly_snapshot_stores_the_figures(
    db_session: Session, group: Group, world: World
) -> None:
    """A group with the module gets the four figures in the daily statistics."""
    from tutti.stats.daily import snapshot_group
    from tutti.stats.read import group_stats

    snapshot_group(db_session, group, today())
    db_session.commit()

    stats = group_stats(db_session, group)
    section = next(entry for entry in stats.modules if entry.key == "ausschuss")
    assert {figure.key: figure.value for figure in section.figures}["ausschuss.tasks_open"] == 2
