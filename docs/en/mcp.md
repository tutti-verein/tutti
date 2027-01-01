# MCP server for AI assistants

The MCP server lets AI assistants work with Tutti: search sheet music and setlists, record loans, query the inventory, enter maintenance, plan events. It speaks the [Model Context Protocol](https://modelcontextprotocol.io) and is **optional**. Without it, nothing changes about the installation.

It runs in the same image as the app, in its own container (`sh scripts/start.sh mcp`, which starts `python -m tutti.mcp_server`). It needs the same environment as the app (database, storage, `SECRET_KEY`, and so on), but runs no migrations and starts no import worker. Only `OIDC_CLIENT_SECRET` it does not need: It only checks access tokens and signs nobody in itself, the variable may be missing, and a value that is set is discarded. The `mcp` service in `compose.yaml` therefore sets it empty, so that the secret is not even in its container.

**Everyone acts as themselves.** Whoever connects an assistant to Tutti signs in at the installation's sign-in provider (OAuth 2 with PKCE, as in the app). The server checks the access token like the [API](api-anmelden.md) and works with the groups and permissions of this member. The log always shows the member who changed something. There is no shared token for many users (#457).

## Setting up

1. Create a separate client for the MCP server at the provider, see [Providers](#providers). Its access token carries its own value in `aud`, not that of the app (`OIDC_API_AUDIENCE`): This way a token of the app does not open the MCP server and vice versa.
2. Enter in the `.env` (not a secret):

   ```
   MCP_OIDC_AUDIENCE=<aud of the tokens for the MCP server>
   # only if needed:
   # MCP_OIDC_ISSUER=<issuer, if not OIDC_ISSUER (Authentik)>
   # MCP_OIDC_SCOPES=<per provider, see provider>
   # MCP_PUBLIC_URL=https://mcp.example.org/mcp
   ```

   So that members can connect themselves, also set `MCP_OIDC_CLIENT_ID` and `MCP_ASSISTANTS`, see [Connecting members](#connecting-members). These two, `MCP_OIDC_AUDIENCE`, and `MCP_PUBLIC_URL` are also read by the app.

3. Start the service through the `mcp` profile:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Put a reverse proxy with TLS in front (exception: a gateway in the internal network, see [Gateway](#gateway-example-with-litellm)). The container listens on port `8000` and publishes no port. Without `MCP_PUBLIC_URL`, `<BASE_URL>/mcp` applies, and the proxy then forwards these paths on the app's host to the `mcp` container:

   | Path | Purpose |
   |---|---|
   | `/mcp` | MCP over Streamable HTTP (stateless, responses as JSON), requires `Authorization: Bearer <access-token>` |
   | `/.well-known/oauth-protected-resource/mcp` | Metadata per RFC 9728 without a token: address of the server, provider, scopes. Clients find the way to sign-in from it |
   | `/.well-known/oauth-authorization-server/mcp` | only with Entra ID: metadata of the sign-in per RFC 8414 without a token, see [Renewing the sign-in](#renewing-the-sign-in-with-entra-id) |
   | `/mcp/token` | only with Entra ID: takes requests to redeem and renew tokens and passes them on to Entra |
   | `/health` | Health check without a token, checks the database (`200`, otherwise `503`) |

   If the server runs on its own host or path or clients reach it only through a gateway, the address under which they call it goes in `MCP_PUBLIC_URL`. The path of the metadata follows it (`https://mcp.example.org/mcp` → `https://mcp.example.org/.well-known/oauth-protected-resource/mcp`).

   In Kubernetes, the Helm chart takes care of steps 2 to 4 with `mcp.enabled`: under `/mcp` on the app's host or on a host of its own, see [deploy/helm/README.md](../../deploy/helm/README.md#mcp-server-für-ki-assistenten) (in German).

   The proxy must not replace responses with `401` by its own error page: The response's `WWW-Authenticate` header shows the client the metadata, without it the client does not find the sign-in.

A request without a token gets `401` with `WWW-Authenticate: Bearer resource_metadata="…"`, an invalid or expired token or one issued for a different audience additionally `error="invalid_token"`. If the provider is unreachable, the server answers with `503` and `Retry-After` like the API. If the database cannot look up the user at the moment, `503` also comes back. If `MCP_OIDC_AUDIENCE` is missing, is the same as `OIDC_API_AUDIENCE` or `OIDC_CLIENT_ID`, or the configuration does not fit the provider, the container exits with exit code `78` and names the variable, never its value. `MCP_CLIENTS` and the `MCP_<NAME>_TOKEN` tokens of earlier versions are no longer read, startup writes a warning about it.

## Variables

| Variable | Meaning |
|---|---|
| `MCP_OIDC_AUDIENCE` | `aud` of the access tokens for the MCP server, depending on provider and path the address of the server, a client or application ID (see [Providers](#providers)). Required for the `mcp` service, a different value than `OIDC_API_AUDIENCE` and `OIDC_CLIENT_ID` |
| `MCP_OIDC_ISSUER` | Issuer of these tokens, if not `OIDC_ISSUER`. Only with Authentik (own application on the same host, like `OIDC_API_ISSUER`) |
| `MCP_OIDC_SCOPES` | Scopes that the metadata tells the clients, empty means `OIDC_SCOPES`. With Entra required, with the scope of the own API (`https://<host>/mcp/access`; `api://…/…` only for clients that send no `resource`, such as a gateway without a resource indicator), with PocketID and direct clients additionally the API's permission (`access`) |
| `MCP_PUBLIC_URL` | Address under which the clients reach `/mcp`, if not `<BASE_URL>/mcp` (behind a gateway in the internal network its internal address) |
| `MCP_OIDC_CLIENT_ID` | Client ID of the public client "Tutti MCP" (PocketID) or application ID (Entra ID). Turns on the profile page section |
| `MCP_GATEWAY_URL` | Address of the server in a gateway that members connect with (see [Gateway](#gateway-example-with-litellm)). Replaces address and client ID on the profile page |
| `MCP_ASSISTANTS` | Assistants with a registered return address: `claude`, `chatgpt`, `gemini`, `copilot`, `mistral`, `perplexity` (comma list, unknown keys abort startup) |

Also listed in the [Configuration](konfiguration.md#mcp-server). All other sign-in rules apply as with the API: `OIDC_REQUIRED_GROUPS` lets in only members of certain groups, `OIDC_ADMIN_GROUPS` makes someone app admin, the identifier comes from `sub` (Entra `oid`).

## Connecting members

The profile page has the section "Connect an AI assistant" as soon as `MCP_OIDC_CLIENT_ID` or `MCP_GATEWAY_URL` is set. It shows the server address (`MCP_PUBLIC_URL`, empty: `<BASE_URL>/mcp`; behind a gateway `MCP_GATEWAY_URL`) and the client ID (not behind a gateway) for copying, under "Set up for:" the assistants from `MCP_ASSISTANTS` with an icon, a short note (the assistant may do everything the member may, the log names the member), and a link to the [guide on the website](https://tutti-verein.app/docs/apps/ki-assistent/) (`GUIDE_URL` in `mcp_setup.py`). The steps per assistant are only there, they change with the assistants and not with Tutti. The same details are returned by `GET /api/v1/server` in the field `mcp` (`null` without client ID and without gateway).

For this, the operator creates the client "Tutti MCP" at the provider, enters the client ID and assistants, and registers the return address for each assistant: for Claude `https://claude.ai/api/mcp/auth_callback` (table under [Providers](#providers)), for all others the address from the assistant's documentation. An assistant belongs in `MCP_ASSISTANTS` only if its address is registered. Behind a gateway, `MCP_GATEWAY_URL` names the address that members connect with (see [Gateway](#gateway-example-with-litellm)). `MCP_PUBLIC_URL` is then the internal address that the gateway calls and that members cannot reach.

## Providers

At the provider, the MCP server always gets its own public client (PKCE, no secret), separate from the app and the native app. The assistants are public clients: Every member enters the client ID in their assistant, it is not a secret. PocketID and Entra do not support Dynamic Client Registration.

**The `resource` parameter:** MCP clients like Claude send the address of the server as `resource` (RFC 8707) at sign-in, so `MCP_PUBLIC_URL` or `<BASE_URL>/mcp`. How the provider handles it determines the value of `MCP_OIDC_AUDIENCE`. A gateway like LiteLLM sends `resource` only if a resource indicator is entered there. An installation has exactly one audience: Direct clients and a gateway without a resource indicator need different values with PocketID and cannot be connected to the same server at the same time.

Which redirect URI a client needs:

| Client | Redirect URI |
|---|---|
| Claude in the browser and as a desktop app | `https://claude.ai/api/mcp/auth_callback` |
| Claude Code | `http://localhost:<port>/callback` with a fixed port (`--callback-port`, see [Claude Code](#claude-code)) |
| LiteLLM | `<PROXY_BASE_URL>/callback` |
| others | is in the client's documentation |

### PocketID

Tested with direct clients (Claude) and with PocketID 2.19. PocketID accepts `resource` only for a registered API that is shared with the client. If it is missing, sign-in aborts with `invalid_request` ("The 'resource' or 'scope' parameter is invalid").

1. *Administration → OIDC Clients → Add OIDC Client* `Tutti MCP`: *Public Client* and *PKCE* on, the clients' redirect URIs as callback URLs, under *Allowed User Groups* the same groups as for the app (the admin group too).
2. *Administration → APIs → Add API*: name `Tutti MCP`, resource exactly the address of the server (`https://noten.example.org/mcp`, cannot be changed later), one permission `access`.
3. In the client `Tutti MCP`, under *Access → API access → Add API*, share the API `Tutti MCP` with *User-delegated access* and the permission `access`.
4. In the `.env`:

   ```
   MCP_OIDC_AUDIENCE=https://noten.example.org/mcp
   MCP_OIDC_SCOPES=openid profile email groups access
   ```

The token then carries the resource as `aud`. PocketID's userinfo endpoint accepts it, through it Tutti gets groups and email as with the API: Admin groups and `OIDC_REQUIRED_GROUPS` apply through the assistant too. `offline_access` is not needed, PocketID always issues refresh tokens.

**Behind a gateway without a resource indicator** (tested with LiteLLM, see [Gateway](#gateway-example-with-litellm)), steps 2 and 3 are dropped: The token carries the client ID as `aud`, `MCP_OIDC_AUDIENCE` is the client ID of `Tutti MCP`, the permission `access` does not belong in the scopes.

### Microsoft Entra ID

Tested with Claude in the browser. A separate app registration `Tutti MCP` in the installation's tenant, which requires the role *Application Administrator* (for consent *Global Administrator*):

1. *App registrations → New registration* `Tutti MCP`, account type *Accounts in this organizational directory only*. Redirect URIs on the platform *Public client/native (mobile & desktop)*: `https://claude.ai/api/mcp/auth_callback` and for Claude Code `http://localhost/callback` (Entra does not compare the port for `localhost`, the path must match). No client secret.
2. *Expose an API*: application ID URI exactly the address of the server, `https://noten.example.org/mcp`. Entra rejects sign-in if `resource` does not match the application ID URI of the requested scope (`AADSTS9010010`). An `https` URI requires that the domain is verified under the tenant's *Custom domain names*. Then create a scope `access`, consent by *Admins and users*.
3. *API permissions*: *My APIs → Tutti MCP → Delegated permissions* `access`, plus for Microsoft Graph `openid`, `profile`, `email`, and `offline_access`. Then *Grant admin consent*, otherwise Entra asks every member individually.
4. *Manifest*: `requestedAccessTokenVersion` (in the new manifest under `api`) to `2`. Otherwise Entra issues v1 tokens whose issuer does not match `OIDC_ISSUER`.
5. *App roles*: the admin role as for the app (`tutti-admins`). Under *Enterprise applications → Tutti MCP*, set *Assignment required* to *Yes* and assign the same people or groups as for `Tutti`, app admins with the role. Whoever is missing here cannot connect an assistant.
6. In the `.env`:

   ```
   MCP_OIDC_AUDIENCE=<application ID of Tutti MCP>
   MCP_OIDC_SCOPES=openid profile email offline_access https://noten.example.org/mcp/access
   ```

With v2 tokens, `aud` carries the application ID (GUID), not the URI. Without the scope of your own API, Entra issues tokens for Microsoft Graph, and startup then aborts. Entra issues refresh tokens only with `offline_access`, without it the assistant asks for sign-in again after about an hour. With Entra, groups and roles are in the token, Tutti does not query the userinfo endpoint.

#### Renewing the sign-in with Entra ID

An access token lasts about an hour, then the assistant gets a new one with the refresh token. Claude names no `scope` when it does so, which the standard allows. Entra then takes the client itself as the target and refuses with `AADSTS90009`, because `Tutti MCP` is client and API in one registration. Members therefore had to sign in again every hour (#1379).

With `OIDC_PROVIDER=entra`, the MCP server therefore names itself as the authorization server. The sign-in page is still the one of Entra, only the token endpoint is `/mcp/token` on the MCP server. It passes the request on to Entra and adds the scopes from `MCP_OIDC_SCOPES` to a renewal that has none. There is nothing to configure. The error is confirmed on a real tenant, the new way has so far only been tested with a simulated Entra (December 2026). Keep in mind:

- **Proxy:** It also forwards `/.well-known/oauth-authorization-server` and everything under `/mcp/` to the MCP server.
- **After the update:** Every member removes the connector in their assistant and adds it again once. An existing one remembers the old way straight to Entra.
- **Tokens:** They only pass through. Tutti neither stores nor logs them. Only requests with the client ID of this installation (`MCP_OIDC_AUDIENCE` or `MCP_OIDC_CLIENT_ID`) are accepted, limited per address (`RATE_LIMITS`, name `mcp_token`).
- **Conditional Access:** When tokens are redeemed or renewed, Entra sees the address of the server instead of the one of the assistant. A policy based on locations has to allow it.
- **Outgoing connection:** The MCP server reaches `login.microsoftonline.com`, as it already does for the keys.

How long a sign-in lasts (platform type of the redirect URI, `offline_access`, token lifetimes, tenant policies) and why signing in again is to be expected with Entra is described in [Peculiarities of Microsoft Entra ID](anmeldung.md#peculiarities-of-microsoft-entra-id).

### Authentik and Authelia

Not tested with MCP clients.

- **Authentik:** a separate provider (public, PKCE, same signing key) with its own application, `MCP_OIDC_ISSUER` is its issuer `https://<host>/application/o/<slug>/`, `MCP_OIDC_AUDIENCE` its client ID.
- **Authelia:** a separate client in `identity_providers.oidc.clients` (`public: true`, `require_pkce: true`), `MCP_OIDC_AUDIENCE` is its `client_id`.

Whether they accept `resource` and which value `aud` then carries is shown by the first sign-in (see [Troubleshooting](#troubleshooting)).

## Tested setups

As of December 2026, each signed in and `list_groups` called with the own account:

| Client | Provider | `MCP_OIDC_AUDIENCE` | `MCP_OIDC_SCOPES` |
|---|---|---|---|
| Claude in the browser and as a desktop app | Microsoft Entra ID | Application ID of `Tutti MCP` | `openid profile email offline_access https://<host>/mcp/access` |
| Claude in the browser and as a desktop app | PocketID 2.19 with API | Address of the server (`https://<host>/mcp`) | `openid profile email groups access` |
| LiteLLM as a gateway, without resource indicator | PocketID | Client ID of `Tutti MCP` | empty (`OIDC_SCOPES`) |

Claude Code, Open WebUI, and renewal through refresh tokens behind LiteLLM have not been tested yet.

## Permissions

The tools call the [API](api/README.md) (`/api/v1/g/<slug>/…`) in their own process as the signed-in member. All of the API's checks apply unchanged:

- A group the member is not in answers `404`, like an unknown group. As in the app, the app admin reaches every group.
- Without the required permission, the API answers `403`.
- An account in the state "read-only" rejects writing, an account "pending deletion" answers `404`.
- Routes outside a group are closed, except those of the own accounts, the own calendar link and profile picture, which only their tools reach. `list_groups` reads only the member's own groups. No tool changes roles and rights, nor the leading group of a module (accounting, #691) or the separate books of an account (#1390): the API refuses it for an assistant with `403`. That also holds for the detour through the member records (#1048): the assistant does not decide which role a function gives, it does not change the periods of such a function, and it neither links a person with such a function to a login nor cuts that link. Indirectly it acts like the member: when it ends an area or a membership, the roles from it end too. When it gives somebody the area of a group, the roles of the functions a person has given apply there.
- A person enters the IBAN of a member or of the club and the day a general meeting was announced in Tutti. Likewise only a person closes a fee run, takes one back or downloads its direct debit file (#720), creates an access link for the member records, deletes a person, their data or their bank data for good, opens a closed cash register again, deletes a project with a closed cash register, deletes a money account with an IBAN or gives it another kind than `bank`, and switches bookkeeping on for the first time in the club. The API refuses all of this for an assistant with `403`, also through `call_api` (#1078, #1124). It may revoke an access link, link logins and areas, switch a module on again that the group already leads, delete projects without a closed cash register and money accounts without an IBAN, and remove the member's own stored payout details.

Which role needs what is in [Roles and permissions](rollen-und-rechte.md). For the Organization tools (#455): Reading (`list_projects`, `get_project`, `list_open_tasks`) is allowed with `organisation.lesen`, including for ordinary members; `create_tasks`, `update_task`, and `check_items` need `organisation.schreiben`, `plan_from_template` additionally `organisation.vorlagen`. `create_checklist` and `update_checklist_item` need `organisation.schreiben`. `get_shift_plan` reads the shift plan with `organisation.lesen` (names only, no phone numbers); `create_shifts` and `assign_helpers` need `organisation.schichten`, `create_helpers` and names in `assign_helpers` (the card index is read) `organisation.helfer` (#588). Noting feedback (#620) and reading one's own entries (`add_feedback`, `get_feedback`) is allowed with `organisation.lesen` or, with `organisation.eigene`, when assigned in the project; all entries are seen and evaluated (`evaluate_feedback`, preview of `apply_feedback_to_template`) with `organisation.feedback` or as project lead, and only `organisation.vorlagen` additionally changes the template. The default roles "Organization" and "Board" have all of these. Without the permission, the API answers `403`, also for the dry run, if the module is turned off, `404`. For the committee, `ausschuss.lesen` applies and the tools for planning and writing need `ausschuss.schreiben`; an assistant never gets confidential items, even with `ausschuss.vertraulich` (see [Committee and the "Confidential" switch](#committee-and-the-confidential-switch)).

Permissions come from the app's database. A permission withdrawn in the app takes effect on the next call, an admission withdrawn at the provider (`OIDC_REQUIRED_GROUPS`) at the latest when the access token expires. Whether somebody is app admin depends, for the assistant, on its token alone: if it does not name the group or app role from `OIDC_ADMIN_GROUPS`, the assistant works without these permissions. In the browser they stay as long as the token names no groups at all. If it names groups without an admin group, they end there too (#1081). Whoever signs in through an assistant for the first time is created as at first login, without a group.

Service users of earlier versions (`oidc_subject` `mcp:<name>`) stay in the database so that older log entries keep their name. New ones are no longer created, and a login with such a subject continues to be rejected.

## Tools

**Which tools a member sees (#1079).** The list holds the general tools and those of the modules that are switched on in one of the member's groups and that they may read. Tools about their own things (such as "My data" and own expenses) stay visible without the read permission, some others when the member has the matching right (statutes, cash register, checking expenses). This keeps the list short and is no lock: a tool that is missing can still be called, the API checks the rights with every call. After a new role or a module that was switched on, the assistant loads the list again, usually with a new conversation.

Where a tool expects a `group`, it may be omitted if the member has exactly one group.

| Tool | Purpose |
|---|---|
| `list_groups` | The member's name and their groups with id, own membership (`membership_id`), roles (`role_names`), turned-on modules, and permissions, the entry point |
| `search_score_sets` | Search sets of sheet music (typo-tolerant) |
| `get_music_overview` | Start page of the Noten module as data: figures, charts and hints (score sets with gaps, overdue loans with the recipient only with `noten.ausleihen`, next setlists) |
| `get_score_set` | One set of sheet music with parts, comments, instrumentation, loan, and the links to publisher page and recording |
| `update_score_set` | Enter or correct the details of a set of sheet music: title, composer, arranger, publisher, genre, GEMA work number, duration (at most 999:59 minutes), tempo, time signature, key, difficulty, tags, archive number, storage location, publisher page, recording (links with `http` or `https`). Only passed fields change, empty text deletes. The work details apply to all sets of sheet music of the same piece in the account (archive number, storage location, and the links only for this set), purchase data stays unchanged (needs `noten.schreiben`) |
| `list_setlists` | Setlists of a group, optionally only one type (`type_name`) |
| `list_setlist_types` | The setlist types of a group (e.g. Konzert, Probe) in order with the number of setlists each |
| `create_setlist_type` | Add a setlist type, optionally at a place; dry run first, 409 when the name exists (needs `noten.schreiben`) |
| `update_setlist_type` | Rename a setlist type and/or move it; dry run first (needs `noten.schreiben`) |
| `delete_setlist_type` | Delete a setlist type no setlist uses and that is not the last; dry run first (needs `noten.schreiben`) |
| `list_setlist_templates` | Templates for setlists and folders with their entries, optionally one kind only (needs `noten.schreiben`) |
| `save_setlist_as_template` | Save the pieces and headings of a setlist or folder (also played) as a template; dry run first, 409 when the name exists (needs `noten.schreiben`) |
| `update_setlist_template` | Rename a template; dry run first (needs `noten.schreiben`) |
| `delete_setlist_template` | Delete a template, setlists made from it stay; dry run first (needs `noten.schreiben`) |
| `copy_setlist` | Copy a setlist or folder, also a played one, into a new planned one (name, date, place); dry run first (needs `noten.schreiben`) |
| `create_setlist` | Create a setlist or folder, optionally with type (name), date, place, template (`dropped_pieces` names pieces that are gone) or entries; a folder takes each piece once; dry run first (needs `noten.schreiben`) |
| `update_setlist` | Change name, type, date, place, order and status without touching the entries. `status` `played` marks it as played and freezes the pieces (the dry run says so), `planned` opens it again; a played setlist refuses other changes with 409; dry run first (needs `noten.schreiben`) |
| `add_to_setlist` | Insert pieces (score set UUID, archive number or title; several matches give an error with the list) and headings at a place and keep all existing entries; the dry run shows before and after (needs `noten.schreiben`) |
| `remove_from_setlist` | Remove entries by place, piece or heading; dry run first (needs `noten.schreiben`) |
| `reorder_setlist` | Move entries by place, piece or heading; dry run first, writes only after reading again and refuses with 409 when the setlist changed meanwhile (needs `noten.schreiben`) |
| `get_setlist` | One setlist with its pieces and its type (`type_name`) |
| `set_setlist_recordings` | Set, change or delete the own recordings of a setlist (e.g. the concert video, each a web address with `http` or `https` and an optional label, at most 10). Replaces the whole list through the narrow endpoint `PUT …/recordings` (overwrites no details), with the `version` read also no recordings somebody else saved meanwhile (`409` otherwise), also works for a played setlist, not for a folder; `get_setlist` shows them; dry run first (needs `noten.schreiben`) |
| `create_score_set` | Create a score set (new piece with a title, or an existing one by `piece_id`); 409 for a taken archive number; parts are uploaded in the app; dry run first (needs `noten.schreiben`) |
| `delete_score_set` | Delete a score set with its parts and comments for good; 409 while a setlist contains it or it is lent; the dry run names it (needs `noten.schreiben`) |
| `add_score_comment` | Comment on a score set, any member may; dry run first |
| `delete_score_comment` | Delete a comment, allowed for its author or with `noten.schreiben`; the dry run names it |
| `get_setlist_share` | Show the public link of a setlist: address, last valid day, recordings yes/no (needs `noten.schreiben`) |
| `share_setlist` | Create a public link for a setlist, an earlier link stops working at once; dry run first (needs `noten.schreiben`) |
| `revoke_setlist_share` | Revoke the public link of a setlist; dry run first (needs `noten.schreiben`) |
| `list_handover` | What of a handover (the objects of one slip) is still out |
| `return_handover` | Take back several objects of a handover at once, each with its own condition; dry run first |
| `list_export_parts` | Parts of the group the member may export on their own (core and modules, by setup and read right) |
| `list_module_exports` | Exports of one part with state, size and expiry; the ZIP is downloaded in the app under Administration → Export |
| `start_module_export` | Start the export of one part in the background; dry run first, one export per part runs at a time |
| `list_score_events` | History of a score set, newest first, 50 per page (needs `noten.schreiben`) |
| `add_score_event` | Add a correction note to the history of a score set; dry run first (needs `noten.schreiben`) |
| `list_change_log` | Changes of all modules of the group, newest first, 50 per page: who changed what and when, with old and new value. Filters for the period, person, module, kind of object, event and origin; finds deleted objects as well (needs `gruppe.protokoll`, an entry appears only with the right to read the history of its object) |
| `list_change_log_filters` | Values the filters of `list_change_log` take (needs `gruppe.protokoll`) |
| `list_history_events` | History of a setlist, project, task or committee object (meeting, rubric, template, seat, office, letter), newest first, 50 per page (needs the right to read the history of the object) |
| `add_history_correction` | Add a correction note to the history of one of these objects; dry run first (needs the right to write in the object) |
| `update_score_file` | Change instrument, tuning and part of a stored file without touching the PDF; dry run first (needs `noten.schreiben`) |
| `delete_score_file` | Delete a part (PDF) of a score set for good; the dry run names it (needs `noten.schreiben`) |
| `set_score_lineup` | Replace the lineup of a score set (complete list, empty removes it) and recalculate its status; dry run first (needs `noten.schreiben`) |
| `create_lineup_from_files` | Make the parts a score set has now its lineup; dry run first (needs `noten.schreiben`) |
| `delete_score_receipt` | Delete the receipt of a score set, the other purchase data stay; the dry run names it (needs `noten.schreiben`) |
| `suggest_pieces` | Find existing pieces for a title to avoid a duplicate (needs `noten.schreiben`) |
| `suggest_values` | Existing values of a field (`noten.composer`, `noten.genre`, `noten.storage_location`, ...) as input help, with counts |
| `list_label_layouts` | Label formats (key, size, labels per page) the label printing knows as `layout`; the PDF is made in the app |
| `list_imports` | Import jobs of the group, newest first, with status and progress; PDFs are uploaded in the app (needs `import.verwenden`) |
| `get_import` | One import job with progress and queue position (needs `import.verwenden`) |
| `review_import` | Review of a finished import: suggestions, parts found, target score sets and instruments; 409 until it is finished (needs `import.verwenden`) |
| `confirm_import` | Save a reviewed import as a score set with its parts; dry run first (needs `import.verwenden`) |
| `delete_import` | Delete an import job with its file, score sets made from it stay; 409 while it runs; the dry run names it (needs `import.verwenden`) |
| `delete_setlist` | Delete a setlist or folder with all its entries for good, the pieces stay in the archive; the dry run names it (needs `noten.schreiben`) |
| `list_loans` | Open (or returned) loans of sets of sheet music and inventory |
| `lend` | Lend a set of sheet music or inventory item. A dry run (`dry_run`) by default, it names the object and what would be entered; lending happens only with `dry_run=false` (needs `noten.ausleihen` or `inventar.ausgeben`) |
| `extend_loan` | Change the return date of an open loan. The dry run shows the loan and the new date, it is changed only with `dry_run=false` |
| `return_loan` | Take back a loan. The dry run shows the loan and what would be entered, it is taken back only with `dry_run=false` |
| `list_part_requests` | Missing parts per musician (#1467): who needs which part on paper, with reason, status and the PDFs in the archive, by status, text, member or score set (needs `noten.schreiben`). The merged PDF to print is available in the app only |
| `create_part_requests` | Enter missing parts for a musician (member or name), also for a piece outside the archive; dry run first (needs `noten.schreiben`) |
| `set_part_requests_status` | Set requests to open, ready for pickup, handed over or rejected, with a message to the musician; the dry run names them (needs `noten.schreiben`) |
| `delete_part_request` | Delete a request; the dry run names it (needs `noten.schreiben`) |
| `list_my_part_requests` | Own part requests with status and message of the music librarian |
| `create_my_part_requests` | Request parts on paper for yourself, without details the part of the profile; dry run first |
| `withdraw_my_part_request` | Withdraw an own request while it is open; the dry run names it |
| `search_inventory` | Search the inventory, including shared items of other groups |
| `get_inventory_overview` | Start page of the inventory as data: items per area, with the permission figures, charts and hints (overdue issues with `inventar.ausgeben`, due inspections with `inventar.schreiben`) |
| `get_inventory_item` | One item with condition, loan, next inspection, and parts of a set |
| `list_maintenance` | Due and overdue inspections, items in repair, costs of the year |
| `record_maintenance` | Enter maintenance, repair, or inspection. The dry run names the item and the entry, it is written only with `dry_run=false` (needs `inventar.schreiben`) |
| `update_maintenance` | Change a maintenance entry, for example complete a repair |
| `find_inventory_item_by_number` | Find an item by the inventory number on its label (case does not matter) |
| `create_inventory_item`, `update_inventory_item` | Create or change an item; maker, model, location, and sizes must be on the lists. A dry run by default (needs `inventar.schreiben`) |
| `retire_inventory_item`, `restore_inventory_item` | Retire an item (with date and reason, 409 when issued) or take the retirement back. A dry run by default (needs `inventar.schreiben`) |
| `delete_inventory_item` | Delete an item entered by mistake for good. The dry run names it, it is deleted by the second call with `dry_run=false`, 409 when issued (needs `inventar.schreiben`) |
| `list_item_events`, `add_item_event` | Read the history of an item or add a correction note (needs `inventar.schreiben`) |
| `list_item_maintenance`, `delete_maintenance` | List the maintenance entries of an item or delete one made by mistake (dry run, then `dry_run=false`) |
| `list_item_reservations`, `cancel_item_reservation` | List the reservations of projects for an item or cancel one (dry run, then `dry_run=false`) |
| `list_item_part_candidates`, `add_item_parts` | List the items that can become part of a set or add several at once (all or nothing, dry run) |
| `list_item_attachments`, `update_item_attachment`, `delete_item_attachment` | List the photos and documents of an item, change title, order, cover or invoice mark, or delete an attachment. The files themselves are not transferred (dry run, delete with `dry_run=false`) |
| `list_inventory_loans`, `issue_inventory_item` | List the issued items or issue an item (or units of a stock, optionally with the parts of a set); dry run first (needs `inventar.ausgeben`) |
| `return_inventory_loan`, `extend_inventory_loan`, `write_off_inventory_loan` | Take an item back (optionally with parts, partial return for stocks), change the return date, write lost units of a stock off. A dry run by default |
| `batch_inventory_loans`, `batch_loan` | Issue or take back several items for one person (all or nothing) or issue several objects of one kind (all or nothing too, the error names what cannot go out). A dry run by default |
| `get_loan`, `write_off_loan` | Read one loan or write lost units of any loan off (dry run) |
| `list_loan_people`, `get_person_loans` | All people with open loans and their figures, or the open loans of a member or of a person without an account |
| `list_my_inventory` | The items issued to the member with their loan terms. The member confirms receipt in the app themselves, an assistant cannot (403) |
| `list_inventory_counts`, `get_inventory_count`, `list_count_entries`, `create_inventory_count` | List stocktakings, read one and how far it is, read its entries page by page by state or number, start one for an area and/or location (the dry run counts the items) |
| `scan_inventory_count`, `update_count_entry` | Check an entry off by inventory number or enter its result (quantity, condition, note); dry run |
| `finish_inventory_count`, `retire_inventory_count`, `delete_inventory_count` | Finish a stocktaking, retire the missing items, or delete an open stocktaking. Dry run first |
| `list_inventory_categories`, `create_inventory_category`, `update_inventory_category`, `delete_inventory_category` | Read, create, change (name or id) or delete the categories of the inventory with prefix, inspection kinds, and lists, as long as no item uses it. Dry run first |
| `list_inventory_sizes` | Stock per category, part, and size, for example of uniforms |
| `list_inventory_shares`, `set_inventory_share`, `delete_inventory_share` | Read, set (id of the receiving group), or take back grants to other groups of the account. Dry run first (needs `inventar.freigeben`) |
| `list_value_lists`, `set_value_list`, `list_shops`, `set_shops` | Read or replace the lists of makers, models, locations, and the shop list; the dry run shows what is added and removed |
| `list_addresses`, `create_address`, `update_address`, `delete_address` | Read and maintain the address book of the group (other clubs and companies), dry run by default. The committee and the accounting share it: reading with `ausschuss.lesen` or `buchhaltung.buchen`, writing with `ausschuss.lesen` and `ausschuss.schreiben` or `buchhaltung.buchen`; it is separate from the contacts of the organisation (`list_contacts`) |
| `get_loan_terms`, `set_loan_terms`, `get_slip_settings`, `set_slip_settings` | Read or change the loan terms per area and the lines to sign on the slip; dry run first |
| `get_organisation_overview` | Start page of the Organization as data: figures and charts of tasks and projects |
| `list_projects` | Projects and events of the Organization with status, event days, progress, and next milestone (search, kind, status) |
| `get_project` | One project in compact form: work packages with their tasks, tasks without a package, milestones, checklists with items and status |
| `list_open_tasks` | Open tasks of all running projects, filter by responsible person (part of the name, membership, or `-` for nobody), project, and "overdue" |
| `create_tasks` | Enter several tasks at once into a project, for example from minutes; missing work packages are created. A dry run (`dry_run`) by default, writing happens only with `dry_run=false` (needs `organisation.schreiben`) |
| `update_task` | Change a task directly: status (check off with `done`), responsible people, days, title, description, priority, note (needs `organisation.schreiben`) |
| `check_items` | Check off checklist items directly or remove the check (needs `organisation.schreiben`) |
| `create_project` | Create an empty project or event. A dry run (needs `organisation.schreiben`) |
| `update_project` | Change a project, only the fields given; `status` `done` or `cancelled` closes it. A dry run |
| `delete_project` | Delete a project for good, with tasks, plan, documents and history; the dry run only names it. With a closed cash register both the dry run and the call are refused with `403`, only a person deletes that (#1124). Without `organisation.kasse` the dry run does not check the registers and says so under `notes`. For past projects `cancelled` is better |
| `copy_project` | Plan a project once more on a new day ("Plan next time"), without a template. A dry run |
| `move_project_days` | Move all days of a project to a new anchor day or by a number of days. A dry run |
| `save_project_as_template` | Save a project as a template or replace a template (needs `organisation.vorlagen`). A dry run |
| `create_project_template`, `update_project_template`, `delete_project_template` | Create, replace or delete a template from a whole document; replace and delete by name or UUID (needs `organisation.vorlagen`). A dry run that names the template and its number of entries |
| `get_project_timeline` | Read the schedule with computed periods, dependencies and event days |
| `get_project_info_sheet`, `set_project_info_sheet` | Read and write the info sheet for helpers (needs `organisation.schichten`); writing replaces the whole sheet, read it first. A dry run |
| `reset_project_info_sheet` | Drop the own texts of the info sheet of a project, so it uses the default texts of the group again (needs `organisation.schichten`). A dry run by default |
| `list_print_templates`, `set_print_template`, `reset_print_template` | Read and save the default texts of the group for printed sheets (replaces all texts of the kind, read first) and bring back the built-in texts (needs `organisation.schichten`). Writing as a dry run |
| `get_project_review`, `set_project_review` | Read and write the review of a project, an empty text removes it. A dry run |
| `list_project_people`, `list_shift_plan_people` | Persons responsible in a project with their `person_key` (for templates) and the persons of the shift plan with their duties and overlaps, also with other projects of the group (`overlaps_elsewhere`, with `tentative` for persons scheduled there only tentatively) |
| `list_project_contacts`, `add_project_contact` | Read the contacts of a project and link a contact of the group with a role. A dry run |
| `list_project_notes`, `add_project_note` | Read the notes of a project and add one. A dry run |
| `add_project_milestone` | Add a milestone with day, time, work package and dependencies. A dry run |
| `list_project_requests`, `add_project_requests`, `copy_previous_requests` | Read the helper request list (needs `organisation.helfer`), put people of the card index on it, take over last year's. A dry run |
| `list_project_reservations`, `add_project_reservation`, `add_reservation_checklist` | Read the items reserved for a project, reserve an item, make the checklist "Material" from them. A dry run |
| `list_project_setlists`, `add_project_setlist` | Read the linked setlists and link one. A dry run |
| `get_project_bring_list`, `add_project_bring_category` | Read the bring list, add a category to a day (needs `organisation.helfer`). A dry run |
| `get_project_committee`, `list_project_documents` | Where the committee dealt with the project; the list of documents and photos (uploading and downloading is not possible through the assistant) |
| `list_cash_registers`, `get_cash_register`, `get_cash_register_choices` | Cash registers of an event (#698) with float, counts, expenses, income and what is missing before they can be confirmed; accounts and tax keys to choose from (needs `organisation.kasse`). Without the permission only the registers the member is responsible for or counted |
| `save_cash_register`, `delete_cash_register` | Add, change or delete a register (needs `organisation.kasse`). Only a person opens a closed one again in Tutti (#1078). Writing as a dry run |
| `save_cash_count`, `save_cash_expense`, `delete_cash_register_part`, `split_cash_register` | Record, correct or delete a count (number of each note and coin) or an expense, split the income between several lines. Only two people in Tutti can confirm a cash report, and the photo of a receipt is added there too. Writing as a dry run |
| `get_drinks`, `list_drink_sources` | Drinks of an event (#1005): items, deliveries, consumption, expected income, comparison with the cash registers and cost of goods; projects whose items can be taken over (needs `organisation.kasse`) |
| `save_drink_article`, `delete_drink_article`, `copy_drink_articles` | Add, change or delete an item, take over the items of an earlier project without quantities (needs `organisation.kasse`). Writing as a dry run |
| `save_drink_delivery`, `delete_drink_delivery`, `save_drinks_rest` | Record, correct or delete a delivery, record what was returned, left over, given away or broken (needs `organisation.kasse`). Writing as a dry run |
| `get_project_budget` | Plan and actual of a project as sums, plus what still waits as a draft or a proposal (needs `buchhaltung.budget` or `buchhaltung.lesen` in the leading group of the accounting) |
| `get_project_cost_center`, `set_project_cost_center` | Whether a project is a cost center of the accounting, and switching that on or off (needs `organisation.schreiben`). Writing as a dry run |
| `list_project_templates`, `get_project_template` | Read the templates with the number of their entries, read one template whole (document); a name or UUID is enough (needs `organisation.vorlagen`) |
| `plan_from_template` | Plan a project from a template onto an anchor day, people from the template's last project or as specified. The template's shift plan (without people), checklists and bring list come along, the preview counts them under `parts`. A preview by default, creation happens only with `dry_run=false` (needs `organisation.vorlagen` and `organisation.schreiben`) |
| `create_checklist` | Enter a checklist with its items (time, responsible people by name) into a project, for example one sheet of last year's checklist; if the project already has a list of this name, the items go to its end. A dry run by default (needs `organisation.schreiben`) |
| `update_checklist_item` | Change a checklist item directly: title, time, responsible person, or place in the list (reorder) (needs `organisation.schreiben`) |
| `get_task` | Read one task with all its fields, dependencies and notes |
| `delete_task` | Delete a task entered by mistake with its notes and dependencies. Dry run (needs `organisation.schreiben`) |
| `get_my_organisation_tasks` | "My tasks" of the member: open and recently finished tasks with notes, own checklist items, shifts and duties |
| `set_my_task_status` | Set the status of an own task (`open`, `in_progress`, `done`). Dry run (needs only `organisation.eigene`) |
| `add_my_task_note` | Add a note to an own task. Dry run (needs only `organisation.eigene`) |
| `check_my_checklist_item` | Tick off an own checklist item or clear the tick. Dry run (needs only `organisation.eigene`) |
| `get_checklist` | Read one checklist with all items, times, responsible persons and ticks |
| `update_checklist` | Change the name, work package or place of a checklist. Dry run (needs `organisation.schreiben`) |
| `reset_checklist` | Clear every tick of a checklist, e.g. for the second day of a festival. The dry run counts the ticks (needs `organisation.schreiben`) |
| `delete_checklist`, `delete_checklist_item` | Delete a checklist with all its items, or one item. Dry run (needs `organisation.schreiben`) |
| `delete_feedback` | Delete a feedback entry with its photos; entries merged into it are listed again. Dry run (needs `organisation.feedback`, the project lead, or being the author) |
| `list_contacts`, `get_contact` | Read the contacts of the group (phone, e-mail and note only with `organisation.helfer`) |
| `create_contact`, `update_contact`, `delete_contact` | Add, change and delete a contact; links in projects stay without the contact. Dry run (needs `organisation.helfer`) |
| `update_contact_link`, `delete_contact_link` | Change the role of a contact in a project or remove it from the project; `project_id` names the project of the link. Dry run (needs `organisation.schreiben`) |
| `get_document`, `update_document`, `delete_document` | Read a document or photo of a project, change its title or task, delete it (with its file). The file itself does not go through the assistant. Dry run (needs `organisation.schreiben`) |
| `get_note`, `update_note`, `delete_note` | Read, change and delete a note of a project. Dry run (needs `organisation.schreiben`) |
| `update_milestone`, `delete_milestone` | Change a milestone (also mark it reached) or delete it; `project_id` names the project. Dry run (needs `organisation.schreiben`) |
| `get_reservation`, `update_reservation`, `delete_reservation` | Read a reservation of an item for a project, change period, units or note, cancel it. Dry run (needs `organisation.schreiben`) |
| `delete_project_setlist_link` | Remove the link between a project and a setlist, the setlist stays; `project_id` names the project. Dry run (needs `organisation.schreiben`) |
| `get_shift_plan` | Shift plan of a project: days, areas, shifts with time, people ("?" = tentative) and open places, duties (responsible people, first, last) and figures in total, per day and per area; optionally only shifts with open places |
| `create_shifts` | Enter days, areas, and shifts together, for example from last year's shift plan; missing days and areas are created. A dry run by default (needs `organisation.schichten`) |
| `create_helpers` | Add people to the helper card index, existing names are not created twice. A dry run by default (needs `organisation.helfer`) |
| `assign_helpers` | Fill places of shifts with people of the card index or placeholders and assign the duties of a day (responsible for an area, first, last). A dry run by default, warns about overlaps, also with other projects (needs `organisation.schichten`) |
| `get_shift` | Read one shift with places, people, figures and `version` |
| `update_shift_day`, `delete_shift_day`, `update_shift_area`, `delete_shift_area`, `update_shift`, `delete_shift`, `update_shift_assignment`, `remove_shift_assignment`, `delete_shift_duty` | Change or delete single parts of a shift plan (need `organisation.schichten`). They also take the `project_id`, so the dry run names the part with day, area, time and person; deleting says what goes with it (shifts of a day or area, filled places). A dry run |
| `get_helper`, `list_helper_projects`, `update_helper`, `delete_helper`, `add_helpers_from_members`, `list_helper_register_candidates`, `add_helpers_from_register`, `link_helper_to_register`, `update_helper_settings` | Helper card index: read a person, their requests per project, change, delete (the dry run names the projects they were asked for), take members in, change circles and retention years (need `organisation.helfer`; listing, taking over and linking people of the member register also `mitglieder.lesen`, #1113). A dry run |
| `get_helper_request`, `update_helper_request`, `delete_helper_request`, `list_helper_request_events`, `add_helper_request_event` | Read, answer or delete a request, read its history and add a correction (need `organisation.helfer`). A dry run |
| `get_bring_category`, `update_bring_category`, `delete_bring_category`, `add_bring_pledge`, `update_bring_pledge`, `delete_bring_pledge` | List to bring: read a category with its pledges, change and delete it, and record, change and delete pledges (need `organisation.helfer`). Pledges also take the `category_id`. A dry run |
| `list_bring_slip_templates`, `get_bring_slip_template`, `create_bring_slip_template`, `create_example_bring_slip_template`, `update_bring_slip_template`, `delete_bring_slip_template`, `remove_bring_slip_template_image` | Slip templates of the list to bring: read, create (also the "Kuchen" example), change, delete and remove the picture, templates by name or UUID (writing needs `organisation.vorlagen`). Uploading and downloading the picture stay with the app. A dry run |
| `update_work_package`, `delete_work_package` | Change or delete a work package of a project, with `project_id` (need `organisation.schreiben`). A dry run |
| `get_feedback` | Feedback of a project with category, importance, status, phase, author, merged entries and the change of a template; filters by category, status, author (name) and text. `scope` says whether the list holds all entries or only the own ones |
| `add_feedback` | Note one or several points as feedback on a project, with category and importance, e.g. dictated after the fête. A dry run by default; a point the member already noted with the same text is listed under `existing` and not created twice |
| `unmerge_feedback` | List a merged feedback entry on its own again. A dry run by default (needs `organisation.feedback` or the project lead) |
| `evaluate_feedback` | Evaluate feedback: set status (`adopt` = carry into the template, `later`, `rejected`, `done`), category and importance of several entries and merge entries that say the same. A dry run by default (needs `organisation.feedback` or the project lead) |
| `apply_feedback_to_template` | Carry an entry with status `adopt` into a template: a new task, a new checklist item or a task moved to other days. Only the preview by default (needs `organisation.feedback` or the project lead); with `dry_run=false` the template changes and the entry turns `done` (additionally needs `organisation.vorlagen`) |
| `list_meetings` | Meetings of the committee with day, place, status, number of items and of open tasks, filter year and status (needs `ausschuss.lesen`) |
| `get_meeting` | One meeting of the committee: attendance, agenda by rubric with preparation and result per item, plus the decisions and tasks of each item |
| `search_minutes` | Search across all minutes: items, results, decisions, tasks and topics, with an excerpt and the hits in `**` (the search of #600) |
| `list_committee_tasks` | Tasks from meetings, open ones by default, filter person (name, nickname or function from the line-up), meeting, overdue, status |
| `list_decisions` | Decision book with number, text, result, votes, amount, condition and which decision replaces which, filter text, year, rubric, amount, meeting |
| `plan_meeting` | Plan a meeting from a template with the submitted topics (topic suggestions) and the open items of the last meeting; also shows its open tasks. A dry run by default (needs `ausschuss.schreiben`) |
| `write_minutes` | Enter many results, decisions and tasks into the minutes of a meeting at once, items by number or id, people by name. A dry run by default; never changes closed minutes, never replaces a result that is there without `overwrite` (a given `outcome` is still set while the item is `open`, e.g. `deferred`; if the item has another one already, that stays too and the reason is listed under `skipped`), never closes the minutes (needs `ausschuss.schreiben`) |
| `add_topic` | Submit a topic for a future meeting, writes at once (not possible for confidential topics) |
| `update_committee_task` | Change status, people or due day of a task from a meeting, writes at once |
| `list_bylaws` | Statute and rules (rules of procedure, youth and fee regulations) of the committee with kind, title and the ids of the version in force and of the draft, filter kind (needs `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`) |
| `get_bylaw` | One statute or regulation (by id, title or kind) with its versions, the version in force and the draft including the sections; with `day` the version that applied on that day |
| `create_bylaw`, `update_bylaw` | Create a statute or regulation, or change title, kind and place. A dry run by default (needs `ausschuss.vorlagen`) |
| `create_bylaw_version` | Start the draft of a new version as a copy of the version in force. A dry run by default (needs `ausschuss.vorlagen`) |
| `update_bylaw_version` | Change the sections (the whole outline, it replaces the existing one) and/or the label of the draft. The dry run shows added, removed and changed sections (needs `ausschuss.vorlagen`) |
| `parse_bylaw_text` | Turn the pasted text of a statute into sections, a preview that stores nothing (needs `ausschuss.vorlagen` and a draft) |
| `diff_bylaw_versions` | Compare two versions as text (not as PDF), by default the version in force against the draft |
| `delete_bylaw`, `delete_bylaw_version` | Delete a regulation without adopted versions or a draft; a dry run by default, the API refuses an adopted or in-force version with `409` (needs `ausschuss.vorlagen`) |
| `get_committee_info`, `get_committee_overview`, `list_linkable_projects` | Is the committee on?, overview (next meeting, tasks, invitations, birthdays, last minutes, drafts) and projects of the organisation to link (needs `organisation.lesen`) |
| `list_committee_appointments`, `create_committee_appointment`, `update_committee_appointment`, `delete_committee_appointment` | Read, create, change, delete the dates and invitations of the committee. Writing tools are a dry run by default (needs `ausschuss.schreiben`) |
| `list_committee_birthdays`, `create_committee_birthday`, `update_committee_birthday`, `delete_committee_birthday` | Read, create, change, delete birthdays (gift, serenade, visitors), dry run by default |
| `list_committee_letters`, `get_committee_letter`, `create_committee_letter`, `update_committee_letter`, `delete_committee_letter`, `copy_committee_letter`, `mark_committee_letter_sent` | Read the letters of the committee (such as invitations to other clubs), write them from a template or freely, change, copy, delete and mark them as sent, dry run by default (needs `ausschuss.schreiben`, deleting a sent one also `ausschuss.freigeben`). Tutti sends nothing itself, the member opens the PDF in Tutti |
| `list_committee_letter_templates`, `create_committee_letter_template`, `update_committee_letter_template`, `delete_committee_letter_template`, `get_committee_letter_settings`, `set_committee_letter_settings` | Read and maintain letter templates, sender and footer of the letters, dry run by default (needs `ausschuss.vorlagen`) |
| `list_committee_register_birthdays`, `take_committee_birthday_from_register` | List the round birthdays of the member records and take one over into the birthdays of the committee (also needs `mitglieder.lesen`), dry run by default |
| `update_committee_decision`, `delete_committee_decision`, `list_decision_links`, `link_decision_to_project`, `unlink_decision_from_project` | Change or delete a decision (open minutes only, `409` otherwise) and link it to projects of the organisation; dry run by default. Adopting a change of the statute stays locked |
| `delete_committee_task`, `hand_over_committee_task` | Delete a task of a meeting or hand it over to a project of the organisation (also needs `organisation.schreiben`), dry run by default |
| `list_my_committee_tasks`, `update_my_committee_task` | Read the own tasks from the minutes, set status and note (needs `ausschuss.eigene`) |
| `get_committee_topic`, `update_committee_topic`, `delete_committee_topic` | Read a topic of the topic store with its course, change it, delete it, dry run by default |
| `delete_committee_item`, `list_item_links`, `link_item_to_project`, `unlink_item_from_project`, `get_item_project_status`, `take_over_project_status` | Delete an agenda item; link projects to it, read their state and take it over as text into the result (no resolution), dry run by default |
| `get_committee_document`, `delete_committee_document` | Read the data of a document or link of a meeting, delete a document (uploading and downloading is not possible through the assistant) |
| `list_committee_offices`, `create_committee_office`, `update_committee_office`, `delete_committee_office`, `create_default_committee_offices`, `get_committee_office_hints`, `list_committee_office_history`, `order_committee_offices` | Read or maintain the offices, the usual offices, the hints on the occupation and the chronicle, dry run by default (needs `ausschuss.vorlagen`); offices grant no rights |
| `list_committee_seats`, `get_committee_seat`, `create_committee_seat`, `update_committee_seat`, `delete_committee_seat`, `order_committee_seats` | Read and maintain the line-up of the committee, dry run by default (needs `ausschuss.vorlagen`) |
| `list_committee_rubrics`, `get_committee_rubric`, `create_committee_rubric`, `update_committee_rubric`, `delete_committee_rubric`, `create_default_committee_rubrics`, `order_committee_rubrics` | Read and maintain the rubrics of the agenda, dry run by default (needs `ausschuss.vorlagen`) |
| `list_committee_templates`, `get_committee_template`, `create_committee_template`, `update_committee_template`, `copy_committee_template`, `delete_committee_template`, `create_general_assembly_template` | Read and maintain meeting templates, also the template of the general meeting, dry run by default (needs `ausschuss.vorlagen`) |
| `get_committee_office_settings`, `set_committee_office_settings`, `get_committee_reminder_settings`, `set_committee_reminder_settings`, `get_committee_signing_settings` | Read the settings of the offices, the reminders and signing, and change those of the offices and reminders (fields left out stay), dry run by default. The settings for signing and signing itself stay with the member |
| `get_minutes` | Minutes of a meeting in one piece (header, attendance, sections, decisions, tasks); with `version_id` an earlier closed version (needs `ausschuss.lesen`; a member asked to sign the closed minutes reads them without it) |
| `list_minutes_versions`, `get_meeting_checks` | Earlier versions of the minutes, and the hints before closing (items without result, tasks without a person, no next meeting) |
| `suggest_meeting_topics`, `list_meeting_documents`, `get_meeting_recipients` | Topic suggestions for the agenda, documents of the meeting (details only, no files), recipients for agenda and minutes (needs `ausschuss.schreiben`) |
| `get_signatures`, `list_my_signatures` | Who has to sign the minutes and who has signed (with `verify` compare the checksums, never the drawing) and whether confidential items are missing; the signatures still asked of the member (always empty for assistants) |
| `update_meeting` | Change day, title, times, place, link, chair, minute taker, the details of a general meeting and, while the meeting is planned, its rules (`rules`: quorum, majority, deciding vote, chair from the offices, lines to sign). The publication date of the invitation to a general meeting is not set through MCP (it is legally relevant, a member enters it in Tutti). The dry run shows before and after (needs `ausschuss.schreiben`, for `rules` `ausschuss.vorlagen`) |
| `cancel_meeting`, `reinstate_meeting`, `save_meeting_as_template` | Cancel a meeting, plan it again, save its structure as a template (`ausschuss.vorlagen`). A dry run by default |
| `delete_meeting` | Delete a meeting with its items, decisions, tasks and documents for good (needs `ausschuss.freigeben`, not for closed minutes, and not once the minutes were closed or a decision has a number). A dry run by default that names what would go |
| `order_meeting`, `set_attendances`, `set_my_attendance` | Order of sections and items, the whole attendance list (names resolved over the line-up, the dry run names added, changed and removed people), the own answer to the invitation. A dry run by default |
| `add_meeting_section`, `delete_meeting_section` | Add a rubric to the agenda of a meeting (id or name) or remove a section (id or name, not with items). A dry run by default |
| `set_meeting_status` | Take the minutes one step: `planned`, `running`, `review` (stays a draft). Closing, signing and reopening stay locked. A dry run by default |
| `list_assemblies`, `get_assembly`, `get_assembly_preparation`, `get_assembly_invitation`, `get_elections_due` | General meetings as a member sees them, the preparation for the committee (periods, warnings, offices to elect), the invitation as data and finished text, elections due by a cut-off day |
| `list_elections`, `create_election`, `prepare_elections`, `update_election`, `delete_election` | Read, note, prepare empty rows for, change and delete election results of a general meeting. A dry run by default; a member takes a result over into the line-up |
| `get_register_info` | Are the member records on? Reports the module and the scope of the card index (`scope` = `account`: the card index belongs to the club, every group with the module on shows the same one); needs `mitglieder.lesen`, answers 404 when the module is off |
| `get_accounting_info` | Is the accounting on? Reports the module and the scope of the books (`scope` = `account`: they belong to the club and run only in the leading group) and the legal entity (`legal_entity`, #1390); needs `buchhaltung.lesen`, answers 404 when the module is off or runs in another group |
| `get_accounting_setup`, `list_accounting_tax_keys` | Setup of the accounting (#693): settings, what is still missing before booking, history of the VAT status and accounts for proposals; tax keys with the rates of a day (needs `buchhaltung.lesen`) |
| `update_accounting_settings`, `set_accounting_vat_status`, `delete_accounting_vat_status`, `set_accounting_proposal_account` | Change fiscal year, non-profit status, tax office, numbers at DATEV and the texts of the blank sheet for expenses, set the VAT status from a day on or remove an entry, choose the ledger account for proposals of other modules (needs `buchhaltung.einrichten`). Only a member changes the amount for the second approval of expense claims, in the app. A dry run by default |
| `list_accounting_ledger_accounts`, `load_accounting_chart`, `create_accounting_ledger_account`, `update_accounting_ledger_account`, `delete_accounting_ledger_account` | Read the chart of accounts, take over the excerpt of SKR 42, add, change, archive and delete ledger accounts by number or UUID (writing needs `buchhaltung.einrichten`). Writing as a dry run |
| `list_accounting_money_accounts`, `create_accounting_money_account`, `update_accounting_money_account`, `delete_accounting_money_account` | Read and maintain money accounts by name or UUID. Only a person enters the IBAN, on the page "Money accounts"; the assistant sees the hint with country and last four digits. Only a person deletes an account with an IBAN or gives it another kind than `bank`, because both remove the IBAN (`403`, also in the dry run, #1124). An account with entries is archived instead of deleted (`409`). Writing as a dry run |
| `list_accounting_cost_centers`, `create_accounting_cost_center`, `update_accounting_cost_center`, `delete_accounting_cost_center` | Read and maintain cost centers by code or UUID. Writing as a dry run |
| `list_accounting_fiscal_years`, `create_accounting_fiscal_year`, `delete_accounting_fiscal_year`, `get_accounting_opening_balances`, `set_accounting_opening_balance` | Read fiscal years by name or UUID, add them and delete those without bookings, read and set the opening balances of the money accounts. Writing as a dry run |
| `list_accounting_ledger_groups`, `create_accounting_ledger_group`, `update_accounting_ledger_group`, `delete_accounting_ledger_group` | Read and maintain account groups (#701) by name or UUID. A ledger account joins one with `ledger_group` on `update_accounting_ledger_account` (`none` takes it out). Writing as a dry run |
| `get_accounting_budget_report` | Plan and actual of a fiscal year per cost center (#701), if wanted for a period or one cost center. With `buchhaltung.budget` alone only sums of the whole year, ledger accounts and a period need `buchhaltung.lesen` |
| `get_accounting_budget`, `create_accounting_budget_line`, `update_accounting_budget_line`, `delete_accounting_budget_line`, `take_over_accounting_budget` | Read, add, change and delete the planned amounts of a fiscal year, take over the previous year (writing needs `buchhaltung.einrichten`). Writing as a dry run |
| `get_accounting_annual_report`, `get_accounting_sphere_report` | Annual report for the general assembly and income and expenses by tax area with the tax limit (#703), per fiscal year (needs `buchhaltung.lesen`). PDF, CSV and Excel are only available in the web app and the API |
| `get_accounting_overview`, `search_accounting` | Start page of the accounting with balances up to today (later entries apart), figures and everything there is to do, search over the entries, receipts and donations of all years by text, number or amount, with `~50` also roughly (#705, needs `buchhaltung.lesen`) |
| `list_accounting_entries`, `get_accounting_entry`, `get_accounting_ledger` | Entries (#694) with filters and sums, an entry by number or UUID, the ledger of a money account with the balance after every entry (needs `buchhaltung.lesen`). `list_history_events` reads the history (`accounting_entry`, `accounting_document`) |
| `create_accounting_entry`, `update_accounting_entry`, `book_accounting_entry`, `delete_accounting_entry` | Create a draft, change an entry, book or delete a draft (needs `buchhaltung.buchen`). A new one is always a draft, booking is a separate step, without a receipt with a reason. Accounts and cost centers by name, number or code. Writing as a dry run |
| `list_accounting_documents`, `get_accounting_document`, `update_accounting_document`, `delete_accounting_document` | Read receipts with their entries, change kind, date, amount and issuer, delete a receipt without a booked entry. Uploading and viewing the file only works in Tutti. Writing as a dry run |
| `list_accounting_recurring_entries`, `create_accounting_recurring_entry`, `update_accounting_recurring_entry`, `skip_accounting_recurring_date`, `delete_accounting_recurring_entry` | Recurring entries (#1004, for example rent or insurance): list them with their next date, add, change or pause them, skip a date, delete them. On the date a draft is made (changes need `buchhaltung.buchen`). Writing as a dry run |
| `get_accounting_bank_status`, `list_accounting_bank_transactions`, `get_accounting_bank_transaction`, `list_accounting_bank_imports` | Bank reconciliation (#696): open transactions and balance of every money account with what explains the difference to the books, transactions of the bank statements with suggestions, one transaction on request with everything that can be assigned, imported statements (needs `buchhaltung.lesen`). Of an IBAN only the hint is sent |
| `match_accounting_bank_transaction`, `release_accounting_bank_transaction`, `delete_accounting_bank_import` | Assign transactions to entries, release an assignment, delete a statement without assigned transactions (needs `buchhaltung.buchen`). `create_accounting_entry` with `bank_transactions` makes a draft from a transaction. Only a person in Tutti uploads the bank statement. Writing as a dry run |
| `list_accounting_bank_rules`, `create_accounting_bank_rule`, `update_accounting_bank_rule`, `delete_accounting_bank_rule`, `get_accounting_csv_mapping`, `set_accounting_csv_mapping`, `delete_accounting_csv_mapping` | Read and maintain bank rules (ledger account and cost center for an IBAN or a text) and the columns of the CSV files of a money account. Writing needs `buchhaltung.buchen`, as a dry run |
| `list_accounting_proposals`, `get_accounting_proposal` | Proposals from purchases, repairs and cash reports of all groups (#697, #698) with receipt, ledger account, cost center and the bank transaction that fits, on request with the entries one may be part of already (needs `buchhaltung.lesen`) |
| `reject_accounting_proposal`, `reopen_accounting_proposal`, `link_accounting_proposal`, `confirm_accounting_proposal`, `catch_up_accounting_proposals` | Reject a proposal with a reason, open it again, link it to an entry that is there, confirm a change after booking, catch up on the purchases of a period (needs `buchhaltung.buchen`). `create_accounting_entry` with `proposal` makes an entry from it. Writing as a dry run |
| `list_my_expenses`, `get_my_expense`, `list_my_expense_cost_centers`, `update_my_expense`, `delete_my_expense`, `get_my_payout_details`, `forget_my_payout_details` | Read own expense claims (#699) with their state, change one before it is approved, answer a question or delete the claim, see and forget the remembered bank data (needs `buchhaltung.auslagen`). Uploading the receipt and entering the IBAN only works in Tutti. Writing as a dry run |
| `list_my_expense_drafts`, `get_my_expense_draft`, `create_my_expense_draft`, `update_my_expense_draft`, `submit_my_expense_draft`, `delete_my_expense_draft` | Prepare own expense claims (#707, needs `buchhaltung.auslagen`): the assistant creates a draft, also an incomplete one, and the member adds the receipt in Tutti under "My expenses". Both can hand it in, the assistant only when the receipt is there already. The remembered bank data count. Writing as a dry run |
| `list_accounting_expenses`, `get_accounting_expense`, `list_accounting_expense_members`, `list_accounting_expense_payments` | Claims of all members by state and search text, a claim by number or UUID, members to choose from, payment files (needs `buchhaltung.lesen` or `buchhaltung.buchen`; with `buchhaltung.freigeben` only what waits for the second approval). Of an IBAN only the hint is sent |
| `update_accounting_expense`, `ask_about_accounting_expense`, `approve_accounting_expense`, `take_back_accounting_expense`, `reject_accounting_expense`, `pay_accounting_expense`, `take_accounting_expense_out` | Correct a claim, ask about it, approve it with a ledger account, take the approval back, reject it with a reason, record a transfer made by hand, take it out of the payment file (needs `buchhaltung.buchen`). Only a person in Tutti gives the second approval. Writing as a dry run |
| `create_accounting_expense_payment`, `book_accounting_expense_payment`, `cancel_accounting_expense_payment` | Put approved claims into a payment file, record it as carried out or give it up (needs `buchhaltung.buchen`). Only a person downloads the file with the bank data in Tutti and releases it at the bank. Writing as a dry run |
| `list_accounting_donors`, `list_accounting_donor_people`, `list_accounting_donations`, `get_accounting_donation`, `list_accounting_donation_entries` | Donors with their total and donations by year, state and search text (#700), people of the member records to link (also needs `mitglieder.lesen`), income a gift of money can belong to |
| `create_accounting_donor`, `update_accounting_donor`, `delete_accounting_donor` | Create a donor, change them or link them to the member records, delete one without donations (needs `buchhaltung.buchen`). Writing as a dry run |
| `create_accounting_donation`, `donate_accounting_bank_transaction`, `update_accounting_donation`, `link_accounting_donation`, `delete_accounting_donation` | Record a donation, enter a credit of the bank statement as a donation (its booking stays a draft), change it, link it to a booking, delete it as long as it is not confirmed (needs `buchhaltung.buchen`). Writing as a dry run |
| `list_accounting_donation_receipts`, `get_accounting_donation_receipt` | Donation receipts by year with number, amount and state. Only a person in Tutti issues, cancels, downloads and sends them |
| `get_accounting_donation_setup`, `update_accounting_donation_setup` | Details of the club for the receipts and what is missing, changed with `buchhaltung.einrichten`. Only a person enters the signature, who signs and the notification of the tax office. Writing as a dry run |
| `get_accounting_status` | Whether own purchases, repairs and cash reports are booked, for everybody who may edit them (`noten.schreiben`, `inventar.schreiben`, `organisation.kasse`); number and reason only with `buchhaltung.lesen` |
| `list_accounting_audits`, `get_accounting_audit`, `list_accounting_audit_entries` | Audits of the books (#704) with their state, open questions and what stands out, and the bookings of the period (needs `buchhaltung.lesen`). Audit report and receipts are only available in the web app and the API |
| `start_accounting_audit`, `draw_accounting_audit_sample`, `ask_accounting_audit_question`, `answer_accounting_audit_question` | Start an audit, draw a sample, ask a question (needs `buchhaltung.pruefen`) and answer it (needs `buchhaltung.buchen`). Writing as a dry run. Only a person in Tutti may tick off, object, close and delete |
| `get_accounting_locking`, `list_accounting_audit_log`, `check_accounting_integrity` | How far the books are locked, open months and retention periods, the audit log of the books and the check whether anything was changed (needs `buchhaltung.lesen`). Only a person in Tutti may lock, close a fiscal year or delete one after its retention period |
| `search_register_people` | Search the people of the card index (words in name, member number, city and contacts; status, area, function, instrument or custom field on a reference day). Those who left or died come only with `former=true` or a status filter, the birthday only with consent. `unguarded` lists only minors without a guardian (#1260). This and the following tools of the card index need `mitglieder.lesen`, a further right is named; only the tools for the own data do without |
| `get_register_person` | Read the master sheet of a person on a reference day (UUID, member number or name): details, contacts, consents, statuses, areas, functions, instruments, custom fields. Internal memo, open access link and fields for editors only with `mitglieder.bearbeiten`, bank data never |
| `create_register_person`, `update_register_person`, `set_register_consents` | Create a person (the same name and birth date answers `409` until `confirm_duplicate` is set), change details (contacts passed replace the whole list, `no_honours` notes "No further honours", #1410), enter consents, for example from paper (needs `mitglieder.bearbeiten`). Writing as a dry run |
| `add_register_period`, `update_register_period`, `switch_register_period`, `delete_register_period`, `bulk_register_periods` | Add, change, switch on a cut-off day and delete periods of statuses, areas, functions and instruments, give or end a status or area for up to 500 people (needs `mitglieder.bearbeiten`). The API refuses a function that gives a role with `403` and a leaving that would cut or delete later periods with `409`; the bulk change names for each person why they are skipped. Writing as a dry run. When a leaving or a death ends fees, the dry run names them already (`would_end_fees`) and their number (`would_end_fee_count`), without `mitglieder.beitraege` only the number (#1224). For a status it plays the real call through without saving, so it reports a refusal too. When a leaving is moved, changed or deleted, `kept_ended_fee_count` tells how many fees stay ended |
| `get_register_person_history`, `add_register_person_correction` | Read the history of a person and add a correction, earlier entries stay (needs `mitglieder.bearbeiten`, the person as a UUID). Writing as a dry run |
| `list_register_values`, `create_register_value`, `update_register_value`, `delete_register_value`, `reorder_register_values` | Read the value lists for statuses, areas, functions, qualifications and relations, change, archive and order them with `mitglieder.einrichten`. Deleting works only while no entry uses the value (otherwise `409`). Only a person decides which role a function gives; the group of an area takes effect on the memberships at once. Writing as a dry run |
| `list_register_user_candidates`, `link_register_user`, `unlink_register_user`, `revoke_register_access_link` | List logins without an entry in the card index (ID and name only), link a person to a login (it joins the groups of their areas) or cut the link (memberships given by hand stay), revoke an open access link (needs `mitglieder.bearbeiten`). The API refuses linking and cutting with `403` when a function of the person gives a role. `unlink_register_user` takes `wrong_link` (default `false`), only when the login never was this person: then its loans and helper cards do not count as theirs (#1152). Only a person creates an access link. Writing as a dry run |
| `check_register_person_erasure` | What deleting a person of the card index touches in other modules (#1152): open loans that block it (`blocked`), returned loans, helper cards and birthdays of the committee, and as a hint (`stays`) loans where only the name is the same, without the permission in the other module only the number (needs `mitglieder.bearbeiten` or `mitglieder.einrichten`). Changes nothing, deleting is only done in Tutti (#1078) |
| `update_my_register_entry`, `add_my_register_contact`, `update_my_register_contact`, `delete_my_register_contact` | Maintain the own address, consents and contacts with their sharing under "My data" (needs `mitglieder.selbst`), everything else is changed by whoever keeps the card index. They get a notice without the values. Only deleting is a dry run, the rest writes at once |
| `list_register_changes`, `resolve_register_change` | List the open notices "Changed data" (person, part, when and by whom, never the values) and tick them off (needs `mitglieder.bearbeiten`). Ticking off writes at once |
| `get_register_upcoming` | What is coming up: birthdays (only with consent) and anniversaries of the next days, number of honours due, proofs that end soon. Expiring SEPA mandates only with `mitglieder.beitraege`, open notices only with `mitglieder.bearbeiten`, retention periods that are over only with `mitglieder.einrichten` |
| `get_register_list`, `get_register_lineup` | One list of the card index as a table: addresses, phone (only numbers shared with the club or the association), birthdays, milestone birthdays of a year and anniversaries (only with consent), members per area or the association report (numbers only, no names), at most 1000 people. Also how many people play which instrument on a reference day. PDF and CSV only exist in Tutti |
| `list_register_own_lists`, `get_register_own_list` | The club's own lists (#1439): `list_register_own_lists` names columns, filters and what a list lacks, `get_register_own_list` opens one (name or UUID) with the people of today, at most 1000 (`mitglieder.lesen`). Contacts only when shared, date of birth and age only with consent. Also `create_register_own_list`, `update_register_own_list`, `copy_register_own_list` and `delete_register_own_list` (`mitglieder.bearbeiten`, dry run). PDF and CSV only exist in Tutti |
| `list_register_fee_kinds`, `create_register_fee_kind`, `update_register_fee_kind`, `delete_register_fee_kind`, `get_register_fee_settings`, `update_register_fee_settings` | Read the fee kinds and the creditor ID of the club and of further legal entities (`legal_entity`, #1391) and whether honorary members pay them no fee (`honorary_exempt`, #1409) (needs `mitglieder.beitraege` or `.einrichten`) and change them (needs `mitglieder.einrichten`). A fee kind somebody has can only be archived. Writing as a dry run |
| `get_register_joining_forms`, `update_register_joining_form` | Read the declaration of joining on paper (#1429) of each legal entity (needs `mitglieder.lesen`) and change its texts (needs `mitglieder.einrichten`): introduction, privacy, fee, footer and whether the page with the SEPA mandate belongs to it. `use_built_in` brings built-in texts back. The wording of the mandate is fixed, the PDF is under "Lists" in Tutti. Writing as a dry run |
| `list_register_person_fees`, `add_register_person_fee`, `update_register_person_fee`, `delete_register_person_fee` | Read and change the fees of a person, also an own amount, an exemption and who pays the family fee (needs `mitglieder.beitraege`). Writing as a dry run |
| `get_register_person_bank`, `update_register_person_bank`, `update_register_person_mandate` | Read and change the payment method, BIC, account holder and SEPA mandate of a person, also the mandate for a further legal entity like the friends' association (#1391, needs `mitglieder.beitraege`). The IBAN comes only shortened, only a person enters it or deletes bank data. Every look is in the access log. Writing as a dry run |
| `get_register_bank_log` | Access log of the bank data: who looked at, changed or deleted which and when, never a value (needs `mitglieder.protokoll`) |
| `list_register_honours`, `create_register_honour`, `create_default_register_honours`, `update_register_honour`, `delete_register_honour`, `reorder_register_honours` | Read the catalogue of honours with rule, years and the functions that count together, add honours (also the usual steps at once, the dry run names the missing ones), change, archive and order them with `mitglieder.einrichten`. An honour somebody holds cannot be deleted (`409`). Writing as a dry run |
| `get_register_honour_settings`, `update_register_honour_settings` | Read the rules for all honours and change them with `mitglieder.einrichten`: whether an active honour replaces supporting steps and whether honorary members get no further honours of the club. Awarded and planned honours stay. Writing as a dry run |
| `list_register_person_honours`, `add_register_person_honour`, `update_register_person_honour`, `delete_register_person_honour`, `delete_register_certificate` | Read the honours of a person, plan them, enter them as awarded, change and delete them with `mitglieder.bearbeiten`, remove the certificate. Showing and uploading a certificate is not possible. Writing as a dry run |
| `list_due_register_honours`, `plan_register_honours`, `award_register_honours`, `unplan_register_honours` | Who reaches an honour in a year (reference day December 31; `incomplete` when the start of a period is missing), plan, award and take out several at once with `mitglieder.bearbeiten`. If one entry does not fit, nothing changes. Writing as a dry run |
| `list_open_honorary_members`, `enter_honorary_status` | Who has the honorary membership as an honour and not as a status yet, and entering the status after the decision (needs `mitglieder.bearbeiten`): a supporting status ends the day before, an active one runs on unless told otherwise. Writing as a dry run |
| `submit_register_honours_topic` | Note the honours of a year as a topic for the committee (also needs `ausschuss.schreiben`). The topic is always open, only a person creates a confidential one; every call makes a new one. Writing as a dry run |
| `list_register_qualifications`, `list_register_person_qualifications`, `add_register_person_qualification`, `update_register_person_qualification`, `delete_register_person_qualification`, `delete_register_qualification_proof` | Read the qualifications of the club (also only those ending in the next 60 days) or of a person, enter, change and delete them with `mitglieder.bearbeiten`, remove the proof. Showing and uploading a proof is not possible, for the extended certificate of good conduct only the day it was inspected is kept. Writing as a dry run |
| `get_register_teacher`, `update_register_teacher`, `delete_register_teacher` | Read the teacher data of a person, change and remove them with `mitglieder.bearbeiten`. Only whoever also holds `mitglieder.beitraege` sees and changes the hourly rate, and removes teacher data with an hourly rate. Writing as a dry run |
| `list_register_fields` | Reads the custom fields of the master sheet (#716): name, kind, options, visibility and number of values; fields for editors only are listed only with `mitglieder.bearbeiten`. Also `create_register_field`, `update_register_field`, `delete_register_field`, `reorder_register_fields` (`mitglieder.einrichten`, dry run), `set_register_field_values` (sets the values of a person, `mitglieder.bearbeiten`, dry run), `delete_register_person_photo` (`mitglieder.bearbeiten`, dry run) and `delete_my_register_photo` (`mitglieder.selbst`, dry run); showing and uploading a photo is not possible (binary answer, upload) |
| `list_register_relations` | Reads the relations of a person (#716): name of the other person, what they are to this person, whether they are external or guardian. Also `add_register_relation` (to a person of the card index or to a new external person with the status "Extern", `mitglieder.bearbeiten`, dry run), `remove_register_relation` (`mitglieder.bearbeiten`, dry run) and `list_my_register_people` (the entries you maintain under "My data", your own and minor children); the "my entry" tools take the parameter `person` for them. `get_my_register_entry` also names your own bank data, the IBAN only shortened, never for the entry of a minor (#1240) |
| `list_register_fee_runs`, `get_register_fee_run`, `create_register_fee_run`, `update_register_fee_run`, `delete_register_fee_run`, `exclude_from_register_fee_run` | Read fee runs (#720), look at a draft with its preview, prepare, change and delete one, and leave out single payers (needs `mitglieder.beitraege`). Only a person in Tutti closes a run, takes one back and downloads the file for the bank. Writing as a dry run |
| `list_register_fee_charges`, `list_register_fee_bank_matches`, `record_register_fee_payment`, `undo_register_fee_payment`, `waive_register_fee_charge`, `undo_register_fee_waiver`, `update_register_fee_charge`, `return_register_fee_debit`, `get_register_person_fee_account` | Open, paid and waived fees (#720), only those of one legal entity if you like, credits of the bank statements that fit (also needs the right to read the accounting), record and take back payments, waive an open fee with a reason and take the waiver back (#1225), choose whether the next run collects, record returned debits, fee account of a person (needs `mitglieder.beitraege`). Writing as a dry run, an IBAN is never sent |
| `get_register_privacy`, `set_register_privacy` | Reads the retention periods of the card index (#724), whose period is over (`due`) and who left on an unknown day (`left_on_unknown`, #1256), and changes the periods (needs `mitglieder.einrichten`, writing as a dry run). An assistant cannot erase anybody |
| `list_accounts`, `get_account_stats` | Accounts the member owns, with groups and counters against the limits, and the statistics of all groups of an account with the history of the last 90 days (owners only) |
| `list_accounting_books` | Legal entities of an account with books of their own (club, friends' association, #1390), their groups and the leading group (owners only). The accounting tools always work in the books of the group they name. Creating, renaming, deleting and assigning is done by a person in Tutti |
| `list_account_exports`, `start_account_export` | List the exports of an account, or start an export in the background, a dry run by default, `409` while an export runs. The owner downloads the ZIP file in Tutti, not through MCP |
| `list_instruments`, `add_instrument`, `update_instrument`, `move_instrument`, `order_instruments`, `add_instrument_synonym`, `delete_instrument_synonym` | Read the group's shared instrument list (register, synonyms of the account and standard synonyms) and maintain it (#920): add an instrument, change the register, move it, set the order, add and delete synonyms of the own account. Needs `noten.schreiben`; for reading, `inventar.schreiben` with the inventory is enough as well (#1398). Only groups of an installation with a single account change the list itself (`403` otherwise); renaming and deleting instruments stays with the app admin in Tutti. No tool deletes standard synonyms |
| `list_members`, `list_roles`, `list_permissions`, `list_role_log` | Members with their roles, roles with permissions and number of holders, the permissions that can be granted and the change log, read only (needs the right to manage roles). Only a person changes roles and rights in Tutti, the API refuses every change through MCP with `403` (#865). So does taking in and removing members, giving and taking single roles and leaving the group (#919): there are no tools for them |
| `get_my_start_page`, `set_start_page_preferences`, `reset_start_page_preferences` | The start page "For me" of a group with the member's own open things, order and hide its blocks or reset them, a dry run by default |
| `get_overview`, `set_overview_preferences`, `reset_overview_preferences` | Tiles of a group: every page the member may open, set or reset the own order and hidden tiles (for the apps), a dry run by default |
| `list_my_tasks` | The own open tasks from all modules of a group, by due day |
| `get_my_calendar`, `set_calendar_kinds`, `delete_my_calendar`, `delete_my_avatar` | State of the calendar link (never the link itself), change the chosen entries (tasks, shifts and event days of the organisation, tasks, general meetings, meetings and accepted dates of the committee), delete the link, remove the own profile picture, a dry run by default. The member makes the secret link in Tutti, it never goes to an assistant |
| `get_my_settings`, `update_my_settings`, `set_my_start_group`, `list_my_instruments`, `add_my_instrument`, `remove_my_instrument`, `set_my_score_columns`, `set_my_folder_recordings` | Personal settings of the member: accent color, color mode and language of the web pages, start group, own instruments (with the list to choose from, no right for the score archive needed), columns of the sheet music overview and recordings in "My folder", a dry run by default |
| `set_module_order`, `reset_module_order`, `get_usage` | Set or reset the order of the modules of a group (a dry run by default) and read the counters of the account against the limits (needs `gruppe.verwalten`) |
| `get_group_settings`, `update_group_settings`, `set_group_slug`, `set_group_modules`, `delete_group_logo`, `delete_group_heading_font` | Read and change the settings of the group as under Administration → General (#918): name and print design, short name (the old address keeps redirecting, then pass the new `slug` as `group`), switch modules on and off (a person switches bookkeeping on for the first time, #1078), remove logo and heading font. Changes are a dry run by default, writing happens with `dry_run=false` (needs `gruppe.verwalten`). Only Tutti itself can upload a logo or a heading font |
| `get_statistics` | Statistics of a group (needs `gruppe.verwalten` or a write right in a module that is switched on, then returns only the figures of those modules) |
| `describe_api` | Routes of the API below a group. Without a search text one line per route (method, path, summary), with a text also the parameters and the JSON schema. When the text matches too much, only the lines come back, then search with a longer part of the path |
| `call_api` | Call any JSON route below a group, the way to everything that has no tool of its own |

### Researching details

Tutti itself does not go on the internet. The assistant does the research with its own web search (for example Claude Code or claude.ai), Tutti provides reading, entering, and a guide:

- The prompt `research_score_set` (arguments `score_set`: UUID or title, optional `group`) gives the assistant the steps: read the set of sheet music, search with title, composer, and arranger (publisher page of the edition for duration, difficulty, and genre, GEMA repertoire search for the work number, recordings only as a last hint for the duration), show findings with sources as a table, enter them with `update_score_set` after confirmation. In Claude Code it is called `/mcp__<server>__research_score_set`.
- Clients without prompts (for example behind a gateway) find the same guide in the description of `update_score_set`, a request like "Research duration and GEMA number of …" is then enough.

The assistant should not guess: If the sources do not clearly match the edition, it leaves the field empty. An edit can still be wrong, the set of sheet music's log shows every change under the member's name.

### Planning events

Planning is also done by the assistant, Tutti provides reading, entering, and a guide (#455):

- The prompt `plan_event` (arguments `source`: name of a template, minutes, or description of the event, optional `group` and `project`) gives the steps: read the project with `get_project` so that nothing is entered twice, turn the text into tasks with person, due date, and work package without inventing people or days, show the dry run of `create_tasks` (or `plan_from_template`) as a table and enter with `dry_run=false` only after confirmation. Clients without prompts find the same guide in the description of `create_tasks`.
- Tools with many changes (`create_tasks`, `plan_from_template`) run as a dry run by default, individual changes (`update_task`, `check_items`) write immediately (decision of December 5, 2026).
- Even the dry run of `create_tasks` checks the rules of a task (times on a 15-minute grid, a time needs its day, due date not before the start) and names errors under `errors`. With an error or an open question, nothing is written, not even with `dry_run=false`.
- Partly written: With `dry_run=false`, `create_tasks` first creates the new work packages, then the tasks one by one. If Tutti rejects one of them along the way, the previous ones stay. The response names the created packages (`packages_created`), the created tasks (`tasks`), and the rejected ones with reason (`failed`); `written` is `true` as soon as something was written. The assistant then sends only the rejected ones again.
- Responsible people by name: If a name matches exactly one member (whole name, otherwise each word of the name as a word in the member's name, ignoring case and accents), it becomes that membership. If none matches, the name stays as free text. If several match, the tool writes nothing and answers with a question (`question`, `ambiguous` with the matching members); the assistant then calls it again with `assignee_membership_id`. The tool reads the members through `GET …/organisation/members`.
- Shift plan and helpers (#588): `create_shifts`, `create_helpers`, `assign_helpers`, and `create_checklist` follow the same rules as `create_tasks`: a dry run by default, errors already there under `errors`, with an error or a question nothing is written, when writing one by one with `failed` for rejected entries. `create_shifts` checks times on a 15-minute grid, an end or "until close" (`until_close`), start not equal to end, 1 to 99 places, and shifts the plan already has or that are in the list twice; an end before the start lies on the next day. It creates missing days as event days, setup and teardown days are given under `days` with their kind. `assign_helpers` picks a shift by `shift_id` or by day, area, and start. It looks people up by name in the helper card index like members in `create_tasks`; if several or none match, it writes nothing and asks back (`ambiguous`, `unknown`), missing people are added first with `create_helpers`. Overlapping shifts of a person are allowed as in the app and only listed as a warning under `overlaps`. Shifts of the same person at the same time in other open projects of the group are named under `overlaps_elsewhere`, after writing (#1182) and already in the dry run (#1257), both times in the same form and only as a hint. Each entry names the person with `person_id` and `name`. Without `organisation.helfer` the dry run does not know the name of a person who is not in the plan yet: then `name` holds their id as well, after writing the name. If the other projects cannot be read at the moment, `notes` says so. Without the needed permission the dry run is already refused with `403`.
- A fête that comes back every year is planned like this: enter the shift plan and checklists once, save the project as a template in the app ("Save as template" or `POST …/projects/<id>/template` through `call_api`), plan next year with `plan_from_template`, and fill the places with `assign_helpers`.
- Feedback after the fête (#620): `add_feedback` notes points in the name of the member, `evaluate_feedback` sets the status and merges duplicates, `apply_feedback_to_template` carries entries with status `adopt` into the template so next year's project has them. All three are a dry run by default. `add_feedback` derives a `client_id` per point from member, project and text, so a repeated call creates nothing twice. Work packages, checklists and tasks of the template are given to `apply_feedback_to_template` by name (`package`, `checklist`, `task`; the short keys `p1`, `c1`, `t1` work too); the tool reads the template for this (needs `organisation.vorlagen`, also for the preview) and reports unknown or ambiguous names together with the existing ones; without them a task without a work package is created, or a new checklist with `checklist_name`.
- "My tasks" is read by `get_my_organisation_tasks`; `set_my_task_status`, `add_my_task_note` and `check_my_checklist_item` change the own tasks and items with the permission `organisation.eigene`. All writing tools of this section except `update_task`, `check_items` and `update_checklist_item` are a dry run by default; `update_task` with `status=done` uses the route that ticks a task off. A dry run checks the permission like the real call (403 without `organisation.schreiben`, `organisation.helfer` for contacts). The three tools for own tasks and items call the API directly and work for every assigned task, also one finished more than 14 days ago; their dry run reports an id not listed in "My tasks" under `hint`, the API decides on the real call (409 for dropped tasks and closed projects).

`call_api` reaches new routes of the API without any further change. Files are not transferred: Uploads are not possible, downloads deliver no file.

### Committee and the "Confidential" switch

The assistant reads the meetings, minutes, decisions and tasks of the committee (#602) with the rights of the member: `list_meetings`, `get_meeting`, `search_minutes`, `list_committee_tasks` and `list_decisions` need `ausschuss.lesen`; if the module is switched off they answer `404` and name the committee. The answers are short and carry the ids for the next call; a note in a list is cut short, `get_meeting` returns the full text.

- **An assistant never gets confidential items.** An item or topic with the "Confidential" switch (hint at the switch: "Only for authorised people, not for AI assistants") stays hidden from the assistant, with its decisions, tasks, documents, search hits, history entries and counts, **even if the member holds `ausschuss.vertraulich`**. The only exception: `get_signatures` says with `confidential_left_out` that confidential items are missing from closed minutes, never how many or which, so that nobody signs what the assistant takes for complete (#1360). Reason: what the MCP server delivers goes to the provider of the AI model.
- **The API decides, not the tool.** The MCP server calls the API inside the same process with a mark "call through the assistant" that only it sets (no header and no parameter from outside, no environment variable). The permission `ausschuss.vertraulich` is then missing in that request, and every place that asks for it answers as for a member without the right: lists and counts leave confidential entries out, an item, topic, decision or document with its id answers `404`, the PDF "with confidential items" answers `403`. This holds for all tools and for `call_api` alike.
- **Creating:** A topic or item with `confidential=true` cannot be created or set through the assistant (`403`), because the assistant could neither read nor change it afterwards. Use the app for that.
- **"For me":** Own tasks of confidential items, which the member sees in the app as the responsible person, are not delivered to the assistant either.
- The same member sees everything their rights allow in the app and in the API without the assistant.

The tool resolves names over the line-up of the committee (page "Line-up"): the whole name, otherwise every word of the name, and the nickname and the function as a whole name ("Toni", "Kassier"), ignoring case and accents. Exactly one match is that person (with their seats), none keeps the name as free text, several make the tool answer with a question (`question`, `ambiguous`) instead of guessing. For the people responsible in the organisation the same rules for matches and the question apply, only over the members of the group and without nickname and function, which do not exist there.

**Writing (#602, part 2).** `plan_meeting`, `write_minutes`, `add_topic` and `update_committee_task` need `ausschuss.schreiben` and go through the API with the rights of the member like every tool; changes appear under their name in the history of the meeting.

- **Dry run by default.** `plan_meeting` and `write_minutes` write only with `dry_run=false`. The dry run shows what would be created or changed (for `plan_meeting` template, topics, items taken over and the open tasks of the last meeting, for `write_minutes` the results, decisions and tasks per item with the people resolved), names what is skipped with the reason and each error per entry. With an error or a question nothing is written. `add_topic` and `update_committee_task` write at once.
- **`write_minutes` is careful.** The assistant names items by their number (as in `get_meeting`) or id. Closed minutes (status `signing` or `final`) and cancelled meetings are refused with a clear message. An item that has a result already stays as it is and appears under `skipped`, unless `overwrite=true` (for all) or `overwrite` on the entry replaces it; a decision or task with the same text at the same item is not created twice, so a second call with the same input is harmless. Results are written with the `version` of the item: if somebody changed the item meanwhile, the entry is in `failed` with `conflict: true` and the others are still written.
- **People** are resolved by `write_minutes` (tasks: `people`, a trailing `?` for "not settled yet") over the line-up like `list_committee_tasks`. If a name fits several people ("Max"), the tool writes nothing and asks back (`question`, `ambiguous`); the assistant calls it again with `membership_ids`. `plan_meeting` resolves `chair` and `minutes_by` the same way; the question names the argument with which the assistant picks the membership (`chair_membership_id` or `minutes_by_membership_id`). The answer of `plan_meeting` always ends with the same sentence about confidential items, whether there are any or not.
- **Never close, never send.** An assistant does not close, sign or reopen minutes (`POST …/meetings/<id>/status` with `final` or `signing`, or from a closed state) and sends nothing to the committee (`POST …/meetings/<id>/send`): the API answers every call through the assistant with `403` and a message that this is to be done in Tutti itself, through `call_api` as well. A member checks what the assistant prepared before it is closed or leaves the house (decision on #602).
- **Never confidential.** `add_topic` does not submit a confidential topic (`403`, with a hint to the app).
- **Statute and rules (#858).** The tools `list_bylaws` to `diff_bylaw_versions` go through the API with the rights of the member (reading: `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`, drafts and writing: `ausschuss.vorlagen`, else `403`). The writing tools are a dry run by default. Adopting, putting in force and taking over a change of the statute from a decision are not possible through the assistant (the API answers `403`); a member does that in Tutti. Deleting is done by `delete_bylaw` and `delete_bylaw_version` (only without an adopted version or for a draft, dry run by default).
- **Meetings, elections and signatures (#864).** The tools `get_minutes` to `delete_election` go through the API with the rights of the member. The assistant may write and edit minutes as long as they are a draft (decision of 14.12.2026); every tool that writes, deleting too, is a dry run by default. Closing, signing and reopening stay locked (`set_meeting_status` only takes `planned`, `running` and `review`, the API answers `403` for closed minutes), as do taking over an election result and sending to the committee. Files (uploading documents, PDFs) have no tool.
- **Prompts** give the steps: `prepare_meeting` (arguments `day`, `group`): read the last meeting and the open tasks, show `plan_meeting` as a dry run, settle topics and items to take over with the member, plan with `dry_run=false` only after asking. `write_minutes` (arguments `notes`, optional `meeting`, `group`): turn notes into results, decisions and tasks with people and due days without inventing anything, show the dry run as a table, enter only after asking and say that closing is done by a member in Tutti. Clients without prompts find the same steps in the descriptions of the tools.
- **Importing old minutes (#603).** `plan_meeting` with `imported=true` creates an imported meeting that starts as a “Draft” (status `review`) and can be written at once: the day lies in the past (with `imported` a future day is an error; without `imported` the dry run for a past day gives the hint to set `imported=true` for an old minute), the sections come from the template (default template or `template`), topic suggestions and open items of the last meeting are not taken, nobody is invited, the title is required. In an imported meeting `write_minutes` first creates the items with `new_items` (each `section`, `title`, optional `preparation`; an item the section has already is listed under `skipped` in the dry run); results, decisions and tasks name them by their exact title. Tasks of an imported meeting are created as done, never count as open and trigger no mail; `get_meeting` and `list_meetings` show `imported`. Both tools are a dry run by default, and every answer ends by saying that a member presses “Finish import” in Tutti and attaches the original PDF: the assistant uploads no files and never closes (`import-close` answers `403` through the assistant).
- **Prompt `import_minutes`** (arguments `source`, optional `group`): read the Word file, recognise confidential content (personnel matters, details about children) and then stop and recommend the simple way without an assistant, show `plan_meeting(imported=true)` as a dry run, create only after asking, show `write_minutes` as a dry run and enter only after asking. Invent nothing, keep the wording, leave anything unclear under “Result” instead of guessing tasks or decisions, name people only when clear, do not guess dates without a year. Decisions of #603: minutes from 2026 on are imported completely, older ones only as a PDF on the simple way; minutes with confidential content are looked through first and, when in doubt, imported without an assistant, the PDF as a confidential document.
- The rights in `list_groups` (from `GET /me` of the server) do not name `ausschuss.vertraulich`, even if the member holds it.

### Accounting: prepare yes, commit no

In the accounting (#707) the assistant reads everything the member may read and prepares: bookings as drafts, the assignment of bank transactions, suggestions, cost centers, expense claims. It works in the group that leads the accounting, with the permissions of the member. So an auditor only reads through the assistant as well.

- **Dry run by default.** Every writing tool first shows what it would create and writes only with `dry_run=false`.
- **Only a draft is ever booked.** New bookings, also the one of a donation, are made as drafts. Only `book_accounting_entry` books one, and only when the member wants it.
- **Only in Tutti itself:** reversing a booking, locking, closing a fiscal year or deleting one after its retention period, issuing, cancelling and sending donation receipts, the second approval of an expense claim, the payment file for the bank, ticking off and closing an audit, and confirming a cash register. The API refuses this with `403` for every call through the assistant, also through `call_api`.
- **No files.** Receipts, reports as PDF, Excel or CSV and bank statements can neither be downloaded nor uploaded through the assistant.
- **Expense claims:** the assistant creates a draft, the member adds the receipt in Tutti. Without a receipt nothing is handed in.
- **Bank data:** the assistant only gets a shortened IBAN. Where the money of an expense claim goes and which IBAN a money account has is entered by a person in Tutti, the assistant cannot change it.

## Examples

### Claude in the browser and as a desktop app

Every member connects their assistant themselves: *Settings → Connectors → Add custom connector*, as URL the address of the server (`https://noten.example.org/mcp`), under the advanced settings the client ID of `Tutti MCP`, leave the client secret empty. Claude opens the provider's sign-in and then reports the tools. The app admins pass on the client ID, it is not a secret. Disconnect: remove the connector in Claude.

### Claude Code

```bash
claude mcp add --transport http tutti https://noten.example.org/mcp
```

Then call `/mcp` in Claude Code and start the sign-in at `tutti`, the browser opens the provider's sign-in. If the provider cannot register clients itself (PocketID, Entra ID), Claude Code gets the MCP client's client ID and, with PocketID, a fixed port for the redirect, which is registered at the provider as `http://localhost:<port>/callback`: `claude mcp add --transport http tutti <adresse> --client-id <client-id> --callback-port <port>` (the options depend on the version, `claude mcp add --help`). The assistant starts with `list_groups`.

### Gateway (example with LiteLLM)

An MCP gateway bundles several MCP servers for many users. With Tutti it must pass through OAuth per user: Everyone signs in once through the gateway at the installation's provider, the gateway stores their token and sends it along with every call. There is no fixed token in the gateway. A gateway that knows only fixed tokens cannot connect Tutti.

Tested with LiteLLM and PocketID (December 2026, *MCP Servers* interface). The values in the table are those for PocketID, for other providers the notes in [Providers](#providers) apply:

1. Create a public client for the MCP server at the provider (PKCE, no secret). The redirect is named by the gateway, with LiteLLM `<PROXY_BASE_URL>/callback`. The client ID goes in `MCP_OIDC_AUDIENCE`.
2. Enter the server in the gateway:

   | Field in LiteLLM | Value |
   |---|---|
   | Transport | Streamable HTTP |
   | MCP Server URL | Address of the server, for example `http://mcp:8000/mcp` if the gateway runs in the same internal network (the same address is then in `MCP_PUBLIC_URL`), otherwise `https://noten.example.org/mcp` |
   | Authentication | `OAuth` |
   | OAuth Flow Type | `Interactive (PKCE)` |
   | Client ID | the client ID from step 1 |
   | Client Secret | empty |
   | Scopes | those from `MCP_OIDC_SCOPES` (empty: `OIDC_SCOPES`), with PocketID `openid`, `profile`, `email`, `groups` (`groups` if admin groups or `OIDC_REQUIRED_GROUPS` apply). `offline_access` only for providers that issue refresh tokens only with it (such as Entra, there together with the scope of the own API); PocketID always issues them |
   | Resource Indicator | empty, then with PocketID the token carries the client ID as audience. With a value here the same applies as for direct clients (API at the provider, see [PocketID](#pocketid)), this is not tested with LiteLLM |
   | Token Header | `Authorization` |
   | Issuer, Authorization URL, Token URL | from the provider's discovery (`/.well-known/openid-configuration`: `issuer`, `authorization_endpoint`, `token_endpoint`), with Authentik those of the application from `MCP_OIDC_ISSUER` |

3. In the gateway, sign in at the server and call `list_groups` (with LiteLLM under *MCP Servers* → *Tools* without parameters, or in the chat of a connected client with the server name in front, for example `Tutti-list_groups`). `member` names your own account.

LiteLLM's health check calls the server without a user token and gets 401. That is how it is with OAuth per user and not an error.

For members, the profile page shows the way through the gateway if the app gets `MCP_GATEWAY_URL` with the address of the server in the gateway (with LiteLLM `<PROXY_BASE_URL>/<server name>/mcp`), plus `MCP_ASSISTANTS` with the approved assistants. It then names this address instead of `MCP_PUBLIC_URL`, no client ID (the gateway holds it), and the note that sign-in runs through the gateway. How an assistant signs in at the gateway (for example whether it demands a key of its own) depends on its setup; the operator says that, not the profile page.

## Troubleshooting

Without an account, check whether the server answers correctly from outside:

```bash
# Metadata: lists the server address, provider, and scopes
curl -s https://noten.example.org/.well-known/oauth-protected-resource/mcp
# Only Entra ID: metadata of the sign-in, token_endpoint is <address of the server>/token
curl -s https://noten.example.org/.well-known/oauth-authorization-server/mcp
# Without a token: 401 with WWW-Authenticate: Bearer resource_metadata="…"
curl -si -X POST https://noten.example.org/mcp
```

With PocketID, sign-in can also be checked in advance. A correctly set up API answers with `302` to `/interaction`, a missing one with `error=invalid_request`:

```bash
curl -sD - -o /dev/null "https://id.example.org/authorize?response_type=code&client_id=<client-id>&redirect_uri=https%3A%2F%2Fclaude.ai%2Fapi%2Fmcp%2Fauth_callback&code_challenge=x&code_challenge_method=S256&state=t&scope=openid+access&resource=https%3A%2F%2Fnoten.example.org%2Fmcp"
```

| Symptom | Cause |
|---|---|
| PocketID: "The 'resource' or 'scope' parameter is invalid" | The API with the server's address is missing or not shared with the client ([PocketID](#pocketid), steps 2 and 3) |
| Entra: `AADSTS9010010` | The application ID URI is not exactly the server's address ([Entra ID](#microsoft-entra-id), step 2) |
| Entra: new sign-in after about an hour, the sign-in log (*Non-interactive user sign-ins*) shows `90009` | The connector dates from before the update, or the proxy does not forward `/.well-known/oauth-authorization-server` ([Renewing the sign-in](#renewing-the-sign-in-with-entra-id)) |
| Sign-in works, then `401` with `error="invalid_token"` | The token's `aud` does not match `MCP_OIDC_AUDIENCE` (for example the client ID instead of the resource or vice versa), the issuer does not match (with Entra v1 tokens, step 4 missing), or the member is in none of the groups from `OIDC_REQUIRED_GROUPS` |
| The assistant does not find the sign-in | The proxy replaces the `401` response with its own error page, `WWW-Authenticate` is missing |
| The container does not start, exit code `78` | A variable is missing or does not fit the provider, the log names it |
| The assistant does not work as app admin, the browser is fine | The group or app role from `OIDC_ADMIN_GROUPS` is missing in the token or at userinfo; with PocketID and gateways request the scope `groups`, with Entra assign the role to `Tutti MCP` |
| `503` with `Retry-After` on `/mcp`, answer "The MCP server is restarting" | The container of the MCP server is not running right now, and meanwhile the proxy passes the request to the app, which answers in its place (for example Traefik with labels on the container). With fixed forwarding or its own host, the proxy reports the error instead, usually `502`. After an update this takes up to a minute. If it happens without an update, look into the log of the container and check its memory limit: the server needs about 440 MB when idle, 1 GB is adequate |
| "Tutti hat nicht innerhalb von … Sekunden geantwortet" (Tutti did not answer in time) | A database query took longer than 110 seconds and was ended, or the whole request took longer than 120 seconds. After a change, first check whether it was saved |

## Security and limits

- The server accepts only access tokens of the provider with its own audience, not even demo tokens with `DEMO_MODE`. There is no token that the operator distributes or rotates, and no permissions from the environment.
- Run the server only behind TLS, otherwise the token is readable on the network. The exception is a gateway that reaches it through an internal network in which only your own services are attached.
- Most writing tools first only show what would change (`dry_run=true`, the default) and save with `dry_run=false`. Tools without `dry_run` write immediately. Everything appears in the log under the name of the member who is signed in.
- Deleting: tools that delete (items, categories, stocktakings, grants, attachments, maintenance entries, reservations of an item) only name in the dry run what would go; it is deleted by the second call with `dry_run=false`. Tools that delete, book or write off for good, finish a stocktaking, retire items, draw an audit sample or replace a setlist link are marked as destructive (`destructiveHint`), so an assistant can ask first (#1080).
- Not possible: uploading or downloading files, accounts and routes outside a group.
