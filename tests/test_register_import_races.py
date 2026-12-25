# SPDX-License-Identifier: AGPL-3.0-or-later
"""The import of members and other requests of the club at the same moment (#722, #1213).

An import changes many people in one transaction, and with them memberships of the groups. It takes
its locks in the order of ``change_seq.py`` before it reads the card index. The tests let it run
into somebody who then goes on to what the import needs, and the other way round. All people are
invented.
"""

import io
import uuid
import zipfile
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from tests.race_helpers import race
from tests.test_races import factory  # noqa: F401 - fixture with sessions that really commit
from tests.test_register_races import (  # noqa: F401 - fixtures with the club and its fees
    Club,
    change_fee,
    club,
    new_club,
    paying,
)
from tutti.access import GroupContext
from tutti.auth.oidc import sign_in
from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.account_lock import lock_for_move
from tutti.models import (
    Group,
    Membership,
    RegisterPerson,
    RegisterPersonFee,
    RegisterValue,
    User,
)
from tutti.modules.mitglieder import fees, people
from tutti.modules.mitglieder.register_import.photos import import_photos
from tutti.modules.mitglieder.register_import.service import (
    Options,
    Outcome,
    analyze,
    apply_import,
    lock_import,
    read_files,
)
from tutti.modules.mitglieder.sync_worker import run_round
from tutti.modules.mitglieder.values import update_value

# ruff: noqa: F811 - the fixtures are parameters of the tests

# One worker for all of them, they share the migrated template with ``test_races.py``
pytestmark = pytest.mark.xdist_group("races")

# Bert joins the area of the header, Dora is new and has no number
LIST = "Nummer,Vorname,Name,{area}\n2,Erika,Bert,01.01.2020\n,Dora,Neu,01.01.2020\n"


def write(db: Session, ctx: GroupContext, area: str) -> Outcome:
    """Compares a list with the card index and writes it, as the page does under the lock.

    :param db: Session of the request.
    :param ctx: Context of the keeper.
    :param area: Name of the area Bert and Dora get.
    :return: What was written.
    """
    sheets = read_files([("Liste.csv", LIST.format(area=area).encode())])
    roles = [["number", "first_name", "last_name", "area_since"]]
    report = analyze(db, ctx, sheets, Options(roles=roles))
    return apply_import(db, ctx, report)


def bring_in(db: Session, club: Club, area: str) -> tuple[int, int, list[tuple[str, str]]]:
    """Runs a whole import in one request.

    :param db: Session of the request.
    :param club: The club.
    :param area: Name of the area Bert and Dora get.
    :return: How many people are new and how many changed, and what was refused.
    """
    ctx = club.context(db)
    lock_import(db, club.account)
    outcome = write(db, ctx, area)
    return outcome.created, outcome.updated, outcome.problems


@pytest.fixture(autouse=True)
def seen_today(factory: sessionmaker, club: Club) -> None:
    """Notes the visit of the keeper, whose first context of a day commits and ends the locks.

    :param factory: Sessions that really commit.
    :param club: The club.
    """
    with factory() as db:
        club.context(db)


@pytest.fixture
def upper_area(factory: sessionmaker, club: Club) -> str:
    """Names the area of the upper group, which Bert does not belong to yet.

    :param factory: Sessions that really commit.
    :param club: The club.
    :return: The name.
    """
    with factory() as db:
        return club.area(db, club.upper).name


def numbers(factory: sessionmaker) -> dict[str, str]:
    """Lists the people of the club.

    :param factory: Sessions that really commit.
    :return: Member number by last name.
    """
    with factory() as db:
        found = db.scalars(select(RegisterPerson)).all()
        return {person.last_name: person.member_number for person in found}


@pytest.mark.parametrize("held", ["lower", "upper"])
def test_an_import_waits_for_a_group_before_it_holds_anything_else(
    factory: sessionmaker, club: Club, upper_area: str, held: str
) -> None:
    """Somebody changes the roles of a group, then needs the other one and the account."""
    first = club.lower if held == "lower" else club.upper

    _first, second = race(
        factory,
        lambda db: lock_groups(db, [first]),
        lambda db: bring_in(db, club, upper_area),
        then=club.go_on,
    )

    assert second == (1, 1, [])
    with factory() as db:
        assert club.members(db, club.upper) == {"Anna", "Bert"}


@pytest.mark.parametrize("what", ["round", "login"])
def test_an_import_and_the_sync_do_not_wait_for_each_other(
    factory: sessionmaker, club: Club, settings: Settings, upper_area: str, what: str
) -> None:
    """Anna signs in, or the worker does its round, while the import is about to write."""
    with factory() as db:
        user = db.get_one(User, db.get_one(RegisterPerson, club.anna).user_id)
        db.delete(
            db.scalars(select(Membership).filter_by(user_id=user.id, group_id=club.upper)).one()
        )
        club.period(db, club.lower).valid_to = today() - timedelta(days=1)
        claims = {"sub": user.oidc_subject, "name": user.display_name}
        db.commit()

    def sync(db: Session) -> None:
        """Runs the round of the worker, or signs Anna in.

        :param db: Session of the request.
        """
        if what == "round":
            run_round(factory, settings)
        else:
            sign_in(db, claims, settings)

    race(
        factory,
        lambda db: lock_import(db, club.account),
        sync,
        then=lambda db: write(db, club.context(db), upper_area),
    )

    with factory() as db:
        assert club.members(db, club.lower) == {"Bert"}
        assert club.members(db, club.upper) == {"Anna", "Bert"}


def test_a_login_with_nothing_to_do_does_not_wait_for_an_import(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """An import of a large club takes its time, meanwhile the members sign in as usual."""
    with factory() as page, factory() as db:
        user = db.get_one(User, db.get_one(RegisterPerson, club.anna).user_id)
        lock_import(page, club.account)
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
        sign_in(db, {"sub": user.oidc_subject, "name": user.display_name}, settings)
        db.commit()


@pytest.mark.parametrize("order", ["person", "import"])
def test_a_person_added_during_an_import_gets_another_number(
    factory: sessionmaker, club: Club, upper_area: str, order: str
) -> None:
    """Nobody chose the two numbers, so whoever comes second takes the next one (#1071)."""

    def create(db: Session) -> str:
        """Adds a person without naming a number.

        :param db: Session of the request.
        :return: The number.
        """
        return people.create_person(db, club.context(db), {"last_name": "Emil"}).member_number

    if order == "person":
        _first, second = race(factory, create, lambda db: bring_in(db, club, upper_area))
        assert second == (1, 1, [])
        expected = {"Emil": "4", "Neu": "5"}
    else:
        _first, second = race(
            factory,
            lambda db: lock_import(db, club.account),
            create,
            then=lambda db: write(db, club.context(db), upper_area),
        )
        assert second == "5"
        expected = {"Neu": "4", "Emil": "5"}

    assert numbers(factory) == {"Anna": "1", "Bert": "2", "Carl": "3"} | expected


def test_an_import_waits_for_a_move_and_sees_where_the_group_is(
    factory: sessionmaker, club: Club, upper_area: str
) -> None:
    """The move comes in first and needs the groups next, so the import must not hold one yet."""
    move = new_club(factory, club)

    _first, second = race(
        factory,
        lambda db: lock_for_move(db, club.account),
        lambda db: bring_in(db, club, upper_area),
        then=move,
    )

    assert second == (1, 1, [])
    with factory() as db:
        assert db.get_one(Group, club.lower).account_id != club.account
        assert (club.members(db, club.lower), club.members(db, club.upper)) == (
            set(),
            {"Anna", "Bert"},
        )


def test_what_came_in_during_the_wait_counts(factory: sessionmaker, club: Club) -> None:
    """An area gets its group and Dora is added a moment before the import, which sees both."""

    def prepare(db: Session) -> None:
        """Lets the area stand for the upper group and adds Dora.

        :param db: Session of the request.
        """
        ctx = club.context(db)
        update_value(db, db.get_one(RegisterValue, club.other_area), {"group_id": club.upper}, ctx)
        people.create_person(db, ctx, {"first_name": "Dora", "last_name": "Neu"})

    _first, second = race(factory, prepare, lambda db: bring_in(db, club, "Ohne Gruppe"))

    # Dora is no new person, she gets the area like Bert
    assert second == (0, 2, [])
    assert numbers(factory) == {"Anna": "1", "Bert": "2", "Carl": "3", "Neu": "4"}
    with factory() as db:
        assert club.members(db, club.upper) == {"Anna", "Bert"}


def test_photos_wait_for_a_person_before_they_change_another_one(
    factory: sessionmaker, club: Club, settings: Settings
) -> None:
    """Bert gets a new name while a file brings the photos of Anna and Bert."""
    picture, archive = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (40, 40), "steelblue").save(picture, "JPEG")
    with zipfile.ZipFile(archive, "w") as packed:
        for number in ("1", "2"):
            packed.writestr(f"{number}.jpg", picture.getvalue())

    def rename(db: Session) -> None:
        """Changes the name of Bert.

        :param db: Session of the request.
        """
        person = club.person(db, club.bert)
        people.update_person(db, club.context(db), person, {"last_name": "Berta"})

    def store(db: Session) -> tuple[int, list[tuple[str, str]]]:
        """Stores the photos.

        :param db: Session of the request.
        :return: How many, and what was left out.
        """
        ctx = club.context(db)
        outcome = import_photos(db, settings, ctx, archive.getvalue(), replace=False)
        return outcome.stored, outcome.problems

    _first, second = race(factory, rename, store, during="UPDATE register_people")

    assert second == (2, [])
    assert numbers(factory)["Berta"] == "2"


def test_an_import_with_a_leaving_waits_for_a_fee_before_it_starts(
    factory: sessionmaker, club: Club, paying: tuple[uuid.UUID, uuid.UUID]
) -> None:
    """Who holds a fee goes on to the card index while a list says that Anna left (#1224)."""

    def leave(db: Session) -> tuple[int, list[tuple[str, str]]]:
        """Imports the list.

        :param db: Session of the request.
        :return: How many people changed, and what was refused.
        """
        ctx = club.context(db)
        lock_import(db, club.account)
        text = f"Nummer,Vorname,Name,Ausgetreten seit\n1,Erika,Anna,{today():%d.%m.%Y}\n"
        report = analyze(
            db, ctx, read_files([("Liste.csv", text.encode())]), Options(overwrite=True)
        )
        outcome = apply_import(db, ctx, report)
        return outcome.updated, outcome.problems

    _first, second = race(
        factory,
        lambda db: fees.lock_fees_of_people(db, club.account, [club.anna]),
        leave,
        then=lambda db: change_fee(db, club, paying[0]),
    )

    assert second == (1, [])
    with factory() as db:
        assert not db.scalars(select(RegisterPersonFee)).all()
