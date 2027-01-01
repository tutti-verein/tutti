# SPDX-License-Identifier: AGPL-3.0-or-later
"""API "Meine Ausrüstung" (#210): the items issued to the member the token belongs to.

A personal router of the module (``ModuleSpec.load_personal_api_routers``): the registry only
checks that the group has the inventory on, the routes need ``inventar.eigene`` and no read
permission. They return the same fields as the page, never purchase data, notes or location.
The app confirms receipt and loan terms of new items like the page (#421): it shows ``terms``
and sends back their ``terms_digest``, so terms changed in between answer 409 instead of being
confirmed unread. The member reports damage or loss of an item with a text and an optional photo
(#425, ``damage.py``); each item lists the member's own reports with their status, never costs,
company or notes of those who look after it. ``GET …/mine/statement`` draws the combined slip of
everything the member has (#434) as a PDF, scores included with ``noten.lesen``, never stored.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import Field

from tutti.access import refuse_assistant
from tutti.api.answers import UNCHANGED
from tutti.api.errors import refusal
from tutti.api.models import RequestModel, ResponseModel
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.conditions import Condition
from tutti.db import DbSession
from tutti.i18n import _
from tutti.loans.people import Recipient
from tutti.loans.service import TermsChangedError, own_loan_kinds
from tutti.loans.statement_routes import statement_response
from tutti.models import MaintenanceStatus, ReportKind
from tutti.modules.inventar.access import ApiInventoryOwnAccess
from tutti.modules.inventar.damage import (
    MAX_REPORT_LENGTH,
    MyReport,
    ReportLimitError,
    report,
)
from tutti.modules.inventar.mine import MAX_CONFIRM, MyItem, confirm_items, my_item, my_items
from tutti.modules.inventar.service import InventoryError
from tutti.quotas.guard import api_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.responses import json_with_etag

router = APIRouter(prefix="/api/v1/g/{slug}/inventory", tags=["inventar"])


class MyItemDetailOut(ResponseModel):
    """One filled extra field of the item's area."""

    label: str = Field(description="German name of the field, e.g. `Größe`")
    value: str


class MyItemTermsOut(ResponseModel):
    """Loan terms of the item's area as they apply now (#419)."""

    label: str = Field(description="German name of the scope, e.g. `Instrumente`")
    text: str = Field(description="Plain text; a line starting with `# ` is a heading")


class MyReportOut(ResponseModel):
    """Damage or loss the member reported about the item (#425), as the member may see it."""

    id: uuid.UUID = Field(description="Id of the maintenance record the report became")
    kind: ReportKind = Field(description="`damage` or `loss`")
    kind_label: str = Field(description="German name of the kind, `Schaden` or `Verlust`")
    description: str = Field(description="Text of the report as the member sent it")
    reported_on: date
    status: MaintenanceStatus = Field(description="`open`, `in_progress`, `done` or `deferred`")
    status_label: str = Field(description="German name of the status, e.g. `Offen`")
    done_on: date | None = Field(description="Day it was dealt with, empty before")


class MyItemOut(ResponseModel):
    """An item issued to the member, with the fields a member may see."""

    item_id: uuid.UUID
    number: str = Field(description="Inventory number")
    name: str
    area: str = Field(description="Key of the area, see `AreaOut.key`")
    area_label: str = Field(description="German name of the area")
    category_name: str | None
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    details: list[MyItemDetailOut] = Field(
        description="Filled extra fields of the area, in the order of the area"
    )
    quantity: int = Field(
        description="Units the member has of the item; above 1 only for a stock (#483), summed "
        "over every handover; issued_on, due_on and condition_out are those of the loan due first"
    )
    unit: str = Field(description="Unit of the quantity, e.g. Stück")
    issued_on: date
    due_on: date | None = Field(description="Planned return, empty when none was agreed")
    overdue: bool = Field(description="The planned return lies before today")
    condition_out: Condition | None = Field(
        description="Condition when it was issued, a key of the list (new, very_good, good, used, "
        "needs_repair, defective); empty without one"
    )
    confirmed_at: datetime | None = Field(
        description="When the member confirmed receipt and loan terms in the app, empty before "
        "and while one of several handovers of a stock is not confirmed"
    )
    confirmed_terms: str | None = Field(
        description="Text of the loan terms the member confirmed, as it read then; empty before "
        "the confirmation and when there were no terms"
    )
    terms: MyItemTermsOut | None = Field(
        description="Loan terms of the item's area that apply now, empty when the group keeps none"
    )
    terms_digest: str = Field(
        description="SHA-256 of `terms.text` (of an empty text without terms) as 64 hex digits; "
        "send it back to confirm"
    )
    reports: list[MyReportOut] = Field(
        description="Damage and loss the member reported about the item, the newest first"
    )


class ConfirmLineInput(RequestModel):
    """One item to confirm, with the terms the member was shown."""

    item_id: uuid.UUID
    terms_digest: str = Field(
        min_length=64,
        max_length=64,
        pattern="^[0-9a-f]{64}$",
        description="`terms_digest` of the item as last read",
    )


class ConfirmInput(RequestModel):
    """Items whose receipt and loan terms the member confirms."""

    items: list[ConfirmLineInput] = Field(min_length=1, max_length=MAX_CONFIRM)


def my_report_out(sent: MyReport) -> MyReportOut:
    """Builds the answer for one report of the member.

    :param sent: The report.
    :return: Fields the member may see.
    """
    return MyReportOut(
        id=sent.id,
        kind=sent.kind,
        kind_label=sent.kind_label,
        description=sent.text,
        reported_on=sent.reported_on,
        status=sent.status,
        status_label=sent.status_label,
        done_on=sent.done_on,
    )


def my_item_out(entry: MyItem) -> MyItemOut:
    """Builds the answer for one issued item.

    :param entry: The item with its loan.
    :return: Fields a member may see.
    """
    item = entry.item
    return MyItemOut(
        item_id=item.id,
        number=item.number,
        name=item.name,
        area=item.area,
        area_label=entry.area_label,
        category_name=item.category.name if item.category is not None else None,
        manufacturer=item.manufacturer,
        model=item.model,
        serial_number=item.serial_number,
        details=[MyItemDetailOut(label=label, value=value) for label, value in entry.details],
        quantity=entry.quantity,
        unit=item.unit,
        issued_on=entry.loan.issued_on,
        due_on=entry.loan.due_on,
        overdue=entry.overdue,
        condition_out=entry.loan.condition_out,
        # Several handovers of one stock: open until every loan is confirmed (#483, #1444)
        confirmed_at=entry.loan.confirmed_at if entry.confirmed else None,
        confirmed_terms=entry.loan.confirmed_terms if entry.confirmed else None,
        terms=MyItemTermsOut(label=entry.terms[0], text=entry.terms[1]) if entry.terms else None,
        terms_digest=entry.terms_digest,
        reports=[my_report_out(sent) for sent in entry.reports],
    )


def get_my_entry(item_id: uuid.UUID, ctx: ApiInventoryOwnAccess, db: DbSession) -> MyItem:
    """Loads the item of the path as issued to the member, before the body is read.

    :param item_id: Id from the path.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The item with its loan.
    :raises HTTPException: 404 when the item is not issued to the member by this group (also for
        an app admin without membership).
    """
    try:
        return my_item(db, ctx, item_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None


MyEntryByPath = Annotated[MyItem, Depends(get_my_entry)]


@router.get("/mine", response_model=list[MyItemOut], responses=UNCHANGED)
def get_my_equipment(request: Request, ctx: ApiInventoryOwnAccess, db: DbSession) -> Response:
    """Lists the items the group issued to the member and has not taken back.

    :param request: Current request, with ``If-None-Match`` when the app has an answer.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The items, the next return first; empty for an app admin without membership.
    """
    return json_with_etag(request, [my_item_out(entry) for entry in my_items(db, ctx)])


@router.get(
    "/mine/statement",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The combined slip as PDF"}
    },
)
def get_my_statement(request: Request, ctx: ApiInventoryOwnAccess, db: DbSession) -> Response:
    """Draws everything the group lent to the member on one sheet (#434), never stored.

    One section per kind whose objects the member may see by name: the items, and the score sets
    with ``noten.lesen``; with the loan terms of every scope involved and the lines to sign when
    the group prints them on its slips. Declared before the routes with an item id.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The PDF.
    :raises HTTPException: 404 for an app admin without membership, 409 when nothing is open,
        429 above the limit ``slips``.
    """
    if not ctx.is_member:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return statement_response(
        request, ctx, db, Recipient.of_membership(ctx.membership), own_loan_kinds(ctx)
    )


@router.post("/mine/confirm")
def confirm_my_equipment(
    body: ConfirmInput, ctx: ApiInventoryOwnAccess, db: DbSession
) -> list[MyItemOut]:
    """Confirms receipt and loan terms of items issued to the member, all or none (#421).

    :param body: The items with the digest of the terms shown for each.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The items as they are now, in the order given; confirmed before stays as it was.
    :raises HTTPException: 403 for a call through the MCP server (an assistant never confirms for
        a person), 404 for an item not issued to the member (also for an app admin without
        membership), 409 with code ``terms_changed`` when the terms of an item changed.
    """
    # Confirming receipt and terms is a signature of the person, an assistant never gives it (#862)
    refuse_assistant(ctx, _("Das Bestätigen der Ausrüstung"))
    try:
        confirmed = confirm_items(
            db, ctx, [(line.item_id, line.terms_digest) for line in body.items]
        )
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except TermsChangedError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from None
    db.commit()
    return [my_item_out(entry) for entry in confirmed]


@router.post("/mine/{item_id}/reports", status_code=status.HTTP_201_CREATED)
def report_my_item(
    request: Request,
    ctx: ApiInventoryOwnAccess,
    db: DbSession,
    entry: MyEntryByPath,
    kind: Annotated[ReportKind, Form()],
    description: Annotated[str, Form(min_length=1, max_length=MAX_REPORT_LENGTH)],
    photo: Annotated[UploadFile | None, File()] = None,
) -> MyReportOut:
    """Reports damage or loss of an item issued to the member, as an open repair (#425).

    The repair belongs to the primary group of the item, also when a partner group issued it. A
    photo is stored without its metadata (EXIF, GPS) like every photo of an item.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :param entry: Item from the path, issued to the member.
    :param kind: ``damage`` or ``loss``.
    :param description: What happened.
    :param photo: Optional photo, at most ``MAX_UPLOAD_MB``.
    :return: The report as the member sees it.
    :raises HTTPException: 404 for an item not issued to the member (also for an app admin without
        membership), 422 for an empty text or a photo that is no picture, 409 (code
        ``quota_exceeded``) when the storage of the account is full, 409 (code
        ``too_many_reports``) for a fourth open report of the member about the item or an
        eleventh photo of reports of the item, 429 above the limit ``reports``.
    """
    enforce(request, "reports", str(ctx.user.id))
    settings = request.app.state.settings
    upload = photo if photo is not None and photo.filename else None
    try:
        sent = report(
            db,
            settings,
            entry.item,
            ctx.membership,
            kind,
            description,
            user=ctx.user,
            photo=read_upload(upload.file, settings) if upload is not None else None,
            filename=upload.filename if upload is not None else None,
        )
    except QuotaExceededError as error:
        db.rollback()
        raise api_error(error) from error
    except ReportLimitError as error:
        db.rollback()
        raise refusal(status.HTTP_409_CONFLICT, error) from None
    except AttachmentFileError as error:
        db.rollback()
        error.field = "photo"
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from None
    except InventoryError as error:
        db.rollback()
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from None
    except LookupError:
        db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    db.commit()
    return my_report_out(sent)
