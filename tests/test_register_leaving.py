# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the exit from the club (#724): status "Ausgetreten" ends what a person had.

Areas, functions and other statuses end the day before, planned ones go, the access link is
revoked, the memberships follow, and the person leaves the standard lists. All people are invented.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.register_link_helpers import (
    give_area,
    keeper_context,
    make_club,
    make_person,
    membership_of,
)
from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import (
    Group,
    RegisterAccessLink,
    RegisterAreaPeriod,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    User,
    ValueKind,
)
from tutti.modules.mitglieder import access_links, erasure, periods
from tutti.modules.mitglieder.membership_sync import sync_person
from tutti.modules.mitglieder.people import PeopleFilter, RegisterPersonError, list_people
from tutti.modules.mitglieder.register import default_meaning
from tutti.modules.mitglieder.stats import counts
from tutti.modules.mitglieder.values import update_value

EXIT = date(2026, 12, 1)


def status_value(db: Session, account_id, name: str) -> RegisterValue:
    """Finds or creates a status value.

    :param db: Database session.
    :param account_id: The club.
    :param name: Name of the status.
    :return: The value.
    """
    found = db.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == name,
        )
    )
    if found is None:
        found = RegisterValue(
            account_id=account_id,
            kind=ValueKind.STATUS,
            name=name,
            meaning=default_meaning(ValueKind.STATUS, name),
        )
        db.add(found)
        db.flush()
    return found


def test_exit_ends_periods_links_and_membership(db_session: Session) -> None:
    """An "Ausgetreten" status ends the area, deletes a planned one, revokes the link."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    add_member(
        db_session, group, make_user(db_session, "Besitzerin"), Role.MEMBER, extra_roles=("board",)
    )
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, group.account, "1", user=user)
    area = give_area(db_session, person, group, date(2020, 1, 1))
    planned = give_area(db_session, person, group, date(2027, 6, 1))
    active = status_value(db_session, group.account_id, "Aktiv")
    db_session.add(
        RegisterStatusPeriod(person_id=person.id, value_id=active.id, valid_from=date(2020, 1, 1))
    )
    db_session.flush()
    sync_person(db_session, person)
    link = RegisterAccessLink(
        person_id=person.id,
        account_id=person.account_id,
        token_hash="h" * 64,
        created_at=access_links.clock_now(),
        expires_at=access_links.clock_now().replace(year=2099),
    )
    db_session.add(link)
    db_session.commit()
    assert membership_of(db_session, group, user) is not None
    planned_id = planned.id

    left = status_value(db_session, group.account_id, "Ausgetreten")
    periods.add_period(db_session, ctx, person, "status", ref_id=left.id, valid_from=EXIT)
    db_session.commit()

    db_session.refresh(area)
    assert area.valid_to == date(2026, 11, 30)
    assert db_session.get(RegisterAreaPeriod, planned_id) is None
    ended = db_session.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.value_id == active.id)
    ).one()
    assert ended.valid_to == date(2026, 11, 30)
    db_session.refresh(link)
    assert link.revoked_at is not None
    assert membership_of(db_session, group, user) is None


def test_left_people_leave_the_standard_lists(db_session: Session) -> None:
    """The list hides people who left; "former" and a status filter show them."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    stayer = make_person(db_session, group.account, "1", "Bleibt")
    leaver = make_person(db_session, group.account, "2", "Geht")
    left = status_value(db_session, group.account_id, "Ausgetreten")
    periods.add_period(db_session, ctx, leaver, "status", ref_id=left.id, valid_from=EXIT)
    db_session.commit()

    def names(flt: PeopleFilter) -> list[str]:
        page = list_people(db_session, group.account_id, flt)
        return [row.person.last_name for row in page.rows]

    day = date(2027, 6, 1)
    assert names(PeopleFilter(on=day, sort="number")) == ["Bleibt"]
    assert names(PeopleFilter(on=day, sort="number", former=True)) == ["Bleibt", "Geht"]
    assert names(PeopleFilter(on=day, sort="number", status_id=left.id)) == ["Geht"]
    assert names(PeopleFilter(on=date(2026, 11, 1), sort="number")) == ["Bleibt", "Geht"]
    assert stayer.id != leaver.id


def test_reentry_and_remark_change_keep_later_periods(db_session: Session) -> None:
    """A finished leaving does not touch what began after it; a remark change does not rerun it."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    person = make_person(db_session, group.account, "1")
    left = status_value(db_session, group.account_id, "Ausgetreten")
    active = status_value(db_session, group.account_id, "Aktiv")
    periods.add_period(
        db_session,
        ctx,
        person,
        "status",
        ref_id=left.id,
        valid_from=date(2020, 1, 1),
        valid_to=date(2025, 12, 31),
    )
    periods.add_period(
        db_session, ctx, person, "status", ref_id=active.id, valid_from=date(2026, 1, 1)
    )
    back = give_area(db_session, person, group, date(2026, 1, 1))
    db_session.commit()
    row = db_session.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.value_id == left.id)
    ).one()

    periods.update_period(db_session, ctx, person, "status", row, {"remark": "Umzug"})
    periods.update_period(db_session, ctx, person, "status", row, {"valid_to": date(2025, 12, 30)})

    db_session.refresh(back)
    assert back.valid_to is None
    assert (
        db_session.scalars(
            select(RegisterStatusPeriod).where(RegisterStatusPeriod.value_id == active.id)
        )
        .one()
        .valid_to
        is None
    )


def test_future_exit_keeps_the_link_and_deceased_ends_too(db_session: Session) -> None:
    """A leaving in the future ends nothing before its day; "Verstorben" ends like it."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    person = make_person(db_session, group.account, "1")
    link = RegisterAccessLink(
        person_id=person.id,
        account_id=person.account_id,
        token_hash="k" * 64,
        created_at=access_links.clock_now(),
        expires_at=access_links.clock_now().replace(year=2099),
    )
    db_session.add(link)
    area = give_area(db_session, person, group, date(2020, 1, 1))
    db_session.commit()
    dead = status_value(db_session, group.account_id, "Verstorben")

    periods.add_period(
        db_session, ctx, person, "status", ref_id=dead.id, valid_from=date(2099, 1, 1)
    )
    db_session.refresh(link)
    assert link.revoked_at is None and area.valid_to == date(2098, 12, 31)

    periods.add_period(db_session, ctx, person, "status", ref_id=dead.id, valid_from=EXIT)
    db_session.refresh(area)
    assert area.valid_to == date(2026, 11, 30)
    db_session.refresh(link)
    assert link.revoked_at is not None


def club_member(db: Session) -> tuple[Group, GroupContext, User, RegisterPerson]:
    """Creates a person with a login who was a member before and came back in 2005.

    :param db: Database session, committed at the end.
    :return: The group, the context of the keeper, the user and the person.
    """
    (group,) = make_club(db, "beispiel")
    ctx = keeper_context(db, group)
    user = make_user(db, "Erika Muster")
    person = make_person(db, group.account, "1", user=user)
    active = status_value(db, group.account_id, "Aktiv")
    for start, end in ((date(1990, 1, 1), date(1999, 12, 31)), (date(2005, 1, 1), None)):
        periods.add_period(
            db, ctx, person, "status", ref_id=active.id, valid_from=start, valid_to=end
        )
    give_area(db, person, group, date(2005, 3, 1))
    sync_person(db, person)
    db.commit()
    return group, ctx, user, person


def rows_of(db: Session) -> set[tuple[object, date | None, date | None]]:
    """Reads every status and area of the test.

    :param db: Database session.
    :return: Value and days of each.
    """
    db.expire_all()
    return {
        (row.value_id, row.valid_from, row.valid_to)
        for model in (RegisterStatusPeriod, RegisterAreaPeriod)
        for row in db.scalars(select(model))
    }


def test_a_late_exit_never_deletes_what_began_already(db_session: Session) -> None:
    """Every way to enter it is refused with the day that fits; the bulk action skips (#1049)."""
    group, ctx, user, person = club_member(db_session)
    left = status_value(db_session, group.account_id, "Ausgetreten")
    db_session.commit()
    before = rows_of(db_session)
    late = date(2000, 1, 1)
    first = db_session.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.valid_from == date(1990, 1, 1))
    ).one()

    def add(day: date, end: date | None = None) -> None:
        """Adds the leaving."""
        periods.add_period(
            db_session, ctx, person, "status", ref_id=left.id, valid_from=day, valid_to=end
        )

    def switch() -> None:
        """Switches to the leaving, whose dialog has no end."""
        periods.switch_period(db_session, ctx, person, "status", ref_id=left.id, on=late)

    def change() -> None:
        """Turns an old status into the leaving."""
        changes = {"ref_id": left.id, "valid_to": None}
        periods.update_period(db_session, ctx, person, "status", first, changes)

    for attempt, field, text in (
        (lambda: add(late), "valid_to", "31.12.2004"),
        (switch, "on", "31.12.2004"),
        (change, "valid_to", "31.12.2004"),
        # The wrong year hits the very day of the entry
        (lambda: add(date(2005, 1, 1)), "valid_to", "am selben Tag"),
        # Over already, but the area runs on without a break
        (lambda: add(date(2010, 1, 1), date(2012, 12, 31)), "valid_to", "01.01.2013"),
    ):
        with pytest.raises(RegisterPersonError) as error:
            attempt()
        assert (error.value.status, error.value.field) == (409, field)
        assert text in str(error.value)
        db_session.rollback()
        assert rows_of(db_session) == before
    result = periods.bulk_assign(db_session, ctx, [person.id], "status", left.id, late)[0]
    assert not result.ok and "Bis" in (result.reason or "")
    assert rows_of(db_session) == before

    # With the end the message names it goes in and leaves the time after it alone
    add(late, date(2004, 12, 31))
    db_session.commit()
    assert rows_of(db_session) == before | {(left.id, late, date(2004, 12, 31))}
    assert membership_of(db_session, group, user) is not None


def test_an_exit_today_still_ends_what_begins_today(db_session: Session) -> None:
    """Nothing is lost there: what began today has not run for a day; a plan goes too."""
    group, ctx, user, person = club_member(db_session)
    for start in (today(), today() + timedelta(days=30)):
        give_area(db_session, person, group, start)
    left = status_value(db_session, group.account_id, "Ausgetreten")
    periods.add_period(db_session, ctx, person, "status", ref_id=left.id, valid_from=today())
    db_session.commit()
    areas = db_session.scalars(select(RegisterAreaPeriod)).all()
    assert [(row.valid_from, row.valid_to) for row in areas] == [
        (date(2005, 3, 1), today() - timedelta(days=1))
    ]
    assert membership_of(db_session, group, user) is None


def test_a_renamed_status_still_ends_everything(db_session: Session) -> None:
    """The club calls "Ausgetreten" something else: leaving, retention and figures stay (#1066)."""
    (group,) = make_club(db_session, "beispiel")
    ctx = keeper_context(db_session, group)
    person = make_person(db_session, group.account, "1")
    area = give_area(db_session, person, group, date(2010, 1, 1))
    active = status_value(db_session, group.account_id, "Aktiv")
    gone = status_value(db_session, group.account_id, "Ausgetreten")
    update_value(db_session, active, {"name": "Musikant(in)"})
    update_value(db_session, gone, {"name": "Austritt"})
    for value, start in ((active, date(2010, 1, 1)), (gone, date(2020, 1, 1))):
        periods.add_period(db_session, ctx, person, "status", ref_id=value.id, valid_from=start)
    stays = make_person(db_session, group.account, "2")
    periods.add_period(
        db_session, ctx, stays, "status", ref_id=active.id, valid_from=date(2015, 1, 1)
    )
    db_session.commit()

    assert area.valid_to == date(2019, 12, 31)
    due = erasure.due_people(db_session, group.account_id, today())
    assert [(entry.person.id, entry.status) for entry in due] == [(person.id, "Austritt")]
    figures = counts(db_session, group)
    assert (figures["mitglieder.members"], figures["mitglieder.active"]) == (1, 1)
    shown = list_people(db_session, group.account_id, PeopleFilter())
    assert [row.person.id for row in shown.rows] == [stays.id]
