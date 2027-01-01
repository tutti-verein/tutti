# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entering the honorary membership after the club has decided it (#1441).

The honorary membership is an honour of the catalogue (``RegisterHonour.grants_honorary``) and a
status of the person. The list of the honours falling due suggests who may get it, the assembly or
the committee decides, and somebody enters both: the honour like any other, and the status here.
Nothing does that on its own. ``open_memberships`` names who has the honour, planned or awarded,
and not the status yet; ``enter_honorary`` starts the status on a day and ends the ones that go
with it: by default a supporting status, while an active one runs on, because an honorary member
may well go on playing. Whoever enters it can choose otherwise. When a leaving or the death of the
person is entered for a later day, the honorary membership ends the day before, too.

The changes themselves are those of ``periods.py``, so the history of the person, the overlap
warnings and the fees by status follow as if they had been made on the sheet. Nothing here commits;
the caller owns the transaction.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.groups.account_lock import stay_in_account
from tutti.i18n import _, format_day
from tutti.models import (
    RegisterHonour,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.events import lock_people
from tutti.modules.mitglieder.honours import HonourEntry
from tutti.modules.mitglieder.people import RegisterPersonError, field_error
from tutti.modules.mitglieder.periods import (
    PeriodItem,
    PeriodResult,
    add_period,
    period_item,
    update_period,
)
from tutti.modules.mitglieder.register import LEFT, OUTSIDE, meaning_not_in, running_on

# Statuses that end by default when the honorary membership begins
ENDING = (StatusMeaning.SUPPORTING,)


@dataclass(frozen=True)
class RunningStatus:
    """A status somebody has on the day the honorary membership begins.

    :param period: The status period.
    :param ends: Whether it ends by default when the honorary membership begins.
    """

    period: PeriodItem
    ends: bool


@dataclass(frozen=True)
class OpenMembership:
    """Somebody who has the honour of the honorary membership and not the status.

    :param person: The person.
    :param entry: The honour of the person with its catalogue entry.
    :param statuses: The statuses that run today.
    """

    person: RegisterPerson
    entry: HonourEntry
    statuses: tuple[RunningStatus, ...]


@dataclass(frozen=True)
class HonoraryResult:
    """Outcome of entering the status.

    :param added: The new status with its warnings.
    :param ended: The statuses that end the day before.
    :param kept: The names of the other statuses that go on beside it, also ones that only begin
        later.
    """

    added: PeriodResult
    ended: list[PeriodItem] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)


def honorary_values(db: Session, account_id: uuid.UUID) -> list[RegisterValue]:
    """Lists the statuses of a club that stand for its honorary membership.

    :param db: Database session.
    :param account_id: The club.
    :return: The values that are not archived, in the order of the list.
    """
    return list(
        db.scalars(
            select(RegisterValue)
            .where(
                RegisterValue.account_id == account_id,
                RegisterValue.kind == ValueKind.STATUS,
                RegisterValue.meaning == StatusMeaning.HONORARY,
                RegisterValue.other_club.is_(False),
                RegisterValue.archived.is_(False),
            )
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )


def _running(
    db: Session, person_ids: Sequence[uuid.UUID], on: date
) -> dict[uuid.UUID, list[tuple[RegisterStatusPeriod, StatusMeaning | None]]]:
    """Loads the memberships in the own club that run on a day.

    :param db: Database session.
    :param person_ids: The people.
    :param on: The day.
    :return: The periods with what their status means by person id, in the order of the value list.
    """
    found: dict[uuid.UUID, list[tuple[RegisterStatusPeriod, StatusMeaning | None]]] = defaultdict(
        list
    )
    rows = db.execute(
        select(RegisterStatusPeriod, RegisterValue.meaning)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterStatusPeriod.person_id.in_(person_ids),
            running_on(RegisterStatusPeriod, on),
            meaning_not_in(OUTSIDE),
            RegisterValue.other_club.is_(False),
        )
        .order_by(RegisterValue.position, RegisterValue.name, RegisterStatusPeriod.id)
    )
    for period, meaning in rows:
        found[period.person_id].append((period, meaning))
    return found


def open_memberships(db: Session, account_id: uuid.UUID, on: date) -> list[OpenMembership]:
    """Lists who has the honour of the honorary membership, planned or awarded, and no such status.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day, today.
    :return: The people who are members on the day, by name. Whoever was an honorary member once is
        not listed: the club ended that on purpose.
    """
    has_status = (
        select(RegisterStatusPeriod.id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterStatusPeriod.person_id == RegisterPerson.id,
            RegisterValue.meaning == StatusMeaning.HONORARY,
            RegisterValue.other_club.is_(False),
        )
        .exists()
    )
    rows = db.execute(
        select(RegisterPerson, RegisterPersonHonour, RegisterHonour)
        .join(RegisterPersonHonour, RegisterPersonHonour.person_id == RegisterPerson.id)
        .join(RegisterHonour, RegisterHonour.id == RegisterPersonHonour.honour_id)
        .where(RegisterPerson.account_id == account_id, RegisterHonour.grants_honorary, ~has_status)
        .order_by(
            RegisterPerson.last_name,
            RegisterPerson.first_name,
            RegisterPerson.member_number,
            RegisterPersonHonour.state,
            RegisterPersonHonour.id,
        )
    ).all()
    running = _running(db, [person.id for person, _entry, _honour in rows], on)
    # One line per person, also when a club marks more than one honour; an awarded one goes first
    listed: dict[uuid.UUID, OpenMembership] = {}
    for person, entry, honour in rows:
        if person.id not in running or person.id in listed:
            continue
        listed[person.id] = OpenMembership(
            person,
            HonourEntry(entry, honour),
            tuple(
                RunningStatus(period_item(db, "status", period), meaning in ENDING)
                for period, meaning in running[person.id]
            ),
        )
    return list(listed.values())


def _leaves_on(db: Session, person_id: uuid.UUID, on: date) -> date | None:
    """Finds the day a person leaves the club or died, on or after a day.

    :param db: Database session.
    :param person_id: The person.
    :param on: The day.
    :return: The first day of the next such status, ``None`` when none is entered.
    """
    return db.scalar(
        select(func.min(RegisterStatusPeriod.valid_from))
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterStatusPeriod.person_id == person_id,
            RegisterStatusPeriod.valid_from >= on,
            RegisterValue.meaning.in_(LEFT),
        )
    )


def _status_value(db: Session, account_id: uuid.UUID, value_id: uuid.UUID | None) -> uuid.UUID:
    """Picks the status to enter.

    :param db: Database session.
    :param account_id: The club.
    :param value_id: The wanted status, the first honorary one of the list when left out.
    :return: Its id.
    :raises RegisterPersonError: 409 when the club has no honorary status, 422 for a value that is
        none.
    """
    values = honorary_values(db, account_id)
    if not values:
        raise RegisterPersonError(
            _(
                "Es gibt keinen Status mit der Bedeutung „Ehrenmitglied“. Lege ihn zuerst in den "
                "Wertelisten an."
            ),
            409,
        )
    if value_id is None:
        return values[0].id
    if value_id not in {value.id for value in values}:
        raise RegisterPersonError(
            _("Dieser Status steht nicht für die Ehrenmitgliedschaft."), 422, field="value_id"
        )
    return value_id


def _kept(db: Session, person_id: uuid.UUID, on: date, added_id: uuid.UUID) -> list[str]:
    """Names the statuses that go on beside a new honorary membership.

    :param db: Database session.
    :param person_id: The person.
    :param on: First day of the honorary membership.
    :param added_id: The new period, not to be named.
    :return: The names in the order of the value list, each once, also of memberships that only
        begin after the day.
    """
    names = db.scalars(
        select(RegisterValue.name)
        .join(RegisterStatusPeriod, RegisterStatusPeriod.value_id == RegisterValue.id)
        .where(
            RegisterStatusPeriod.person_id == person_id,
            RegisterStatusPeriod.id != added_id,
            RegisterStatusPeriod.valid_to.is_(None) | (RegisterStatusPeriod.valid_to >= on),
            meaning_not_in(OUTSIDE),
            RegisterValue.other_club.is_(False),
        )
        .order_by(RegisterValue.position, RegisterValue.name)
    )
    return list(dict.fromkeys(names))


def enter_honorary(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    entry: HonourEntry,
    on: date,
    *,
    value_id: uuid.UUID | None = None,
    end_period_ids: Sequence[uuid.UUID] | None = None,
) -> HonoraryResult:
    """Starts the honorary status of a person and ends the statuses that go with it.

    The new status counts for the honours when a status that goes on beside it does, or the
    supporting one it takes the place of: a supporting member does not begin to collect active
    years with it, and somebody who stops playing on that day collects no more of them. It ends
    the day before the person leaves when that is entered already.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param entry: The honour of the person, one that grants the honorary membership.
    :param on: First day of the status, may lie ahead.
    :param value_id: The status, the first one meaning an honorary member when left out.
    :param end_period_ids: The status periods that end the day before; the supporting ones when
        left out, none for an empty list.
    :return: The new status and the ones that end.
    :raises RegisterPersonError: 409 for an honour that is no honorary membership, a person who is
        an honorary member already or a club without such a status, 422 for a day on which the
        person is no member, a status that is none for honorary members, and a period that does
        not run on the day or only begins on it.
    """
    check_days(field_error, historic=True, on=on)
    account_id = account_scope(ctx)
    stay_in_account(db, account_id)
    lock_people(db, [person.id])
    if not entry.honour.grants_honorary:
        raise RegisterPersonError(_("Diese Ehrung ist keine Ehrenmitgliedschaft."), 409)
    status_id = _status_value(db, account_id, value_id)
    honorary = db.scalar(
        select(RegisterStatusPeriod.id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterStatusPeriod.person_id == person.id,
            RegisterValue.meaning == StatusMeaning.HONORARY,
            RegisterValue.other_club.is_(False),
            RegisterStatusPeriod.valid_to.is_(None) | (RegisterStatusPeriod.valid_to >= on),
        )
        .limit(1)
    )
    if honorary is not None:
        raise coded(
            RegisterPersonError(_("Diese Person ist schon Ehrenmitglied."), 409), "already_done"
        )
    running = _running(db, [person.id], on).get(person.id, [])
    leaves = _leaves_on(db, person.id, on)
    if not running or leaves == on:
        raise RegisterPersonError(
            _("Am %(day)s ist diese Person kein Mitglied.") % {"day": format_day(on)},
            422,
            field="on",
        )
    known = {period.id: period for period, _meaning in running}
    if end_period_ids is None:
        ending = [period for period, meaning in running if meaning in ENDING]
    else:
        ending = []
        for place, period_id in enumerate(end_period_ids):
            if period_id in end_period_ids[:place]:
                continue
            if period_id not in known:
                raise RegisterPersonError(
                    _("Dieser Zeitraum läuft am Stichtag nicht."),
                    422,
                    field=f"end_period_ids.{place}",
                )
            ending.append(known[period_id])
    if any(period.valid_from is not None and period.valid_from >= on for period in ending):
        raise RegisterPersonError(
            _(
                "Der laufende Zeitraum beginnt erst am Stichtag. Ändere ihn stattdessen "
                "oder wähle einen späteren Stichtag."
            ),
            422,
            field="on",
        )
    counts = any(
        period.counts_for_honours and (period not in ending or meaning in ENDING)
        for period, meaning in running
    )
    last_day = on - timedelta(days=1)
    ended = [
        update_period(db, ctx, person, "status", period, {"valid_to": last_day}).period
        for period in ending
    ]
    added = add_period(
        db,
        ctx,
        person,
        "status",
        ref_id=status_id,
        valid_from=on,
        valid_to=leaves - timedelta(days=1) if leaves else None,
        counts_for_honours=counts,
    )
    return HonoraryResult(added, ended, _kept(db, person.id, on, added.period.id))
