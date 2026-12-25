# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the setup of the inventory and of lending (#862).

Categories of the inventory, grants to other groups of the account, lists of makers, models and
locations, the shop list, the loan terms per scope and the lines to sign on the slip. These are
settings of the group: reading is open to every member (shares need the right to share), changing
needs the right the API names for each (403 otherwise).

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. Replacing a
list shows what it adds and removes. Deleting a category or a grant is a tool by decision of
14.12.2026: the first call (dry run) names it, the second one (``dry_run=false``) deletes. A
category only goes while no item uses it, the API answers 409 otherwise.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from tutti.api.models import Shown
from tutti.loans.slip_settings_api import SlipSettingsIn
from tutti.loans.terms import MAX_LENGTH
from tutti.mcp_server.inventory_common import (
    DELETE,
    done,
    dump,
    is_uuid,
    listed,
    not_found,
    plan,
)
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.modules.inventar.api import ShareInput
from tutti.modules.inventar.items_api import CategoryInput, CategoryPatch
from tutti.modules.inventar.lists_api import ValueListIn
from tutti.modules.inventar.types import AreaKey

BASE = "/inventory"
CategoryArg = Annotated[
    str,
    Field(
        description="UUID of the category, or its name as list_inventory_categories shows it "
        "(ignoring case); a name used in several areas must be given as UUID"
    ),
]


def find_category(categories: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Finds a category by id or by name.

    :param categories: The categories of the group (``CategoryOut``).
    :param wanted: UUID or name.
    :return: The category.
    :raises ToolError: 404 when none matches, 409 when a name matches several.
    """
    text = wanted.strip()
    if is_uuid(text):
        for category in categories:
            if category["id"] == str(uuid.UUID(text)):
                return category
    else:
        named = [c for c in categories if fold(c["name"]) == fold(text)]
        if len(named) == 1:
            return named[0]
        if named:
            ids = ", ".join(f"{c['area']}: {c['id']}" for c in named)
            raise ToolError(
                f"Tutti antwortet 409: Der Name „{wanted}“ ist nicht eindeutig ({ids})."
            )
    raise not_found(f"Die Kategorie „{wanted}“")


def difference(old: list[str], new: list[str]) -> dict[str, list[str]]:
    """Compares two lists of values, ignoring case.

    :param old: Values stored now.
    :param new: Values that would be stored.
    :return: What the new list adds and what it removes.
    """
    kept = {fold(value) for value in old}
    wanted = {fold(value) for value in new}
    return {
        "added": [value for value in new if fold(value) not in kept],
        "removed": [value for value in old if fold(value) not in wanted],
    }


def register_inventory_admin_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the setup tools of the inventory and of lending on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def categories_of(ctx: Context, group: str | None) -> dict[str, Any]:
        """Reads the areas and categories of the group.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :return: The ``CategoriesOut`` of the API.
        """
        return await call(ctx, group, "GET", f"{BASE}/categories")

    @server.tool(annotations=READ)
    async def list_inventory_categories(ctx: Context, group: GroupArg = None) -> Any:
        """List the areas of the inventory with their extra fields and the categories of the
        group: number prefix, inspection kinds and intervals, size lists and value lists. Use it
        before creating items to see which sizes, values and units a category allows."""
        return await categories_of(ctx, group)

    @server.tool(annotations=WRITE)
    async def create_inventory_category(
        ctx: Context, data: CategoryInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Create a category of the inventory in an area (needs inventar.schreiben). Refused
        with 409 for a name in use and 422 for a wrong prefix, interval or list."""
        body = dump(data)
        if dry_run:
            existing = [c for c in (await categories_of(ctx, group))["categories"]]
            clash = [c["name"] for c in existing if fold(c["name"]) == fold(data.name)]
            return plan(would_create=body, same_name_exists=clash)
        created = await call(ctx, group, "POST", f"{BASE}/categories", body=body)
        return done(category=created)

    @server.tool(annotations=WRITE)
    async def update_inventory_category(
        ctx: Context,
        category: CategoryArg,
        data: CategoryPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a category of the inventory (needs inventar.schreiben): name, number prefix
        (existing numbers stay), inspection kinds and intervals, sizes, value lists. Fields left
        out stay; a list sent replaces the stored one, an empty one clears it. Items keep their
        values when a list changes."""
        found = find_category((await categories_of(ctx, group))["categories"], category)
        body = dump(data, only_set=True)
        if dry_run:
            return plan(category={"id": found["id"], "name": found["name"]}, would_change=body)
        changed = await call(ctx, group, "PATCH", f"{BASE}/categories/{found['id']}", body=body)
        return done(category=changed)

    @server.tool(annotations=DELETE)
    async def delete_inventory_category(
        ctx: Context, category: CategoryArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a category of the inventory that no item uses, retired items included (needs
        inventar.schreiben); 409 while items are in it. With dry_run=true (default) it only
        names the category; call again with dry_run=false to delete."""
        found = find_category((await categories_of(ctx, group))["categories"], category)
        shown = {"id": found["id"], "name": found["name"], "area": found["area"]}
        if dry_run:
            return plan(would_delete=shown)
        await call(ctx, group, "DELETE", f"{BASE}/categories/{found['id']}")
        return done(deleted=shown)

    @server.tool(annotations=READ)
    async def list_inventory_shares(ctx: Context, group: GroupArg = None) -> Any:
        """List the grants of the group to other groups of the same account (given) and those
        it got from them (received): level read, issue or write, for the whole inventory or one
        category (needs the right to share the inventory)."""
        return await call(ctx, group, "GET", f"{BASE}/shares")

    @server.tool(annotations=WRITE)
    async def set_inventory_share(
        ctx: Context, data: ShareInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Grant another group of the same account access to the inventory of this group, or
        change the level of the grant with the same group and scope (needs the right to share).
        The recipient is the UUID of the group, as list_inventory_shares shows it for groups
        that got a grant before."""
        body = dump(data)
        if dry_run:
            shares = await call(ctx, group, "GET", f"{BASE}/shares")
            same = [
                s
                for s in shares["given"]
                if s["recipient_group_id"] == body["recipient_group_id"]
                and s["category_id"] == body["category_id"]
            ]
            return plan(would_set=body, replaces=same)
        share = await call(ctx, group, "PUT", f"{BASE}/shares", body=body)
        return done(share=share)

    @server.tool(annotations=DELETE)
    async def delete_inventory_share(
        ctx: Context,
        share_id: Annotated[uuid.UUID, Field(description="UUID from list_inventory_shares")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take a grant the group gave back (needs the right to share). With dry_run=true
        (default) it only names the grant; call again with dry_run=false to delete."""
        shares = await call(ctx, group, "GET", f"{BASE}/shares")
        found = next((s for s in shares["given"] if s["id"] == str(share_id)), None)
        if found is None:
            raise not_found("Die Freigabe")
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{BASE}/shares/{share_id}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def list_value_lists(ctx: Context, group: GroupArg = None) -> Any:
        """List the lists of makers and models per area and the locations of the inventory.
        Items may only get a maker, model or location from these lists. The shop list is
        list_shops."""
        return listed("lists", await call(ctx, group, "GET", f"{BASE}/value-lists"))

    @server.tool(annotations=WRITE)
    async def set_value_list(
        ctx: Context,
        kind: Annotated[
            Literal["manufacturer", "model", "location"], Field(description="Which list")
        ],
        values: Annotated[
            list[str],
            Field(max_length=1000, description="The values in their order; empty deletes"),
        ],
        group: GroupArg = None,
        area: Annotated[
            AreaKey | None, Field(description="Area key; required for manufacturer and model")
        ] = None,
        manufacturer: Annotated[
            str | None, Field(description="Maker the models belong to; required for model")
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace one list of makers, models or locations of the inventory (needs
        inventar.schreiben). Items keep their values, also those no longer listed; replacing the
        makers of an area drops the model lists of makers that left it. The dry run shows what
        the new list adds and removes."""
        body = dump(ValueListIn(area=area, manufacturer=manufacturer, values=values))
        if dry_run:
            lists = await call(ctx, group, "GET", f"{BASE}/value-lists")
            old = next(
                (
                    entry["values"]
                    for entry in lists
                    if (entry["kind"], entry["area"], entry["manufacturer"])
                    == (kind, area if kind != "location" else None, manufacturer)
                ),
                [],
            )
            return plan(kind=kind, would_set=body, **difference(old, values))
        stored = await call(ctx, group, "PUT", f"{BASE}/value-lists/{kind}", body=body)
        return done(list=stored)

    @server.tool(annotations=READ)
    async def list_shops(ctx: Context, group: GroupArg = None) -> Any:
        """Read the shop list of the group, the shops purchases of inventory items and score
        sets are chosen from, and whether the member may change it."""
        return await call(ctx, group, "GET", "/shops")

    @server.tool(annotations=WRITE)
    async def set_shops(
        ctx: Context,
        values: Annotated[
            list[str], Field(max_length=1000, description="The shops in their order; empty deletes")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace the shop list of the group (needs noten.schreiben or inventar.schreiben).
        Items and score sets keep their shop, also one no longer listed. The dry run shows what
        the new list adds and removes."""
        if dry_run:
            old = (await call(ctx, group, "GET", "/shops"))["values"]
            return plan(would_set=values, **difference(old, values))
        stored = await call(ctx, group, "PUT", "/shops", body={"values": values})
        return done(shops=stored)

    @server.tool(annotations=READ)
    async def get_loan_terms(
        ctx: Context,
        group: GroupArg = None,
        scope: Annotated[
            str | None, Field(description="Only this scope, e.g. noten or inventar.instrument")
        ] = None,
    ) -> Any:
        """Read the loan terms of the group per scope (score sets, each area of the inventory):
        the text a recipient confirms at a handover, empty without terms, and whether the member
        may change it."""
        terms = await call(ctx, group, "GET", "/loan-terms")
        if scope is not None:
            terms = [entry for entry in terms if entry["key"] == scope]
            if not terms:
                raise not_found(f"Den Bereich „{scope}“")
        return {"count": len(terms), "terms": terms}

    @server.tool(annotations=WRITE)
    async def set_loan_terms(
        ctx: Context,
        scope: Annotated[str, Field(description="Key of the scope from get_loan_terms")],
        text: Annotated[
            Annotated[str, Shown(max_length=MAX_LENGTH)],
            Field(description="Plain text, '# ' starts a heading; empty deletes the terms"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace the loan terms of one scope (needs the permission of the scope: noten.schreiben
        or inventar.schreiben). Recipients confirm the terms as they are at the handover. The
        dry run shows the old and the new text."""
        if dry_run:
            terms = await call(ctx, group, "GET", "/loan-terms")
            current = next((entry for entry in terms if entry["key"] == scope), None)
            if current is None:
                raise not_found(f"Den Bereich „{scope}“")
            return plan(scope=scope, current_text=current["text"], would_set=text)
        stored = await call(ctx, group, "PUT", f"/loan-terms/{scope}", body={"text": text})
        return done(terms=stored)

    @server.tool(annotations=READ)
    async def get_slip_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read whether the slip of a handover has a confirmation of receipt with lines to sign
        (signatures) and a line for a parent or guardian (guardian_line)."""
        return await call(ctx, group, "GET", "/slip-settings")

    @server.tool(annotations=WRITE)
    async def set_slip_settings(
        ctx: Context, data: SlipSettingsIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Set both switches of the lines to sign on the slip (needs gruppe.verwalten or the
        right to write in a lending module). This only changes what the printed slip shows; it
        signs nothing."""
        body = dump(data)
        if dry_run:
            current = await call(ctx, group, "GET", "/slip-settings")
            return plan(
                current={k: current[k] for k in ("signatures", "guardian_line")}, would_set=body
            )
        stored = await call(ctx, group, "PUT", "/slip-settings", body=body)
        return done(settings=stored)
