# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup shared by the tests of the printed parts musicians still need (#1467).

One group with a Notenwart (Nora), a trumpeter (Theo, second trumpet in the profile) and two score
sets: the march has a second trumpet as PDF, the polka has only a horn. All people are invented.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.test_my_folder import add_part
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.models import (
    Group,
    MemberInstrument,
    Membership,
    PartRequest,
    PartRequestReason,
    Role,
    ScoreSet,
)
from tutti.modules.noten.part_requests import service
from tutti.modules.noten.part_requests.service import Wanted


@dataclass
class Band:
    """The group of the tests with its people and score sets.

    :param group: The group.
    :param nora: The Notenwart, without any other standard role.
    :param theo: The trumpeter.
    :param march: Score set with trumpet 1 and 2 and a horn.
    :param polka: Score set with a horn only.
    """

    group: Group
    nora: Membership
    theo: Membership
    march: ScoreSet
    polka: ScoreSet


def make_band(db: Session, settings: Settings) -> Band:
    """Creates the group of the tests.

    :param db: Database session, committed.
    :param settings: Settings holding the data directory.
    :return: The group with its people and score sets.
    """
    group = make_group(db, "beispiel")
    nora = add_member(db, group, make_user(db, "Nora Notenwart"), Role.EDITOR, extra_roles=())
    theo = add_member(db, group, make_user(db, "Theo Trompeter"))
    trumpet = instrument_named(db, "Trompete")
    db.add(MemberInstrument(membership_id=theo.id, instrument_id=trumpet.id, tuning="B", part="2"))
    march = make_score_set(db, group, "Marsch", archive_number="A-1")
    polka = make_score_set(db, group, "Polka", archive_number="A-2")
    add_part(db, settings, march, "Trompete in B", 1, 1)
    add_part(db, settings, march, "Trompete in B", 2, 2)
    add_part(db, settings, march, "Horn in F", None, 4)
    add_part(db, settings, polka, "Horn in F", None, 3)
    db.commit()
    db.expire_all()
    return Band(group, nora, theo, march, polka)


def ask(
    db: Session,
    band: Band,
    *wanted: ScoreSet | str | Wanted,
    of: Membership | str | None = None,
    reason: PartRequestReason = PartRequestReason.LOST,
    note: str | None = None,
) -> list[PartRequest]:
    """Notes parts as the dialog does and commits.

    :param db: Database session.
    :param band: The group of the tests.
    :param wanted: Score sets, titles or complete wishes.
    :param of: Who needs them, Theo when left out; a text is the name as typed.
    :param reason: Why.
    :param note: Remark.
    :return: The new requests.
    """
    of = band.theo if of is None else of
    person = (
        service.person_of(db, band.group, of) if isinstance(of, str) else service.member_person(of)
    )
    items = [
        each
        if isinstance(each, Wanted)
        else Wanted(None, each)
        if isinstance(each, str)
        else Wanted(each, "")
        for each in wanted
    ]
    made = service.create(db, band.group, band.nora.user, person, items, reason, note)
    db.commit()
    return made


def stored(db: Session) -> list[tuple[str, str, str]]:
    """Reads what is stored now.

    :param db: Database session.
    :return: Person, title and status of every request in order.
    """
    db.expire_all()
    return sorted(
        (each.name, each.piece_title, each.status.value) for each in db.scalars(select(PartRequest))
    )
