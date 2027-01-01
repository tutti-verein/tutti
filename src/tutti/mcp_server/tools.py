# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server (#378, #457): reading and writing in Tutti as the signed-in member.

Every tool goes through ``ApiGateway``, so it answers exactly what ``/api/v1`` answers for the
member behind the access token: a group without membership is unknown, a missing permission is
refused by the route, and the history names the member. Bodies of writing tools are the input
models of the API, so their schema is the API's.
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
from http import HTTPStatus
from typing import Annotated, Any, Literal

import anyio
from fastapi import FastAPI
from mcp.server.context import ServerRequestContext
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError

from tutti.api.errors import code_of
from tutti.api.schema import build_schema
from tutti.input_limits import MAX_TOKEN_LENGTH
from tutti.loans.api import ExtendInput, LoanInput, ReturnInput
from tutti.mcp_server.accounting_audit_tools import register_accounting_audit_tools
from tutti.mcp_server.accounting_bank_tools import register_accounting_bank_tools
from tutti.mcp_server.accounting_budget_tools import register_accounting_budget_tools
from tutti.mcp_server.accounting_donation_tools import register_accounting_donation_tools
from tutti.mcp_server.accounting_entry_tools import register_accounting_entry_tools
from tutti.mcp_server.accounting_expense_tools import register_accounting_expense_tools
from tutti.mcp_server.accounting_lock_tools import register_accounting_lock_tools
from tutti.mcp_server.accounting_proposal_tools import register_accounting_proposal_tools
from tutti.mcp_server.accounting_recurring_tools import register_accounting_recurring_tools
from tutti.mcp_server.accounting_report_tools import register_accounting_report_tools
from tutti.mcp_server.accounting_setup_tools import register_accounting_setup_tools
from tutti.mcp_server.accounting_tools import register_accounting_tools
from tutti.mcp_server.address_tools import register_address_tools
from tutti.mcp_server.bring_tools import register_bring_tools
from tutti.mcp_server.bylaw_tools import register_bylaw_tools
from tutti.mcp_server.cash_tools import register_cash_tools
from tutti.mcp_server.committee_letter_tools import register_committee_letter_tools
from tutti.mcp_server.committee_meeting_tools import register_committee_meeting_tools
from tutti.mcp_server.committee_record_tools import register_committee_record_tools
from tutti.mcp_server.committee_setup_tools import register_committee_setup_tools
from tutti.mcp_server.committee_tools import register_committee_tools
from tutti.mcp_server.core_tools import register_core_tools
from tutti.mcp_server.drink_tools import register_drink_tools
from tutti.mcp_server.export_tools import register_export_tools
from tutti.mcp_server.feedback_tools import register_feedback_tools
from tutti.mcp_server.gateway import API_PREFIX, ApiAnswer, ApiGateway, GatewayError, McpUser
from tutti.mcp_server.helper_tools import register_helper_tools
from tutti.mcp_server.history_tools import register_history_tools
from tutti.mcp_server.import_tools import register_import_tools
from tutti.mcp_server.instrument_tools import register_instrument_tools
from tutti.mcp_server.inventory_admin_tools import register_inventory_admin_tools
from tutti.mcp_server.inventory_common import (
    compact_item,
    done,
    plan,
    refuse,
)
from tutti.mcp_server.inventory_count_tools import register_inventory_count_tools
from tutti.mcp_server.inventory_loan_tools import register_inventory_loan_tools
from tutti.mcp_server.inventory_tools import register_inventory_tools
from tutti.mcp_server.organisation_record_tools import register_organisation_record_tools
from tutti.mcp_server.organisation_tools import DryRunArg, register_organisation_tools
from tutti.mcp_server.organisation_work_tools import register_organisation_work_tools
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.part_request_tools import register_part_request_tools
from tutti.mcp_server.people import fold
from tutti.mcp_server.print_template_tools import register_print_template_tools
from tutti.mcp_server.profile_tools import register_profile_tools
from tutti.mcp_server.project_tools import register_project_tools
from tutti.mcp_server.register_fee_run_tools import register_register_fee_run_tools
from tutti.mcp_server.register_fee_tools import register_register_fee_tools
from tutti.mcp_server.register_field_tools import register_register_field_tools
from tutti.mcp_server.register_honour_tools import register_register_honour_tools
from tutti.mcp_server.register_overview_tools import register_register_overview_tools
from tutti.mcp_server.register_own_list_tools import register_register_own_list_tools
from tutti.mcp_server.register_qualification_tools import register_register_qualification_tools
from tutti.mcp_server.register_relation_tools import register_register_relation_tools
from tutti.mcp_server.register_tools import register_register_tools
from tutti.mcp_server.score_tools import register_score_tools
from tutti.mcp_server.setlist_template_tools import register_setlist_template_tools
from tutti.mcp_server.setlist_tools import register_setlist_tools
from tutti.mcp_server.setlist_type_tools import register_setlist_type_tools
from tutti.mcp_server.share_handover_tools import register_share_handover_tools
from tutti.mcp_server.shift_edit_tools import register_shift_edit_tools
from tutti.mcp_server.shift_tools import register_shift_tools
from tutti.mcp_server.visibility import SHARED_TOOLS, ModuleTools, tool_visibility
from tutti.models import SetlistKind
from tutti.modules import module_of
from tutti.modules.inventar.maintenance_api import MaintenanceInput, MaintenancePatch
from tutti.modules.noten.api import (
    Duration,
    KeyCode,
    PieceText,
    RecordingInput,
    ScoreSetUpdate,
    Tags,
    TimeSignature,
    WebAddress,
)
from tutti.modules.noten.catalog.saving import PIECE_FIELDS
from tutti.modules.noten.setlists.recordings import MAX_RECORDINGS, NOT_FOR_FOLDERS

# Key in the ASGI scope state where the auth middleware leaves the member of the request
USER_STATE_KEY = "mcp_user"
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
ANY_CALL = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

GroupArg = Annotated[
    str | None,
    Field(
        description="Slug of the group (see list_groups); may be left out when the member "
        "belongs to only one group"
    ),
]
# A UUID, never free text: it goes into the path of the request
IdArg = Annotated[uuid.UUID, Field(description="UUID of the object")]
OptionalText = Annotated[PieceText | None, Field(description="Empty text clears the field")]


def user_of(ctx: Context) -> McpUser:
    """Reads the member of the current tool call, set by the auth middleware.

    :param ctx: Context of the tool call.
    :return: The member behind the access token.
    :raises ToolError: When the call came without a checked token (never through HTTP).
    """
    return user_of_request(ctx.request_context)


def user_of_request(ctx: ServerRequestContext) -> McpUser:
    """Reads the member of a request to the MCP server, set by the auth middleware.

    :param ctx: Context of the request.
    :return: The member behind the access token.
    :raises ToolError: When the request came without a checked token (never through HTTP).
    """
    user = getattr(getattr(ctx.request, "state", None), USER_STATE_KEY, None)
    if not isinstance(user, McpUser):
        raise ToolError("Nicht angemeldet.")
    return user


def _reason(answer: ApiAnswer) -> str:
    """Says why the API refused a request, for the assistant.

    :param answer: Answer with an error status.
    :return: The message, then the refused fields and what else the refusal names (problems of
        single items, the current version, the limit of a counter) as JSON.
    """
    detail = answer.data.get("detail") if isinstance(answer.data, dict) else None
    if not isinstance(detail, dict):
        return HTTPStatus(answer.status).phrase
    more = {name: value for name, value in detail.items() if name != "message" and value}
    # The code of the status alone says nothing the number does not
    if more.get("code") == code_of(answer.status):
        del more["code"]
    if [entry["message"] for entry in more.get("errors", ())] == [detail["message"]]:
        more["errors"] = [entry["field"] for entry in more["errors"]]
    return " ".join(
        filter(None, (detail["message"], more and json.dumps(more, ensure_ascii=False)))
    )


def unpack(answer: ApiAnswer) -> Any:
    """Turns an answer of the API into the result of a tool.

    :param answer: Answer of the API.
    :return: The JSON body; for an empty body the status, for a file only its type and size.
    :raises ToolError: For an error status, with the message of the API, and for a redirect:
        the gateway follows none, the group has been renamed (#830).
    """
    if 300 <= answer.status < 400:
        target = answer.location or "dem neuen Kurznamen"
        raise ToolError(
            f"Die Gruppe wurde umbenannt (Weiterleitung nach {target}). "
            "Gruppenliste neu laden (list_groups) und den neuen Kurznamen verwenden."
        )
    if not answer.ok:
        raise ToolError(f"Tutti antwortet {answer.status}: {_reason(answer)}")
    if answer.data is not None:
        return answer.data
    if answer.content_type == "application/json" and answer.size:
        # The body is ``null``: there is nothing, e.g. no CSV columns for a money account
        return None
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
    :param changes: Fields to change, by the names of ``ScoreSetUpdate``.
    :return: JSON body with every field of ``ScoreSetUpdate`` except ``piece_id`` and ``purchase``.
    :raises ToolError: When the result does not fit ``ScoreSetUpdate`` (e.g. a negative duration);
        an empty title passes here and the API refuses it with 422.
    """
    piece = current["piece"]
    data = {field: piece[field] for field in PIECE_FIELDS}
    data["archive_number"] = current["archive_number"]
    data["storage_location"] = current["storage_location"]
    data["publisher_url"] = current.get("publisher_url")
    data["recording_url"] = current.get("recording_url")
    data["status"] = current["status"]
    data["version"] = current["version"]
    data.update(changes)
    try:
        checked = ScoreSetUpdate.model_validate(data)
    except ValidationError as error:
        raise ToolError(f"Ungültige Angaben: {error}") from error
    return checked.model_dump(mode="json", by_alias=True, exclude={"piece_id", "purchase"})


# Prefix of the routes ``call_api`` reaches
GROUP_PATH = "/api/v1/g/{slug}"
# Largest description with schemas in characters, about 15,000 tokens
MAX_DESCRIPTION = 60_000


def compact_schema(schema: dict[str, Any], text: str) -> dict[str, Any]:
    """Shortens the OpenAPI schema to the routes below a group that match a text.

    Without a text every route is one line, otherwise the answer would not fit into the context of
    an assistant (#1079). A text that matches too much gives the lines as well, with a hint, unless
    it is the whole path of a route, with or without its method: then only that route.

    :param schema: Full schema of the API.
    :param text: Part of a path, method or summary; empty for all routes below a group.
    :return: ``operations`` (method, path, summary, query parameters, body model) and the
        ``schemas`` of the bodies with the models they use; or ``routes`` (one line each) and
        ``hint``.
    """
    found = _described(schema, text)
    if text.strip():
        if len(json.dumps(found, ensure_ascii=False)) <= MAX_DESCRIPTION:
            return found
        # ``POST /setlists`` is the start of many paths, but names one route
        exact = _described(schema, text, exact=True)
        if exact["operations"]:
            return exact
    return {
        "hint": "Call describe_api with a part of a path (such as '/setlists/{setlist_id}') for "
        "the query parameters and the JSON schema of the body.",
        "routes": [
            f"{line['method']} {line['path'].removeprefix(GROUP_PATH)}: {line['summary']}"
            for line in found["operations"]
        ],
    }


def _described(schema: dict[str, Any], text: str, exact: bool = False) -> dict[str, Any]:
    """Describes the routes below a group that match a text, with the models of their bodies.

    :param schema: Full schema of the API.
    :param text: Part of a path, method or summary, also as in ``routes`` (``GET /setlists``);
        empty for all.
    :param exact: Take only routes whose whole path is the text, with or without the method.
    :return: ``operations`` and ``schemas``, see ``compact_schema``.
    """
    components = schema.get("components", {}).get("schemas", {})
    needle = text.strip().lower()
    operations: list[dict[str, Any]] = []
    wanted: list[str] = []
    for path, item in schema.get("paths", {}).items():
        if not path.startswith(GROUP_PATH):
            continue
        for method, operation in item.items():
            summary = (operation.get("summary") or "").strip()
            short = path.removeprefix(GROUP_PATH)
            names = [f"{method} {path}".lower(), f"{method} {short}".lower()]
            if exact:
                if needle not in (*names, path.lower(), short.lower()):
                    continue
            elif needle and not any(needle in f"{name} {summary.lower()}" for name in names):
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


class ApiSchema:
    """The schema of the API for ``describe_api``, built on first use and only once (#1380).

    Building takes seconds and some 60 MB. Calls at the same time wait for the first one; each
    building its own took the server over the memory limit of its container.

    :param app: App whose API is described.
    """

    def __init__(self, app: FastAPI) -> None:
        """Remembers the app, builds nothing yet.

        :param app: App whose API is described.
        """
        self._app = app
        self._lock = anyio.Lock()
        self._schema: dict[str, Any] | None = None

    async def get(self) -> dict[str, Any]:
        """Returns the schema, building it in a thread on the first call.

        :return: The OpenAPI schema of ``/api/v1``.
        """
        async with self._lock:
            if self._schema is None:
                self._schema = await anyio.to_thread.run_sync(build_schema, self._app)
            return self._schema


def register_tools(server: MCPServer, gateway: ApiGateway) -> None:
    """Registers every tool of Tutti on the MCP server.

    :param server: The MCP server.
    :param gateway: Gateway to the API inside the process.
    """
    api_schema = ApiSchema(gateway.app)
    # Tools registered through one of these are only offered to members who use the module (#1079)
    modules: dict[str, str] = {}
    noten, importer, inventar, organisation, ausschuss, mitglieder, buchhaltung = (
        ModuleTools(server, key, modules)
        for key in (
            "noten",
            "import",
            "inventar",
            "organisation",
            "ausschuss",
            "mitglieder",
            "buchhaltung",
        )
    )

    async def my_groups(user: McpUser) -> list[dict[str, Any]]:
        """Reads the groups of the member from ``/api/v1/me``.

        :param user: Member of the call.
        :return: The groups as the API describes them (slug, name, role, permissions, modules).
        :raises ToolError: When the API refuses or does not answer.
        """
        try:
            answer = await gateway.me(user)
        except GatewayError as error:
            raise ToolError(str(error)) from error
        return list(unpack(answer)["groups"])

    async def groups_of(ctx: ServerRequestContext) -> list[dict[str, Any]]:
        """Reads the groups of the member who asks for the tool list.

        :param ctx: Context of the request.
        :return: The groups, see ``my_groups``.
        :raises ToolError: As ``my_groups``.
        """
        return await my_groups(user_of_request(ctx))

    server.middleware.append(tool_visibility(modules, groups_of))

    async def resolve_group(user: McpUser, group: str | None) -> str:
        """Picks the group of a tool call.

        :param user: Member of the call.
        :param group: Slug given by the assistant, ``None`` for the only group of the member.
        :return: The slug.
        :raises ToolError: When the slug is left out and the member has no or several groups.
        """
        if group:
            return group
        slugs = [found["slug"] for found in await my_groups(user)]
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
        """Sends one request to the API of a group as the member of the call.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: HTTP method.
        :param tail: Path below the group, starting with ``/``.
        :param params: Query parameters.
        :param body: JSON body.
        :return: The result of the tool.
        :raises ToolError: For a refused path or an error of the API.
        """
        user = user_of(ctx)
        slug = await resolve_group(user, group)
        try:
            answer = await gateway.call(user, method, f"{API_PREFIX}{slug}{tail}", params, body)
        except GatewayError as error:
            raise ToolError(str(error)) from error
        return unpack(answer)

    async def call_user(
        ctx: Context, method: str, path: str, body: Any = None, params: Any = None
    ) -> Any:
        """Sends one request to a route of the member outside any group.

        :param ctx: Context of the tool call.
        :param method: HTTP method.
        :param path: Path below ``/api/v1``, starting with ``/`` (``/me/calendar``, ``/accounts``).
        :param body: JSON body.
        :param params: Query parameters, ``None`` values are left out.
        :return: The result of the tool.
        :raises ToolError: For a refused path or an error of the API.
        """
        try:
            answer = await gateway.call_user(user_of(ctx), method, f"/api/v1{path}", body, params)
        except GatewayError as error:
            raise ToolError(str(error)) from error
        return unpack(answer)

    @server.tool(annotations=READ)
    async def list_groups(ctx: Context) -> dict[str, Any]:
        """List the groups (clubs, bands) the signed-in member belongs to, with their roles
        (names in `role_names`, `role` is only the level member or editor), the permissions
        they hold in each group and the switched-on modules. Start here to learn the slugs and
        the group ids. `membership_id` is the member's own entry where other answers name
        people by it."""
        user = user_of(ctx)
        groups = [
            {
                "id": group["id"],
                "slug": group["slug"],
                "name": group["name"],
                "membership_id": group["membership_id"],
                "role": group["role"],
                "role_names": group.get("role_names", []),
                "modules": [module["key"] for module in group["modules"]],
                "read_only": group["read_only"],
                "permissions": group["permissions"],
            }
            for group in await my_groups(user)
        ]
        return {"member": user.display_name, "groups": groups}

    @noten.tool(annotations=READ)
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

    @noten.tool(annotations=READ)
    async def get_score_set(ctx: Context, score_set_id: IdArg, group: GroupArg = None) -> Any:
        """Get one score set with its parts (which instruments and voices are there or
        missing), comments, lineup, loan and the links to the publisher's page and a
        recording."""
        return await call(ctx, group, "GET", f"/scores/{score_set_id}")

    @noten.tool(annotations=WRITE)
    async def update_score_set(
        ctx: Context,
        score_set_id: IdArg,
        group: GroupArg = None,
        title: Annotated[PieceText | None, Field(description="Title of the piece")] = None,
        composer: OptionalText = None,
        arranger: OptionalText = None,
        publisher: Annotated[
            PieceText | None, Field(description="Publisher of this edition; empty text clears it")
        ] = None,
        genre: Annotated[
            PieceText | None, Field(description="Genre, e.g. Marsch, Polka, Konzertwerk")
        ] = None,
        gema_work_number: Annotated[
            PieceText | None,
            Field(
                description="GEMA work number (Werknummer) exactly as in the GEMA repertoire "
                "search, e.g. 1234567-001; empty text clears it"
            ),
        ] = None,
        duration_seconds: Annotated[
            Duration | None,
            Field(
                ge=0,
                description="Playing time in seconds, e.g. 4:30 is 270, at most 59999 (999:59 "
                "minutes); this tool cannot clear a stored duration",
            ),
        ] = None,
        difficulty: Annotated[
            PieceText | None,
            Field(description="Grade as the publisher states it, e.g. 3 or Mittelstufe"),
        ] = None,
        tags: Annotated[
            Tags | None,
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
            TimeSignature | None,
            Field(description='Time signature such as "2/4" or "6/8"; empty text clears it'),
        ] = None,
        musical_key: Annotated[
            KeyCode | None,
            Field(
                description='Sounding key of the piece as code: letter A-G, then "b" or "#", '
                'then "m" for minor, e.g. "Eb" (E flat major), "F#m" (F sharp minor), "Bb" '
                '(German B-Dur), "B" (German H-Dur); empty text clears it'
            ),
        ] = None,
        archive_number: OptionalText = None,
        storage_location: OptionalText = None,
        publisher_url: Annotated[
            WebAddress | None,
            Field(
                description="Web address (http or https) of the publisher's product page of this "
                "edition; empty text clears it"
            ),
        ] = None,
        recording_url: Annotated[
            WebAddress | None,
            Field(
                description="Web address (http or https) of one recording to listen to, e.g. on "
                "YouTube or Spotify; empty text clears it"
            ),
        ] = None,
    ) -> Any:
        """Fill in or correct the details of one score set: title, composer, arranger,
        publisher, genre, GEMA work number, duration, difficulty, tags, tempo, time signature,
        key, archive number, storage location, publisher page and recording. Only the fields you
        pass change; empty text clears a field. All fields except archive number, storage location
        and the two links belong to the piece and change for every score set of the same piece in
        the account. The links belong to this score set: the publisher's page of the edition the
        group owns and one recording the musicians can listen to.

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
            "publisher_url": publisher_url,
            "recording_url": recording_url,
        }
        changes = {key: value for key, value in changes.items() if value is not None}
        if not changes:
            raise ToolError("Keine Änderung angegeben.")
        # The API replaces every field with PUT, so the current values travel back unchanged.
        # A save between reading and writing is refused with 409 (`version`).
        current = await call(ctx, group, "GET", f"/scores/{score_set_id}")
        body = merged_score_set(current, changes)
        return await call(ctx, group, "PUT", f"/scores/{score_set_id}", body=body)

    @noten.tool(annotations=READ)
    async def list_setlists(
        ctx: Context,
        group: GroupArg = None,
        type_name: Annotated[
            str | None,
            Field(description="Only events of this type, e.g. Konzert (see list_setlist_types)"),
        ] = None,
    ) -> Any:
        """List the setlists (programmes of concerts, rehearsals and other events) of a group.

        Each event has the type its group gave it (type_name, e.g. Konzert or Probe).

        Repertoire folders (the pieces a group plays all season, in categories) are listed too,
        with kind 'repertoire' and no type.
        """
        found = await read_all(lambda page: call(ctx, group, "GET", "/setlists", page))
        if type_name is None:
            return found
        wanted = fold(type_name)
        return [item for item in found if fold(item.get("type_name") or "") == wanted]

    @noten.tool(annotations=READ)
    async def get_setlist(ctx: Context, setlist_id: IdArg, group: GroupArg = None) -> Any:
        """Get one setlist or repertoire folder with its pieces in order.

        An event shows its type (type_id and type_name, e.g. Konzert); kind is event or
        repertoire, a folder has no type.
        """
        return await call(ctx, group, "GET", f"/setlists/{setlist_id}")

    @noten.tool(annotations=WRITE)
    async def set_setlist_recordings(
        ctx: Context,
        setlist_id: IdArg,
        recordings: Annotated[
            list[RecordingInput],
            Field(
                max_length=MAX_RECORDINGS,
                description="All own recordings of the event in display order, replacing the "
                "stored ones; an empty list removes them all. Each has an http or https "
                "address and optionally a label such as 'Teil 1'.",
            ),
        ],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
        version: Annotated[
            str | None,
            Field(
                max_length=MAX_TOKEN_LENGTH,
                description="version of the setlist the list was made from (get_setlist or the "
                "dry run); refused with 409 when somebody saved the setlist since",
            ),
        ] = None,
    ) -> Any:
        """Set the own recordings of a setlist, e.g. the concert video on YouTube, so the
        members find programme and recording in one place. Also works for a setlist that was
        already played (the recordings are the one thing that stays editable then); the
        pieces and details stay as they are. Only for events, not for repertoire folders. Read the
        current list with get_setlist first and send it back with your change, since the whole
        list is replaced; pass its version along, so that nothing somebody else saved meanwhile
        is replaced. With dry_run=true (default) it only shows the stored list, its version and
        the new list."""
        # Own narrow endpoint: the details are not sent back, so a concurrent change of them
        # cannot be overwritten with a stale copy
        body = [line.model_dump(mode="json", by_alias=True) for line in recordings]
        if dry_run:
            await require(ctx, group, "noten.schreiben")
            current = await call(ctx, group, "GET", f"/setlists/{setlist_id}")
            if body and current["kind"] == SetlistKind.REPERTOIRE:
                raise refuse(422, NOT_FOR_FOLDERS)
            if version is not None and version != current["version"]:
                raise refuse(
                    409,
                    "Die Setlist hat sich inzwischen geändert. Bitte neu mit get_setlist lesen.",
                )
            return plan(
                setlist=current["name"],
                version=current["version"],
                recordings=current["recordings"],
                would_set=body,
            )
        path = f"/setlists/{setlist_id}/recordings"
        saved = await call(ctx, group, "PUT", path, {"version": version}, body)
        return done(setlist=saved)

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
        page: Annotated[int, Field(ge=1)] = 1,
        per_page: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Any:
        """List open loans of a group (score sets lent, inventory items issued) with their due
        date, or returned ones. Each loan has an id for extend_loan and return_loan."""
        params = {
            "module": module,
            "overdue": overdue,
            "returned": returned,
            "recipient": recipient,
            "page": page,
            "per_page": per_page,
        }
        return await call(ctx, group, "GET", "/loans", params)

    # Permission each loan kind needs to lend, extend and take back (``LoanKind.permission``).
    LOAN_PERMISSIONS = {"noten.score_set": "noten.ausleihen", "inventar.item": "inventar.ausgeben"}

    async def loaned_object(
        ctx: Context, group: str | None, kind: str, object_id: uuid.UUID
    ) -> dict[str, Any] | None:
        """Loads the object of a loan for a dry run, so the answer names what would be lent.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param kind: Kind of the object, e.g. ``noten.score_set``.
        :param object_id: Id of the object.
        :return: A short description of the object.
        :raises ToolError: 422 for an unknown kind, 403 without the permission of the kind, 404
            like the API when the group sees no such object.
        """
        if kind not in LOAN_PERMISSIONS:
            raise refuse(422, f"Unknown kind of loan: {kind}")
        await require(ctx, group, LOAN_PERMISSIONS[kind])
        if kind == "noten.score_set":
            found = await call(ctx, group, "GET", f"/scores/{object_id}")
            return {"id": found["id"], "title": found["piece"]["title"], "kind": kind}
        if kind == "inventar.item":
            return compact_item(await call(ctx, group, "GET", f"/inventory/items/{object_id}"))
        return None

    async def open_loan(ctx: Context, group: str | None, loan_id: uuid.UUID) -> dict[str, Any]:
        """Loads a loan for a dry run and checks the permission its kind needs.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param loan_id: Id of the loan.
        :return: The loan (``LoanOut``).
        :raises ToolError: 404 when the group has no such loan, 403 without the permission of
            its kind, like the API on the real write.
        """
        loan = await call(ctx, group, "GET", f"/loans/{loan_id}")
        if loan["kind"] in LOAN_PERMISSIONS:
            await require(ctx, group, LOAN_PERMISSIONS[loan["kind"]])
        return loan

    @server.tool(annotations=WRITE)
    async def lend(
        ctx: Context, data: LoanInput, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> Any:
        """Lend a score set (kind noten.score_set) or issue an inventory item
        (kind inventar.item) to a member or a free-text recipient. With dry_run=true (default)
        it only names the object and what would be written."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            return plan(
                object=await loaned_object(ctx, group, data.kind, data.object_id), would_lend=body
            )
        return done(loan=await call(ctx, group, "POST", "/loans", body=body))

    @server.tool(annotations=WRITE)
    async def extend_loan(
        ctx: Context,
        loan_id: IdArg,
        data: ExtendInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> Any:
        """Set a new planned return date of an open loan (null for open-ended). With
        dry_run=true (default) it only shows the loan and the new date."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            current = await open_loan(ctx, group, loan_id)
            return plan(loan=current, would_extend=body)
        loan = await call(ctx, group, "POST", f"/loans/{loan_id}/extend", body=body)
        return done(loan=loan)

    @server.tool(annotations=WRITE)
    async def return_loan(
        ctx: Context,
        loan_id: IdArg,
        data: ReturnInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> Any:
        """Take back a lent score set or an issued inventory item. With dry_run=true (default)
        it only shows the loan and what would be written."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            current = await open_loan(ctx, group, loan_id)
            return plan(loan=current, would_return=body)
        loan = await call(ctx, group, "POST", f"/loans/{loan_id}/return", body=body)
        return done(loan=loan)

    @inventar.tool(annotations=READ)
    async def search_inventory(
        ctx: Context,
        group: GroupArg = None,
        query: Annotated[str, Field(description="Words of name, number, maker, model")] = "",
        area: Annotated[
            Literal["instrument", "clothing", "office", "technology", "event", "other"] | None,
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
        size: Annotated[str | None, Field(description="Exact size (clothing)")] = None,
        cut: Annotated[
            str | None, Field(description="Exact cut, e.g. Herren or Damen (clothing)")
        ] = None,
        page: Annotated[int, Field(ge=1)] = 1,
    ) -> Any:
        """Search the inventory (instruments, clothing, technology, ...) of a group, including
        items other groups share with it. Returns one page with the total."""
        params = {
            "q": query,
            "area": area,
            "status": status,
            "location": location,
            "size": size,
            "cut": cut,
            "page": page,
        }
        return await call(ctx, group, "GET", "/inventory/items", params)

    @inventar.tool(annotations=READ)
    async def get_inventory_item(ctx: Context, item_id: IdArg, group: GroupArg = None) -> Any:
        """Get one inventory item with its state, loan, next inspection and parts of a set."""
        return await call(ctx, group, "GET", f"/inventory/items/{item_id}")

    @inventar.tool(annotations=READ)
    async def list_maintenance(ctx: Context, group: GroupArg = None) -> Any:
        """List maintenance of the inventory: inspections due or overdue, items in repair and
        the costs of the year."""
        return await call(ctx, group, "GET", "/inventory/maintenance")

    @inventar.tool(annotations=WRITE)
    async def record_maintenance(
        ctx: Context,
        item_id: IdArg,
        data: MaintenanceInput,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> Any:
        """Record maintenance, a repair or an inspection of an inventory item, with cost. With
        dry_run=true (default) it only names the item and what would be written."""
        body = data.model_dump(mode="json", by_alias=True)
        if dry_run:
            await require(ctx, group, "inventar.schreiben")
            item = await call(ctx, group, "GET", f"/inventory/items/{item_id}")
            return plan(item=compact_item(item), would_record=body)
        path = f"/inventory/items/{item_id}/maintenance"
        return done(maintenance=await call(ctx, group, "POST", path, body=body))

    @inventar.tool(annotations=WRITE)
    async def update_maintenance(
        ctx: Context, maintenance_id: IdArg, data: MaintenancePatch, group: GroupArg = None
    ) -> Any:
        """Change a maintenance record, e.g. mark a repair done with date and cost. Fields left
        out stay as they are."""
        body = data.model_dump(mode="json", by_alias=True, exclude_unset=True)
        return await call(
            ctx, group, "PATCH", f"/inventory/maintenance/{maintenance_id}", body=body
        )

    async def require(ctx: Context, group: str | None, permission: str) -> None:
        """Refuses a tool call when the member lacks a permission in the group.

        For dry runs that only read: without it they would show a plan the member may not write.
        A group the member does not belong to or with the module off is left to the API, which
        answers 404 at the first request.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param permission: Permission such as ``organisation.schichten``.
        :raises ToolError: 403 like the API when the permission is missing or the account of the
            group may only be read.
        """
        user = user_of(ctx)
        slug = await resolve_group(user, group)
        module = permission.split(".", 1)[0]
        for found in await my_groups(user):
            if found["slug"] != slug:
                continue
            if module not in [entry["key"] for entry in found["modules"]]:
                return
            if found["read_only"]:
                raise ToolError("Tutti antwortet 403: Das Konto der Gruppe ist nur lesbar.")
            if permission not in found["permissions"]:
                raise ToolError(f"Tutti antwortet 403: Dafür fehlt das Recht {permission}.")

    async def require_addresses(ctx: Context, group: str | None) -> None:
        """Refuses a dry run on the address book like the API refuses the real call (#1435).

        Several modules open the address book, each with rights of its own
        (``ModuleSpec.address_book``), so ``require`` with one permission does not fit.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :raises ToolError: 404 when no module of the group uses the address book, 403 when the
            member may not write in it or the account of the group may only be read.
        """
        user = user_of(ctx)
        slug = await resolve_group(user, group)
        for found in await my_groups(user):
            if found["slug"] != slug:
                continue
            specs = [module_of(entry["key"]) for entry in found["modules"]]
            uses = [spec.address_book for spec in specs if spec and spec.address_book]
            if not uses:
                raise ToolError("Tutti antwortet 404: Die Gruppe hat kein Adressbuch.")
            if found["read_only"]:
                raise ToolError("Tutti antwortet 403: Das Konto der Gruppe ist nur lesbar.")
            held = found["permissions"]
            if not any(use.read in held and use.write in held for use in uses):
                raise ToolError(
                    "Tutti antwortet 403: Dafür fehlt das Recht "
                    + " oder ".join(use.write for use in uses)
                    + "."
                )

    # Address book of the group, shared by the modules that write to others (#1435)
    register_address_tools(server, call, require_addresses)
    # Projects, tasks and checklists of the organisation module (#455)
    register_organisation_tools(organisation, call)
    register_project_tools(organisation, call, require)
    register_print_template_tools(organisation, call)
    register_organisation_record_tools(organisation, call, require)
    register_organisation_work_tools(organisation, call, require)
    # Shift plan and card index of helpers of the organisation module (#588)
    register_shift_tools(organisation, call, require)
    register_shift_edit_tools(organisation, call, require)
    register_helper_tools(organisation, call, require)
    register_bring_tools(organisation, call, require)
    # Feedback of events: note, evaluate, carry into the template (#620)
    register_feedback_tools(organisation, call, require, user_of)
    # Cash registers of events: set up, count, spend, split (#698)
    register_cash_tools(organisation, call, require)
    register_drink_tools(organisation, call, require)
    # Meetings, minutes, tasks and decisions of the committee, reading and writing (#602)
    register_committee_tools(ausschuss, call)
    # Satzung and Ordnungen of the committee: versions, sections, comparison (#858)
    register_bylaw_tools(ausschuss, call, require)
    # Meetings of the committee beyond planning and minutes: status, attendance, elections (#864)
    register_committee_meeting_tools(ausschuss, call)
    # Committee setup (offices, line-up, rubrics, templates, settings) and records (#864)
    register_committee_setup_tools(ausschuss, call, require)
    register_committee_record_tools(ausschuss, call, require)
    # Letters of the committee with templates and letterhead (#1433)
    register_committee_letter_tools(ausschuss, call, require)
    # Member records of the club (#708)
    register_register_tools(mitglieder, call)
    register_register_field_tools(mitglieder, call)
    register_register_honour_tools(mitglieder, call, require)
    register_register_qualification_tools(mitglieder, call)
    register_register_fee_tools(mitglieder, call)
    register_register_fee_run_tools(mitglieder, call)
    register_register_relation_tools(mitglieder, call)
    register_register_overview_tools(mitglieder, call)
    register_register_own_list_tools(mitglieder, call)
    # Bookkeeping of the club (#691) and its setup (#693)
    register_accounting_tools(buchhaltung, call)
    register_accounting_setup_tools(buchhaltung, call)
    register_accounting_budget_tools(buchhaltung, call)
    register_accounting_report_tools(buchhaltung, call)
    register_accounting_entry_tools(buchhaltung, call)
    register_accounting_recurring_tools(buchhaltung, call)
    register_accounting_bank_tools(buchhaltung, call)
    register_accounting_proposal_tools(buchhaltung, call)
    register_accounting_expense_tools(buchhaltung, call)
    register_accounting_donation_tools(buchhaltung, call)
    register_accounting_lock_tools(buchhaltung, call)
    register_accounting_audit_tools(buchhaltung, call)
    # Setlist types of a group: list, create, rename and move, delete (#853)
    register_setlist_type_tools(noten, call)
    # Setlist templates and copies of setlists: list, save, rename, delete, copy (#854)
    register_setlist_template_tools(noten, call)
    # Create, change, play and edit the entries of setlists and folders (#851)
    register_setlist_tools(noten, call, require)
    # Inventory items, loans, stocktaking, categories, lists and lending settings (#862)
    register_inventory_tools(inventar, call)
    register_inventory_loan_tools(inventar, call)
    register_inventory_count_tools(inventar, call)
    register_inventory_admin_tools(inventar, call)
    # Accounts, roles and members (read only), overview, own tasks, calendar, modules, usage (#865)
    register_core_tools(server, call, call_user)
    # Score sets beyond the details (create, delete, comments, history, parts, lineup, receipt),
    # input help and label formats, and the import assistant (#861)
    register_score_tools(noten, call, call_user)
    # Printed parts musicians still need (#1467)
    register_part_request_tools(noten, call)
    register_import_tools(importer, call)
    # The shared instrument list and its synonyms for a group (#920)
    register_instrument_tools(server, call)
    # The public link of a setlist and the return of a handover (#925)
    register_share_handover_tools(server, call)
    for shared in SHARED_TOOLS:
        del modules[shared]
    # Export of a single module of a group (#924)
    register_export_tools(server, call)
    # History and corrections of setlists, projects, tasks and committee objects (#923)
    register_history_tools(server, call)
    # Accent, color mode, language, start group, own instruments, score columns, recordings (#922)
    register_profile_tools(server, call, call_user)

    @server.tool(annotations=READ)
    async def get_statistics(ctx: Context, group: GroupArg = None) -> Any:
        """Get the statistics of a group: stock, usage, downloads, imports and the figures of
        each module (needs gruppe.verwalten or a right to write in a module; only the figures of
        the modules one writes in)."""
        return await call(ctx, group, "GET", "/stats")

    @server.tool(annotations=READ)
    async def describe_api(
        ctx: Context,
        text: Annotated[
            str,
            Field(description="Part of a path or summary, e.g. 'categories' or 'POST /setlists'"),
        ] = "",
    ) -> dict[str, Any]:
        """Describe the routes of the Tutti API below a group that call_api can reach. With a text
        it gives method, path, query parameters and the JSON schema of the body; without one, or
        when the text matches too much, only one line per route: search again with a longer part
        of the path you need."""
        user_of(ctx)
        return compact_schema(await api_schema.get(), text)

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
