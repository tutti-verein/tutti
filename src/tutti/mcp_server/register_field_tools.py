# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the custom fields and the photo of the member records (#716).

Custom fields: list, create, change, delete and order the fields of the club (``mitglieder.
einrichten``) and set the values of one person (``mitglieder.bearbeiten``). A field is named by its
UUID or its name. Photos: removing the photo of a person and the own photo; showing and uploading a
picture is binary and has no tool (``EXCEPTIONS`` of ``tests/test_mcp_api_coverage.py``).
Every tool goes through the API of the group (``call`` of ``tools.py``), so the rights of the member
apply: a restricted field does not exist for a reader (404), and every writing tool answers a plan
unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.mcp_server.register_tools import me_path
from tutti.modules.mitglieder.fields_api import FieldIn, FieldPatch

BASE = "/register"
FIELDS = f"{BASE}/fields"
PEOPLE = f"{BASE}/people"
ME = f"{BASE}/me"
FieldArg = Annotated[
    str, Field(description="UUID of the field, or its name as list_register_fields shows it")
]


def resolve(rows: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """Picks a field from the list by UUID or by name (ignoring case and accents).

    :param rows: The ``FieldOut`` rows the caller may see.
    :param wanted: UUID or name from the assistant.
    :return: The row.
    :raises ToolError: 404 when nothing matches.
    """
    text = wanted.strip()
    if is_uuid(text):
        found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
    else:
        found = [r for r in rows if fold(r["name"]) == fold(text)]
    if not found:
        raise not_found(f"Das Feld „{wanted}“")
    return found[0]


def register_register_field_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the custom fields and photos on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def fields_of(ctx: Context, group: str | None) -> list[dict[str, Any]]:
        """Reads the fields the member may see.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :return: The ``FieldOut`` rows of the API.
        """
        return await call(ctx, group, "GET", FIELDS)

    async def person_id(ctx: Context, group: str | None, wanted: str) -> str:
        """Finds a person by UUID, member number or name through the people list.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID, exact member number or exact name.
        :return: The id of the person.
        :raises ToolError: 404 for nobody, 409 for several.
        """
        text = wanted.strip()
        if is_uuid(text):
            return str(uuid.UUID(text))
        page = await call(ctx, group, "GET", PEOPLE, {"q": text, "per_page": 10})
        found = [
            r
            for r in page["people"]
            if r["member_number"].casefold() == text.casefold() or fold(r["name"]) == fold(text)
        ]
        if not found:
            raise not_found(f"Die Person „{wanted}“")
        if len(found) > 1:
            raise refuse(409, f"„{wanted}“ passt auf mehrere Personen, gib die UUID an.")
        return found[0]["id"]

    @server.tool(annotations=READ)
    async def list_register_fields(ctx: Context, group: GroupArg = None) -> Any:
        """List the custom fields of the member records (needs mitglieder.lesen): name, kind
        (text, number, date, bool, choice), the options of a choice field, visibility and
        how many people have a value. Fields with the visibility "bearbeiten" are only listed for
        holders of mitglieder.bearbeiten or mitglieder.einrichten. The fields belong to the
        club."""
        rows = await fields_of(ctx, group)
        return {"count": len(rows), "fields": rows}

    @server.tool(annotations=WRITE)
    async def create_register_field(
        ctx: Context, data: FieldIn, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Add a custom field at the end of the list (needs mitglieder.einrichten). kind is text,
        number, date, bool or choice (choices are then required); visibility "lesen" shows the
        values to everybody who reads the card index, "bearbeiten" only to who edits members. The
        kind cannot be changed later. 409 for a name that exists. With dry_run=true (default) it
        only shows what would be created."""
        body = data.model_dump(mode="json")
        if dry_run:
            same = [
                f["name"] for f in await fields_of(ctx, group) if fold(f["name"]) == fold(data.name)
            ]
            return plan(would_create=body, same_name_exists=same)
        return done(field=await call(ctx, group, "POST", FIELDS, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_field(
        ctx: Context,
        field: FieldArg,
        data: FieldPatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Rename a custom field, change its options or its visibility (needs
        mitglieder.einrichten). Fields left out stay. The kind cannot change (422); an option
        that values still use cannot be removed (409). With dry_run=true (default) it only names
        the field and the change."""
        found = resolve(await fields_of(ctx, group), field)
        body = data.model_dump(mode="json", exclude_unset=True)
        if dry_run:
            return plan(field={k: found[k] for k in ("id", "name", "kind")}, would_change=body)
        return done(field=await call(ctx, group, "PATCH", f"{FIELDS}/{found['id']}", body=body))

    @server.tool(annotations=DELETE)
    async def delete_register_field(
        ctx: Context, field: FieldArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a custom field with all its values for good (needs mitglieder.einrichten). With
        dry_run=true (default) it only names the field and how many values would go; call again
        with dry_run=false to delete."""
        found = resolve(await fields_of(ctx, group), field)
        shown = {k: found[k] for k in ("id", "name", "kind", "usage")}
        if dry_run:
            return plan(would_delete=shown)
        await call(ctx, group, "DELETE", f"{FIELDS}/{found['id']}")
        return done(deleted=shown)

    @server.tool(annotations=WRITE)
    async def reorder_register_fields(
        ctx: Context,
        fields: Annotated[
            list[str],
            Field(
                max_length=100,
                description="Fields (UUID or name) in the new order; fields not named follow in "
                "their old order",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the order of the custom fields (needs mitglieder.einrichten). With dry_run=true
        (default) it only shows the new order."""
        rows = await fields_of(ctx, group)
        ids = [resolve(rows, wanted)["id"] for wanted in fields]
        if dry_run:
            named = set(ids)
            return plan(would_order=ids + [r["id"] for r in rows if r["id"] not in named])
        ordered = await call(ctx, group, "PUT", f"{FIELDS}/order", body={"ids": ids})
        return done(fields=ordered)

    @server.tool(annotations=WRITE)
    async def set_register_field_values(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        values: Annotated[
            dict[str, str | int | float | bool | None],
            Field(
                max_length=50,
                description="New value by field (UUID or name). Text as is, a number as number or "
                "text, a date as YYYY-MM-DD, a yes/no field as true/false, a choice by its name; "
                "null or empty text removes the value; fields left out stay",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the values of custom fields of a person (needs mitglieder.bearbeiten). All values
        are checked before one is written (422 for a value that does not fit its field). With
        dry_run=true (default) it only shows what would be set."""
        rows = await fields_of(ctx, group)
        body = {resolve(rows, wanted)["id"]: value for wanted, value in values.items()}
        pid = await person_id(ctx, group, person)
        if dry_run:
            names = {r["id"]: r["name"] for r in rows}
            return plan(
                person_id=pid,
                would_set={names[field_id]: value for field_id, value in body.items()},
            )
        result = await call(ctx, group, "PUT", f"{PEOPLE}/{pid}/fields", body={"values": body})
        return done(fields=result)

    @server.tool(annotations=DELETE)
    async def delete_register_person_photo(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove the photo of a person of the member records (needs mitglieder.bearbeiten); the
        profile picture of the linked login stays. 404 when the person has no photo of its own.
        Showing and uploading a photo are not possible through the assistant (binary). With
        dry_run=true (default) it only names the person."""
        pid = await person_id(ctx, group, person)
        if dry_run:
            return plan(would_delete_photo_of=pid)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/photo")
        return done(deleted_photo_of=pid)

    @server.tool(annotations=DELETE)
    async def delete_my_register_photo(
        ctx: Context,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
        person: Annotated[
            str | None,
            Field(description="UUID of a minor child you maintain (list_my_register_people)"),
        ] = None,
    ) -> dict[str, Any]:
        """Remove your own photo of the member records (needs mitglieder.selbst), or with person
        the photo of a minor child you maintain as guardian; your profile picture stays. The keeper
        sees a notice that the photo changed. Uploading a photo is not possible through the
        assistant (binary). With dry_run=true (default) it only says what would happen."""
        if dry_run:
            return plan(would_delete="your photo of the member records")
        await call(ctx, group, "DELETE", f"{me_path(person)}/photo")
        return done(deleted="your photo of the member records")
