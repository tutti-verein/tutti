# SPDX-License-Identifier: AGPL-3.0-or-later
"""What is coming up, for the start page of the member records (#725).

Birthdays and membership anniversaries of the next days, honours falling due this year, proofs
that end soon, SEPA mandates that expire and the open notices of the keeper. Each block is only
built for who may see it: birthdays only of people who consented to their publication
(``ConsentKind.BIRTHDAY``), mandates only with the fees right, notices only with the write right,
retention periods only with the setup right. A block without entries is left out.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.models import (
    ConsentKind,
    RegisterBankAccount,
    RegisterConsent,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
)
from tutti.modules.mitglieder.access import FEES, SETUP, WRITE, account_scope
from tutti.modules.mitglieder.changes import open_count
from tutti.modules.mitglieder.erasure import due_count
from tutti.modules.mitglieder.fees import (
    MANDATE_EXPIRY_MONTHS,
    MandateState,
    add_months,
    mandate_state,
)
from tutti.modules.mitglieder.honours import due_entries
from tutti.modules.mitglieder.people import display_name
from tutti.modules.mitglieder.qualifications import QualificationRow, expiring_soon
from tutti.modules.mitglieder.stats import OUTSIDE_STATUSES, member_birth_dates

# How far ahead birthdays and anniversaries are listed, in days
SOON_DAYS = 14
# How far ahead expiring SEPA mandates are listed, in days
MANDATE_DAYS = 60
# Anniversaries of the membership that are listed: every this many full years
ANNIVERSARY_STEP = 5
# At most this many entries per kind (birthdays, anniversaries, proofs, mandates); the pages for
# the topics have the rest
LIMIT = 8


@dataclass(frozen=True)
class Occasion:
    """A birthday or an anniversary of the membership within the next days.

    :param person_id: The person.
    :param name: Display name.
    :param day: The day it falls on.
    :param years: Age turned (birthday) or full years of membership (anniversary).
    :param birthday: ``True`` for a birthday, ``False`` for a membership anniversary.
    """

    person_id: uuid.UUID
    name: str
    day: date
    years: int
    birthday: bool


@dataclass(frozen=True)
class MandateDue:
    """A SEPA mandate that expires within the next days (#720 sets the rule: 36 months unused).

    :param person_id: The person.
    :param name: Display name.
    :param expires_on: The day the mandate ends.
    """

    person_id: uuid.UUID
    name: str
    expires_on: date


@dataclass
class Upcoming:
    """Everything the start page lists as "Demnächst", each part empty when nothing is due.

    :param occasions: Birthdays and anniversaries of the next ``SOON_DAYS`` days, by day.
    :param honours_due: Number of people reaching an honour this year that is not yet planned.
    :param qualifications: Proofs ending within ``EXPIRING_DAYS``, soonest first.
    :param mandates: Mandates expiring within ``MANDATE_DAYS``, soonest first; only with the fees
        right.
    :param open_changes: Open notices "Geänderte Daten"; only for the write right.
    :param erasures_due: People whose retention period is over; only for the setup right.
    """

    occasions: list[Occasion] = field(default_factory=list)
    honours_due: int = 0
    qualifications: list[QualificationRow] = field(default_factory=list)
    mandates: list[MandateDue] = field(default_factory=list)
    open_changes: int = 0
    erasures_due: int = 0

    @property
    def empty(self) -> bool:
        """Tells whether nothing at all is due.

        :return: ``True`` when every part is empty.
        """
        return not (
            self.occasions
            or self.honours_due
            or self.qualifications
            or self.mandates
            or self.open_changes
            or self.erasures_due
        )


def _next_on(born: date, on: date) -> date:
    """Finds the next day a yearly date falls on, 29 February moving to 1 March in other years.

    :param born: The original date.
    :param on: The day to count from.
    :return: The first occurrence on or after ``on``.
    """
    for year in (on.year, on.year + 1):
        try:
            day = born.replace(year=year)
        except ValueError:
            day = date(year, 3, 1)
        if day >= on:
            return day
    return born.replace(year=on.year + 1)  # pragma: no cover - the loop always returns


def occasions(
    db: Session, account_id: uuid.UUID, on: date, days: int = SOON_DAYS
) -> list[Occasion]:
    """Lists birthdays and membership anniversaries of the next days.

    A birthday is listed only when the person consented to its publication; an anniversary is
    every ``ANNIVERSARY_STEP`` full years of membership, counted from the first membership status.

    :param db: Database session.
    :param account_id: The club.
    :param on: The first day.
    :param days: How many days ahead (inclusive).
    :return: The occasions by day, then name.
    """
    last = on + timedelta(days=days)
    members = member_birth_dates(db, account_id, on)
    if not members:
        return []
    consenting = set(
        db.scalars(
            select(RegisterConsent.person_id).where(
                RegisterConsent.person_id.in_(list(members)),
                RegisterConsent.kind == ConsentKind.BIRTHDAY,
                RegisterConsent.granted.is_(True),
            )
        )
    )
    joined = dict(
        db.execute(
            select(RegisterStatusPeriod.person_id, func.min(RegisterStatusPeriod.valid_from))
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterStatusPeriod.person_id.in_(list(members)),
                func.lower(RegisterValue.name).not_in(OUTSIDE_STATUSES),
            )
            .group_by(RegisterStatusPeriod.person_id)
        ).all()
    )
    found: list[tuple[uuid.UUID, date, int, bool]] = []
    for person_id, born in members.items():
        if born is not None and person_id in consenting:
            day = _next_on(born, on)
            if day <= last:
                found.append((person_id, day, day.year - born.year, True))
        start = joined.get(person_id)
        if start is not None:
            day = _next_on(start, on)
            years = day.year - start.year
            if day <= last and years > 0 and years % ANNIVERSARY_STEP == 0:
                found.append((person_id, day, years, False))
    names = {
        person.id: display_name(person)
        for person in db.scalars(
            select(RegisterPerson).where(RegisterPerson.id.in_([row[0] for row in found]))
        )
    }
    result = [
        Occasion(person_id, names.get(person_id, ""), day, years, birthday)
        for person_id, day, years, birthday in found
    ]
    ordered = sorted(result, key=lambda row: (row.day, row.name, not row.birthday))
    kept = [row for row in ordered if row.birthday][:LIMIT]
    kept += [row for row in ordered if not row.birthday][:LIMIT]
    return sorted(kept, key=lambda row: (row.day, row.name, not row.birthday))


def mandates_expiring(
    db: Session, account_id: uuid.UUID, on: date, days: int = MANDATE_DAYS
) -> list[MandateDue]:
    """Lists the SEPA mandates that expire within the next days.

    :param db: Database session.
    :param account_id: The club.
    :param on: The first day.
    :param days: How many days ahead (inclusive).
    :return: Mandates that still hold on ``on`` and end up to ``days`` later, soonest first.
    """
    last = on + timedelta(days=days)
    members = member_birth_dates(db, account_id, on)
    rows = db.execute(
        select(RegisterBankAccount, RegisterPerson)
        .join(RegisterPerson, RegisterPerson.id == RegisterBankAccount.person_id)
        .where(
            RegisterBankAccount.account_id == account_id,
            RegisterBankAccount.mandate_date.is_not(None),
        )
    ).all()
    result = []
    for bank, person in rows:
        if person.id not in members or mandate_state(bank, on) is not MandateState.ACTIVE:
            continue
        ends = add_months(bank.mandate_last_used or bank.mandate_date, MANDATE_EXPIRY_MONTHS)
        if ends <= last:
            result.append(MandateDue(person.id, display_name(person), ends))
    return sorted(result, key=lambda row: (row.expires_on, row.name))[:LIMIT]


def upcoming(db: Session, ctx: GroupContext) -> Upcoming:
    """Collects what is coming up for a member looking at the start page.

    :param db: Database session.
    :param ctx: Group context; decides which blocks are built.
    :return: The parts the member may see.
    """
    account_id, now = account_scope(ctx), today()
    result = Upcoming(
        occasions=occasions(db, account_id, now),
        honours_due=len(due_entries(db, account_id, now.year)),
        qualifications=expiring_soon(db, account_id, on=now)[:LIMIT],
    )
    if ctx.can(FEES):
        result.mandates = mandates_expiring(db, account_id, now)
    if ctx.can(WRITE):
        result.open_changes = open_count(db, account_id)
    if ctx.can(SETUP):
        result.erasures_due = due_count(db, account_id)
    return result
