# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and taking back several items in one go (#219): the scan page and the batch API.

At an issue date the keeper scans label after label and confirms once. The scanned text is an
inventory number or the address of a QR code (``links.scanned_item``), ``find_scanned`` turns it
into an item and says right away why it cannot be added. ``issue_batch`` and ``return_batch``
then write one loan per item through the loans of the core, all or nothing: the caller rolls back
when one item fails, so a batch never goes out half. With ``with_parts`` the parts of a set go
along with their main item (#211); a part scanned as well is not issued twice.

An item a project reserved for the period (#453) is a problem like any other, unless the keeper
confirms to override it (``override_reservation``, only for who may).

A stock (#483) goes out with a quantity per line, at most its free units; it comes back by scan
only while this group has one open loan of it, with all units or the quantity of the line (several
recipients are taken back one by one in the list of loans).

Taking back records the state per item on the loan. Who may also change the item (permission
``inventar.schreiben`` and, for a shared item, a grant at the level "write") gives the item that
condition as well, like a stocktaking does for what it saw.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import N_, _
from tutti.loans.kinds import LoanKind
from tutti.loans.many import SkippedLine
from tutti.loans.reservations import ReservedError
from tutti.loans.service import (
    LoanError,
    check_issue_days,
    check_return_day,
    issue_companions,
    issue_loan,
    lock_returning,
    return_companions,
    return_loan,
)
from tutti.models import InventoryItem, ItemCondition, Loan
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.events import lock_items
from tutti.modules.inventar.links import scanned_item
from tutti.modules.inventar.loans import check_item, free_of, item_stocks, label_of, open_item_loans
from tutti.modules.inventar.sharing import (
    VisibleItem,
    allowed_permissions,
    items_by_id,
    items_by_number,
)

# One batch is one issue date, not the whole inventory; the API refuses longer lists
MAX_BATCH = 200

ISSUE_MODE = "issue"
RETURN_MODE = "return"
MODES = (ISSUE_MODE, RETURN_MODE)

UNKNOWN = N_("Kein Gegenstand mit dieser Nummer oder diesem QR-Code.")
SEVERAL = N_("Mehrere Gruppen haben einen Gegenstand mit dieser Nummer, bitte den QR-Code scannen.")
ALREADY_LISTED = N_("Steht schon in der Liste.")
ALREADY_ISSUED = N_("Ist schon ausgegeben.")
NOT_ISSUED_HERE = N_("Ist nicht von eurer Gruppe ausgegeben.")
NO_ISSUE_RIGHT = N_("Diesen Gegenstand darfst du nicht ausgeben.")
TOO_MANY = N_("Höchstens {limit} Gegenstände auf einmal.")
ALL_UNITS_OUT = N_("Alle Einheiten sind schon ausgegeben.")
SEVERAL_OUT = N_(
    "Ist an mehrere Empfänger ausgegeben, bitte unter „Ausleihe“ einzeln zurücknehmen."
)
NOT_WITH_SET = N_("Ging nicht mit seinem Satz aus.")


def too_many() -> str:
    """Names the limit of a batch.

    :return: The reason in the language of the request.
    """
    return _(TOO_MANY).format(limit=MAX_BATCH)


@dataclass(frozen=True)
class ReturnLine:
    """One item to take back, with what was seen.

    :param item_id: The item.
    :param condition: State at the return, ``None`` to leave it open.
    :param note: Free text for the loan, e.g. a missing part.
    :param quantity: Units of a stock that come back, ``None`` for all (#483).
    """

    item_id: uuid.UUID
    condition: ItemCondition | None = None
    note: str | None = None
    quantity: int | None = None


@dataclass
class BatchResult:
    """What a batch did, or why it cannot be done.

    :param loans: Loans of the scanned items, in the order of the batch.
    :param parts: Loans of parts that went out or came back with their main item.
    :param skipped: Parts that could not go out, each with the German reason.
    :param problems: Items that failed; when not empty, the caller rolls back.
    """

    loans: list[Loan] = field(default_factory=list)
    parts: list[Loan] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    problems: list[SkippedLine] = field(default_factory=list)


def find_scanned(
    db: Session, ctx: GroupContext, text: str, mode: str
) -> tuple[VisibleItem | None, str | None]:
    """Finds the item of a scanned or typed text and checks that it fits the mode.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param text: Inventory number, address of a QR code or the code alone.
    :param mode: ``issue`` or ``return``.
    :return: The item and ``None``, or ``None`` and the German reason why it cannot be added;
        an item that does not fit the mode comes with the reason as well.
    """
    wanted = text.strip()
    found = scanned_item(db, ctx.group, wanted)
    if found is None:
        by_number = items_by_number(db, ctx.group, wanted) if 0 < len(wanted) <= 32 else []
        if not by_number:
            return None, _(UNKNOWN)
        if len(by_number) > 1 and by_number[0].shared:
            return None, _(SEVERAL)
        found = by_number[0]
    return found, problem_of(db, ctx, found, mode)


def problem_of(db: Session, ctx: GroupContext, visible: VisibleItem, mode: str) -> str | None:
    """Tells why an item cannot be issued or taken back here right now.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param mode: ``issue`` or ``return``.
    :return: German reason, ``None`` when it fits.
    """
    if ISSUE not in allowed_permissions(visible, ctx.permissions):
        return _(NO_ISSUE_RIGHT)
    loans = open_item_loans(db, [visible.item.id]).get(visible.item.id, [])
    if mode == RETURN_MODE:
        own = [loan for loan in loans if loan.group_id == ctx.group.id]
        if not own:
            return _(NOT_ISSUED_HERE)
        return _(SEVERAL_OUT) if len(own) > 1 else None
    if visible.item.quantity != 1:
        if free_of(visible.item, loans) == 0:
            return _(ALL_UNITS_OUT)
    elif loans:
        return _(ALREADY_ISSUED)
    return check_item(db, ctx.group.id, visible.item.id)


def _ordered(
    db: Session, ctx: GroupContext, item_ids: Sequence[uuid.UUID], result: BatchResult
) -> list[VisibleItem]:
    """Loads the items of a batch as the group sees them, each once, in the given order.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param item_ids: Ids of the batch.
    :param result: Collects ids the group does not see as problems.
    :return: The items the group sees.
    """
    ids = list(dict.fromkeys(item_ids))
    seen = items_by_id(db, ctx.group, ids)
    for item_id in ids:
        if item_id not in seen:
            result.problems.append(SkippedLine(item_id, "", _(UNKNOWN)))
    return [seen[item_id] for item_id in ids if item_id in seen]


def _with_main_item(items: Sequence[VisibleItem]) -> set[uuid.UUID]:
    """Finds the parts in a batch whose main item is in the batch as well.

    :param items: Items of the batch.
    :return: Ids of those parts; they go out and come back with their main item.
    """
    ids = {visible.item.id for visible in items}
    return {
        visible.item.id
        for visible in items
        if visible.item.parent_id is not None and visible.item.parent_id in ids
    }


def issue_batch(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    item_ids: Sequence[uuid.UUID],
    *,
    recipient: str,
    contact: str | None = None,
    issued_on: date | None = None,
    due_on: date | None = None,
    condition: str | None = None,
    note: str | None = None,
    with_parts: bool = False,
    quantities: Mapping[uuid.UUID, int] | None = None,
    override_reservation: bool = False,
) -> BatchResult:
    """Issues several items to one recipient, one loan each.

    :param db: Database session; the caller commits, or rolls back when there are problems.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param kind: Loan kind of items (``loan_kind_for``).
    :param item_ids: Items, in the order they were scanned.
    :param recipient: Name of the recipient, a member or free text.
    :param contact: How to reach a recipient without account.
    :param issued_on: Day of issue, today by default.
    :param due_on: Planned return, optional.
    :param condition: State at issue for every item, key or German label of a condition.
    :param note: Free text for every loan.
    :param with_parts: Issue the parts of sets along with their main items.
    :param quantities: Units per item for stocks (#483); an item missing goes out with 1.
    :param override_reservation: Issue items reserved by a project too (#453), for users who may;
        otherwise such an item is a problem naming project and period.
    :return: Loans, parts, skipped parts and problems.
    :raises LoanError: With the field, for an issue in the future or a year out of range; these
        days hold for the whole batch.
    """
    check_issue_days(issued_on, due_on)
    result = BatchResult()
    quantities = quantities or {}
    if len(item_ids) > MAX_BATCH:
        result.problems.append(SkippedLine(item_ids[MAX_BATCH], "", too_many()))
        return result
    items = _ordered(db, ctx, item_ids, result)
    if items:
        # Lock the items up front in the order of their ids (``item_stocks``), so two scans of
        # the same stocks in another order cannot deadlock
        item_stocks(db, [visible.item.id for visible in items], True)
    along = _with_main_item(items) if with_parts else set()
    for visible in items:
        reason = problem_of(db, ctx, visible, ISSUE_MODE)
        reserved = False
        refused = "object_id"
        # A part going out with its main item is only checked here; it was sent, so it must go
        if reason is None and visible.item.id not in along:
            try:
                with db.begin_nested():
                    loan = issue_loan(
                        db,
                        ctx,
                        kind,
                        visible.item.id,
                        recipient=recipient,
                        contact=contact,
                        issued_on=issued_on,
                        due_on=due_on,
                        condition=condition,
                        note=note,
                        quantity=quantities.get(visible.item.id, 1),
                        override_reservation=override_reservation,
                    )
            except ReservedError as error:
                reason, reserved = str(error), error.may_override
            except LoanError as error:
                reason, refused = str(error), error.field or refused
            else:
                result.loans.append(loan)
        if reason is not None:
            result.problems.append(
                SkippedLine(visible.item.id, label_of(visible.item), reason, reserved, refused)
            )
    if with_parts and not result.problems:
        for loan in result.loans:
            parts, skipped = issue_companions(
                db, ctx, kind, loan, override_reservation=override_reservation
            )
            result.parts.extend(parts)
            result.skipped.extend(skipped)
        gone_out = {loan.object_id for loan in result.parts}
        for visible in items:
            if visible.item.id in along and visible.item.id not in gone_out:
                result.problems.append(
                    SkippedLine(visible.item.id, label_of(visible.item), _(NOT_WITH_SET))
                )
    return result


def return_batch(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    lines: Sequence[ReturnLine],
    *,
    returned_on: date | None = None,
    with_parts: bool = False,
) -> BatchResult:
    """Takes several items back, each with the state seen.

    Every scanned item comes back with its own state; afterwards the parts still out with the
    same recipient follow their main item (``return_companions``).

    :param db: Database session; the caller commits, or rolls back when there are problems.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param kind: Loan kind of items.
    :param lines: Items with state and note, in the order they were scanned.
    :param returned_on: Day of return, today by default.
    :param with_parts: Take back the parts of sets along with their main items.
    :return: Loans, parts and problems.
    :raises LoanError: With the field, for a return in the future.
    """
    check_return_day(returned_on)
    result = BatchResult()
    if len(lines) > MAX_BATCH:
        result.problems.append(SkippedLine(lines[MAX_BATCH].item_id, "", too_many()))
        return result
    by_id = {line.item_id: line for line in lines}
    items = _ordered(db, ctx, [line.item_id for line in lines], result)
    found = open_item_loans(db, [visible.item.id for visible in items])
    # Only items this group issued once: a stock out to several recipients is a problem below
    once = {
        item_id: own[0]
        for item_id, item_loans in found.items()
        if len(own := [loan for loan in item_loans if loan.group_id == ctx.group.id]) == 1
    }
    lock_returning(db, ctx, kind, once.values(), with_companions=with_parts)
    loans = _still_open(db, once)
    # After the loans the groups of all items in one go: one return after the other would lock
    # them in whatever order the items were scanned (#1259)
    lock_items(db, loans)
    for visible in items:
        line = by_id[visible.item.id]
        reason = problem_of(db, ctx, visible, RETURN_MODE)
        refused = "object_id"
        if reason is None and visible.item.id not in loans:
            reason = _(NOT_ISSUED_HERE)
        if reason is None:
            loan = loans[visible.item.id]
            try:
                with db.begin_nested():
                    back = return_loan(
                        db,
                        ctx,
                        loan,
                        returned_on=returned_on,
                        condition=line.condition,
                        note=line.note,
                        quantity=line.quantity,
                    )
            except LoanError as error:
                reason, refused = str(error), error.field or refused
            else:
                # The returned part, after a partial return of a stock not the loan still open
                result.loans.append(back)
                _note_condition(ctx, visible, line.condition)
        if reason is not None:
            result.problems.append(
                SkippedLine(visible.item.id, label_of(visible.item), reason, field=refused)
            )
    if with_parts and not result.problems:
        for loan in list(result.loans):
            result.parts.extend(return_companions(db, ctx, kind, loan))
    return result


def _still_open(db: Session, loans: dict[uuid.UUID, Loan]) -> dict[uuid.UUID, Loan]:
    """Reads the loans of a return again under their lock, so two returns cannot both pass.

    A loan returned in the meantime drops out (``problem_of`` reads the current state afterwards).

    :param db: Database session with the loans locked (``lock_returning``).
    :param loans: Open loans per item id.
    :return: The loans still open, per item id, read again under the lock.
    """
    if not loans:
        return {}
    locked = db.scalars(
        select(Loan)
        .where(Loan.id.in_([loan.id for loan in loans.values()]), Loan.returned_on.is_(None))
        .execution_options(populate_existing=True)
    ).all()
    return {loan.object_id: loan for loan in locked}


def _note_condition(
    ctx: GroupContext, visible: VisibleItem, condition: ItemCondition | None
) -> None:
    """Gives an item the state seen at its return, for those who may change the item.

    :param ctx: Group context of the request.
    :param visible: The item as the group sees it.
    :param condition: State seen, ``None`` leaves the item as it is.
    """
    item: InventoryItem = visible.item
    if condition is not None and WRITE in allowed_permissions(visible, ctx.permissions):
        item.condition = condition
