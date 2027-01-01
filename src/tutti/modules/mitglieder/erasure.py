# SPDX-License-Identifier: AGPL-3.0-or-later
"""Retention and erasure of the personal data of people who left or died (#724).

A club keeps the data of a leaver for a retention period (default 24 months after leaving; for the
dead a club may set none and keep them for its chronicle). When the period is over the person
shows up as due and a keeper erases the personal data with one click: contacts, bank data, birth
data, address, notes, photo, custom fields, relations, consents, qualifications and teacher data
go, also from the history of the person. Name, member number, honours, the periods and the
instruments stay as the chronicle when the club says so (``keep_chronicle``); otherwise the whole
record is deleted. Fees booked in the accounts stay there for their own period, and so do the
charges and direct debits of closed fee runs (#720): they are records of the money of the club and
hold name, member number and mandate of their own. Only the reason of a waived fee goes (#1225).
The other modules clear their copies as well, and somebody who still has something on loan is not
erased (``elsewhere.py``, #1152). Whoever left on a day nobody knows is never due and listed apart
(``due_and_undated``, #1256).

The file only works on the card index of one club; callers check the rights (``mitglieder.
einrichten``). Nothing here commits, the caller owns the transaction. Time comes from
``clock.today()``.
"""

import calendar
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.role_admin import Actor
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    RegisterChangeNotice,
    RegisterImportMatch,
    RegisterPerson,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.elsewhere import hold_references
from tutti.modules.mitglieder.history import (
    KEPT_IN_CHRONICLE,
    PERSON_KIND,
    clear_values,
    elsewhere_data,
)
from tutti.modules.mitglieder.people import (
    RegisterPersonError,
    check_removable,
    clear_elsewhere,
    clear_waive_reasons,
    drop_person,
)
from tutti.modules.mitglieder.photos import drop_photo_file
from tutti.modules.mitglieder.qualifications import drop_person_files as drop_proof_files
from tutti.modules.mitglieder.register import LEFT, meaning_not_in, running_on
from tutti.modules.mitglieder.reopened import (
    ERASED_DATE_FIELDS,
    ERASED_TEXT_FIELDS,
    PERSONAL_ROWS,
)
from tutti.modules.mitglieder.user_link import detach_user

DEFAULT_LEFT_MONTHS = 24
# Months a retention period may last, the import of an account checks the same
LEFT_MONTHS = range(1, 241)
DECEASED_MONTHS = range(1, 601)


@dataclass(frozen=True)
class Retention:
    """The retention settings of a club.

    :param left_months: Months after leaving until the data may be erased.
    :param deceased_months: Months after death, ``None`` for never (the chronicle keeps them).
    :param keep_chronicle: Whether name, number, honours and periods stay after an erasure.
    """

    left_months: int = DEFAULT_LEFT_MONTHS
    deceased_months: int | None = None
    keep_chronicle: bool = True


@dataclass(frozen=True)
class DueEntry:
    """A person whose retention period is over.

    :param person: The person.
    :param status: Name of the leaving status.
    :param left_on: First day of that status.
    :param due_on: Day the retention period ended.
    """

    person: RegisterPerson
    status: str
    left_on: date
    due_on: date


@dataclass(frozen=True)
class Leaver:
    """A person who is gone, with the retention period that applies.

    :param person: The person.
    :param status: Name of the leaving status.
    :param left_on: First day of that status, ``None`` when nobody knows it.
    :param months: Months the club keeps the data from that day on.
    """

    person: RegisterPerson
    status: str
    left_on: date | None
    months: int


def retention(db: Session, account_id: uuid.UUID) -> Retention:
    """Reads the retention settings of a club.

    :param db: Database session.
    :param account_id: The club.
    :return: The settings, the defaults for a club that never set them.
    """
    row = db.get(RegisterSettings, account_id)
    if row is None:
        return Retention()
    return Retention(row.retention_left_months, row.retention_deceased_months, row.keep_chronicle)


def set_retention(
    db: Session,
    account_id: uuid.UUID,
    left_months: int,
    deceased_months: int | None,
    keep_chronicle: bool,
) -> Retention:
    """Stores the retention settings of a club.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param left_months: Months after leaving, 1 to 240.
    :param deceased_months: Months after death, 1 to 600, ``None`` for never.
    :param keep_chronicle: Whether the chronicle stays after an erasure.
    :return: The stored settings.
    :raises RegisterPersonError: 422 for a number outside its range.
    """
    if left_months not in LEFT_MONTHS:
        raise RegisterPersonError(
            _("Die Frist nach dem Austritt liegt zwischen 1 und 240 Monaten."),
            422,
            field="left_months",
        )
    if deceased_months is not None and deceased_months not in DECEASED_MONTHS:
        raise RegisterPersonError(
            _("Die Frist nach dem Tod liegt zwischen 1 und 600 Monaten."),
            422,
            field="deceased_months",
        )
    row = db.get(RegisterSettings, account_id)
    if row is None:
        row = RegisterSettings(account_id=account_id)
        db.add(row)
    row.retention_left_months = left_months
    row.retention_deceased_months = deceased_months
    row.keep_chronicle = keep_chronicle
    db.flush()
    return retention(db, account_id)


def add_months(day: date, months: int) -> date:
    """Moves a day by whole months, the day of the month cut to the end of a short month.

    :param day: The day.
    :param months: Months to add.
    :return: The later day.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _leavers(db: Session, account_id: uuid.UUID, day: date) -> list[Leaver]:
    """Finds the people who are gone and whose data the club erases after a period.

    Only a person whose running statuses are all leaving ones counts (somebody who came back does
    not), and one that was erased already is left out until new data come in (``reopened.py``).
    Whoever left and then died is held for the period after death only, the chronicle of the dead
    must not end with the shorter one of the leavers (#1067); without such a period the dead are
    left out.

    :param db: Database session.
    :param account_id: The club.
    :param day: The day the statuses run on.
    :return: The people, unsorted.
    """
    settings = retention(db, account_id)
    leaving = (
        select(
            RegisterStatusPeriod.person_id,
            func.min(RegisterStatusPeriod.valid_from).label("left_on"),
            RegisterValue.meaning.label("meaning"),
            func.min(RegisterValue.name).label("name"),
        )
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterValue.account_id == account_id,
            RegisterValue.kind == ValueKind.STATUS,
            RegisterValue.meaning.in_(LEFT),
            running_on(RegisterStatusPeriod, day),
        )
        .group_by(RegisterStatusPeriod.person_id, RegisterValue.meaning)
        .subquery()
    )
    running_other = (
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            meaning_not_in(LEFT),
            running_on(RegisterStatusPeriod, day),
        )
    )
    found: dict[uuid.UUID, tuple[RegisterPerson, date | None, bool, str]] = {}
    for person, left_on, meaning, name in db.execute(
        select(RegisterPerson, leaving.c.left_on, leaving.c.meaning, leaving.c.name)
        .join(leaving, leaving.c.person_id == RegisterPerson.id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterPerson.erased_on.is_(None),
            RegisterPerson.id.not_in(running_other),
        )
    ):
        died = meaning == StatusMeaning.DECEASED
        if died or person.id not in found:
            found[person.id] = (person, left_on, died, name)
    out = []
    for person, left_on, died, name in found.values():
        months = settings.deceased_months if died else settings.left_months
        if months is not None:
            out.append(Leaver(person, name, left_on, months))
    return out


def due_and_undated(
    db: Session, account_id: uuid.UUID, on: date | None = None
) -> tuple[list[DueEntry], list[Leaver]]:
    """Splits the people who are gone into those due for erasure and those without a day.

    Who counts at all is told by ``_leavers``. Without the day somebody left or died there is no
    period to count, such a person is never due (#722) and the data would stay for good without
    anybody noticing (#1256). The club enters the day, an estimated one if need be, and the period
    runs; nothing is erased because somebody is in the second list.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today when left out.
    :return: The people whose retention period is over, the longest overdue first, and the people
        without a known day by name (``left_on`` is ``None`` for all of them).
    """
    day = on or today()
    due, undated = [], []
    for leaver in _leavers(db, account_id, day):
        if leaver.left_on is None:
            undated.append(leaver)
            continue
        due_on = add_months(leaver.left_on, leaver.months)
        if due_on <= day:
            due.append(DueEntry(leaver.person, leaver.status, leaver.left_on, due_on))
    due.sort(key=lambda entry: (entry.due_on, entry.person.member_number))
    undated.sort(
        key=lambda leaver: (
            leaver.person.last_name.casefold(),
            leaver.person.first_name.casefold(),
            leaver.person.member_number,
        )
    )
    return due, undated


def due_people(db: Session, account_id: uuid.UUID, on: date | None = None) -> list[DueEntry]:
    """Finds the people whose retention period is over (``due_and_undated``).

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today when left out.
    :return: The entries, the longest overdue first.
    """
    return due_and_undated(db, account_id, on)[0]


def due_count(db: Session, account_id: uuid.UUID) -> int:
    """Counts the people due today, for the hint on the start page.

    :param db: Database session.
    :param account_id: The club.
    :return: The number.
    """
    return len(due_people(db, account_id))


def erase_person(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    settings: Settings,
    remove: Collection[str] = (),
) -> None:
    """Erases the personal data of a person who is due.

    Contacts, bank data, fees assignments, consents, change notices, custom field values,
    relations, qualifications with their proofs, teacher data, access links, the photo and the link
    to the login go; the columns of ``ERASED_TEXT_FIELDS`` and ``ERASED_DATE_FIELDS`` are emptied.
    The history of the person keeps no values but those of the chronicle (``KEPT_IN_CHRONICLE``), a
    waived fee no reason. With ``keep_chronicle`` off the whole record is deleted. What other
    modules hold goes in both cases.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person; the caller has checked that it belongs to the club.
    :param settings: Settings naming the file store, for the photo and the proofs.
    :param remove: What to delete altogether elsewhere (``people.clear_elsewhere``).
    :raises RegisterPersonError: 422 for an unknown key in ``remove``, 409 when the person is not
        due or still has something on loan.
    :raises ObjectDeletedError: when somebody else deleted the person during the wait.
    """
    check_removable(remove)
    # Before the counter and the record, for the memberships that end (#1213). All a deletion needs:
    # whether the record stays is only certain after the wait
    held = hold_references(db, person)
    # Only now, the person may have come back during the wait and the settings may have changed
    # (#1227)
    db.get(RegisterSettings, person.account_id, populate_existing=True)
    if all(entry.person.id != person.id for entry in due_people(db, person.account_id)):
        raise RegisterPersonError(_("Die Frist dieser Person ist noch nicht abgelaufen."), 409)
    elsewhere = clear_elsewhere(db, ctx, person, remove)
    if not retention(db, person.account_id).keep_chronicle:
        drop_person(db, ctx, person, settings, held, elsewhere)
        return
    drop_photo_file(db, settings, person, group_id=ctx.group.id)
    drop_proof_files(db, settings, person, group_id=ctx.group.id)
    if person.user_id is not None:
        # Otherwise the member could go on entering data on their own page
        detach_user(db, person, Actor.of(ctx.user), ctx.group, held)
    for model in (*PERSONAL_ROWS, RegisterChangeNotice, RegisterImportMatch):
        db.execute(delete(model).where(model.person_id == person.id))
    # Row by row: who loses a guardian gets a new change number (``events``, #1425)
    for relation in db.scalars(
        select(RegisterRelation).where(
            (RegisterRelation.person_a_id == person.id)
            | (RegisterRelation.person_b_id == person.id)
        )
    ).all():
        db.delete(relation)
    for name in ERASED_TEXT_FIELDS:
        setattr(person, name, "")
    for name in ERASED_DATE_FIELDS:
        setattr(person, name, None)
    person.erased_on = today()
    db.flush()
    clear_values(db, person.id, KEPT_IN_CHRONICLE)
    clear_waive_reasons(db, person.id)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="erased",
        data={"member_number": person.member_number, **elsewhere_data(elsewhere)},
    )
    db.flush()
