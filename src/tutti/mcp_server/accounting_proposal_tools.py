# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for proposals from purchases, repairs and cash registers (#697, #698).

Whoever may read the books (``buchhaltung.lesen``) sees the proposals; deciding on them needs
``buchhaltung.buchen``. An entry is made from a proposal with ``create_accounting_entry`` and
``proposal``. ``get_accounting_status`` is for the other side: members who edit score sets or items
see what became of their purchases.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. As in ``tools.py`` the docstring of
each tool is its description for the assistant and has no ``:param`` lines; the parameters are
described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.accounting_common import BASE, BookLookup, EntryArg
from tutti.mcp_server.accounting_entry_tools import PageArg, given
from tutti.mcp_server.inventory_common import done, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

PROPOSALS = f"{BASE}/proposals"

ProposalArg = Annotated[uuid.UUID, Field(description="UUID from list_accounting_proposals")]


def register_accounting_proposal_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the proposals on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """
    lookup = BookLookup(call)

    async def decide(
        ctx: Context, group: str | None, found: dict[str, Any], action: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        """Sends a decision about the proposal as it was just read.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param found: The proposal of the API.
        :param action: Last part of the path.
        :param body: Values of the decision.
        :return: The answer of the tool.
        """
        path = f"{PROPOSALS}/{found['id']}/{action}"
        body = {**body, "version": found["version"]}
        return done(proposal=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=READ)
    async def list_accounting_proposals(
        ctx: Context,
        status: Annotated[
            str | None,
            Field(
                pattern="^(open|changed|accepted|rejected)$",
                description="open (to be booked), changed (the purchase changed after booking, "
                "look at it), accepted or rejected",
            ),
        ] = "open",
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List purchases of score sets and items, finished repairs, closed cash registers and
        approved expense claims of all groups of the club that are to be booked (needs
        buchhaltung.lesen). payments are open bank transactions with the amount. status=null lists
        all."""
        params = {"page": page} | given(status=status)
        return await call(ctx, group, "GET", PROPOSALS, params)

    @server.tool(annotations=READ)
    async def get_accounting_proposal(
        ctx: Context,
        proposal: ProposalArg,
        with_candidates: Annotated[
            bool, Field(description="Also list the entries it may be part of already")
        ] = False,
        group: GroupArg = None,
    ) -> Any:
        """Read a proposal with its receipt, its lines and the entry made from it (needs
        buchhaltung.lesen). To book it pass its values to create_accounting_entry, with proposal
        and proposal_version, the day of the payment and the money account."""
        path = f"{PROPOSALS}/{proposal}"
        found = await call(ctx, group, "GET", path)
        if with_candidates:
            found["candidates"] = await call(ctx, group, "GET", f"{path}/candidates")
        return found

    @server.tool(annotations=WRITE)
    async def reject_accounting_proposal(
        ctx: Context,
        proposal: ProposalArg,
        reason: Annotated[
            str, Field(min_length=1, max_length=200, description="Why, in the member's own words")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Say that a purchase is not booked, e.g. because somebody paid it privately (needs
        buchhaltung.buchen). Use link_accounting_proposal when it is in the books already. With
        dry_run=true (default) it only shows the proposal."""
        found = await call(ctx, group, "GET", f"{PROPOSALS}/{proposal}")
        if dry_run:
            return plan(would_reject=found, reason=reason)
        return await decide(ctx, group, found, "reject", {"reason": reason})

    @server.tool(annotations=WRITE)
    async def reopen_accounting_proposal(
        ctx: Context, proposal: ProposalArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take the rejection of a proposal back (needs buchhaltung.buchen). With dry_run=true
        (default) it only shows the proposal."""
        path = f"{PROPOSALS}/{proposal}"
        if dry_run:
            return plan(would_reopen=await call(ctx, group, "GET", path))
        return done(proposal=await call(ctx, group, "POST", f"{path}/reopen"))

    @server.tool(annotations=WRITE)
    async def link_accounting_proposal(
        ctx: Context,
        proposal: ProposalArg,
        entry: EntryArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Link an open proposal with an entry that is in the books already (needs
        buchhaltung.buchen); the entry stays as it is. With dry_run=true (default) it only shows
        both."""
        found = await call(ctx, group, "GET", f"{PROPOSALS}/{proposal}")
        chosen = await lookup.entry(ctx, group, entry)
        if dry_run:
            return plan(would_link=found, entry=chosen)
        return await decide(ctx, group, found, "link", {"entry_id": chosen["id"]})

    @server.tool(annotations=WRITE)
    async def confirm_accounting_proposal(
        ctx: Context,
        proposal: ProposalArg,
        attach_document: Annotated[
            bool, Field(description="Adds the receipt the purchase has now to the entry")
        ] = False,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Say that the change of a purchase after booking was looked at (needs
        buchhaltung.buchen). The entry is not changed: correct it first with
        update_accounting_entry where needed; a reversal is up to the member in the app. With
        dry_run=true (default) it only shows the proposal."""
        found = await call(ctx, group, "GET", f"{PROPOSALS}/{proposal}")
        if dry_run:
            return plan(would_confirm=found, attach_document=attach_document)
        return await decide(ctx, group, found, "confirm", {"attach_document": attach_document})

    @server.tool(annotations=WRITE)
    async def catch_up_accounting_proposals(
        ctx: Context,
        starts_on: date,
        ends_on: date,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Propose the purchases and repairs of a period that have no proposal yet, e.g. from
        before the club kept its books here (needs buchhaltung.buchen). Only days of open fiscal
        years count, at most 500 at once: call again with the same period while left is above 0.
        Proposals that are there follow their purchase if they missed a change. With dry_run=true
        (default) it lists the proposals that would be created, changed and taken back."""
        body = {
            "starts_on": starts_on.isoformat(),
            "ends_on": ends_on.isoformat(),
            "dry_run": dry_run,
        }
        result = await call(ctx, group, "POST", f"{PROPOSALS}/catch-up", body=body)
        return plan(would_catch_up=result) if dry_run else done(result=result)

    @server.tool(annotations=READ)
    async def get_accounting_status(
        ctx: Context,
        kind: Annotated[
            str,
            Field(
                pattern="^(noten.score_set|inventar.item|inventar.maintenance|"
                "organisation.cash_register)$",
                description="What the UUIDs are of: score sets, items, maintenance records or cash "
                "registers",
            ),
        ],
        sources: Annotated[list[uuid.UUID], Field(min_length=1, max_length=200)],
        group: GroupArg = None,
    ) -> Any:
        """Tell whether purchases, repairs or cash registers of the group are booked, open or
        rejected in the books of the club, for members who may edit them (noten.schreiben,
        inventar.schreiben, organisation.kasse).
        Number and reason only come with buchhaltung.lesen."""
        params = {"kind": kind, "source_ids": [str(row) for row in sources]}
        return await call(ctx, group, "GET", "/accounting-status", params)
