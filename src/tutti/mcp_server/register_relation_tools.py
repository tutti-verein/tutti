# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the relations of the member records (#716).

List the relations of a person (every reader of the card index), add one to a person of the club
or to a new external person with the status "Extern", and remove one (``mitglieder.bearbeiten``).
The kinds are the value list ``relation`` (``list_register_values``); a kind is named by its name
as the sheet shows it. Every tool goes through the API of the group (``call`` of ``tools.py``), so
the rights of the member apply, and the writing tools answer a plan unless the assistant passes
``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.modules.mitglieder.relations_api import NewExternalPerson

BASE = "/register"
PEOPLE = f"{BASE}/people"
VALUES = f"{BASE}/values"


def register_register_relation_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the relations on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def person_id(ctx: Context, group: str | None, wanted: str) -> str:
        """Finds a person by UUID, exact member number or exact name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID, member number or full name.
        :return: The id of the person.
        :raises ToolError: 404 when nobody matches, 409 when several do.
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
    async def list_register_relations(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        group: GroupArg = None,
    ) -> Any:
        """List the relations of a person (needs mitglieder.lesen): per relation its id, what the
        other person is to this one (label, for example Elternteil or Kind), the other person
        (name, member number, whether external) and whether the other is guardian of this one."""
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/relations")
        return {"count": len(rows), "relations": rows}

    @server.tool(annotations=WRITE)
    async def add_register_relation(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        kind: Annotated[
            str, Field(description="Relation kind: its UUID or name (list_register_values)")
        ],
        other: Annotated[
            str | None,
            Field(description="The other person (UUID, member number or name); or leave out"),
        ] = None,
        new_person: Annotated[
            NewExternalPerson | None,
            Field(description='Instead of other: create a person with the status "Extern"'),
        ] = None,
        label: Annotated[
            Literal["name", "reverse"],
            Field(
                description="name: the other person is called by the name of the kind on this "
                "person's sheet (a mother entered on the child's sheet: Elternteil); reverse: by "
                "its reverse name (the child entered on the mother's sheet: Kind)"
            ),
        ] = "name",
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a relation between two people (needs mitglieder.bearbeiten), for example a parent
        or guardian of a child, or an account holder. A kind marked as guardian lets that person
        keep the data of a minor child in "Meine Daten". Give other (a person of the club) or
        new_person (created with the status Extern, no member). With dry_run=true (default) it
        only says what would be added."""
        if (other is None) == (new_person is None):
            raise refuse(422, "Gib entweder other oder new_person an.")
        pid = await person_id(ctx, group, person)
        kinds = await call(ctx, group, "GET", VALUES, {"kind": "relation"})
        wanted = kind.strip()
        found = [
            r
            for r in kinds
            if (r["id"] == wanted.lower() if is_uuid(wanted) else fold(r["name"]) == fold(wanted))
        ]
        if not found:
            raise not_found(f"Die Beziehungsart „{kind}“")
        body: dict[str, Any] = {"kind_id": found[0]["id"], "label": label}
        if other is not None:
            body["other_id"] = await person_id(ctx, group, other)
        else:
            assert new_person is not None
            body["new_person"] = new_person.model_dump(mode="json")
        if dry_run:
            return plan(person=pid, would_add=body)
        return done(relation=await call(ctx, group, "POST", f"{PEOPLE}/{pid}/relations", body=body))

    @server.tool(annotations=DELETE)
    async def remove_register_relation(
        ctx: Context,
        person: Annotated[str, Field(description="UUID, member number or name")],
        relation: Annotated[
            str, Field(description="UUID of the relation from list_register_relations")
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a relation of a person (needs mitglieder.bearbeiten). The other person stays in
        the card index. With dry_run=true (default) it only names the relation."""
        if not is_uuid(relation.strip()):
            raise refuse(422, "Gib die UUID der Beziehung an (list_register_relations).")
        pid = await person_id(ctx, group, person)
        rid = str(uuid.UUID(relation.strip()))
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/relations")
        found = [r for r in rows if r["id"] == rid]
        if not found:
            raise not_found("Die Beziehung")
        if dry_run:
            return plan(would_remove=found[0])
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/relations/{rid}")
        return done(removed=found[0])
