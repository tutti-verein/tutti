# SPDX-License-Identifier: AGPL-3.0-or-later
"""Works out what a fee run charges and collects, without writing anything (#720).

The preview of a draft and the closing of a run both come from ``build``, so what is collected is
what somebody saw; ``Preview.fingerprint`` tells whether something changed in between.

A fee is charged when its due day lies in the days of the run and the kind was assigned to the
person on that day. Left out are fees that are free of charge or cost nothing, fees of people who
had left or died by then (they are named, so the treasurer can end the assignment), and periods
that are charged already. Where the legal entity says so, whoever is an honorary member on the due
day costs nothing either (#1409); the fees they pay for others stay.

A family fee is charged once per payer: with the amount of the payer when the kind is assigned to
them, else the highest one of the family. Honorary members who are free do not count for it, so it
falls away only when nobody else is in the family. Families that share somebody belong together,
also over several people (A pays for B, B for C, C for D): one of them is charged, the others are
left out and named, and all of them once an earlier run charged any of them. So whoever pays for
each other, in a circle or a chain, never pays twice. Any other kind is charged for each person, a
payer only pays them together.

Everything a payer owes becomes one position. It is debited when they pay by direct debit and
nothing stands in the way (``Problem``); otherwise the charge stays open and waits for a payment.
Charges of earlier runs that are to be collected are taken along.
"""

import hashlib
import uuid
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.bank_days import add_bank_days, is_bank_day
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CreditorFields,
    DebitSequence,
    FeeChargeStatus,
    FeeRunStatus,
    MandateFields,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterFeeRunExclusion,
    RegisterFeeRunKind,
    RegisterPerson,
    RegisterPersonFee,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
)
from tutti.modules.mitglieder.fee_entities import (
    creditor_name,
    creditor_of,
    honorary_exempt,
    mandates_for,
)
from tutti.modules.mitglieder.fee_periods import Period, due_days, period_around
from tutti.modules.mitglieder.fees import MandateState, mandate_state
from tutti.modules.mitglieder.people import display_name

ZERO = Decimal("0.00")
# Bank days a file has to be at the bank before the money is due (DK: one, and one to upload it)
LEAD_BANK_DAYS = 2
# Banks do not take orders for any later day
MAX_DAYS_AHEAD = 90
# The payer has to be told this long before, unless something shorter was agreed
NOTICE_DAYS = 14
GONE = (StatusMeaning.LEFT, StatusMeaning.DECEASED)
MEMBER = (StatusMeaning.ACTIVE, StatusMeaning.SUPPORTING, StatusMeaning.HONORARY)
# European Economic Area: only there an IBAN is enough, elsewhere banks want BIC and address
EEA = frozenset(
    {
        "AT",
        "BE",
        "BG",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "HU",
        "IE",
        "IS",
        "IT",
        "LI",
        "LT",
        "LU",
        "LV",
        "MT",
        "NL",
        "NO",
        "PL",
        "PT",
        "RO",
        "SE",
        "SI",
        "SK",
    }
)


class Problem(StrEnum):
    """Why a position cannot be debited; its charges stay open."""

    NO_IBAN = "no_iban"
    IBAN_ABROAD = "iban_abroad"
    NO_MANDATE = "no_mandate"
    MANDATE_EXPIRED = "mandate_expired"
    PAYER_DECEASED = "payer_deceased"
    # The mandate was signed for another account
    IBAN_CHANGED = "iban_changed"
    # An open charge is to be collected, but the payer does not pay by direct debit any more
    NO_DIRECT_DEBIT = "no_direct_debit"


class Skipped(StrEnum):
    """Why a fee is not charged although it is assigned."""

    LEFT = "left"
    # The family shares somebody with one that is charged for the period, with another payer
    OTHER_FAMILY = "other_family"


class Caution(StrEnum):
    """What somebody has to confirm before a run can be closed."""

    # The mandates name another creditor than the file would
    CREDITOR_ID_CHANGED = "creditor_id_changed"


class Blocker(StrEnum):
    """Why a run cannot be closed as it is."""

    EMPTY = "empty"
    NO_CREDITOR_ID = "no_creditor_id"
    NO_BANK_ACCOUNT = "no_bank_account"
    DATA_LOCKED = "data_locked"
    COLLECT_TOO_SOON = "collect_too_soon"
    COLLECT_TOO_LATE = "collect_too_late"
    NO_BANK_DAY = "no_bank_day"


@dataclass(frozen=True)
class Item:
    """A charge of a position.

    :param person: Who the fee is for.
    :param title: Name of the kind.
    :param kind_id: The kind, ``None`` for the fee of a returned debit.
    :param period: What it is for, ``None`` without a kind.
    :param due_on: Day it fell due.
    :param amount: Euros.
    :param covers: People whose fee of the period it settles.
    :param charge: The open charge of an earlier run, ``None`` for a new one.
    :param other_kind: Another kind was charged for the period that is not assigned any more; the
        assignment was probably changed afterwards.
    """

    person: RegisterPerson | None
    title: str
    kind_id: uuid.UUID | None
    period: Period | None
    due_on: date
    amount: Decimal
    covers: tuple[uuid.UUID, ...] = ()
    charge: RegisterFeeCharge | None = None
    other_kind: str = ""


@dataclass(frozen=True)
class Position:
    """What one payer pays.

    :param payer: Who pays.
    :param items: The charges.
    :param amount: Their sum.
    :param method: How they pay.
    :param problems: Why the money cannot be debited.
    :param excluded: Whether somebody took them out of the run.
    :param sequence: First or recurring debit, ``None`` when nothing is debited.
    :param holder: Holder of the account.
    :param bank: Their bank data.
    :param mandate: The mandate they gave to the legal entity of the run.
    """

    payer: RegisterPerson
    items: tuple[Item, ...]
    amount: Decimal
    method: PaymentMethod
    problems: tuple[Problem, ...] = ()
    excluded: bool = False
    sequence: DebitSequence | None = None
    holder: str = ""
    bank: RegisterBankAccount | None = None
    mandate: MandateFields | None = None

    @property
    def debited(self) -> bool:
        """Whether the run collects the money."""
        return self.sequence is not None and not self.excluded


@dataclass(frozen=True)
class SkippedFee:
    """An assigned fee that is not charged, for the treasurer to look at.

    :param person: Who the fee is for.
    :param title: Name of the kind.
    :param due_on: Day it falls due.
    :param reason: Why it is left out.
    :param payer: Who would pay.
    :param charged_to: Name of who pays for part of the family already, empty for other reasons.
    """

    person: RegisterPerson
    title: str
    due_on: date
    reason: Skipped
    payer: RegisterPerson
    charged_to: str = ""


@dataclass(frozen=True)
class Totals:
    """Number and sum of positions."""

    count: int
    amount: Decimal


@dataclass(frozen=True)
class Preview:
    """What a run would do now.

    :param positions: One per payer, by name.
    :param skipped: Assigned fees it does not charge.
    :param blockers: What stands in the way of closing it.
    :param warnings: What has to be confirmed to close it.
    :param fingerprint: Changes with anything that matters for the money.
    """

    positions: tuple[Position, ...]
    skipped: tuple[SkippedFee, ...]
    blockers: tuple[Blocker, ...]
    warnings: tuple[Caution, ...]
    fingerprint: str
    debits: Totals = field(init=False)
    others: Totals = field(init=False)

    def __post_init__(self) -> None:
        """Adds up what is debited and what stays open."""
        for name, wanted in (("debits", True), ("others", False)):
            rows = [each for each in self.positions if not each.excluded and each.debited is wanted]
            total = Totals(len(rows), sum((each.amount for each in rows), ZERO))
            object.__setattr__(self, name, total)


@dataclass(frozen=True)
class _Due:
    """An assignment that falls due.

    :param fee: The assignment.
    :param kind: Its kind.
    :param due_on: The day.
    :param period: What it is for.
    :param honorary: The person pays nothing as an honorary member.
    """

    fee: RegisterPersonFee
    kind: RegisterFeeKind
    due_on: date
    period: Period
    honorary: bool = False

    @property
    def amount(self) -> Decimal:
        """What it costs."""
        if self.fee.exempt or self.honorary:
            return ZERO
        return self.kind.amount if self.fee.amount is None else self.fee.amount

    @property
    def payer_id(self) -> uuid.UUID:
        """Who pays."""
        return self.fee.payer_person_id or self.fee.person_id


@dataclass(frozen=True)
class _Cover:
    """A period of a kind that is charged for somebody.

    :param kind_id: The kind.
    :param period: The period.
    :param payer_id: Who pays, ``None`` once the person was deleted.
    :param payer_name: Their name.
    """

    kind_id: uuid.UUID
    period: Period
    payer_id: uuid.UUID | None
    payer_name: str


class _Charged:
    """Which periods earlier runs charged for one legal entity."""

    def __init__(
        self, db: Session, account_id: uuid.UUID, books_id: uuid.UUID, first: date, last: date
    ) -> None:
        """Reads the coverage of a legal entity that overlaps the days.

        A fee for the club takes nothing away from one for its friends' association (#1391).

        :param db: Database session.
        :param account_id: The club.
        :param books_id: Books of the legal entity.
        :param first: First day.
        :param last: Last day.
        """
        row, charge = RegisterFeeCoverage, RegisterFeeCharge
        self._rows: dict[uuid.UUID, list[_Cover]] = defaultdict(list)
        for person_id, kind_id, start, end, payer_id, payer_name in db.execute(
            select(
                row.person_id,
                row.fee_kind_id,
                row.period_from,
                row.period_to,
                charge.payer_person_id,
                charge.payer_name,
            )
            .join(charge, charge.id == row.charge_id)
            .where(
                row.account_id == account_id,
                charge.books_id == books_id,
                row.period_from <= last,
                row.period_to >= first,
            )
            .order_by(row.period_from, charge.payer_name, charge.id)
        ).tuples():
            cover = _Cover(kind_id, Period(start, end), payer_id, payer_name)
            self._rows[person_id].append(cover)

    def covers(self, person_id: uuid.UUID, kind_id: uuid.UUID, period: Period) -> list[_Cover]:
        """Finds what is charged of a fee for any day of a period.

        Not only for the very same period: the rhythm of the kind may have changed since.

        :param person_id: The person.
        :param kind_id: The kind.
        :param period: The period.
        :return: The charges.
        """
        return [
            each
            for each in self._rows.get(person_id, ())
            if each.kind_id == kind_id and _overlap(each.period, period)
        ]

    def others(self, person_id: uuid.UUID, kind_id: uuid.UUID, period: Period) -> set[uuid.UUID]:
        """Lists the other kinds charged for a period.

        :param person_id: The person.
        :param kind_id: The kind that is about to be charged.
        :param period: The period.
        :return: Ids of the kinds.
        """
        return {
            each.kind_id
            for each in self._rows.get(person_id, ())
            if each.kind_id != kind_id and _overlap(each.period, period)
        }


def _overlap(one: Period, other: Period) -> bool:
    """Tells whether two periods share a day.

    :param one: A period.
    :param other: Another one.
    :return: Whether they do.
    """
    return one.first <= other.last and one.last >= other.first


def _load_due(db: Session, run: RegisterFeeRun, statuses: "_Statuses") -> list[_Due]:
    """Reads the assignments that fall due in the days of a run.

    :param db: Database session.
    :param run: The run.
    :param statuses: Who was an honorary member.
    :return: One per person, kind and due day; of several the one that started last.
    """
    rows = db.execute(
        select(RegisterPersonFee, RegisterFeeKind)
        .join(RegisterFeeKind, RegisterFeeKind.id == RegisterPersonFee.fee_kind_id)
        .join(RegisterFeeRunKind, RegisterFeeRunKind.fee_kind_id == RegisterFeeKind.id)
        .where(
            RegisterFeeRunKind.run_id == run.id,
            RegisterPersonFee.account_id == run.account_id,
            RegisterPersonFee.valid_from <= run.due_to,
        )
        .order_by(RegisterPersonFee.valid_from, RegisterPersonFee.id)
    ).tuples()
    free = honorary_exempt(db, run.account_id, run.books_id)
    found: dict[tuple[uuid.UUID, uuid.UUID, date], _Due] = {}
    for fee, kind in rows:
        for day in due_days(kind, run.due_from, run.due_to):
            if fee.valid_from <= day and (fee.valid_to is None or fee.valid_to >= day):
                found[fee.person_id, kind.id, day] = _Due(
                    fee,
                    kind,
                    day,
                    period_around(day, kind.rhythm),
                    free and statuses.honorary(fee.person_id, day),
                )
    return list(found.values())


class _Statuses:
    """Who had left or died on a day, and who was an honorary member."""

    def __init__(self, db: Session, account_id: uuid.UUID) -> None:
        """Reads the statuses that end or found a membership.

        :param db: Database session.
        :param account_id: The club.
        """
        period = RegisterStatusPeriod
        self._rows: dict[uuid.UUID, list[tuple[date | None, date | None, StatusMeaning]]] = (
            defaultdict(list)
        )
        for person_id, start, end, meaning in db.execute(
            select(period.person_id, period.valid_from, period.valid_to, RegisterValue.meaning)
            .join(RegisterValue, RegisterValue.id == period.value_id)
            .where(
                RegisterValue.account_id == account_id,
                RegisterValue.meaning.in_((*GONE, *MEMBER)),
            )
        ).tuples():
            if meaning is not None:
                self._rows[person_id].append((start, end, meaning))

    def _on(self, person_id: uuid.UUID, day: date) -> set[StatusMeaning]:
        """Lists what the statuses of a person mean on a day.

        :param person_id: The person.
        :param day: The day.
        :return: The meanings.
        """
        return {
            meaning
            for start, end, meaning in self._rows.get(person_id, ())
            if (start is None or start <= day) and (end is None or end >= day)
        }

    def gone(self, person_id: uuid.UUID, day: date) -> bool:
        """Tells whether somebody is no member any more.

        :param person_id: The person.
        :param day: The day.
        :return: ``True`` for who left or died and has no other membership; somebody without a
            status counts as a member.
        """
        found = self._on(person_id, day)
        return bool(found & set(GONE)) and not found & set(MEMBER)

    def honorary(self, person_id: uuid.UUID, day: date) -> bool:
        """Tells whether somebody is an honorary member.

        :param person_id: The person.
        :param day: The day.
        :return: Whether a status says so, also beside another one.
        """
        return StatusMeaning.HONORARY in self._on(person_id, day)

    def deceased(self, person_id: uuid.UUID, day: date) -> bool:
        """Tells whether somebody has died.

        :param person_id: The person.
        :param day: The day.
        :return: Whether the status says so.
        """
        return StatusMeaning.DECEASED in self._on(person_id, day)


def _family_order(rows: list[_Due], people: dict[uuid.UUID, RegisterPerson]) -> tuple:
    """Orders the families of a run.

    Of those that belong together only the first one is charged, so the order must not depend on
    the database.

    :param rows: The assignments of a family.
    :param people: People by id.
    :return: Day, then the member number of the payer, the lowest first.
    """
    payer = people[rows[0].payer_id]
    return rows[0].due_on, len(payer.member_number), payer.member_number, str(payer.id)


def _members(rows: list[_Due]) -> set[uuid.UUID]:
    """Lists who belongs to a family.

    :param rows: The assignments of the family.
    :return: Whoever is paid for, and the payer.
    """
    return {each.fee.person_id for each in rows} | {rows[0].payer_id}


def _related(families: list[list[_Due]]) -> Iterator[list[list[_Due]]]:
    """Puts families together that share somebody, directly or over other families.

    :param families: The assignments of each family.
    :return: Groups of families with the same kind and period, each in the order given.
    """
    keys = [
        [(rows[0].kind.id, rows[0].period, person_id) for person_id in _members(rows)]
        for rows in families
    ]
    of_person: dict[tuple[uuid.UUID, Period, uuid.UUID], list[int]] = defaultdict(list)
    for index, found in enumerate(keys):
        for key in found:
            of_person[key].append(index)
    seen: set[int] = set()
    for start in range(len(families)):
        if start in seen:
            continue
        group, waiting = {start}, [start]
        while waiting:
            for key in keys[waiting.pop()]:
                # Taken out, so everybody is looked up once
                new = set(of_person.pop(key, ())) - group
                group |= new
                waiting.extend(new)
        seen |= group
        yield [families[index] for index in sorted(group)]


def _family_items(
    families: list[list[_Due]], people: dict[uuid.UUID, RegisterPerson], charged: _Charged
) -> tuple[list[Item], list[SkippedFee]]:
    """Charges a family fee once for all families that belong together.

    :param families: The same kind and period, one list of assignments per payer; the first one
        that costs something is charged.
    :param people: People by id.
    :param charged: Periods charged already.
    :return: At most one charge, and what the treasurer should look at.
    """
    kind, period = families[0][0].kind, families[0][0].period
    members = set().union(*(_members(rows) for rows in families))
    found = [each for one in members for each in charged.covers(one, kind.id, period)]
    paying = [(rows, amount) for rows in families if (amount := _family_amount(rows))]
    if not paying:
        return [], []
    items = []
    if found:
        # Whoever joined the family of a payer who is charged is covered too
        payers, name = {each.payer_id for each in found}, min(each.payer_name for each in found)
    else:
        rows, amount = paying[0]
        payer = people[rows[0].payer_id]
        payers, name = {payer.id}, display_name(payer)
        items.append(
            Item(
                person=payer,
                title=kind.name,
                kind_id=kind.id,
                period=period,
                due_on=rows[0].due_on,
                amount=amount,
                covers=tuple(sorted(_members(rows))),
            )
        )
    return items, [
        SkippedFee(
            people[each.fee.person_id],
            kind.name,
            each.due_on,
            Skipped.OTHER_FAMILY,
            people[each.payer_id],
            name,
        )
        for rows, _amount in paying
        if rows[0].payer_id not in payers
        for each in rows
    ]


def _family_amount(rows: list[_Due]) -> Decimal:
    """Tells what a family pays.

    :param rows: The assignments of the family.
    :return: The amount of the payer when the kind is assigned to them, else the highest one. An
        honorary member who is free says nothing about the others, unlike a payer whose own
        assignment is free of charge.
    """
    paying = [each for each in rows if not each.honorary or each.fee.exempt]
    own = next((each for each in paying if each.fee.person_id == each.payer_id), None)
    return own.amount if own else max((each.amount for each in paying), default=ZERO)


def _new_items(
    db: Session, run: RegisterFeeRun, people: dict[uuid.UUID, RegisterPerson], statuses: _Statuses
) -> tuple[dict[uuid.UUID, list[Item]], list[SkippedFee]]:
    """Works out the charges a run would make.

    :param db: Database session.
    :param run: The run.
    :param people: People of the club by id.
    :param statuses: Who had left.
    :return: Charges by payer, and the fees left out that somebody should look at.
    """
    found, skipped = _load_due(db, run, statuses), []
    # Whole years, so a period of any length that overlaps is seen
    charged = _Charged(
        db,
        run.account_id,
        run.books_id,
        date(run.due_from.year, 1, 1),
        date(run.due_to.year, 12, 31),
    )
    names = dict(
        db.execute(
            select(RegisterFeeKind.id, RegisterFeeKind.name).where(
                RegisterFeeKind.account_id == run.account_id
            )
        )
        .tuples()
        .all()
    )
    assigned: dict[uuid.UUID, list[RegisterPersonFee]] = defaultdict(list)
    for fee in db.scalars(
        select(RegisterPersonFee).where(RegisterPersonFee.account_id == run.account_id)
    ):
        assigned[fee.person_id].append(fee)
    items: dict[uuid.UUID, list[Item]] = defaultdict(list)
    families: dict[tuple[uuid.UUID, uuid.UUID, date], list[_Due]] = defaultdict(list)
    for each in found:
        person_id, period = each.fee.person_id, each.period
        if statuses.gone(person_id, each.due_on):
            if each.amount and not charged.covers(person_id, each.kind.id, period):
                skipped.append(
                    SkippedFee(
                        people[person_id],
                        each.kind.name,
                        each.due_on,
                        Skipped.LEFT,
                        people[each.payer_id],
                    )
                )
            continue
        if each.kind.family:
            families[each.payer_id, each.kind.id, each.due_on].append(each)
            continue
        if not each.amount or charged.covers(person_id, each.kind.id, period):
            continue
        # A kind that is still assigned was meant to be paid beside this one
        former = [
            names[other]
            for other in charged.others(person_id, each.kind.id, period)
            if not any(
                fee.fee_kind_id == other
                and fee.valid_from <= each.due_on
                and (fee.valid_to is None or fee.valid_to >= each.due_on)
                for fee in assigned[person_id]
            )
        ]
        items[each.payer_id].append(
            Item(
                person=people[person_id],
                title=each.kind.name,
                kind_id=each.kind.id,
                period=period,
                due_on=each.due_on,
                amount=each.amount,
                covers=(person_id,),
                other_kind=", ".join(sorted(former)),
            )
        )
    in_order = sorted(families.values(), key=lambda each: _family_order(each, people))
    for group in _related(in_order):
        made, left_out = _family_items(group, people, charged)
        for each in made:
            assert each.person is not None
            items[each.person.id].append(each)
        skipped.extend(left_out)
    return items, skipped


def _open_items(
    db: Session, run: RegisterFeeRun, people: dict[uuid.UUID, RegisterPerson]
) -> dict[uuid.UUID, list[Item]]:
    """Reads the charges of earlier runs that are to be collected.

    :param db: Database session.
    :param run: The run.
    :param people: People of the club by id.
    :return: Charges by payer; one whose payer was deleted is left out, nobody could be debited.
    """
    kinds = select(RegisterFeeRunKind.fee_kind_id).where(RegisterFeeRunKind.run_id == run.id)
    charge, found = RegisterFeeCharge, defaultdict(list)
    for row in db.scalars(
        select(charge)
        .where(
            charge.account_id == run.account_id,
            # Also those without a kind: a returned debit cost the legal entity that made it
            charge.books_id == run.books_id,
            charge.status == FeeChargeStatus.OPEN,
            charge.to_collect.is_(True),
            charge.payer_person_id.is_not(None),
            charge.due_on <= run.due_to,
            charge.fee_kind_id.is_(None) | charge.fee_kind_id.in_(kinds),
        )
        .execution_options(populate_existing=True)
    ):
        assert row.payer_person_id is not None
        found[row.payer_person_id].append(
            Item(
                person=people.get(row.person_id) if row.person_id else None,
                title=row.title,
                kind_id=row.fee_kind_id,
                period=Period(row.period_from, row.period_to)
                if row.period_from and row.period_to
                else None,
                due_on=row.due_on,
                amount=row.amount,
                charge=row,
            )
        )
    return found


def sequence_of(mandate: MandateFields) -> DebitSequence:
    """Tells whether a mandate was used before.

    :param mandate: A mandate with the day it was signed.
    :return: ``first`` until it was used; days before it was signed belong to the one before.
    """
    signed = mandate.mandate_date
    assert signed is not None
    used = any(
        day is not None and day >= signed
        for day in (mandate.mandate_first_used, mandate.mandate_last_used)
    )
    return DebitSequence.RECURRING if used else DebitSequence.FIRST


def _problems(
    bank: RegisterBankAccount | None,
    mandate: MandateFields | None,
    collect_on: date,
    deceased: bool,
) -> tuple[Problem, ...]:
    """Lists what stands in the way of a direct debit.

    :param bank: Bank data of somebody who pays by direct debit.
    :param mandate: The mandate they gave to the legal entity of the run.
    :param collect_on: Day the money is due.
    :param deceased: Whether the payer has died.
    :return: The problems.
    """
    found = [Problem.PAYER_DECEASED] if deceased else []
    if bank is None or not bank.iban_token:
        found.append(Problem.NO_IBAN)
    elif bank.iban_hint[:2] not in EEA:
        found.append(Problem.IBAN_ABROAD)
    state = mandate_state(mandate, collect_on)
    if (
        mandate is None
        or state == MandateState.NONE
        or not mandate.mandate_reference
        # Signed later than today: it does not hold yet
        or (mandate.mandate_date is not None and mandate.mandate_date > today())
    ):
        found.append(Problem.NO_MANDATE)
    elif state == MandateState.IBAN_CHANGED:
        found.append(Problem.IBAN_CHANGED)
    elif state == MandateState.EXPIRED:
        found.append(Problem.MANDATE_EXPIRED)
    return tuple(found)


def _position(
    payer: RegisterPerson,
    items: list[Item],
    run: RegisterFeeRun,
    bank: RegisterBankAccount | None,
    mandate: MandateFields | None,
    holders: dict[uuid.UUID, RegisterPerson],
    excluded: bool,
    deceased: bool,
) -> Position:
    """Puts what a payer owes into one position.

    :param payer: Who pays.
    :param items: Their charges.
    :param run: The run.
    :param bank: Their bank data.
    :param mandate: The mandate they gave to the legal entity of the run.
    :param holders: People by id, for the holder of the account.
    :param excluded: Whether they were taken out of the run.
    :param deceased: Whether they have died.
    :return: The position.
    """
    # Down to the person, so the fingerprint does not depend on the order of the database
    items.sort(
        key=lambda each: (
            each.due_on,
            each.title,
            str(each.kind_id),
            str(each.person.id if each.person else ""),
            str(each.charge.id if each.charge else ""),
        )
    )
    method = bank.payment_method if bank else PaymentMethod.TRANSFER
    problems: tuple[Problem, ...] = ()
    if method == PaymentMethod.DIRECT_DEBIT:
        problems = _problems(bank, mandate, run.collect_on, deceased)
    elif any(each.charge is not None for each in items):
        problems = (Problem.NO_DIRECT_DEBIT,)
    sequence, holder = None, ""
    if method == PaymentMethod.DIRECT_DEBIT and not problems:
        assert bank is not None and mandate is not None
        sequence = sequence_of(mandate)
        person = holders.get(bank.holder_person_id) if bank.holder_person_id else None
        holder = display_name(person) if person else bank.holder_name or display_name(payer)
    return Position(
        payer=payer,
        items=tuple(items),
        amount=sum((each.amount for each in items), ZERO),
        method=method,
        problems=problems,
        excluded=excluded,
        sequence=sequence,
        holder=holder,
        bank=bank,
        mandate=mandate,
    )


def earliest_collection(on: date | None = None) -> date:
    """Finds the first day a file made on a day can be due.

    :param on: The day, today when left out.
    :return: A bank day.
    """
    return add_bank_days(on or today(), LEAD_BANK_DAYS)


def date_blockers(collect_on: date) -> tuple[Blocker, ...]:
    """Checks the day the bank is to debit.

    :param collect_on: The day.
    :return: What is wrong with it.
    """
    if not is_bank_day(collect_on):
        return (Blocker.NO_BANK_DAY,)
    if collect_on < earliest_collection():
        return (Blocker.COLLECT_TOO_SOON,)
    if collect_on > today() + timedelta(days=MAX_DAYS_AHEAD):
        return (Blocker.COLLECT_TOO_LATE,)
    return ()


def _blockers(
    db: Session, settings: Settings, run: RegisterFeeRun, positions: Iterable[Position]
) -> tuple[Blocker, ...]:
    """Lists what stands in the way of closing a run.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param run: The run.
    :param positions: What it would charge.
    :return: The reasons; what only the file needs is left out when nobody is debited.
    """
    taken = [each for each in positions if not each.excluded]
    if not taken:
        return (Blocker.EMPTY,)
    if not any(each.debited for each in taken):
        return ()
    found = list(date_blockers(run.collect_on))
    club = creditor_of(db, run.account_id, run.books_id)
    if club is None or not club.creditor_id:
        found.append(Blocker.NO_CREDITOR_ID)
    if club is None or not club.iban_token:
        found.append(Blocker.NO_BANK_ACCOUNT)
    if not data_crypto.available(settings):
        found.append(Blocker.DATA_LOCKED)
    return tuple(found)


def _warnings(
    db: Session, run: RegisterFeeRun, positions: Iterable[Position]
) -> tuple[Caution, ...]:
    """Lists what somebody has to confirm before a run is closed.

    A mandate names the creditor it was given to. The bank of the payer may send a debit back when
    another one collects with it, so the first run after such a change asks.

    :param db: Database session.
    :param run: The run.
    :param positions: What it would charge.
    :return: The warnings, none when no mandate was used for another creditor.
    """
    mandates = {
        (each.payer.id, each.mandate.mandate_reference)
        for each in positions
        if each.debited and each.mandate and each.sequence == DebitSequence.RECURRING
    }
    club = creditor_of(db, run.account_id, run.books_id)
    if not mandates or club is None or not club.creditor_id:
        return ()
    debit, last = RegisterFeeDebit, {}
    for payer_id, reference, creditor in db.execute(
        select(debit.payer_person_id, debit.mandate_reference, RegisterFeeRun.creditor_id)
        .join(RegisterFeeRun, RegisterFeeRun.id == debit.run_id)
        .where(
            debit.account_id == run.account_id,
            # Another legal entity has another identifier, and its mandates are others
            RegisterFeeRun.books_id == run.books_id,
            RegisterFeeRun.status == FeeRunStatus.CLOSED,
        )
        .order_by(
            debit.payer_person_id,
            debit.mandate_reference,
            RegisterFeeRun.closed_at.desc(),
            RegisterFeeRun.collect_on.desc(),
        )
        .distinct(debit.payer_person_id, debit.mandate_reference)
    ).tuples():
        last[payer_id, reference] = creditor
    changed = any(last.get(each, club.creditor_id) != club.creditor_id for each in mandates)
    return (Caution.CREDITOR_ID_CHANGED,) if changed else ()


def _fingerprint(
    run: RegisterFeeRun, positions: Iterable[Position], club: CreditorFields | None, holder: str
) -> str:
    """Hashes everything that decides who pays what, when and to whom.

    :param run: The run.
    :param positions: Its positions.
    :param club: Creditor data of the legal entity.
    :param holder: Holder of its account.
    :return: Hexadecimal digits; the tokens of the IBANs are hashed, never readable.
    """
    parts: list[object] = [
        run.id,
        run.collect_on,
        # No row counts like an empty one: closing locks the row and creates it for that
        (club.creditor_id, club.iban_token, holder) if club else ("", "", holder),
    ]
    for each in positions:
        bank, mandate = (each.bank, each.mandate) if each.debited else (None, None)
        parts.append(
            (
                each.payer.id,
                each.excluded,
                each.sequence,
                each.holder,
                (bank.iban_token, mandate.mandate_reference, mandate.mandate_date)
                if bank and mandate
                else None,
                [
                    (
                        item.charge.id if item.charge else None,
                        item.person.id if item.person else None,
                        item.title,
                        item.kind_id,
                        item.period,
                        item.due_on,
                        f"{item.amount:.2f}",
                        item.covers,
                    )
                    for item in each.items
                ],
            )
        )
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def build(db: Session, settings: Settings, run: RegisterFeeRun) -> Preview:
    """Works out what a draft would charge and collect now.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param run: A draft.
    :return: The preview.
    :raises ValueError: For a run that is closed; its charges and debits are written down.
    """
    if run.status != FeeRunStatus.DRAFT:
        raise ValueError("a closed run has no preview")
    # Read anew: after waiting for a lock the session may still hold what was there before
    fresh = {"populate_existing": True}
    people = {
        each.id: each
        for each in db.scalars(
            select(RegisterPerson).where(RegisterPerson.account_id == run.account_id)
        )
    }
    banks = {
        each.person_id: each
        for each in db.scalars(
            select(RegisterBankAccount).where(RegisterBankAccount.account_id == run.account_id),
            execution_options=fresh,
        )
    }
    mandates = mandates_for(db, run.account_id, run.books_id, fresh=True)
    excluded = set(
        db.scalars(
            select(RegisterFeeRunExclusion.person_id).where(
                RegisterFeeRunExclusion.run_id == run.id
            )
        )
    )
    statuses = _Statuses(db, run.account_id)
    items, skipped = _new_items(db, run, people, statuses)
    for payer_id, rows in _open_items(db, run, people).items():
        items[payer_id].extend(rows)
    positions = tuple(
        sorted(
            (
                _position(
                    people[payer_id],
                    rows,
                    run,
                    banks.get(payer_id),
                    mandates.get(payer_id),
                    people,
                    payer_id in excluded,
                    statuses.deceased(payer_id, today()),
                )
                for payer_id, rows in items.items()
                if rows
            ),
            key=lambda each: (each.payer.last_name, each.payer.first_name, str(each.payer.id)),
        )
    )
    skipped.sort(key=lambda each: (each.person.last_name, each.person.first_name, each.due_on))
    return Preview(
        positions=positions,
        skipped=tuple(skipped),
        blockers=_blockers(db, settings, run, positions),
        warnings=_warnings(db, run, positions),
        fingerprint=_fingerprint(
            run,
            positions,
            creditor_of(db, run.account_id, run.books_id),
            creditor_name(db, run.account_id, run.books_id),
        ),
    )
