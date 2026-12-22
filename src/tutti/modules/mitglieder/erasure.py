# SPDX-License-Identifier: AGPL-3.0-or-later
"""Retention and erasure of the personal data of people who left or died (#724).

A club keeps the data of a leaver for a retention period (default 24 months after leaving; for the
dead a club may set none and keep them for its chronicle). When the period is over the person
shows up as due and a keeper erases the personal data with one click: contacts, bank data, birth
data, address, notes, photo, custom fields, relations, consents, qualifications and teacher data
go, also from the history of the person. Name, member number, honours, the periods and the
instruments stay as the chronicle when the club says so (``keep_chronicle``); otherwise the whole
record is deleted. Fees booked in the accounts stay there for their own period.

The file only works on the card index of one club; callers check the rights (``mitglieder.
einrichten``). Nothing here commits, the caller owns the transaction. Time comes from
``clock.today()``.
"""

import calendar
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.config import Settings
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    ObjectEvent,
    RegisterAccessLink,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterFieldValue,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.people import RegisterPersonError, delete_person
from tutti.modules.mitglieder.photos import drop_photo_file
from tutti.modules.mitglieder.qualifications import drop_person_files as drop_proof_files
from tutti.modules.mitglieder.register import running_on

LEFT = "ausgetreten"
DECEASED = "verstorben"
DEFAULT_LEFT_MONTHS = 24
# Person columns that are emptied; name, number and the chronicle stay
ERASED_TEXT_FIELDS = (
    "salutation",
    "birth_name",
    "birth_place",
    "marital_status",
    "occupation",
    "street",
    "postal_code",
    "city",
    "district",
    "country",
    "remark",
    "memo",
)
ERASED_DATE_FIELDS = ("birth_date", "wedding_date")
# History keys of those columns and of the data that go with them; their values are cleared
SCRUBBED_EVENT_KEYS = frozenset(
    (*ERASED_TEXT_FIELDS, *ERASED_DATE_FIELDS, "qualifications", "teacher")
)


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
    if not 1 <= left_months <= 240:
        raise RegisterPersonError(
            _("Die Frist nach dem Austritt liegt zwischen 1 und 240 Monaten."),
            422,
            field="left_months",
        )
    if deceased_months is not None and not 1 <= deceased_months <= 600:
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


def due_people(db: Session, account_id: uuid.UUID, on: date | None = None) -> list[DueEntry]:
    """Finds the people whose retention period is over.

    Only a person whose running statuses are all leaving ones counts (somebody who came back is
    not due), and one that was erased already is left out.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today when left out.
    :return: The entries, the longest overdue first.
    """
    day = on or today()
    settings = retention(db, account_id)
    leaving = (
        select(
            RegisterStatusPeriod.person_id,
            func.min(RegisterStatusPeriod.valid_from).label("left_on"),
            func.lower(RegisterValue.name).label("kind"),
        )
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterValue.account_id == account_id,
            RegisterValue.kind == ValueKind.STATUS,
            func.lower(RegisterValue.name).in_((LEFT, DECEASED)),
            running_on(RegisterStatusPeriod, day),
        )
        .group_by(RegisterStatusPeriod.person_id, func.lower(RegisterValue.name))
        .subquery()
    )
    running_other = (
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            func.lower(RegisterValue.name).not_in((LEFT, DECEASED)),
            running_on(RegisterStatusPeriod, day),
        )
    )
    out: dict[uuid.UUID, DueEntry] = {}
    for person, left_on, kind in db.execute(
        select(RegisterPerson, leaving.c.left_on, leaving.c.kind)
        .join(leaving, leaving.c.person_id == RegisterPerson.id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterPerson.erased_on.is_(None),
            RegisterPerson.id.not_in(running_other),
        )
    ):
        months = settings.left_months if kind == LEFT else settings.deceased_months
        if months is None or left_on is None:
            continue
        due_on = add_months(left_on, months)
        if due_on <= day and person.id not in out:
            out[person.id] = DueEntry(person, _status_name(kind), left_on, due_on)
    return sorted(out.values(), key=lambda entry: (entry.due_on, entry.person.member_number))


def _status_name(kind: str) -> str:
    """Names a leaving status for display.

    :param kind: ``ausgetreten`` or ``verstorben``.
    :return: The German name.
    """
    return "Verstorben" if kind == DECEASED else "Ausgetreten"


def due_count(db: Session, account_id: uuid.UUID) -> int:
    """Counts the people due today, for the hint on the start page.

    :param db: Database session.
    :param account_id: The club.
    :return: The number.
    """
    return len(due_people(db, account_id))


def erase_person(
    db: Session, ctx: GroupContext, person: RegisterPerson, settings: Settings
) -> None:
    """Erases the personal data of a person who is due.

    Contacts, bank data, fees assignments, consents, change notices, custom field values,
    relations, qualifications with their proofs, teacher data, access links and the photo go; the
    columns of ``ERASED_TEXT_FIELDS`` and ``ERASED_DATE_FIELDS`` are emptied and their old values
    in the history of the person too. With ``keep_chronicle`` off the whole record is deleted.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person; the caller has checked that it belongs to the club.
    :param settings: Settings naming the file store, for the photo and the proofs.
    :raises RegisterPersonError: 409 when the person is not due, or the record may not be deleted
        yet (``delete_person``).
    """
    if all(entry.person.id != person.id for entry in due_people(db, person.account_id)):
        raise RegisterPersonError(_("Die Frist dieser Person ist noch nicht abgelaufen."), 409)
    if not retention(db, person.account_id).keep_chronicle:
        _scrub_history(db, person.id)
        delete_person(db, ctx, person, settings)
        return
    drop_photo_file(db, settings, person, group_id=ctx.group.id)
    drop_proof_files(db, settings, person, group_id=ctx.group.id)
    for model in (
        RegisterContact,
        RegisterBankAccount,
        RegisterPersonFee,
        RegisterConsent,
        RegisterChangeNotice,
        RegisterFieldValue,
        RegisterPersonQualification,
        RegisterTeacher,
        RegisterAccessLink,
    ):
        db.execute(delete(model).where(model.person_id == person.id))
    db.execute(
        delete(RegisterRelation).where(
            (RegisterRelation.person_a_id == person.id)
            | (RegisterRelation.person_b_id == person.id)
        )
    )
    for name in ERASED_TEXT_FIELDS:
        setattr(person, name, "")
    for name in ERASED_DATE_FIELDS:
        setattr(person, name, None)
    person.erased_on = today()
    db.flush()
    _scrub_history(db, person.id)
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="erased",
        data={"member_number": person.member_number},
    )
    db.flush()


def _scrub_history(db: Session, person_id: uuid.UUID) -> None:
    """Clears the old and new values of the erased columns in the history of a person.

    :param db: Database session; flushed, not committed.
    :param person_id: The person.
    """
    for event in db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == PERSON_KIND, ObjectEvent.object_id == person_id
        )
    ):
        # Free text of a correction may name the data too
        event.note = None
        data = event.data or {}
        if SCRUBBED_EVENT_KEYS.isdisjoint(data):
            continue
        event.data = {
            key: ([None, None] if key in SCRUBBED_EVENT_KEYS else value)
            for key, value in data.items()
        }
    db.flush()
