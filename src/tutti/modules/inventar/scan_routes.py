# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web page "Ausgabe per Scan" below ``/g/{slug}/inventory/scan`` (#219).

At an issue date the keeper picks the recipient, scans label after label with the camera of the
phone or a hand scanner, sees the list grow and confirms once; taking back works the same way,
with the state seen per item. The page keeps no state on the server: the scanned items travel as
hidden fields of the form, every scan sends the form and gets it back with one more row (htmx
swaps only the form, so the camera keeps running). The camera lives in
``static/js/inventory-scan.js``; without a camera the input takes the inventory number by hand.

A stock (#483) shows its free units of the total and takes a quantity per row (``line_quantity``,
sent for every row so the lists stay aligned, empty for single items); taking back offers the units
of the open loan.

Confirming writes through ``batch.py``, all or nothing. Everything needs ``inventar.ausgeben``.
The router comes before the item routes, whose ``/{type_path}`` would catch ``/scan`` otherwise.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import N_, _, ngettext
from tutti.loans.kinds import LoanKind
from tutti.loans.reservations import IssueNotice, issue_notice
from tutti.loans.routes import aligned, form_errors, parse_day, parse_quantity
from tutti.loans.service import LoanError, loan_kind_for, open_loan_by_id
from tutti.models import ItemCondition, Loan
from tutti.modules.inventar.access import InventoryIssueAccess
from tutti.modules.inventar.batch import (
    ALREADY_LISTED,
    ISSUE_MODE,
    MAX_BATCH,
    RETURN_MODE,
    UNKNOWN,
    BatchResult,
    ReturnLine,
    find_scanned,
    issue_batch,
    return_batch,
    too_many,
)
from tutti.modules.inventar.loans import free_of, label_of, open_item_loans, path_of
from tutti.modules.inventar.service import CONDITION_LABELS, ITEM_LOAN_KIND
from tutti.modules.inventar.sharing import VisibleItem, items_by_id
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory/scan", tags=["inventar"])

ADD = "add"
CONFIRM = "confirm"
# Longest text taken as a scan, like the input of a stocktaking
MAX_SCAN = 300
NOTHING_SCANNED = N_("Bitte zuerst etwas scannen.")
NO_RECIPIENT = N_("Bitte den Empfänger angeben.")


class ScanForm(BaseModel):
    """Everything the page sends: the list so far, the new scan and the data of the loans."""

    mode: str = ISSUE_MODE
    # Not ``action`` and ``remove``: buttons of those names would hide ``form.action`` and
    # ``form.remove()`` in the browser, and htmx could no longer swap the form
    step: str = ADD
    # The scanned items so far, in their order; ``condition`` and ``line_note`` go with them
    item: list[str] = Field(default_factory=list, max_length=MAX_BATCH + 1)
    condition: list[str] = Field(default_factory=list, max_length=MAX_BATCH + 1)
    line_note: list[str] = Field(default_factory=list, max_length=MAX_BATCH + 1)
    # One per row in both modes (#483), empty for single items
    line_quantity: list[str] = Field(default_factory=list, max_length=MAX_BATCH + 1)
    # Any QR code may come in (a vCard, a payment code); a refusal of the whole form would lose
    # the list, so long texts are taken and answered as unknown
    code: str = Field("", max_length=8000)
    drop: str = Field("", max_length=64)
    recipient: str = Field("", max_length=200)
    contact: str = Field("", max_length=200)
    issued_on: str = Field("", max_length=20)
    due_on: str = Field("", max_length=20)
    issue_condition: str = Field("", max_length=200)
    note: str = Field("", max_length=2000)
    returned_on: str = Field("", max_length=20)
    with_parts: bool = False
    # Confirmation to issue items a project reserved (#453), offered to those who may
    override_reservation: bool = False


@dataclass(frozen=True)
class ScanRow:
    """One scanned item on the page.

    :param visible: The item as the group sees it.
    :param label: Inventory number and name.
    :param path: Path of its page below the group.
    :param loan: Its open loan by this group, when taking back.
    :param condition: State chosen for the return, as the value of ``ItemCondition`` or empty.
    :param note: Note for the return.
    :param error: Why it cannot go out or come back, after a failed confirmation.
    :param quantity: Units typed for a stock, as text, empty for the default (#483).
    :param units: For a stock the most units the row can take (free units to issue, units of
        the loan to take back), ``None`` for a single item.
    """

    visible: VisibleItem
    label: str
    path: str
    loan: Loan | None
    condition: str
    note: str
    error: str | None
    quantity: str = ""
    units: int | None = None


def _open_item_loan(db: Session, ctx: GroupContext, loan_id: uuid.UUID | None) -> uuid.UUID | None:
    """Checks that a loan from the address is an open issue of this group, for the slip link.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param loan_id: Id from the query, may be anything.
    :return: The id when it names an open issue of an item by this group, else ``None``.
    """
    loan = open_loan_by_id(db, ctx.group.id, ITEM_LOAN_KIND, loan_id)
    return loan.id if loan is not None else None


def _mode(value: str) -> str:
    """Reads the mode of the page.

    :param value: ``issue`` or ``return``.
    :return: The mode, ``issue`` for anything else.
    """
    return RETURN_MODE if value == RETURN_MODE else ISSUE_MODE


def _ids(values: list[str]) -> list[uuid.UUID]:
    """Reads the ids of the hidden fields, each once; anything else is dropped.

    :param values: Sent values.
    :return: Ids in their order.
    """
    ids: list[uuid.UUID] = []
    for value in values:
        try:
            item_id = uuid.UUID(value)
        except ValueError:
            continue
        if item_id not in ids:
            ids.append(item_id)
    return ids


def _line_values(form: ScanForm) -> dict[str, tuple[str, str]]:
    """Pairs every sent item with its state and note for the return.

    :param form: The sent form.
    :return: State and note per item id as text.
    """
    return {
        value: (aligned(form.condition, index), aligned(form.line_note, index))
        for index, value in enumerate(form.item)
    }


def _line_quantities(form: ScanForm) -> dict[str, str]:
    """Pairs every sent item with the quantity typed for it (#483).

    :param form: The sent form.
    :return: Quantity per item id as text, empty when none was typed.
    """
    return {
        value: aligned(form.line_quantity, index).strip() for index, value in enumerate(form.item)
    }


def _condition(value: str) -> ItemCondition | None:
    """Reads a state for the return.

    :param value: Value of ``ItemCondition`` or empty.
    :return: The state, ``None`` when empty or unknown.
    """
    try:
        return ItemCondition(value) if value else None
    except ValueError:
        return None


def _rows(
    db: Session,
    ctx: GroupContext,
    mode: str,
    ids: list[uuid.UUID],
    lines: dict[str, tuple[str, str]],
    errors: dict[uuid.UUID, str],
    quantities: dict[str, str] | None = None,
) -> list[ScanRow]:
    """Builds the rows of the list; items the group no longer sees drop out.

    :param db: Database session.
    :param ctx: Group context.
    :param mode: ``issue`` or ``return``.
    :param ids: Scanned items in their order.
    :param lines: State and note per item id as text.
    :param errors: Reasons per item after a failed confirmation.
    :param quantities: Quantity typed per item id, for stocks (#483).
    :return: The rows.
    """
    seen = items_by_id(db, ctx.group, ids)
    loans = open_item_loans(db, list(seen))
    quantities = quantities or {}
    rows = []
    for item_id in ids:
        visible = seen.get(item_id)
        if visible is None:
            continue
        item_loans = loans.get(item_id, [])
        own = [loan for loan in item_loans if loan.group_id == ctx.group.id]
        # Taking back by scan works with one open loan of this group (batch.problem_of)
        loan = own[0] if mode == RETURN_MODE and len(own) == 1 else None
        if mode == RETURN_MODE:
            units = loan.quantity if loan is not None and loan.stock else None
        else:
            units = free_of(visible.item, item_loans) if visible.item.quantity != 1 else None
        condition, note = lines.get(str(item_id), ("", ""))
        rows.append(
            ScanRow(
                visible=visible,
                label=label_of(visible.item),
                path=path_of(visible.item),
                loan=loan,
                condition=condition,
                note=note,
                error=errors.get(item_id),
                quantity=quantities.get(str(item_id), ""),
                units=units,
            )
        )
    return rows


def render_scan(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: ScanForm,
    ids: list[uuid.UUID],
    *,
    message: str | None = None,
    error: str | None = None,
    field_errors: dict[str, str] | None = None,
    problems: dict[uuid.UUID, str] | None = None,
    status_code: int = status.HTTP_200_OK,
    slip_loan_id: uuid.UUID | None = None,
) -> HTMLResponse:
    """Renders the page with the list so far.

    :param request: Current request.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param db: Database session.
    :param form: Values to show again.
    :param ids: Scanned items in their order.
    :param message: What the last scan did.
    :param error: Why the last scan or the confirmation failed.
    :param field_errors: Messages by field after a failed confirmation, shown below it.
    :param problems: Reasons per item after a failed confirmation.
    :param status_code: 200, or 422 when something failed.
    :param slip_loan_id: Loan of the issue just confirmed, for the link to its slip (#340).
    :return: The page.
    """
    mode = _mode(form.mode)
    kind = loan_kind_for(ctx, ITEM_LOAN_KIND)
    # Reservations of projects (#453) per scanned item, named before the list is confirmed
    notice = (
        issue_notice(db, ctx, kind, ids, today()) if mode == ISSUE_MODE else IssueNotice([], False)
    )
    return templates.TemplateResponse(
        request,
        "inventory/scan.html",
        {
            "ctx": ctx,
            "scan_mode": mode,
            "form": form,
            "rows": _rows(
                db, ctx, mode, ids, _line_values(form), problems or {}, _line_quantities(form)
            ),
            "conditions": CONDITION_LABELS,
            "message": message,
            "error": error,
            "field_errors": field_errors or {},
            "max_batch": MAX_BATCH,
            "slip_loan_id": slip_loan_id,
            "notice": notice,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def scan_page(
    request: Request,
    ctx: InventoryIssueAccess,
    db: DbSession,
    mode: str = ISSUE_MODE,
    slip: uuid.UUID | None = None,
) -> HTMLResponse:
    """Shows the empty page to issue or take back by scan.

    :param request: Current request.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param db: Database session of the request.
    :param mode: ``issue`` (default) or ``return``.
    :param slip: A loan of the issue just confirmed; the page to issue links to its slip while
        it is open (#340), an unknown or foreign id is ignored, a value that is no id at all
        answers 422 like any other malformed query.
    :return: The page.
    """
    loan_kind_for(ctx, ITEM_LOAN_KIND)
    form = ScanForm(
        mode=_mode(mode),
        issued_on=today().isoformat(),
        returned_on=today().isoformat(),
        with_parts=True,
    )
    # Only the page to issue offers the slip, the page to take back has nothing to hand out
    slip_loan_id = _open_item_loan(db, ctx, slip) if form.mode == ISSUE_MODE else None
    return render_scan(request, ctx, db, form, [], slip_loan_id=slip_loan_id)


@router.post("", response_model=None)
def scan_post(
    request: Request,
    ctx: InventoryIssueAccess,
    db: DbSession,
    form: Annotated[ScanForm, Form()],
) -> Response:
    """Adds a scan to the list, removes a row or confirms the list.

    :param request: Current request.
    :param ctx: Group context with ``inventar.ausgeben``.
    :param db: Database session of the request.
    :param form: The list so far and what to do.
    :return: The page with the new list, or after confirming a redirect to the page for the next
        recipient; 422 with the reasons when confirming fails.
    """
    kind = loan_kind_for(ctx, ITEM_LOAN_KIND)
    mode = _mode(form.mode)
    ids = _ids(form.item)
    if form.drop:
        ids = [item_id for item_id in ids if str(item_id) != form.drop]
        return render_scan(request, ctx, db, form, ids)
    if form.step != CONFIRM:
        return _add(request, ctx, db, form, ids, mode)
    if not ids:
        return render_scan(
            request,
            ctx,
            db,
            form,
            ids,
            error=_(NOTHING_SCANNED),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    try:
        result = _confirm(db, ctx, kind, form, ids, mode)
    except LoanError as failure:
        db.rollback()
        return render_scan(
            request,
            ctx,
            db,
            form,
            ids,
            **form_errors(failure, {"condition": "issue_condition"}),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if result.problems:
        db.rollback()
        return render_scan(
            request,
            ctx,
            db,
            form,
            ids,
            error=_("Nichts gespeichert, bei diesen Gegenständen geht es nicht."),
            problems={problem.object_id: problem.reason for problem in result.problems},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    db.commit()
    flash(request, _done(mode, form, result))
    target = f"/g/{ctx.group.slug}/inventory/scan?mode={mode}"
    if mode == ISSUE_MODE and result.loans:
        # The page then offers the slip of this issue (#340), it covers every item and part
        target += f"&slip={result.loans[0].id}"
    # htmx swaps only the form; the whole page loads again, so the toast shows
    if request.headers.get("HX-Request") == "true":
        return Response(headers={"HX-Redirect": target})
    return redirect_to(target)


def _add(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: ScanForm,
    ids: list[uuid.UUID],
    mode: str,
) -> HTMLResponse:
    """Adds the scanned or typed item to the list, or tells why not.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param form: The sent form; its scan input is emptied for the next scan.
    :param ids: The list so far.
    :param mode: ``issue`` or ``return``.
    :return: The page.
    """
    text = form.code.strip()
    shown = form.model_copy(update={"code": ""})
    if not text:
        return render_scan(request, ctx, db, shown, ids)
    if len(text) > MAX_SCAN:
        return render_scan(
            request,
            ctx,
            db,
            shown,
            ids,
            error=f"{text[:40]}…: {_(UNKNOWN)}",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    visible, reason = find_scanned(db, ctx, text, mode)
    if visible is not None and visible.item.id in ids:
        reason = _(ALREADY_LISTED)
    elif reason is None and len(ids) >= MAX_BATCH:
        reason = too_many()
    if reason is not None:
        name = f"{label_of(visible.item)}: " if visible is not None else f"{text[:40]}: "
        return render_scan(
            request,
            ctx,
            db,
            shown,
            ids,
            error=name + reason,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if visible is None:
        return render_scan(request, ctx, db, shown, ids)
    return render_scan(
        request,
        ctx,
        db,
        shown,
        [*ids, visible.item.id],
        message=_("{label} dazu.").format(label=label_of(visible.item)),
    )


def _confirm(
    db: Session, ctx: GroupContext, kind: LoanKind, form: ScanForm, ids: list[uuid.UUID], mode: str
) -> BatchResult:
    """Issues or takes back the list.

    :param db: Database session; the caller commits or rolls back.
    :param ctx: Group context.
    :param kind: Loan kind of items.
    :param form: The sent form.
    :param ids: The scanned items.
    :param mode: ``issue`` or ``return``.
    :return: What the batch did.
    :raises LoanError: For a date or quantity that cannot be read, a missing recipient or a day
        that is refused.
    """
    typed = _line_quantities(form)
    quantities = {item_id: parse_quantity(typed.get(str(item_id), "")) for item_id in ids}
    if mode == ISSUE_MODE:
        if not form.recipient.strip():
            raise LoanError(_(NO_RECIPIENT))
        return issue_batch(
            db,
            ctx,
            kind,
            ids,
            recipient=form.recipient.strip(),
            contact=form.contact,
            issued_on=parse_day(form.issued_on, "issued_on"),
            due_on=parse_day(form.due_on, "due_on"),
            condition=form.issue_condition,
            note=form.note,
            with_parts=form.with_parts,
            quantities={item_id: units for item_id, units in quantities.items() if units},
            override_reservation=form.override_reservation,
        )
    lines = _line_values(form)
    return return_batch(
        db,
        ctx,
        kind,
        [
            ReturnLine(
                item_id,
                _condition(lines.get(str(item_id), ("", ""))[0]),
                lines.get(str(item_id), ("", ""))[1] or None,
                quantities[item_id],
            )
            for item_id in ids
        ],
        returned_on=parse_day(form.returned_on, "returned_on"),
        with_parts=form.with_parts,
    )


def _done(mode: str, form: ScanForm, result: BatchResult) -> str:
    """Tells what a confirmed list did.

    :param mode: ``issue`` or ``return``.
    :param form: The sent form.
    :param result: What the batch did.
    :return: German message for the toast.
    """
    count = len(result.loans)
    if mode == ISSUE_MODE:
        message = ngettext(
            "{count} Gegenstand an {recipient} ausgegeben",
            "{count} Gegenstände an {recipient} ausgegeben",
            count,
        ).format(count=count, recipient=form.recipient.strip())
    else:
        message = ngettext(
            "{count} Gegenstand zurückgenommen", "{count} Gegenstände zurückgenommen", count
        ).format(count=count)
    if result.parts:
        message += ngettext(
            ", dazu {count} Teil", ", dazu {count} Teile", len(result.parts)
        ).format(count=len(result.parts))
    message += "."
    if result.skipped:
        message += _(" Nicht ausgegeben: {reasons}").format(reasons="; ".join(result.skipped))
    return message
