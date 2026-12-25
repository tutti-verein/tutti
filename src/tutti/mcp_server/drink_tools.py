# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the drinks of an event by consumption (#1005).

The assistant reads what the drinks should have brought beside the cash registers, types down a
delivery note or the numbers counted at the end and takes the price list over from the last event.
Everything needs ``organisation.kasse``; the PDF is opened in Tutti.

Every tool goes through the API of the group (``call`` of ``tools.py``), and every writing tool
answers a plan unless the assistant passes ``dry_run=false``. A change is sent with the version
that was read for it, so numbers somebody entered meanwhile are not overwritten. As in ``tools.py``
the docstring of each tool is its description for the assistant and has no ``:param`` lines; the
parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field

from tutti.mcp_server.edit_common import Require
from tutti.mcp_server.inventory_common import DELETE, done, dump, listed, plan, refuse
from tutti.mcp_server.organisation_tools import BASE, READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.models import DrinkContainer
from tutti.modules.organisation import drinks
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.drink_api import DrinkQuantityInput
from tutti.modules.organisation.drink_copies import MAX_ARTICLES, MAX_NAME, MAX_PORTIONS, MAX_REST

ProjectArg = Annotated[uuid.UUID, Field(description="UUID of the project")]
ArticleArg = Annotated[uuid.UUID, Field(description="UUID of the article from get_drinks")]
MoneyArg = Annotated[Decimal | None, Field(ge=0, max_digits=10, decimal_places=2)]
RestArg = Annotated[Decimal | None, Field(ge=0, le=MAX_REST, decimal_places=2)]

# What of an article is sent back with a change, besides its version
_ARTICLE_KEYS = (
    "name",
    "container",
    "portions",
    "price",
    "purchase_price",
    "deposit",
    "register_id",
    "line_id",
    "area_id",
)
# What an article is compared with
_TARGET_KEYS = ("register_id", "line_id", "area_id")
_REST_KEYS = ("returned", "leftover", "free", "broken")


class DrinkRest(BaseModel):
    """What was left of one article; numbers left out stay as they are."""

    article_id: uuid.UUID
    returned: int | None = Field(None, ge=0, le=drinks.MAX_CONTAINERS)
    leftover: RestArg = None
    free: RestArg = None
    broken: RestArg = None


def register_drink_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools of the drinks on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission.
    """

    async def read(ctx: Context, group: str | None, project: uuid.UUID) -> dict[str, Any]:
        """Reads the drinks of a project.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param project: Its id.
        :return: A ``DrinksOut``.
        """
        return await call(ctx, group, "GET", f"{BASE}/projects/{project}/drinks")

    def pick(rows: list[dict[str, Any]], wanted: uuid.UUID, message: str) -> dict[str, Any]:
        """Finds an entry of the answer.

        :param rows: Articles or deliveries.
        :param wanted: Its id.
        :param message: What to say when it is not there.
        :return: The entry.
        :raises ToolError: 404 when the project does not have it.
        """
        found = next((row for row in rows if row["id"] == str(wanted)), None)
        if found is None:
            raise refuse(404, message)
        return found

    @server.tool(annotations=READ)
    async def get_drinks(
        ctx: Context, project_id: ProjectArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """Read the drinks of an event (needs organisation.kasse): articles with prices, delivered,
        returned and used quantities, deliveries, cost of goods, and what they should have brought
        beside the income of the cash registers. A negative difference is missing money."""
        return await read(ctx, group, project_id)

    @server.tool(annotations=WRITE)
    async def save_drink_article(
        ctx: Context,
        project_id: ProjectArg,
        article_id: Annotated[
            uuid.UUID | None, Field(description="UUID of the article to change, none for a new one")
        ] = None,
        name: Annotated[str | None, Field(min_length=1, max_length=MAX_NAME)] = None,
        container: Annotated[
            DrinkContainer | None, Field(description="keg, crate or bottle")
        ] = None,
        portions: Annotated[
            Decimal | None,
            Field(
                gt=0,
                le=MAX_PORTIONS,
                decimal_places=2,
                description="Portions one container gives: 20 for a crate of 20 bottles",
            ),
        ] = None,
        price: Annotated[MoneyArg, Field(description="Price of a portion for the guests")] = None,
        purchase_price: Annotated[
            MoneyArg, Field(description="Price of a container without deposit")
        ] = None,
        deposit: Annotated[MoneyArg, Field(description="Deposit of a container")] = None,
        register_id: Annotated[
            uuid.UUID | None,
            Field(description="Cash register that sells it (see list_cash_registers)"),
        ] = None,
        line_id: Annotated[
            uuid.UUID | None,
            Field(description="Kind of income of register_id when it sells more than drinks"),
        ] = None,
        area_id: Annotated[
            uuid.UUID | None,
            Field(description="Area of the shift plan instead of register_id"),
        ] = None,
        clear: Annotated[
            list[Literal["purchase_price", "deposit", "target"]] | None,
            Field(description="What to empty; target is the register or area it is compared with"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add an article to the drinks of an event or change one (needs organisation.kasse); its
        quantities stay. Values left out stay as they are; a new register or area replaces what it
        was compared with. With dry_run=true (default) it only shows what would be saved."""
        await require(ctx, group, CASH)
        body: dict[str, Any] = {}
        if article_id is not None:
            rows = (await read(ctx, group, project_id))["articles"]
            found = pick(rows, article_id, "Diesen Artikel gibt es im Projekt nicht.")
            body = {key: found[key] for key in (*_ARTICLE_KEYS, "version")}
        if register_id is not None or area_id is not None:
            body |= dict.fromkeys(_TARGET_KEYS)
        given = {
            "name": name,
            "container": container.value if container else None,
            "portions": portions,
            "price": price,
            "purchase_price": purchase_price,
            "deposit": deposit,
            "register_id": register_id,
            "line_id": line_id,
            "area_id": area_id,
        }
        body |= {key: str(value) for key, value in given.items() if value is not None}
        for key in clear or []:
            body |= dict.fromkeys(_TARGET_KEYS) if key == "target" else {key: None}
        if missing := [
            key for key in ("name", "container", "portions", "price") if key not in body
        ]:
            raise refuse(422, f"Für einen neuen Artikel fehlt: {', '.join(missing)}.")
        if dry_run:
            return plan(would_save=body)
        if article_id is not None:
            path = f"{BASE}/drink-articles/{article_id}"
            return done(drinks=await call(ctx, group, "PUT", path, body=body))
        path = f"{BASE}/projects/{project_id}/drinks/articles"
        return done(drinks=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_drink_article(
        ctx: Context,
        project_id: ProjectArg,
        article_id: ArticleArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete an article with all its quantities (needs organisation.kasse). With dry_run=true
        (default) it only names it."""
        rows = (await read(ctx, group, project_id))["articles"]
        found = pick(rows, article_id, "Diesen Artikel gibt es im Projekt nicht.")
        if dry_run:
            return plan(would_delete=found)
        params = {"version": found["version"]}
        path = f"{BASE}/drink-articles/{article_id}"
        return done(deleted=found, drinks=await call(ctx, group, "DELETE", path, params))

    @server.tool(annotations=WRITE)
    async def save_drink_delivery(
        ctx: Context,
        project_id: ProjectArg,
        items: Annotated[
            list[DrinkQuantityInput],
            Field(
                min_length=1,
                max_length=MAX_ARTICLES,
                description="Containers of each article as on the delivery note; for a "
                "correction the whole delivery as it shall be",
            ),
        ],
        delivered_on: Annotated[date | None, Field(description="Day of a new delivery")] = None,
        note: Annotated[
            str | None,
            Field(max_length=drinks.MAX_NOTE, description="Supplier or number of the note"),
        ] = None,
        delivery_id: Annotated[
            uuid.UUID | None,
            Field(description="UUID of the delivery to correct, none for a new one"),
        ] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Record a delivery of drinks or correct one (needs organisation.kasse). Create missing
        articles first with save_drink_article. With dry_run=true (default) it only shows the
        delivery with the names of its articles."""
        now = await read(ctx, group, project_id)
        names = {row["id"]: row["name"] for row in now["articles"]}
        if unknown := {str(item.article_id) for item in items} - names.keys():
            raise refuse(404, f"Den Artikel {min(unknown)} gibt es im Projekt nicht.")
        body: dict[str, Any] = {"note": ""}
        if delivery_id is not None:
            found = pick(now["deliveries"], delivery_id, "Diese Lieferung gibt es nicht.")
            body = {key: found[key] for key in ("delivered_on", "version")}
            body["note"] = found["note"] or ""
        if delivered_on is not None:
            body["delivered_on"] = delivered_on.isoformat()
        if note is not None:
            body["note"] = note
        if "delivered_on" not in body:
            raise refuse(422, "Bitte den Tag der Lieferung angeben.")
        if dry_run:
            quantities = {names[str(item.article_id)]: item.quantity for item in items}
            return plan(would_save=body | {"quantities": quantities})
        body["items"] = [dump(item) for item in items]
        if delivery_id is not None:
            path = f"{BASE}/drink-deliveries/{delivery_id}"
            return done(drinks=await call(ctx, group, "PUT", path, body=body))
        path = f"{BASE}/projects/{project_id}/drinks/deliveries"
        return done(drinks=await call(ctx, group, "POST", path, body=body))

    @server.tool(annotations=DELETE)
    async def delete_drink_delivery(
        ctx: Context,
        project_id: ProjectArg,
        delivery_id: Annotated[uuid.UUID, Field(description="UUID from get_drinks")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a delivery of drinks (needs organisation.kasse). With dry_run=true (default) it
        only names it."""
        rows = (await read(ctx, group, project_id))["deliveries"]
        found = pick(rows, delivery_id, "Diese Lieferung gibt es nicht.")
        if dry_run:
            return plan(would_delete=found)
        params = {"version": found["version"]}
        path = f"{BASE}/drink-deliveries/{delivery_id}"
        return done(deleted=found, drinks=await call(ctx, group, "DELETE", path, params))

    @server.tool(annotations=WRITE)
    async def save_drinks_rest(
        ctx: Context,
        project_id: ProjectArg,
        articles: Annotated[
            list[DrinkRest],
            Field(
                min_length=1,
                max_length=MAX_ARTICLES,
                description="Full containers returned, and in portions what was left over, given "
                "away for free and broken. Only pass what somebody really counted",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Record what was left of the drinks at the end of an event (needs organisation.kasse);
        articles and numbers left out stay. With dry_run=true (default) it only shows the
        numbers."""
        rows = (await read(ctx, group, project_id))["articles"]
        body, shown = [], {}
        for each in articles:
            found = pick(rows, each.article_id, f"Den Artikel {each.article_id} gibt es nicht.")
            numbers = {key: found[key] for key in _REST_KEYS} | {
                key: value
                for key, value in dump(each).items()
                if key in _REST_KEYS and value is not None
            }
            shown[found["name"]] = numbers
            body.append({"article_id": found["id"], "version": found["version"], **numbers})
        if dry_run:
            return plan(would_save=shown)
        path = f"{BASE}/projects/{project_id}/drinks/rest"
        return done(drinks=await call(ctx, group, "PUT", path, body={"articles": body}))

    @server.tool(annotations=READ)
    async def list_drink_sources(
        ctx: Context, project_id: ProjectArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """List other events whose articles and prices can be taken over with copy_drink_articles
        (needs organisation.kasse), the latest first."""
        path = f"{BASE}/projects/{project_id}/drinks/sources"
        rows = await read_all(lambda page: call(ctx, group, "GET", path, page))
        return listed("projects", rows)

    @server.tool(annotations=WRITE)
    async def copy_drink_articles(
        ctx: Context,
        project_id: ProjectArg,
        source_project_id: Annotated[uuid.UUID, Field(description="From list_drink_sources")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Take articles and prices over from another event, without quantities (needs
        organisation.kasse). Articles whose name is there already stay as they are. With
        dry_run=true (default) it only names the articles."""
        present = {
            row["name"].casefold() for row in (await read(ctx, group, project_id))["articles"]
        }
        if dry_run:
            rows = (await read(ctx, group, source_project_id))["articles"]
            names = [row["name"] for row in rows if row["name"].casefold() not in present]
            return plan(would_add=names)
        path = f"{BASE}/projects/{project_id}/drinks/copy"
        body = {"project_id": str(source_project_id)}
        return done(**await call(ctx, group, "POST", path, body=body))
