# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared parts of the tools of the MCP server for the member records (#1092).

The tools name a person by what an assistant knows: the UUID, the member number or the name.
``find_person_id`` turns that into the id for the tools that need nothing else of the person,
``find_person_row`` reads the person as well.
"""

import uuid
from typing import Any

from mcp.server.mcpserver import Context

from tutti.mcp_server.inventory_common import is_uuid, not_found, refuse
from tutti.mcp_server.organisation_tools import CallApi
from tutti.mcp_server.people import fold

PEOPLE = "/register/people"


async def _named_person(
    call: CallApi, ctx: Context, group: str | None, wanted: str
) -> dict[str, Any]:
    """Finds a person by member number or name through the people list.

    :param call: Sends one request to the API of a group as the member of the tool call.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param wanted: Exact member number or exact name.
    :return: The row of the list.
    :raises ToolError: 404 for nobody, 409 for several.
    """
    text = wanted.strip()
    page = await call(ctx, group, "GET", PEOPLE, {"q": text, "per_page": 10})
    found = [
        row
        for row in page["items"]
        if row["member_number"].casefold() == text.casefold() or fold(row["name"]) == fold(text)
    ]
    if not found:
        raise not_found(f"Die Person „{wanted}“")
    if len(found) > 1:
        raise refuse(409, f"„{wanted}“ passt auf mehrere Personen, gib die UUID an.")
    return found[0]


async def find_person_id(call: CallApi, ctx: Context, group: str | None, wanted: str) -> str:
    """Finds the id of a person; a UUID is taken as it is, the tool that uses it answers 404.

    :param call: Sends one request to the API of a group as the member of the tool call.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param wanted: UUID, exact member number or exact name.
    :return: The id of the person.
    :raises ToolError: 404 for nobody, 409 for several.
    """
    text = wanted.strip()
    if is_uuid(text):
        return str(uuid.UUID(text))
    return (await _named_person(call, ctx, group, wanted))["id"]


async def find_person_row(
    call: CallApi, ctx: Context, group: str | None, wanted: str
) -> dict[str, Any]:
    """Finds a person with their data, for the tools that show whom a change is about.

    :param call: Sends one request to the API of a group as the member of the tool call.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param wanted: UUID, exact member number or exact name.
    :return: The person.
    :raises ToolError: 404 for nobody, 409 for several.
    """
    text = wanted.strip()
    if is_uuid(text):
        return await call(ctx, group, "GET", f"{PEOPLE}/{uuid.UUID(text)}")
    return await _named_person(call, ctx, group, wanted)
