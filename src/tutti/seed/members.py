# SPDX-License-Identifier: AGPL-3.0-or-later
"""Invented members of the demo groups, each with an instrument.

They fill the member list, give "Meine Mappe" and the lineup something to compare against and
receive the loans of the demo. They cannot log in: their subject starts with ``seed:``, which no
identity provider sends. The demo users that visitors log in as come from ``tutti.demo.users``.
"""

import random
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.groups.roles import set_standard_role
from tutti.models import Group, Instrument, MemberInstrument, Membership, Role, User

SUBJECT_PREFIX = "seed:"
# Key in ``Session.info`` for the instruments by name
INSTRUMENT_CACHE = "tutti.seed.instruments"


@dataclass(frozen=True)
class SeedMember:
    """An invented member.

    :param name: Display name.
    :param instrument: Name of the instrument, as in the instrument list.
    :param tuning: Its tuning, ``None`` for none.
    :param part: The part played, ``None`` for all.
    :param level: Mitglied or Notenwart.
    :param overview: Personal layout of the overview page (#672) as ``overview_prefs`` stores it,
        ``None`` for the default.
    :param home: Personal layout of the start page "Für mich" (#1365) as ``home_prefs`` stores it,
        ``None`` for the default.
    """

    name: str
    instrument: str
    tuning: str | None = None
    part: str | None = None
    level: Role = Role.MEMBER
    overview: dict | None = None
    home: dict | None = None


# A member who swapped two tiles of the music area and hid one of them (#672)
CUSTOM_OVERVIEW = {
    "tiles": {"music": ["setlists", "scores"]},
    "hidden": ["incomplete-scores"],
}
# A member who wants the shifts first and hides "Meine Mappe" on the start page (#1365)
CUSTOM_HOME = {
    "order": ["shifts", "tasks", "signatures", "expenses", "receipts", "folder"],
    "hidden": ["folder"],
}


# The first member is the Notenwart, the import of the demo runs in their name
MEMBERS = {
    "beispielstadt": [
        SeedMember("Clara Probe", "Klarinette", "B", "1", Role.EDITOR),
        SeedMember("Lena Beispiel", "Flöte", None, "1", overview=CUSTOM_OVERVIEW),
        SeedMember("Tom Muster", "Klarinette", "B", "2", home=CUSTOM_HOME),
        SeedMember("Ben Bühne", "Altsaxophon", "Es", "1"),
        SeedMember("Jana Takt", "Trompete", "B", "1"),
        SeedMember("Paul Klang", "Tenorhorn", "B", "2"),
        SeedMember("Rita Zug", "Posaune", None, "2"),
        SeedMember("Ole Ton", "Tuba"),
        SeedMember("Sara Schlag", "Schlagwerk"),
    ],
    "musterhausen": [
        SeedMember("Emil Takt", "Kornett", "B", "1", Role.EDITOR),
        SeedMember("Fritz Ton", "Kornett", "B", "2"),
        SeedMember("Greta Hall", "Flügelhorn", "B"),
        SeedMember("Hanna Horn", "Althorn", "Es", "1"),
        SeedMember("Ida Bogen", "Bariton", "B"),
        SeedMember("Kai Zug", "Posaune", None, "1"),
        SeedMember("Lutz Tief", "Tuba"),
        SeedMember("Mia Schlag", "Schlagwerk"),
    ],
    # The English concert band (#576): instruments are names of the instrument list, which the
    # interface translates itself
    "exampleton": [
        SeedMember("Claire Sample", "Klarinette", "B", "1", Role.EDITOR),
        SeedMember("Lucy Example", "Flöte", None, "1"),
        SeedMember("Tom Tester", "Klarinette", "B", "2"),
        SeedMember("Ben Stage", "Altsaxophon", "Es", "1"),
        SeedMember("Jane Tempo", "Trompete", "B", "1"),
        SeedMember("Paul Sound", "Tenorhorn", "B", "2"),
        SeedMember("Rita Slide", "Posaune", None, "2"),
        SeedMember("Owen Low", "Tuba"),
        SeedMember("Sarah Beat", "Schlagwerk"),
    ],
}


def instrument_named(db: Session, name: str) -> Instrument:
    """Finds an instrument of the standard list by its name.

    :param db: Database session.
    :param name: Name as in the instrument list, e.g. ``Klarinette``.
    :return: The instrument.
    :raises LookupError: when the migrations put in no instrument of that name.
    """
    # Loaded once per session: a query per part would flush the pending files every time
    known = db.info.get(INSTRUMENT_CACHE)
    if known is None:
        known = {instrument.name: instrument for instrument in db.scalars(select(Instrument))}
        db.info[INSTRUMENT_CACHE] = known
    instrument = known.get(name)
    if instrument is None:
        raise LookupError(f"Instrument {name!r} fehlt in der Instrumentenliste")
    return instrument


def seed_members(db: Session, group: Group, rng: random.Random) -> list[tuple[Membership, User]]:
    """Adds the invented members of a group with their instruments.

    Each was last seen on another of the past weeks, so the figures "aktiv in 7 und 30 Tagen"
    differ.

    :param db: Database session, the caller commits.
    :param group: The new demo group.
    :param rng: Random numbers of this group.
    :return: Memberships with their users, in the order of ``MEMBERS``.
    """
    members = []
    for index, person in enumerate(MEMBERS.get(group.slug, [])):
        subject = f"{SUBJECT_PREFIX}{group.slug}:{index}"
        user = db.scalar(select(User).where(User.oidc_subject == subject))
        if user is None:
            # The first member shows the recording links in "Meine Mappe" (#530), the others not
            user = User(oidc_subject=subject, display_name=person.name, show_recordings=index == 0)
            db.add(user)
            db.flush()
        membership = Membership(
            user_id=user.id,
            group_id=group.id,
            last_seen_on=today() - timedelta(days=rng.randint(0, 40)),
        )
        membership.overview_prefs = person.overview
        membership.home_prefs = person.home
        set_standard_role(db, membership, person.level)
        db.add(membership)
        db.flush()
        db.add(
            MemberInstrument(
                membership_id=membership.id,
                instrument_id=instrument_named(db, person.instrument).id,
                tuning=person.tuning,
                part=person.part,
            )
        )
        members.append((membership, user))
    db.flush()
    return members
