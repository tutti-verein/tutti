# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the cash registers of an event (#698) below ``/g/{slug}/organisation``.

A project lists its registers (``/projects/{id}/cash``); a register has a page with its counts,
expenses, result and confirmations (``/cash-registers/{id}``) and a form for counting that fits a
phone: one number per note and coin, the sum below it as one types. The rules live in ``cash.py``,
the PDF in ``cash_pdf.py``.

A personal router of the module (``ModuleSpec.load_personal_routers``): the registry only checks
that the module is on, ``OrganisationCashAccess`` lets through ``organisation.kasse`` or the own
tasks, and every route loads the register with ``cash.register_for``. For somebody it is none of
their business the answer is 404, like for a register that does not exist. Setting up, deleting and
opening again need ``organisation.kasse``. Every form names the version of the register it was
made on, so nobody decides on figures that changed meanwhile.
"""

import uuid
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi import status as http_status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from tutti.access import GroupContext, refuse_assistant
from tutti.accounting_sources.kinds import BookingChoices
from tutti.accounting_sources.service import booking_choices, state_of
from tutti.attachment_files import AttachmentFileError, read_upload
from tutti.clock import now, to_local
from tutti.db import DbSession
from tutti.filestore import file_store
from tutti.flash import flash, flash_refusal
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    PlanningCashCount,
    PlanningCashRegister,
    PlanningProject,
    Sphere,
    TaxKey,
)
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import (
    READ,
    OrganisationCashAccess,
    OrganisationCashSetupAccess,
)
from tutti.modules.organisation.accounting import CASH_SOURCE
from tutti.modules.organisation.cash_pdf import denomination_label, load_sheet, render_sheet
from tutti.modules.organisation.document_routes import FILE_HEADERS
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.routes import project_path
from tutti.modules.organisation.seen_form import outdated
from tutti.modules.organisation.service import MAX_NOTE, Person, PlanningError, project_in_group
from tutti.modules.organisation.shifts import areas
from tutti.modules.organisation.task_routes import _uuid
from tutti.purchase import PurchaseError, format_cost, parse_cost
from tutti.quotas.guard import web_error
from tutti.quotas.usage import QuotaExceededError
from tutti.ratelimit import enforce
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# Selections for people a form always offers, and empty lines below the kinds of income
PEOPLE_ROWS = 2
SPARE_LINES = 2
# Lists of a register and a count whose rows have a message each, by the name of the list
ROW_FIELDS = {"lines": "line", "pieces": "piece"}
# The other fields of such a row, by what the service calls them
CELL_FIELDS = {"ledger_account_id": "_ledger", "sphere": "_sphere", "tax_key": "_tax"}


# --- Forms --------------------------------------------------------------------------------------


class RegisterForm(BaseModel):
    """Fields of a register, as text; the kinds of income are parallel lists."""

    name: str = Field("", max_length=1000)
    area_id: str = Field("", max_length=50)
    money_account_id: str = Field("", max_length=50)
    person: list[str] = Field(default_factory=list, max_length=20)
    names: str = Field("", max_length=2000)
    version: str = Field("", max_length=20)
    line_id: list[str] = Field(default_factory=list, max_length=40)
    line_text: list[str] = Field(default_factory=list, max_length=40)
    line_ledger: list[str] = Field(default_factory=list, max_length=40)
    line_sphere: list[str] = Field(default_factory=list, max_length=40)
    line_tax: list[str] = Field(default_factory=list, max_length=40)

    def rows(self) -> list[dict[str, str]]:
        """Pairs the lists, without the lines left empty.

        :return: ``id``, ``text``, ``ledger``, ``sphere`` and ``tax`` per line.
        """
        columns = (self.line_id, self.line_ledger, self.line_sphere, self.line_tax)
        rows = []
        for index, text in enumerate(self.line_text):
            values = [column[index] if index < len(column) else "" for column in columns]
            if text.strip() or any(values):
                rows.append(
                    {
                        "text": text,
                        **dict(zip(("id", "ledger", "sphere", "tax"), values, strict=True)),
                    }
                )
        return rows


class CountForm(BaseModel):
    """Fields of a count, as text; ``piece`` has one number per note and coin in their order."""

    kind: str = Field("", max_length=16)
    piece: list[str] = Field(default_factory=list, max_length=30)
    amount: str = Field("", max_length=30)
    day: str = Field("", max_length=10)
    time: str = Field("", max_length=8)
    person: list[str] = Field(default_factory=list, max_length=20)
    names: str = Field("", max_length=2000)
    note: str = Field("", max_length=2000)
    version: str = Field("", max_length=20)


class SplitForm(BaseModel):
    """Shares of the income by line, parallel lists, and what the split rests on."""

    line: list[str] = Field(default_factory=list, max_length=40)
    share: list[str] = Field(default_factory=list, max_length=40)
    basis: str = Field("", max_length=2000)
    version: str = Field("", max_length=20)


# --- Loading and paths --------------------------------------------------------------------------


def get_register(
    cash_register_id: uuid.UUID, ctx: OrganisationCashAccess, db: DbSession
) -> PlanningCashRegister:
    """Loads the register of the path if the member may see it.

    :param cash_register_id: Id from the path.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session of the request.
    :return: The register with its parts.
    :raises HTTPException: 404 for one of another group or one that is none of their business.
    """
    try:
        return cash.register_for(db, ctx, cash_register_id)
    except LookupError:
        raise not_found() from None


RegisterByPath = Annotated[PlanningCashRegister, Depends(get_register)]


def _project(db: DbSession, ctx: GroupContext, project_id: uuid.UUID) -> PlanningProject:
    """Loads a project of the group.

    :param db: Database session.
    :param ctx: Group context.
    :param project_id: Its id.
    :return: The project.
    :raises HTTPException: 404 for one of another group.
    """
    try:
        return project_in_group(db, ctx.group, project_id)
    except LookupError:
        raise not_found() from None


def cash_path(ctx: GroupContext, project: PlanningProject) -> str:
    """Builds the path of the registers of a project.

    :param ctx: Group context.
    :param project: The project.
    :return: ``/g/<slug>/organisation/projects/<id>/cash``.
    """
    return f"{project_path(ctx, project)}/cash"


def register_path(ctx: GroupContext, register: PlanningCashRegister) -> str:
    """Builds the path of a register.

    :param ctx: Group context.
    :param register: The register.
    :return: ``/g/<slug>/organisation/cash-registers/<id>``.
    """
    return f"/g/{ctx.group.slug}/organisation/cash-registers/{register.id}"


# --- Reading forms ------------------------------------------------------------------------------


def _version(text: str) -> int:
    """Reads the version a form was made on.

    :param text: Hidden field.
    :return: The version; one that cannot be read matches none.
    """
    return int(text) if text.isascii() and text.isdigit() else 0


def _read_people(chosen: list[str], names: str) -> list[Person]:
    """Reads members and names of a form.

    :param chosen: Memberships of the selections, empty ones are left out.
    :param names: Further names, separated by commas.
    :return: People in their order.
    :raises PlanningError: For a membership that cannot be read.
    """
    message = _("Dieses Mitglied gehört nicht zur Gruppe.")
    members = [_uuid(each, "people", message) for each in chosen]
    people = [Person(membership_id=each) for each in members if each is not None]
    return people + [Person(name=each.strip()) for each in names.split(",") if each.strip()]


def _shown_people(people: list[tuple[uuid.UUID | None, str]]) -> tuple[list[str], str]:
    """Turns stored people into the fields of a form.

    :param people: Membership and name.
    :return: Memberships of the selections and the names without one.
    """
    chosen = [str(member) for member, __ in people if member is not None]
    return chosen, ", ".join(name for member, name in people if member is None)


def _errors(error: PlanningError, default: str = "form") -> dict[str, str]:
    """Turns a refused value into the message at its field.

    :param error: The error of the service or of reading the form.
    :param default: Field of a message that names none.
    :return: Message by field. A path into a list (``lines.2.text``) is one row of the form.
    """
    name, _dot, rest = (error.field or default).partition(".")
    if rest and name in ROW_FIELDS:
        row, _dot, cell = rest.partition(".")
        name = f"{ROW_FIELDS[name]}{CELL_FIELDS.get(cell, '')}_{row}"
    return {"split" if name == "shares" else name: str(error)}


def _read_register(
    form: RegisterForm, register: PlanningCashRegister | None, choices: BookingChoices | None
) -> cash.RegisterValues:
    """Reads the form of a register.

    Without books the form does not show accounts and tax keys; then those stored stay.

    :param form: The sent form.
    :param register: The register it changes.
    :param choices: What the books offer, ``None`` without books.
    :return: The values.
    :raises PlanningError: For a field that cannot be read.
    """
    lines = []
    stored = {str(line.id): line for line in register.lines} if register is not None else {}
    for index, row in enumerate(form.rows()):
        name = f"line_{index}"
        kept = stored.get(row["id"])
        if choices is None and kept is not None:
            ledger, sphere, tax = kept.ledger_account_id, kept.sphere, kept.tax_key
        else:
            ledger = _uuid(row["ledger"], name, _("Dieses Sachkonto gibt es nicht."))
            try:
                sphere = Sphere(row["sphere"]) if row["sphere"] else None
                tax = TaxKey(row["tax"]) if row["tax"] else None
            except ValueError:
                raise PlanningError(_("Bitte wähle einen Eintrag der Liste."), name) from None
        lines.append(
            cash.LineValues(row["text"], ledger, sphere, tax, kept.id if kept is not None else None)
        )
    money = _uuid(form.money_account_id, "money_account_id", _("Dieses Geldkonto gibt es nicht."))
    if choices is None and register is not None:
        money = register.money_account_id
    return cash.RegisterValues(
        name=form.name,
        lines=lines,
        people=_read_people(form.person, form.names),
        area_id=_uuid(form.area_id, "area_id", _("Diesen Bereich gibt es im Projekt nicht.")),
        money_account_id=money,
    )


def _read_money(text: str, field: str) -> Decimal | None:
    """Reads an amount.

    :param text: As typed.
    :param field: Form field for the message.
    :return: The amount, ``None`` when empty.
    :raises PlanningError: When it is no amount.
    """
    try:
        return parse_cost(text)
    except PurchaseError:
        raise PlanningError(_("Bitte einen gültigen Betrag angeben."), field) from None


def _read_count(form: CountForm) -> cash.CountValues:
    """Reads the form of a count.

    :param form: The sent form.
    :return: The values.
    :raises PlanningError: For a field that cannot be read.
    """
    try:
        kind = CashCountKind(form.kind)
    except ValueError:
        raise PlanningError(_("Bitte wähle einen Eintrag der Liste."), "kind") from None
    pieces = {}
    for value, text in zip(cash.DENOMINATIONS, form.piece, strict=False):
        text = text.strip()
        if not text:
            continue
        if not (text.isascii() and text.isdigit() and len(text) <= 9):
            raise PlanningError(_("Bitte die Anzahl als ganze Zahl angeben."), f"piece_{value}")
        pieces[value] = int(text)
    amount = _read_money(form.amount, "amount")
    if not pieces and amount is None and kind != CashCountKind.FLOAT:
        raise PlanningError(_("Bitte die Scheine und Münzen zählen."), "pieces")
    try:
        moment = datetime.combine(
            date.fromisoformat(form.day), time.fromisoformat(form.time)
        ).astimezone()
    except ValueError:
        raise PlanningError(_("Bitte Tag und Uhrzeit der Zählung angeben."), "counted_at") from None
    return cash.CountValues(
        kind=kind,
        pieces=pieces,
        amount=amount,
        counted_at=moment,
        people=_read_people(form.person, form.names),
        note=form.note,
    )


# --- The registers of a project -----------------------------------------------------------------


@router.get("/projects/{project_id}/cash", response_class=HTMLResponse)
def cash_registers_page(
    request: Request, ctx: OrganisationCashAccess, db: DbSession, project_id: uuid.UUID
) -> HTMLResponse:
    """Lists the registers of a project the member asking may see, with their figures.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param project_id: Project of the path.
    :return: The page.
    :raises HTTPException: 404 for another group's project and for a member who works at none of
        its registers.
    """
    project = _project(db, ctx, project_id)
    views = [cash.view_of(db, ctx, each) for each in cash.registers_of(db, ctx, project)]
    can_manage = cash.may_manage(ctx)
    if not views and not can_manage:
        raise not_found()
    return templates.TemplateResponse(
        request,
        "organisation/cash.html",
        {
            "ctx": ctx,
            "project": project,
            "views": views,
            "totals": cash.totals(views),
            "status_labels": cash.STATUS_LABELS,
            "can_manage": can_manage,
            "can_read": ctx.can(READ),
            "project_url": project_path(ctx, project),
            "mine_url": f"/g/{ctx.group.slug}/organisation/mine",
            "base": cash_path(ctx, project),
            "registers_url": f"/g/{ctx.group.slug}/organisation/cash-registers",
            "view": "project",
        },
    )


def _render_form(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    project: PlanningProject,
    form: RegisterForm,
    register: PlanningCashRegister | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Shows the form of a register.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param project: Its project.
    :param form: Values to show.
    :param register: The register it changes, ``None`` for a new one.
    :param errors: Messages by field.
    :return: The page, with 422 when something was refused.
    """
    rows = form.rows()
    empty = {"id": "", "text": "", "ledger": "", "sphere": "", "tax": ""}
    spare = min(SPARE_LINES if rows else SPARE_LINES + 1, cash.MAX_LINES - len(rows))
    return templates.TemplateResponse(
        request,
        "organisation/cash_form.html",
        {
            "ctx": ctx,
            "project": project,
            "register": register,
            "values": form,
            "rows": rows + [empty] * spare,
            "chosen": form.person + [""] * (PEOPLE_ROWS - len(form.person)),
            "members": cash.people_choices(db, ctx, register),
            "areas": areas(db, project),
            "choices": booking_choices(db, ctx.group),
            "errors": errors or {},
            "action": register_path(ctx, register) if register else cash_path(ctx, project),
            "back": register_path(ctx, register) if register else cash_path(ctx, project),
            "max_name": cash.MAX_NAME,
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


@router.get("/projects/{project_id}/cash/new", response_class=HTMLResponse)
def new_cash_register(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, project_id: uuid.UUID
) -> HTMLResponse:
    """Shows the form for a new register.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project_id: Project of the path.
    :return: The page.
    """
    return _render_form(request, ctx, db, _project(db, ctx, project_id), RegisterForm())


@router.post("/projects/{project_id}/cash", response_model=None)
def create_cash_register(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    project_id: uuid.UUID,
    form: Annotated[RegisterForm, Form()],
) -> Response:
    """Adds a register to a project.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param project_id: Project of the path.
    :param form: The sent form.
    :return: Redirect to the register, or the form with the error at its field.
    """
    project = _project(db, ctx, project_id)
    try:
        values = _read_register(form, None, booking_choices(db, ctx.group))
        register = cash.create_register(db, ctx.group, project, values)
    except PlanningError as error:
        db.rollback()
        return _render_form(request, ctx, db, project, form, errors=_errors(error))
    db.commit()
    flash(request, _("Kasse „{name}“ angelegt.").format(name=register.name))
    return redirect_to(register_path(ctx, register))


# --- A register ---------------------------------------------------------------------------------


def _render_register(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    register: PlanningCashRegister,
    split: SplitForm | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Shows the page of a register.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param register: The register.
    :param split: A refused split, to show again.
    :param errors: Its messages by field.
    :return: The page, with 422 when a split was refused.
    """
    project = db.get_one(PlanningProject, register.project_id)
    view = cash.view_of(db, ctx, register)
    base = register_path(ctx, register)
    choices = booking_choices(db, ctx.group)
    shown = [format_cost(share) for share in view.shares]
    if split is not None:
        typed = dict(zip(split.line, split.share, strict=False))
        shown = [typed.get(str(line.id), "") for line in register.lines]
    return templates.TemplateResponse(
        request,
        "organisation/cash_register.html",
        {
            "ctx": ctx,
            "project": project,
            "register": register,
            "cash": view,
            "files": cash.files_of(db, [register]),
            "accounting": state_of(db, ctx, CASH_SOURCE, register.id) if not view.is_open else None,
            "status_labels": cash.STATUS_LABELS,
            "count_labels": cash.COUNT_LABELS,
            "kinds_open": [
                kind.value
                for kind in CashCountKind
                if kind == CashCountKind.SKIM or all(each.kind != kind for each in register.counts)
            ],
            "money_account": next(
                (
                    each.label
                    for each in (choices.money_accounts if choices else ())
                    if each.id == register.money_account_id
                ),
                "",
            ),
            "split_values": shown,
            "split_basis": split.basis if split is not None else register.split_basis or "",
            "missing": cash.shown_missing(view.missing) if view.missing else "",
            "errors": errors or {},
            "confirmations": cash.CONFIRMATIONS,
            "counted_only": bool(register.confirmations)
            and all(each.counted for each in register.confirmations),
            "to_local": to_local,
            "base": base,
            "back": cash_path(ctx, project),
            "history_url": f"{base}/history" if view.can_manage and ctx.can(READ) else None,
            "max_text": cash.MAX_TEXT,
            "max_note": cash.MAX_NOTE,
            "accept": "image/*,application/pdf",
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


@router.get("/cash-registers/{cash_register_id}", response_class=HTMLResponse)
def cash_register_page(
    request: Request, ctx: OrganisationCashAccess, db: DbSession, register: RegisterByPath
) -> HTMLResponse:
    """Shows a register: counts, expenses, result, split and confirmations.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The page.
    """
    return _render_register(request, ctx, db, register)


@router.get("/cash-registers/{cash_register_id}/edit", response_class=HTMLResponse)
def edit_cash_register(
    request: Request, ctx: OrganisationCashSetupAccess, db: DbSession, register: RegisterByPath
) -> HTMLResponse:
    """Shows the form of a register.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :return: The page.
    """
    chosen, names = _shown_people([(each.membership_id, each.name) for each in register.people])
    form = RegisterForm(
        name=register.name,
        area_id=str(register.area_id or ""),
        money_account_id=str(register.money_account_id or ""),
        person=chosen,
        names=names,
        version=str(register.version),
        line_id=[str(line.id) for line in register.lines],
        line_text=[line.text for line in register.lines],
        line_ledger=[str(line.ledger_account_id or "") for line in register.lines],
        line_sphere=[line.sphere.value if line.sphere else "" for line in register.lines],
        line_tax=[line.tax_key.value if line.tax_key else "" for line in register.lines],
    )
    project = db.get_one(PlanningProject, register.project_id)
    return _render_form(request, ctx, db, project, form, register)


@router.post("/cash-registers/{cash_register_id}", response_model=None)
def update_cash_register(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    form: Annotated[RegisterForm, Form()],
) -> Response:
    """Changes name, people, kinds of income and accounts of a register.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param form: The sent form.
    :return: Redirect to the register, or the form with the error at its field.
    """
    project = db.get_one(PlanningProject, register.project_id)
    try:
        values = _read_register(form, register, booking_choices(db, ctx.group))
        cash.update_register(db, ctx.group, register, values, _version(form.version))
    except PlanningError as error:
        db.rollback()
        errors = outdated(error, form, register.version) or _errors(error)
        return _render_form(request, ctx, db, project, form, register, errors)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Kasse gespeichert."))
    return redirect_to(register_path(ctx, register))


def _change(
    request: Request,
    db: DbSession,
    target: str,
    change: Callable[[], object],
    message: str,
    done: str | None = None,
    *,
    keep_text: bool = False,
) -> Response:
    """Runs a change of a register and goes back to a page, with a message either way.

    :param request: Current request.
    :param db: Database session.
    :param target: Page to go back to.
    :param change: The change.
    :param message: What to say when it worked.
    :param done: Page to open then instead of ``target``.
    :param keep_text: Whether it comes from a dialog with a text, see ``flash_refusal``.
    :return: The redirect.
    :raises HTTPException: 404 when the thing is gone, 409 when the storage is full.
    """
    try:
        change()
    except (PlanningError, AttachmentFileError) as error:
        db.rollback()
        flash_refusal(request, error, getattr(error, "field", None) or None, keep_text=keep_text)
        return redirect_to(target)
    except QuotaExceededError as error:
        db.rollback()
        raise web_error(error) from error
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, message)
    return redirect_to(done or target)


@router.post("/cash-registers/{cash_register_id}/delete", response_model=None)
def delete_cash_register(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Deletes an open register with everything counted.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param version: Version the page showed.
    :return: Redirect to the registers of the project.
    """
    project = db.get_one(PlanningProject, register.project_id)
    settings = request.app.state.settings
    return _change(
        request,
        db,
        register_path(ctx, register),
        lambda: cash.delete_register(db, settings, register, _version(version)),
        _("Kasse gelöscht."),
        cash_path(ctx, project),
    )


# --- Counts -------------------------------------------------------------------------------------


def _render_count(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    register: PlanningCashRegister,
    form: CountForm,
    count: PlanningCashCount | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Shows the form of a count.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param register: Its register.
    :param form: Values to show.
    :param count: The count it corrects, ``None`` for a new one.
    :param errors: Messages by field.
    :return: The page, with 422 when something was refused.
    """
    base = register_path(ctx, register)
    typed = form.piece + [""] * len(cash.DENOMINATIONS)
    try:
        kind = CashCountKind(form.kind)
    except ValueError:
        kind = CashCountKind.FINAL
    return templates.TemplateResponse(
        request,
        "organisation/cash_count.html",
        {
            "ctx": ctx,
            "register": register,
            "count": count,
            "kind": kind,
            "kind_label": cash.COUNT_LABELS[kind],
            "values": form,
            "pieces": [
                {
                    "value": value,
                    "label": denomination_label(value),
                    "number": number,
                    "note": value in cash.NOTES,
                }
                for value, number in zip(cash.DENOMINATIONS, typed, strict=False)
            ],
            "chosen": form.person + [""] * (PEOPLE_ROWS - len(form.person)),
            "members": cash.people_choices(db, ctx, register),
            "errors": errors or {},
            "action": f"{base}/counts/{count.id}" if count else f"{base}/counts",
            "back": base,
            "max_pieces": cash.MAX_PIECES,
            "max_note": cash.MAX_NOTE,
            "view": "project",
        },
        status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT if errors else 200,
    )


@router.get("/cash-registers/{cash_register_id}/counts/new", response_class=HTMLResponse)
def new_cash_count(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    kind: Annotated[CashCountKind, Query()] = CashCountKind.FINAL,
) -> Response:
    """Shows the form for counting, with the member asking as the first who counts.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param kind: What is counted.
    :return: The page; a closed register redirects to its page.
    """
    if register.status == CashRegisterStatus.CLOSED:
        return redirect_to(register_path(ctx, register))
    moment = now()
    form = CountForm(
        kind=kind.value,
        day=moment.date().isoformat(),
        time=moment.strftime("%H:%M"),
        person=[str(ctx.membership.id)] if ctx.is_member else [],
        version=str(register.version),
    )
    return _render_count(request, ctx, db, register, form)


def _count(register: PlanningCashRegister, count_id: uuid.UUID) -> PlanningCashCount:
    """Finds the count of the path in its register.

    :param register: The register.
    :param count_id: Id from the path.
    :return: The count.
    :raises HTTPException: 404 when the register has none with this id.
    """
    found = next((each for each in register.counts if each.id == count_id), None)
    if found is None:
        raise not_found()
    return found


@router.get(
    "/cash-registers/{cash_register_id}/counts/{cash_count_id}/edit", response_class=HTMLResponse
)
def edit_cash_count(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_count_id: uuid.UUID,
) -> Response:
    """Shows the form of a count to correct it.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_count_id: The count.
    :return: The page; a closed register redirects to its page.
    """
    count = _count(register, cash_count_id)
    if register.status == CashRegisterStatus.CLOSED:
        return redirect_to(register_path(ctx, register))
    chosen, names = _shown_people([(each.membership_id, each.name) for each in count.people])
    moment = to_local(count.counted_at)
    form = CountForm(
        kind=count.kind.value,
        # An empty register counted as such shows its zeros, else it could not be saved again
        piece=[
            str(count.pieces.get(str(value), "" if count.amount else 0))
            for value in cash.DENOMINATIONS
        ],
        amount="" if count.pieces else format_cost(count.amount),
        day=moment.date().isoformat(),
        time=moment.strftime("%H:%M"),
        person=chosen,
        names=names,
        note=count.note or "",
        version=str(register.version),
    )
    return _render_count(request, ctx, db, register, form, count)


def _save_count(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    register: PlanningCashRegister,
    form: CountForm,
    count: PlanningCashCount | None = None,
) -> Response:
    """Records or corrects a count.

    Adding one does not ask for the version: two people may count at the same time.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param register: The register.
    :param form: The sent form.
    :param count: The count to correct.
    :return: Redirect to the register, or the form with the error at its field.
    :raises HTTPException: 404 when the register or the count is gone.
    """
    count_id = count.id if count is not None else None
    version = _version(form.version) if count is not None else None
    try:
        saved = cash.save_count(db, ctx, register, _read_count(form), count_id, version)
    except PlanningError as error:
        db.rollback()
        errors = outdated(error, form, register.version) or _errors(error)
        return _render_count(request, ctx, db, register, form, count, errors)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("{kind} gespeichert.").format(kind=cash.COUNT_LABELS[saved.kind]))
    return redirect_to(register_path(ctx, register))


@router.post("/cash-registers/{cash_register_id}/counts", response_model=None)
def add_cash_count(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    form: Annotated[CountForm, Form()],
) -> Response:
    """Records a count.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param form: The sent form.
    :return: Redirect to the register, or the form with the error at its field.
    """
    return _save_count(request, ctx, db, register, form)


@router.post("/cash-registers/{cash_register_id}/counts/{cash_count_id}", response_model=None)
def update_cash_count(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_count_id: uuid.UUID,
    form: Annotated[CountForm, Form()],
) -> Response:
    """Corrects a count.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_count_id: The count.
    :param form: The sent form.
    :return: Redirect to the register, or the form with the error at its field.
    """
    return _save_count(request, ctx, db, register, form, _count(register, cash_count_id))


@router.post(
    "/cash-registers/{cash_register_id}/counts/{cash_count_id}/delete", response_model=None
)
def delete_cash_count(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_count_id: uuid.UUID,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Deletes a count.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_count_id: The count.
    :param version: Version the page showed.
    :return: Redirect to the register.
    """
    return _change(
        request,
        db,
        register_path(ctx, register),
        lambda: cash.delete_count(db, register, cash_count_id, _version(version)),
        _("Zählung gelöscht."),
    )


# --- Expenses and files -------------------------------------------------------------------------


def _save_expense(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    register: PlanningCashRegister,
    text: str,
    amount: str,
    file: UploadFile | None,
    expense_id: uuid.UUID | None = None,
    remove_receipt: bool = False,
    version: int | None = None,
) -> Response:
    """Records or corrects an expense of a register.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param register: The register.
    :param text: What was bought.
    :param amount: What it cost, as typed.
    :param file: Photo or PDF of the receipt.
    :param expense_id: The expense to correct.
    :param remove_receipt: Take the receipt away.
    :param version: Version the page showed.
    :return: Redirect to the register.
    """
    settings = request.app.state.settings
    has_file = file is not None and bool(file.filename)
    if has_file:
        enforce(request, "upload", str(ctx.user.id))

    def save() -> None:
        """Reads the form and saves the expense."""
        paid = _read_money(amount, "amount")
        if paid is None:
            raise PlanningError(_("Bitte einen gültigen Betrag angeben."), "amount")
        upload = (
            cash.Upload(read_upload(file.file, settings), file.filename)
            if has_file and file is not None
            else None
        )
        cash.save_expense(
            db,
            ctx,
            settings,
            register,
            text,
            paid,
            upload,
            expense_id,
            remove_receipt=remove_receipt,
            version=version,
        )

    return _change(
        request,
        db,
        register_path(ctx, register),
        save,
        _("Ausgabe gespeichert."),
        keep_text=True,
    )


@router.post("/cash-registers/{cash_register_id}/expenses", response_model=None)
def add_cash_expense(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    text: Annotated[str, Form(max_length=2000)] = "",
    amount: Annotated[str, Form(max_length=30)] = "",
    file: Annotated[UploadFile | None, File()] = None,
) -> Response:
    """Records something paid out of a register, with a photo of its receipt.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param text: What was bought.
    :param amount: What it cost.
    :param file: The receipt.
    :return: Redirect to the register.
    """
    return _save_expense(request, ctx, db, register, text, amount, file)


@router.post("/cash-registers/{cash_register_id}/expenses/{cash_expense_id}", response_model=None)
def update_cash_expense(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
    text: Annotated[str, Form(max_length=2000)] = "",
    amount: Annotated[str, Form(max_length=30)] = "",
    file: Annotated[UploadFile | None, File()] = None,
    remove_receipt: Annotated[bool, Form()] = False,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Corrects an expense; a new file replaces the receipt.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :param text: What was bought.
    :param amount: What it cost.
    :param file: The receipt.
    :param remove_receipt: Take the receipt away.
    :param version: Version the page showed.
    :return: Redirect to the register.
    """
    return _save_expense(
        request,
        ctx,
        db,
        register,
        text,
        amount,
        file,
        cash_expense_id,
        remove_receipt,
        _version(version),
    )


@router.post(
    "/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/delete", response_model=None
)
def delete_cash_expense(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_expense_id: uuid.UUID,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Deletes an expense with its receipt.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_expense_id: The expense.
    :param version: Version the page showed.
    :return: Redirect to the register.
    """
    settings = request.app.state.settings
    return _change(
        request,
        db,
        register_path(ctx, register),
        lambda: cash.delete_expense(db, settings, register, cash_expense_id, _version(version)),
        _("Ausgabe gelöscht."),
    )


@router.get("/cash-registers/{cash_register_id}/files/{cash_file_id}", response_model=None)
def cash_register_file(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    cash_file_id: uuid.UUID,
) -> Response:
    """Sends the receipt of an expense.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param cash_file_id: The file.
    :return: The file, answering ``Range``.
    :raises HTTPException: 404 for a file that does not belong to the register.
    """
    del ctx  # checked by the dependency
    try:
        document = cash.file_of(db, register, cash_file_id)
        return file_store(request.app.state.settings).response(
            request,
            file_key(document),
            document.content_type,
            FILE_HEADERS,
            filename=document.filename,
            disposition="inline",
        )
    except (LookupError, FileNotFoundError):
        raise not_found() from None


@router.get("/cash-registers/{cash_register_id}/sheet.pdf", response_model=None)
def cash_register_sheet(
    request: Request, ctx: OrganisationCashAccess, db: DbSession, register: RegisterByPath
) -> Response:
    """Sends the sheet of a register: to count by hand, as it stands, or the signed-off protocol.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :return: The PDF; that of a closed register is the one stored when it closed.
    """
    settings = request.app.state.settings
    if register.protocol_id is not None:
        return cash_register_file(request, ctx, db, register, register.protocol_id)
    enforce(request, "shifts", str(ctx.user.id))
    pdf = render_sheet(load_sheet(db, ctx.group, settings, register))
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=utf-8''{quote(cash.sheet_name(register))}",
            "Cache-Control": "private, no-store",
        },
    )


# --- Closing ------------------------------------------------------------------------------------


@router.post("/cash-registers/{cash_register_id}/split", response_model=None)
def split_cash_register(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    form: Annotated[SplitForm, Form()],
) -> Response:
    """Splits the income of a register between its kinds.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param form: The sent form.
    :return: Redirect to the register, or its page with the error at the split.
    :raises HTTPException: 404 when the register or a line is gone.
    """
    try:
        amounts = {}
        for line, share in zip(form.line, form.share, strict=False):
            line_id = _uuid(line, "split", _("Bitte wähle einen Eintrag der Liste."))
            if line_id is not None:
                amounts[line_id] = _read_money(share, f"share_{line_id}") or cash.ZERO
        cash.split_income(db, register, amounts, form.basis, _version(form.version))
    except PlanningError as error:
        db.rollback()
        errors = _errors(error, "split")
        return _render_register(request, ctx, db, register, form, errors)
    except LookupError:
        db.rollback()
        raise not_found() from None
    db.commit()
    flash(request, _("Aufteilung gespeichert."))
    return redirect_to(f"{register_path(ctx, register)}#abschluss")


@router.post("/cash-registers/{cash_register_id}/confirm", response_model=None)
def confirm_cash_register(
    request: Request,
    ctx: OrganisationCashAccess,
    db: DbSession,
    register: RegisterByPath,
    version: Annotated[str, Form(max_length=20)] = "",
) -> Response:
    """Confirms the figures of a register; the second member closes it.

    :param request: Current request.
    :param ctx: Group context with the right for the registers or the own tasks.
    :param db: Database session.
    :param register: Register of the path.
    :param version: Version the page showed.
    :return: Redirect to the register.
    :raises HTTPException: 403 for a call of an assistant, a person confirms.
    """
    refuse_assistant(ctx, _("Das Bestätigen einer Kassenabrechnung"))
    closed = False

    def confirm() -> None:
        """Confirms and notes whether that closed the register."""
        nonlocal closed
        settings = request.app.state.settings
        closed = cash.confirm(db, ctx, settings, register, _version(version))

    target = register_path(ctx, register)
    answer = _change(request, db, target, confirm, _("Du hast die Abrechnung bestätigt."))
    if closed:
        flash(request, _("Die Kasse „{name}“ ist abgeschlossen.").format(name=register.name))
    return answer


@router.post("/cash-registers/{cash_register_id}/reopen", response_model=None)
def reopen_cash_register(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    reason: Annotated[str, Form(max_length=2000)] = "",
) -> Response:
    """Opens a closed register again to correct it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param reason: Why, for the history.
    :return: Redirect to the register.
    """
    settings = request.app.state.settings
    return _change(
        request,
        db,
        register_path(ctx, register),
        lambda: cash.reopen(db, settings, register, reason),
        _("Die Kasse ist wieder geöffnet."),
    )


# --- History ------------------------------------------------------------------------------------


@router.get("/cash-registers/{cash_register_id}/history", response_class=HTMLResponse)
def cash_register_history(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a register, newest first.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, cash.CASH_KIND),
        register.id,
        url=f"{register_path(ctx, register)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/cash-registers/{cash_register_id}/history", response_model=None)
def add_cash_register_correction(
    request: Request,
    ctx: OrganisationCashSetupAccess,
    db: DbSession,
    register: RegisterByPath,
    note: Annotated[str, Form(max_length=MAX_NOTE)],
) -> Response:
    """Adds a correction to the history of a register; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``organisation.kasse``.
    :param db: Database session.
    :param register: Register of the path.
    :param note: Text of the correction.
    :return: Redirect to the register.
    """
    kind = history_kind_for(ctx, cash.CASH_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, register.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{register_path(ctx, register)}#verlauf")
