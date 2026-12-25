# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared building blocks of the tests of the access link and the membership sync (#713).

A club ("Beispielstadt") with two groups, the module "Mitgliederverwaltung" on in both, people of
the card index with and without a login, and the context of a keeper of the card index. All names
are invented.
"""

import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tutti.access import GroupContext
from tutti.loans.service import record_loan
from tutti.models import (
    Account,
    Group,
    Loan,
    Membership,
    RegisterAreaPeriod,
    RegisterPerson,
    RegisterValue,
    Role,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.access import WRITE

CLUB_MODULE = {"mitglieder"}


def make_club(db: Session, *slugs: str, module: bool = True) -> list[Group]:
    """Creates groups of one club, with the module on when asked.

    :param db: Database session of the test.
    :param slugs: Slugs of the groups; the first one creates the account.
    :param module: Switch the module "Mitgliederverwaltung" on in each of them.
    :return: The groups, in the order given.
    """
    groups: list[Group] = []
    for slug in slugs:
        groups.append(make_group(db, slug, account=groups[0].account if groups else None))
    if module:
        for group in groups:
            switch_modules(db, group, CLUB_MODULE)
    db.commit()
    return groups


def keeper_context(db: Session, group: Group) -> GroupContext:
    """Builds the context of a keeper of the card index (``mitglieder.bearbeiten``).

    :param db: Database session of the test.
    :param group: The group of the request.
    :return: Context with that one permission.
    """
    user = make_user(db, "Mitgliederwart")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    return GroupContext(group, user, membership, frozenset({WRITE}))


def area_of(db: Session, group: Group) -> RegisterValue:
    """Loads the area value that stands for a group.

    :param db: Database session of the test.
    :param group: The group.
    :return: Its area.
    """
    return db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id,
            RegisterValue.kind == ValueKind.AREA,
            RegisterValue.group_id == group.id,
        )
    ).one()


def make_person(
    db: Session,
    account: Account,
    number: str,
    last_name: str = "Muster",
    user: User | None = None,
) -> RegisterPerson:
    """Creates a person of the card index.

    :param db: Database session of the test.
    :param account: The club.
    :param number: Member number.
    :param last_name: Last name.
    :param user: Their login, none for a record without one.
    :return: The person.
    """
    person = RegisterPerson(
        account_id=account.id,
        member_number=number,
        first_name="Erika",
        last_name=last_name,
        user_id=user.id if user else None,
    )
    db.add(person)
    db.flush()
    return person


def lend_to(db: Session, group: Group, person: RegisterPerson) -> Loan:
    """Lends a score set to a person of the card index.

    :param db: Database session of the test.
    :param group: The lending group.
    :param person: The person.
    :return: The open loan.
    """
    loan = record_loan(
        db,
        group_id=group.id,
        kind="noten.score_set",
        object_id=make_score_set(db, group).id,
        recipient=f"{person.first_name} {person.last_name}",
        membership_id=None,
        register_person_id=person.id,
        issued_on=date(2025, 1, 5),
    )
    db.commit()
    return loan


def give_area(
    db: Session,
    person: RegisterPerson,
    group: Group,
    valid_from: date,
    valid_to: date | None = None,
) -> RegisterAreaPeriod:
    """Gives a person the area of a group for a time, without any sync.

    :param db: Database session of the test.
    :param person: The person.
    :param group: The group whose area it is.
    :param valid_from: Start day.
    :param valid_to: End day, ``None`` while it runs.
    :return: The period.
    """
    period = RegisterAreaPeriod(
        id=uuid.uuid4(),
        person_id=person.id,
        value_id=area_of(db, group).id,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    db.add(period)
    db.flush()
    return period


def membership_of(db: Session, group: Group, user: User) -> Membership | None:
    """Loads the membership of a user in a group.

    :param db: Database session of the test.
    :param group: The group.
    :param user: The user.
    :return: The membership, ``None`` for a non-member.
    """
    db.expire_all()
    return db.scalar(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == user.id)
    )
