# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages "Meine Ausrüstung" (#210): the items issued to the member asking, list and detail.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the group has the inventory on, the routes need ``inventar.eigene`` and no read permission.
The member confirms receipt and loan terms of new items here (#421): the list confirms all items
it shows as not yet confirmed with one click, the detail page one item. The form carries the
``terms_digest`` of the terms the page showed per item; terms changed in between are not
confirmed, the page shows the new text instead. An item no longer issued to the member (taken
back since the page was shown) confirms nothing either and leads back to the list.

On the detail page the member also reports damage or loss with a text and an optional photo
(#425, ``damage.py``); the page lists their reports of the item with the status, nothing of
costs or company. The item comes from the path through ``get_my_entry`` before the form is read,
so another member's or a returned item answers 404 like on the page itself.

The list offers the combined slip of everything the member has (#434, ``statement.pdf``, drawn by
``loans.statement_routes.statement_response``), scores included when the member may read them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupContext
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _
from tutti.loans.people import Recipient
from tutti.loans.service import TermsChangedError, own_loan_kinds
from tutti.loans.statement import count_open
from tutti.loans.statement_routes import statement_response
from tutti.models import ReportKind
from tutti.modules.inventar.access import InventoryOwnAccess
from tutti.modules.inventar.damage import MAX_REPORT_LENGTH, report
from tutti.modules.inventar.maintenance import REPORT_LABELS
from tutti.modules.inventar.mine import (
    MAX_CONFIRM,
    MINE_PATH,
    MyItem,
    confirm_items,
    my_item,
    my_items,
    unconfirmed_terms,
)
from tutti.modules.inventar.service import InventoryError
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/inventory", tags=["inventar"])

# Values of the field ``report_kind``
REPORT_VALUES = frozenset(kind.value for kind in ReportKind)
# Warning when an item of the form is no longer issued to the member (taken back meanwhile).
NOT_ISSUED = N_("Ein Gegenstand ist nicht mehr an dich ausgegeben, bitte prüf die Liste.")


@router.get("/mine", response_class=HTMLResponse)
def my_equipment(request: Request, ctx: InventoryOwnAccess, db: DbSession) -> HTMLResponse:
    """Lists the items issued to the member, the next return first.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The page, with a notice when nothing is issued and the confirmation of new items.
    """
    entries = my_items(db, ctx)
    # The combined slip also lists scores, so it is offered for those alone too
    statement = bool(entries) or (
        ctx.is_member
        and count_open(db, ctx, Recipient.of_membership(ctx.membership), own_loan_kinds(ctx)) > 0
    )
    return templates.TemplateResponse(
        request,
        "inventory/mine.html",
        {
            "ctx": ctx,
            "entries": entries,
            "unconfirmed": [entry for entry in entries if not entry.confirmed],
            "terms": unconfirmed_terms(entries),
            "statement": statement,
        },
    )


@router.get("/mine/statement.pdf", response_class=Response)
def my_statement(request: Request, ctx: InventoryOwnAccess, db: DbSession) -> Response:
    """Prints everything the member has of the group on one sheet (#434), never stored.

    Declared before ``/mine/{item_id}``, which would otherwise read ``statement.pdf`` as an id.
    Covers the kinds whose objects the member may see by name (``own_loan_kinds``): the items,
    and the scores with ``noten.lesen``.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The PDF.
    :raises HTTPException: 404 for an app admin without membership, 409 when nothing is open,
        429 above the limit ``slips``.
    """
    if not ctx.is_member:
        raise not_found()
    return statement_response(
        request, ctx, db, Recipient.of_membership(ctx.membership), own_loan_kinds(ctx)
    )


@router.post("/mine/confirm", response_model=None)
def confirm_my_equipment(
    request: Request,
    ctx: InventoryOwnAccess,
    db: DbSession,
    item: Annotated[list[uuid.UUID] | None, Form()] = None,
    terms: Annotated[list[str] | None, Form()] = None,
    back: Annotated[str, Form(max_length=10)] = "",
) -> Response:
    """Confirms receipt and loan terms of the items the page showed (#421).

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :param item: Ids of the items, one per item.
    :param terms: ``terms_digest`` shown for each item, in the same order.
    :param back: ``item`` when the detail page of a single item sent the form.
    :return: Redirect back to the page that sent the form.
    :raises HTTPException: 404 for an app admin without membership, 422 when items and digests
        do not pair up or are too many. An item no longer issued to the member confirms nothing
        and leads back to the list with a warning.
    """
    if not ctx.is_member:
        raise not_found()
    items = item or []
    digests = terms or []
    if len(items) != len(digests) or len(items) > MAX_CONFIRM:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _("Die Auswahl passt nicht."))
    target = f"/g/{ctx.group.slug}{MINE_PATH}"
    if back == "item" and len(items) == 1:
        target = f"{target}/{items[0]}"
    if not items:
        flash(request, _("Es gibt nichts zu bestätigen."), "info")
        return redirect_to(target)
    try:
        confirmed = confirm_items(db, ctx, list(zip(items, digests, strict=True)))
    except LookupError:
        # An item was taken back or reissued since the page was shown: nothing is confirmed,
        # and the list (the detail page of that item would be 404 now) shows the current state.
        db.rollback()
        flash(request, _(NOT_ISSUED), "warning")
        return redirect_to(f"/g/{ctx.group.slug}{MINE_PATH}")
    except TermsChangedError as error:
        db.rollback()
        flash(request, str(error), "warning")
        return redirect_to(target)
    db.commit()
    with_terms = any(entry.terms is not None for entry in confirmed)
    flash(
        request,
        _("Empfang und Leihbedingungen bestätigt.") if with_terms else _("Empfang bestätigt."),
    )
    return redirect_to(target)


def get_my_entry(item_id: uuid.UUID, ctx: InventoryOwnAccess, db: DbSession) -> MyItem:
    """Loads the item of the path as issued to the member, before a form is read.

    :param item_id: Id from the path.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :return: The item with its loan, terms and the member's reports.
    :raises HTTPException: 404 when the item is not issued to the member by this group (also for
        an app admin without membership).
    """
    try:
        return my_item(db, ctx, item_id)
    except LookupError:
        raise not_found() from None


MyEntryByPath = Annotated[MyItem, Depends(get_my_entry)]


def render_item(
    request: Request,
    ctx: GroupContext,
    entry: MyItem,
    *,
    report_kind: str = ReportKind.DAMAGE.value,
    description: str = "",
    error: str | None = None,
    error_field: str | None = None,
    choose_again: bool = False,
) -> HTMLResponse:
    """Renders the page of one issued item, with the message of a refused report at the form.

    :param request: Current request.
    :param ctx: Group context of the member.
    :param entry: The item with its loan.
    :param report_kind: Kind chosen in the report form.
    :param description: Text typed into the report form.
    :param error: Message of a refused report, 422 when given.
    :param error_field: Field the message belongs to (``report_kind``, ``description``,
        ``photo``), ``None`` for the report as a whole.
    :param choose_again: Whether a photo came with the refused report and was not the reason.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "inventory/mine_item.html",
        {
            "ctx": ctx,
            "entry": entry,
            "report_labels": REPORT_LABELS,
            "report_kind": report_kind,
            "description": description,
            "max_report_length": MAX_REPORT_LENGTH,
            "report_error": error,
            "report_error_field": error_field,
            "choose_again": choose_again,
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT if error else status.HTTP_200_OK,
    )


@router.get("/mine/{item_id}", response_class=HTMLResponse)
def my_equipment_item(
    request: Request, ctx: InventoryOwnAccess, entry: MyEntryByPath
) -> HTMLResponse:
    """Shows one item issued to the member with the fields a member may see.

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param entry: Item from the path, issued to the member.
    :return: The page, with the loan terms and the button to confirm while it is unconfirmed, the
        member's reports and the form to report damage or loss.
    """
    return render_item(request, ctx, entry)


@router.post("/mine/{item_id}/report", response_model=None)
def report_my_item(
    request: Request,
    ctx: InventoryOwnAccess,
    db: DbSession,
    entry: MyEntryByPath,
    # No length limit here: any unknown value gets the page with the message, not JSON
    report_kind: Annotated[str, Form()] = ReportKind.DAMAGE.value,
    description: Annotated[str, Form()] = "",
    photo: Annotated[UploadFile | None, File()] = None,
) -> Response:
    """Reports damage or loss of an item issued to the member, as an open repair (#425).

    :param request: Current request.
    :param ctx: Group context with ``inventar.eigene``.
    :param db: Database session of the request.
    :param entry: Item from the path, issued to the member.
    :param report_kind: ``damage`` or ``loss``.
    :param description: What happened.
    :param photo: Optional photo, at most ``MAX_UPLOAD_MB``.
    :return: Redirect to the item, or the page with the message at its field (422), also over
        the limits per item (``ReportLimitError``).
    :raises HTTPException: 404 for an item not issued to the member, 409 when the storage of the
        account is full, 429 above the limit ``reports``.
    """
    enforce(request, "reports", str(ctx.user.id))
    settings = request.app.state.settings
    error: str | None = None
    error_field: str | None = None
    # Browsers send an empty part without a name when no photo was chosen
    upload = photo if photo is not None and photo.filename else None
    try:
        kind = ReportKind(report_kind) if report_kind in REPORT_VALUES else None
        if kind is None:
            error, error_field = _("Bitte Schaden oder Verlust wählen."), "report_kind"
        else:
            report(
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
    except QuotaExceededError as quota:
        db.rollback()
        raise web_error(quota) from quota
    except LookupError:
        db.rollback()
        raise not_found() from None
    except InventoryError as refused:
        error, error_field = str(refused), refused.field
    except AttachmentFileError as refused:
        error, error_field = str(refused), "photo"
    if error is not None:
        db.rollback()
        try:
            entry = my_item(db, ctx, entry.item.id)
        except LookupError:
            raise not_found() from None
        return render_item(
            request,
            ctx,
            entry,
            report_kind=report_kind,
            description=description,
            error=error,
            error_field=error_field,
            choose_again=upload is not None and error_field != "photo",
        )
    db.commit()
    flash(request, _("Danke, deine Meldung ist beim Inventar eingegangen."))
    return redirect_to(f"/g/{ctx.group.slug}{MINE_PATH}/{entry.item.id}#meldungen")
