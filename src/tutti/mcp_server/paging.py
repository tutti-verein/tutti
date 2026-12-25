# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads lists of the API that come in pages (#1111), for tools that look something up in them."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from tutti.api.paging import MAX_PER_PAGE


async def read_all(
    read: Callable[[dict[str, Any]], Awaitable[Any]], params: Mapping[str, Any] | None = None
) -> list[Any]:
    """Reads a list that comes in pages to its end.

    :param read: Sends the request with the given query parameters.
    :param params: Filters of the list.
    :return: The items of all pages in their order.
    :raises ToolError: As ``read``.
    """
    items: list[Any] = []
    page = 1
    while True:
        answer = await read({**(params or {}), "page": page, "per_page": MAX_PER_PAGE})
        items.extend(answer["items"])
        if page * MAX_PER_PAGE >= answer["total"]:
            return items
        page += 1
