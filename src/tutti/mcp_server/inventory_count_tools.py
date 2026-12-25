# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the stocktaking of the inventory ("Inventur", #862).

List and read counts, start one for an area or a location, check off entries by their inventory
number or enter a result, finish a count, retire the items that were missing, and delete an open
count started by mistake. Every route needs ``inventar.schreiben``; the API answers 404 for a
count of another group and 409 or 422 for a change to a finished one.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``: the dry
run reads the count and names the entries it would touch. Deleting an open count is a tool by the
decision of 14.12.2026, with the same two calls.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field

from tutti.api.paging import MAX_PAGE, MAX_PER_PAGE, PER_PAGE
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    is_uuid,
    not_found,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.modules.inventar.counts_api import (
    CountEntryPatch,
    CountFinishInput,
    CountInput,
    CountRetireInput,
    CountScanInput,
)

BASE = "/inventory/counts"
CountArg = Annotated[uuid.UUID, Field(description="UUID of the count (see list_inventory_counts)")]


class CountEntryFilter(BaseModel):
    """Which entries of a stocktaking to list."""

    state: Literal["open", "found", "missing", "deviation"] | None = Field(
        None, description="Only entries in this state; deviation includes the missing ones"
    )
    inventory_number: str | None = Field(None, max_length=300)
    page: int = Field(1, ge=1, le=MAX_PAGE)
    per_page: int = Field(PER_PAGE, ge=1, le=MAX_PER_PAGE)


def compact_count(count: dict[str, Any]) -> dict[str, Any]:
    """Shortens a count of the API to what a plan needs to name it.

    :param count: A ``CountOut``.
    :return: Id, scope, note, start, finish and the summary.
    """
    keys = ("id", "scope", "note", "started_at", "finished_at", "summary")
    return {key: count.get(key) for key in keys}


async def find_entry(read: Callable[..., Awaitable[Any]], wanted: str) -> dict[str, Any]:
    """Finds an entry of a count by id or inventory number.

    :param read: Reads a path below the entries of the count, with query parameters.
    :param wanted: UUID of the entry or the inventory number.
    :return: The entry.
    :raises ToolError: 404 when the count has no such entry.
    """
    text = wanted.strip()
    if is_uuid(text):
        return await read(f"/{uuid.UUID(text)}")
    found = (await read("", {"inventory_number": text}))["items"]
    if not found:
        raise not_found(f"Den Eintrag „{wanted}“ in dieser Inventur")
    return found[0]


def refuse_finished(count: dict[str, Any]) -> None:
    """Refuses a change to a finished count, like the API does.

    :param count: The count as the API returned it.
    :raises ToolError: With status 409 in the text when the count is finished.
    """
    if count["finished_at"] is not None:
        raise refuse(409, "Die Inventur ist abgeschlossen und lässt sich nicht mehr ändern.")


def register_inventory_count_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the stocktaking tools on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    @server.tool(annotations=READ)
    async def list_inventory_counts(ctx: Context, group: GroupArg = None) -> Any:
        """List the stocktakings of the group, open ones first, then the newest, each with its
        scope and how far it is (needs inventar.schreiben)."""
        counts = await read_all(lambda page: call(ctx, group, "GET", BASE, page))
        return {"count": len(counts), "counts": counts}

    @server.tool(annotations=READ)
    async def get_inventory_count(ctx: Context, count_id: CountArg, group: GroupArg = None) -> Any:
        """Read one stocktaking: scope, note, start, finish and how far it is. Its entries come
        from list_count_entries."""
        return await call(ctx, group, "GET", f"{BASE}/{count_id}")

    @server.tool(annotations=READ)
    async def list_count_entries(
        ctx: Context,
        count_id: CountArg,
        wanted: Annotated[
            CountEntryFilter | None,
            Field(description="State or inventory number to look for, page and per_page (max 200)"),
        ] = None,
        group: GroupArg = None,
    ) -> Any:
        """List the entries of a stocktaking by inventory number, page by page: target, counted
        quantity, state (open, found, missing, deviation), condition and note."""
        params = dump(wanted or CountEntryFilter())
        return await call(ctx, group, "GET", f"{BASE}/{count_id}/entries", params)

    @server.tool(annotations=WRITE)
    async def create_inventory_count(
        ctx: Context, data: CountInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Start a stocktaking with the own items in use of an area and/or a location (needs
        inventar.schreiben). The list of entries is fixed at the start. The dry run reports how
        many items match the scope."""
        body = dump(data)
        if dry_run:
            params = {"area": data.area, "location": data.location, "origin": "own", "per_page": 10}
            found = await call(ctx, group, "GET", "/inventory/items", params)
            return plan(would_start=body, items_in_scope=found["total"])
        count = await call(ctx, group, "POST", BASE, body=body)
        return done(count=count)

    @server.tool(annotations=WRITE)
    async def update_count_entry(
        ctx: Context,
        count_id: CountArg,
        entry: Annotated[str, Field(description="UUID of the entry or its inventory number")],
        data: CountEntryPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Write the result of one entry of an open stocktaking: counted quantity (0 missing, a
        single item 0 or 1, null undoes the check), condition seen and note. Fields left out
        stay. Refused with 409 for a finished count."""
        current = await call(ctx, group, "GET", f"{BASE}/{count_id}")
        refuse_finished(current)

        async def read(path: str, params: dict[str, Any] | None = None) -> Any:
            """Reads below the entries of this count."""
            return await call(ctx, group, "GET", f"{BASE}/{count_id}/entries{path}", params)

        found = await find_entry(read, entry)
        body = dump(data, only_set=True)
        if dry_run:
            return plan(entry=found, would_change=body)
        changed = await call(
            ctx, group, "PATCH", f"{BASE}/{count_id}/entries/{found['id']}", body=body
        )
        return done(entry=changed)

    @server.tool(annotations=WRITE)
    async def scan_inventory_count(
        ctx: Context,
        count_id: CountArg,
        data: CountScanInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Check off an entry of an open stocktaking by an inventory number or the address of a
        scanned QR code. The outcome says found, added (not on the list before), already or
        quantity (a stock whose quantity is still to be entered with update_count_entry)."""
        if dry_run:
            current = await call(ctx, group, "GET", f"{BASE}/{count_id}")
            refuse_finished(current)
            number = data.inventory_number
            params = {"inventory_number": number}
            found = await call(ctx, group, "GET", f"{BASE}/{count_id}/entries", params)
            entry = found["items"][0] if found["items"] else None
            return plan(count=compact_count(current), would_check=number, entry=entry)
        result = await call(ctx, group, "POST", f"{BASE}/{count_id}/scan", body=dump(data))
        return done(**result)

    @server.tool(annotations=DELETE)
    async def finish_inventory_count(
        ctx: Context,
        count_id: CountArg,
        group: GroupArg = None,
        adopt_quantities: Annotated[
            bool, Field(description="Counted quantities of stocks replace the stored ones")
        ] = False,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Finish a stocktaking and write its results to the items (conditions, last check,
        with adopt_quantities the counted quantities). A finished count cannot be changed any
        more. The dry run shows the summary: how many entries are still unchecked."""
        current = await call(ctx, group, "GET", f"{BASE}/{count_id}")
        body = dump(CountFinishInput(adopt_quantities=adopt_quantities))
        if dry_run:
            return plan(count=compact_count(current), would_finish=body)
        finished = await call(ctx, group, "POST", f"{BASE}/{count_id}/finish", body=body)
        return done(count=finished)

    @server.tool(annotations=DELETE)
    async def retire_inventory_count(
        ctx: Context,
        count_id: CountArg,
        data: CountRetireInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Retire the items of the missing entries of a finished stocktaking (entry_ids null
        for all missing ones). Items that cannot be retired (still issued) are named in
        problems. Refused with 409 while the count is open."""
        current = await call(ctx, group, "GET", f"{BASE}/{count_id}")
        if current["finished_at"] is None:
            raise refuse(
                409, "Fehlende Gegenstände lassen sich erst nach dem Abschluss aussondern."
            )
        wanted = {str(i) for i in data.entry_ids} if data.entry_ids is not None else None
        if dry_run:
            missing = await read_all(
                lambda page: call(ctx, group, "GET", f"{BASE}/{count_id}/entries", page),
                {"state": "missing"},
            )
            would = [entry for entry in missing if wanted is None or entry["id"] in wanted]
            return plan(count=compact_count(current), would_retire=would)
        result = await call(ctx, group, "POST", f"{BASE}/{count_id}/retire", body=dump(data))
        return done(**result)

    @server.tool(annotations=DELETE)
    async def delete_inventory_count(
        ctx: Context, count_id: CountArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an open stocktaking started by mistake, with its entries (needs
        inventar.schreiben); a finished one cannot be deleted. With dry_run=true (default) it
        only names the count; call again with dry_run=false to delete."""
        current = await call(ctx, group, "GET", f"{BASE}/{count_id}")
        refuse_finished(current)
        if dry_run:
            return plan(would_delete=compact_count(current))
        await call(ctx, group, "DELETE", f"{BASE}/{count_id}")
        return done(deleted=compact_count(current))
