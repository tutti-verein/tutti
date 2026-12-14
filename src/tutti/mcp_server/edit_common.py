# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared parts of the change and delete tools of the organisation module (#863).

Every tool that changes or deletes one entry (a helper, a shift, a category of the list to bring,
a slip template) works the same way: check the right, read the entry, and then either answer a
dry run that names it, or send the request. ``patch_entry`` and ``delete_entry`` do that, so the
tool modules only say how the entry is found and how it is named.

The rights are those of the API. The right is checked up front only so a dry run is refused like
the writing it previews (``require`` of ``tools.py``); the API checks it again on the real run.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from tutti.mcp_server.inventory_common import done, dump, plan
from tutti.mcp_server.organisation_tools import CallApi

DRY_RUN_NOTE = "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false aufrufen."

# Reads the entry to change: () -> the entry as the API shows it
Load = Callable[[], Awaitable[dict[str, Any]]]
# Names an entry for the answer
Name = Callable[[dict[str, Any]], dict[str, Any]]
# Refuses a call when the member lacks a permission, see ``tools.py``
Require = Callable[..., Awaitable[None]]


def planned(**fields: Any) -> dict[str, Any]:
    """Builds the answer of a dry run with the usual note that nothing was written.

    :param fields: What would be written, with the object it concerns.
    :return: The answer of ``plan`` with ``note``.
    """
    return plan(note=DRY_RUN_NOTE, **fields)


def loaded(value: dict[str, Any]) -> Load:
    """Wraps an entry that is already read as the loader ``patch_entry`` and ``delete_entry`` take.

    :param value: The entry.
    :return: A function that answers the entry.
    """

    async def load() -> dict[str, Any]:
        return value

    return load


def changed_body(data: Any) -> dict[str, Any]:
    """Turns the patch model of a tool into the body, leaving out what was not sent.

    :param data: Patch model of the API.
    :return: The body.
    :raises ToolError: When no field was sent.
    """
    body = dump(data, only_set=True)
    if not body:
        raise ToolError("Keine Änderung angegeben.")
    return body


async def patch_entry(
    call: CallApi,
    require: Require,
    ctx: Context,
    group: str | None,
    *,
    right: str,
    load: Load,
    name: Name,
    noun: str,
    path: str,
    body: dict[str, Any],
    dry_run: bool,
    hint: str | None = None,
    checked: bool = False,
    result_noun: str | None = None,
) -> dict[str, Any]:
    """Changes one entry, or names the change in a dry run.

    :param call: Sends one request to the API of a group.
    :param require: Refuses the call when the member lacks ``right``.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None`` for the only group.
    :param right: Permission the API needs, e.g. ``organisation.helfer``.
    :param load: Reads the entry before the change.
    :param name: Names the entry for the answer.
    :param noun: Key of the entry in the answer, e.g. ``helper``.
    :param path: Path of the entry below the group.
    :param body: Fields to change (only those sent).
    :param dry_run: Only name what would change.
    :param hint: Professional note for the dry run, if the change has a side effect.
    :param checked: The caller already required ``right``, so it is not checked again.
    :param result_noun: Key of the stored entry in the answer when it is not ``noun``, e.g. the
        API answers the whole shift for a place.
    :return: The plan with the current values of the fields, or the entry as stored.
    :raises ToolError: 403 without the right, 404 for an unknown entry.
    """
    if not checked:
        await require(ctx, group, right)
    current = await load()
    if dry_run:
        extra = {"hint": hint} if hint else {}
        return planned(
            **{noun: name(current)},
            would_change=body,
            current={key: current[key] for key in body if key in current},
            **extra,
        )
    stored = await call(ctx, group, "PATCH", path, body=body)
    return done(**{result_noun or noun: stored})


async def delete_entry(
    call: CallApi,
    require: Require,
    ctx: Context,
    group: str | None,
    *,
    right: str,
    load: Load,
    name: Name,
    path: str,
    dry_run: bool,
    hint: str | Callable[[dict[str, Any]], Awaitable[str | None]] | None = None,
    checked: bool = False,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deletes one entry, or names it in a dry run.

    :param call: Sends one request to the API of a group.
    :param require: Refuses the call when the member lacks ``right``.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None`` for the only group.
    :param right: Permission the API needs.
    :param load: Reads the entry before it goes.
    :param name: Names the entry for the answer.
    :param path: Path of the entry below the group.
    :param dry_run: Only name what would be deleted.
    :param hint: Note on what goes with the entry, or a function that reads it from the entry.
    :param checked: The caller already required ``right``, so it is not checked again.
    :param params: Query parameters of the request, e.g. ``version``; ``None`` values go away.
    :return: The plan, or the named entry under ``deleted``.
    :raises ToolError: 403 without the right, 404 for an unknown entry.
    """
    if not checked:
        await require(ctx, group, right)
    current = await load()
    named = name(current)
    if dry_run:
        text = await hint(current) if callable(hint) else hint
        extra = {"hint": text} if text else {}
        return planned(would_delete=named, **extra)
    await call(ctx, group, "DELETE", path, params)
    return done(deleted=named)
