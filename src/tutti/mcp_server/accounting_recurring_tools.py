# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the recurring entries of the bookkeeping (#1004).

Whoever may read the books (``buchhaltung.lesen``) lists the templates, every change needs
``buchhaltung.buchen``. A template only makes drafts on its dates; booking them stays with
``book_accounting_entry``. A template is named by its name or UUID, accounts and cost centers as in
``accounting_entry_tools.py``.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. As in ``tools.py`` the docstring of
each tool is its description for the assistant and has no ``:param`` lines; the parameters are
described in the ``Field`` of each argument.
"""

from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import SETUP, BookLookup, MoneyArg
from tutti.mcp_server.accounting_entry_tools import (
    Amount,
    DirectionArg,
    LinesArg,
    given,
    lines_of,
)
from tutti.mcp_server.inventory_common import DELETE, done, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

RECURRING = f"{SETUP}/recurring-entries"

RecurringArg = Annotated[str, Field(description="Name of the recurring entry or its UUID")]
RhythmArg = Annotated[
    str,
    Field(
        pattern="^(monthly|quarterly|half_yearly|yearly)$",
        description="monthly, quarterly, half_yearly or yearly",
    ),
]
TransferArg = Annotated[
    str | None, Field(description="Money account a transfer goes to, name or UUID")
]


def register_accounting_recurring_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of recurring entries on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def find(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a recurring entry by name or UUID.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: What the assistant passed.
        :return: The recurring entry of the API.
        :raises ToolError: 404 for nothing, 409 when several have the name.
        """
        return await lookup.find(
            ctx, group, RECURRING, "name", wanted, "Die wiederkehrende Buchung"
        )

    @server.tool(annotations=READ)
    async def list_accounting_recurring_entries(ctx: Context, group: GroupArg = None) -> Any:
        """List the recurring entries (rent, insurance, licences) with rhythm, next date and lines
        (needs buchhaltung.lesen). obstacle says why a date that has come got no draft, e.g.
        because there is no open fiscal year for it."""
        return await call(ctx, group, "GET", RECURRING)

    @server.tool(annotations=WRITE)
    async def create_accounting_recurring_entry(
        ctx: Context,
        name: Annotated[str, Field(min_length=1, max_length=200)],
        rhythm: RhythmArg,
        next_on: Annotated[
            date, Field(description="First date; once it has come the draft is made at once")
        ],
        direction: DirectionArg,
        amount: Amount,
        money_account: MoneyArg,
        lines: LinesArg | None = None,
        transfer_to: TransferArg = None,
        counterparty: Annotated[
            str, Field(max_length=200, description="Who pays or gets the money")
        ] = "",
        text: Annotated[str, Field(max_length=500, description="What it is for")] = "",
        no_document_reason: Annotated[
            str,
            Field(max_length=200, description="Only for a payment that never has a receipt"),
        ] = "",
        ends_on: Annotated[date | None, Field(description="Last day a draft is made for")] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a recurring entry (needs buchhaltung.buchen): on every date a draft is made, a person
        checks and books it. To repeat an existing entry, read it with get_accounting_entry first.
        With dry_run=true (default) it only says what would be created."""
        body: dict[str, Any] = {
            "name": name,
            "rhythm": rhythm,
            "next_on": next_on.isoformat(),
            "ends_on": ends_on and ends_on.isoformat(),
            "direction": direction,
            "amount": amount,
            "money_account_id": (await lookup.money(ctx, group, money_account))["id"],
            "lines": await lines_of(lookup, ctx, group, lines or [], amount),
            "counterparty": counterparty,
            "text": text,
            "no_document_reason": no_document_reason,
        }
        if transfer_to:
            body["transfer_money_account_id"] = (await lookup.money(ctx, group, transfer_to))["id"]
        if dry_run:
            return plan(would_create=body)
        return done(recurring_entry=await call(ctx, group, "POST", RECURRING, body=body))

    @server.tool(annotations=WRITE)
    async def update_accounting_recurring_entry(
        ctx: Context,
        recurring_entry: RecurringArg,
        name: Annotated[str | None, Field(min_length=1, max_length=200)] = None,
        rhythm: RhythmArg | None = None,
        next_on: date | None = None,
        ends_on: Annotated[
            str | None,
            Field(
                pattern=r"^(\d{4}-\d{2}-\d{2}|none)$",
                description="ISO date, last day a draft is made for; none removes the end",
            ),
        ] = None,
        paused: Annotated[
            bool | None, Field(description="false goes on with the next date from today")
        ] = None,
        direction: DirectionArg | None = None,
        amount: Amount | None = None,
        money_account: MoneyArg | None = None,
        lines: Annotated[LinesArg | None, Field(description="Replaces all lines")] = None,
        transfer_to: TransferArg = None,
        counterparty: Annotated[str | None, Field(max_length=200)] = None,
        text: Annotated[str | None, Field(max_length=500)] = None,
        no_document_reason: Annotated[str | None, Field(max_length=200)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change, pause or end a recurring entry (needs buchhaltung.buchen); earlier drafts stay
        as they are. A new amount also changes a single line, with several lines pass them again.
        With dry_run=true (default) it only shows the changes."""
        found = await find(ctx, group, recurring_entry)
        changes = given(
            name=name,
            rhythm=rhythm,
            next_on=next_on and next_on.isoformat(),
            paused=paused,
            direction=direction,
            amount=amount,
            counterparty=counterparty,
            text=text,
            no_document_reason=no_document_reason,
        )
        if ends_on:
            changes["ends_on"] = None if ends_on == "none" else ends_on
        if money_account:
            changes["money_account_id"] = (await lookup.money(ctx, group, money_account))["id"]
        if transfer_to:
            target = await lookup.money(ctx, group, transfer_to)
            changes["transfer_money_account_id"] = target["id"]
        if direction == "transfer":
            changes["lines"] = []
        elif direction and found["direction"] == "transfer":
            changes["transfer_money_account_id"] = None
        if lines is not None:
            total = amount or found["amount"]
            changes["lines"] = await lines_of(lookup, ctx, group, lines, total)
        elif amount and direction != "transfer" and len(found["lines"]) == 1:
            line = found["lines"][0]
            kept = ("ledger_account_id", "tax_key", "sphere", "cost_center_id", "text")
            changes["lines"] = [{name: line[name] for name in kept} | {"amount": amount}]
        if dry_run:
            return plan(would_change=found, changes=changes)
        path = f"{RECURRING}/{found['id']}"
        return done(recurring_entry=await call(ctx, group, "PATCH", path, body=changes))

    @server.tool(annotations=WRITE)
    async def skip_accounting_recurring_date(
        ctx: Context,
        recurring_entry: RecurringArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Leave the next date of a recurring entry out, no draft is made for it (needs
        buchhaltung.buchen), e.g. when the date is locked already. With dry_run=true (default) it
        only shows the date."""
        found = await find(ctx, group, recurring_entry)
        body = {"next_on": found["next_on"]}
        if dry_run:
            return plan(would_skip=body, recurring_entry=found)
        path = f"{RECURRING}/{found['id']}/skip"
        return done(recurring_entry=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_accounting_recurring_entry(
        ctx: Context,
        recurring_entry: RecurringArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a recurring entry (needs buchhaltung.buchen); drafts and entries made from it
        stay. With dry_run=true (default) it only shows it."""
        found = await find(ctx, group, recurring_entry)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{RECURRING}/{found['id']}")
        return done(deleted=found)
