# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages that set the books up, below ``/g/{slug}/accounting/setup`` (#693).

They are part of the administration (``admin_nav``): general settings with the VAT status and the
usual accounts of proposals, chart of accounts, money accounts, cost centers and fiscal years with
their opening balances. Whoever reads the books sees the pages, so an auditor knows how they
are set up; forms and buttons need ``buchhaltung.einrichten``. A refused entry of a dialog goes
back with a toast and opens it again (``answers.page_change``); a form that stands on the page
itself comes back at once with everything that was entered (#1103). The API does the same things
(``setup_api.py``).
"""

import uuid
from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tutti import data_crypto
from tutti.access import GroupAccess, GroupContext
from tutti.clock import today
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import (
    AccountingSettings,
    CostCenterKind,
    LedgerKind,
    MoneyAccountKind,
    ProposalTopic,
    Sphere,
    TaxKey,
    VatStatus,
)
from tutti.modules.buchhaltung import (
    cost_centers,
    labels,
    ledger_groups,
    ledgers,
    money_accounts,
    setup,
    years,
)
from tutti.modules.buchhaltung.access import SETUP, AccountingSetupAccess, books_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.charts import SKR42
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.expense_answers import refusal_of
from tutti.modules.buchhaltung.reading import (
    read_amount,
    read_choice,
    read_day,
    read_id,
    read_number,
    read_optional,
)
from tutti.modules.buchhaltung.tax import RULES, tax_values
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/accounting/setup", tags=["accounting"])

Short = Annotated[str, Field(max_length=300)]
# Longer than the texts may be, the service names their limit
SheetText = Annotated[str, Field(max_length=5000)]


def setup_path(ctx: GroupContext, page: str = "") -> str:
    """Builds the path of a page of the setup.

    :param ctx: Group context.
    :param page: Last part of the path, starting with a slash; empty for the general settings.
    :return: ``/g/<slug>/accounting/setup…``.
    """
    return f"/g/{ctx.group.slug}/accounting/setup{page}"


def amount_text(amount: Decimal | None) -> str:
    """Writes an amount the way it is typed into a field.

    :param amount: The amount, ``None`` for none.
    :return: ``1250,50``, empty for none.
    """
    return "" if amount is None else f"{amount:.2f}".replace(".", ",")


def render(
    request: Request,
    ctx: GroupContext,
    name: str,
    error: AccountingError | None = None,
    **values: object,
) -> HTMLResponse:
    """Renders a page of the setup.

    :param request: Current request.
    :param ctx: Group context.
    :param name: File name of the template.
    :param error: Why the form on the page was refused; it marks the field and gives the status.
    :param values: Values of the page.
    :return: The page; forms only show for whoever may change the setup.
    """
    return templates.TemplateResponse(
        request,
        f"buchhaltung/{name}",
        {
            "ctx": ctx,
            "base": setup_path(ctx),
            "can_edit": ctx.can(SETUP),
            "labels": labels,
            "tax_labels": {key: rule.label for key, rule in RULES.items()},
            "errors": errors_at(error),
            **values,
        },
        status_code=error.status if error else status.HTTP_200_OK,
    )


# ---- general settings ----------------------------------------------------------------------


class SettingsForm(BaseModel):
    """The form of the general settings."""

    fiscal_year_start_month: Short = "1"
    nonprofit: Short = ""
    tax_number: Short = ""
    tax_office: Short = ""
    datev_consultant_number: Short = ""
    datev_client_number: Short = ""
    account_number_length: Short = ""
    second_approval_from: Short = ""

    @classmethod
    def of(cls, row: AccountingSettings) -> "SettingsForm":
        """Fills the form with what is stored.

        :param row: The settings.
        :return: The form.
        """
        return cls(
            fiscal_year_start_month=str(row.fiscal_year_start_month),
            nonprofit="1" if row.nonprofit else "",
            tax_number=row.tax_number,
            tax_office=row.tax_office,
            datev_consultant_number=row.datev_consultant_number,
            datev_client_number=row.datev_client_number,
            account_number_length=str(row.account_number_length),
            second_approval_from=amount_text(row.second_approval_from),
        )


class ExpenseSheetForm(BaseModel):
    """The form of the texts on the blank sheet for expenses (#1429)."""

    expense_sheet_note: SheetText = ""
    expense_sheet_footer: SheetText = ""


@router.get("", response_class=HTMLResponse)
def settings_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the general settings, the VAT status and the usual accounts of proposals.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    return _settings_page(request, ctx, db)


def _settings_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: SettingsForm | None = None,
    error: AccountingError | None = None,
    sheet: ExpenseSheetForm | None = None,
) -> HTMLResponse:
    """Renders the general settings.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param form: What was entered and refused, ``None`` shows what is stored.
    :param error: Why it was refused.
    :param sheet: The same for the texts of the blank sheet for expenses.
    :return: The page, with the status of ``error``.
    """
    books_id = books_scope(ctx)
    rows = ledgers.ledger_accounts(db, books_id)
    settings = setup.settings_of(db, books_id)
    stored = SettingsForm.of(settings)
    if form is not None and not form.account_number_length:
        # The field is closed once there are ledger accounts, so a browser leaves it out
        form.account_number_length = stored.account_number_length
    return render(
        request,
        ctx,
        "setup.html",
        error=error,
        form=form or stored,
        # A form with these names holds what is shown: what was entered, else what is stored
        sheet=sheet or settings,
        sheet_refused=sheet is not None,
        months=labels.month_names(),
        periods=setup.vat_periods(db, books_id),
        vat_status=setup.vat_status_on(db, books_id, today()),
        misfits=setup.entries_against_status(db, books_id),
        limits=tax_values(today().year),
        ledgers=[row for row in rows if not row.archived and row.kind != LedgerKind.MONEY],
        has_ledgers=bool(rows),
        chosen=ledgers.proposal_accounts(db, books_id),
        today=today(),
    )


@router.post("", response_model=None)
def save_settings(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[SettingsForm, Form()],
) -> Response:
    """Saves the general settings.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: The form; the length of the numbers is missing once there are ledger accounts.
    :return: Redirect to the page with a toast, or the page with what was entered and why it was
        refused.
    """
    with refusal_of(db) as refused:
        values = form.model_dump(exclude={"account_number_length"})
        values["fiscal_year_start_month"] = read_number(
            form.fiscal_year_start_month, "fiscal_year_start_month"
        )
        values["nonprofit"] = bool(form.nonprofit)
        values["second_approval_from"] = (
            read_amount(form.second_approval_from, "second_approval_from")
            if form.second_approval_from.strip()
            else None
        )
        if form.account_number_length:
            values["account_number_length"] = read_number(
                form.account_number_length, "account_number_length"
            )
        setup.update_settings(db, books_scope(ctx), values)
    if refused:
        return _settings_page(request, ctx, db, form, refused[0])
    flash(request, _("Gespeichert."))
    return redirect_to(setup_path(ctx))


@router.post("/expense-sheet", response_model=None)
def save_expense_sheet(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[ExpenseSheetForm, Form()],
) -> Response:
    """Saves the texts of the blank sheet for expenses (#1429).

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: The texts.
    :return: Redirect to the page with a toast, or the page with what was entered and why it was
        refused.
    """
    with refusal_of(db) as refused:
        setup.update_settings(db, books_scope(ctx), form.model_dump())
    if refused:
        return _settings_page(request, ctx, db, error=refused[0], sheet=form)
    flash(request, _("Gespeichert."))
    return redirect_to(f"{setup_path(ctx)}#auslagenersatz")


@router.post("/vat-periods", response_model=None)
def add_vat_status(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    status: Annotated[str, Form(max_length=40)] = "",
    valid_from: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Sets the VAT status from a day on and tells how many entries have to be looked at.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param status: The new status.
    :param valid_from: First day it applies.
    :return: Redirect to the page with a toast.
    """
    books_id = books_scope(ctx)
    misfits = 0

    def change() -> None:
        """Reads the form, saves it and counts the entries that no longer fit."""
        nonlocal misfits
        setup.set_vat_status(
            db,
            books_id,
            read_choice(VatStatus, status, "status"),
            read_day(valid_from, "valid_from"),
        )
        misfits = setup.entries_against_status(db, books_id)

    answer = page_change(request, db, setup_path(ctx) + "#umsatzsteuer", change)
    if misfits:
        flash(
            request,
            ngettext(
                "%(num)s Buchung passt nicht zum Umsatzsteuerstatus ihres Tages.",
                "%(num)s Buchungen passen nicht zum Umsatzsteuerstatus ihres Tages.",
                misfits,
            )
            % {"num": misfits},
            "warning",
        )
    return answer


@router.post("/vat-periods/{vat_period_id}/delete", response_model=None)
def delete_vat_status(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, vat_period_id: uuid.UUID
) -> RedirectResponse:
    """Removes a VAT status entered by mistake.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param vat_period_id: The status.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx) + "#umsatzsteuer",
        lambda: setup.delete_vat_period(db, books_scope(ctx), vat_period_id),
        _("Eintrag entfernt."),
    )


class ProposalAccountsForm(BaseModel):
    """The form of the usual accounts, one field per topic."""

    score_purchase: Short = ""
    item_purchase: Short = ""
    repair: Short = ""
    cash_desk: Short = ""
    expense: Short = ""
    membership_fee: Short = ""


@router.post("/proposal-accounts", response_model=None)
def save_proposal_accounts(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[ProposalAccountsForm, Form()],
) -> RedirectResponse:
    """Saves the usual ledger accounts of proposals.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: Id of the ledger account by topic, empty for none.
    :return: Redirect to the page with a toast.
    """

    def change() -> None:
        """Reads the form and saves it."""
        chosen = {
            topic: read_id(text, topic.value) if (text := getattr(form, topic.value)) else None
            for topic in ProposalTopic
        }
        ledgers.set_proposal_accounts(db, books_scope(ctx), chosen)

    return page_change(request, db, setup_path(ctx) + "#vorschlaege", change)


# ---- chart of accounts ---------------------------------------------------------------------


class LedgerForm(BaseModel):
    """The dialog of a ledger account."""

    number: Short = ""
    name: Short = ""
    kind: Short = ""
    sphere: Short = ""
    default_tax_key: Short = ""
    ledger_group_id: Short = ""
    archived: Short = ""

    def values(self) -> dict[str, object]:
        """Reads the fields a new and a changed account share.

        :return: Values by column name.
        :raises AccountingError: For an unknown value of a select.
        """
        return {
            "number": self.number,
            "name": self.name,
            "kind": read_choice(LedgerKind, self.kind, "kind"),
            "sphere": read_optional(Sphere, self.sphere, "sphere"),
            "default_tax_key": read_optional(TaxKey, self.default_tax_key, "default_tax_key"),
            "ledger_group_id": (
                read_id(self.ledger_group_id, "ledger_group_id") if self.ledger_group_id else None
            ),
        }


@router.get("/ledger-accounts", response_class=HTMLResponse)
def ledgers_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the chart of accounts, grouped by kind.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    books_id = books_scope(ctx)
    rows = ledgers.list_ledgers(db, books_id)
    groups = [row.group for row in ledger_groups.list_groups(db, books_id)]
    return render(
        request,
        ctx,
        "setup_ledgers.html",
        sections=[
            (kind, found)
            for kind in LedgerKind
            if (found := [row for row in rows if row.ledger.kind == kind])
        ],
        settings=setup.settings_of(db, books_id),
        groups=groups,
        group_names={group.id: group.name for group in groups},
        tax_keys={
            kind.value: [key.value for key, rule in RULES.items() if kind in rule.kinds]
            for kind in LedgerKind
        },
    )


@router.post("/ledger-accounts", response_model=None)
def add_ledger(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[LedgerForm, Form()],
) -> RedirectResponse:
    """Adds a ledger account.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: The dialog.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-accounts"),
        lambda: ledgers.create_ledger_account(db, books_scope(ctx), **form.values()),
        _("Konto angelegt."),
    )


@router.post("/ledger-accounts/load-chart", response_model=None)
def load_chart(request: Request, ctx: AccountingSetupAccess, db: DbSession) -> RedirectResponse:
    """Copies the shipped chart of accounts into the books.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-accounts"),
        lambda: ledgers.load_chart(db, books_scope(ctx), SKR42),
        _("Kontenrahmen übernommen."),
    )


@router.post("/ledger-accounts/{ledger_account_id}", response_model=None)
def change_ledger(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    ledger_account_id: uuid.UUID,
    form: Annotated[LedgerForm, Form()],
) -> RedirectResponse:
    """Changes a ledger account; the checkbox counts as off when missing.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param ledger_account_id: The account.
    :param form: The dialog.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-accounts"),
        lambda: ledgers.update_ledger(
            db,
            books_scope(ctx),
            ledger_account_id,
            {**form.values(), "archived": bool(form.archived)},
        ),
    )


@router.post("/ledger-accounts/{ledger_account_id}/delete", response_model=None)
def delete_ledger(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, ledger_account_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a ledger account nothing refers to.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param ledger_account_id: The account.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-accounts"),
        lambda: ledgers.delete_ledger(db, books_scope(ctx), ledger_account_id),
        _("Konto gelöscht."),
    )


# ---- money accounts ------------------------------------------------------------------------


class MoneyForm(BaseModel):
    """The dialog of a money account."""

    name: Short = ""
    kind: Short = ""
    ledger_account_id: Short = ""
    iban: Short = ""
    clear_iban: Short = ""
    archived: Short = ""


@router.get("/money-accounts", response_class=HTMLResponse)
def money_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the bank accounts and cash boxes.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    books_id = books_scope(ctx)
    return render(
        request,
        ctx,
        "setup_money.html",
        rows=money_accounts.list_money_accounts(db, books_id),
        free=money_accounts.free_ledgers(db, books_id),
        bank_available=data_crypto.available(request.app.state.settings),
    )


@router.post("/money-accounts", response_model=None)
def add_money(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    form: Annotated[MoneyForm, Form()],
) -> RedirectResponse:
    """Adds a money account.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param form: The dialog.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/money-accounts"),
        lambda: money_accounts.create_money_account(
            db,
            request.app.state.settings,
            books_scope(ctx),
            name=form.name,
            kind=read_choice(MoneyAccountKind, form.kind, "kind"),
            ledger_account_id=read_id(form.ledger_account_id, "ledger_account_id"),
            iban=form.iban,
        ),
        _("Geldkonto angelegt."),
    )


@router.post("/money-accounts/{money_account_id}", response_model=None)
def change_money(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    money_account_id: uuid.UUID,
    form: Annotated[MoneyForm, Form()],
) -> RedirectResponse:
    """Changes a money account; an empty IBAN keeps the stored one.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param money_account_id: The account.
    :param form: The dialog; the ledger account is missing once it is fixed.
    :return: Redirect to the page with a toast.
    """

    def change() -> None:
        """Reads the dialog and saves it."""
        values: dict[str, object] = {
            "name": form.name,
            "kind": read_choice(MoneyAccountKind, form.kind, "kind"),
            "iban": form.iban,
            "clear_iban": bool(form.clear_iban),
            "archived": bool(form.archived),
        }
        if form.ledger_account_id:
            values["ledger_account_id"] = read_id(form.ledger_account_id, "ledger_account_id")
        money_accounts.update_money_account(
            db, request.app.state.settings, books_scope(ctx), money_account_id, values
        )

    return page_change(request, db, setup_path(ctx, "/money-accounts"), change)


@router.post("/money-accounts/{money_account_id}/delete", response_model=None)
def delete_money(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, money_account_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a money account without entries.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param money_account_id: The account.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/money-accounts"),
        lambda: money_accounts.delete_money_account(db, books_scope(ctx), money_account_id),
        _("Geldkonto gelöscht."),
    )


# ---- cost centers --------------------------------------------------------------------------


@router.get("/cost-centers", response_class=HTMLResponse)
def centers_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the cost centers by kind.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    rows = cost_centers.list_cost_centers(db, books_scope(ctx))
    return render(
        request,
        ctx,
        "setup_centers.html",
        sections=[
            (kind, [row for row in rows if row.center.kind == kind]) for kind in CostCenterKind
        ],
    )


@router.post("/cost-centers", response_model=None)
def add_center(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    name: Annotated[str, Form(max_length=300)] = "",
    code: Annotated[str, Form(max_length=100)] = "",
) -> RedirectResponse:
    """Adds a cost center of its own.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param name: Name.
    :param code: Short form for DATEV.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/cost-centers"),
        lambda: cost_centers.create_cost_center(db, books_scope(ctx), name=name, code=code),
        _("Kostenstelle angelegt."),
    )


@router.post("/cost-centers/{cost_center_id}", response_model=None)
def change_center(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    cost_center_id: uuid.UUID,
    name: Annotated[str, Form(max_length=300)] = "",
    code: Annotated[str, Form(max_length=100)] = "",
    archived: Annotated[str, Form(max_length=4)] = "",
) -> RedirectResponse:
    """Changes a cost center.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param cost_center_id: The cost center.
    :param name: Name.
    :param code: Short form for DATEV.
    :param archived: Set when it is no longer offered.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/cost-centers"),
        lambda: cost_centers.update_cost_center(
            db,
            books_scope(ctx),
            cost_center_id,
            {"name": name, "code": code, "archived": bool(archived)},
        ),
    )


@router.post("/cost-centers/{cost_center_id}/delete", response_model=None)
def delete_center(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, cost_center_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a cost center nothing refers to.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param cost_center_id: The cost center.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/cost-centers"),
        lambda: cost_centers.delete_cost_center(db, books_scope(ctx), cost_center_id),
        _("Kostenstelle gelöscht."),
    )


# ---- fiscal years --------------------------------------------------------------------------


@router.get("/fiscal-years", response_class=HTMLResponse)
def years_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the fiscal years.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    books_id = books_scope(ctx)
    found = years.list_years(db, books_id)
    settings = setup.settings_of(db, books_id)
    return render(
        request,
        ctx,
        "setup_years.html",
        years=found,
        next_bounds=years.next_bounds(settings.fiscal_year_start_month, found[0])
        if found
        else None,
        start_month=labels.month_names()[settings.fiscal_year_start_month - 1],
        this_year=today().year - (today().month < settings.fiscal_year_start_month),
    )


@router.post("/fiscal-years", response_model=None)
def add_year(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    year: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Opens a fiscal year.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param year: Calendar year it starts in, empty for the next one.
    :return: Redirect to the page with a toast.
    """

    def change() -> None:
        """Reads the year and opens it."""
        first = read_number(year, "year") if year else None
        if first is not None and not 2000 <= first <= 2100:
            raise AccountingError(_("Bitte gib ein Jahr zwischen 2000 und 2100 ein."), field="year")
        years.create_fiscal_year(db, books_scope(ctx), first)

    return page_change(
        request, db, setup_path(ctx, "/fiscal-years"), change, _("Geschäftsjahr angelegt.")
    )


@router.post("/fiscal-years/{fiscal_year_id}/delete", response_model=None)
def delete_year(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a fiscal year nothing is booked in.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/fiscal-years"),
        lambda: years.delete_year(db, books_scope(ctx), fiscal_year_id),
        _("Geschäftsjahr gelöscht."),
    )


@router.get("/fiscal-years/{fiscal_year_id}", response_class=HTMLResponse)
def year_page(
    request: Request, ctx: GroupAccess, db: DbSession, fiscal_year_id: uuid.UUID
) -> HTMLResponse:
    """Shows the opening balances of a fiscal year.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :return: The page.
    :raises HTTPException: 404 for a year of another club.
    """
    return _year_page(request, ctx, db, fiscal_year_id)


def _year_page(
    request: Request,
    ctx: GroupContext,
    db: Session,
    fiscal_year_id: uuid.UUID,
    entered: Mapping[str, str] | None = None,
    error: AccountingError | None = None,
) -> HTMLResponse:
    """Renders the opening balances of a fiscal year.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param fiscal_year_id: The year.
    :param entered: Refused amounts as typed, by id of the money account.
    :param error: Why they were refused.
    :return: The page, with the status of ``error``.
    :raises HTTPException: 404 for a year of another club.
    """
    try:
        year = years.find_year(db, books_scope(ctx), fiscal_year_id)
    except UnknownObjectError as unknown:
        raise not_found() from unknown
    rows = years.balance_rows(db, year)
    # What is stored, or the closing balance of the year before as a suggestion
    amounts = {
        str(row.money.id): amount_text(row.amount if row.amount is not None else row.suggestion)
        for row in rows
    }
    return render(
        request,
        ctx,
        "setup_year.html",
        error=error,
        year=year,
        rows=rows,
        amounts={**amounts, **(entered or {})},
    )


class BalancesForm(BaseModel):
    """The opening balances: ids and amounts in the same order."""

    money_account_id: list[Short] = Field(default_factory=list, max_length=200)
    amount: list[Short] = Field(default_factory=list, max_length=200)


@router.post("/fiscal-years/{fiscal_year_id}/opening-balances", response_model=None)
def save_balances(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    form: Annotated[BalancesForm, Form()],
) -> Response:
    """Saves the opening balances of a fiscal year; an empty field removes one.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :param form: The amounts.
    :return: Redirect to the page of the year with a toast, or the page with what was entered and
        why it was refused.
    """
    entered = dict(zip(form.money_account_id, form.amount, strict=False))
    with refusal_of(db) as refused:
        year = years.find_year(db, books_scope(ctx), fiscal_year_id)
        amounts: dict[uuid.UUID, Decimal | None] = {
            read_id(money_id, "money_account_id"): read_amount(text, f"amount#{index}")
            if text.strip()
            else None
            for index, (money_id, text) in enumerate(entered.items())
        }
        years.set_opening_balances(db, year, amounts)
    if refused:
        return _year_page(request, ctx, db, fiscal_year_id, entered, refused[0])
    flash(request, _("Gespeichert."))
    return redirect_to(setup_path(ctx, f"/fiscal-years/{fiscal_year_id}"))
