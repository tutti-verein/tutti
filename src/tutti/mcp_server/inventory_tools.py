# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the items of the inventory (#862).

Create, change, retire, restore and delete items, find one by its inventory number, read and
extend its history, list its maintenance, reservations, attachments and the candidates for a set,
add parts to a set, and the views "my equipment" and "sizes". Everything goes through the API of
the group (``call`` of ``tools.py``), so the rights of the member apply: reading is open to every
member with the inventory, writing needs ``inventar.schreiben`` (403 otherwise), the history needs
it too.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``: the dry run
loads the item, checks the rules that are cheap to check (retired, issued) and reports what would
be written. Deleting is a tool here by decision of 14.12.2026: the first call (dry run) names what
goes, the second one (``dry_run=false``) deletes. Files are not transferred: uploads and downloads
of attachments stay in the app, the tools list and change their data.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.history.views import CorrectionInput
from tutti.mcp_server.inventory_common import (
    DELETE,
    ItemArg,
    compact_item,
    done,
    dump,
    find_item,
    listed,
    not_found,
    plan,
    refuse,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.modules.inventar.attachments_api import AttachmentPatch
from tutti.modules.inventar.items_api import ItemInput, ItemPatch, PartsInput, RetireInput
from tutti.modules.inventar.types import AreaKey

BASE = "/inventory"


def register_inventory_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the inventory items on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def item_of(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Loads an item by UUID or number.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or inventory number.
        :return: The item.
        """
        return await find_item(call, ctx, group, wanted)

    @server.tool(annotations=READ)
    async def find_inventory_item_by_number(
        ctx: Context,
        number: Annotated[str, Field(description="Inventory number from the label, e.g. BL-0012")],
        group: GroupArg = None,
    ) -> Any:
        """Find one inventory item by the inventory number on its label (ignoring case). Returns
        the own item with that number, else the one item another group shares; 404 when the
        group sees none."""
        return await item_of(ctx, group, number)

    @server.tool(annotations=WRITE)
    async def create_inventory_item(
        ctx: Context, data: ItemInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Create an inventory item (needs inventar.schreiben). Area, name and the rest follow
        the lists of the group; makers, models, locations and shops must be on their lists
        (list_value_lists, list_shops), sizes and values on those of the category
        (list_inventory_categories). An empty number takes the next one of the category. A dry
        run shows the item that would be created; the API checks the lists on the real write."""
        body = dump(data)
        if dry_run:
            return plan(would_create=body)
        created = await call(ctx, group, "POST", f"{BASE}/items", body=body)
        return done(item=created)

    @server.tool(annotations=WRITE)
    async def update_inventory_item(
        ctx: Context,
        item: ItemArg,
        data: ItemPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change an inventory item (needs inventar.schreiben, only the group that owns it).
        Fields left out stay, null clears an optional field; details replaces all extra fields and
        purchase all purchase fields. The area never changes."""
        current = await item_of(ctx, group, item)
        body = dump(data, only_set=True)
        if dry_run:
            return plan(item=compact_item(current), would_change=body)
        changed = await call(ctx, group, "PATCH", f"{BASE}/items/{current['id']}", body=body)
        return done(item=changed)

    @server.tool(annotations=DELETE)
    async def retire_inventory_item(
        ctx: Context,
        item: ItemArg,
        data: RetireInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Retire an inventory item (needs inventar.schreiben): it leaves the lists in use, its
        history stays and restore_inventory_item takes it back. Refused with 409 when it is
        retired already or still issued."""
        current = await item_of(ctx, group, item)
        if current["retired_on"]:
            raise refuse(409, "Der Gegenstand ist schon ausgemustert.")
        if current["issued"]:
            raise refuse(409, "Der Gegenstand ist noch ausgegeben.")
        body = dump(data)
        if dry_run:
            return plan(item=compact_item(current), would_retire=body)
        retired = await call(ctx, group, "POST", f"{BASE}/items/{current['id']}/retire", body=body)
        return done(item=retired)

    @server.tool(annotations=WRITE)
    async def restore_inventory_item(
        ctx: Context, item: ItemArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Take back the retirement of an inventory item (needs inventar.schreiben). Refused with
        409 when the item is not retired."""
        current = await item_of(ctx, group, item)
        if not current["retired_on"]:
            raise refuse(409, "Der Gegenstand ist nicht ausgemustert.")
        if dry_run:
            return plan(would_restore=compact_item(current))
        restored = await call(ctx, group, "POST", f"{BASE}/items/{current['id']}/restore")
        return done(item=restored)

    @server.tool(annotations=DELETE)
    async def delete_inventory_item(
        ctx: Context, item: ItemArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete an inventory item for good, with its history, maintenance and attachments
        (needs inventar.schreiben, only the group that owns it). Meant for items entered by
        mistake; use retire_inventory_item for everything that existed. Refused with 409 while
        it is issued, also by a group it is shared with. With dry_run=true (default) it only
        names the item; call again with dry_run=false to delete."""
        current = await item_of(ctx, group, item)
        if current["issued"]:
            raise refuse(409, "Der Gegenstand ist noch ausgegeben.")
        if dry_run:
            return plan(would_delete=compact_item(current))
        await call(ctx, group, "DELETE", f"{BASE}/items/{current['id']}")
        return done(deleted=compact_item(current))

    @server.tool(annotations=READ)
    async def list_item_events(
        ctx: Context,
        item: ItemArg,
        group: GroupArg = None,
        event: Annotated[str | None, Field(max_length=32, description="Only this event")] = None,
        page: Annotated[int, Field(ge=1, le=10000)] = 1,
    ) -> Any:
        """Read the history of an inventory item, newest first, 50 events per page (needs
        inventar.schreiben, only the group that owns the item)."""
        current = await item_of(ctx, group, item)
        params = {"event": event, "page": page}
        return await call(ctx, group, "GET", f"{BASE}/items/{current['id']}/events", params)

    @server.tool(annotations=WRITE)
    async def add_item_event(
        ctx: Context,
        item: ItemArg,
        data: CorrectionInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a correction note to the history of an inventory item (needs
        inventar.schreiben, only the group that owns it). Earlier events stay unchanged."""
        current = await item_of(ctx, group, item)
        body = dump(data)
        if dry_run:
            return plan(item=compact_item(current), would_add=body)
        event = await call(ctx, group, "POST", f"{BASE}/items/{current['id']}/events", body=body)
        return done(event=event)

    @server.tool(annotations=READ)
    async def list_item_maintenance(ctx: Context, item: ItemArg, group: GroupArg = None) -> Any:
        """List the maintenance records of one inventory item (own item only), open ones first,
        then the newest. list_maintenance shows what is due across the whole inventory."""
        current = await item_of(ctx, group, item)
        path = f"{BASE}/items/{current['id']}/maintenance"
        records = await read_all(lambda page: call(ctx, group, "GET", path, page))
        return listed("records", records)

    @server.tool(annotations=DELETE)
    async def delete_maintenance(
        ctx: Context,
        maintenance_id: Annotated[uuid.UUID, Field(description="UUID of the record")],
        group: GroupArg = None,
        item: Annotated[
            str | None,
            Field(
                description="Item of the record (UUID or number); lets the dry run show the "
                "record, an unknown record is then a 404"
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a maintenance record made by mistake; the history of the item keeps it. With
        dry_run=true (default) it only names the record when item is given; call again with
        dry_run=false to delete."""
        shown: dict[str, Any] | None = None
        if item is not None:
            current = await item_of(ctx, group, item)
            path = f"{BASE}/items/{current['id']}/maintenance"
            records = await read_all(lambda page: call(ctx, group, "GET", path, page))
            shown = next((r for r in records if r["id"] == str(maintenance_id)), None)
            if shown is None:
                raise not_found("Den Wartungseintrag")
        if dry_run:
            return plan(would_delete=shown or {"id": str(maintenance_id)})
        await call(ctx, group, "DELETE", f"{BASE}/maintenance/{maintenance_id}")
        return done(deleted=shown or {"id": str(maintenance_id)})

    @server.tool(annotations=READ)
    async def list_item_reservations(ctx: Context, item: ItemArg, group: GroupArg = None) -> Any:
        """List the reservations of projects for an inventory item that are not over yet: in
        their period the item does not go out. Each has an id for cancel_item_reservation."""
        current = await item_of(ctx, group, item)
        found = await call(ctx, group, "GET", f"{BASE}/items/{current['id']}/reservations")
        return listed("reservations", found)

    @server.tool(annotations=DELETE)
    async def cancel_item_reservation(
        ctx: Context,
        item: ItemArg,
        reservation_id: Annotated[uuid.UUID, Field(description="UUID from list_item_reservations")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Cancel a reservation of a project for an inventory item (needs inventar.schreiben or
        organisation.schreiben in the group that reserved it). With dry_run=true (default) it only
        names the reservation; call again with dry_run=false to cancel."""
        current = await item_of(ctx, group, item)
        path = f"{BASE}/items/{current['id']}/reservations"
        found = next(
            (r for r in await call(ctx, group, "GET", path) if r["id"] == str(reservation_id)),
            None,
        )
        if found is None:
            raise not_found("Die Reservierung")
        if dry_run:
            return plan(item=compact_item(current), would_cancel=found)
        await call(ctx, group, "DELETE", f"{path}/{reservation_id}")
        return done(cancelled=found)

    @server.tool(annotations=READ)
    async def list_item_part_candidates(
        ctx: Context,
        item: ItemArg,
        group: GroupArg = None,
        query: Annotated[
            str, Field(max_length=200, description="Words of number, name, maker")
        ] = "",
        area: Annotated[AreaKey | None, Field(description="Only this area")] = None,
        category_id: Annotated[uuid.UUID | None, Field(description="Only this category")] = None,
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> Any:
        """List the items that can become parts of the set of an inventory item: single items of
        the group, not retired, in no set yet. Empty when the item cannot be a main item."""
        current = await item_of(ctx, group, item)
        params = {"q": query, "area": area, "category_id": category_id, "page": page}
        return await call(
            ctx, group, "GET", f"{BASE}/items/{current['id']}/part-candidates", params
        )

    @server.tool(annotations=WRITE)
    async def add_item_parts(
        ctx: Context,
        item: ItemArg,
        parts: Annotated[
            list[str],
            Field(
                min_length=1,
                max_length=100,
                description="Items that become parts (UUID or number each), from "
                "list_item_part_candidates",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add items to the set of a main inventory item, all or none (needs inventar.schreiben).
        A part that cannot join is named in the 422 and nothing is added."""
        main = await item_of(ctx, group, item)
        found = [await item_of(ctx, group, part) for part in parts]
        if dry_run:
            return plan(main=compact_item(main), would_add=[compact_item(part) for part in found])
        body = dump(PartsInput(item_ids=[part["id"] for part in found]))
        changed = await call(ctx, group, "POST", f"{BASE}/items/{main['id']}/parts", body=body)
        return done(item=changed)

    @server.tool(annotations=READ)
    async def list_item_attachments(ctx: Context, item: ItemArg, group: GroupArg = None) -> Any:
        """List the photos of an inventory item, and its documents for members who may change
        it, with title, position, cover and invoice marks. The files are not transferred."""
        current = await item_of(ctx, group, item)
        found = await call(ctx, group, "GET", f"{BASE}/items/{current['id']}/attachments")
        return listed("attachments", found)

    @server.tool(annotations=WRITE)
    async def update_item_attachment(
        ctx: Context,
        item: ItemArg,
        attachment_id: Annotated[uuid.UUID, Field(description="UUID from list_item_attachments")],
        data: AttachmentPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change title, order, cover, invoice mark or maintenance record of an attachment of
        an inventory item (needs inventar.schreiben). Fields left out stay as they are."""
        current = await item_of(ctx, group, item)
        path = f"{BASE}/items/{current['id']}/attachments"
        body = dump(data, only_set=True)
        if dry_run:
            attachments = await call(ctx, group, "GET", path)
            found = next((a for a in attachments if a["id"] == str(attachment_id)), None)
            if found is None:
                raise not_found("Den Anhang")
            return plan(attachment=found, would_change=body)
        changed = await call(ctx, group, "PATCH", f"{path}/{attachment_id}", body=body)
        return done(attachment=changed)

    @server.tool(annotations=DELETE)
    async def delete_item_attachment(
        ctx: Context,
        item: ItemArg,
        attachment_id: Annotated[uuid.UUID, Field(description="UUID from list_item_attachments")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove an attachment (photo or document) of an inventory item, file included (needs
        inventar.schreiben). A removed cover hands over to the next photo. With dry_run=true
        (default) it only names the attachment; call again with dry_run=false to remove it."""
        current = await item_of(ctx, group, item)
        path = f"{BASE}/items/{current['id']}/attachments"
        attachments = await call(ctx, group, "GET", path)
        found = next((a for a in attachments if a["id"] == str(attachment_id)), None)
        if found is None:
            raise not_found("Den Anhang")
        if dry_run:
            return plan(item=compact_item(current), would_delete=found)
        await call(ctx, group, "DELETE", f"{path}/{attachment_id}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_inventory_overview(ctx: Context, group: GroupArg = None) -> Any:
        """Get the start page of the inventory as data: the number of items per area, further
        figures and charts (condition, inspections, spending) only for those with the right, and
        the blocks of overdue issues with the recipient (needs inventar.ausgeben) and due
        inspections or repairs (needs inventar.schreiben). Paths are pages of the group in the
        app."""
        return await call(ctx, group, "GET", f"{BASE}/overview")

    @server.tool(annotations=READ)
    async def list_my_inventory(ctx: Context, group: GroupArg = None) -> Any:
        """List the inventory items the group issued to the signed-in member and has not taken
        back (needs inventar.eigene), the next return first, with the loan terms and whether the
        receipt is confirmed. Confirming is done by the member in the app, not by the assistant."""
        return listed("items", await call(ctx, group, "GET", f"{BASE}/mine"))

    @server.tool(annotations=READ)
    async def list_inventory_sizes(
        ctx: Context,
        group: GroupArg = None,
        area: Annotated[AreaKey, Field(description="An area whose items have sizes")] = "clothing",
    ) -> Any:
        """Count the inventory items in use per category, part and size, e.g. how many uniform
        jackets of size 50 are in stock, free or issued."""
        return await call(ctx, group, "GET", f"{BASE}/sizes", {"area": area})
