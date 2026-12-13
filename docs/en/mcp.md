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

   So that members can connect themselves, also set `MCP_OIDC_CLIENT_ID` and `MCP_ASSISTANTS`, see [Connecting members](#connecting-members). These two and `MCP_PUBLIC_URL` are also read by the app.

3. Start the service through the `mcp` profile:

   ```bash
   docker compose --profile mcp up -d
   ```

4. Put a reverse proxy with TLS in front (exception: a gateway in the internal network, see [Gateway](#gateway-example-with-litellm)). The container listens on port `8000` and publishes no port. Without `MCP_PUBLIC_URL`, `<BASE_URL>/mcp` applies, and the proxy then forwards these paths on the app's host to the `mcp` container:

   | Path | Purpose |
   |---|---|
   | `/mcp` | MCP over Streamable HTTP (stateless, responses as JSON), requires `Authorization: Bearer <access-token>` |
   | `/.well-known/oauth-protected-resource/mcp` | Metadata per RFC 9728 without a token: address of the server, provider, scopes. Clients find the way to sign-in from it |
   | `/health` | Health check without a token, checks the database (`200`, otherwise `503`) |

   If the server runs on its own host or path or clients reach it only through a gateway, the address under which they call it goes in `MCP_PUBLIC_URL`. The path of the metadata follows it (`https://mcp.example.org/mcp` → `https://mcp.example.org/.well-known/oauth-protected-resource/mcp`).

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
- Routes outside a group (accounts, short links) are closed, `list_groups` reads only the member's own groups.

Which role needs what is in [Roles and permissions](rollen-und-rechte.md). For the Organization tools (#455): Reading (`list_projects`, `get_project`, `list_open_tasks`) is allowed with `organisation.lesen`, including for ordinary members; `create_tasks`, `update_task`, and `check_items` need `organisation.schreiben`, `plan_from_template` additionally `organisation.vorlagen`. `create_checklist` and `update_checklist_item` need `organisation.schreiben`. `get_shift_plan` reads the shift plan with `organisation.lesen` (names only, no phone numbers); `create_shifts` and `assign_helpers` need `organisation.schichten`, `create_helpers` and names in `assign_helpers` (the card index is read) `organisation.helfer` (#588). Noting feedback (#620) and reading one's own entries (`add_feedback`, `get_feedback`) is allowed with `organisation.lesen` or, with `organisation.eigene`, when assigned in the project; all entries are seen and evaluated (`evaluate_feedback`, preview of `apply_feedback_to_template`) with `organisation.feedback` or as project lead, and only `organisation.vorlagen` additionally changes the template. The default roles "Organization" and "Board" have all of these. Without the permission, the API answers `403`, also for the dry run, if the module is turned off, `404`. For the committee, `ausschuss.lesen` applies and the tools for planning and writing need `ausschuss.schreiben`; an assistant never gets confidential items, even with `ausschuss.vertraulich` (see [Committee and the "Confidential" switch](#committee-and-the-confidential-switch)).

Permissions come from the app's database. A permission withdrawn in the app takes effect on the next call, an admission withdrawn at the provider (`OIDC_REQUIRED_GROUPS`) at the latest when the access token expires. Whoever signs in through an assistant for the first time is created as at first login, without a group.

Service users of earlier versions (`oidc_subject` `mcp:<name>`) stay in the database so that older log entries keep their name. New ones are no longer created, and a login with such a subject continues to be rejected.

## Tools

Where a tool expects a `group`, it may be omitted if the member has exactly one group.

| Tool | Purpose |
|---|---|
| `list_groups` | The member's name and their groups with roles (`role_names`), turned-on modules, and permissions, the entry point |
| `search_score_sets` | Search sets of sheet music (typo-tolerant) |
| `get_score_set` | One set of sheet music with parts, comments, instrumentation, loan, and the links to publisher page and recording |
| `update_score_set` | Enter or correct the details of a set of sheet music: title, composer, arranger, publisher, genre, GEMA work number, duration, tempo, time signature, key, difficulty, tags, archive number, storage location, publisher page, recording (links with `http` or `https`). Only passed fields change, empty text deletes. The work details apply to all sets of sheet music of the same piece in the account (archive number, storage location, and the links only for this set), purchase data stays unchanged (needs `noten.schreiben`) |
| `list_setlists` | Setlists of a group |
| `get_setlist` | One setlist with its pieces |
| `set_setlist_recordings` | Set, change or delete the own recordings of a setlist (e.g. the concert video, each a web address with `http` or `https` and an optional label, at most 10). Replaces the whole list through the narrow endpoint `PUT …/recordings` (overwrites no details), also works for a played setlist, not for a folder; `get_setlist` shows them (needs `noten.schreiben`) |
| `list_loans` | Open (or returned) loans of sets of sheet music and inventory |
| `lend` | Lend a set of sheet music or inventory item |
| `extend_loan` | Change the return date of an open loan |
| `return_loan` | Take back a loan |
| `search_inventory` | Search the inventory, including shared items of other groups |
| `get_inventory_item` | One item with condition, loan, next inspection, and parts of a set |
| `list_maintenance` | Due and overdue inspections, items in repair, costs of the year |
| `record_maintenance` | Enter maintenance, repair, or inspection |
| `update_maintenance` | Change a maintenance entry, for example complete a repair |
| `list_projects` | Projects and events of the Organization with status, event days, progress, and next milestone (search, kind, status) |
| `get_project` | One project in compact form: work packages with their tasks, tasks without a package, milestones, checklists with items and status |
| `list_open_tasks` | Open tasks of all running projects, filter by responsible person (part of the name, membership, or `-` for nobody), project, and "overdue" |
| `create_tasks` | Enter several tasks at once into a project, for example from minutes; missing work packages are created. A dry run (`dry_run`) by default, writing happens only with `dry_run=false` (needs `organisation.schreiben`) |
| `update_task` | Change a task directly: status (check off with `done`), responsible people, days, title, description, priority, note (needs `organisation.schreiben`) |
| `check_items` | Check off checklist items directly or remove the check (needs `organisation.schreiben`) |
| `plan_from_template` | Plan a project from a template onto an anchor day, people from the template's last project or as specified. The template's shift plan (without people), checklists and bring list come along, the preview counts them under `parts`. A preview by default, creation happens only with `dry_run=false` (needs `organisation.vorlagen` and `organisation.schreiben`) |
| `create_checklist` | Enter a checklist with its items (time, responsible people by name) into a project, for example one sheet of last year's checklist; if the project already has a list of this name, the items go to its end. A dry run by default (needs `organisation.schreiben`) |
| `update_checklist_item` | Change a checklist item directly: title, time, responsible person, or place in the list (reorder) (needs `organisation.schreiben`) |
| `get_shift_plan` | Shift plan of a project: days, areas, shifts with time, people ("?" = tentative) and open places, duties (responsible people, first, last) and figures in total, per day and per area; optionally only shifts with open places |
| `create_shifts` | Enter days, areas, and shifts together, for example from last year's shift plan; missing days and areas are created. A dry run by default (needs `organisation.schichten`) |
| `create_helpers` | Add people to the helper card index, existing names are not created twice. A dry run by default (needs `organisation.helfer`) |
| `assign_helpers` | Fill places of shifts with people of the card index or placeholders and assign the duties of a day (responsible for an area, first, last). A dry run by default, warns about overlaps (needs `organisation.schichten`) |
| `get_feedback` | Feedback of a project with category, importance, status, phase, author, merged entries and the change of a template; filters by category, status, author (name) and text. `scope` says whether the list holds all entries or only the own ones |
| `add_feedback` | Note one or several points as feedback on a project, with category and importance, e.g. dictated after the fête. A dry run by default; a point the member already noted with the same text is listed under `existing` and not created twice |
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
| `get_statistics` | Statistics of a group (needs `gruppe.verwalten` or a write right in a module that is switched on, then returns only the figures of those modules) |
| `describe_api` | Routes of the API below a group with method, path, parameters, and JSON schema |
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
- Shift plan and helpers (#588): `create_shifts`, `create_helpers`, `assign_helpers`, and `create_checklist` follow the same rules as `create_tasks`: a dry run by default, errors already there under `errors`, with an error or a question nothing is written, when writing one by one with `failed` for rejected entries. `create_shifts` checks times on a 15-minute grid, an end or "until close" (`until_close`), start not equal to end, 1 to 99 places, and shifts the plan already has or that are in the list twice; an end before the start lies on the next day. It creates missing days as event days, setup and teardown days are given under `days` with their kind. `assign_helpers` picks a shift by `shift_id` or by day, area, and start. It looks people up by name in the helper card index like members in `create_tasks`; if several or none match, it writes nothing and asks back (`ambiguous`, `unknown`), missing people are added first with `create_helpers`. Overlapping shifts of a person are allowed as in the app and only listed as a warning under `overlaps`. Without the needed permission the dry run is already refused with `403`.
- A fête that comes back every year is planned like this: enter the shift plan and checklists once, save the project as a template in the app ("Save as template" or `POST …/projects/<id>/template` through `call_api`), plan next year with `plan_from_template`, and fill the places with `assign_helpers`.
- Feedback after the fête (#620): `add_feedback` notes points in the name of the member, `evaluate_feedback` sets the status and merges duplicates, `apply_feedback_to_template` carries entries with status `adopt` into the template so next year's project has them. All three are a dry run by default. `add_feedback` derives a `client_id` per point from member, project and text, so a repeated call creates nothing twice. Work packages, checklists and tasks of the template are given to `apply_feedback_to_template` by name (`package`, `checklist`, `task`; the short keys `p1`, `c1`, `t1` work too); the tool reads the template for this (needs `organisation.vorlagen`, also for the preview) and reports unknown or ambiguous names together with the existing ones; without them a task without a work package is created, or a new checklist with `checklist_name`.
- "My tasks" has no tool of its own, the assistant reaches `…/organisation/mine` through `call_api` as the signed-in member.

`call_api` reaches new routes of the API without any further change. Files are not transferred: Uploads are not possible, downloads deliver no file.

### Committee and the "Confidential" switch

The assistant reads the meetings, minutes, decisions and tasks of the committee (#602) with the rights of the member: `list_meetings`, `get_meeting`, `search_minutes`, `list_committee_tasks` and `list_decisions` need `ausschuss.lesen`; if the module is switched off they answer `404` and name the committee. The answers are short and carry the ids for the next call; a note in a list is cut short, `get_meeting` returns the full text.

- **An assistant never gets confidential items.** An item or topic with the "Confidential" switch (hint at the switch: "Only for authorised people, not for AI assistants") stays hidden from the assistant, with its decisions, tasks, documents, search hits, history entries and counts, **even if the member holds `ausschuss.vertraulich`**. Reason: what the MCP server delivers goes to the provider of the AI model.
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
- **Prompts** give the steps: `prepare_meeting` (arguments `day`, `group`): read the last meeting and the open tasks, show `plan_meeting` as a dry run, settle topics and items to take over with the member, plan with `dry_run=false` only after asking. `write_minutes` (arguments `notes`, optional `meeting`, `group`): turn notes into results, decisions and tasks with people and due days without inventing anything, show the dry run as a table, enter only after asking and say that closing is done by a member in Tutti. Clients without prompts find the same steps in the descriptions of the tools.
- **Importing old minutes (#603).** `plan_meeting` with `imported=true` creates an imported meeting that starts as a “Draft” (status `review`) and can be written at once: the day lies in the past (with `imported` a future day is an error; without `imported` the dry run for a past day gives the hint to set `imported=true` for an old minute), the sections come from the template (default template or `template`), topic suggestions and open items of the last meeting are not taken, nobody is invited, the title is required. In an imported meeting `write_minutes` first creates the items with `new_items` (each `section`, `title`, optional `preparation`; an item the section has already is listed under `skipped` in the dry run); results, decisions and tasks name them by their exact title. Tasks of an imported meeting are created as done, never count as open and trigger no mail; `get_meeting` and `list_meetings` show `imported`. Both tools are a dry run by default, and every answer ends by saying that a member presses “Finish import” in Tutti and attaches the original PDF: the assistant uploads no files and never closes (`import-close` answers `403` through the assistant).
- **Prompt `import_minutes`** (arguments `source`, optional `group`): read the Word file, recognise confidential content (personnel matters, details about children) and then stop and recommend the simple way without an assistant, show `plan_meeting(imported=true)` as a dry run, create only after asking, show `write_minutes` as a dry run and enter only after asking. Invent nothing, keep the wording, leave anything unclear under “Result” instead of guessing tasks or decisions, name people only when clear, do not guess dates without a year. Decisions of #603: minutes from 2026 on are imported completely, older ones only as a PDF on the simple way; minutes with confidential content are looked through first and, when in doubt, imported without an assistant, the PDF as a confidential document.
- The rights in `list_groups` (from `GET /me` of the server) do not name `ausschuss.vertraulich`, even if the member holds it.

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
| Sign-in works, then `401` with `error="invalid_token"` | The token's `aud` does not match `MCP_OIDC_AUDIENCE` (for example the client ID instead of the resource or vice versa), the issuer does not match (with Entra v1 tokens, step 4 missing), or the member is in none of the groups from `OIDC_REQUIRED_GROUPS` |
| The assistant does not find the sign-in | The proxy replaces the `401` response with its own error page, `WWW-Authenticate` is missing |
| The container does not start, exit code `78` | A variable is missing or does not fit the provider, the log names it |
| Signed in, but not app admin | The group or app role from `OIDC_ADMIN_GROUPS` is missing in the token or at userinfo; with Entra assign the role to `Tutti MCP` |

## Security and limits

- The server accepts only access tokens of the provider with its own audience, not even demo tokens with `DEMO_MODE`. There is no token that the operator distributes or rotates, and no permissions from the environment.
- Run the server only behind TLS, otherwise the token is readable on the network. The exception is a gateway that reaches it through an internal network in which only your own services are attached.
- Writing tools change data immediately. Everything appears in the log under the name of the member who is signed in.
- Not possible: uploading or downloading files, accounts and routes outside a group.
