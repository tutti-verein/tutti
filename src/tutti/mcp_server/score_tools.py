# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for score sets beyond reading and editing the details (#861).

Create and delete a score set, comment on it, read and correct its history, change or delete a
part (file), set its lineup, delete its receipt, and the input help of the forms (piece titles,
values of a field) and the label formats. Everything goes through the API of the group (``call``
of ``tools.py``, ``call_user`` for the label formats), so the rights of the member apply: reading
and commenting are open to every member, the rest needs ``noten.schreiben`` (403 otherwise; a
comment may also be deleted by its author).

Tools that change data run as a dry run unless the assistant passes ``dry_run=false``: the dry
run loads the score set and names what would be written or deleted. Deleting is a tool here by
decision of 14.12.2026. Files are not transferred: uploading a part or a receipt and downloading
a part stay in the app, the tools change the data of the parts.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.api.models import Shown
from tutti.history.views import CorrectionInput
from tutti.mcp_server.inventory_common import DELETE, done, dump, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.modules.noten.api import (
    CommentInput,
    LineupLineInput,
    ScoreFilePatch,
    ScoreSetInput,
)
from tutti.modules.noten.scores.lineup import MAX_LINES

CallUser = Callable[..., Awaitable[Any]]

ScoreSetArg = Annotated[uuid.UUID, Field(description="UUID of the score set (search_score_sets)")]
FileArg = Annotated[
    uuid.UUID, Field(description="UUID of the part (file) as get_score_set lists it in files")
]
# Field keys come from the modules, e.g. noten.composer; plain characters only, they go in a path
FieldArg = Annotated[
    str,
    Field(
        pattern=r"^[a-z_]+\.[a-z_]+$",
        description="Key of the field as <module>.<field>, e.g. noten.composer, noten.arranger, "
        "noten.publisher, noten.genre, noten.storage_location, noten.loan_recipient, "
        "inventar.loan_recipient, organisation.location",
    ),
]


def compact_score_set(detail: dict[str, Any]) -> dict[str, Any]:
    """Shortens a score set of the API to what a plan needs to name it.

    :param detail: A ``ScoreSetDetail`` or ``ScoreSetSummary``.
    :return: Id, title, composer, archive number, status and the numbers of parts and comments.
    """
    piece = detail["piece"]
    return {
        "id": detail["id"],
        "title": piece["title"],
        "composer": piece["composer"],
        "archive_number": detail["archive_number"],
        "status": detail["status"],
        "files": len(detail.get("files", [])),
        "comments": len(detail.get("comments", [])),
    }


def register_score_tools(server: MCPServer, call: CallApi, call_user: CallUser) -> None:
    """Registers the score set tools of #861 on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    :param call_user: Sends one request to a route outside any group.
    """

    async def load(ctx: Context, group: str | None, score_set_id: uuid.UUID) -> dict[str, Any]:
        """Reads a score set with its parts, comments and lineup.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param score_set_id: UUID of the score set.
        :return: The score set (``ScoreSetDetail``).
        """
        return await call(ctx, group, "GET", f"/scores/{score_set_id}")

    @server.tool(annotations=READ)
    async def suggest_pieces(
        ctx: Context,
        title: Annotated[str, Field(max_length=200, description="Title typed so far")],
        group: GroupArg = None,
    ) -> Any:
        """Find the existing pieces of the catalog that match a title (needs noten.schreiben), to
        reuse one instead of creating a duplicate: pass its id as piece_id to create_score_set."""
        found = await call(ctx, group, "GET", "/pieces/suggest", {"title": title})
        return {"count": len(found), "pieces": found}

    @server.tool(annotations=READ)
    async def suggest_values(
        ctx: Context,
        field: FieldArg,
        group: GroupArg = None,
        text: Annotated[str, Field(max_length=200)] = "",
    ) -> Any:
        """List up to 10 existing values of a field (composers, genres, locations, recipients)
        for input help, best match first, each with the number of entries that use it. Use the
        spelling as stored. A field the member has no right for is refused with 403."""
        found = await call(ctx, group, "GET", f"/suggest/{field}", {"q": text})
        return {"count": len(found), "values": found}

    @server.tool(annotations=READ)
    async def get_music_overview(ctx: Context, group: GroupArg = None) -> Any:
        """Get the start page of the music module (Noten) as data: current figures (score sets by
        status, parts, setlists; loans and money only for those who may lend or write), charts
        as categories with series, and the blocks of what needs attention or is coming up (score
        sets with gaps, overdue loans with the recipient only for those who may lend, next
        setlists). Paths are pages of the group in the app."""
        return await call(ctx, group, "GET", "/music/overview")

    @server.tool(annotations=READ)
    async def list_label_layouts(ctx: Context) -> Any:
        """List the label formats (key, size, labels per page, sheet or printer) the label
        printing of score sets and inventory accepts as layout, with the default and the
        largest number of labels in one PDF. The PDF itself is made in the app."""
        return await call_user(ctx, "GET", "/labels/layouts")

    @server.tool(annotations=WRITE)
    async def create_score_set(
        ctx: Context, data: ScoreSetInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Create a score set (needs noten.schreiben) with a new piece (title required) or an
        existing one (piece_id from suggest_pieces; the piece fields are then ignored). Refused
        with 409 for an archive number the group has already. Parts are uploaded in the app. A
        dry run shows the body that would be sent."""
        body = dump(data)
        if dry_run:
            if data.piece_id is None and not data.title.strip():
                raise refuse(422, "Bitte einen Titel angeben.")
            # One read as the API would: an unknown group is 404, a member without
            # noten.schreiben 403 (the suggestion route needs the same right as creating)
            await call(ctx, group, "GET", "/pieces/suggest", {"title": ""})
            return plan(would_create=body)
        return done(score_set=await call(ctx, group, "POST", "/scores", body=body))

    @server.tool(annotations=DELETE)
    async def delete_score_set(
        ctx: Context, score_set_id: ScoreSetArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a score set for good with its parts and comments (needs noten.schreiben).
        Refused with 409 while a setlist contains it or it is lent. With dry_run=true (default)
        it only names the score set; call again with dry_run=false to delete."""
        current = await load(ctx, group, score_set_id)
        if dry_run:
            return plan(would_delete=compact_score_set(current))
        await call(ctx, group, "DELETE", f"/scores/{score_set_id}")
        return done(deleted=compact_score_set(current))

    @server.tool(annotations=WRITE)
    async def add_score_comment(
        ctx: Context,
        score_set_id: ScoreSetArg,
        data: CommentInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a comment to a score set; every member of the group may. Refused with 422 for a
        blank text."""
        current = await load(ctx, group, score_set_id)
        body = dump(data)
        if dry_run:
            return plan(score_set=compact_score_set(current), would_add=body)
        comment = await call(ctx, group, "POST", f"/scores/{score_set_id}/comments", body=body)
        return done(comment=comment)

    @server.tool(annotations=DELETE)
    async def delete_score_comment(
        ctx: Context,
        score_set_id: ScoreSetArg,
        comment_id: Annotated[uuid.UUID, Field(description="UUID from get_score_set comments")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a comment of a score set: its author may delete it, so may a member with
        noten.schreiben; others get 403. With dry_run=true (default) it only names the comment;
        call again with dry_run=false to delete."""
        current = await load(ctx, group, score_set_id)
        found = next((c for c in current["comments"] if c["id"] == str(comment_id)), None)
        if found is None:
            raise not_found("Den Kommentar")
        if dry_run:
            return plan(score_set=compact_score_set(current), would_delete=found)
        await call(ctx, group, "DELETE", f"/scores/{score_set_id}/comments/{comment_id}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def list_score_events(
        ctx: Context,
        score_set_id: ScoreSetArg,
        group: GroupArg = None,
        event: Annotated[str | None, Field(max_length=32, description="Only this event")] = None,
        page: Annotated[int, Field(ge=1, le=10000)] = 1,
    ) -> Any:
        """Read the history of a score set, newest first, 50 events per page (needs
        noten.schreiben)."""
        params = {"event": event, "page": page}
        return await call(ctx, group, "GET", f"/scores/{score_set_id}/events", params)

    @server.tool(annotations=WRITE)
    async def add_score_event(
        ctx: Context,
        score_set_id: ScoreSetArg,
        data: CorrectionInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Add a correction note to the history of a score set (needs noten.schreiben). Earlier
        events stay unchanged."""
        current = await load(ctx, group, score_set_id)
        body = dump(data)
        if dry_run:
            return plan(score_set=compact_score_set(current), would_add=body)
        event = await call(ctx, group, "POST", f"/scores/{score_set_id}/events", body=body)
        return done(event=event)

    @server.tool(annotations=WRITE)
    async def update_score_file(
        ctx: Context,
        score_set_id: ScoreSetArg,
        file_id: FileArg,
        data: ScoreFilePatch,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change what a stored part (file) of a score set contains: instrument, tuning and part
        designation (needs noten.schreiben). Fields left out stay, instrument_id null makes the
        file other material. The PDF itself is not touched."""
        current = await load(ctx, group, score_set_id)
        found = next((f for f in current["files"] if f["id"] == str(file_id)), None)
        if found is None:
            raise not_found("Die Datei")
        body = dump(data, only_set=True)
        if dry_run:
            return plan(score_set=compact_score_set(current), file=found, would_change=body)
        changed = await call(
            ctx, group, "PATCH", f"/scores/{score_set_id}/files/{file_id}", body=body
        )
        return done(file=changed)

    @server.tool(annotations=DELETE)
    async def delete_score_file(
        ctx: Context,
        score_set_id: ScoreSetArg,
        file_id: FileArg,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Delete a stored part (PDF) of a score set for good (needs noten.schreiben); the
        status of the score set is recalculated. With dry_run=true (default) it only names the
        file; call again with dry_run=false to delete."""
        current = await load(ctx, group, score_set_id)
        found = next((f for f in current["files"] if f["id"] == str(file_id)), None)
        if found is None:
            raise not_found("Die Datei")
        if dry_run:
            return plan(score_set=compact_score_set(current), would_delete=found)
        await call(ctx, group, "DELETE", f"/scores/{score_set_id}/files/{file_id}")
        return done(deleted=found)

    @server.tool(annotations=WRITE)
    async def set_score_lineup(
        ctx: Context,
        score_set_id: ScoreSetArg,
        lines: Annotated[
            Annotated[list[LineupLineInput], Shown(max_items=MAX_LINES)],
            Field(description="The complete lineup, an empty list removes it"),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Replace the lineup (the instruments and parts a score set should have) of a score set
        (needs noten.schreiben) and recalculate its status. The list is complete: lines left out
        are removed, an empty list removes the lineup. Refused with 422 for an unknown or
        repeated instrument."""
        current = await load(ctx, group, score_set_id)
        body = {"lines": [dump(line) for line in lines]}
        if dry_run:
            return plan(
                score_set=compact_score_set(current),
                current_lineup=current["lineup"],
                would_set=body,
            )
        # A save between reading and writing is refused with 409
        body |= {"version": current["version"]}
        changed = await call(ctx, group, "PUT", f"/scores/{score_set_id}/lineup", body=body)
        return done(score_set=changed)

    @server.tool(annotations=WRITE)
    async def create_lineup_from_files(
        ctx: Context, score_set_id: ScoreSetArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Make the parts a score set has now its lineup (needs noten.schreiben); the lineup it
        had is replaced."""
        current = await load(ctx, group, score_set_id)
        if dry_run:
            return plan(
                score_set=compact_score_set(current),
                current_lineup=current["lineup"],
                would_use_files=[f["label"] for f in current["files"] if f["instrument_id"]],
            )
        changed = await call(ctx, group, "POST", f"/scores/{score_set_id}/lineup/from-files")
        return done(score_set=changed)

    @server.tool(annotations=DELETE)
    async def delete_score_receipt(
        ctx: Context, score_set_id: ScoreSetArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete the receipt (invoice file) of a score set (needs noten.schreiben); the other
        purchase data stay. Refused with 404 without a receipt. With dry_run=true (default) it
        only names the receipt; call again with dry_run=false to delete."""
        current = await load(ctx, group, score_set_id)
        purchase = current.get("purchase")
        if purchase is None:
            raise refuse(403, "Dafür fehlt das Recht noten.schreiben.")
        if not purchase["receipt_filename"]:
            raise not_found("Der Beleg")
        receipt = {
            "filename": purchase["receipt_filename"],
            "size_bytes": purchase["receipt_size_bytes"],
        }
        if dry_run:
            return plan(score_set=compact_score_set(current), would_delete=receipt)
        await call(ctx, group, "DELETE", f"/scores/{score_set_id}/receipt")
        return done(deleted=receipt)
