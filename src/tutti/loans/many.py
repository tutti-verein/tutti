# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing several objects of one kind at once, without a scanner (#435).

The keeper picks objects from a list or by search, enters recipient, dates and note once and
keeps the state per object. Every object still gets a loan of its own through ``issue_loan``, so
it comes back on its own. All loans share kind, recipient, day and the person who issued them, so
``slip.same_handover`` sees one handover and prints them on one slip.

Unlike the issue by scan (#219, ``modules/inventar/batch.py``), which is all or nothing, an
object that cannot go out here (lent already, retired, no grant, not found) is skipped and named,
the others still go, as with the parts of a set (``issue_companions``). Only the shared data
(recipient, dates) fail the whole issue, before anything is written. With ``with_parts`` the
parts of a set go along with their main object; a part chosen as well goes with it once, with the
state entered for it, and on its own when its main object stays. A stock (#483) goes out with the
quantity of its row, at most its free units; ``free_by_object`` tells the page how many are free.

The core keeps this apart from ``service.py``: the step builds on ``issue_loan`` and needs
nothing else of it.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import N_, _
from tutti.loans.kinds import LoanKind, LoanObject, Stock
from tutti.loans.reservations import ReservedError
from tutti.loans.service import (
    ALL_OUT,
    ALREADY_LENT,
    LoanError,
    _check_dates,
    _clean,
    check_issue_days,
    chosen_recipient,
    companions_of,
    issue_loan,
    issued_quantities,
)
from tutti.models import Loan

# One issue is one handover, not the whole archive; pages and API refuse longer lists
MAX_MANY = 200
# Most search results the page offers at once
SEARCH_LIMIT = 20

# Messages are marked with ``N_`` and translated where they are used; ``{max}`` and ``{done}``
# are filled after translating (``_(TOO_MANY).format(max=MAX_MANY)``)
TOO_MANY = N_("Höchstens {max} Objekte auf einmal.")
NOTHING_CHOSEN = N_("Bitte mindestens ein Objekt wählen.")
# No object of the list could go out; pages and API refuse the whole issue then
NOTHING_ISSUED = N_("Nichts {done}, bei keinem Objekt geht es.")
# Same words for an id that does not exist and one of another group, so nothing leaks
NOT_FOUND = N_("Nicht gefunden.")
NOT_FOUND_LABEL = N_("Unbekanntes Objekt")


class SharedDataError(LoanError):
    """Wrong shared data of an issue, with the form field it belongs to.

    :param message: German message.
    :param field: Field of the request: ``recipient``, ``membership_id``, ``contact``,
        ``issued_on`` or ``due_on``.
    """

    def __init__(self, message: str, field: str) -> None:
        """Keeps the message and the field.

        :param message: German message.
        :param field: Field of the request.
        """
        super().__init__(message, field)


def at_field[T](field: str, check: Callable[[], T]) -> T:
    """Runs a check or reading of the shared data and names the field when it fails.

    :param field: Field of the page.
    :param check: The check; raises ``LoanError``.
    :return: What the check returns.
    :raises SharedDataError: When the check fails; a field the error names itself wins.
    """
    try:
        return check()
    except LoanError as error:
        raise SharedDataError(str(error), error.field or field) from error


@dataclass(frozen=True)
class IssueLine:
    """One object to issue, with its own state.

    :param object_id: The object.
    :param condition: State at issue, key or German label of a condition (``tutti.conditions``),
        ``None`` when nothing was entered; an unknown one skips the object.
    :param quantity: Units of a stock to issue; a single object takes only 1.
    """

    object_id: uuid.UUID
    condition: str | None = None
    quantity: int = 1


@dataclass(frozen=True)
class SkippedLine:
    """An object that did not go out, and why.

    :param object_id: The object, as sent.
    :param label: How it is shown; ``NOT_FOUND_LABEL`` for one the group does not see.
    :param reason: German reason.
    :param reserved: Whether a reservation (#453) kept it back that the user may override; the
        page then offers to issue anyway.
    :param field: Field of its line that is refused, ``object_id`` for the object itself.
    """

    object_id: uuid.UUID
    label: str
    reason: str
    reserved: bool = False
    field: str = "object_id"


@dataclass
class ManyResult:
    """What an issue of several objects did.

    :param loans: Loans of the objects chosen, in their order; a chosen part that went with its
        main object is here too, right after it.
    :param parts: Loans of parts that were not chosen and went along with their main object.
    :param skipped: Objects that did not go out, chosen ones and parts, each with the reason.
    """

    loans: list[Loan] = field(default_factory=list)
    parts: list[Loan] = field(default_factory=list)
    skipped: list[SkippedLine] = field(default_factory=list)


@dataclass(frozen=True)
class FreeStock:
    """Units of a stock that can still go out, for the field "Menge" of a row (#483).

    :param free: Units not out with any group.
    :param total: All units of the stock.
    :param unit: Its unit, e.g. "Stück".
    """

    free: int
    total: int
    unit: str


def free_by_object(
    db: Session, kind: LoanKind, object_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, FreeStock]:
    """Tells for every stock among the objects how many of its units are free, unlocked.

    :param db: Database session.
    :param kind: Kind of the objects.
    :param object_ids: Objects the group sees.
    :return: Free units by id, only for stocks; empty for kinds without stocks.
    """
    if not object_ids or kind.stocks is None:
        return {}
    stocks: dict[uuid.UUID, Stock] = dict(kind.stocks(db, list(object_ids), False))
    out = issued_quantities(db, kind.key, list(stocks))
    return {
        object_id: FreeStock(
            max(stock.quantity - out.get(object_id, 0), 0), stock.quantity, stock.unit
        )
        for object_id, stock in stocks.items()
    }


def blocked_reasons(
    db: Session, ctx: GroupContext, kind: LoanKind, object_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Tells in advance which objects will be skipped, for the rows of the page.

    The ids must be objects the group sees (``describe``); for those the open loans of any group
    count, as in the lists of a shared item. A stock is blocked only when no unit is free.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the objects.
    :param object_ids: Objects the group sees.
    :return: German reason by id, only for objects that cannot go out now.
    """
    if not object_ids:
        return {}
    stocks = free_by_object(db, kind, object_ids)
    lent = set(
        db.scalars(
            select(Loan.object_id).where(
                Loan.kind == kind.key,
                Loan.object_id.in_([i for i in object_ids if i not in stocks]),
                Loan.returned_on.is_(None),
            )
        )
    )
    reasons: dict[uuid.UUID, str] = {}
    for object_id in object_ids:
        if object_id in stocks and stocks[object_id].free <= 0:
            reasons[object_id] = _(ALL_OUT).format(done=kind.done)
        elif object_id in lent:
            reasons[object_id] = _(ALREADY_LENT).format(done=kind.done)
        elif kind.check is not None and (refused := kind.check(db, ctx.group.id, object_id)):
            reasons[object_id] = refused
    return reasons


def search_objects(
    db: Session, ctx: GroupContext, kind: LoanKind, text: str, limit: int = SEARCH_LIMIT
) -> Mapping[uuid.UUID, LoanObject]:
    """Finds objects of the group by a typed text, for adding them to the list.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the objects.
    :param text: Typed text; empty finds nothing.
    :param limit: Most results.
    :return: How each found object is shown, best first; empty for kinds without a search.
    """
    wanted = text.strip()
    if not wanted or kind.search is None:
        return {}
    return kind.search(db, ctx.group.id, wanted, limit)


def _along(
    db: Session, ctx: GroupContext, kind: LoanKind, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, LoanObject]]:
    """Finds the companions of every chosen object.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the objects.
    :param ids: Chosen objects.
    :return: Companions by main object, only for objects that have some.
    """
    found: dict[uuid.UUID, dict[uuid.UUID, LoanObject]] = {}
    for object_id in ids:
        companions = dict(companions_of(db, ctx, kind, object_id))
        if companions:
            found[object_id] = companions
    return found


def issue_many(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    lines: Sequence[IssueLine],
    *,
    recipient: str | None,
    membership_id: uuid.UUID | None = None,
    contact: str | None = None,
    issued_on: date | None = None,
    due_on: date | None = None,
    note: str | None = None,
    with_parts: bool = False,
    override_reservation: bool = False,
) -> ManyResult:
    """Issues several objects of one kind to one recipient, one loan each, as far as possible.

    :param db: Database session; the caller commits. Each object goes out in a savepoint of its
        own, so a refused one leaves the others as they are.
    :param ctx: Group context; the kind was checked with ``loan_kind_for``.
    :param kind: Kind of the objects.
    :param lines: Objects with their state and quantity, in the order to issue them; an object
        sent twice counts once, with its first state and quantity. Parts that go along with
        their main object always take one unit.
    :param recipient: Name of the recipient, a member or free text; ignored with a membership.
    :param membership_id: The member who gets everything, chosen on the page of a person.
    :param contact: How to reach a recipient without account.
    :param issued_on: Day of issue, today by default.
    :param due_on: Planned return, optional.
    :param note: Free text for every loan.
    :param with_parts: Issue the parts of sets along with their main objects.
    :param override_reservation: Issue reserved objects too (#453), for users who may.
    :return: Loans, parts and skipped objects; no loan at all is for the caller to refuse.
    :raises LoanError: Without objects or with more than ``MAX_MANY``; ``SharedDataError`` with
        the field without a recipient, for a membership of another group, a contact too long or
        wrong dates. Nothing is written then.
    """
    if not lines:
        raise LoanError(_(NOTHING_CHOSEN), "items")
    if len(lines) > MAX_MANY:
        raise LoanError(_(TOO_MANY).format(max=MAX_MANY), "items")
    # The shared data first: a mistake there is one for the form, not one per object
    at_field("recipient", lambda: chosen_recipient(db, ctx.group, recipient, membership_id))
    at_field("contact", lambda: _clean(contact, N_("Der Kontakt"), "contact"))
    day = issued_on or today()
    at_field("due_on", lambda: check_issue_days(day, due_on))
    at_field("due_on", lambda: _check_dates(day, due_on))
    conditions: dict[uuid.UUID, str | None] = {}
    quantities: dict[uuid.UUID, int] = {}
    for line in lines:
        if line.object_id not in conditions:
            conditions[line.object_id] = line.condition
            quantities[line.object_id] = line.quantity
    ids = list(conditions)
    shown = kind.describe(db, ctx.group.id, ids)
    result = ManyResult()
    for object_id in ids:
        if object_id not in shown:
            result.skipped.append(SkippedLine(object_id, _(NOT_FOUND_LABEL), _(NOT_FOUND)))
    known = [object_id for object_id in ids if object_id in shown]
    sets = _along(db, ctx, kind, known) if with_parts else {}
    if kind.stocks is not None and known:
        # Lock every chosen object up front in the order of the ids: each line locks its own row
        # again, and two handovers of the same stocks in another order would deadlock otherwise
        kind.stocks(db, known, True)
    # Chosen parts whose main object is chosen too go out with it, once
    with_main = {part for parts in sets.values() for part in parts if part in shown}
    done: set[uuid.UUID] = set()

    def issue(
        object_id: uuid.UUID, label: str, condition: str | None, quantity: int = 1
    ) -> Loan | None:
        """Issues one object in a savepoint and notes it as skipped when refused.

        :param object_id: The object.
        :param label: How it is shown, for the message.
        :param condition: Its state at issue.
        :param quantity: Units of a stock.
        :return: The loan, ``None`` when it was skipped.
        """
        done.add(object_id)
        try:
            with db.begin_nested():
                return issue_loan(
                    db,
                    ctx,
                    kind,
                    object_id,
                    recipient=recipient or "",
                    membership_id=membership_id,
                    contact=contact,
                    issued_on=day,
                    due_on=due_on,
                    condition=condition,
                    note=note,
                    quantity=quantity,
                    override_reservation=override_reservation,
                )
        except ReservedError as error:
            result.skipped.append(
                SkippedLine(object_id, label, str(error), reserved=error.may_override)
            )
            return None
        except LoanError as error:
            result.skipped.append(
                SkippedLine(object_id, label, str(error), field=error.field or "object_id")
            )
            return None

    for object_id in known:
        if object_id in with_main or object_id in done:
            continue
        loan = issue(
            object_id, shown[object_id].label, conditions[object_id], quantities[object_id]
        )
        if loan is None:
            continue
        result.loans.append(loan)
        for part_id, part in sets.get(object_id, {}).items():
            if part_id in done:
                continue
            chosen = part_id in with_main
            part_loan = issue(part_id, part.label, conditions.get(part_id) if chosen else None)
            if part_loan is not None:
                (result.loans if chosen else result.parts).append(part_loan)
    # A chosen part whose main object stayed goes out on its own; it can, as in the usual form
    for object_id in known:
        if object_id not in done:
            loan = issue(
                object_id, shown[object_id].label, conditions[object_id], quantities[object_id]
            )
            if loan is not None:
                result.loans.append(loan)
    return result
