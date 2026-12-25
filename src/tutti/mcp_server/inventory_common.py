# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared parts of the inventory and loan tools of the MCP server (#862).

The tool modules ``inventory_tools.py``, ``inventory_loan_tools.py``, ``inventory_count_tools.py``
and ``inventory_admin_tools.py`` resolve items and answer dry runs the same way, so the helpers
live here: an item is named by its UUID or its inventory number, every writing tool answers a
plan unless the assistant passes ``dry_run=false``, and a tool that deletes says so in its
annotations.

The rights are those of the API (``call`` of ``tools.py``): a tool never checks them itself, a
missing right is the 403 of the route, a foreign or unknown object a 404.
"""

import re
import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from tutti.access import assistant_refusal
from tutti.mcp_server.organisation_tools import CallApi
from tutti.mcp_server.people import fold

# Tools that delete data; clients may ask the user before they run
DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

ItemArg = Annotated[
    str,
    Field(
        description="UUID of the item, or its inventory number as search_inventory shows it "
        "(e.g. BL-0012, ignoring case)"
    ),
]
# A number may be put into a path only with plain characters, the gateway refuses the rest
SAFE_NUMBER = re.compile(r"^[A-Za-z0-9_.~:-]+$")
DOT_SEGMENTS = frozenset({".", ".."})


def is_uuid(text: str) -> bool:
    """Tells whether a text is a UUID.

    :param text: Text from the assistant.
    :return: ``True`` for a UUID in any usual spelling.
    """
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True


def not_found(what: str) -> ToolError:
    """Builds the error for an object that does not exist, like the 404 of the API.

    :param what: What was asked for, e.g. ``Den Gegenstand „X“``.
    :return: The error to raise.
    """
    return ToolError(f"Tutti antwortet 404: {what} gibt es nicht.")


def compact_item(item: dict[str, Any]) -> dict[str, Any]:
    """Shortens an item of the API to what a plan needs to name it.

    :param item: An ``ItemOut``.
    :return: Id, number, name, area, category, location, state of use and quantity.
    """
    keys = (
        "id",
        "number",
        "name",
        "area",
        "category_name",
        "location",
        "quantity",
        "retired_on",
        "issued",
    )
    return {key: item.get(key) for key in keys}


async def find_item(call: CallApi, ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
    """Loads an item by UUID or inventory number.

    The number is tried through ``by-number`` first and, for one the path cannot carry (a
    space, a slash), through the search with an exact match on the number.

    :param call: Sends one request to the API of a group.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None`` for the only group.
    :param wanted: UUID or inventory number.
    :return: The item (``ItemOut``).
    :raises ToolError: 404 when the group sees no such item, 409 as the API answers for a
        number several groups share.
    """
    text = wanted.strip()
    if is_uuid(text):
        return await call(ctx, group, "GET", f"/inventory/items/{text}")
    if SAFE_NUMBER.match(text) and text not in DOT_SEGMENTS:
        try:
            return await call(ctx, group, "GET", f"/inventory/items/by-number/{text}")
        except ToolError as error:
            if "404" not in str(error):
                raise
    else:
        page = await call(
            ctx, group, "GET", "/inventory/items", {"q": text, "status": "all", "per_page": 100}
        )
        exact = [item for item in page["items"] if fold(item["number"]) == fold(text)]
        if len(exact) == 1:
            return exact[0]
    raise not_found(f"Den Gegenstand „{wanted}“")


def plan(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a dry run.

    :param fields: What would be written, with the object it concerns.
    :return: The answer: ``dry_run`` true, ``written`` false and the fields.
    """
    return {"dry_run": True, "written": False, **fields}


def done(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a real write.

    :param fields: What was written.
    :return: The answer: ``dry_run`` false, ``written`` true and the fields.
    """
    return {"dry_run": False, "written": True, **fields}


def refuse(status: int, message: str) -> ToolError:
    """Builds the error of a rule the dry run checks before the API would.

    :param status: HTTP status the API answers for the same case.
    :param message: German message, like the API's.
    :return: The error to raise, worded like the ones that come from the API.
    """
    return ToolError(f"Tutti antwortet {status}: {message}")


def refuse_for_assistant(action: str) -> ToolError:
    """Builds the 403 for what only a person does, when the dry run can tell already (#1124).

    :param action: What was asked, translated and worded like in the API.
    :return: The error to raise, with the message of the API.
    """
    return refuse(403, assistant_refusal(action))


def dump(data: Any, *, only_set: bool = False) -> dict[str, Any]:
    """Turns the input model of a tool into the JSON body of the request.

    :param data: Input model of the API.
    :param only_set: Leave out the fields the assistant did not send (for a patch, where a
        field left out stays and ``null`` clears it).
    :return: The body.
    """
    return data.model_dump(mode="json", by_alias=True, exclude_unset=only_set)


def listed(name: str, rows: list[Any]) -> dict[str, Any]:
    """Wraps a list of the API into an object, so an empty list is still an answer.

    :param name: Key of the rows, e.g. ``records``.
    :param rows: The rows.
    :return: ``count`` and the rows under ``name``.
    """
    return {"count": len(rows), name: rows}
