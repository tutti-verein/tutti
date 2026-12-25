# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the public link of a setlist and the return of a handover (#925).

* The public link of a setlist (``/setlists/{id}/share``): read it, create a new one (an earlier
  link stops working at once) and revoke it. Whoever holds the link sees the setlist without an
  account, so the tools say so in their description and the writing ones run as a dry run first.
* A handover (the objects lent on one slip, ``/loans/{id}/handover``): list what is still out and
  take back several objects at once, each with its own state at return.

The tools go through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: ``noten.schreiben`` for the link, the permission of the kind of each object for the
return. As in ``tools.py`` the docstring of each tool is its description for the assistant and
has no ``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from tutti.conditions import ConditionInput
from tutti.loans.api import Units
from tutti.mcp_server.inventory_common import DELETE, done, listed, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg

SetlistIdArg = Annotated[uuid.UUID, Field(description="UUID of the setlist (list_setlists)")]
LoanIdArg = Annotated[
    uuid.UUID, Field(description="UUID of a loan of the handover, e.g. the one on the slip")
]


class HandoverLineArg(BaseModel):
    """One object of a handover to take back."""

    loan_id: uuid.UUID = Field(description="Loan of the object, one of list_handover")
    condition: ConditionInput = Field(None, description="Condition at return, as for return_loan")
    quantity: Units | None = Field(
        None, ge=1, description="Units that come back, all when empty (stocks only)"
    )


def register_share_handover_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the setlist link and the handover on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def get_setlist_share(
        ctx: Context, setlist_id: SetlistIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """Show the public link of a setlist: address, last day it works and whether the public
        page shows the recordings; active=false without a link (needs noten.schreiben). Whoever
        holds the address sees the setlist without an account."""
        return await call(ctx, group, "GET", f"/setlists/{setlist_id}/share")

    @server.tool(annotations=DELETE)
    async def share_setlist(
        ctx: Context,
        setlist_id: SetlistIdArg,
        group: GroupArg = None,
        expires_on: Annotated[
            date | None, Field(description="Last day the link works, empty for no expiry")
        ] = None,
        show_recordings: Annotated[
            bool, Field(description="Whether the public page also shows the recordings")
        ] = False,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a public link for a setlist (needs noten.schreiben). An earlier link stops
        working at once. Anybody with the address sees the setlist without an account, so check
        with the member before creating one. With dry_run=true (default) it only shows the
        current link and what would change."""
        body = {"expires_on": expires_on.isoformat() if expires_on else None}
        body["show_recordings"] = show_recordings
        if dry_run:
            current = await call(ctx, group, "GET", f"/setlists/{setlist_id}/share")
            return plan(current=current, would_create=body)
        return done(share=await call(ctx, group, "PUT", f"/setlists/{setlist_id}/share", body=body))

    @server.tool(annotations=DELETE)
    async def revoke_setlist_share(
        ctx: Context, setlist_id: SetlistIdArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Revoke the public link of a setlist; the address stops working at once (needs
        noten.schreiben). With dry_run=true (default) it only shows the current link."""
        if dry_run:
            current = await call(ctx, group, "GET", f"/setlists/{setlist_id}/share")
            return plan(current=current, would_revoke=current["active"])
        await call(ctx, group, "DELETE", f"/setlists/{setlist_id}/share")
        return done(revoked=True)

    @server.tool(annotations=READ)
    async def list_handover(
        ctx: Context, loan_id: LoanIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List what of a handover (the objects lent on one slip) is still out; empty once
        everything is back. Pass any loan of the slip."""
        return listed("loans", await call(ctx, group, "GET", f"/loans/{loan_id}/handover"))

    @server.tool(annotations=WRITE)
    async def return_handover(
        ctx: Context,
        loan_id: LoanIdArg,
        lines: Annotated[
            list[HandoverLineArg],
            Field(min_length=1, description="The objects to take back, each with its state"),
        ],
        group: GroupArg = None,
        returned_on: Annotated[
            date | None, Field(description="Today when empty, not in the future")
        ] = None,
        note: Annotated[
            str | None, Field(max_length=2000, description="Added to every loan taken back")
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take back several objects of one handover at once, each with its own condition. Only
        objects still out count. With dry_run=true (default) it checks the lines against what is
        still out and writes nothing."""
        body = {
            "returned_on": returned_on.isoformat() if returned_on else None,
            "note": note,
            "lines": [line.model_dump(mode="json", by_alias=True) for line in lines],
        }
        if dry_run:
            out = await call(ctx, group, "GET", f"/loans/{loan_id}/handover")
            open_ids = {item["id"] for item in out}
            unknown = [str(line.loan_id) for line in lines if str(line.loan_id) not in open_ids]
            if len(unknown) == len(lines):
                raise ToolError("Tutti antwortet 422: Wähle mindestens eine Zeile.")
            return plan(still_out=listed("loans", out), would_return=body, ignored=unknown)
        taken = await call(ctx, group, "POST", f"/loans/{loan_id}/handover", body=body)
        return done(loans=taken)
