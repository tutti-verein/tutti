# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the printed parts musicians still need (#1467).

The work list of the Notenwart (``noten.schreiben``): read it, note what somebody lost, move
requests to "ready" or "handed over", delete one. A member asks for parts and takes an open request
back with the two ``my`` tools. Every tool goes through the API of the group (``call`` of
``tools.py``), and every writing tool answers a plan unless the assistant passes
``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, not_found, plan
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.modules.noten.part_requests.api import (
    MyPartRequestsIn,
    PartRequestsIn,
    PartRequestStatusIn,
)
from tutti.modules.noten.part_requests.service import PartRequestFilter, PartRequestSort

REQUESTS = "/part-requests"
MINE = f"{REQUESTS}/mine"
PageArg = Annotated[int, Field(ge=1, description="Page, 50 requests each")]
RequestArg = Annotated[uuid.UUID, Field(description="UUID of the request")]


def register_part_request_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the printed parts on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def pick(
        ctx: Context, group: str | None, path: str, ids: set[str], **params: Any
    ) -> list[dict[str, Any]]:
        """Reads the requests a plan is about.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param path: The list, of everybody or of the member.
        :param ids: The wanted ids.
        :param params: Filters of the list.
        :return: Their rows.
        :raises ToolError: 404 when one is not in the list.
        """
        rows = await read_all(lambda page: call(ctx, group, "GET", path, page), params)
        found = [row for row in rows if row["id"] in ids]
        if len(found) < len(ids):
            missing = sorted(ids - {row["id"] for row in found})
            raise not_found(f"Die Anfrage „{missing[0]}“")
        return found

    @server.tool(annotations=READ)
    async def list_part_requests(
        ctx: Context,
        which: Annotated[
            PartRequestFilter, Field(description="pending is open and ready together")
        ] = PartRequestFilter.PENDING,
        q: Annotated[str, Field(max_length=200, description="Text in the name or title")] = "",
        membership_id: Annotated[
            uuid.UUID | None, Field(description="Only what this member needs")
        ] = None,
        score_set_id: Annotated[
            uuid.UUID | None, Field(description="Only parts of this score set")
        ] = None,
        sort: PartRequestSort = PartRequestSort.PERSON,
        page: PageArg = 1,
        group: GroupArg = None,
    ) -> Any:
        """List which musicians still need which printed parts (needs noten.schreiben): person,
        piece, part, reason, status and the PDFs of the part in the archive. The merged PDF to
        print is a download and not available through the assistant."""
        params = {"which": which, "q": q, "sort": sort, "page": page, "per_page": 50}
        if membership_id:
            params["membership_id"] = str(membership_id)
        if score_set_id:
            params["score_set_id"] = str(score_set_id)
        return await call(ctx, group, "GET", REQUESTS, params)

    @server.tool(annotations=WRITE)
    async def create_part_requests(
        ctx: Context, data: PartRequestsIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Note printed parts a musician needs (needs noten.schreiben), for example because they
        lost them. The person is a membership_id (list_members) or a name; the name of exactly one
        member means that member, any other stays text. Each item names a score_set_id
        (search_score_sets) or, for a piece the archive does not have, a title. Without
        an instrument a member gets the part of the profile. 409 when the member
        already waits for the same part. With dry_run=true (default) it only shows the input."""
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            return plan(would_create=body)
        return done(requests=await call(ctx, group, "POST", REQUESTS, body=body))

    @server.tool(annotations=WRITE)
    async def set_part_requests_status(
        ctx: Context, data: PartRequestStatusIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Move requests for printed parts to a status (needs noten.schreiben): open, ready (lies
        ready to be picked up), handed_over or declined. The answer is what the musician reads
        next to it, needed for declined. All of them change or none. With dry_run=true (default)
        it only names the requests."""
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            found = await pick(ctx, group, REQUESTS, set(body["ids"]), which="all")
            return plan(requests=found, would_change=body)
        return done(requests=await call(ctx, group, "POST", f"{REQUESTS}/status", body=body))

    @server.tool(annotations=DELETE)
    async def delete_part_request(
        ctx: Context, request_id: RequestArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a request for a printed part, for example one entered by mistake (needs
        noten.schreiben). What was handed over is better marked with set_part_requests_status.
        With dry_run=true (default) it only names the request."""
        if dry_run:
            found = await pick(ctx, group, REQUESTS, {str(request_id)}, which="all")
            return plan(would_delete=found[0])
        await call(ctx, group, "DELETE", f"{REQUESTS}/{request_id}")
        return done(deleted=str(request_id))

    @server.tool(annotations=READ)
    async def list_my_part_requests(ctx: Context, page: PageArg = 1, group: GroupArg = None) -> Any:
        """List the printed parts the signed-in member asked for or the Notenwart noted for them,
        with status and answer: first what lies ready, then what is open, then what is done."""
        return await call(ctx, group, "GET", MINE, {"page": page, "per_page": 50})

    @server.tool(annotations=WRITE)
    async def create_my_part_requests(
        ctx: Context, data: MyPartRequestsIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Ask the Notenwart for printed parts for the signed-in member, for example without a
        printer. Each item names a score_set_id (search_score_sets) or, for a piece the archive
        does not have, a title; without an instrument the part of the profile is taken. 409
        for a part already asked for. With dry_run=true (default) it only shows the input."""
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            return plan(would_create=body)
        return done(requests=await call(ctx, group, "POST", MINE, body=body))

    @server.tool(annotations=DELETE)
    async def withdraw_my_part_request(
        ctx: Context, request_id: RequestArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take an own request for a printed part back while it is open. With dry_run=true
        (default) it only names the request."""
        if dry_run:
            found = await pick(ctx, group, MINE, {str(request_id)})
            return plan(would_withdraw=found[0])
        await call(ctx, group, "DELETE", f"{MINE}/{request_id}")
        return done(withdrawn=str(request_id))
