# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the list to bring and its slip templates (#863).

``project_tools.py`` reads the list to bring of a project (``get_project_bring_list``) and adds a
category to a day. Here are the rest of the routes: read, change and delete a category, record,
change and delete a pledge ("who brings what"), and the slip templates of the group (list, read,
create, create the example, change, delete, remove the picture).

Not here, because they are no JSON: the upload and the download of the picture of a slip
template and the PDF of the slips; they are listed in ``tests/test_mcp_api_coverage.py``.

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``. A dry run
checks the right of the real run first (``organisation.helfer`` for categories and pledges,
``organisation.vorlagen`` for slip templates) and names what it would write. As in ``tools.py``
the docstring of each tool is its description for the assistant and has no ``:param`` lines; the
parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.edit_common import (
    Require,
    changed_body,
    delete_entry,
    loaded,
    patch_entry,
    planned,
)
from tutti.mcp_server.inventory_common import DELETE, done, dump, listed, refuse
from tutti.mcp_server.organisation_tools import (
    BASE,
    READ,
    WRITE,
    CallApi,
    DryRunArg,
    GroupArg,
    find_template,
)
from tutti.mcp_server.shift_tools import HELPERS_RIGHT
from tutti.modules.organisation.bring_api import (
    BringCategoryPatch,
    BringPledgeInput,
    BringPledgePatch,
)
from tutti.modules.organisation.bring_slip_api import (
    SlipTemplateInput,
    SlipTemplatePatch,
)

TEMPLATES_RIGHT = "organisation.vorlagen"

CategoryIdArg = Annotated[
    uuid.UUID,
    Field(description="UUID of the category (see get_project_bring_list)"),
]
PledgeIdArg = Annotated[uuid.UUID, Field(description="UUID of the pledge (see get_bring_category)")]
SlipArg = Annotated[
    str, Field(description="UUID or name of the slip template (see list_bring_slip_templates)")
]


def named_category(category: dict[str, Any]) -> dict[str, Any]:
    """Shortens a category to what a plan needs to name it.

    :param category: A ``BringCategoryOut``.
    :return: Id, name, day, pieces needed and the number of pledges.
    """
    return {
        **{key: category.get(key) for key in ("id", "name", "day", "needed")},
        "pledges": len(category.get("pledges") or []),
    }


def named_pledge(pledge: dict[str, Any], category: dict[str, Any]) -> dict[str, Any]:
    """Names a pledge with the category it is in.

    :param pledge: A ``BringPledgeOut``.
    :param category: The category (``BringCategoryOut``).
    :return: Id, who brings, sort, quantity and the category with its day.
    """
    return {
        **{key: pledge.get(key) for key in ("id", "name", "variety", "quantity", "tentative")},
        "category": f"{category['name']} ({category['day']})",
    }


def named_slip(template: dict[str, Any]) -> dict[str, Any]:
    """Shortens a slip template to what a plan needs to name it.

    :param template: A ``SlipTemplateOut``.
    :return: Id, name, heading, the number of ingredients and whether it has a picture.
    """
    return {
        **{key: template.get(key) for key in ("id", "name", "title", "has_image")},
        "ingredients": len(template.get("ingredients") or []),
    }


def register_bring_tools(server: MCPServer, call: CallApi, require: Require) -> None:
    """Registers the tools for the list to bring and its slip templates on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param require: Refuses a call when the member lacks a permission, so a dry run is refused
        like the writing it previews.
    """

    async def category_of(
        ctx: Context, group: str | None, category_id: uuid.UUID
    ) -> dict[str, Any]:
        """Loads a category with its pledges.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param category_id: Id of the category.
        :return: The category (``BringCategoryOut``).
        :raises ToolError: 404 for a category of another group.
        """
        return await call(ctx, group, "GET", f"{BASE}/bring-categories/{category_id}")

    async def pledge_of(
        ctx: Context, group: str | None, category_id: uuid.UUID, pledge_id: uuid.UUID
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Finds a pledge in its category.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param category_id: Id of the category the pledge is in.
        :param pledge_id: Id of the pledge.
        :return: The category and the pledge.
        :raises ToolError: 404 when the category does not have the pledge.
        """
        category = await category_of(ctx, group, category_id)
        for pledge in category["pledges"]:
            if pledge["id"] == str(pledge_id):
                return category, pledge
        raise refuse(404, "Die Zusage gibt es in dieser Kategorie nicht.")

    async def slip_of(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a slip template of the group by its id or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name (or a unique part of it).
        :return: The template (``SlipTemplateOut``).
        :raises ToolError: When none or several templates fit.
        """
        templates = await call(ctx, group, "GET", f"{BASE}/bring-slip-templates")
        return find_template(templates, wanted)

    # --- Categories ------------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def get_bring_category(
        ctx: Context, category_id: CategoryIdArg, group: GroupArg = None
    ) -> Any:
        """Get one category of the list to bring with its pledges (who brings what, with
        pledge ids), the figures against the need and last year's figures."""
        return await category_of(ctx, group, category_id)

    @server.tool(annotations=WRITE)
    async def update_bring_category(
        ctx: Context,
        category_id: CategoryIdArg,
        data: BringCategoryPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a category of the list to bring: day, name, pieces needed, position, slip
        template, drop-off place and time (needs organisation.helfer); only the fields sent
        change."""
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: category_of(ctx, group, category_id),
            name=named_category,
            noun="category",
            path=f"{BASE}/bring-categories/{category_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_bring_category(
        ctx: Context,
        category_id: CategoryIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a category of the list to bring with its pledges (needs organisation.helfer).
        With dry_run=true (default) it only names the category and counts its pledges."""
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            right=HELPERS_RIGHT,
            load=lambda: category_of(ctx, group, category_id),
            name=named_category,
            path=f"{BASE}/bring-categories/{category_id}",
            dry_run=dry_run,
            hint=_pledge_hint(),
        )

    # --- Pledges ---------------------------------------------------------------------------

    @server.tool(annotations=WRITE)
    async def add_bring_pledge(
        ctx: Context,
        category_id: CategoryIdArg,
        data: BringPledgeInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Record a pledge in a category of the list to bring: a person of the card index
        (person_id) or a name in free text, the sort, the quantity, a hint and whether it is
        "unsicher" (needs organisation.helfer)."""
        await require(ctx, group, HELPERS_RIGHT)
        category = await category_of(ctx, group, category_id)
        body = dump(data)
        if dry_run:
            return planned(category=named_category(category), would_create=body)
        created = await call(
            ctx, group, "POST", f"{BASE}/bring-categories/{category_id}/pledges", body=body
        )
        return done(category=named_category(category), created=created)

    @server.tool(annotations=WRITE)
    async def update_bring_pledge(
        ctx: Context,
        category_id: CategoryIdArg,
        pledge_id: PledgeIdArg,
        data: BringPledgePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a pledge: who brings it, sort, quantity, hint or "unsicher" (needs
        organisation.helfer); only the fields sent change. A new name replaces the person of
        the card index, the pledge of a deleted person keeps no name until one is sent.
        category_id is the category the pledge is in."""
        category, pledge = await _pledge_after_require(ctx, group, category_id, pledge_id)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=HELPERS_RIGHT,
            load=loaded(pledge),
            name=lambda current: named_pledge(current, category),
            noun="pledge",
            path=f"{BASE}/bring-pledges/{pledge_id}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_bring_pledge(
        ctx: Context,
        category_id: CategoryIdArg,
        pledge_id: PledgeIdArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a pledge (needs organisation.helfer). category_id is the category the pledge
        is in. With dry_run=true (default) it only names the pledge."""
        category, pledge = await _pledge_after_require(ctx, group, category_id, pledge_id)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=HELPERS_RIGHT,
            load=loaded(pledge),
            name=lambda current: named_pledge(current, category),
            path=f"{BASE}/bring-pledges/{pledge_id}",
            dry_run=dry_run,
        )

    async def _pledge_after_require(
        ctx: Context, group: str | None, category_id: uuid.UUID, pledge_id: uuid.UUID
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Checks the right, then finds the pledge, so a member without it is refused first.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param category_id: Id of the category.
        :param pledge_id: Id of the pledge.
        :return: The category and the pledge.
        :raises ToolError: 403 without the right, 404 for an unknown pledge.
        """
        await require(ctx, group, HELPERS_RIGHT)
        return await pledge_of(ctx, group, category_id, pledge_id)

    # --- Slip templates --------------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_bring_slip_templates(ctx: Context, group: GroupArg = None) -> Any:
        """List the slip templates of the group by name: heading, text of the front with its
        placeholders ({vorname}, {fest}, {tag}, {ort}, {uhrzeit}, {verein}), the ingredients to
        tick on the back and whether a picture is set."""
        rows = await call(ctx, group, "GET", f"{BASE}/bring-slip-templates")
        return listed("templates", rows)

    @server.tool(annotations=READ)
    async def get_bring_slip_template(
        ctx: Context, template: SlipArg, group: GroupArg = None
    ) -> Any:
        """Get one slip template by id or name."""
        return await slip_of(ctx, group, template)

    @server.tool(annotations=WRITE)
    async def create_bring_slip_template(
        ctx: Context,
        data: SlipTemplateInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a slip template without a picture (needs organisation.vorlagen): name,
        heading, text of the front and the ingredients. 409 for a name the group has."""
        await require(ctx, group, TEMPLATES_RIGHT)
        body = dump(data)
        if dry_run:
            return planned(would_create=body)
        created = await call(ctx, group, "POST", f"{BASE}/bring-slip-templates", body=body)
        return done(template=created)

    @server.tool(annotations=WRITE)
    async def create_example_bring_slip_template(
        ctx: Context, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Create the example slip template "Kuchen" with texts, ingredients and the drawing of
        a cake (needs organisation.vorlagen); its name gets a number when "Kuchen" is taken. 409
        when the storage of the account is full."""
        await require(ctx, group, TEMPLATES_RIGHT)
        if dry_run:
            return planned(
                would_create={"name": "Kuchen"},
                hint="Mit Texten, Zutaten und der Zeichnung eines Kuchens; ist der Name vergeben, "
                "bekommt er eine Nummer.",
            )
        created = await call(ctx, group, "POST", f"{BASE}/bring-slip-templates/example")
        return done(template=created)

    @server.tool(annotations=WRITE)
    async def update_bring_slip_template(
        ctx: Context,
        template: SlipArg,
        data: SlipTemplatePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a slip template (needs organisation.vorlagen); only the fields sent change,
        ingredients replaces the whole list."""
        await require(ctx, group, TEMPLATES_RIGHT)
        chosen = await slip_of(ctx, group, template)
        return await patch_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=TEMPLATES_RIGHT,
            load=loaded(chosen),
            name=named_slip,
            noun="template",
            path=f"{BASE}/bring-slip-templates/{chosen['id']}",
            body=changed_body(data),
            dry_run=dry_run,
        )

    @server.tool(annotations=DELETE)
    async def delete_bring_slip_template(
        ctx: Context,
        template: SlipArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a slip template with its picture (needs organisation.vorlagen); categories
        that use it are left without one. With dry_run=true (default) it only names it."""
        await require(ctx, group, TEMPLATES_RIGHT)
        chosen = await slip_of(ctx, group, template)
        return await delete_entry(
            call,
            require,
            ctx,
            group,
            checked=True,
            right=TEMPLATES_RIGHT,
            load=loaded(chosen),
            name=named_slip,
            path=f"{BASE}/bring-slip-templates/{chosen['id']}",
            dry_run=dry_run,
            hint="Kategorien, die die Vorlage nutzen, bleiben ohne Vorlage.",
        )

    @server.tool(annotations=DELETE)
    async def remove_bring_slip_template_image(
        ctx: Context,
        template: SlipArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the picture of a slip template (needs organisation.vorlagen); the template
        stays. A picture is uploaded in the app, not here. With dry_run=true (default) it only
        names the template."""
        await require(ctx, group, TEMPLATES_RIGHT)
        chosen = await slip_of(ctx, group, template)
        if dry_run:
            return planned(
                would_remove_image=named_slip(chosen),
                hint=None if chosen["has_image"] else "Die Vorlage hat kein Bild.",
            )
        stored = await call(
            ctx, group, "DELETE", f"{BASE}/bring-slip-templates/{chosen['id']}/image"
        )
        return done(template=stored)


def _pledge_hint() -> Any:
    """Builds the hint of a category deletion: how many pledges and pieces go with it.

    :return: A function from the category to the German note.
    """

    async def hint(category: dict[str, Any]) -> str | None:
        pledges = category.get("pledges") or []
        if not pledges:
            return None
        pieces = sum(entry["quantity"] for entry in pledges)
        return f"Mit der Kategorie gehen {len(pledges)} Zusagen ({pieces} Stück) verloren."

    return hint
