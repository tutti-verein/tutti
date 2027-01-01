# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for what the modules put on the start page "Für mich" (#1365).

Shifts and folder are tested here, the other blocks next to their pages (receipts in
``test_inventar_mine.py``, signatures in ``test_ausschuss_signing_web.py``, claims in the tests of
the expenses). Two guards cover all modules: the page sends as many queries for many entries as
for few, and every tile the start page had until 28.12.2026 is still reached.
"""

from datetime import date, time, timedelta

import pytest
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_project,
    make_score_set,
    make_setlist,
    make_task,
    make_user,
)
from tests.helpers import count_queries
from tests.test_my_folder import add_part, instrument_named
from tests.test_overview_nav_tiles import make_context
from tutti.access import GroupContext, all_permission_keys
from tutti.clock import today
from tutti.config import Settings
from tutti.home_blocks.kinds import HomeEntry
from tutti.home_blocks.service import home_blocks
from tutti.models import (
    Group,
    MemberInstrument,
    Membership,
    PartRequestReason,
    PlanningPerson,
    PlanningProject,
    Role,
)
from tutti.models.setlist import SetlistKind, SetlistStatus
from tutti.modules import MODULES, group_admin_sections, group_nav_sections, overview_sections
from tutti.modules.noten.part_requests.service import Wanted, member_person
from tutti.modules.noten.part_requests.service import create as create_requests
from tutti.modules.organisation.helpers import PersonValues, create_person
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_shift,
)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Noten and Organisation.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = ["noten", "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def member(db_session: Session, group: Group) -> Membership:
    """Creates a plain member.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The membership.
    """
    return add_member(db_session, group, make_user(db_session, "Mia"), Role.MEMBER)


def entries(db: Session, member: Membership, key: str) -> tuple[list[HomeEntry], int]:
    """Reads one block of a member who holds every right.

    :param db: Database session.
    :param member: The member.
    :param key: Key of the block.
    :return: The entries and the number of all.
    """
    ctx = GroupContext(member.group, member.user, member, frozenset(all_permission_keys()))
    block = next(each for each in home_blocks(db, ctx) if each.place.key == key)
    return list(block.entries), block.total


def plan_shifts(
    db: Session, group: Group, member: Membership, name: str, days: int
) -> PlanningProject:
    """Plans one shift of the member on each of the next days.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param member: The member who helps.
    :param name: Name of the project.
    :param days: Number of days, from tomorrow on.
    :return: The project.
    """
    project = make_project(db, group, name, event_starts_on=today() + timedelta(days=1))
    area = create_area(db, group, project, AreaValues("Bar"))
    # One card per member, however many projects they help in
    helper = db.query(PlanningPerson).filter_by(membership_id=member.id).one_or_none()
    if helper is None:
        helper = create_person(db, group, PersonValues(last_name="Muster"))
        helper.membership_id = member.id
    for number in range(days):
        day = create_day(db, group, project, DayValues(today() + timedelta(days=number + 1)))
        shift = create_shift(
            db, group, project, ShiftValues(area.id, day.id, time(18), time(21), False)
        )
        add_assignment(db, group, shift, AssignmentValues(helper.id))
    db.commit()
    return project


def test_shifts_come_with_day_time_and_project(
    db_session: Session, group: Group, member: Membership
) -> None:
    """The next five by day, with the number of all; nobody else sees them."""
    plan_shifts(db_session, group, member, "Sommerfest", 6)

    shown, total = entries(db_session, member, "shifts")

    assert (len(shown), total) == (5, 6)
    assert [each.on for each in shown] == [today() + timedelta(days=n) for n in range(1, 6)]
    assert "18:00" in shown[0].detail and "Sommerfest" in shown[0].detail
    assert shown[0].path == "/organisation/mine#schichten"
    other = add_member(db_session, group, make_user(db_session, "Ben"))
    assert entries(db_session, other, "shifts") == ([], 0)


def test_folder_lists_planned_events_before_the_repertoire(
    db_session: Session, settings: Settings, group: Group, member: Membership
) -> None:
    """Past, played and undated events stay out; each says how much the member can play."""
    march = make_score_set(db_session, group, "Marsch", archive_number="A-1")
    polka = make_score_set(db_session, group, "Polka", archive_number="A-2")
    add_part(db_session, settings, march, "Trompete in B", 2, 1)
    add_part(db_session, settings, march, "Trompete in B", None, 1)
    add_part(db_session, settings, polka, "Horn in F", None, 1)
    soon = today() + timedelta(days=3)
    fair = make_setlist(db_session, group, "Dorffest", event_date=soon + timedelta(days=9))
    make_setlist(db_session, group, "Probe", event_date=soon)
    make_setlist(db_session, group, "Gestern", event_date=today() - timedelta(days=1))
    make_setlist(db_session, group, "Ohne Tag")
    make_setlist(db_session, group, "Gespielt", event_date=soon, status=SetlistStatus.PLAYED)
    book = make_setlist(db_session, group, "Marschbuch")
    book.kind, book.type_id = SetlistKind.REPERTOIRE, None
    for piece in (march, polka):
        add_piece_entry(db_session, fair, piece)
    add_piece_entry(db_session, book, march)

    shown, total = entries(db_session, member, "folder")
    assert [each.label for each in shown] == ["Probe", "Dorffest", "Marschbuch"] and total == 3
    assert shown[0].detail == "noch ohne Stücke" and shown[2].on is None
    assert shown[1].detail.startswith("Trag dein Instrument im Profil ein")

    trumpet = instrument_named(db_session, "Trompete")
    db_session.add(
        MemberInstrument(membership_id=member.id, instrument_id=trumpet.id, tuning="B", part="2")
    )
    db_session.commit()
    db_session.refresh(member)
    shown, _total = entries(db_session, member, "folder")
    assert [each.detail for each in shown[1:]] == [
        "1 von 2 Stücken mit deiner Stimme",
        "1 von 1 Stücken mit deiner Stimme",
    ]
    assert shown[1].path == f"/folder/{fair.id}"


def test_more_entries_cost_no_more_queries(
    db_session: Session, group: Group, member: Membership
) -> None:
    """Tasks, shifts and setlists of three projects are read with the queries of one (#376)."""

    def fill(name: str, amount: int) -> None:
        """Adds a project with shifts, tasks, setlists and requests for printed parts.

        :param name: Name of the project.
        :param amount: How many of each.
        """
        project = plan_shifts(db_session, group, member, name, amount)
        for number in range(amount):
            make_task(
                db_session,
                project,
                f"{name} {number}",
                assignee_membership_id=member.id,
                due_on=date(2031, 6, number + 1),
            )
            event = make_setlist(
                db_session, group, f"{name} {number}", event_date=today() + timedelta(days=number)
            )
            score_set = make_score_set(db_session, group, f"{name} {number}")
            add_piece_entry(db_session, event, score_set)
            create_requests(
                db_session,
                group,
                member.user,
                member_person(member),
                [Wanted(score_set, "")],
                PartRequestReason.LOST,
            )
        db_session.commit()

    def queries() -> int:
        """Counts the SELECT statements of the whole start page.

        :return: Their number.
        """
        db_session.expire_all()
        ctx = GroupContext(member.group, member.user, member, frozenset(all_permission_keys()))
        with count_queries(db_session.get_bind()) as statements:
            blocks = home_blocks(db_session, ctx)
        assert all(block.total for block in blocks if block.place.key != "receipts")
        return len(statements)

    fill("Eins", 1)
    few = queries()
    fill("Zwei", 3)
    fill("Drei", 4)

    assert queries() == few


@pytest.mark.parametrize("key", [None, *sorted(all_permission_keys())])
def test_every_former_tile_is_reached_through_the_sidebar(key: str | None) -> None:
    """The start page had a tile for each page; without tiles the sidebar has to lead there.

    Checked for a user with all rights and for each right alone, so an entry that is only shown
    to holders of a single right (Satzung) cannot be lost. ``/scores?status=incomplete`` is the
    list of the scores with a filter that the start page of the module links to.

    :param key: The only permission of the user, ``None`` for all.
    """
    ctx = make_context(frozenset(all_permission_keys()) if key is None else frozenset({key}))
    links = {
        link.url
        for section in (*group_nav_sections(ctx, "/"), *group_admin_sections(ctx, "/"))
        for link in section.links
    }

    tiles = {tile.url for section in overview_sections(None, ctx) for tile in section.tiles}

    # A filter of the list "Notensätze", not a page of its own
    known = {"/g/beispiel/scores?status=incomplete"}
    assert tiles - links <= known


def test_the_keys_and_places_of_the_blocks_are_unique() -> None:
    """Two blocks with one key would share a layout; the order was decided on 28.12.2026."""
    blocks = sorted(
        (block for module in MODULES for block in module.home_blocks), key=lambda b: b.position
    )

    assert [block.key for block in blocks] == [
        "shifts",
        "signatures",
        "expenses",
        "part-requests",
        "receipts",
        "my-part-requests",
        "folder",
    ]
    assert len({block.position for block in blocks}) == len(blocks)
