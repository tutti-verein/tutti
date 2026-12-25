# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the loans: the list "Ausgeliehen" of the group, the forms to lend, extend and take
back an object of any module, the printed slip of a handover (#340) and the receipt of a return
(#423).

Every route needs membership; which permission it needs comes from the kind of the object (a
module announces it in ``ModuleSpec.loan_kinds``). Objects and loans are looked up within the
group of the path, a foreign id answers 404. Objects with companions (the parts of a set, #211)
go out and come back together when the box ``with_parts`` is ticked. A stock (#483) goes out and
comes back with a quantity (field ``quantity``); the form shows its free units, and the return
form offers to write lost units off (``/write-off``).
"""

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.api.errors import ApiError
from tutti.clock import today
from tutti.db import DbSession
from tutti.display_text import shown_unit
from tutti.filestore import content_disposition, file_store
from tutti.flash import flash
from tutti.forms import errors_at, read_optional_day
from tutti.i18n import N_, _, ngettext, pgettext
from tutti.loans.kinds import LoanKind, LoanObject
from tutti.loans.receipt import ReceiptError, build_receipt, receipt_filename
from tutti.loans.receipt_render import render_receipt
from tutti.loans.reservations import IssueNotice, issue_notice
from tutti.loans.service import (
    PAGE_SIZE,
    WRITE_OFF_DENIED,
    FreeUnits,
    LoanError,
    companion_loans,
    companions_of,
    extend_loan,
    free_units,
    group_loans,
    issue_companions,
    issue_loan,
    loan_in_group,
    loan_kind_for,
    loan_kinds,
    lock_returning,
    may_write_off,
    object_for,
    return_companions,
    return_loan,
    stock_of,
    write_off_loan,
)
from tutti.loans.slip import (
    MAX_LINES,
    HandoverLine,
    SlipError,
    build_slip,
    open_handover,
    return_handover,
    slip_filename,
)
from tutti.loans.slip_render import render_slip
from tutti.models import Loan
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/loans", tags=["loans"])

INVALID_DATE = N_("Bitte ein gültiges Datum eingeben.")
# Added to the message after a return, the toast carries no links
RECEIPT_HINT = N_("Den Rücknahmebeleg gibt es unter „Zurückgegeben“.")

ShortText = Annotated[str, Form(max_length=200)]
LongText = Annotated[str, Form(max_length=2000)]
DateText = Annotated[str, Form(max_length=20)]
NumberText = Annotated[str, Form(max_length=10)]


def parse_day(value: str, field: str | None = None) -> date | None:
    """Reads a date from a form field.

    :param value: ``YYYY-MM-DD`` or empty.
    :param field: Name of the field, for the place of the message.
    :return: The date, ``None`` when empty.
    :raises LoanError: When it is not a date.
    """
    return read_optional_day(value, LoanError(_(INVALID_DATE), field))


def form_errors(error: LoanError, names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Tells a form where to show why a step was refused (#1077).

    :param error: The error of the step.
    :param names: Name in the form by the name the service gives a field, where they differ.
    :return: ``field_errors`` with the message by its field, ``form`` for one without; the page
        shows a message whose field it does not have at the top (``templates/_field_error.html``).
    """
    return {"field_errors": errors_at(error, {"membership_id": "recipient", **(names or {})})}


def quantity_or_one(value: str) -> int:
    """Reads the quantity of an issue from a form field; empty means one unit (#483).

    :param value: A whole number or empty.
    :return: The number as entered, also 0 or below (``issue_loan`` refuses it), 1 when empty.
    :raises LoanError: When it is no whole number.
    """
    quantity = parse_quantity(value, "quantity")
    return 1 if quantity is None else quantity


def parse_quantity(value: str, field: str | None = None) -> int | None:
    """Reads a quantity from a form field (#483).

    :param value: A whole number or empty.
    :param field: Name of the field, for the place of the message.
    :return: The number, ``None`` when empty.
    :raises LoanError: When it is no whole number.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError as error:
        raise LoanError(_("Die Menge muss eine ganze Zahl sein."), field) from error


def aligned(values: list[str], index: int) -> str:
    """Takes the value that belongs to the row at an index, for forms with one field per row.

    Lists of rows travel as repeated form fields in the order of the rows (the scan page, #219,
    and the issue of several objects, #435), so a field of row ``index`` is entry ``index``.

    :param values: Sent values, one per row.
    :param index: Row.
    :return: The value without surrounding spaces, empty when missing.
    """
    return values[index].strip() if index < len(values) else ""


def require_some_kind(ctx: GroupContext) -> list[LoanKind]:
    """Checks that the user may lend something in this group.

    :param ctx: Group context of the request.
    :return: The kinds the user may lend.
    :raises HTTPException: 404 when no module of the group lends anything, 403 when the user
        may lend none of it.
    """
    from tutti.modules import usable_modules

    if not any(module.loan_kinds for module in usable_modules(ctx)):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    kinds = loan_kinds(ctx)
    if not kinds:
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return kinds


def back_to(ctx: GroupContext, target: LoanObject | None) -> RedirectResponse:
    """Redirects to the page of the object, or to the list when it is gone.

    :param ctx: Group context of the request.
    :param target: How the object is shown.
    :return: Redirect with 303.
    """
    path = target.path if target is not None else "/loans"
    return RedirectResponse(f"/g/{ctx.group.slug}{path}", status.HTTP_303_SEE_OTHER)


@router.get("", response_class=HTMLResponse)
def loan_list(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    module: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str, Query(max_length=200)] = "",
    overdue: bool = False,
    returned: bool = False,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Lists open (or returned) loans of the group over all modules.

    :param request: Current request.
    :param ctx: Group context of a member who may lend something.
    :param db: Database session of the request.
    :param module: Only this module.
    :param q: Only recipients whose name contains this text.
    :param overdue: Only overdue loans.
    :param returned: Returned loans instead of open ones.
    :param page: Page from 1.
    :return: Rendered list.
    """
    kinds = require_some_kind(ctx)
    modules = {kind.module: kind.label for kind in kinds}
    rows, total = group_loans(
        db,
        ctx,
        module=module if module in modules else None,
        recipient=q.strip() or None,
        overdue=overdue and not returned,
        returned=returned,
        limit=PAGE_SIZE,
        offset=(page - 1) * PAGE_SIZE,
    )
    return templates.TemplateResponse(
        request,
        "loans/index.html",
        {
            "ctx": ctx,
            "rows": rows,
            "total": total,
            "page": page,
            "pages": max(1, -(-total // PAGE_SIZE)),
            "kinds": kinds,
            "module": module if module in modules else None,
            "q": q,
            "overdue": overdue and not returned,
            "returned": returned,
        },
    )


def render_form(
    request: Request,
    ctx: GroupContext,
    *,
    mode: str,
    kind: LoanKind,
    target: LoanObject | None,
    values: dict[str, str],
    loan: Loan | None = None,
    object_id: uuid.UUID | None = None,
    field_errors: dict[str, str] | None = None,
    companions: list[LoanObject] | None = None,
    free: FreeUnits | None = None,
    unit: str = "",
    write_off_errors: dict[str, str] | None = None,
    can_write_off: bool = False,
    notice: IssueNotice | None = None,
) -> HTMLResponse:
    """Renders the form to lend, extend or take back.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param mode: ``issue``, ``extend`` or ``return``.
    :param kind: Kind of the object.
    :param target: How the object is shown.
    :param values: Values of the fields.
    :param loan: The loan, for extend and return.
    :param object_id: Id of the object, for issue.
    :param field_errors: Messages by field (``form_errors``), 422 when given.
    :param companions: Objects that go out (issue) or come back (return) with it, if any.
    :param free: Units of a stock and how many are free, for issue (#483); ``None`` for a single
        object.
    :param unit: Unit of a stock, for the return of a loan with several units.
    :param write_off_errors: Messages by field of the section to write lost units off, 422 when
        given.
    :param can_write_off: Whether the return form offers "Als verloren ausbuchen"
        (``service.may_write_off``).
    :param notice: Reservations of the object (#453) for issue and extend, with the offer to
        override them.
    :return: Rendered form.
    """
    return templates.TemplateResponse(
        request,
        "loans/form.html",
        {
            "ctx": ctx,
            "form_mode": mode,
            "kind": kind,
            "target": target,
            "values": values,
            "loan": loan,
            "object_id": object_id,
            "field_errors": field_errors or {},
            "companions": companions or [],
            "free": free,
            "unit": unit,
            "write_off_errors": write_off_errors or {},
            # Lost units of a stock are written off on the return form (#483)
            "can_write_off": can_write_off,
            # Projects that reserved the object (#453), named before it goes out
            "notice": notice,
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        if field_errors or write_off_errors
        else status.HTTP_200_OK,
    )


def stock_unit(db: DbSession, kind: LoanKind, loan: Loan) -> str:
    """Names the unit of the stock of a loan, for the return form (#483).

    :param db: Database session.
    :param kind: Kind of the loan.
    :param loan: The loan.
    :return: The unit of the stock as shown (``shown_unit``, #579), ``Einheiten``
        (translated) when the object is no stock any more.
    """
    stock = stock_of(db, kind, loan.object_id) if loan.stock else None
    return shown_unit(stock.unit) if stock is not None else pgettext("unit", "Einheiten")


@router.get("/new", response_class=HTMLResponse)
def new_loan_form(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    kind: Annotated[str, Query(max_length=64)],
    object_id: uuid.UUID,
) -> HTMLResponse:
    """Shows the form to lend an object.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :return: Rendered form.
    """
    loan_kind = loan_kind_for(ctx, kind)
    target = object_for(db, ctx, loan_kind, object_id)
    return render_form(
        request,
        ctx,
        mode="issue",
        kind=loan_kind,
        target=target,
        values={"issued_on": today().isoformat(), "with_parts": "1", "quantity": "1"},
        object_id=object_id,
        companions=list(companions_of(db, ctx, loan_kind, object_id).values()),
        free=free_units(db, loan_kind, object_id),
        notice=issue_notice(db, ctx, loan_kind, [object_id], today()),
    )


@router.post("", response_model=None)
def create_loan(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    kind: Annotated[str, Form(max_length=64)],
    object_id: Annotated[uuid.UUID, Form()],
    recipient: ShortText = "",
    contact: ShortText = "",
    issued_on: DateText = "",
    due_on: DateText = "",
    condition: ShortText = "",
    note: LongText = "",
    with_parts: Annotated[bool, Form()] = False,
    quantity: NumberText = "",
    override_reservation: Annotated[bool, Form()] = False,
) -> Response:
    """Lends an object, with its companions when asked.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param kind: Kind of the object.
    :param object_id: Id of the object.
    :param recipient: Member or free-text name.
    :param contact: How to reach a recipient without account.
    :param issued_on: Day of issue.
    :param due_on: Planned return.
    :param condition: State at issue.
    :param note: Free text.
    :param with_parts: Whether the companions (parts of a set) go out too.
    :param quantity: Units of a stock (#483), 1 when empty.
    :param override_reservation: Issue despite a reservation of a project (#453), confirmed on
        the form by somebody who may.
    :return: Redirect to the object, or the form with an error.
    """
    loan_kind = loan_kind_for(ctx, kind)
    target = object_for(db, ctx, loan_kind, object_id)
    values = {
        "recipient": recipient,
        "contact": contact,
        "issued_on": issued_on,
        "due_on": due_on,
        "condition": condition,
        "note": note,
        "with_parts": "1" if with_parts else "",
        "quantity": quantity,
        "override_reservation": "1" if override_reservation else "",
    }
    try:
        loan = issue_loan(
            db,
            ctx,
            loan_kind,
            object_id,
            recipient=recipient,
            contact=contact,
            issued_on=parse_day(issued_on, "issued_on"),
            due_on=parse_day(due_on, "due_on"),
            condition=condition,
            note=note,
            quantity=quantity_or_one(quantity),
            override_reservation=override_reservation,
        )
    except LoanError as error:
        db.rollback()
        return render_form(
            request,
            ctx,
            mode="issue",
            kind=loan_kind,
            target=target,
            values=values,
            object_id=object_id,
            **form_errors(error),
            companions=list(companions_of(db, ctx, loan_kind, object_id).values()),
            free=free_units(db, loan_kind, object_id),
            notice=issue_notice(db, ctx, loan_kind, [object_id], today()),
        )
    parts, skipped = (
        issue_companions(db, ctx, loan_kind, loan, override_reservation=override_reservation)
        if with_parts
        else ([], [])
    )
    db.commit()
    message = _("{done} an {name}").format(
        done=str(loan_kind.done).capitalize(), name=recipient.strip()
    )
    if loan.quantity > 1:
        message = _("{count} Einheiten {done} an {name}").format(
            count=loan.quantity, done=loan_kind.done, name=recipient.strip()
        )
    if parts:
        message += ", " + ngettext("mit %(num)s Teil", "mit %(num)s Teilen", len(parts)) % {
            "num": len(parts)
        }
    message += "."
    if skipped:
        message += " " + _("Nicht {done}: {reasons}").format(
            done=loan_kind.done, reasons="; ".join(skipped)
        )
    flash(request, message)
    return back_to(ctx, target)


def slip_response(
    request: Request, ctx: GroupContext, db: DbSession, loan_id: uuid.UUID
) -> Response:
    """Draws the slip of the handover a loan belongs to, for the page and the API (#340).

    :param request: Current request, for the rate limit and the storage of the logo.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of an open loan of the group.
    :return: The PDF, shown in the browser, never cached.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the kind,
        409 for a loan taken back already, 429 above the limit.
    """
    enforce(request, "slips", str(ctx.user.id))
    try:
        settings = request.app.state.settings
        slip = build_slip(db, ctx, file_store(settings), loan_id, settings.base_url)
    except SlipError as error:
        raise ApiError(status.HTTP_409_CONFLICT, "already_done", str(error)) from error
    return pdf_response(render_slip(slip), slip_filename(slip))


def receipt_response(
    request: Request, ctx: GroupContext, db: DbSession, loan_id: uuid.UUID
) -> Response:
    """Draws the receipt of the return a loan belongs to, for the page and the API (#423).

    :param request: Current request, for the rate limit and the storage of the logo.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of a returned loan of the group.
    :return: The PDF, shown in the browser, never cached.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the kind,
        409 for a loan that is still open, 429 above the limit (shared with the slips).
    """
    enforce(request, "slips", str(ctx.user.id))
    try:
        receipt = build_receipt(db, ctx, file_store(request.app.state.settings), loan_id)
    except ReceiptError as error:
        raise ApiError(status.HTTP_409_CONFLICT, "conflict", str(error)) from error
    return pdf_response(render_receipt(receipt), receipt_filename(receipt))


def pdf_response(content: bytes, filename: str) -> Response:
    """Answers with a printed sheet of the loans.

    :param content: The PDF.
    :param filename: Name of the file, may contain umlauts.
    :return: The PDF shown in the browser, never cached: it carries the recipient's name.
    """
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", filename),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{loan_id}/slip.pdf", response_class=Response)
def loan_slip(request: Request, ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID) -> Response:
    """Prints the slip of a loan with everything that went to the recipient on the same day.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :return: The PDF.
    """
    return slip_response(request, ctx, db, loan_id)


@router.get("/{loan_id}/receipt.pdf", response_class=Response)
def loan_receipt(request: Request, ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID) -> Response:
    """Prints the receipt of a return with what came back together and what is still out.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the returned loan.
    :return: The PDF.
    """
    return receipt_response(request, ctx, db, loan_id)


def render_handover(
    request: Request,
    db: DbSession,
    ctx: GroupContext,
    kind: LoanKind,
    loan: Loan,
    *,
    values: dict[str, str],
    taken: set[uuid.UUID] | None = None,
    conditions: dict[uuid.UUID, str] | None = None,
    quantities: dict[uuid.UUID, str] | None = None,
    field_errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the page that takes back what is left of a handover (#340).

    :param request: Current request.
    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :param kind: Kind of the loans.
    :param loan: The loan the slip was printed for.
    :param values: ``returned_on`` and ``note``.
    :param taken: Ticked loans, all open ones when left out.
    :param conditions: State at return per loan, as entered.
    :param quantities: Units to take back per loan of a stock, as entered (#483).
    :param field_errors: Messages by field (``form_errors``), 422 when given.
    :return: Rendered page.
    """
    open_loans = open_handover(db, ctx, loan)
    shown = kind.describe(db, ctx.group.id, [entry.object_id for entry in open_loans])
    ticked = {entry.id for entry in open_loans} if taken is None else taken
    rows = [
        {
            "loan": entry,
            "target": shown.get(entry.object_id),
            "label": shown[entry.object_id].label
            if entry.object_id in shown
            else _("{kind} (gelöscht)").format(kind=kind.label),
            "taken": entry.id in ticked,
            "condition": (conditions or {}).get(entry.id, ""),
            "quantity": (quantities or {}).get(entry.id, str(entry.quantity)),
        }
        for entry in open_loans
    ]
    return templates.TemplateResponse(
        request,
        "loans/handover.html",
        {
            "ctx": ctx,
            "kind": kind,
            "loan": loan,
            "rows": rows,
            "values": values,
            "field_errors": field_errors or {},
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT if field_errors else status.HTTP_200_OK,
    )


@router.get("/{loan_id}/handover", response_class=HTMLResponse, response_model=None)
def handover_form(
    request: Request, ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID
) -> Response:
    """Opens what the QR code of a slip leads to: everything of the handover still out (#340).

    With one object left, the usual return form opens, it knows the parts of a set; with none,
    the list of loans says that everything is back.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan the slip was printed for, open or taken back.
    :return: The page, or a redirect.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the kind.
    """
    loan, kind = loan_in_group(db, ctx, loan_id, lock=False)
    open_loans = open_handover(db, ctx, loan)
    if not open_loans:
        flash(request, _("Alles von diesem Schein ist schon zurück."))
        return RedirectResponse(f"/g/{ctx.group.slug}/loans", status.HTTP_303_SEE_OTHER)
    if len(open_loans) == 1:
        return RedirectResponse(
            f"/g/{ctx.group.slug}/loans/{open_loans[0].id}/return", status.HTTP_303_SEE_OTHER
        )
    return render_handover(
        request, db, ctx, kind, loan, values={"returned_on": today().isoformat()}
    )


@router.post("/{loan_id}/handover", response_model=None)
def take_back_handover(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    loan_id: uuid.UUID,
    returned_on: DateText = "",
    note: LongText = "",
    row: Annotated[list[uuid.UUID], Form(max_length=MAX_LINES)] = [],  # noqa: B006
    take: Annotated[list[uuid.UUID], Form(max_length=MAX_LINES)] = [],  # noqa: B006
    condition: Annotated[list[str], Form(max_length=MAX_LINES)] = [],  # noqa: B006
    quantity: Annotated[list[str], Form(max_length=MAX_LINES)] = [],  # noqa: B006
) -> Response:
    """Takes back the ticked objects of a handover, each with its own state.

    Every row of the page sends its loan as ``row``, its state as ``condition`` and its units as
    ``quantity`` (#483, all units when empty) in the same order, a ticked row also as ``take``.
    Only loans still open in this handover count, any other id is ignored.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan the slip was printed for.
    :param returned_on: Day of return, today when empty.
    :param note: Free text, added to every loan taken back.
    :param row: Loans of the rows, in page order.
    :param take: Ticked loans.
    :param condition: State at return per row, in the order of ``row``.
    :param quantity: Units that come back per row, in the order of ``row``.
    :return: Redirect to the list of loans, or the page with an error.
    :raises HTTPException: 404 for loans of other groups, 403 without the permission of the kind.
    :raises RequestValidationError: 422 when ``row``, ``take`` or ``condition`` has more than
        ``MAX_LINES`` entries; nothing is taken back then.
    """
    loan, kind = loan_in_group(db, ctx, loan_id, lock=False)
    conditions = dict(zip(row, condition, strict=False))
    quantities = dict(zip(row, quantity, strict=False))
    values = {"returned_on": returned_on, "note": note}
    try:
        day = parse_day(returned_on, "returned_on")
        lines = [
            HandoverLine(
                entry,
                condition=conditions.get(entry),
                quantity=parse_quantity(quantities.get(entry, "")),
            )
            for entry in dict.fromkeys(take)
        ]
        taken = return_handover(db, ctx, loan, lines, returned_on=day, note=note)
    except LoanError as error:
        db.rollback()
        return render_handover(
            request,
            db,
            ctx,
            kind,
            loan,
            values=values,
            taken=set(take),
            conditions=conditions,
            quantities=quantities,
            **form_errors(error),
        )
    db.commit()
    count = len(taken)
    taken_text = ngettext(
        "%(num)s Objekt zurückgenommen.", "%(num)s Objekte zurückgenommen.", count
    )
    flash(request, f"{taken_text % {'num': count}} {_(RECEIPT_HINT)}")
    return RedirectResponse(f"/g/{ctx.group.slug}/loans", status.HTTP_303_SEE_OTHER)


def _open_loan(
    db: DbSession, ctx: GroupContext, loan_id: uuid.UUID
) -> tuple[Loan, LoanKind, LoanObject | None]:
    """Loads an open loan of the group with its kind and object.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param loan_id: Id from the path.
    :return: Loan, kind and how the object is shown.
    :raises HTTPException: As ``loan_in_group``; 409 when the loan is returned already.
    """
    loan, kind = loan_in_group(db, ctx, loan_id)
    if loan.returned_on is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, _("Die Ausleihe ist schon abgeschlossen."))
    target = kind.describe(db, ctx.group.id, [loan.object_id]).get(loan.object_id)
    return loan, kind, target


@router.get("/{loan_id}/extend", response_class=HTMLResponse)
def extend_form(
    request: Request, ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form to change the planned return.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :return: Rendered form.
    """
    loan, kind, target = _open_loan(db, ctx, loan_id)
    due = loan.due_on.isoformat() if loan.due_on else ""
    return render_form(
        request,
        ctx,
        mode="extend",
        kind=kind,
        target=target,
        values={"due_on": due},
        loan=loan,
        notice=issue_notice(db, ctx, kind, [loan.object_id], today()),
    )


@router.post("/{loan_id}/extend", response_model=None)
def extend(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    loan_id: uuid.UUID,
    due_on: DateText = "",
    note: LongText = "",
    override_reservation: Annotated[bool, Form()] = False,
) -> Response:
    """Changes the planned return of an open loan.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :param due_on: New planned return, empty for open-ended.
    :param note: Why.
    :param override_reservation: Move the return into a reservation of a project anyway (#453),
        confirmed on the form.
    :return: Redirect to the object, or the form with an error.
    """
    loan, kind, target = _open_loan(db, ctx, loan_id)
    try:
        extend_loan(
            db,
            ctx,
            loan,
            due_on=parse_day(due_on, "due_on"),
            note=note,
            override_reservation=override_reservation,
        )
    except LoanError as error:
        db.rollback()
        return render_form(
            request,
            ctx,
            mode="extend",
            kind=kind,
            target=target,
            values={
                "due_on": due_on,
                "note": note,
                "override_reservation": "1" if override_reservation else "",
            },
            loan=loan,
            **form_errors(error),
            notice=issue_notice(db, ctx, kind, [loan.object_id], today()),
        )
    db.commit()
    flash(request, _("Rückgabedatum geändert."))
    return back_to(ctx, target)


@router.get("/{loan_id}/return", response_class=HTMLResponse)
def return_form(
    request: Request, ctx: GroupAccess, db: DbSession, loan_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form to take an object back.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :return: Rendered form.
    """
    loan, kind, target = _open_loan(db, ctx, loan_id)
    return render_form(
        request,
        ctx,
        mode="return",
        kind=kind,
        target=target,
        values={
            "returned_on": today().isoformat(),
            "with_parts": "1",
            "quantity": str(loan.quantity),
        },
        loan=loan,
        companions=[shown for _loan, shown in companion_loans(db, ctx, kind, loan)],
        unit=stock_unit(db, kind, loan),
        can_write_off=may_write_off(db, ctx, kind, loan),
    )


@router.post("/{loan_id}/return", response_model=None)
def take_back(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    loan_id: uuid.UUID,
    returned_on: DateText = "",
    condition: ShortText = "",
    note: LongText = "",
    with_parts: Annotated[bool, Form()] = False,
    quantity: NumberText = "",
) -> Response:
    """Takes an object back, with the companions that went to the same recipient when asked.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :param returned_on: Day of return, today when empty.
    :param condition: State at return.
    :param note: Free text.
    :param with_parts: Whether the companions (parts of a set) come back too.
    :param quantity: Units of a stock that come back (#483), all when empty.
    :return: Redirect to the object, or the form with an error.
    """
    if with_parts:
        main, kind = loan_in_group(db, ctx, loan_id, lock=False)
        lock_returning(db, ctx, kind, [main], with_companions=True)
    loan, kind, target = _open_loan(db, ctx, loan_id)
    try:
        back = return_loan(
            db,
            ctx,
            loan,
            returned_on=parse_day(returned_on, "returned_on"),
            condition=condition,
            note=note,
            quantity=parse_quantity(quantity, "quantity"),
        )
    except LoanError as error:
        db.rollback()
        return render_form(
            request,
            ctx,
            mode="return",
            kind=kind,
            target=target,
            values={
                "returned_on": returned_on,
                "condition": condition,
                "note": note,
                "with_parts": "1" if with_parts else "",
                "quantity": quantity,
            },
            loan=loan,
            **form_errors(error),
            companions=[shown for _loan, shown in companion_loans(db, ctx, kind, loan)],
            unit=stock_unit(db, kind, loan),
            can_write_off=may_write_off(db, ctx, kind, loan),
        )
    parts = return_companions(db, ctx, kind, back) if with_parts else []
    db.commit()
    if parts:
        flash(
            request,
            ngettext(
                "Zurückgenommen, mit %(num)s Teil.",
                "Zurückgenommen, mit %(num)s Teilen.",
                len(parts),
            )
            % {"num": len(parts)},
        )
    elif loan.returned_on is None:
        flash(
            request,
            _("{back} zurückgenommen, {left} noch ausgegeben.").format(
                back=back.quantity, left=loan.quantity
            ),
        )
    else:
        flash(request, _("Zurückgenommen."))
    return back_to(ctx, target)


@router.post("/{loan_id}/write-off", response_model=None)
def write_off(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    loan_id: uuid.UUID,
    lost_quantity: NumberText = "",
    lost_note: LongText = "",
    confirm: Annotated[bool, Form()] = False,
) -> Response:
    """Writes lost units of a stock off: closes them on the loan and lowers the stock (#483).

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param loan_id: Id of the loan.
    :param lost_quantity: Lost units, all units of the loan when empty.
    :param lost_note: What happened.
    :param confirm: The box that confirms the write-off; nothing happens without it.
    :return: Redirect to the object, or the return form with the error at the section.
    :raises HTTPException: As ``loan_in_group``; 409 when the loan is returned already, 403 when
        the user may lend but not change the stock (``may_write_off``), like the API.
    """
    loan, kind, target = _open_loan(db, ctx, loan_id)
    if loan.stock and not may_write_off(db, ctx, kind, loan):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(WRITE_OFF_DENIED))
    try:
        if not confirm:
            raise LoanError(_("Bitte bestätigen, dass die Einheiten verloren sind."), "confirm")
        lost = write_off_loan(
            db, ctx, kind, loan, quantity=parse_quantity(lost_quantity, "quantity"), note=lost_note
        )
    except LoanError as error:
        db.rollback()
        return render_form(
            request,
            ctx,
            mode="return",
            kind=kind,
            target=target,
            values={
                "returned_on": today().isoformat(),
                "quantity": str(loan.quantity),
                "lost_quantity": lost_quantity,
                "lost_note": lost_note,
            },
            loan=loan,
            companions=[shown for _loan, shown in companion_loans(db, ctx, kind, loan)],
            unit=stock_unit(db, kind, loan),
            can_write_off=may_write_off(db, ctx, kind, loan),
            write_off_errors=errors_at(error, {"quantity": "lost_quantity", "note": "lost_note"}),
        )
    db.commit()
    flash(request, _("{count} als verloren ausgebucht.").format(count=lost.quantity))
    return back_to(ctx, target)
