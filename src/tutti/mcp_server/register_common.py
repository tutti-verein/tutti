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
# The search for one person reads whole pages of the list, up to a number no club reaches
PER_PAGE = 200
MAX_PAGES = 50
# People a message names at most
MAX_NAMES = 10


def _names(rows: list[dict[str, Any]]) -> str:
    """Names the people a search has found, for a message.

    :param rows: Rows of the people list.
    :return: Member number and name of the first ones.
    """
    return "; ".join(f"{row['member_number']} {row['name']}" for row in rows[:MAX_NAMES])


async def _named_person(
    call: CallApi, ctx: Context, group: str | None, wanted: str
) -> dict[str, Any]:
    """Finds a person by member number or name through the people list, former members too.

    A member number belongs to one person of the club, so it goes before a name.

    :param call: Sends one request to the API of a group as the member of the tool call.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param wanted: Exact member number or exact name.
    :return: The row of the list.
    :raises ToolError: 404 for nobody, 409 for several.
    """
    text = wanted.strip()
    # With those who left or died (#1403): "does not exist" would invite to enter them again
    query = {"q": text, "former": True, "per_page": PER_PAGE}
    rows: list[dict[str, Any]] = []
    # A short number is part of many others and of phone numbers, so its row may be on a later page
    for number in range(1, MAX_PAGES + 1):
        page = await call(ctx, group, "GET", PEOPLE, {**query, "page": number})
        rows += page["items"]
        numbered = [row for row in rows if row["member_number"].casefold() == text.casefold()]
        if numbered:
            return numbered[0]
        if number * PER_PAGE >= page["total"]:
            break
    found = [row for row in rows if fold(row["name"]) == fold(text)]
    if not found:
        if rows:
            raise refuse(
                404,
                f"Keine Person mit genau dieser Mitgliedsnummer oder diesem Namen „{wanted}“. "
                f"Ähnliche Treffer: {_names(rows)}. Gib UUID, Nummer oder vollen Namen an.",
            )
        raise not_found(f"Die Person „{wanted}“")
    if len(found) > 1:
        raise refuse(
            409, f"„{wanted}“ passt auf mehrere Personen ({_names(found)}), gib die UUID an."
        )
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
