# SPDX-License-Identifier: AGPL-3.0-or-later
"""Instruments of the card index in other places of the app (#721, part 3).

Two small services. ``suggested_instruments`` offers a member the instruments the card index
knows for them and the profile of the group does not, one click adds them as a
``MemberInstrument``. ``lineup`` counts the people of the club by instrument on a day, including
people without a login (children in the youth band), which the member list of the group cannot
show. Both only look at the card index of the club of the group, and only while the module is
switched on for the group.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    RegisterInstrument,
    RegisterPerson,
    User,
)
from tutti.modules.mitglieder.register import external_people, running_on

# Key of the module in ``Group.enabled_modules``
MODULE = "mitglieder"


@dataclass(frozen=True)
class LineupRow:
    """The people playing one instrument on a day.

    :ivar instrument: The instrument.
    :ivar total: People with a running entry for it.
    :ivar main: Of those, people for whom it has the lowest rank (a tie counts for each).
    :ivar without_login: Of those, people without a linked login.
    """

    instrument: Instrument
    total: int
    main: int
    without_login: int


def module_on(group: Group) -> bool:
    """Tells whether the card index is switched on for a group.

    :param group: The group.
    :return: ``True`` when the module key is in the enabled modules.
    """
    return MODULE in (group.enabled_modules or [])


def suggested_instruments(db: Session, group: Group, user: User) -> list[Instrument]:
    """Lists the instruments of the own record that the profile of the group lacks.

    :param db: Database session.
    :param group: The group the profile belongs to.
    :param user: The member; the record is the one of the club linked to this login.
    :return: Instruments from the running entries of the card index, main instrument first;
        empty when the module is off, no record is linked or everything is on the profile already.
    """
    if not module_on(group):
        return []
    person = db.scalar(
        select(RegisterPerson).where(
            RegisterPerson.account_id == group.account_id, RegisterPerson.user_id == user.id
        )
    )
    if person is None:
        return []
    have = (
        select(MemberInstrument.instrument_id)
        .join(Membership, Membership.id == MemberInstrument.membership_id)
        .where(Membership.group_id == group.id, Membership.user_id == user.id)
    )
    return list(
        db.scalars(
            select(Instrument)
            .join(RegisterInstrument, RegisterInstrument.instrument_id == Instrument.id)
            .where(
                RegisterInstrument.person_id == person.id,
                running_on(RegisterInstrument, today()),
                Instrument.id.not_in(have),
            )
            .group_by(Instrument.id)
            .order_by(func.min(RegisterInstrument.rank), Instrument.sort_order)
        )
    )


def lineup(db: Session, account_id: uuid.UUID, on: date | None = None) -> list[LineupRow]:
    """Counts the people of a club by instrument on a day.

    External people (only the status "Extern") are left out, like in the member count.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today when left out.
    :return: One row per instrument that somebody plays, in the order of the instruments.
    """
    day = on or today()
    best = (
        select(
            RegisterInstrument.person_id.label("person_id"),
            func.min(RegisterInstrument.rank).label("best"),
        )
        .where(running_on(RegisterInstrument, day))
        .group_by(RegisterInstrument.person_id)
        .subquery()
    )
    rows = db.execute(
        select(
            Instrument,
            func.count(func.distinct(RegisterPerson.id)),
            func.count(func.distinct(RegisterPerson.id)).filter(
                RegisterInstrument.rank == best.c.best
            ),
            func.count(func.distinct(RegisterPerson.id)).filter(RegisterPerson.user_id.is_(None)),
        )
        .join(RegisterInstrument, RegisterInstrument.instrument_id == Instrument.id)
        .join(RegisterPerson, RegisterPerson.id == RegisterInstrument.person_id)
        .join(best, best.c.person_id == RegisterPerson.id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterPerson.id.not_in(external_people(day)),
            running_on(RegisterInstrument, day),
        )
        .group_by(Instrument.id)
        .order_by(Instrument.sort_order, Instrument.name)
    )
    return [LineupRow(*row) for row in rows]
