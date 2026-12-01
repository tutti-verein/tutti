# SPDX-License-Identifier: AGPL-3.0-or-later
"""Issuing and taking back several items in one go (#219): the scan page and the batch API.

At an issue date the keeper scans label after label and confirms once. The scanned text is an
inventory number or the address of a QR code (``links.scanned_item``), ``find_scanned`` turns it
into an item and says right away why it cannot be added. ``issue_batch`` and ``return_batch``
then write one loan per item through the loans of the core, all or nothing: the caller rolls back
when one item fails, so a batch never goes out half. With ``with_parts`` the parts of a set go
along with their main item (#211); a part scanned as well is not issued twice.

Taking back records the state per item on the loan. Who may also change the item (permission
``inventar.schreiben`` and, for a shared item, a grant at the level "write") gives the item that
condition as well, like a stocktaking does for what it saw.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.loans.kinds import LoanKind
from tutti.loans.service import (
    LoanError,
    issue_companions,
    issue_loan,
    return_companions,
    return_loan,
)
from tutti.models import InventoryItem, ItemCondition, Loan
from tutti.modules.inventar.access import ISSUE, WRITE
from tutti.modules.inventar.links import scanned_item
from tutti.modules.inventar.loans import check_item, label_of, open_item_loans
from tutti.modules.inventar.service import CONDITION_LABELS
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

UNKNOWN = "Kein Gegenstand mit dieser Nummer oder diesem QR-Code."
SEVERAL = "Mehrere Gruppen haben einen Gegenstand mit dieser Nummer, bitte den QR-Code scannen."
ALREADY_LISTED = "Steht schon in der Liste."
ALREADY_ISSUED = "Ist schon ausgegeben."
NOT_ISSUED_HERE = "Ist nicht von eurer Gruppe ausgegeben."
NO_ISSUE_RIGHT = "Diesen Gegenstand darfst du nicht ausgeben."
TOO_MANY = f"Höchstens {MAX_BATCH} Gegenstände auf einmal."
NOT_WITH_SET = "Ging nicht mit seinem Satz aus."


@dataclass(frozen=True)
class Problem:
    """Why one item of a batch cannot be issued or taken back.

    :param item_id: The item.
    :param label: Inventory number and name, for the message.
    :param error: German reason.
    """

    item_id: uuid.UUID
    label: str
    error: str


@dataclass(frozen=True)
class ReturnLine:
    """One item to take back, with what was seen.

    :param item_id: The item.
    :param condition: State at the return, ``None`` to leave it open.
    :param note: Free text for the loan, e.g. a missing part.
    """

    item_id: uuid.UUID
    condition: ItemCondition | None = None
    note: str | None = None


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
    problems: list[Problem] = field(default_factory=list)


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
            return None, UNKNOWN
        if len(by_number) > 1 and by_number[0].shared:
            return None, SEVERAL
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
        return NO_ISSUE_RIGHT
    loan = open_item_loans(db, [visible.item.id]).get(visible.item.id)
    if mode == RETURN_MODE:
        return None if loan is not None and loan.group_id == ctx.group.id else NOT_ISSUED_HERE
    if loan is not None:
        return ALREADY_ISSUED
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
            result.problems.append(Problem(item_id, "", UNKNOWN))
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
    :param condition: State at issue, for every item.
    :param note: Free text for every loan.
    :param with_parts: Issue the parts of sets along with their main items.
    :return: Loans, parts, skipped parts and problems.
    """
    result = BatchResult()
    if len(item_ids) > MAX_BATCH:
        result.problems.append(Problem(item_ids[MAX_BATCH], "", TOO_MANY))
        return result
    items = _ordered(db, ctx, item_ids, result)
    along = _with_main_item(items) if with_parts else set()
    for visible in items:
        reason = problem_of(db, ctx, visible, ISSUE_MODE)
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
                    )
            except LoanError as error:
                reason = str(error)
            else:
                result.loans.append(loan)
        if reason is not None:
            result.problems.append(Problem(visible.item.id, label_of(visible.item), reason))
    if with_parts and not result.problems:
        for loan in result.loans:
            parts, skipped = issue_companions(db, ctx, kind, loan)
            result.parts.extend(parts)
            result.skipped.extend(skipped)
        gone_out = {loan.object_id for loan in result.parts}
        for visible in items:
            if visible.item.id in along and visible.item.id not in gone_out:
                result.problems.append(
                    Problem(visible.item.id, label_of(visible.item), NOT_WITH_SET)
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
    """
    result = BatchResult()
    if len(lines) > MAX_BATCH:
        result.problems.append(Problem(lines[MAX_BATCH].item_id, "", TOO_MANY))
        return result
    by_id = {line.item_id: line for line in lines}
    items = _ordered(db, ctx, [line.item_id for line in lines], result)
    loans = _locked(db, open_item_loans(db, [visible.item.id for visible in items]))
    for visible in items:
        line = by_id[visible.item.id]
        reason = problem_of(db, ctx, visible, RETURN_MODE)
        if reason is None and visible.item.id not in loans:
            reason = NOT_ISSUED_HERE
        if reason is None:
            loan = loans[visible.item.id]
            try:
                with db.begin_nested():
                    return_loan(
                        db,
                        ctx,
                        loan,
                        returned_on=returned_on,
                        condition=CONDITION_LABELS[line.condition] if line.condition else None,
                        note=line.note,
                    )
            except LoanError as error:
                reason = str(error)
            else:
                result.loans.append(loan)
                _note_condition(ctx, visible, line.condition)
        if reason is not None:
            result.problems.append(Problem(visible.item.id, label_of(visible.item), reason))
    if with_parts and not result.problems:
        for loan in list(result.loans):
            result.parts.extend(return_companions(db, ctx, kind, loan))
    return result


def _locked(db: Session, loans: dict[uuid.UUID, Loan]) -> dict[uuid.UUID, Loan]:
    """Locks the open loans of a return, so two returns at once cannot both pass.

    Locked in the order of their ids, so two batches with the same scanned items wait for each
    other instead of deadlocking; the parts taken back afterwards (``return_companions``) are
    locked one by one, two batches with crossing sets can still deadlock and one of them fails. A
    loan returned in the meantime drops out (``problem_of`` reads the current state afterwards).

    :param db: Database session.
    :param loans: Open loans per item id.
    :return: The loans still open, per item id, read again under the lock.
    """
    if not loans:
        return {}
    locked = db.scalars(
        select(Loan)
        .where(Loan.id.in_([loan.id for loan in loans.values()]), Loan.returned_on.is_(None))
        .order_by(Loan.id)
        .with_for_update()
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
