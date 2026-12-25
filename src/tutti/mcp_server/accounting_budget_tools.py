# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the budget of the bookkeeping (#701).

The report that compares plan and actual, the plans of a fiscal year and the groups of ledger
accounts a plan can be about. The report needs ``buchhaltung.lesen`` or ``buchhaltung.budget`` (then
only the sums of the cost centers), the plans and groups ``buchhaltung.lesen``, every change
``buchhaltung.einrichten``. What a single project planned and spent is ``get_project_budget`` in
``project_tools.py``. Objects are named as in ``accounting_common.py``, a plan by its UUID from
``get_accounting_budget``. Every tool goes through the API of the group (``call`` of ``tools.py``),
and every writing tool answers a plan unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import (
    BUDGET_LINES,
    LEDGER_GROUPS,
    REPORTS,
    YEARS,
    BookLookup,
    LedgerGroupArg,
    YearArg,
)
from tutti.mcp_server.inventory_common import DELETE, done, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

GroupName = Annotated[str, Field(min_length=1, max_length=100)]
Planned = Annotated[
    str,
    Field(
        pattern=r"^\d{1,8}(\.\d{1,2})?$",
        description="Euros for the whole year, always positive, e.g. 1250.00",
    ),
]
Note = Annotated[str, Field(max_length=200)]
LineArg = Annotated[uuid.UUID, Field(description="UUID of the plan from get_accounting_budget")]
AccountOption = Annotated[
    str | None, Field(description="Number or UUID of a ledger account; or a ledger_group instead")
]
GroupOption = Annotated[
    str | None, Field(description="Name or UUID of an account group; or a ledger_account instead")
]


def register_accounting_budget_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the budget on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    lookup = BookLookup(call)

    async def references(
        ctx: Context,
        group: str | None,
        ledger_account: str | None,
        ledger_group: str | None,
        cost_center: str | None,
    ) -> dict[str, Any]:
        """Turns what a plan is about into the fields of the API.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param ledger_account: Number, UUID or ``None``.
        :param ledger_group: Name, UUID or ``None``.
        :param cost_center: Code, UUID, ``none`` for no cost center or ``None`` to leave it out.
        :return: The fields that were named. An account takes the place of a group and the other
            way round.
        :raises ToolError: 404 or 409 of the lookup.
        """
        body: dict[str, Any] = {}
        if ledger_account:
            body["ledger_account_id"] = (await lookup.ledger(ctx, group, ledger_account))["id"]
            body["ledger_group_id"] = None
        if ledger_group:
            found = await lookup.ledger_group(ctx, group, ledger_group)
            body["ledger_group_id"] = found["id"]
            body.setdefault("ledger_account_id", None)
        if cost_center:
            body["cost_center_id"] = (
                None
                if cost_center == "none"
                else (await lookup.center(ctx, group, cost_center))["id"]
            )
        return body

    async def line_of(
        ctx: Context, group: str | None, fiscal_year_name: str, budget_line_id: uuid.UUID
    ) -> dict[str, Any]:
        """Finds a plan of a fiscal year.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param fiscal_year_name: Name or UUID of the year.
        :param budget_line_id: Id of the plan.
        :return: The plan of the API.
        :raises ToolError: 404 when the year has no such plan.
        """
        year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
        budget = await call(ctx, group, "GET", f"{YEARS}/{year['id']}/budget")
        found = next((row for row in budget["lines"] if row["id"] == str(budget_line_id)), None)
        if found is None:
            raise not_found("Der Budgetposten")
        return found

    # --- report ----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_accounting_budget_report(
        ctx: Context,
        fiscal_year_name: Annotated[
            str | None, Field(description="Name or UUID of the year, else the current one")
        ] = None,
        starts_on: Annotated[
            date | None, Field(description="First day that counts, needs buchhaltung.lesen")
        ] = None,
        ends_on: Annotated[
            date | None, Field(description="Last day that counts, needs buchhaltung.lesen")
        ] = None,
        cost_center: Annotated[
            str | None, Field(description="Code or UUID; none for entries without one")
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """Compare plan and actual of a fiscal year per cost center (Budget, Plan-Ist): planned,
        booked, what is left and percent. A plan is for the whole year, also with a shorter period.
        Drafts do not count. Needs buchhaltung.budget for the sums of the cost centers and
        buchhaltung.lesen for a period and for the ledger accounts below them (detailed). result is
        income minus expenses."""
        path = f"{REPORTS}/budget"
        params: dict[str, Any] = {}
        # Years and cost centers are looked up in the report itself: the lists of the setup are
        # closed to a member who only holds ``buchhaltung.budget``
        if fiscal_year_name is not None:
            years = (await call(ctx, group, "GET", path))["fiscal_years"]
            year = lookup.pick(years, "id", "name", fiscal_year_name, "Das Geschäftsjahr")
            params["fiscal_year_id"] = year["id"]
        if cost_center == "none":
            params["cost_center_id"] = "none"
        elif cost_center is not None:
            centers = (await call(ctx, group, "GET", path, dict(params)))["cost_centers"]
            found = lookup.pick(centers, "cost_center_id", "code", cost_center, "Die Kostenstelle")
            params["cost_center_id"] = found["cost_center_id"]
        if starts_on:
            params["starts_on"] = starts_on.isoformat()
        if ends_on:
            params["ends_on"] = ends_on.isoformat()
        return await call(ctx, group, "GET", path, params)

    # --- plans -----------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_accounting_budget(
        ctx: Context, fiscal_year_name: YearArg, group: GroupArg = None
    ) -> Any:
        """Read the plans of a fiscal year with their UUIDs (needs buchhaltung.lesen): planned
        amounts per ledger account or account group and cost center. For plan against actual use
        get_accounting_budget_report."""
        year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
        return await call(ctx, group, "GET", f"{YEARS}/{year['id']}/budget")

    @server.tool(annotations=WRITE)
    async def create_accounting_budget_line(
        ctx: Context,
        fiscal_year_name: YearArg,
        amount: Planned,
        ledger_account: AccountOption = None,
        ledger_group: GroupOption = None,
        cost_center: Annotated[
            str | None, Field(description="Code or UUID; without it for entries that name none")
        ] = None,
        note: Note = "",
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Plan an amount in an open fiscal year (needs buchhaltung.einrichten), for one ledger
        account or one account group, never both. Whether it is income or an expense follows from
        that. With dry_run=true (default) it only says what would be created."""
        year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
        body = await references(ctx, group, ledger_account, ledger_group, cost_center)
        body |= {"amount": amount, "note": note}
        if dry_run:
            return plan(fiscal_year=year, would_create=body)
        path = f"{YEARS}/{year['id']}/budget"
        return done(budget_line=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_budget_line(
        ctx: Context,
        fiscal_year_name: YearArg,
        budget_line_id: LineArg,
        amount: Planned | None = None,
        ledger_account: AccountOption = None,
        ledger_group: GroupOption = None,
        cost_center: Annotated[
            str | None, Field(description="Code or UUID; none removes it")
        ] = None,
        note: Note | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a plan of an open fiscal year (needs buchhaltung.einrichten). Fields left out
        stay. With dry_run=true (default) it only shows the plan and the change."""
        found = await line_of(ctx, group, fiscal_year_name, budget_line_id)
        body = await references(ctx, group, ledger_account, ledger_group, cost_center)
        if amount is not None:
            body["amount"] = amount
        if note is not None:
            body["note"] = note
        if dry_run:
            return plan(budget_line=found, would_change=body)
        path = f"{BUDGET_LINES}/{found['id']}"
        return done(budget_line=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_budget_line(
        ctx: Context,
        fiscal_year_name: YearArg,
        budget_line_id: LineArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a plan of an open fiscal year (needs buchhaltung.einrichten); entries stay. With
        dry_run=true (default) it only shows the plan."""
        found = await line_of(ctx, group, fiscal_year_name, budget_line_id)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{BUDGET_LINES}/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=WRITE)
    async def take_over_accounting_budget(
        ctx: Context,
        fiscal_year_name: YearArg,
        source: Annotated[
            str,
            Field(
                pattern="^(plan|actual)$",
                description="plan: planned amounts of the year before; actual: what was booked "
                "in it, rounded to whole euros",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Start the plan of a fiscal year with the year before (needs buchhaltung.einrichten).
        Plans that exist stay, projects are left out because they happen once. With dry_run=true
        (default) it lists the plans that would be added."""
        year = await lookup.fiscal_year(ctx, group, fiscal_year_name)
        path = f"{YEARS}/{year['id']}/budget/take-over"
        body = {"source": source, "dry_run": dry_run}
        result = await call(ctx, group, "POST", path, body=body)
        return plan(would_take_over=result) if dry_run else done(**result)

    # --- groups of ledger accounts ---------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_accounting_ledger_groups(ctx: Context, group: GroupArg = None) -> Any:
        """List the account groups (Kontengruppen) of the budget and the reports in their order
        (needs buchhaltung.lesen): name, income or expenses, ledger accounts and plans."""
        rows = await call(ctx, group, "GET", LEDGER_GROUPS)
        return {"count": len(rows), "ledger_groups": rows}

    @server.tool(annotations=WRITE)
    async def create_accounting_ledger_group(
        ctx: Context,
        name: GroupName,
        direction: Annotated[
            str, Field(pattern="^(in|out)$", description="in for income, out for expenses; fixed")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add an account group (needs buchhaltung.einrichten). Ledger accounts are put into it with
        update_accounting_ledger_account. With dry_run=true (default) it only says what would be
        created."""
        body = {"name": name, "direction": direction}
        if dry_run:
            return plan(would_create=body)
        return done(ledger_group=await call(ctx, group, "POST", LEDGER_GROUPS, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_ledger_group(
        ctx: Context,
        ledger_group: LedgerGroupArg,
        name: GroupName | None = None,
        position: Annotated[
            int | None, Field(ge=1, le=100, description="New place, the others move on")
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename an account group or move it to another place (needs buchhaltung.einrichten). With
        dry_run=true (default) it only shows the group and the change."""
        found = await lookup.ledger_group(ctx, group, ledger_group)
        given = {"name": name, "position": position}
        body = {key: value for key, value in given.items() if value is not None}
        if dry_run:
            return plan(ledger_group=found, would_change=body)
        path = f"{LEDGER_GROUPS}/{found['id']}"
        return done(ledger_group=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_ledger_group(
        ctx: Context,
        ledger_group: LedgerGroupArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an account group nothing is planned for (needs buchhaltung.einrichten); its ledger
        accounts stay without a group. With dry_run=true (default) it only shows the group."""
        found = await lookup.ledger_group(ctx, group, ledger_group)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{LEDGER_GROUPS}/{found['id']}")
        return done(deleted=found)
