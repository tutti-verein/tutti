# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page "Mehrere ausgeben" below ``/g/{slug}/loans/batch`` (#435): several objects of one kind
to one recipient, without a scanner.

The page opens from a list with chosen rows (inventory, scores: ``object_id`` or ``id`` repeated
in the query) or from the page of a person (``membership_id`` for a member, ``anchor`` for anyone
else: one of their loans, loaded like on that page). It keeps no state on the server: the chosen
objects travel as repeated fields ``object_id`` with a ``condition`` and a ``quantity`` each in
the same order (``aligned``; the quantity is empty for single objects, a number of units for a
stock, #483). The search adds objects (``LoanKind.search``); htmx swaps only the part with the
results and the rows, without JavaScript the whole page loads again. Saving is an ordinary post:
on success it leads back to an empty page that offers the slip of the handover, a mistake in the
shared data answers 422 with every row still there.

Writes go through ``many.issue_many``: objects that cannot go out are skipped and named, the
others go. Rights come from the kind like on every page of the loans (``loan_kind_for``: 404
without a module that lends it, 403 without its permission); a membership or anchor of another
group answers 404.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.history.anonymous import ANONYMOUS_NAMES
from tutti.i18n import N_, _, ngettext
from tutti.loans.kinds import LoanKind, LoanObject
from tutti.loans.many import (
    MAX_MANY,
    NOTHING_ISSUED,
    TOO_MANY,
    IssueLine,
    ManyResult,
    SharedDataError,
    at_field,
    blocked_reasons,
    free_by_object,
    issue_many,
    search_objects,
)
from tutti.loans.people import Recipient, membership_in_group, person_path
from tutti.loans.reservations import issue_notice
from tutti.loans.routes import aligned, parse_day, quantity_or_one
from tutti.loans.service import LoanError, loan_in_group, loan_kind_for
from tutti.models import Loan, Membership
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/loans/batch", tags=["loans"])

SEARCH = "search"
CONFIRM = "confirm"
ALREADY_LISTED = N_("Steht schon in der Liste.")


class BatchForm(BaseModel):
    """Everything the page sends: the rows so far, the search and the shared data."""

    kind: str = Field(max_length=64)
    # ``search`` (also the default button for Enter) or ``confirm``
    step: str = Field(SEARCH, max_length=16)
    # The chosen objects in their order, each with its state at issue
    object_id: list[str] = Field(default_factory=list, max_length=MAX_MANY + 1)
    condition: list[str] = Field(default_factory=list, max_length=MAX_MANY + 1)
    # Units per row (#483): empty for single objects, a whole number for a stock
    quantity: list[str] = Field(default_factory=list, max_length=MAX_MANY + 1)
    add: str = Field("", max_length=64)
    drop: str = Field("", max_length=64)
    q: str = Field("", max_length=200)
    recipient: str = Field("", max_length=200)
    membership_id: str = Field("", max_length=64)
    contact: str = Field("", max_length=200)
    issued_on: str = Field("", max_length=20)
    due_on: str = Field("", max_length=20)
    note: str = Field("", max_length=2000)
    with_parts: bool = False
    # Confirmation to issue objects a project reserved (#453), offered to those who may
    override_reservation: bool = False
    # Button "Anderen Empfänger wählen": drops the member chosen on the page of a person
    other_recipient: bool = False


@dataclass(frozen=True)
class RowValues:
    """What a row of the page holds besides its object, as sent.

    :param condition: State at issue, empty when nothing was entered.
    :param quantity: Units of a stock as typed, empty for a single object or one unit.
    """

    condition: str = ""
    quantity: str = ""


def _uuid(value: str) -> uuid.UUID | None:
    """Reads an id from a form field, ignoring anything else.

    :param value: Sent value.
    :return: The id, ``None`` when it is empty or no id.
    """
    try:
        return uuid.UUID(value.strip()) if value.strip() else None
    except ValueError:
        return None


def _lines(form: BatchForm) -> dict[uuid.UUID, RowValues]:
    """Pairs every sent object with its state and quantity, each object once.

    :param form: The sent form.
    :return: Values by object id, in the order of the rows; values that are no id are dropped.
    """
    lines: dict[uuid.UUID, RowValues] = {}
    for index, value in enumerate(form.object_id):
        object_id = _uuid(value)
        if object_id is not None and object_id not in lines:
            lines[object_id] = RowValues(
                aligned(form.condition, index), aligned(form.quantity, index)
            )
    return lines


def _issue_lines(lines: dict[uuid.UUID, RowValues]) -> list[IssueLine]:
    """Turns the rows into the lines ``issue_many`` takes.

    :param lines: Values by object id, in the order of the rows.
    :return: One line per row; an empty quantity is one unit.
    :raises LoanError: When a quantity is no whole number.
    """
    return [
        IssueLine(object_id, values.condition or None, quantity_or_one(values.quantity))
        for object_id, values in lines.items()
    ]


def _member(db: Session, ctx: GroupContext, membership_id: uuid.UUID | None) -> Membership | None:
    """Loads the chosen member of the group, if any.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param membership_id: Id from the address or the form.
    :return: The membership, ``None`` without an id.
    :raises HTTPException: 404 for a membership of another group.
    """
    return membership_in_group(db, ctx, membership_id) if membership_id is not None else None


def _slip_loan(
    db: Session, ctx: GroupContext, kind: LoanKind, loan_id: uuid.UUID | None
) -> Loan | None:
    """Checks that a loan from the address is an open loan of this group and kind, for the slip.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the page.
    :param loan_id: Id from the query, may be anything.
    :return: The loan, ``None`` when the id names no open loan of this kind here.
    """
    if loan_id is None:
        return None
    return db.scalar(
        select(Loan).where(
            Loan.id == loan_id,
            Loan.group_id == ctx.group.id,
            Loan.kind == kind.key,
            Loan.returned_on.is_(None),
        )
    )


def render_batch(
    request: Request,
    ctx: GroupContext,
    db: Session,
    kind: LoanKind,
    form: BatchForm,
    lines: dict[uuid.UUID, RowValues],
    *,
    member: Membership | None = None,
    message: str | None = None,
    error: str | None = None,
    pick_error: str | None = None,
    field_errors: dict[str, str] | None = None,
    skipped: dict[uuid.UUID, str] | None = None,
    slip_loan: Loan | None = None,
    status_code: int = status.HTTP_200_OK,
) -> HTMLResponse:
    """Renders the page with the rows so far and the results of the search.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session.
    :param kind: Kind of the objects.
    :param form: Values to show again.
    :param lines: Chosen objects with their state and quantity, in their order; objects the group
        does not see drop out.
    :param member: The member chosen on the page of a person; the name is then fixed.
    :param message: What the last step did.
    :param error: Why saving failed, above the form.
    :param pick_error: Why an object could not be added, inside the part htmx swaps.
    :param field_errors: Messages by field of the shared data (``SharedDataError.field``).
    :param skipped: Reasons per object after saving failed.
    :param slip_loan: A loan of the issue just saved, for the link to its slip and its person.
    :param status_code: 200, or 422 when saving failed.
    :return: The page.
    """
    ids = list(lines)
    shown = kind.describe(db, ctx.group.id, ids)
    free = free_by_object(db, kind, list(shown))
    rows = [
        {
            "id": object_id,
            "target": shown[object_id],
            "condition": lines[object_id].condition,
            "quantity": lines[object_id].quantity or "1",
            "stock": free.get(object_id),
        }
        for object_id in ids
        if object_id in shown
    ]
    found = search_objects(db, ctx, kind, form.q)
    blocked = blocked_reasons(db, ctx, kind, [*shown, *(i for i in found if i not in shown)])
    return templates.TemplateResponse(
        request,
        "loans/batch.html",
        {
            "ctx": ctx,
            "kind": kind,
            "form": form,
            "member": member,
            "rows": rows,
            "results": list(found.items()),
            "blocked": blocked,
            "skipped": skipped or {},
            "message": message,
            "error": error,
            "pick_error": pick_error,
            "field_errors": field_errors or {},
            "max_many": MAX_MANY,
            "slip_loan": slip_loan,
            "person_path": (
                person_path(Recipient.of_loan(slip_loan), slip_loan.id) if slip_loan else None
            ),
            "searchable": kind.search is not None,
            # Reservations of projects (#453) per row, with the offer to override them
            "notice": issue_notice(db, ctx, kind, list(shown), today()),
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def batch_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    kind: Annotated[str, Query(max_length=64)],
    object_id: Annotated[list[uuid.UUID], Query(max_length=MAX_MANY)] = [],  # noqa: B006
    chosen: Annotated[list[uuid.UUID], Query(alias="id", max_length=MAX_MANY)] = [],  # noqa: B006
    membership_id: uuid.UUID | None = None,
    anchor: uuid.UUID | None = None,
    slip: uuid.UUID | None = None,
) -> HTMLResponse:
    """Shows the page, with the objects chosen in a list and the recipient of a person's page.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param kind: Kind of the objects, ``<module>.<object>``.
    :param object_id: Objects to start with.
    :param chosen: Objects to start with, as the checkboxes of the lists name them (``id``).
    :param membership_id: A member of the group who gets everything.
    :param anchor: A loan of a person without membership, whose name and contact are taken.
    :param slip: A loan of the issue just saved; the page links to its slip while it is open.
    :return: The page.
    :raises HTTPException: 404 for a kind no module of the group lends, a membership or anchor of
        another group; 403 without the permission of the kind or the anchor's kind.
    """
    loan_kind = loan_kind_for(ctx, kind)
    member = _member(db, ctx, membership_id)
    form = BatchForm(kind=loan_kind.key, issued_on=today().isoformat(), with_parts=True)
    if member is not None:
        form.membership_id = str(member.id)
        form.recipient = member.user.display_name
    elif anchor is not None:
        loan, _anchor_kind = loan_in_group(db, ctx, anchor, lock=False)
        if loan.recipient_membership_id is not None:
            member = _member(db, ctx, loan.recipient_membership_id)
            form.membership_id = str(loan.recipient_membership_id)
            form.recipient = loan.recipient_name
        elif loan.recipient_name not in ANONYMOUS_NAMES:
            # An anonymised recipient is a stored key, not a name: leave the fields empty
            form.recipient = loan.recipient_name
            form.contact = loan.recipient_contact or ""
    # Both lists may hold MAX_MANY each; the page offers no more rows than one issue takes
    lines = dict.fromkeys(list(dict.fromkeys([*object_id, *chosen]))[:MAX_MANY], RowValues())
    return render_batch(
        request,
        ctx,
        db,
        loan_kind,
        form,
        lines,
        member=member,
        slip_loan=_slip_loan(db, ctx, loan_kind, slip),
    )


@router.post("", response_model=None)
def batch_post(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    form: Annotated[BatchForm, Form()],
) -> Response:
    """Searches, adds or removes a row, or issues everything on the page.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param form: The rows so far and what to do.
    :return: The page, or after saving a redirect to an empty page with the slip; 422 when the
        shared data are wrong or nothing could go out, with every row kept.
    :raises HTTPException: 404 or 403 as on the page; 404 for a membership of another group.
    """
    kind = loan_kind_for(ctx, form.kind)
    member = _member(db, ctx, _uuid(form.membership_id))
    lines = _lines(form)
    if form.other_recipient:
        member = None
        form.membership_id = ""
        form.recipient = ""
        return render_batch(request, ctx, db, kind, form, lines)
    dropped = _uuid(form.drop)
    if dropped is not None:
        lines.pop(dropped, None)
        return render_batch(request, ctx, db, kind, form, lines, member=member)
    added = _uuid(form.add)
    if added is not None:
        return _add(request, ctx, db, kind, form, lines, member, added)
    if form.step != CONFIRM:
        return render_batch(request, ctx, db, kind, form, lines, member=member)
    try:
        result = issue_many(
            db,
            ctx,
            kind,
            _issue_lines(lines),
            recipient=form.recipient,
            membership_id=member.id if member is not None else None,
            contact=form.contact,
            issued_on=at_field("issued_on", lambda: parse_day(form.issued_on)),
            due_on=at_field("due_on", lambda: parse_day(form.due_on)),
            note=form.note,
            with_parts=form.with_parts,
            override_reservation=form.override_reservation,
        )
    except SharedDataError as error:
        db.rollback()
        return render_batch(
            request,
            ctx,
            db,
            kind,
            form,
            lines,
            member=member,
            field_errors={error.field: str(error)},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    except LoanError as error:
        db.rollback()
        return render_batch(
            request,
            ctx,
            db,
            kind,
            form,
            lines,
            member=member,
            error=str(error),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if not result.loans:
        db.rollback()
        return render_batch(
            request,
            ctx,
            db,
            kind,
            form,
            lines,
            member=member,
            error=_(NOTHING_ISSUED).format(done=kind.done),
            skipped={line.object_id: line.reason for line in result.skipped},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    db.commit()
    flash(request, _done(kind, result))
    return redirect_to(f"/g/{ctx.group.slug}/loans/batch?kind={kind.key}&slip={result.loans[0].id}")


def _add(
    request: Request,
    ctx: GroupContext,
    db: Session,
    kind: LoanKind,
    form: BatchForm,
    lines: dict[uuid.UUID, RowValues],
    member: Membership | None,
    added: uuid.UUID,
) -> HTMLResponse:
    """Adds a found object to the rows, or tells why not.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session.
    :param kind: Kind of the objects.
    :param form: The sent form.
    :param lines: Rows so far.
    :param member: The chosen member, if any.
    :param added: Id of the object to add; one the group does not see is ignored.
    :return: The page.
    """
    target: LoanObject | None = kind.describe(db, ctx.group.id, [added]).get(added)
    if target is None:
        return render_batch(request, ctx, db, kind, form, lines, member=member)
    if added in lines:
        error = f"{target.label}: {_(ALREADY_LISTED)}"
    elif len(lines) >= MAX_MANY:
        error = _(TOO_MANY).format(max=MAX_MANY)
    else:
        return render_batch(
            request,
            ctx,
            db,
            kind,
            form,
            {**lines, added: RowValues()},
            member=member,
            message=_("{label} dazu.").format(label=target.label),
        )
    return render_batch(request, ctx, db, kind, form, lines, member=member, pick_error=error)


def _done(kind: LoanKind, result: ManyResult) -> str:
    """Tells what an issue did, for the toast.

    :param kind: Kind of the objects.
    :param result: What ``issue_many`` wrote.
    :return: German message, with every skipped object and its reason.
    """
    message = _("{what} an {name} {done}").format(
        what=kind.counted(len(result.loans)),
        name=result.loans[0].recipient_name,
        done=kind.done,
    )
    if result.parts:
        parts = ngettext("%(num)s Teil", "%(num)s Teile", len(result.parts)) % {
            "num": len(result.parts)
        }
        message = _("{message}, dazu {parts}").format(message=message, parts=parts)
    message += "."
    if result.skipped:
        named = "; ".join(f"{line.label}: {line.reason}" for line in result.skipped)
        message += " " + _("Nicht {done}: {reasons}").format(done=kind.done, reasons=named)
    return message
