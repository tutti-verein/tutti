# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages to plan a budget, below ``/g/{slug}/accounting/setup`` (#701).

The budget of a fiscal year and the groups of ledger accounts, both part of the administration like
the other pages of the setup (``setup_routes.py``): whoever reads the books sees them, forms need
``buchhaltung.einrichten``. The comparison with the entries is in ``budget_routes.py``, the API in
``budget_setup_api.py``.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.i18n import _, ngettext
from tutti.models import EntryDirection
from tutti.modules.buchhaltung import budget, cost_centers, ledger_groups, ledgers, years
from tutti.modules.buchhaltung.access import AccountingSetupAccess, account_scope
from tutti.modules.buchhaltung.answers import page_change
from tutti.modules.buchhaltung.budget_report import side_of_line
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.journal import current_year
from tutti.modules.buchhaltung.ledger_groups import SIDES, side_of
from tutti.modules.buchhaltung.reading import read_amount, read_choice, read_id, read_number
from tutti.modules.buchhaltung.setup_routes import Short, render, setup_path

router = APIRouter(prefix="/g/{slug}/accounting/setup", tags=["accounting"])


# ---- budget --------------------------------------------------------------------------------


def budget_path(ctx: GroupContext, year_id: uuid.UUID | str) -> str:
    """Builds the path of the budget of a fiscal year.

    :param ctx: Group context.
    :param year_id: The year.
    :return: The path with the year.
    """
    return setup_path(ctx, f"/budget?year={year_id}")


# One select offers ledger accounts and groups, the service names the one that is refused
TARGET_INPUT = {"ledger_account_id": "target", "ledger_group_id": "target"}


class PlanForm(BaseModel):
    """The dialog of a plan."""

    # ``ledger:<id>`` or ``group:<id>``: one select offers both
    target: Short = ""
    cost_center_id: Short = ""
    amount: Short = ""
    note: Short = ""

    def values(self) -> dict[str, Any]:
        """Reads the form.

        :return: Values by column name.
        :raises AccountingError: For a target or an amount nobody can read.
        """
        kind, _sep, text = self.target.partition(":")
        if kind not in {"ledger", "group"}:
            raise AccountingError(
                _("Bitte wähle ein Sachkonto oder eine Kontengruppe."), field="target"
            )
        target = read_id(text, "target")
        return {
            "ledger_account_id": target if kind == "ledger" else None,
            "ledger_group_id": target if kind == "group" else None,
            "cost_center_id": (
                read_id(self.cost_center_id, "cost_center_id") if self.cost_center_id else None
            ),
            "amount": read_amount(self.amount, "amount"),
            "note": self.note,
        }


@router.get("/budget", response_class=HTMLResponse)
def budget_page(
    request: Request,
    ctx: GroupAccess,
    db: DbSession,
    year: Annotated[str, Query(max_length=40)] = "",
) -> HTMLResponse:
    """Shows the plan of a fiscal year by cost center.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param year: Id of a fiscal year; the current one without it.
    :return: The page.
    """
    account_id = account_scope(ctx)
    found = years.list_years(db, account_id)
    chosen = next((row for row in found if str(row.id) == year), current_year(found))
    groups = [row.group for row in ledger_groups.list_groups(db, account_id)]
    rows = [row for row in ledgers.ledger_accounts(db, account_id) if not row.archived]
    return render(
        request,
        ctx,
        "setup_budget.html",
        years=found,
        budget=budget.read_budget(db, chosen) if chosen is not None else None,
        sides=SIDES,
        side_of_line=side_of_line,
        groups={side: [row for row in groups if row.direction == side] for side in SIDES},
        ledgers={side: [row for row in rows if side_of(row.kind) == side] for side in SIDES},
        centers=[
            row.center
            for row in cost_centers.list_cost_centers(db, account_id)
            if not row.center.archived
        ],
    )


@router.post("/fiscal-years/{fiscal_year_id}/budget", response_model=None)
def add_plan(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    form: Annotated[PlanForm, Form()],
) -> RedirectResponse:
    """Adds a plan to a fiscal year.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year.
    :param form: The dialog.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        budget_path(ctx, fiscal_year_id),
        lambda: budget.create_line(db, account_scope(ctx), fiscal_year_id, **form.values()),
        names=TARGET_INPUT,
    )


@router.post("/fiscal-years/{fiscal_year_id}/budget/take-over", response_model=None)
def take_over_plan(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    fiscal_year_id: uuid.UUID,
    source: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Starts the plan of a year with the year before.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param fiscal_year_id: The year that gets the plan.
    :param source: ``plan`` or ``actual``.
    :return: Redirect to the page with a toast that says what was done.
    """
    done = budget.TakenOver()

    def change() -> None:
        """Reads the form and takes the rows over."""
        nonlocal done
        done = budget.take_over(
            db,
            account_scope(ctx),
            fiscal_year_id,
            read_choice(budget.BudgetSource, source, "source"),
        )

    def message() -> str:
        """Tells what was taken over.

        :return: The toast.
        """
        parts = [
            ngettext("%(num)s Planwert übernommen.", "%(num)s Planwerte übernommen.", done.added)
            % {"num": done.added}
        ]
        if done.kept:
            parts.append(
                ngettext(
                    "%(num)s gab es schon, er bleibt unverändert.",
                    "%(num)s gab es schon, sie bleiben unverändert.",
                    done.kept,
                )
                % {"num": done.kept}
            )
        if done.left_out:
            parts.append(
                ngettext(
                    "%(num)s gehört zu einem archivierten Konto oder einer archivierten "
                    "Kostenstelle und fehlt.",
                    "%(num)s gehören zu archivierten Konten oder Kostenstellen und fehlen.",
                    done.left_out,
                )
                % {"num": done.left_out}
            )
        return " ".join(parts)

    return page_change(request, db, budget_path(ctx, fiscal_year_id), change, message)


def _year_of(db: DbSession, ctx: GroupContext, line_id: uuid.UUID) -> uuid.UUID | str:
    """Finds the year of a plan, to go back to it after a change.

    :param db: Database session.
    :param ctx: Group context.
    :param line_id: The plan.
    :return: Id of the year, empty for an unknown plan: the change itself answers 404 then.
    """
    try:
        return budget.find_line(db, account_scope(ctx), line_id).fiscal_year_id
    except AccountingError:
        return ""


@router.post("/budget-lines/{budget_line_id}", response_model=None)
def change_plan(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    budget_line_id: uuid.UUID,
    form: Annotated[PlanForm, Form()],
) -> RedirectResponse:
    """Changes a plan.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param budget_line_id: The plan.
    :param form: The dialog.
    :return: Redirect to the page with a toast.
    """
    target = budget_path(ctx, _year_of(db, ctx, budget_line_id))

    def change() -> None:
        """Finds the plan first, so an unknown one answers 404 whatever the form says."""
        budget.find_line(db, account_scope(ctx), budget_line_id)
        budget.update_line(db, account_scope(ctx), budget_line_id, form.values())

    return page_change(request, db, target, change, names=TARGET_INPUT)


@router.post("/budget-lines/{budget_line_id}/delete", response_model=None)
def delete_plan(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, budget_line_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a plan.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param budget_line_id: The plan.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        budget_path(ctx, _year_of(db, ctx, budget_line_id)),
        lambda: budget.delete_line(db, account_scope(ctx), budget_line_id),
        _("Planwert gelöscht."),
    )


# ---- groups of ledger accounts -------------------------------------------------------------


@router.get("/ledger-groups", response_class=HTMLResponse)
def groups_page(request: Request, ctx: GroupAccess, db: DbSession) -> HTMLResponse:
    """Shows the groups of ledger accounts, those for income first.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :return: The page.
    """
    rows = ledger_groups.list_groups(db, account_scope(ctx))
    return render(
        request,
        ctx,
        "setup_groups.html",
        sections=[(side, [row for row in rows if row.group.direction == side]) for side in SIDES],
    )


@router.post("/ledger-groups", response_model=None)
def add_group(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    name: Annotated[str, Form(max_length=300)] = "",
    direction: Annotated[str, Form(max_length=20)] = "",
) -> RedirectResponse:
    """Adds a group of ledger accounts.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param name: Its name.
    :param direction: For income or for expenses.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-groups"),
        lambda: ledger_groups.create_group(
            db,
            account_scope(ctx),
            name=name,
            direction=read_choice(EntryDirection, direction, "direction"),
        ),
        _("Kontengruppe angelegt."),
    )


@router.post("/ledger-groups/{ledger_group_id}", response_model=None)
def change_group(
    request: Request,
    ctx: AccountingSetupAccess,
    db: DbSession,
    ledger_group_id: uuid.UUID,
    name: Annotated[str | None, Form(max_length=300)] = None,
    position: Annotated[str, Form(max_length=10)] = "",
) -> RedirectResponse:
    """Renames a group of ledger accounts or moves it, whatever the form sends.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param ledger_group_id: The group.
    :param name: New name.
    :param position: New place, from 1.
    :return: Redirect to the page with a toast.
    """

    def change() -> None:
        """Reads the form and saves it."""
        changes: dict[str, Any] = {}
        if name is not None:
            changes["name"] = name
        if position:
            changes["position"] = read_number(position, "position")
        ledger_groups.update_group(db, account_scope(ctx), ledger_group_id, changes)

    return page_change(request, db, setup_path(ctx, "/ledger-groups"), change)


@router.post("/ledger-groups/{ledger_group_id}/delete", response_model=None)
def delete_group(
    request: Request, ctx: AccountingSetupAccess, db: DbSession, ledger_group_id: uuid.UUID
) -> RedirectResponse:
    """Deletes a group of ledger accounts nothing is planned for.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session of the request.
    :param ledger_group_id: The group.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        setup_path(ctx, "/ledger-groups"),
        lambda: ledger_groups.delete_group(db, account_scope(ctx), ledger_group_id),
        _("Kontengruppe gelöscht."),
    )
