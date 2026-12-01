# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server (#378): reading and writing in Tutti as the client of a token.

Every tool goes through ``ApiGateway``, so it answers exactly what ``/api/v1`` answers for the
rights of the client: a group it may not reach is unknown, a missing permission is refused by the
route. Bodies of writing tools are the input models of the API, so their schema is the API's.
``describe_api`` and ``call_api`` reach every other route below a group with JSON in and out;
files are not transferred.

Answers are the JSON of the API. Errors come back as ``ToolError`` with status and message of the
API, which the assistant reads and can correct.

The docstring of each tool is its description for the assistant, so it speaks to the model and
has no ``:param`` lines; the parameters are described where the model reads them, in the
``Field`` of each argument, and the result is the JSON of the route the tool calls.
"""

import json
import uuid
from collections.abc import Callable
from http import HTTPStatus
from typing import Annotated, Any, Literal

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.api.schema import build_schema
from tutti.loans.api import ExtendInput, LoanInput, ReturnInput
from tutti.mcp_server.clients import McpClient
from tutti.mcp_server.gateway import API_PREFIX, ApiAnswer, ApiGateway, GatewayError
from tutti.models import AccountState, Group
from tutti.modules.inventar.maintenance_api import MaintenanceInput, MaintenancePatch
from tutti.modules.noten.api import ScoreSetInput

# Key in the ASGI scope state where the auth middleware leaves the client of the request
CLIENT_STATE_KEY = "mcp_client"
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
ANY_CALL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

GroupArg = Annotated[
    str | None,
    Field(
        description="Slug of the group (see list_groups); may be left out when the client "
        "reaches only one group"
    ),
]
# A UUID, never free text: it goes into the path of the request
IdArg = Annotated[uuid.UUID, Field(description="UUID of the object")]
OptionalText = Annotated[str | None, Field(description="Empty text clears the field")]
# Fields of ScoreSetInput that sit on the piece in the answer of GET /scores/{id}
PIECE_FIELDS = (
    "title",
    "composer",
    "arranger",
    "publisher",
    "genre",
    "gema_work_number",
    "duration_seconds",
    "difficulty",
    "tags",
    "tempo_bpm",
    "time_signature",
    "musical_key",
)


def client_of(ctx: Context) -> McpClient:
    """Reads the client of the current tool call, set by the auth middleware.

    :param ctx: Context of the tool call.
    :return: The client of the Bearer token.
    :raises ToolError: When the call came without an authenticated client (never through HTTP).
    """
    request = ctx.request_context.request
    client = getattr(getattr(request, "state", None), CLIENT_STATE_KEY, None)
    if not isinstance(client, McpClient):
        raise ToolError("Nicht angemeldet.")
    return client


def unpack(answer: ApiAnswer) -> Any:
    """Turns an answer of the API into the result of a tool.

    :param answer: Answer of the API.
    :return: The JSON body; for an empty body the status, for a file only its type and size.
    :raises ToolError: For an error status, with the message of the API.
    """
    if not answer.ok:
        detail = answer.data.get("detail") if isinstance(answer.data, dict) else None
        message = (
            json.dumps(detail, ensure_ascii=False)
            if detail is not None
            else HTTPStatus(answer.status).phrase
        )
        raise ToolError(f"Tutti antwortet {answer.status}: {message}")
    if answer.data is not None:
        return answer.data
    if answer.size == 0:
        return {"ok": True, "status": answer.status}
    return {
        "status": answer.status,
        "content_type": answer.content_type,
        "size": answer.size,
        "note": "Dateien werden über MCP nicht übertragen; in der App herunterladen.",
    }


def merged_score_set(current: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Builds the body of ``PUT /scores/{id}`` from the stored score set and the changed fields.

    The purchase data stay out, the API then keeps the stored ones; the status goes back as it
    is (with a lineup the API calculates it anyway).

    :param current: Answer of ``GET /scores/{id}``.
    :param changes: Fields to change, by the names of ``ScoreSetInput``.
    :return: JSON body with every field of ``ScoreSetInput`` except ``piece_id`` and ``purchase``.
    :raises ToolError: When the result does not fit ``ScoreSetInput`` (e.g. a negative duration);
        an empty title passes here and the API refuses it with 422.
    """
    piece = current["piece"]
    data = {field: piece[field] for field in PIECE_FIELDS}
    data["archive_number"] = current["archive_number"]
    data["storage_location"] = current["storage_location"]
    data["status"] = current["status"]
    data.update(changes)
    try:
        checked = ScoreSetInput.model_validate(data)
    except ValidationError as error:
        raise ToolError(f"Ungültige Angaben: {error}") from error
    return checked.model_dump(mode="json", exclude={"piece_id", "purchase"})


def reachable_groups(db: Session, client: McpClient) -> list[Group]:
    """Loads the groups a client may work in, by name.

    :param db: Database session.
    :param client: The client.
    :return: Its groups that exist and whose account is not marked for deletion.
    """
    query = select(Group).order_by(Group.name)
    if client.groups is not None:
        query = query.where(Group.slug.in_(client.groups))
    return [group for group in db.scalars(query) if group.account.state != AccountState.DELETION]


def compact_schema(schema: dict[str, Any], text: str) -> dict[str, Any]:
    """Shortens the OpenAPI schema to the routes below a group that match a text.

    :param schema: Full schema of the API.
    :param text: Part of a path, method or summary; empty for all routes below a group.
    :return: ``operations`` (method, path, summary, query parameters, body model) and the
        ``schemas`` of the bodies with the models they use.
    """
    components = schema.get("components", {}).get("schemas", {})
    needle = text.strip().lower()
    operations: list[dict[str, Any]] = []
    wanted: list[str] = []
    for path, item in schema.get("paths", {}).items():
        if not path.startswith("/api/v1/g/{slug}"):
            continue
        for method, operation in item.items():
            summary = (operation.get("summary") or "").strip()
            haystack = f"{method} {path} {summary}".lower()
            if needle and needle not in haystack:
                continue
            body = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
                .get("$ref", "")
            )
            body_name = body.rsplit("/", 1)[-1] or None
            if body_name:
                wanted.append(body_name)
            operations.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "summary": summary,
                    "query": [
                        {
                            "name": parameter["name"],
                            "required": parameter.get("required", False),
                            "schema": parameter.get("schema", {}),
                        }
                        for parameter in operation.get("parameters", [])
                        if parameter.get("in") == "query"
                    ],
                    "body": body_name,
                }
            )
    schemas: dict[str, Any] = {}
    while wanted:
        name = wanted.pop()
        if name in schemas or name not in components:
            continue
        schemas[name] = components[name]
        text_of = json.dumps(components[name])
        wanted.extend(
            ref.rsplit("/", 1)[-1]
            for ref in _refs(text_of)
            if ref.rsplit("/", 1)[-1] not in schemas
        )
    return {"operations": operations, "schemas": schemas}


def _refs(text: str) -> list[str]:
    """Finds the ``$ref`` targets in a serialised schema.

    :param text: JSON of a schema.
    :return: The referenced paths such as ``#/components/schemas/LoanKind``.
    """
    marker = '"$ref": "'
    found = []
    start = text.find(marker)
    while start != -1:
        end = text.find('"', start + len(marker))
        found.append(text[start + len(marker) : end])
        start = text.find(marker, end)
    return found


def register_tools(
    server: MCPServer, gateway: ApiGateway, session_factory: Callable[[], Session]
) -> None:
    """Registers every tool of Tutti on the MCP server.

    :param server: The MCP server.
    :param gateway: Gateway to the API inside the process.
    :param session_factory: Sessions for the few reads outside the API (the list of groups).
    """
    schema_cache: dict[str, Any] = {}

    async def resolve_group(client: McpClient, group: str | None) -> str:
        """Picks the group of a tool call.

        :param client: Client of the call.
        :param group: Slug given by the assistant, ``None`` for the only group of the client.
        :return: The slug.
        :raises ToolError: When the slug is left out and the client reaches no or several groups.
        """
        if group:
            return group

        def only_group() -> list[str]:
            """Loads the slugs the client reaches.

            :return: The slugs.
            """
            with session_factory() as db:
                return [found.slug for found in reachable_groups(db, client)]

        slugs = await anyio.to_thread.run_sync(only_group)
        if len(slugs) != 1:
            raise ToolError("Bitte eine Gruppe angeben (siehe list_groups).")
        return slugs[0]

    async def call(
        ctx: Context,
        group: str | None,
        method: str,
        tail: str,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        """Sends one request to the API of a group as the client of the call.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: HTTP method.
        :param tail: Path below the group, starting with ``/``.
        :param params: Query parameters.
        :param body: JSON body.
        :return: The result of the tool.
        :raises ToolError: For a refused path or an error of the API.
        """
        client = client_of(ctx)
        slug = await resolve_group(client, group)
        try:
            answer = await gateway.call(client, method, f"{API_PREFIX}{slug}{tail}", params, body)
        except GatewayError as error:
            raise ToolError(str(error)) from error
        return unpack(answer)

    @server.tool(annotations=READ)
    async def list_groups(ctx: Context) -> dict[str, Any]:
        """List the groups (clubs, bands) this client may work in, with their switched-on
        modules and the permissions the client holds there. Start here to learn the slugs."""
        client = client_of(ctx)

        def load() -> list[dict[str, Any]]:
            """Reads the groups of the client.

            :return: Slug, name, modules and read-only state of each group.
            """
            with session_factory() as db:
                return [
                    {
                        "slug": group.slug,
                        "name": group.name,
                        "modules": list(group.enabled_modules),
                        "read_only": group.account.state == AccountState.READ_ONLY,
                    }
                    for group in reachable_groups(db, client)
                ]

        groups = await anyio.to_thread.run_sync(load)
        return {"groups": groups, "permissions": sorted(client.permissions)}

    @server.tool(annotations=READ)
    async def search_score_sets(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str, Field(description="Words of title, composer or arranger")] = "",
        composer: Annotated[str, Field(description="Exact composer")] = "",
        genre: Annotated[str, Field(description="Exact genre")] = "",
        status: Annotated[
            Literal["complete", "incomplete", "missing"] | None,
            Field(description="Only score sets with this status"),
        ] = None,
        loan: Annotated[
            Literal["lent", "overdue"] | None, Field(description="Only lent or overdue sets")
        ] = None,
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> Any:
        """Search the score sets (sheet music) of a group, typos tolerated. Returns one page
        with the total number of matches."""
        params = {
            "q": query,
            "composer": composer,
            "genre": genre,
            "status": status,
            "loan": loan,
            "page": page,
        }
        return await call(ctx, group, "GET", "/scores", params)

    @server.tool(annotations=READ)
    async def get_score_set(ctx: Context, score_set_id: IdArg, group: GroupArg = None) -> Any:
        """Get one score set with its parts (which instruments and voices are there or
        missing), comments, lineup and loan."""
        return await call(ctx, group, "GET", f"/scores/{score_set_id}")

    @server.tool(annotations=WRITE)
    async def update_score_set(
        ctx: Context,
        score_set_id: IdArg,
        group: GroupArg = None,
        title: Annotated[str | None, Field(description="Title of the piece")] = None,
        composer: OptionalText = None,
        arranger: OptionalText = None,
        publisher: Annotated[
            str | None, Field(description="Publisher of this edition; empty text clears it")
        ] = None,
        genre: Annotated[
            str | None, Field(description="Genre, e.g. Marsch, Polka, Konzertwerk")
        ] = None,
        gema_work_number: Annotated[
            str | None,
            Field(
                description="GEMA work number (Werknummer) exactly as in the GEMA repertoire "
                "search, e.g. 1234567-001; empty text clears it"
            ),
        ] = None,
        duration_seconds: Annotated[
            int | None,
            Field(
                ge=0,
                description="Playing time in seconds, e.g. 4:30 is 270; this tool cannot "
                "clear a stored duration",
            ),
        ] = None,
        difficulty: Annotated[
            str | None,
            Field(description="Grade as the publisher states it, e.g. 3 or Mittelstufe"),
        ] = None,
        tags: Annotated[
            list[str] | None,
            Field(description="Replaces all tags; an empty list removes them"),
        ] = None,
        tempo_bpm: Annotated[
            int | None,
            Field(
                ge=1,
                le=400,
                description="Tempo in beats per minute as printed on the score; this tool "
                "cannot clear a stored tempo",
            ),
        ] = None,
        time_signature: Annotated[
            str | None,
            Field(description='Time signature such as "2/4" or "6/8"; empty text clears it'),
        ] = None,
        musical_key: Annotated[
            str | None,
            Field(
                description='Sounding key of the piece as code: letter A-G, then "b" or "#", '
                'then "m" for minor, e.g. "Eb" (E flat major), "F#m" (F sharp minor), "Bb" '
                '(German B-Dur), "B" (German H-Dur); empty text clears it'
            ),
        ] = None,
        archive_number: OptionalText = None,
        storage_location: OptionalText = None,
    ) -> Any:
        """Fill in or correct the details of one score set: title, composer, arranger,
        publisher, genre, GEMA work number, duration, difficulty, tags, tempo, time signature,
        key, archive number and storage location. Only the fields you pass change; empty text
        clears a field. All fields except archive number and storage location belong to the
        piece and change for every score set of the same piece in the account.

        To research missing details, read the score set with get_score_set first and search the
        web with title, composer and arranger: the publisher's page of the edition (duration,
        grade, genre), the GEMA repertoire search for the work number (the arrangement can have
        its own number, take the one whose arranger matches), recordings only as a last hint for
        the duration. Do not guess: leave a field out when the sources disagree or do not match
        the edition. Show the user what you found with the sources before you write, unless the
        user asked you to write directly."""
        changes = {
            "title": title,
            "composer": composer,
            "arranger": arranger,
            "publisher": publisher,
            "genre": genre,
            "gema_work_number": gema_work_number,
            "duration_seconds": duration_seconds,
            "difficulty": difficulty,
            "tags": tags,
            "tempo_bpm": tempo_bpm,
            "time_signature": time_signature,
            "musical_key": musical_key,
            "archive_number": archive_number,
            "storage_location": storage_location,
        }
        changes = {key: value for key, value in changes.items() if value is not None}
        if not changes:
            raise ToolError("Keine Änderung angegeben.")
        # The API replaces every field with PUT, so the current values travel back unchanged.
        # Two writers at the same moment: the later one wins, as in the web form.
        current = await call(ctx, group, "GET", f"/scores/{score_set_id}")
        body = merged_score_set(current, changes)
        return await call(ctx, group, "PUT", f"/scores/{score_set_id}", body=body)

    @server.tool(annotations=READ)
    async def list_setlists(ctx: Context, group: GroupArg = None) -> Any:
        """List the setlists (programmes of concerts and rehearsals) of a group.

        Repertoire folders (the pieces a group plays all season, in categories) are listed too,
        with kind 'repertoire'.
        """
        return await call(ctx, group, "GET", "/setlists")

    @server.tool(annotations=READ)
    async def get_setlist(ctx: Context, setlist_id: IdArg, group: GroupArg = None) -> Any:
        """Get one setlist or repertoire folder with its pieces in order."""
        return await call(ctx, group, "GET", f"/setlists/{setlist_id}")

    @server.tool(annotations=READ)
    async def list_loans(
        ctx: Context,
        group: GroupArg = None,
        module: Annotated[
            Literal["noten", "inventar"] | None,
            Field(description="Only loans of score sets (noten) or inventory items (inventar)"),
        ] = None,
        overdue: Annotated[bool, Field(description="Only overdue loans")] = False,
        returned: Annotated[bool, Field(description="Returned loans instead of open")] = False,
        recipient: Annotated[str | None, Field(description="Part of the recipient name")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Any:
        """List open loans of a group (score sets lent, inventory items issued) with their due
        date, or returned ones. Each loan has an id for extend_loan and return_loan."""
        params = {
            "module": module,
            "overdue": overdue,
            "returned": returned,
            "recipient": recipient,
            "limit": limit,
            "offset": offset,
        }
        return await call(ctx, group, "GET", "/loans", params)

    @server.tool(annotations=WRITE)
    async def lend(ctx: Context, data: LoanInput, group: GroupArg = None) -> Any:
        """Lend a score set (kind noten.score_set) or issue an inventory item
        (kind inventar.item) to a member or a free-text recipient."""
        return await call(ctx, group, "POST", "/loans", body=data.model_dump(mode="json"))

    @server.tool(annotations=WRITE)
    async def extend_loan(
        ctx: Context, loan_id: IdArg, data: ExtendInput, group: GroupArg = None
    ) -> Any:
        """Set a new planned return date of an open loan (null for open-ended)."""
        body = data.model_dump(mode="json")
        return await call(ctx, group, "POST", f"/loans/{loan_id}/extend", body=body)

    @server.tool(annotations=WRITE)
    async def return_loan(
        ctx: Context, loan_id: IdArg, data: ReturnInput, group: GroupArg = None
    ) -> Any:
        """Take back a lent score set or an issued inventory item."""
        body = data.model_dump(mode="json")
        return await call(ctx, group, "POST", f"/loans/{loan_id}/return", body=body)

    @server.tool(annotations=READ)
    async def search_inventory(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str, Field(description="Words of name, number, maker, model")] = "",
        area: Annotated[
            Literal["instrument", "uniform", "sheet_music", "technology", "event", "other"] | None,
            Field(description="Only this area"),
        ] = None,
        status: Annotated[
            Literal["issued", "available", "repair", "retired", "all"] | None,
            Field(
                description="Left out: items in use; retired, all, or in use and issued, "
                "available or in repair"
            ),
        ] = None,
        location: Annotated[str | None, Field(description="Exact location")] = None,
        size: Annotated[str | None, Field(description="Exact size (uniforms)")] = None,
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> Any:
        """Search the inventory (instruments, uniforms, technology, ...) of a group, including
        items other groups share with it. Returns one page with the total."""
        params = {
            "q": query,
            "area": area,
            "status": status,
            "location": location,
            "size": size,
            "page": page,
        }
        return await call(ctx, group, "GET", "/inventory/items", params)

    @server.tool(annotations=READ)
    async def get_inventory_item(ctx: Context, item_id: IdArg, group: GroupArg = None) -> Any:
        """Get one inventory item with its state, loan, next inspection and parts of a set."""
        return await call(ctx, group, "GET", f"/inventory/items/{item_id}")

    @server.tool(annotations=READ)
    async def list_maintenance(ctx: Context, group: GroupArg = None) -> Any:
        """List maintenance of the inventory: inspections due or overdue, items in repair and
        the costs of the year."""
        return await call(ctx, group, "GET", "/inventory/maintenance")

    @server.tool(annotations=WRITE)
    async def record_maintenance(
        ctx: Context, item_id: IdArg, data: MaintenanceInput, group: GroupArg = None
    ) -> Any:
        """Record maintenance, a repair or an inspection of an inventory item, with cost."""
        body = data.model_dump(mode="json")
        return await call(ctx, group, "POST", f"/inventory/items/{item_id}/maintenance", body=body)

    @server.tool(annotations=WRITE)
    async def update_maintenance(
        ctx: Context, maintenance_id: IdArg, data: MaintenancePatch, group: GroupArg = None
    ) -> Any:
        """Change a maintenance record, e.g. mark a repair done with date and cost. Fields left
        out stay as they are."""
        body = data.model_dump(mode="json", exclude_unset=True)
        return await call(
            ctx, group, "PATCH", f"/inventory/maintenance/{maintenance_id}", body=body
        )

    @server.tool(annotations=READ)
    async def get_statistics(ctx: Context, group: GroupArg = None) -> Any:
        """Get the statistics of a group: stock, usage, downloads, imports and the figures of
        each module (needs the permission gruppe.verwalten)."""
        return await call(ctx, group, "GET", "/stats")

    @server.tool(annotations=READ)
    async def describe_api(
        ctx: Context,
        text: Annotated[
            str, Field(description="Part of a path or summary, e.g. 'setlists' or 'categories'")
        ] = "",
    ) -> dict[str, Any]:
        """Describe the routes of the Tutti API below a group that call_api can reach: method,
        path, query parameters and the JSON schema of the body."""
        client_of(ctx)
        if "schema" not in schema_cache:
            schema_cache["schema"] = await anyio.to_thread.run_sync(build_schema, gateway.app)
        return compact_schema(schema_cache["schema"], text)

    @server.tool(annotations=ANY_CALL)
    async def call_api(
        ctx: Context,
        method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"],
        path: Annotated[
            str,
            Field(
                description="Path below the group as in describe_api without the prefix, "
                "e.g. '/setlists' or '/inventory/items/<id>'"
            ),
        ],
        group: GroupArg = None,
        query: Annotated[dict[str, Any] | None, Field(description="Query parameters")] = None,
        body: Annotated[Any, Field(description="JSON body for POST, PUT and PATCH")] = None,
    ) -> Any:
        """Call any route of the Tutti API below a group with JSON (see describe_api), for
        what the other tools do not cover. Writes and deletes take effect at once. Files are
        neither uploaded nor downloaded."""
        tail = path if path.startswith("/") else f"/{path}"
        return await call(ctx, group, method, tail, query, body)
