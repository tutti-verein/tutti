# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the instruments of the member records in other places (#721, part 3).

The profile of a member suggests the instruments the records list for them and the profile lacks,
and the page "Besetzung" counts people by instrument, people without a login included. All people
are invented, no test calls ``today()`` at import time.
"""

import uuid
from datetime import timedelta
from itertools import count

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    RegisterInstrument,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    StatusMeaning,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.lineup import lineup, suggested_instruments
from tutti.modules.mitglieder.register import ensure_non_member_statuses

# Makes names unique. Random text would now and then hold just what a test looks for on a page.
NUMBERS = count(1)


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the member records switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    switch_modules(db_session, created, {"mitglieder"})
    db_session.commit()
    return created


def instrument(db: Session, name: str) -> Instrument:
    """Stores an instrument with a unique name.

    :param db: Database session.
    :param name: Readable part of the name.
    :return: The instrument.
    """
    found = Instrument(name=f"{name} {next(NUMBERS)}", sort_order=900)
    db.add(found)
    db.flush()
    return found


def person(
    db: Session, group: Group, last: str, user_id: uuid.UUID | None = None
) -> RegisterPerson:
    """Stores a person of the club, linked to a login when ``user_id`` is given.

    :param db: Database session.
    :param group: A group of the club.
    :param last: Last name.
    :param user_id: Linked login or ``None``.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id,
        member_number=f"{last}-{next(NUMBERS)}",
        first_name="Erika",
        last_name=last,
        user_id=user_id,
    )
    db.add(found)
    db.flush()
    return found


def plays(
    db: Session, who: RegisterPerson, what: Instrument, rank: int = 1, ended: bool = False
) -> None:
    """Gives a person an instrument entry, optionally one that ended yesterday.

    :param db: Database session.
    :param who: The person.
    :param what: The instrument.
    :param rank: Rank, 1 is the main instrument.
    :param ended: ``True`` for an entry that is over.
    """
    db.add(
        RegisterInstrument(
            person_id=who.id,
            instrument_id=what.id,
            rank=rank,
            valid_to=today() - timedelta(days=1) if ended else None,
        )
    )
    db.flush()


def test_suggestions_skip_what_the_profile_has_and_what_ended(
    db_session: Session, group: Group
) -> None:
    """Only running entries the profile lacks are offered, main instrument first."""
    user = make_user(db_session, "Erika Muster")
    member = add_member(db_session, group, user, Role.MEMBER)
    horn, tuba, flute, drum = (
        instrument(db_session, n) for n in ("Horn", "Tuba", "Flöte", "Trommel")
    )
    me = person(db_session, group, "Muster", user.id)
    plays(db_session, me, tuba, rank=2)
    plays(db_session, me, horn, rank=1)
    plays(db_session, me, flute, rank=3)
    plays(db_session, me, drum, rank=4, ended=True)
    db_session.add(MemberInstrument(membership_id=member.id, instrument_id=flute.id))
    db_session.commit()

    offered = suggested_instruments(db_session, group, user)

    assert [entry.id for entry in offered] == [horn.id, tuba.id]


def test_no_suggestions_without_module_or_link(db_session: Session, group: Group) -> None:
    """With the module off, or for a login without a record, nothing is offered."""
    user = make_user(db_session, "Erika Muster")
    other = make_user(db_session, "Otto Fremd")
    add_member(db_session, group, user, Role.MEMBER)
    me = person(db_session, group, "Muster", user.id)
    plays(db_session, me, instrument(db_session, "Horn"))
    db_session.commit()

    assert suggested_instruments(db_session, group, other) == []
    assert suggested_instruments(db_session, group, user)
    switch_modules(db_session, group, set())
    db_session.commit()
    assert suggested_instruments(db_session, group, user) == []


def test_lineup_counts_people_without_login_and_skips_externals(
    db_session: Session, group: Group
) -> None:
    """People with and without a login count, ended entries and external people do not."""
    horn = instrument(db_session, "Horn")
    tuba = instrument(db_session, "Tuba")
    user = make_user(db_session, "Erika Muster")
    with_login = person(db_session, group, "Muster", user.id)
    child = person(db_session, group, "Klein")
    gone = person(db_session, group, "Alt")
    plays(db_session, with_login, horn, rank=1)
    plays(db_session, with_login, tuba, rank=2)
    plays(db_session, child, horn, rank=1)
    plays(db_session, gone, horn, ended=True)
    other_club = make_group(
        db_session,
        "anderer",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    foreign = person(db_session, other_club, "Fremd")
    plays(db_session, foreign, horn)
    extern = person(db_session, group, "Gast")
    plays(db_session, extern, horn)
    ensure_non_member_statuses(db_session, group.account)
    status = db_session.scalar(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.name == "Extern",
        )
    )
    if status is None:
        status = RegisterValue(
            account_id=group.account_id,
            kind=ValueKind.STATUS,
            name="Extern",
            meaning=StatusMeaning.EXTERNAL,
        )
        db_session.add(status)
        db_session.flush()
    db_session.add(
        RegisterStatusPeriod(
            person_id=extern.id, value_id=status.id, valid_from=today() - timedelta(days=5)
        )
    )
    db_session.commit()

    rows = {row.instrument.id: row for row in lineup(db_session, group.account_id)}

    assert (rows[horn.id].total, rows[horn.id].main, rows[horn.id].without_login) == (2, 2, 1)
    assert (rows[tuba.id].total, rows[tuba.id].main, rows[tuba.id].without_login) == (1, 0, 0)


def test_pages_offer_the_suggestion_and_show_the_lineup(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """The profile shows the suggestion, taking it over works, and the lineup page lists counts."""
    user = make_user(db_session, "Erika Muster")
    add_member(db_session, group, user, Role.MEMBER, extra_roles=("board",))
    horn = instrument(db_session, "Waldhorn")
    plays(db_session, person(db_session, group, "Muster", user.id), horn)
    db_session.commit()
    log_in(client, user, settings)

    profile = client.get("/g/beispiel/profile")
    taken = client.post("/g/beispiel/profile/instruments", data={"instrument_id": str(horn.id)})
    again = client.get("/g/beispiel/profile")
    page = client.get("/g/beispiel/register/lineup")
    list_page = client.get("/g/beispiel/register/people")

    assert "Aus der Mitgliederverwaltung" in profile.text
    assert taken.status_code in (200, 303)
    assert "Aus der Mitgliederverwaltung" not in again.text
    assert page.status_code == 200 and horn.name in page.text
    assert "/register/lineup" in list_page.text
    for asked, shown in (
        ("2026-06-01", "2026-06-01"),
        ("20260601", "2026-06-01"),
        ("nonsense", today().isoformat()),
        (" 20260601", today().isoformat()),
        ("", today().isoformat()),
    ):
        answer = client.get(f"/g/beispiel/register/lineup?on={asked}")
        assert answer.status_code == 200 and f'value="{shown}"' in answer.text, asked


def test_lineup_page_needs_the_read_permission(
    db_session: Session, group: Group, client: TestClient, settings: Settings
) -> None:
    """A plain member does not get the page."""
    user = make_user(db_session, "Erika Muster")
    add_member(db_session, group, user, Role.MEMBER)
    db_session.commit()
    log_in(client, user, settings)

    assert client.get("/g/beispiel/register/lineup").status_code in (403, 404)
