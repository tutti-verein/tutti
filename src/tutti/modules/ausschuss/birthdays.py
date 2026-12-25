# SPDX-License-Identifier: AGPL-3.0-or-later
"""Birthdays the committee looks after (#596): rules, the building block and the retention.

Tutti knows no dates of birth and no supporting members, so a birthday is entered by hand for
every anniversary, without a year of birth (decision of the issue): name, day, the age that is
turned, the kind of membership, the amount of the gift, whether a serenade is wanted, who goes
and whether it is done. The rows hold data of third persons: ``purge_old_birthdays`` deletes
them ``RETENTION`` after their day (nightly housekeeping of the module). Closing the minutes
leaves them out (#1112); only minutes closed before that hold what they showed. There is no
history of birthdays, so no name outlives the retention. Writing needs ``ausschuss.schreiben``
(the callers check it).
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement, and_, extract, func, select
from sqlalchemy.orm import Session

from tutti.date_limits import check_days
from tutti.i18n import _, _l
from tutti.models import CommitteeBirthday, CommitteeMeeting, Group, MeetingStatus, Serenade
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    required_text,
    text_or_none,
)

ACTIVE = "active"
SUPPORTING = "supporting"
HONORARY = "honorary"
MEMBER_KINDS = {
    ACTIVE: _l("Aktiv"),
    SUPPORTING: _l("Fördernd"),
    HONORARY: _l("Ehrenmitglied"),
}
# The same keys as a type for the API
MemberKind = Literal["active", "supporting", "honorary"]
# Words older entries and imports used for the kinds
_LEGACY_KINDS = {
    "aktiv": ACTIVE,
    "active": ACTIVE,
    "passiv": SUPPORTING,
    "fördernd": SUPPORTING,
    "foerdernd": SUPPORTING,
    "supporting": SUPPORTING,
    "ehrenmitglied": HONORARY,
    "honorary": HONORARY,
    "honorary member": HONORARY,
}
# A birthday is deleted this long after its day
RETENTION = timedelta(days=365)
# Without a next meeting the block shows this long a stretch after the day of the meeting
FALLBACK_SPAN = timedelta(weeks=6)
# Largest gift in euros the column takes
MAX_AMOUNT = Decimal("9999999999.99")
MAX_AGE = 150


@dataclass(frozen=True)
class BirthdayValues:
    """What is entered for a birthday.

    :param name: Name of the person.
    :param day: The day of the birthday (this year's, not the day of birth).
    :param age: Age that is turned.
    :param member_kind: ``active``, ``supporting`` or ``honorary``; older words are understood.
    :param gift_amount: Amount of the gift in euros.
    :param serenade: Whether a serenade is wanted.
    :param visitors: Who goes there.
    :param done: Whether it is done.
    """

    name: str
    day: date
    age: int | None = None
    member_kind: str | None = None
    gift_amount: Decimal | None = None
    serenade: Serenade = Serenade.UNKNOWN
    visitors: str | None = None
    done: bool = False


def normalise_member_kind(value: str | None) -> str | None:
    """Turns a kind of membership as typed or stored earlier into its key.

    :param value: Key or an older word (``passiv``, ``Ehrenmitglied``); empty gives none.
    :return: ``active``, ``supporting``, ``honorary`` or ``None``.
    :raises CommitteeError: for another word.
    """
    text = (value or "").strip().casefold()
    if not text:
        return None
    kind = _LEGACY_KINDS.get(text)
    if kind is None:
        raise CommitteeError(
            _("Die Art der Mitgliedschaft ist aktiv, fördernd oder Ehrenmitglied."), "member_kind"
        )
    return kind


def _apply_birthday(birthday: CommitteeBirthday, values: BirthdayValues) -> None:
    """Checks the values of a birthday and writes them into it.

    :param birthday: The birthday to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    check_days(CommitteeError, birthday, day=values.day)
    birthday.name = required_text(values.name, "name", _("Der Name"))
    birthday.day = values.day
    if values.age is not None and not 0 <= values.age <= MAX_AGE:
        raise CommitteeError(_("Das Alter liegt zwischen 0 und {max}.").format(max=MAX_AGE), "age")
    birthday.age = values.age
    birthday.member_kind = normalise_member_kind(values.member_kind)
    if values.gift_amount is not None and not 0 <= values.gift_amount <= MAX_AMOUNT:
        raise CommitteeError(_("Der Betrag ist nicht gültig."), "gift_amount")
    birthday.gift_amount = (
        None if values.gift_amount is None else values.gift_amount.quantize(Decimal("0.01"))
    )
    birthday.serenade = values.serenade
    birthday.visitors = text_or_none(values.visitors, "visitors", _("Wer hingeht"), MAX_TEXT)
    birthday.done = values.done


def create_birthday(db: Session, group: Group, values: BirthdayValues) -> CommitteeBirthday:
    """Adds a birthday.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values.
    :return: The new birthday, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    birthday = CommitteeBirthday(id=uuid.uuid4(), group_id=group.id)
    _apply_birthday(birthday, values)
    db.add(birthday)
    db.flush()
    return birthday


def update_birthday(
    db: Session, birthday: CommitteeBirthday, values: BirthdayValues
) -> CommitteeBirthday:
    """Changes a birthday.

    :param db: Database session, the caller commits.
    :param birthday: The birthday, loaded with ``loading.birthday_in_group``.
    :param values: Entered values, all of them.
    :return: The birthday, flushed.
    :raises CommitteeError: when a value breaks a rule.
    """
    _apply_birthday(birthday, values)
    db.flush()
    return birthday


def values_from(birthday: CommitteeBirthday) -> BirthdayValues:
    """Reads the values of a birthday, e.g. to change one field of it.

    :param birthday: The birthday.
    :return: Its values.
    """
    return BirthdayValues(
        name=birthday.name,
        day=birthday.day,
        age=birthday.age,
        member_kind=birthday.member_kind,
        gift_amount=birthday.gift_amount,
        serenade=birthday.serenade,
        visitors=birthday.visitors,
        done=birthday.done,
    )


def of_person(name: str, born: date) -> ColumnElement[bool]:
    """Selects the birthdays of a person of the card index, whom nothing links to the entry.

    Name and day both have to match, so a namesake with another birthday stays out.

    :param name: First and last name, in any case.
    :param born: Day of birth.
    :return: Condition on ``CommitteeBirthday``.
    """
    days = [born.day]
    if (born.month, born.day) == (2, 29):
        # In other years the birthday is kept on the day before
        days.append(28)
    return and_(
        func.lower(CommitteeBirthday.name) == name.lower(),
        extract("month", CommitteeBirthday.day) == born.month,
        extract("day", CommitteeBirthday.day).in_(days),
    )


def delete_birthday(db: Session, birthday: CommitteeBirthday) -> None:
    """Deletes a birthday; minutes closed before #1112 keep it in their snapshot.

    :param db: Database session, the caller commits.
    :param birthday: The birthday.
    """
    db.delete(birthday)
    db.flush()


def list_birthdays(
    db: Session, group: Group, *, first: date | None = None, last: date | None = None
) -> list[CommitteeBirthday]:
    """Lists the birthdays of a group by day.

    :param db: Database session.
    :param group: Group of the committee.
    :param first: Only this day or later.
    :param last: Only this day or earlier.
    :return: The birthdays by day and name.
    """
    query = select(CommitteeBirthday).where(CommitteeBirthday.group_id == group.id)
    if first is not None:
        query = query.where(CommitteeBirthday.day >= first)
    if last is not None:
        query = query.where(CommitteeBirthday.day <= last)
    return list(
        db.scalars(
            query.order_by(CommitteeBirthday.day, CommitteeBirthday.name, CommitteeBirthday.id)
        )
    )


def birthday_window(db: Session, meeting: CommitteeMeeting) -> tuple[date, date]:
    """Gives the stretch of days the block of a meeting shows.

    From the day of the meeting up to, not including, the day of the next meeting of the group
    that is not called off; without one, ``FALLBACK_SPAN`` after the day of the meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: First day (included) and end (not included).
    """
    following = db.scalar(
        select(CommitteeMeeting.day)
        .where(
            CommitteeMeeting.group_id == meeting.group_id,
            CommitteeMeeting.id != meeting.id,
            CommitteeMeeting.status != MeetingStatus.CANCELLED,
            CommitteeMeeting.imported.is_(False),
            (CommitteeMeeting.day > meeting.day)
            | ((CommitteeMeeting.day == meeting.day) & (CommitteeMeeting.id > meeting.id)),
        )
        .order_by(CommitteeMeeting.day, CommitteeMeeting.id)
        .limit(1)
    )
    end = following if following is not None else meeting.day + FALLBACK_SPAN
    return meeting.day, max(end, meeting.day + timedelta(days=1))


def block_birthdays(db: Session, meeting: CommitteeMeeting) -> list[CommitteeBirthday]:
    """Lists what the block "Geburtstage" shows in a meeting.

    :param db: Database session.
    :param meeting: The meeting.
    :return: The birthdays from the day of the meeting until the next meeting, by day.
    """
    first, end = birthday_window(db, meeting)
    return list(
        db.scalars(
            select(CommitteeBirthday)
            .where(
                CommitteeBirthday.group_id == meeting.group_id,
                CommitteeBirthday.day >= first,
                CommitteeBirthday.day < end,
            )
            .order_by(CommitteeBirthday.day, CommitteeBirthday.name, CommitteeBirthday.id)
        )
    )


def purge_old_birthdays(db: Session, today: date) -> int:
    """Deletes the birthdays whose day lies more than ``RETENTION`` back.

    :param db: Database session; the caller commits.
    :param today: The day of today.
    :return: Number of birthdays deleted.
    """
    old = list(
        db.scalars(select(CommitteeBirthday).where(CommitteeBirthday.day < today - RETENTION))
    )
    for birthday in old:
        db.delete(birthday)
    db.flush()
    return len(old)
