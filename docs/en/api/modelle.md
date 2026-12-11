# Data models

All request and response models of the API and all enumerations. The endpoints that use them are listed in [endpunkte.md](endpunkte.md), the conventions (IDs, times, `null`) in the [README](README.md).

Reading guide: **Required** applies to requests (the field must be in the body). In responses, all fields are always present; a missing value is `null`. `Type?` means "or `null`".

## Enumerations

### Role

Role in a group.

| Value | Meaning |
|---|---|
| `member` | Member |
| `editor` | Music librarian |

`Role` only summarizes which level someone has. The standard roles `board` (Board), `committee` (Committee), `inventar` (Inventory manager) and `organisation` (Organization) are not part of it: someone who only holds those has `role` `member`. What someone may do is listed in `permissions`. An app admin without membership in a group appears there with `editor`.

### AccountState

State of an account, set by the app admin.

| Value | Meaning |
|---|---|
| `active` | normal |
| `read_only` | read only: writing is blocked in all groups of the account, reading and export still work |
| `deletion` | released for deletion: the groups are hidden |

### QuotaMetric

What is counted for an account.

| Value | Meaning |
|---|---|
| `storage` | storage in bytes: parts, running imports, logos and fonts |
| `members` | members of all groups of the account, one person counted once |
| `groups` | groups of the account |
| `import_pages` | import pages this month |
| `vision_pages` | image analysis pages this month |

### ExportState

Progress of an export job.

| Value | Meaning |
|---|---|
| `queued` | waiting |
| `running` | running |
| `done` | finished, the ZIP is ready |
| `failed` | failed, `error` gives the reason |

### ScoreSetStatus

How complete the parts of a score set are.

| Value | Meaning |
|---|---|
| `complete` | all parts are present |
| `incomplete` | parts are missing |
| `missing` | no parts present (this is how score sets from the inventory import are created) |

### SetlistKind

Occasion of a setlist.

| Value | Meaning |
|---|---|
| `concert` | Concert |
| `rehearsal` | Rehearsal |
| `parade` | Parade, march |
| `repertoire` | Folder: current repertoire without date and place. Is never played, each score set appears only once in it. The kind is fixed after creation. New value |

### SetlistSortMode

Order of the pieces of a setlist. New.

| Value | Meaning |
|---|---|
| `manual` | order as stored (default, always for all setlists except folders) |
| `alphabetical` | folders only: pieces sorted by title, each between two headings. The server stores the order, `rows` is already sorted |

### SetlistStatus

| Value | Meaning |
|---|---|
| `planned` | planned, editable |
| `played` | played, frozen and read-only |

### SetlistEntryKind

Kind of a row in a setlist.

| Value | Meaning |
|---|---|
| `piece` | a piece from the archive |
| `heading` | a subheading, for example "Pause" |

### ImportJobStatus

State of a job of the import wizard.

| Value | Meaning |
|---|---|
| `queued` | waiting to be processed |
| `running` | being processed |
| `done` | finished, can be reviewed |
| `failed` | failed, `message` gives the reason. The job can only be deleted |

### Paper

Paper of the PDF print in the Organisation module, always landscape (query `paper`).

| Value | Meaning |
|---|---|
| `a4` | A4 landscape (default) |
| `a3` | A3 landscape |

### ShiftMarks

Marks in the PDF of the shift plan (query `marks` on `shift-plan.pdf`). With any mark a legend is in the bottom margin. Phone numbers and notes never appear.

| Value | Meaning |
|---|---|
| `none` | no marks, the PDF is unchanged (default) |
| `gaps` | red striped bar on every shift with fewer assigned people than required, plus the number of missing places ("2 missing"). Counted like `figures.open`: placeholders of friendly groups and tentative assignments count as staffed |
| `unasked` | name highlighted in yellow of every assigned person of the helper file who has not been asked for the project yet (no request or status `open`). Never placeholders and deleted people. Only with `organisation.helfer`, otherwise `unasked` marks nothing (no error) |
| `both` | `gaps` and `unasked` |

---

## Profile

### ServerInfo

Response of `GET /server`, without login.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name of the installation (`INSTANCE_NAME`, default `Tutti`) for the app's server list |
| `api_versions` | list of text | Supported API versions, currently `["v1"]`. If the app's version is missing, it asks to update the server or the app |
| `issuer` | text | Issuer of the access tokens, as it appears in `iss` (`OIDC_API_ISSUER`, empty = `OIDC_ISSUER`) |
| `discovery_url` | text | Discovery document of the provider (`<issuer>/.well-known/openid-configuration`) with authorization, token and logout endpoints |
| `client_id` | text | Client ID of the app at the provider (`OIDC_API_CLIENT_ID`, without a value equal to `audience`) |
| `audience` | text | Value the access tokens must carry in `aud` (`OIDC_API_AUDIENCE`) |
| `scopes` | list of text | Scopes for login, to be requested exactly as given, never hard-coded in the app. The operator configures them (`OIDC_API_SCOPES`, empty = `OIDC_SCOPES`, otherwise the provider default). For PocketID, Authelia and generic providers `openid`, `profile`, `email`, `groups`, for Authentik `openid`, `profile`, `email`, for Entra `openid`, `profile`, `email` and the scope of the own API (e.g. `api://<client-id>/access_as_user`) |
| `deployment_mode` | text | Always `selfhost`: Tutti only runs on your own server. Kept so that existing apps continue to work |
| `features` | list of text | Enabled features. Known: `changes` (offline sync via `GET /g/{slug}/changes`), `inventory_changes` (offline sync of the inventory via `GET /g/{slug}/inventory/changes`, where the group has enabled the module), `organisation_changes` (offline sync of planning via `GET /g/{slug}/organisation/changes`, where the group has enabled the module, #451), `quotas` (quotas apply, `409` with `quota_exceeded` is possible), `short_links` (short links in QR codes, `GET /links/{code}`), `calendar_feed` (calendar subscription by secret link via `/me/calendar`, only while the operator has enabled it, #604), `demo` (demo installation: the app shows the demo users from `GET /demo/users` instead of logging in at the provider, see [Login in the demo](ablaeufe.md#signing-in-to-the-demo)). The app ignores unknown values. The former key `app_membership` is gone: the board adds members on the web, the API has no endpoint for it. An app shows no way to join and does not assume a key for it |
| `source_url` | text? | Source code of this installation (AGPL), `null` if not given |
| `short_link_url` | text | Pattern of the short links in QR codes, `{code}` stands for the code (e.g. `https://noten.example.org/l/{code}`). The app uses it to recognize scanned links of this server. New field |
| `app_redirect_uri` | text | Redirect URI of the native apps, always `tutti://oauth` and the same for every installation. The operator registers it at the identity provider as the redirect URI of the app client, the app may compare it with its own. Authelia does not support it (only allows `http`/`https`), so app login is not possible there. New field |
| `languages` | list of text | Languages of the texts and messages, currently `["de", "en"]`. The app sends one of them as `Accept-Language`, the responses name theirs in `Content-Language`, see [Language](README.md#language). New field |
| `default_language` | text | Language for requests that ask for none of `languages` (`DEFAULT_LANGUAGE`). New field |
| `mcp` | [`McpInfo`](#mcpinfo)? | Details a member needs to connect an AI assistant to the MCP server, `null` as long as the operator has set neither `MCP_OIDC_CLIENT_ID` nor `MCP_GATEWAY_URL`. The app shows the same instructions as the profile page on the web. Contains nothing secret (public client with PKCE). New optional field |

### McpInfo

Part of [`ServerInfo`](#serverinfo), field `mcp`. The assistant signs in as the member and may only do what that member may do.

| Field | Type | Meaning |
|---|---|---|
| `url` | text | Address the member enters in the assistant: behind a gateway that of the server in the gateway (`MCP_GATEWAY_URL`), otherwise that of the MCP server (`MCP_PUBLIC_URL`, without a value the base address of the installation plus `/mcp`) |
| `client_id` | text? | Client ID of the public OAuth client "Tutti MCP" at the identity provider (`MCP_OIDC_CLIENT_ID`), to be entered without a client secret. `null` behind a gateway that holds the client |
| `gateway` | boolean | `true` if members connect through an MCP gateway instead of directly. New field |
| `assistants` | list of [`McpAssistantInfo`](#mcpassistantinfo) | Assistants whose callback addresses the operator has registered at the provider (behind a gateway: those approved there), in the order of `MCP_ASSISTANTS`. Empty if the operator named none |

### McpAssistantInfo

An assistant in [`McpInfo`](#mcpinfo).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Key: `claude`, `chatgpt`, `gemini`, `copilot`, `mistral` or `perplexity`. The app ignores unknown values |
| `label` | text | Display name, e.g. `Claude`, `ChatGPT`, `Gemini`, `Microsoft Copilot`, `Le Chat (Mistral)`, `Perplexity` |

### DemoUserInfo

A demo user the app can sign in as. Response of `GET /demo/users`, also part of [`DemoToken`](#demotoken).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Identifier for `POST /demo/token` |
| `name` | text | invented display name |
| `label` | text | Name of the role in the language of the request |
| `description` | text | one line in the language of the request on what the user may do |

### DemoTokenRequest

Body of `POST /demo/token`.

| Field | Type | Meaning |
|---|---|---|
| `user` | text | `key` of a user from `GET /demo/users` (required) |

### DemoToken

Response of `POST /demo/token`.

| Field | Type | Meaning |
|---|---|---|
| `access_token` | text | Token for `/api/v1`, send as bearer |
| `token_type` | text | always `Bearer` |
| `expires_in` | number | Lifetime in seconds (43200, 12 hours) |
| `user` | [DemoUserInfo](#demouserinfo) | the user the token is valid for |

### Me

Response of `GET /me`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the user |
| `display_name` | text | Display name |
| `email` | text? | Email address, if the provider supplies it |
| `is_admin` | boolean | App admin. Holds every permission in every group of the instance |
| `accent` | text | Key of the accent color: `petrol`, `red`, `orange`, `yellow`, `blue`, `purple` |
| `avatar_url` | text? | Path of the profile picture (fetch with token), `null` means: show initials |
| `score_columns` | list of text? | Fields of the score list next to the title, `null` for the default |
| `onboarding` | [OnboardingInfo](#onboardinginfo) | Setting up the profile after the first login, as on the web |
| `show_recordings` | boolean | "My folder" shows the link to the recording for each piece, chosen on the folder page. Read-only. New optional field (#530) |
| `groups` | list of [GroupInfo](#groupinfo) | Groups of the user |

### OnboardingState

Where the user stands in setting up their profile after the first login.

| Value | Meaning |
|---|---|
| `welcome` | new user: show the welcome notice with "Set up profile" |
| `open` | "Later" chosen: show only a discreet notice about the open steps |
| `done` | profile set up, show nothing more |
| `skipped` | skipped, show nothing more |

Only users who sign in for the first time (web or app) start with `welcome`. Anyone who was already signed in before onboarding has `done`.

### OnboardingInfo

Part of [Me](#me) and response of `PUT /me/onboarding`.

| Field | Type | Meaning |
|---|---|---|
| `state` | [OnboardingState](#onboardingstate) | State of the onboarding |
| `pending` | bool | `true` as long as the app should point to the profile: `welcome` or `open` and a step is open |
| `steps` | list of [OnboardingStepInfo](#onboardingstepinfo) | Steps in their order, only filled for `welcome` and `open`, otherwise empty |

### OnboardingStepInfo

| Field | Type | Meaning |
|---|---|---|
| `key` | text | fixed key of the step, currently only `instruments` (choose own instruments) |
| `label` | text | Name of the step in the interface |
| `done` | bool | completed in at least one group of the user |

### AvatarOut

Answer after uploading the own profile picture (#611).

| Field | Type | Meaning |
|---|---|---|
| `avatar_url` | text | Path of the new picture (`/api/v1/me/avatar?v=<checksum>`), fetched with the token |

### OnboardingInput

| Field | Type | Meaning |
|---|---|---|
| `state` | text, **required** | `open` (later), `done` (set up) or `skipped` (skipped). `welcome` is only set by the first login |

### GroupInfo

| Field | Type | Meaning |
|---|---|---|
| `slug` | text | Short name of the group, part of every group path |
| `name` | text | Name of the group |
| `role` | [Role](#role) | Level of the user in this group (summary: `editor` with the Music librarian role, otherwise `member`). Knows neither Board nor module roles, use `role_names` for display. `editor` for the app admin without membership |
| `role_names` | list of text | Names of the user's roles in this group for display: Board first, then the roles of the modules, then the group's own roles by name. "Member" only if they have no other role. Empty for the app admin without membership |
| `modules` | list of [ModuleInfo](#moduleinfo) | enabled modules in display order: the order the group administrators set (#738, `PUT /g/{slug}/modules/order`), else the default order |
| `read_only` | bool | The group's account is read-only: every writing request answers `403`. The app then disables its controls |
| `permissions` | list of text | Permissions of the user in this group, all their roles combined (for example `noten.schreiben`). For the app admin all permissions of the catalog, even without membership. The app uses them to hide controls, enforcement always happens on the server |

### AccountOut

An account the user owns.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `name` | text | |
| `state` | [AccountState](#accountstate) | State of the account |
| `groups` | list of [AccountGroupOut](#accountgroupout) | Groups of the account, by name |
| `usage` | list of [UsageOut](#usageout) | all counters of the account with limit and fill level |

### AccountGroupOut

| Field | Type | Meaning |
|---|---|---|
| `slug` | text | Short name of the group |
| `name` | text | |

### StatsOut

The statistics of a group, counts only.

| Field | Type | Meaning |
|---|---|---|
| `snapshot_day` | date? | Day of the latest nightly run, `null` before the first night |
| `current` | object name → number | Values of this day: `sets_complete`, `sets_incomplete`, `sets_missing` (score sets by status), `parts` (parts), `storage_bytes`, `setlists`, `members`, `active_7` and `active_30` (active members in 7 and 30 days) |
| `last_30_days` | object name → number | Sums of the last 30 days: `downloads`, `import_jobs`, `import_pages`, `import_wait_seconds`, `import_run_seconds`, `import_parts`, `import_parts_unchanged` |
| `downloads_per_day` | list of [DayValue](#dayvalue) | Downloads per day, days without a download are missing |
| `top_score_sets` | list of [TopScoreSetOut](#topscoresetout) | most downloaded score sets of the last 30 days, at most 10 |
| `import_unchanged_percent` | number? | Share of the parts the review screen confirmed unchanged, in percent. A running hit rate of the part recognition |
| `import_average_wait_seconds` | number? | average waiting time of an import in the queue |
| `import_average_run_seconds` | number? | average processing duration |
| `modules` | list of [ModuleStatsOut](#modulestatsout) | Figures of the enabled modules that report any (currently `noten` and `inventar`, keys see [Endpoints, noten](endpunkte.md#metrics-of-the-noten-module) and [Endpoints, inventar](endpunkte.md#metrics-of-the-inventar-module)). New field, always present |

### ModuleStatsOut

The figures of a module in the statistics.

| Field | Type | Meaning |
|---|---|---|
| `module` | text | Key of the module |
| `label` | text | Name of the module |
| `figures` | list of [ModuleFigureOut](#modulefigureout) | the figures |

### ModuleFigureOut

| Field | Type | Meaning |
|---|---|---|
| `key` | text | fixed identifier of the figure |
| `label` | text | Description in the language of the request |
| `value` | number | the value |
| `kind` | text | `snapshot` (state of the day) or `last_30_days` (sum of the last 30 days) |

### DayValue

| Field | Type | Meaning |
|---|---|---|
| `day` | date | the day |
| `value` | number | the value on that day |

### TopScoreSetOut

| Field | Type | Meaning |
|---|---|---|
| `title` | text | Title of the piece |
| `downloads` | number | Number of downloads in the last 30 days |

### GroupStatsOut

| Field | Type | Meaning |
|---|---|---|
| `slug` | text | Short name of the group |
| `name` | text | Name of the group |
| `stats` | [StatsOut](#statsout) | the group's statistics |

### AccountStatsOut

| Field | Type | Meaning |
|---|---|---|
| `groups` | list of [GroupStatsOut](#groupstatsout) | all groups of the account |
| `quota_history` | object name → list of [DayValue](#dayvalue) | History of the last 90 days per counter: `quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages` |

### UsageOut

A counter of an account.

| Field | Type | Meaning |
|---|---|---|
| `metric` | [QuotaMetric](#quotametric) | which counter |
| `used` | number | current value (bytes for storage) |
| `limit` | number? | Limit, `null` means unlimited (also if the operator has not enabled limits) |
| `percent` | number? | Share of the limit in percent, `null` without a limit |
| `level` | text | `ok`, `warning` (from 80 percent) or `full` (new uploads and imports are rejected) |

### ExportOut

An export job of an account.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `state` | [ExportState](#exportstate) | Progress |
| `created_at` | timestamp | |
| `finished_at` | timestamp? | when it finished or failed |
| `expires_at` | timestamp? | until when the ZIP is available |
| `size_bytes` | number? | Size of the ZIP |
| `error` | text? | why an export failed, in the language of the request |

### PermissionOut

A permission a role can grant.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | fixed identifier, `<area>.<action>`, for example `noten.schreiben` |
| `label` | text | short description in the language of the request |
| `module` | text? | Key of the module it belongs to, `null` for the core |

### RoleOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `name` | text | |
| `standard` | bool | Standard role (`member`, `board`, `committee`, `editor`, `inventar`, `organisation`): the app manages it, it is read-only |
| `permissions` | list of text | Keys of the permissions, sorted |
| `member_count` | number | Number of members who hold the role |

### RoleInput

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | unique in the group (case-insensitive), at most 60 characters |
| `permissions` | list of text | Keys from `GET /permissions`, default empty |

### MemberOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the membership |
| `display_name` | text | |
| `email` | text? | |
| `role_ids` | list of UUID | IDs of the roles the member holds |
| `from_oidc` | bool | Always `false`: memberships live in the app, the provider assigns none. Only present for v1 clients, optional (default `false`), do not evaluate |

### MemberRolesInput

| Field | Type | Meaning |
|---|---|---|
| `role_ids` | list of UUID, **required** | the roles the member holds from now on, at least one |

### RoleLogEntry

| Field | Type | Meaning |
|---|---|---|
| `at` | timestamp | |
| `actor` | text | Name of the user who made the change, at the time of the change |
| `action` | text | `role.create`, `role.update`, `role.delete`, `member.add` (added on the web), `member.roles` or `member.remove` |
| `subject` | text | Name of the role or the member |
| `detail` | text? | what changed, in German |

### ModuleInfo

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable identifier: `noten`, `import`, `inventar`, `organisation` |
| `label` | text | Name of the module for the interface |

### ModuleOrderIn

Body of `PUT /g/{slug}/modules/order` (#738).

| Field | Type | Meaning |
|---|---|---|
| `modules` | list of text | module keys, first first; keys of switched-off modules are allowed, modules not named follow in the default order |

### ModuleOrderOut

Response of `PUT` and `DELETE /g/{slug}/modules/order` (#738).

| Field | Type | Meaning |
|---|---|---|
| `modules` | list of [ModuleInfo](#moduleinfo) | enabled modules in display order (sidebar, start page) |

### OverviewAreaOut

An area of the overview (#668), see `GET /g/{slug}/overview`.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable identifier, e.g. `music`, `inventory`, `organisation`, `mine` (own things) |
| `title` | text | heading in the language of the request |
| `icon` | text | name of a Bootstrap Icons icon without prefix |
| `order` | number | position among the areas, lower first (the list is already sorted); the order of the list is what counts, `order` rises along it (#735: position in the order of the sidebar, not a fixed value of the area) |
| `tiles` | list of [OverviewTileOut](#overviewtileout) | tiles in the member's order (#672), never empty; hidden ones only with `include_hidden=true`, then marked with `hidden` |

### OverviewTileOut

A tile of the overview (#668).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable identifier, e.g. `scores`, `setlists`, `inventory` |
| `title` | text | title in the language of the request |
| `description` | text | one short sentence in the language of the request, may be empty |
| `icon` | text | name of a Bootstrap Icons icon without prefix, e.g. `file-music`; the app maps it to a symbol of its own |
| `path` | text | web path below the group, e.g. `/music` or `/scores?status=incomplete` |
| `hidden` | boolean | the member hid the tile (#672); only set with `include_hidden=true`, the app shows it in its edit mode |

### OverviewPreferencesIn

Own layout of the overview of a group (#672), body of `PUT /g/{slug}/overview/preferences`. The order of the areas is not part of it, it follows the sidebar (#735); a field `areas` that is sent is ignored.

| Field | Type | Meaning |
|---|---|---|
| `tiles` | object: area key to list of text | keys of the tiles per area in the wanted order; those not named follow behind their default predecessor (at most 100 per area) |
| `hidden` | list of text | keys of the tiles to hide; empty shows everything (at most 500) |

### SuggestionOut

An existing value of an input field, see `GET /g/{slug}/suggest/{field}`.

| Field | Type | Meaning |
|---|---|---|
| `value` | text | the value as stored; adopt this spelling |
| `count` | number | how many entries use it |

## Calendar subscription

Calendar subscription by secret link (#604), endpoints under `/me/calendar` (see [Endpoints](endpunkte.md#get-apiv1mecalendar)).

### CalendarKindInfo

A kind of entries the user can choose.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Key of the kind. Currently (Organisation module): `organisation.tasks` ("My tasks with a due date", permission `organisation.eigene`, default for new links), `organisation.shifts` ("My shifts and duties", `organisation.eigene`), `organisation.events` ("Event days of the projects", `organisation.lesen`). Other modules may add kinds; the app shows `label` and does not ignore unknown keys |
| `label` | text | Name in the language of the request |
| `selected` | bool | whether the calendar shows it |

### CalendarInfo

State of the user's calendar subscription, never the link itself.

| Field | Type | Meaning |
|---|---|---|
| `exists` | bool | whether the user has a link |
| `created_at` | timestamp or `null` | when the current link was created |
| `last_fetched_at` | timestamp or `null` | last fetch by a calendar, updated at most every 15 minutes, `null` while never fetched |
| `kinds` | list of [CalendarKindInfo](#calendarkindinfo) | the kinds offered to the user: modules one of their groups has enabled, with the permission there |

### CalendarLink

Response of `POST /me/calendar`: all fields of [CalendarInfo](#calendarinfo) and in addition the link, only in this response.

| Field | Type | Meaning |
|---|---|---|
| `url` | text | Address of the calendar (`https://…/calendar/<token>.ics`), for Google Calendar and the browser |
| `webcal_url` | text | the same address as `webcal://…`, opens the calendar app of the system |

### CalendarKindsInput

Body of `PUT /me/calendar/kinds`.

| Field | Type | Meaning |
|---|---|---|
| `kinds` | list of text, **required** | Keys of the chosen kinds, empty for none |

### CalendarLinkInput

Optional body of `POST /me/calendar`.

| Field | Type | Meaning |
|---|---|---|
| `kinds` | list of text, optional | Keys of the kinds. Left out: a new link takes only `organisation.tasks`, an existing one keeps its choice |

---

---

## Score sets

### PieceOut

A piece (work). Several groups share pieces.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the piece, usable as `piece_id` on creation |
| `title` | text | Title |
| `composer` | text? | Composer |
| `arranger` | text? | Arranger |
| `publisher` | text? | Publisher |
| `genre` | text? | Genre |
| `gema_work_number` | text? | GEMA work number |
| `duration_seconds` | number? | Duration in seconds |
| `difficulty` | text? | Difficulty, free text |
| `tempo_bpm` | number? | Tempo in beats per minute, 1 to 400. New optional field |
| `time_signature` | text? | Time signature, e.g. `6/8`. New optional field |
| `musical_key` | text? | concert key as a code in English chord notation, e.g. `Eb`, `F#m`, `Bb`; `B` is B major (German H-Dur), a trailing `m` stands for minor. New optional field |
| `musical_key_name` | text? | Display of the key in the language of the request, e.g. `Es-Dur`, `fis-Moll`, `null` without `musical_key`. Read-only. New optional field |
| `tags` | list of text | Tags, alphabetical, without duplicates |

### ScoreSetSummary

A score set in a list (element of `ScoreSetPage.items`).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the score set |
| `piece` | [PieceOut](#pieceout) | the piece |
| `archive_number` | text? | Archive number, unique in the group |
| `storage_location` | text? | Storage location |
| `publisher_url` | text? | Address of the publisher's page for the edition (`http` or `https`). New optional field (#530) |
| `recording_url` | text? | Address of a recording to listen to, for example on YouTube or Spotify (`http` or `https`). New optional field (#530) |
| `status` | [ScoreSetStatus](#scoresetstatus) | Completeness |
| `loan` | [ScoreSetLoanOut](#scoresetloanout)? | open loan, `null` in the archive. New optional field |

### ScoreSetLoanOut

The open loan of a score set, as far as the role may see it.

| Field | Type | Meaning |
|---|---|---|
| `loan_id` | UUID? | ID of the loan, only with `noten.ausleihen`, otherwise `null` |
| `recipient_name` | text? | Recipient, only with `noten.ausleihen`, otherwise `null` |
| `issued_on` | date | Issue |
| `due_on` | date? | planned return, `null` without a due date |
| `overdue` | boolean | due date exceeded |

### ScoreSetPage

Response of `GET /g/{slug}/scores`.

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [ScoreSetSummary](#scoresetsummary) | Score sets of this page |
| `total` | number | Number of all hits across all pages |
| `page` | number | the requested page |
| `per_page` | number | Entries per page that actually apply |

### ScoreSetDetail

A score set with parts and comments. Has all fields of [ScoreSetSummary](#scoresetsummary) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `files` | list of [ScoreFileOut](#scorefileout) | Parts in the order of a score |
| `lineup` | list of [LineupLineOut](#lineuplineout) | Instrumentation in the order of a score, empty without instrumentation. With instrumentation, `status` is computed from the parts |
| `comments` | list of [CommentOut](#commentout) | Comments, oldest first |
| `purchase` | [PurchaseOut](#purchaseout)? | Purchase data, only with `noten.schreiben`, otherwise `null`. New optional field |
| `short_code` | text? | Code of the short link (10 characters, uppercase), address via `short_link_url` from `GET /server`. `null` as long as it does not exist: `GET /scores/{id}` creates it, except in a read-only account. New optional field |

### PurchaseOut

Purchase data of a score set, only for roles with `noten.schreiben`. Response of `PUT …/receipt`.

| Field | Type | Meaning |
|---|---|---|
| `purchase_date` | date? | Purchase date |
| `purchase_shop` | text? | Shop or publisher where it was bought |
| `invoice_number` | text? | Invoice number |
| `purchase_cost` | number? | Price in euros with two decimal places |
| `receipt_filename` | text? | Name of the receipt, `null` without a receipt |
| `receipt_content_type` | text? | Media type of the receipt |
| `receipt_size_bytes` | number? | Size of the receipt in bytes |

### ScoreFileOut

A part (PDF file).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the file |
| `role` | text | `score` (score), `part` (part) or `other` (other) |
| `instrument_id` | UUID? | Instrument, `null` for other |
| `tuning` | text? | Tuning of the part, for example `B` or `Es`, `null` without tuning (new, #282) |
| `part` | text? | Part designation, for example `2`, `Solo` or `1+2`, `null` without a designation (new, #282) |
| `part_number` | number? | derived from `part`: the number if `part` is a number, otherwise `null` (for `Solo`, `1+2`, without a designation and for the score). Kept for older clients |
| `label` | text | Display name: instrument with tuning and part designation, for example `Klarinette in B 2`, or `Sonstiges` |
| `filename` | text | Name the download gets: `<archive number>_<title>_<part>.pdf` |
| `page_count` | number | Page count |
| `size_bytes` | number | Size of the stored file in bytes (`sha256` is only on `SyncFile`) |
| `own` | boolean | belongs to an instrument the user plays |

### ScoreFilePatch

Request of `PATCH /g/{slug}/scores/{score_set_id}/files/{file_id}`. All fields are optional, only the ones sent change anything.

| Field | Type | Meaning |
|---|---|---|
| `instrument_id` | UUID? | new instrument, `null` turns the file into other (`role` = `other`) |
| `tuning` | text? | Tuning, at most 20 characters, `null` removes it. Ignored for score and other, both are cleared |
| `part` | text? | Part designation, at most 20 characters, `null` removes it. Ignored for score and other, both are cleared |

### LineupLineOut

A line of the instrumentation and what is still missing for it.

| Field | Type | Meaning |
|---|---|---|
| `instrument_id` | UUID | Instrument |
| `instrument` | text | Name of the instrument |
| `tuning` | text? | Tuning of the line, `null` without tuning. An instrument appears once per tuning (new, #282) |
| `parts` | list of text | Part designations of the line (`["1", "2", "Solo"]`), empty means one part (new, #282) |
| `part_count` | number | Number of parts: `max(1, len(parts))`, 1 to 99. Kept for older clients |
| `missing_parts` | list of text | Designations of the parts that are still missing, empty if everything is there (new, #282) |
| `missing` | list of numbers | the numbers among `missing_parts` (`[1]` for a line with one part). Designations such as `Solo` do not appear here, older clients only see them in `missing_parts` |

### LineupInputBody

Request of `PUT /g/{slug}/scores/{score_set_id}/lineup`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `lines` | list of [LineupLineInput](#lineuplineinput) | yes | the complete instrumentation, empty removes it |

### LineupLineInput

| Field | Type | Required | Meaning |
|---|---|---|---|
| `instrument_id` | UUID | yes | Instrument, at most once per tuning |
| `tuning` | text? | no | Tuning of the line, at most 20 characters (new, #282) |
| `parts` | list of text? | no | Part designations, at most 99 with at most 20 characters each. Empty or missing means one part (new, #282) |
| `part_count` | number | no | Number of parts, 1 to 99, default 1 (always 1 for the score). Only for older clients: if `parts` is set, `parts` takes precedence, otherwise the parts are named `1` to `part_count` |

### CommentOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the comment |
| `author_id` | UUID? | Author, `null` if the user no longer exists |
| `author_name` | text? | Display name of the author |
| `body` | text | Text of the comment |
| `created_at` | timestamp | when written |

### ScoreSetInput

Request of `POST` and `PUT /g/{slug}/scores…`. When creating with `piece_id`, the piece fields are ignored; with `PUT`, `piece_id` is ignored. A `PUT` replaces all fields, anything missing becomes empty.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `piece_id` | UUID? | no | use an existing piece (only when creating): a piece of the own account or of the reference catalog, a piece of another account gives `404` |
| `title` | text | yes, except with `piece_id` | Title of the piece |
| `composer` | text? | no | Composer |
| `arranger` | text? | no | Arranger |
| `publisher` | text? | no | Publisher |
| `genre` | text? | no | Genre |
| `gema_work_number` | text? | no | GEMA work number |
| `duration_seconds` | number? | no | Duration in seconds, 0 or more |
| `difficulty` | text? | no | Difficulty |
| `tempo_bpm` | number? | no | Tempo in beats per minute, 1 to 400, otherwise `422`. New optional field, see below |
| `time_signature` | text? | no | Time signature, e.g. `6/8`. New optional field, see below |
| `musical_key` | text? | no | concert key, as a code only (`Eb`, `F#m`, `Bb`, `B` = B major), an unknown code gives `422`. New optional field, see below |
| `tags` | list of text | no | Tags, default `[]`, empty entries are dropped |
| `archive_number` | text? | no | Archive number, unique in the group |
| `storage_location` | text? | no | Storage location |
| `publisher_url` | text? | no | Address of the publisher's page, only `http` or `https` with a host, at most 2000 characters, otherwise `422`. An empty text or `null` deletes it. New optional field, see below |
| `recording_url` | text? | no | Address of a recording, same rules as `publisher_url`. New optional field, see below |
| `status` | [ScoreSetStatus](#scoresetstatus) | no | Default `complete` |
| `purchase` | [PurchaseInput](#purchaseinput)? | no | Purchase data. If omitted or `null`, the stored data remains unchanged (exception to replacing all fields). New optional field |

Exception to replacing with `PUT`: `tempo_bpm`, `time_signature`, `musical_key`, `publisher_url` and `recording_url` are only applied if they appear in the request. If they are missing, the stored value remains, so older clients delete nothing. `null` deletes the value.

### PurchaseInput

Replaces all four fields, the receipt remains.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `purchase_date` | date? | no | Purchase date |
| `purchase_shop` | text? | no | Shop from the group's shop list (`GET /g/{slug}/shops`), at most 200 characters. Any other value gives `422`, unless the object already had it (#490) |
| `invoice_number` | text? | no | Invoice number, at most 200 characters |
| `purchase_cost` | number? | no | Price in euros, 0 to 99999999.99, at most two decimal places |

### EventOut

An entry in the log of a score set (kind `noten.score_set`) or in the history of an item (kind `inventar.item`). Entries are immutable.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the entry |
| `event` | text | Score set: `created`, `updated`, `deleted`, `files_added`, `files_removed`, `files_changed`, `lineup_changed`, `loaned`, `extended`, `returned`, `correction`. Item: `created`, `updated`, `retired`, `restored`, `moved`, `loaned`, `extended`, `returned`, `counted` (stocktaking), `confirmed` (receipt confirmed), `deleted`, `correction` |
| `label` | text | Name of the event in the language of the request, in German for example for items `retired` = „Ausgesondert“, `restored` = „Wieder aufgenommen“, `moved` = „Umgebucht“, `loaned` = „Ausgegeben“, `confirmed` = „Empfang bestätigt“ |
| `occurred_at` | timestamp | when |
| `actor_id` | UUID? | who, `null` if the user no longer exists or belongs to another group (`confirmed` by a member of the issuing partner group) |
| `actor_name` | text? | Name at the time of the entry, remains; `null` in the same cases as `actor_id` except a deleted user |
| `data` | object | Details: for `updated` `{"changes": {field: [old, new]}}`, for `files_*` `{"files": [...]}`, for loans recipient and dates (recipient, contact and condition only with the loan permission; `condition` is a value of [Condition](#condition), for events before #492 the text entered at the time). For issues of an item by another group, `recipient_name`, `recipient_kind`, `recipient_contact` and `note` are missing, and `lending_group` (name of the issuing group) is present instead. `confirmed` has the loan's data plus `terms` (name of the loan terms area or `null`), without the loan permission only dates and `terms`. For items: `created` and `deleted` with name, inventory number, category, quantity, unit and location, `updated` with `changes` (keys `name`, `number`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition` as German name, `location`, `last_checked_on`, `replacement_value`, `note`, `purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`, `receipt_filename`, `category` as name and `details.<key>` for fields of the item type), `retired` with `{on, reason}`, `restored` with `{on}`, `moved` with `{from, to}` (group names), `counted` (stocktaking) with `scope` (area and location in German, e.g. "Instrumente · Probenraum" or "Gesamtes Inventar"), `result` (in German: "gefunden", "fehlt", "gefunden, nicht auf der Liste" or "3 von 5 Stück"), `condition` (German name) and, if present, `note`. Entries since #581 additionally carry the raw values `area` (key of the item type or `null`), `location` (text or `null`), `counted`, `expected` (numbers), `unit` (text) and `single` (boolean); these fields are added, none is dropped |
| `note` | text? | Note, for `correction` the text |

### EventPageOut

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [EventOut](#eventout) | Entries, newest first, 25 per page |
| `total` | number | Number of all entries (with filter) |
| `page` | number | Page |
| `pages` | number | Number of pages |

### CorrectionInput

| Field | Type | Required | Meaning |
|---|---|---|---|
| `note` | text | yes | Text of the correction, 1 to 2000 characters, not only whitespace |

### CommentInput

| Field | Type | Required | Meaning |
|---|---|---|---|
| `body` | text | yes | Text, at most 2000 characters, not empty |

---

## Loans

### RecipientKind

| Value | Meaning |
|---|---|
| `member` | Recipient is a member of the group (the name matched exactly one display name) |
| `text` | Person without an account, as free text |

### LoanOut

A loan.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the loan |
| `kind` | text | Kind of the object, `<module>.<object>`, for example `noten.score_set` or `inventar.item` |
| `object_id` | UUID | ID of the object |
| `object_label` | text? | Name of the object, `null` if it is deleted |
| `recipient_name` | text | Recipient |
| `recipient_kind` | [RecipientKind](#recipientkind) | Member or free text |
| `recipient_membership_id` | UUID? | Membership for `member`, `null` for free text or after leaving |
| `member_left` | boolean | went to a member who is no longer in the group |
| `recipient_contact` | text? | Contact, only for free text |
| `issued_on` | date | Issue |
| `due_on` | date? | planned return |
| `returned_on` | date? | Return, `null` while open |
| `overdue` | boolean | open and due date exceeded |
| `condition_out` | [Condition](#condition)? | Condition at issue, `null` if not given |
| `condition_in` | [Condition](#condition)? | Condition at return, `null` if not given |
| `note` | text? | Note |
| `confirmed_at` | timestamp? | Confirmation of receipt by the member in the app, `null` before that and for kinds that members do not confirm (for example score sets). New optional field |
| `confirmed_terms` | text? | Text of the loan terms as the member confirmed them. New optional field |
| `quantity` | number | units issued, 1 for a single item. New field |
| `stock` | boolean | Loan of a stock that goes out and comes back in parts. New field |
| `written_off` | boolean | closed because the units were lost and written off from the stock (`…/write-off`), not returned. New field |

### LoanPage

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [LoanOut](#loanout) | Loans of this page |
| `total` | number | Number of all hits |

### RecipientOut

A person to whom loans of the group went. New in `/api/v1`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [RecipientKind](#recipientkind) | `member` (also a member who has left) or `text` |
| `membership_id` | UUID? | Membership of a current member, `null` for free text and members who have left |
| `name` | text | for a member the current display name, otherwise the stored name |
| `contact` | text? | stored contact of a free-text recipient |
| `member_left` | boolean | went to a member who is no longer in the group |

### PersonOut

A person with their open loans. Contains all fields of [RecipientOut](#recipientout) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `open` | number | open loans, only kinds the user may lend |
| `overdue` | number | of those, overdue |
| `unconfirmed` | number | of those, not yet confirmed by the member in the app; counts only kinds with confirmation in the app (inventory), never score sets |
| `due_on` | date? | earliest return date of the open loans |
| `anchor_loan_id` | UUID | newest open loan, addresses a person without membership in `GET /loans/people/loans/{loan_id}` |

### PersonPage

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [PersonOut](#personout) | People of this page, by name |
| `total` | number | Number of all hits |

### PersonLoansOut

| Field | Type | Meaning |
|---|---|---|
| `person` | [RecipientOut](#recipientout) | the person |
| `loans` | list of [LoanOut](#loanout) | open loans by kind, then return date, at most 500 |
| `total` | number | Number of all open loans of the person (can be larger than the length of `loans`) |

### LoanTermsOut

The loan terms of an area, response of `GET /g/{slug}/loan-terms` and `PUT /g/{slug}/loan-terms/{scope}`.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Key of the area, `noten` or `inventar.<area>` (for example `inventar.instrument`) |
| `label` | text | Name of the area in the language of the request, for example `Instrumente` |
| `module` | text | Key of the module the area belongs to (`noten`, `inventar`) |
| `text` | text | plain text, empty without terms. Blank lines separate paragraphs, a line starting with `# ` is a heading |
| `updated_at` | timestamp? | last change, `null` without terms |
| `editable` | boolean | whether the caller may change the text (permission of the area) |

### LoanTermsIn

Request of `PUT /g/{slug}/loan-terms/{scope}`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `text` | text | yes | plain text, at most 20,000 characters after trimming (at most 80,000 sent, otherwise `422` after the permission check). Empty deletes the terms |

### ShopsOut

The shop list of a group, response of `GET /g/{slug}/shops` and `PUT /g/{slug}/shops`.

| Field | Type | Meaning |
|---|---|---|
| `values` | text[] | the shops in their order, empty without a list |
| `editable` | boolean | whether the caller may replace the list (write permission of a module with purchase data) |

### ShopsIn

Request of `PUT /g/{slug}/shops`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `values` | text[] | yes | the shops in their order, at most 200 characters each, at most 200 values; repeated values (also in different letter case) count once, empty deletes the list |

### SlipSettingsOut

The signature lines on a group's slip, response of `GET /g/{slug}/slip-settings` and `PUT /g/{slug}/slip-settings`.

| Field | Type | Meaning |
|---|---|---|
| `signatures` | boolean | whether the slip prints a receipt confirmation with lines for place and date, recipient and issuer |
| `guardian_line` | boolean | whether the line for parents or guardians is enabled |
| `guardian_line_printed` | boolean | whether the slip actually prints this line, only together with `signatures` |
| `editable` | boolean | whether the caller may change the switches (`gruppe.verwalten`) |

### SlipSettingsIn

Request of `PUT /g/{slug}/slip-settings`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `signatures` | boolean | yes | print receipt confirmation and signature lines |
| `guardian_line` | boolean | yes | additionally the line "Signature of parent or guardian (for minors)", printed only with `signatures` |

### LoanInput

Request of `POST /g/{slug}/loans`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | text | yes | Kind of the object, at most 64 characters, `noten.score_set` or `inventar.item` |
| `object_id` | UUID | yes | Object of the own group |
| `recipient` | text | yes | Name, 1 to 200 characters. If it matches exactly one member, it becomes `member`, otherwise `text` |
| `contact` | text? | no | Contact, at most 200 characters, only for free-text recipients |
| `issued_on` | date? | no | Default today |
| `due_on` | date? | no | planned return, not before the issue |
| `condition` | [Condition](#condition)? | no | Condition at issue: value or German meaning (`Gut`), anything else `422` |
| `note` | text? | no | Note, at most 2000 characters |
| `quantity` | number | no | Units, at least 1, default 1. Above 1 only for a stock, at most its free units. New optional field |
| `override_reservation` | boolean | no | Default `false`. `true` also issues when a project has reserved the object for the period (#453). Only for users with `organisation.schreiben` or `inventar.schreiben` (in the group that made the reservation), otherwise `409`. New optional field |

### LoanManyInput

Request of `POST /g/{slug}/loans/batch`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | text | yes | Kind of the objects, at most 64 characters, `noten.score_set` or `inventar.item` |
| `items` | list of [LoanManyLineInput](#loanmanylineinput) | yes | 1 to 200 objects of the own group |
| `recipient` | text? | without `membership_id` | Name, at most 200 characters. If it matches exactly one member, it becomes `member`, otherwise `text`. Ignored with `membership_id` |
| `membership_id` | UUID? | without `recipient` | Member of the group who receives everything, even if two members have the same name. The loans keep the current display name |
| `contact` | text? | no | Contact, at most 200 characters, only for free-text recipients |
| `issued_on` | date? | no | Default today |
| `due_on` | date? | no | planned return, not before the issue, empty for no due date |
| `note` | text? | no | Note for each loan, at most 2000 characters |
| `with_parts` | boolean | no | Default `false`. `true` issues the parts of sets together with their main object. A part that is also in `items` is issued once, with its own condition |
| `override_reservation` | boolean | no | Default `false`. `true` also issues when a project has reserved the object for the period (#453). Only for users with `organisation.schreiben` or `inventar.schreiben` (in the group that made the reservation), otherwise the object stays in `skipped`. New optional field |

If `recipient` and `membership_id` are both missing, the server answers with `422`.

### LoanManyLineInput

An object in `LoanManyInput.items`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `object_id` | UUID | yes | the object |
| `condition` | [Condition](#condition)? | no | Condition at issue for this object: value or German meaning (`Gut`), anything else `422` |
| `quantity` | number | no | Units of a stock, at least 1, default 1, at most the free units; single items take only 1. New optional field |

### LoanManyOut

Response of `POST /g/{slug}/loans/batch`.

| Field | Type | Meaning |
|---|---|---|
| `loans` | list of [LoanOut](#loanout) | Loans of the sent objects that were issued, in the order of `items`. A part that was sent along comes right after its main object |
| `parts` | list of [LoanOut](#loanout) | Loans of parts that were not sent and were issued with their main object; empty without `with_parts` |
| `skipped` | list of [LoanSkippedOut](#loanskippedout) | Objects that were not issued (sent ones and parts), each with a reason |

For `422` because no object could be issued, `detail` is not a text but `{"message": text, "skipped": [LoanSkippedOut]}`.

### LoanSkippedOut

An object that was not issued.

| Field | Type | Meaning |
|---|---|---|
| `object_id` | UUID | the object |
| `label` | text | Name of the object, "Unknown object" for an ID that the group does not see (unknown or foreign) |
| `reason` | text | Reason in the language of the request, for example already issued, retired or "Not found." |
| `reserved` | boolean | `true` if a project has reserved the object for the period and the user could issue it anyway with `override_reservation`; `reason` names the project and period. New field, default `false` |

### IssueInput

Request of `POST /g/{slug}/inventory/items/{item_id}/loans`. The item is in the path, the kind `inventar.item` is fixed.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `recipient` | text | yes | Name, 1 to 200 characters. If it matches exactly one member, it becomes `member`, otherwise `text` |
| `contact` | text? | no | Contact, at most 200 characters, only for free-text recipients |
| `issued_on` | date? | no | Default today |
| `due_on` | date? | no | planned return, not before the issue |
| `condition` | [Condition](#condition)? | no | Condition at issue: value or German meaning (`Gut`), anything else `422` |
| `note` | text? | no | Note, at most 2000 characters |
| `with_parts` | boolean | no | Default `false`. `true` also issues the parts of the set, each with its own loan. New optional field |
| `quantity` | number | no | Units, at least 1, default 1. Above 1 only for a stock, at most its free units. New optional field |
| `override_reservation` | boolean | no | Default `false`. `true` also issues when a project has reserved the object for the period (#453). Only for users with `organisation.schreiben` or `inventar.schreiben` (in the group that made the reservation), otherwise `409`. New optional field |

### ExtendInput

| Field | Type | Required | Meaning |
|---|---|---|---|
| `due_on` | date? | yes | new due date, `null` for no due date |
| `note` | text? | no | Note, at most 2000 characters |
| `override_reservation` | boolean | no | Default `false`; `true` moves the due date despite a project's reservation within its period (#453), only with `organisation.schreiben` or `inventar.schreiben` in the reserving group, otherwise `409` |

### ReturnInput

| Field | Type | Required | Meaning |
|---|---|---|---|
| `returned_on` | date? | no | Default today, not before the issue |
| `condition` | [Condition](#condition)? | no | Condition at return: value or German meaning (`Gut`), anything else `422` |
| `note` | text? | no | Note, at most 2000 characters |
| `quantity` | number? | no | only for stocks: units that come back, at least 1, at most the units issued by the loan. Empty means all. With fewer, the rest remains as an open loan under the old ID, the response is the new, closed loan. New optional field |

### WriteOffInput

Request of `POST /g/{slug}/loans/{loan_id}/write-off` and `POST /g/{slug}/inventory/loans/{item_loan_id}/write-off`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `quantity` | number? | no | lost units, at least 1, at most the units issued by the loan. Empty means all units of the loan |
| `note` | text? | no | What happened, at most 2000 characters, appended to the loan's note |

### ItemReturnInput

Request of `POST /g/{slug}/inventory/loans/{item_loan_id}/return`: all fields of [ReturnInput](#returninput) and in addition:

| Field | Type | Required | Meaning |
|---|---|---|---|
| `with_parts` | boolean | no | Default `false`. `true` also takes back the open loans of the parts to the same recipient, on the same day |

### ItemLoanOut

Response of issuing and returning an item: all fields of [LoanOut](#loanout) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `parts` | list of [LoanOut](#loanout) | Loans of the parts that were issued or taken back in the same request; empty without `with_parts` |
| `skipped` | list of text | only when issuing: for each part not issued, a text (language of the request) made of the name and the reason (for example already issued); empty otherwise |

### LoanBatchInput

Request of `POST /g/{slug}/inventory/loans/batch`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `action` | text | yes | `issue` (issue) or `return` (take back) |
| `items` | list of [BatchLineInput](#batchlineinput) | yes | 1 to 200 items, duplicate `item_id` count once |
| `recipient` | text? | only for `issue` | Name, 1 to 200 characters. If it matches exactly one member, it becomes `member`, otherwise `text`. If missing for `issue`, the server answers with `422` |
| `contact` | text? | no | Contact, at most 200 characters, only for free-text recipients |
| `issued_on` | date? | no | only for `issue`, default today |
| `due_on` | date? | no | only for `issue`, planned return, not before the issue |
| `condition` | [Condition](#condition)? | no | only for `issue`, condition at issue for all items: value or German meaning (`Gut`), anything else `422` |
| `note` | text? | no | only for `issue`, note for all loans, at most 2000 characters |
| `returned_on` | date? | no | only for `return`, default today |
| `with_parts` | boolean | no | Default `false`. `true` also issues the parts of sets or takes them back with them |
| `override_reservation` | boolean | no | Default `false`. only for `issue`: `true` also issues when a project has reserved the object for the period (#453). Only for users with `organisation.schreiben` or `inventar.schreiben` (in the group that made the reservation), otherwise the object appears in `problems`. New optional field |

### BatchLineInput

An item in `LoanBatchInput.items`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `item_id` | UUID | yes | the item |
| `condition` | [Condition](#condition)? | no | only for `return`: observed condition, value or German meaning (`Gut`), anything else `422`. The loan stores the value, the item only gets the condition with `inventar.schreiben` (and for shares at level `write`) |
| `note` | text? | no | only for `return`: note on this item, at most 2000 characters |
| `quantity` | number? | no | only for stocks, at least 1: for `issue` the units to issue (empty means 1, at most the free ones), for `return` the units coming back (empty means all). New optional field |

### LoanBatchOut

Response of `POST /g/{slug}/inventory/loans/batch`.

| Field | Type | Meaning |
|---|---|---|
| `loans` | list of [LoanOut](#loanout) | Loans of the sent items, in the order of `items` (without duplicates). A sent part whose main item was also sent with `with_parts` appears in `parts` when issuing |
| `parts` | list of [LoanOut](#loanout) | Loans of the parts that were issued or taken back with them; empty without `with_parts` |
| `skipped` | list of text | only when issuing: for each part not issued, a text (language of the request) made of the name and the reason; empty otherwise |

For `422`, `detail` is not a text but `{"message": text, "problems": [{"item_id": UUID, "label": text, "error": text}]}`: `label` is inventory number and name (empty for an unknown item), `error` the reason in the language of the request.

---

## Setlists

### SetlistSummary

A setlist in a list.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the setlist |
| `name` | text | Name |
| `event_date` | date? | Day of the event |
| `location` | text? | Place |
| `kind` | [SetlistKind](#setlistkind) | Occasion, `repertoire` for a folder |
| `status` | [SetlistStatus](#setliststatus) | planned or played (a folder is always `planned`) |
| `played_at` | timestamp? | when marked as played |
| `sort_mode` | [SetlistSortMode](#setlistsortmode) | Order of the pieces. New field |

### SetlistDetail

A setlist with rows. Has all fields of [SetlistSummary](#setlistsummary) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `rows` | list of [RowOut](#rowout) | Rows in order, for played setlists the frozen state |
| `total_duration_seconds` | number | Sum of the known durations, pieces without a duration count 0 |
| `missing_durations` | number | Number of pieces without a duration (the sum is then incomplete) |

### RowOut

A row of a setlist, piece or heading.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | Piece or heading |
| `text` | text? | Text of a heading, `null` for pieces |
| `number` | number? | Number of the piece from 1 (only pieces are counted), `null` for headings |
| `title` | text? | Title (pieces only) |
| `composer` | text? | Composer (pieces only) |
| `arranger` | text? | Arranger (pieces only) |
| `publisher` | text? | Publisher (pieces only) |
| `gema_work_number` | text? | GEMA work number (pieces only) |
| `duration_seconds` | number? | Duration in seconds (pieces only) |
| `tempo_bpm` | number? | Tempo in beats per minute (pieces only). `null` for played setlists from before this field existed. New optional field |
| `time_signature` | text? | Time signature (pieces only), otherwise like `tempo_bpm`. New optional field |
| `musical_key` | text? | Code of the concert key (pieces only), otherwise like `tempo_bpm`. New optional field |
| `archive_number` | text? | Archive number (pieces only) |
| `score_set_id` | UUID? | Score set of the piece. Always `null` in the frozen state of a played setlist |

### SetlistInput

Request of `POST` and `PUT /g/{slug}/setlists…`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name, at least one character |
| `kind` | [SetlistKind](#setlistkind) | yes | Occasion, or `repertoire` for a folder. Cannot be changed after creation |
| `event_date` | date? | no | Day of the event, ignored for a folder |
| `location` | text? | no | Place, ignored for a folder |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | no | Order of the pieces of a folder. If omitted: keep (`manual` for new ones). Other setlists are always `manual`. New optional field |
| `entries` | list of [EntryInput](#entryinput)? | no | all entries in order. Omitted or `null`: entries unchanged (when creating: empty). `[]`: remove all |

### EntryInput

A row when saving a setlist.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | yes | `piece` or `heading` |
| `score_set_id` | UUID? | for `piece` | Score set **of this group** |
| `text` | text? | for `heading` | Text of the heading, not empty |

---

## Offline sync

### ChangesOut

Response of `GET /g/{slug}/changes`.

| Field | Type | Meaning |
|---|---|---|
| `cursor` | text | Opaque cursor for the next call as `since`. The app only stores it once it has applied the page |
| `has_more` | bool | Another page follows immediately |
| `full` | bool | The page belongs to a full sync (started without `since`). After its last page, the app removes everything that appeared in no page |
| `score_sets` | list of [SyncScoreSet](#syncscoreset) | New or changed score sets |
| `setlists` | list of [SetlistDetail](#setlistdetail) | New or changed setlists with their rows |
| `deleted` | list of [DeletedOut](#deletedout) | Deleted score sets and setlists |

### SyncScoreSet

A score set like [ScoreSetSummary](#scoresetsummary), plus:

| Field | Type | Meaning |
|---|---|---|
| `id`, `piece`, `archive_number`, `storage_location`, `publisher_url`, `recording_url`, `status`, `loan` | | as in [ScoreSetSummary](#scoresetsummary). `loan` is new and optional, recipient and ID only with `noten.ausleihen` |
| `files` | list of [SyncFile](#syncfile) | **All** current files in score order. A file the app knows that is missing here is deleted |

### SyncFile

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the file |
| `role` | text | `score`, `part` or `other` |
| `instrument_id` | UUID? | Instrument of the part |
| `tuning` | text? | Tuning of the part (new, #282) |
| `part` | text? | Part designation, for example `2`, `Solo`, `1+2` (new, #282) |
| `part_number` | number? | part number derived from `part`, `null` for designations without a number. Kept for older clients |
| `label` | text | Instrument with tuning and designation, for example `Klarinette in B 2` |
| `filename` | text | Name for saving |
| `page_count` | number | Pages |
| `size_bytes` | number | Size of the stored file in bytes. The download without `metadata` has exactly this size, with `metadata=true` the copy may differ |
| `sha256` | text | SHA-256 of the stored file (hex). The same checksum means the same file: the app stores by content and only downloads what it does not have yet. The download without `metadata` has exactly this checksum and can be verified with it, the copy with `metadata=true` cannot |
| `own` | bool | Part of an instrument of the member |
| `download_path` | text | Path of the PDF, fetch with the same token. Supports `Range` |

### DeletedOut

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `score_set` or `setlist` |
| `id` | UUID | ID of the deleted object |

## My folder

### Folder

Response of `GET /g/{slug}/folder/{setlist_id}`.

| Field | Type | Meaning |
|---|---|---|
| `setlist_id` | UUID | ID of the setlist |
| `setlist_name` | text | Name of the setlist |
| `has_instruments` | boolean | the user has entered instruments. False means: all pieces are missing |
| `pieces` | list of [FolderPiece](#folderpiece) | all pieces of the setlist in order |
| `missing` | list of number | Numbers of the pieces without a part for the user |
| `page_count` | number | Pages of all parts together (length of the merged PDF) |
| `part` | text or `null` | Key of the chosen part (query `part`), otherwise `null` (new, #392) |
| `since` | date or `null` | only pieces that were added to the setlist on or after this day (query `since`), otherwise `null` (new, #408) |

### FolderPart

Entry of `GET /g/{slug}/folder/{setlist_id}/parts` (new, #392).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Key of the part, value for the query parameter `part` |
| `instrument_id` | UUID | Instrument of the part |
| `tuning` | text or `null` | Tuning, for example `B` |
| `part` | text or `null` | Part designation, for example `2` or `Solo` |
| `label` | text | Display name, for example `Horn in F 2` |

### FolderExportOut

Job that the worker builds in the background (new, #408). Response `202` of `download` and `forscore` with `background=true` and of `GET …/exports/{export_id}`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the job |
| `format` | text | `pdf` (merged PDF), `zip` or `forscore` (`.4ss` with PDFs) |
| `part` | text or `null` | Key of the chosen part, otherwise `null` (own instruments) |
| `status` | text | `queued` (waiting), `running` (being built), `done` (finished), `failed` (failed) |
| `done_files` | number | files written so far |
| `total_files` | number | all files, the table of contents counts as one |
| `message` | text or `null` | Reason for a failure, in the language of the request |
| `created_at` | timestamp | created |
| `finished_at` | timestamp or `null` | finished |
| `status_path` | text | Path for polling, with the same token |
| `file_path` | text or `null` | Path of the file, set as soon as it can be fetched |

### FolderExportStatus

State of a background job (new, #408).

| Value | Meaning |
|---|---|
| `queued` | waiting for the worker |
| `running` | being built, `done_files` shows the progress |
| `done` | finished, the file can be fetched via `file_path` as long as it is in the cache |
| `failed` | failed, `message` gives the reason |

### FolderExportFormat

What a job builds (new, #408).

| Value | Meaning |
|---|---|
| `pdf` | merged PDF of the folder |
| `zip` | ZIP with individual PDFs |
| `forscore` | forScore setlist (`.4ss`) with PDFs |

### FolderPiece

| Field | Type | Meaning |
|---|---|---|
| `number` | number | Number of the piece in the setlist, from 1 |
| `score_set_id` | UUID | Score set of the piece |
| `title` | text | Title |
| `files` | list of [FolderFile](#folderfile) | Parts of the user, empty if none fits |

### FolderFile

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the file |
| `score_set_id` | UUID | Score set of the file |
| `label` | text | Display name, for example `Trompete in B 2` |
| `filename` | text | Name of the download |
| `page_count` | number | Page count |
| `size_bytes` | number | Size in bytes |
| `download_path` | text | Path for fetching the PDF (`/api/v1/g/{slug}/scores/{id}/files/{file_id}`), with the same token |

---

## Stock import

### ImportResult

Response of `POST /g/{slug}/stock-import`.

| Field | Type | Meaning |
|---|---|---|
| `headers` | list of text | Column headings of the file |
| `mapping` | object (text to number) | Field key to the column index (from 0) that was used |
| `rows` | list of [ImportRow](#importrow) | Result per row |
| `importable` | number | Rows that would be created (`create` and `reuse`) |
| `errors` | number | Rows with `error` |
| `created` | number | score sets actually created, always 0 with `dry_run` |

### ImportRow

| Field | Type | Meaning |
|---|---|---|
| `row` | number | Row number as in a spreadsheet, the heading is row 1 |
| `action` | text | `create`, `reuse`, `skip` or `error` (meaning at the endpoint) |
| `messages` | list of text | Reasons and notes, in the language of the request |
| `values` | object (text to text) | the values read per field key, only non-empty ones |

---

## forScore sync

Models of `POST /g/{slug}/forscore-sync/read` and `POST /g/{slug}/forscore-sync`. The input models ([ForscoreSource](#forscoresource) with its parts) are also the response of `…/read`, the app sends them back unchanged.

### ForscoreSource

Content of a forScore file.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | text | yes | `backup` (`.4sb`) or `setlist` (`.4ss`) |
| `files` | list of [ForscoreFile](#forscorefile) | yes | the PDFs, at most 5000 |
| `setlists` | list of [ForscoreSetlist](#forscoresetlist) | yes | the setlists of the file |

### ForscoreFile

What forScore knows about a PDF. Texts at most 500 characters.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `file_path` | text | yes | Name of the PDF in forScore, setlist rows refer to it |
| `title` | text | yes | Title as in forScore, often with the part |
| `composer` | text? | no | Composer |
| `arranger` | text? | no | Arranger |
| `genre` | text? | no | Genre |
| `tags` | list of text | no | Keywords, default empty |
| `labels` | list of text | no | Labels, usually the instrument |
| `libraries` | list of text | no | forScore libraries of the PDF |
| `difficulty` | number? | no | 1 (easy) to 3 (hard) |
| `duration_seconds` | number? | no | Duration in seconds |
| `tempo_bpm` | number? | no | Tempo in beats per minute |
| `time_signature` | text? | no | Time signature, at most 5 characters, e.g. `6/8` |
| `musical_key` | text? | no | Key as an abbreviation, at most 4 characters, e.g. `Eb`, `F#m` |

### ForscoreSetlist

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name of the setlist |
| `library` | text? | no | Library of the setlist |
| `items` | list of [ForscoreSetlistItem](#forscoresetlistitem) | yes | Rows, at most 1000 per setlist and 20000 across all setlists of the source |

### ForscoreSetlistItem

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | Title of the row |
| `file_path` | text? | no | PDF of the row, `null` for a divider |
| `heading` | boolean | no | `true` for a divider, default `false` |

### SourceRead

Response of `POST /g/{slug}/forscore-sync/read`.

| Field | Type | Meaning |
|---|---|---|
| `source` | [ForscoreSource](#forscoresource) | Content of the file |
| `libraries` | list of [LibraryOut](#libraryout) | the libraries of the file |
| `library` | text? | suggested library: the one named like the group, otherwise the largest |
| `setlists` | list of number | suggested setlists (indexes): for an export its own, for a backup none |

### LibraryOut

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name of the library |
| `files` | number | PDFs in it |

### SyncRequest

Body of `POST /g/{slug}/forscore-sync`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `source` | [ForscoreSource](#forscoresource) | yes | as delivered by `…/read` |
| `library` | text? | no | Library whose PDFs count, `null` (default) for all |
| `setlists` | list of number | no | Indexes of the setlists to create, default empty |
| `decisions` | object (text to [WorkDecision](#workdecision)) | no | Decisions per `WorkOut.key`, default empty |
| `prefer_forscore` | boolean | no | take forScore's value for every differing field, default `false` |
| `dry_run` | boolean | no | `true` (default) only reports |

### WorkDecision

Decision for a work.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `score_set_id` | UUID? | no | Score set of the group that the work corresponds to. Omitted: automatic assignment. `null`: do not assign to any score set |
| `take` | list of text | no | Field names whose forScore value replaces a differing value (`ChangeOut.field`), default empty. Empty fields are always filled |

### SyncResultOut

Response of `POST /g/{slug}/forscore-sync`.

| Field | Type | Meaning |
|---|---|---|
| `library` | text? | Library used |
| `setlists` | list of [SetlistPlanOut](#setlistplanout) | the setlists as they will be created |
| `works` | list of [WorkOut](#workout) | the works of the file |
| `matched` | number | Works with status `matched` |
| `uncertain` | number | Works with status `uncertain` |
| `missing` | number | Works with status `missing` |
| `fields` | number | Values that are written (would be with `dry_run`) |
| `pieces_changed` | number | Pieces that received values, 0 with `dry_run` |
| `created_setlist_ids` | list of UUID | draft setlists created, empty with `dry_run` |

### WorkOut

A work of the file with all its PDFs.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable identifier, key in `decisions` |
| `title` | text | Title of the work |
| `composer` | text? | Composer |
| `parts` | list of text | Parts of the PDFs |
| `files` | number | Number of PDFs |
| `status` | text | `matched` (score set assigned), `uncertain` (candidates, none chosen) or `missing` (no score set, the work stays untouched) |
| `sure` | boolean | whether the best candidate is an unambiguous match |
| `score_set_id` | UUID? | assigned score set |
| `candidates` | list of [CandidateOut](#candidateout) | possible score sets |
| `changes` | list of [ChangeOut](#changeout) | Fields for which forScore has a value. Empty if `same_as` is set |
| `same_as` | text? | Title of another work in the file with the same score set. That other work carries the changes of both, the values are merged and counted only once. `null` if there is none |

### CandidateOut

| Field | Type | Meaning |
|---|---|---|
| `score_set_id` | UUID | Score set |
| `title` | text | Title |
| `composer` | text? | Composer |
| `archive_number` | text? | Archive number |
| `similarity` | number | Similarity, 0 to 100 |

### ChangeOut

A field for which forScore has a value.

| Field | Type | Meaning |
|---|---|---|
| `field` | text | Field name as it appears in `take` |
| `label` | text | Name for display |
| `tutti` | text | Value in Tutti, as displayed, empty without a value |
| `forscore` | text | Value from forScore, as displayed |
| `action` | text | `fill` (field was empty, gets filled), `keep` (Tutti value stays) or `take` (forScore value replaces the Tutti value) |

### SetlistPlanOut

A setlist of the file as it will be created (draft).

| Field | Type | Meaning |
|---|---|---|
| `index` | number | Index in `source.setlists` |
| `name` | text | Name of the setlist |
| `lines` | list of [PlanLineOut](#planlineout) | the rows |

### PlanLineOut

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `piece` or `heading` |
| `text` | text | Heading or note, for a piece the title of the work |
| `score_set_id` | UUID? | Score set of the piece |
| `work_key` | text? | `WorkOut.key` of the work |

---

## Import wizard

### ImportJobOut

A job of the import wizard.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the job |
| `filename` | text | Name of the uploaded file, for display only |
| `status` | [ImportJobStatus](#importjobstatus) | State |
| `progress` | number | Progress in percent, 0 to 100 |
| `message` | text? | short note on the step or the reason for a failure, in the language of the request |
| `page_count` | number | Pages of the PDF |
| `size_bytes` | number | Size in bytes |
| `created_at` | timestamp | when uploaded |
| `finished_at` | timestamp? | when finished or failed |
| `target_score_set_id` | UUID? | Score set to which the parts are to be added (chosen on upload), `null` without a target |
| `source` | text | `pdf` (ordinary upload) or `forscore` (PDF from a forScore setlist export, #390), default `pdf` |
| `setlist_id` | UUID? | Draft setlist of the forScore export that the score set goes into on confirmation, otherwise `null` |
| `queue_position` | number? | Place among the waiting jobs of the own group (`1` is the next), `null` except for `queued`. Other groups do not count: the server serves the groups in turn, a job waits for at most one job per other waiting group |

### Review

Response of `GET /g/{slug}/imports/{job_id}/review`.

| Field | Type | Meaning |
|---|---|---|
| `job` | [ImportJobOut](#importjobout) | the job |
| `suggested_title` | text? | suggested title |
| `suggested_composer` | text? | suggested composer |
| `suggested_arranger` | text? | suggested arranger |
| `suggestion_confidence` | number? | Confidence of the suggestions, 0 to 1 (0.9 with composer or arranger, 0.7 title only, 0.6 composer or arranger only), `null` without a suggestion |
| `suggested_piece_id` | UUID? | Piece in the catalog that is probably the same (usable as `piece_id`) |
| `target_score_sets` | list of [ReviewTarget](#reviewtarget) | Score sets the parts can be added to: the target chosen on upload first, then those of the group for the suggested piece |
| `parts` | list of [ReviewPart](#reviewpart) | parts found in PDF order |
| `instruments` | list of [ReviewInstrument](#reviewinstrument) | all instruments to choose from |
| `forscore` | [ForscoreFields](#forscorefields)? | Details from forScore, `null` for an ordinary PDF. On confirmation they go into the piece, in an existing one only into empty fields |

### ForscoreFields

What forScore says about the PDF of a setlist export (#390).

| Field | Type | Meaning |
|---|---|---|
| `title` | text? | Title in forScore, often with the part in it |
| `composer` | text? | Composer |
| `arranger` | text? | Arranger |
| `labels` | list of text | Labels in forScore, usually the instrument |
| `libraries` | list of text | Libraries in forScore, for display only |
| `genre` | text? | Genre |
| `tags` | list of text | Keywords |
| `difficulty` | text? | `leicht`, `mittel` or `schwer` |
| `duration_seconds` | number? | Duration in seconds |
| `tempo_bpm` | number? | Tempo in beats per minute |
| `time_signature` | text? | Time signature, e.g. `6/8` |
| `musical_key` | text? | Key as a code, e.g. `Eb` or `F#m` |

### ReviewPart

A part found by the wizard.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the part found (for display only, `ConfirmBody` works without it) |
| `position` | number | Order in the PDF, from 0 |
| `instrument_id` | UUID? | recognized instrument, `null` if nothing was recognized |
| `tuning` | text? | recognized tuning (new, #282) |
| `part` | text? | recognized part designation (new, #282) |
| `part_number` | number? | part number derived from `part`, `null` for designations without a number. Kept for older clients |
| `pages` | list of number | Pages of the PDF (from 1) that belong to the part |
| `confidence` | number | Confidence 0 to 1, the lowest value of its pages |
| `uncertain` | boolean | a human should take a look: no instrument or confidence below 0.9 |
| `vision_suggested` | boolean | the instrument was suggested by the optional image fallback (always also `uncertain`) |
| `header_text` | text | recognized text of the page header of the first page, lines separated by line breaks. Suitable as a preset for `learn_synonym` |

### ReviewInstrument

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the instrument |
| `name` | text | Name |
| `is_score` | boolean | is the score (has no part numbers) |

### ReviewTarget

A score set of the group to which parts can be added.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the score set (usable as `target_score_set_id`) |
| `title` | text | Title of the piece |
| `archive_number` | text? | Archive number |

### ConfirmBody

Request of `POST /g/{slug}/imports/{job_id}/confirm`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | for a new piece | Title of the new piece, otherwise ignored. Default empty |
| `composer` | text? | no | Composer of the new piece |
| `arranger` | text? | no | Arranger of the new piece |
| `archive_number` | text? | no | Archive number of a new score set |
| `piece_id` | UUID? | no | existing piece for a new score set |
| `target_score_set_id` | UUID? | no | existing score set of the group to which the parts are added. Takes precedence over `piece_id` |
| `parts` | list of [PartBody](#partbody) | yes | the parts as they look after the review |

### PartBody

A part on confirmation.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `instrument_id` | UUID? | yes, except with `discard` | Instrument of the part |
| `part` | text? | no | Part designation, at most 20 characters, ignored for the score (new, #282) |
| `tuning` | text? | no | Tuning, at most 20 characters, ignored for the score (new, #282) |
| `part_number` | number? | no | Part number 1 to 99, only for older clients. With `part`, `part` takes precedence |
| `pages` | list of number | yes | Pages of the PDF (from 1) for this part, each page in at most one part |
| `discard` | boolean | no | leave the part out, default `false` |
| `learn_synonym` | text? | no | Text (at most 60 characters) to be remembered as a synonym of the instrument |

### Confirmed

| Field | Type | Meaning |
|---|---|---|
| `score_set_id` | UUID | the score set that received the parts (new or existing) |

---

## Short links and labels

### LinkOut

Response of `GET /links/{code}`: where a short link leads.

| Field | Type | Meaning |
|---|---|---|
| `code` | text | The code in stored form, uppercase |
| `url` | text | Full address of the short link, as in the QR code |
| `kind` | text | Kind of the object, `<module>.<object>`, currently `noten.score_set` and `inventar.item` |
| `kind_label` | text | Name of the kind in the language of the request, e.g. `Notensatz` or `Gegenstand` |
| `group` | text | Short name (`slug`) of the object's group |
| `group_name` | text | Name of the group |
| `object_id` | UUID | ID of the object (for `noten.score_set` the `score_set_id`, also for offline sync) |
| `label` | text | Name of the object (for score sets the title) |
| `number` | text? | Archive or inventory number, `null` without one |
| `web_path` | text | Path of the page in the web interface, e.g. `/g/musterhausen/scores/<id>` |
| `api_path` | text | Path of the object in the API, e.g. `/api/v1/g/musterhausen/scores/<id>` |

### LayoutOut

A label format, element of `LayoutsOut.items`.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Value for `layout`, e.g. `a4-3x8` |
| `label` | text | Name in the language of the request |
| `label_width_mm` | number | Width of a label in millimeters |
| `label_height_mm` | number | Height of a label in millimeters |
| `per_page` | number | Labels per page, `start` is between 1 and this value |
| `sheet` | boolean | `true` for a sheet with several labels, `false` for a label printer |

### LayoutsOut

Response of `GET /labels/layouts`.

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [LayoutOut](#layoutout) | The formats |
| `default` | text | `key` that applies without `layout` |
| `max_labels` | number | Maximum number of labels in one PDF (1000) |

### LabelInput

Body of `POST /g/{slug}/scores/labels`. All fields are optional.

| Field | Type | Meaning |
|---|---|---|
| `layout` | text | Key from `GET /labels/layouts`, default the list's `default` |
| `start` | number 1 to 100 | Position of the first label on the sheet (rest of a partly used sheet), default 1; at most `per_page` of the format |
| `score_set_ids` | list of UUID | Selected score sets, at most 1000. If given, the filters do not apply |
| `query` | text | Search term like `q` of the score list, up to 200 characters |
| `composer` | text | Only this composer |
| `genre` | text | Only this genre |
| `status` | `complete`, `incomplete`, `missing` | Only score sets with this status |
| `loan` | `lent`, `overdue` | Only lent or overdue ones |
| `archive_from` | text | First archive number, inclusive; applies only to the filters, not to `score_set_ids` |
| `archive_to` | text | Last archive number, inclusive; applies only to the filters |

---

## Inventory

### ShareLevel

Level of a share of the inventory to another group, ascending. The effective access is the intersection with the member's own inventory permissions in the receiving group.

| Value | Meaning |
|---|---|
| `read` | View (at most `inventar.lesen`) |
| `issue` | View and issue (at most `inventar.lesen` and `inventar.ausgeben`) |
| `write` | View, issue, and edit (at most `inventar.lesen`, `inventar.ausgeben`, and `inventar.schreiben`) |

### ShareOut

A share between two groups of the same account. Response of `PUT /g/{slug}/inventory/shares`, element of [SharesOut](#sharesout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the share, for `DELETE /g/{slug}/inventory/shares/{share_id}` |
| `group_id` | UUID | Primary group that owns the items |
| `recipient_group_id` | UUID | Group that gets access |
| `category_id` | UUID? | Only this category of the primary group, `null` for the whole stock |
| `level` | [ShareLevel](#sharelevel) | Level of the share |

### SharesOut

Response of `GET /g/{slug}/inventory/shares`: the shares of a group in both directions.

| Field | Type | Meaning |
|---|---|---|
| `given` | list of [ShareOut](#shareout) | Shares this group has granted to other groups (`group_id` is this group) |
| `received` | list of [ShareOut](#shareout) | Effective shares from other groups to this group (`recipient_group_id` is this group). Shares from a group that has turned the module off are missing |

### ShareInput

Body of `PUT /g/{slug}/inventory/shares`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `recipient_group_id` | UUID | yes | Another group of the same account |
| `level` | [ShareLevel](#sharelevel) | yes | Level of the share |
| `category_id` | UUID? | no | A category of this group; if omitted or `null`, the whole stock |

### Condition

Condition of an object: of an item and of every loan at issue and return (inventory and sheet music, #492). "Retired" is not one of them; a retired item has `retired_on`. Responses always contain the value (key). The `condition` fields of the loans (`LoanInput`, `ReturnInput`, `IssueInput`, `LoanManyLineInput`, `LoanBatchInput`, `BatchLineInput`) also accept the German meaning instead of the value (case, spaces, `_`, `-`, and `.` are ignored, umlauts may also be spelled out, for example `Gut`, `sehr gut`, or `reparaturbeduerftig`); any other text is answered with `422`.

| Value | Meaning |
|---|---|
| `new` | New |
| `very_good` | Very good |
| `good` | Good |
| `used` | Used |
| `needs_repair` | Needs repair |
| `defective` | Defective |

### ItemFieldOut

An additional field of an area. Its value is in an item's `details` under `key`.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Key in `details`, for example `tuning` |
| `label` | text | Label in the language of the request, for example `Stimmung` |
| `max_length` | number | Maximum length of the value in characters |
| `listed` | boolean | The field has a closed list of values per category (`CategoryOut.value_options`, for `size` `size_options`). Another value is only allowed if the category names the key in `free_fields`. New optional field |
| `default_options` | list of text | Values a new category starts the field's list with when it is created without `value_options`, for example `["Herren", "Damen", "Unisex", "Kinder"]` for `cut` (#493). Empty without a default. New optional field |

### AreaOut

An area of the inventory with its additional fields. The areas are fixed.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | `instrument`, `clothing` (`uniform` until #494), `office`, `technology`, `event`, or `other` |
| `label` | text | Name in the language of the request, for example `Instrumente` |
| `prefix` | text | Prefix of the inventory numbers of items without a category |
| `fields` | list of [ItemFieldOut](#itemfieldout) | Additional fields of the area in the order of the form |

### CategoryOut

A category of the group in an area.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the category |
| `area` | text | Key of the area, see `AreaOut.key` |
| `name` | text | Name, unique within the area (case does not matter) |
| `number_prefix` | text | Prefix of the inventory numbers, for example `BL` |
| `position` | number | Order within the area |
| `fields` | list of [ItemFieldOut](#itemfieldout) | Additional fields of the category's area |
| `check_interval_months` | number? | Default inspection interval of the category in months (1 to 120), one of the values in `check_intervals`, `null` if none |
| `check_kinds` | list of text | Inspection kinds of the category in their order, for example `Elektroprüfung (DGUV V3)`, empty if none. Closed list for `ItemOut.check_kind` and `MaintenanceOut.check_kind`. New optional field |
| `check_intervals` | list of number | Inspection intervals in months (1 to 120), ascending, empty if none. Closed list for `ItemOut.check_interval_months`. If the category has neither inspection kinds nor inspection intervals, its items are not inspected (`ItemOut.checks_enabled` is `false`). New optional field |
| `size_options` | list of text | Sizes of the category in their order, empty if none. Closed list: for items, the server rejects another size with `422`, unless `size` is in `free_fields` |
| `free_fields` | list of text | Keys of the fields with a value list (`size`, `colour`, `cut`, `unit`; `unit` is called "Allow other units", #527) for which a value outside the list is allowed, empty if none. New optional field |
| `value_options` | object | Field key (for example `colour`) mapped to a list of texts: values the category allows for this field (closed list: for items, the server rejects another color with `422`, unless `colour` is in `free_fields`; likewise the cut under `cut`, #493). Under `unit` are the units other than "Stück", which is always allowed (#527). Empty if none. The sizes remain in `size_options`. New optional field |

### CategoriesOut

Response of `GET /g/{slug}/inventory/categories`.

| Field | Type | Meaning |
|---|---|---|
| `areas` | list of [AreaOut](#areaout) | All areas with additional fields |
| `categories` | list of [CategoryOut](#categoryout) | Categories of the group by area and `position` |

### CategoryInput

Body of `POST /g/{slug}/inventory/categories`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `area` | text | yes | Key of the area, an unknown one gives `422` |
| `name` | text | yes | Name, at most 100 characters, unique within the area (otherwise `409`) |
| `number_prefix` | text? | no | Prefix of the inventory numbers, at most 10 characters: an uppercase letter, then uppercase letters or digits. Empty or `null` takes the area's prefix |
| `check_interval_months` | number? | no | Default inspection interval in months, 1 to 120, `null` if none. If `check_intervals` is missing, the value is added to the list (clients before #488); otherwise it must be in `check_intervals`, else `422` |
| `check_kinds` | list of text | no | Default `[]`. Inspection kinds, at most 60 with at most 100 characters each, duplicates (case does not matter) are dropped |
| `check_intervals` | list of number | no | Default `[]`. Inspection intervals in months, at most 60, each 1 to 120 (otherwise `422`), duplicates are dropped |
| `size_options` | list of text | no | Sizes in their order, at most 60 entries with at most 20 characters each. Duplicates (case does not matter) are dropped, the order is kept. Only in areas with sizes, otherwise `422` |
| `free_fields` | list of text | no | Default `[]` (all lists closed). Keys of fields with a value list that allow values outside the list, at most 10. A key the area does not know as a field with a value list (for example `size` in an area without sizes) gives `422` |
| `value_options` | object | no | Field key mapped to a list of texts, at most 60 values per field. If omitted, the category starts with `ItemFieldOut.default_options` (for clothing the cuts, #493); if sent, only these lists apply. A key the area does not know as a field with a value list, a value that is too long, or too many values give `422`. `unit` is allowed in every area, a sent "Stück" is discarded (#527) |

### CategoryPatch

Body of `PATCH /g/{slug}/inventory/categories/{category_id}`. All fields are optional. For `name` and `number_prefix`, a missing field **and** `null` leave the value unchanged; they cannot be cleared. For `check_interval_months`, `check_kinds`, and `check_intervals`, a missing field keeps the value, `null` deletes it or empties the list. Existing inventory numbers do not change; items keep their inspection kind and inspection interval even if they are no longer in the list.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | no | New name, at most 100 characters, unique within the area (otherwise `409`) |
| `number_prefix` | text? | no | New prefix, rules as for [CategoryInput](#categoryinput) |
| `check_interval_months` | number? | no | Default inspection interval in months, 1 to 120. If the field is missing, it stays; `null` deletes it. Without `check_intervals` in the body, a new value is added to the list, otherwise it must be in it (`422`). If the previous default interval drops out of the list because of a new `check_intervals` and `check_interval_months` is missing, it is cleared |
| `check_kinds` | list of text? | no | As for [CategoryInput](#categoryinput), replaces the list. If the field is missing, it stays; `null` empties it |
| `check_intervals` | list of number? | no | As for [CategoryInput](#categoryinput), replaces the list. If the field is missing, it stays; `null` empties it |
| `size_options` | list of text? | no | As for [CategoryInput](#categoryinput). If the field is missing, it stays; `null` deletes the list. Items keep their sizes |
| `free_fields` | list of text? | no | As for [CategoryInput](#categoryinput). Replaces the stored keys. If the field is missing, it stays; `null` empties the list (all lists closed) |
| `value_options` | object? | no | As for [CategoryInput](#categoryinput). If the field is missing, it stays; `null` empties all lists except the size (`size_options`) and the units. If sent, it replaces the lists, the units only if the key `unit` is included (#527) |

### SizesOut

Response of `GET /g/{slug}/inventory/sizes`.

| Field | Type | Meaning |
|---|---|---|
| `area` | text | Key of the area, see `AreaOut.key` |
| `groups` | list of [SizeGroupOut](#sizegroupout) | One per category, by category name, items without a category last |

### SizeGroupOut

Stock of a category per designation and size.

| Field | Type | Meaning |
|---|---|---|
| `category_id` | UUID? | Id of the category, `null` for items without a category |
| `category_name` | text? | Name of the category |
| `shared` | boolean | The category belongs to a group that shares its items |
| `rows` | list of [SizeRowOut](#sizerowout) | By designation, then sizes in the order of the category (`size_options`), others after that |

### SizeRowOut

Stock of one part (items with the same designation) in one size.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Designation of the items, for example `Uniformjacke` |
| `size` | text? | The size, `null` for items without one |
| `total` | number | Pieces in use, a stock counts with its quantity |
| `free` | number? | Available pieces: neither issued nor in repair, not shared read-only; a stock with its quantity. `null` without `inventar.ausgeben` |
| `issued` | number? | Pieces with an open issue, regardless of which group issued them. `null` without `inventar.ausgeben` |
| `in_repair` | number? | Pieces with an open repair. `null` without `inventar.ausgeben` and without `inventar.schreiben` |

### ItemPurchaseOut

Purchase data of an item, only for members who may change it.

| Field | Type | Meaning |
|---|---|---|
| `purchase_date` | date? | Purchase date |
| `purchase_shop` | text? | Shop or dealer |
| `invoice_number` | text? | Invoice number |
| `purchase_cost` | number? | Price in euros with two decimal places |
| `receipt_filename` | text? | Name of the receipt, `null` without a receipt. The receipt is the document marked as the invoice of the purchase (`AttachmentOut.purchase_receipt`) |
| `receipt_content_type` | text? | Media type of the receipt |
| `receipt_size_bytes` | number? | Size of the receipt in bytes |
| `receipt_attachment_id` | UUID? | Id of the receipt under `attachments`, its file under `file_url`. `null` without a receipt. New optional field |

### ItemPurchaseInput

Purchase data in `ItemInput` and `ItemPatch`. Replaces all four fields, an omitted field is cleared, the receipt stays. A purchase date in the future gives `422`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `purchase_date` | date? | no | Purchase date |
| `purchase_shop` | text? | no | Shop from the group's shop list (`GET /g/{slug}/shops`), at most 200 characters. Another value gives `422`, unless the object already had it (#490) |
| `invoice_number` | text? | no | Invoice number, at most 200 characters |
| `purchase_cost` | number? | no | Price in euros, 0 to 99999999.99, at most two decimal places |

### ItemOut

An item as the member's group sees it, own or shared.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the item |
| `area` | text | Key of the area, see `AreaOut.key` |
| `number` | text | Inventory number, unique within the primary group (case does not matter), at most 32 characters |
| `name` | text | Designation |
| `category_id` | UUID? | Category, `null` if none. For a shared item, a category of the primary group |
| `category_name` | text? | Name of the category |
| `manufacturer` | text? | Manufacturer |
| `model` | text? | Model |
| `serial_number` | text? | Serial number |
| `quantity` | number | Quantity, 0 for an empty stock (all units written off as lost, #483), otherwise at least 1 |
| `unit` | text | Unit of the quantity, default `Stück` |
| `condition` | [Condition](#condition)? | Condition, `null` if unknown |
| `location` | text? | Location |
| `last_checked_on` | date? | Last inspection, entered by hand or set by a completed maintenance or inspection |
| `check_interval_months` | number? | Inspection interval of the item in months, `null` if none (then the category's default interval applies) |
| `check_kind` | text? | Inspection kind, one of the category's `check_kinds`, `null` if none. New optional field |
| `checks_enabled` | boolean | `true` if the category has inspection kinds or inspection intervals and the item is therefore inspected. Without a category or if `false`, `next_check_on` is always `null` and `never_checked` is always `false`. New optional field |
| `next_check_on` | date? | Next inspection (agreed date or `last_checked_on` plus interval), `null` without a date or interval and if `checks_enabled` is `false` |
| `never_checked` | boolean | `true` if the item (or its category) has an inspection interval but no inspection yet (`last_checked_on` empty, no agreed date); always `false` if `checks_enabled` is `false` |
| `in_repair` | boolean | `true` for an open or ongoing repair, also for shared items |
| `replacement_value` | number? | Replacement value in euros with two decimal places |
| `details` | object | Additional fields of the area, keys from `AreaOut.fields[].key`, values text |
| `instrument_id` | UUID? | Reference to an instrument in the instrument list, only in the area `instrument` |
| `note` | text? | Note |
| `retired_on` | date? | Day of retirement, `null` while in use |
| `retired_reason` | text? | Reason for retirement |
| `group_id` | UUID | Primary group that owns the item |
| `shared` | boolean | `true` if another group shares the item |
| `owner_name` | text? | Name of the primary group, only with `shared` |
| `share_level` | [ShareLevel](#sharelevel)? | Level of the share, `null` for own items |
| `permissions` | list of text | The member's inventory permissions on exactly this item, for shared items the intersection with the level, sorted |
| `purchase` | [ItemPurchaseOut](#itempurchaseout)? | Purchase data, only with `inventar.schreiben` in `permissions`, otherwise `null` |
| `issued` | boolean | `true` if the item is issued, even if another group issued it; for a stock, if at least one unit is out |
| `issued_until` | date? | Planned return of the open issue, `null` without an issue or without a date; for a stock the earliest date |
| `issued_quantity` | number | Units issued across all groups, 0 or 1 for a single item. New field |
| `free_quantity` | number | Units still free: `quantity` minus `issued_quantity`, never below 0. New field |
| `loan` | [LoanOut](#loanout)? | Open issue of a single item, only with `inventar.ausgeben` in `permissions` and only if the member's group issued it, otherwise `null`; always `null` for stocks, where `loans` is set |
| `loans` | list of [LoanOut](#loanout) | All open issues the member's group has made of this item (several for stocks), only with `inventar.ausgeben` in `permissions`, otherwise empty. New field |
| `parent_id` | UUID? | Main item of the set this item belongs to as a part, `null` without a set and if the group does not see the main item (share only for the part). New optional field |
| `part_ids` | list of UUID | Parts of the set whose main item this is, as far as the group sees them, by inventory number; empty without parts. New optional field |
| `short_code` | text? | Code of the short link (QR code), the address follows from `short_link_url` of `GET /server`. Only own items have it: retrieving the single item creates it, other responses show it as soon as it exists; otherwise and for shared items `null`. New optional field |
| `attachments` | list of [AttachmentOut](#attachmentout) | Photos for everyone who sees the item, documents only with `inventar.schreiben` in `permissions`; photos first, then by `position`. Empty without attachments. New optional field |
| `created_at` | timestamp | Created |
| `updated_at` | timestamp | Last changed |

### AttachmentKind

Kind of an attachment. It determines who sees it.

| Value | Meaning |
|---|---|
| `photo` | Photo (JPEG, PNG, WebP, HEIC), visible to everyone who sees the item, also for a share |
| `document` | Document (PDF or image): manual, invoice, inspection report, only visible with `inventar.schreiben` on the item |

### AttachmentOut

A photo or document of an item. Response of the attachment routes and element of `ItemOut.attachments`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the attachment |
| `kind` | text | `photo` (photo) or `document` (document, PDF or image) |
| `title` | text? | Title, `null` if none |
| `filename` | text | Name on download |
| `content_type` | text | Media type of the stored file: `image/jpeg`, `image/png`, `image/webp`, or `application/pdf` |
| `size_bytes` | number | Size of the stored file in bytes |
| `sha256` | text | Checksum of the stored file, hexadecimal. Same file, same value |
| `position` | number | Order among the attachments of the same kind |
| `is_cover` | boolean | The cover image for lists, at most one per item, always a photo |
| `purchase_receipt` | boolean | The document is the invoice of the purchase, at most one per item |
| `maintenance_id` | UUID? | Maintenance entry the attachment belongs to. Always `null` for a shared item |
| `file_url` | text | Path of the file (`…/attachments/{id}/file`), responds to `Range` |
| `preview_url` | text? | Path of the JPEG preview, `null` without a preview |
| `created_at` | timestamp | Uploaded |
| `updated_at` | timestamp | Last changed |

### AttachmentPatch

Body of `PATCH …/inventory/items/{item_id}/attachments/{attachment_id}`. Missing fields stay unchanged.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text? | no | Title, at most 200 characters, empty or `null` removes it |
| `position` | number? | no | Order, 0 to 10000 |
| `is_cover` | boolean? | no | `true` makes the photo the cover image, the previous one loses it. Only for photos |
| `purchase_receipt` | boolean? | no | `true` marks the document as the invoice of the purchase, `false` removes the mark. `true` only for documents |
| `maintenance_id` | UUID? | no | Maintenance entry of the same item, `null` removes the link. Only the primary group may set it |

### InventoryChangesOut

Response of `GET /g/{slug}/inventory/changes`.

| Field | Type | Meaning |
|---|---|---|
| `cursor` | text | Opaque cursor for the next call as `since`. The app stores it only after it has applied the page |
| `has_more` | bool | Another page follows immediately |
| `full` | bool | The response belongs to a full sync (started without `since`). After its last page (`has_more` false), the app deletes all items and categories that the full sync did not mention |
| `items` | list of [ItemOut](#itemout) | New or changed items, own and shared, including retired ones, in the form of the item list |
| `categories` | list of [CategoryOut](#categoryout) | New or changed categories, only the group's own |
| `deleted` | list of [InventoryDeletedOut](#inventorydeletedout) | Entries that are gone for the group |

### InventoryDeletedOut

An item or a category that the group no longer sees: deleted, moved, or no longer shared (a category only deleted).

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `item` or `category` |
| `id` | UUID | Id of the item or category |

### ItemPage

A page of the item list, response of `GET /g/{slug}/inventory/items`.

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [ItemOut](#itemout) | Items of the page |
| `total` | number | Number of all hits across all pages |
| `page` | number | Page, from 1 |
| `per_page` | number | Entries per page |

### ItemInput

Body of `POST /g/{slug}/inventory/items`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `area` | text | yes | Key of the area, an unknown one gives `422`. Cannot be changed later |
| `name` | text | yes | Designation, at most 200 characters |
| `number` | text? | no | Inventory number, at most 32 characters. If empty or omitted, the server assigns the next number after the category's prefix. One already taken gives `409` |
| `category_id` | UUID? | no | Category of the same group in the same area |
| `manufacturer` | text? | no | Manufacturer from the list of its area (`GET …/inventory/value-lists`), at most 200 characters. Another value gives `422` (#490) |
| `model` | text? | no | Model from the list of its manufacturer, needs a manufacturer, at most 200 characters. Another value gives `422` (#490) |
| `serial_number` | text? | no | At most 100 characters |
| `quantity` | number | no | 0 to 1000000, default 1; 0 is an empty stock (#483) |
| `unit` | text? | no | At most 20 characters, empty gives `Stück`. Otherwise a value from the category's `value_options.unit` (stored in its spelling), unless `unit` is in `free_fields`; without a category only `Stück`, otherwise `422` (#527) |
| `condition` | [Condition](#condition)? | no | Condition |
| `location` | text? | no | Location from the group's list, at most 200 characters. Another value gives `422` (#490) |
| `last_checked_on` | date? | no | Last inspection, not in the future |
| `check_interval_months` | number? | no | Inspection interval in months, one of the category's `check_intervals`, otherwise `422`; if empty, the category's default interval applies |
| `check_kind` | text? | no | Inspection kind, at most 100 characters, one of the category's `check_kinds` (spelling of the list), otherwise `422` |
| `replacement_value` | number? | no | Euros, 0 to 99999999.99, at most two decimal places |
| `details` | object | no | Additional fields of the area (keys from `AreaOut.fields`, value text or `null`), default `{}`. An unknown key gives `422` |
| `instrument_id` | UUID? | no | Instrument from the instrument list, only in the area `instrument` |
| `note` | text? | no | Note, at most 5000 characters |
| `purchase` | [ItemPurchaseInput](#itempurchaseinput)? | no | Purchase data |
| `parent_id` | UUID? | no | Main item of a set of the group: the new item is put into the set as a part right away, with the rules of `ItemPatch.parent_id`. If the set refuses it, the answer is `422` and nothing is created (#631). New optional field |

### PartsInput

Body of `POST /g/{slug}/inventory/items/{item_id}/parts` (new, #631).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `item_ids` | list of UUID | yes | Ids of the items that become parts of the set, 1 to 100, a repeated id counts once. All or nothing: if the set rejects an id, `422` with `detail` `{message, problems}` follows and nothing changes. `problems` has one entry `{item_id, label, error}` per rejected id (`label` is the inventory number, empty for an unknown or foreign id). An empty list or more than 100 ids gives `422` as a schema error |

### ItemPatch

Body of `PATCH /g/{slug}/inventory/items/{item_id}`. All fields are optional. A missing field stays unchanged, `null` clears the field. Exceptions: `name` and `quantity` cannot be cleared (`null` gives `422`), an empty or `null` number keeps the previous one, `unit` with `null` becomes `Stück`. There is no `area`; the area never changes. Lengths and value ranges as for [ItemInput](#iteminput).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | no | Designation, at most 200 characters |
| `number` | text? | no | Inventory number, at most 32 characters, one already taken gives `409` |
| `category_id` | UUID? | no | New category, `null` removes it. For a shared item only if the share still covers it, otherwise `422` |
| `manufacturer` | text? | no | Manufacturer, from the area's list; another value gives `422`, unless the item already had it (#490) |
| `model` | text? | no | Model, from the manufacturer's list; another value gives `422`, unless the item already had manufacturer and model (#490) |
| `serial_number` | text? | no | Serial number |
| `quantity` | number? | no | Quantity, 0 to 1000000 (0 is an empty stock, #483) |
| `unit` | text? | no | Unit, rules as for [ItemInput](#iteminput); the item's previous unit remains allowed (#527) |
| `condition` | [Condition](#condition)? | no | Condition |
| `location` | text? | no | Location, from the group's list; another value gives `422`, unless the item already had it (#490) |
| `last_checked_on` | date? | no | Last inspection, not in the future |
| `check_interval_months` | number? | no | Inspection interval in months, one of the category's `check_intervals`, `null` deletes it. A value sent unchanged that is no longer in the list stays; any other gives `422` |
| `check_kind` | text? | no | Inspection kind from the category's `check_kinds`, `null` deletes it. A value sent unchanged outside the list stays, any other gives `422` |
| `replacement_value` | number? | no | Replacement value in euros |
| `details` | object? | no | Replaces **all** additional fields, those not sent are cleared, `null` clears all |
| `instrument_id` | UUID? | no | Instrument, only in the area `instrument` |
| `note` | text? | no | Note |
| `purchase` | [ItemPurchaseInput](#itempurchaseinput)? | no | Replaces **all four** purchase data fields. If it is missing or `null`, the purchase data stay unchanged; the receipt always stays |
| `parent_id` | UUID? | no | Main item of a set, puts the item into it as a part, `null` takes it out. Only the primary group (otherwise `403`), rules and errors at the endpoint `PATCH /g/{slug}/inventory/items/{item_id}`. New optional field |

### RetireInput

Body of `POST /g/{slug}/inventory/items/{item_id}/retire`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `retired_on` | date? | no | Day of retirement, not in the future (otherwise `422`), today if omitted |
| `reason` | text? | no | Reason, at most 200 characters, for example `verkauft` |

### MaintenanceKind

Kind of a maintenance entry.

| Value | Meaning |
|---|---|
| `maintenance` | Maintenance |
| `repair` | Repair |
| `inspection` | Inspection |

### MaintenanceStatus

Status of a maintenance entry.

| Value | Meaning |
|---|---|
| `open` | open (for a repair: item `in_repair`) |
| `in_progress` | in progress (for a repair: item `in_repair`) |
| `done` | completed, `done_on` is set |
| `deferred` | deferred |

### MaintenanceOut

A maintenance, repair, or inspection entry of an item.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `item_id` | UUID | Item |
| `kind` | [MaintenanceKind](#maintenancekind) | Kind |
| `check_kind` | text? | Inspection kind of an inspection (`inspection`), one of the `check_kinds` of the item's category, otherwise `null`. New optional field |
| `status` | [MaintenanceStatus](#maintenancestatus) | Status |
| `description` | text | Damage or work |
| `reported_on` | date | Day of the report |
| `done_on` | date? | Day of completion, only with `done` |
| `result` | text? | Result |
| `provider` | text? | Company or person who did the work |
| `invoice_number` | text? | Invoice number |
| `cost` | number? | Cost in euros with two decimal places |
| `next_due_on` | date? | Agreed date of the next inspection, takes precedence over the interval as long as the entry is the most recent completed one |
| `note` | text? | Note |
| `report` | [ReportKind](#reportkind)? | set if a member reported the entry under "My equipment", otherwise `null` |
| `reported_by` | text? | Name of the reporting member, `null` without a report, if the member has left the group or belongs to another group |
| `reported_by_group` | text? | Name of the group that issued the item, if the reporting member belongs to a partner group (name then not visible), otherwise `null` |
| `report_text` | text? | Text of the report as the member sent it, immutable; `null` without a report. The member sees only this text, never `description` |
| `created_at` | timestamp | Created |
| `updated_at` | timestamp | Last changed |

### ReportKind

What a member reports about an item issued to them.

| Value | Meaning |
|---|---|
| `damage` | Damage |
| `loss` | Loss |

### MaintenanceInput

Body of `POST /g/{slug}/inventory/items/{item_id}/maintenance`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind) | yes | Kind |
| `status` | [MaintenanceStatus](#maintenancestatus) | no | Status, default `open` |
| `description` | text | yes | Damage or work, 1 to 500 characters |
| `reported_on` | date? | no | Day of the report, today if omitted, not in the future |
| `done_on` | date? | no | Required with `done`, otherwise empty, not before `reported_on` |
| `result` | text? | no | At most 5000 characters |
| `provider` | text? | no | At most 200 characters |
| `invoice_number` | text? | no | At most 200 characters |
| `cost` | number? | no | Euros, 0 to 99999999.99, at most two decimal places |
| `next_due_on` | date? | no | Agreed date of the next inspection |
| `note` | text? | no | At most 5000 characters |
| `check_kind` | text? | no | Inspection kind, at most 100 characters, only with `inspection` (discarded for other kinds): one of the `check_kinds` of the item's category, otherwise `422` |

### MaintenancePatch

Body of `PATCH /g/{slug}/inventory/maintenance/{maintenance_id}`. All fields optional, lengths and ranges as for [MaintenanceInput](#maintenanceinput). A missing field stays, `null` clears an optional field. `kind`, `status`, `description`, and `reported_on` cannot be cleared (`422`). The state after the change is validated.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind)? | no | Kind |
| `status` | [MaintenanceStatus](#maintenancestatus)? | no | Status |
| `description` | text? | no | Damage or work |
| `reported_on` | date? | no | Day of the report |
| `done_on` | date? | no | Day of completion |
| `result` | text? | no | Result |
| `provider` | text? | no | Company or person |
| `invoice_number` | text? | no | Invoice number |
| `cost` | number? | no | Cost in euros |
| `next_due_on` | date? | no | Agreed date of the next inspection |
| `note` | text? | no | Note |
| `check_kind` | text? | no | Inspection kind, rules as for [MaintenanceInput](#maintenanceinput); a value sent unchanged outside the list stays |

### DueItemOut

An entry of the "Due" list.

| Field | Type | Meaning |
|---|---|---|
| `urgency` | text? | `overdue` (overdue), `due` (due in 30 days or never inspected), or `null` if the item is only in repair |
| `item` | [ItemOut](#itemout) | the item |

### DueListOut

Response of `GET /g/{slug}/inventory/maintenance`.

| Field | Type | Meaning |
|---|---|---|
| `items` | list of [DueItemOut](#dueitemout) | overdue, due, then own items that are only in repair |

### InventoryImportResult

Response of `POST /g/{slug}/inventory/import/analyze` and `…/apply`.

| Field | Type | Meaning |
|---|---|---|
| `sheets` | [`SheetOut`](#sheetout)[] | Sheets with the mapping used |
| `items` | [`ItemRowOut`](#itemrowout)[] | what happens for each item |
| `loans` | [`LoanRowOut`](#loanrowout)[] | for each row of the loan sheet (role `loans`) |
| `maintenance` | [`MaintenanceRowOut`](#maintenancerowout)[] | for each row of the maintenance sheet (role `maintenance`) |
| `new_categories` | [`NewCategoryOut`](#newcategoryout)[] | Categories that are created |
| `new_locations` | text[] | Locations that are added to the list of locations |
| `new_manufacturers` | text[] | Manufacturers that are added to the list of their area, as `Instrumente: Yamaha`. New field (#490) |
| `new_models` | text[] | Models that are added to the list of their manufacturer, as `Instrumente · Yamaha: YTR-2330`. New field (#490) |
| `new_shops` | text[] | Shops that are added to the shop list. New field (#490) |
| `new_values` | [`NewValueOut`](#newvalueout)[] | Sizes, colors, and cuts that the import adds to the list of their category. The import never rejects them. New optional field |
| `importable` | number | new and to-be-updated items plus loans and maintenance entries of unchanged items |
| `errors` | number | Items, loan rows, and maintenance rows with an error |
| `outcome` | [`ImportOutcomeOut`](#importoutcomeout)? | quantities written, `null` for `analyze` |

### SheetOut

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Sheet name (for CSV the file name) |
| `role` | text | `items`, `area:<key>` (`instrument`, `clothing`, `office`, `technology`, `event`, `other`), `loans`, `maintenance` (maintenance and repairs), or `skip` |
| `headers` | text[] | Headings of the first row |
| `columns` | object | Column index (as text, from 0) mapped to field key, unmapped columns are missing |
| `rows` | number | Rows without the heading |
| `note` | text? | Reason why the sheet is skipped |

Field keys of the item sheets: `number`, `area`, `category`, `name`, `manufacturer`, `model`, `serial_number`, `quantity`, `unit`, `condition`, `location`, `last_checked_on`, `replacement_value`, `purchase_date`, `purchase_cost`, `purchase_shop`, `invoice_number`, `assigned_to`, `issued_on`, `due_on`, `note`, and the additional fields of the areas as `details.<key>` (`tuning`, `size`, `colour`, `cut`, `kind`). Loan sheet: `number`, `recipient`, `issued_on`, `due_on`, `returned_on`, `checked_by`, `condition_in`, `note`. Maintenance sheet: `number`, `reference`, `kind`, `description`, `reported_on`, `provider`, `cost`, `status`, `done_on`, `next_due_on`, `note`.

### ItemRowOut

| Field | Type | Meaning |
|---|---|---|
| `number` | text? | Inventory number from the file |
| `area` | text? | Key of the area, `null` if it cannot be determined (then `error`) |
| `name` | text | Designation |
| `action` | text | `create` (new), `update` (existing number is changed), `unchanged` (nothing to change), `error` (not imported) |
| `sources` | text[] | Sheet and row the item came from (`Sheet, row 5`, heading = row 1) |
| `errors` | text[] | Reasons for `error`, in the language of the request |
| `warnings` | text[] | Notes that do not stop the import, in the language of the request |
| `changes` | object | for `update`: field name in the language of the request mapped to `[old, new]` |
| `retire` | boolean | the item is retired |
| `loans` | [`LoanPlanOut`](#loanplanout)[] | Loans that are created |
| `maintenance` | [`MaintenancePlanOut`](#maintenanceplanout)[] | Maintenance entries that are created |

### LoanPlanOut

| Field | Type | Meaning |
|---|---|---|
| `recipient` | text | Name as it is stored (for a member, their display name) |
| `member` | boolean | the name matched exactly one member |
| `issued_on` | date | Day of issue |
| `due_on` | date? | planned return |
| `returned_on` | date? | `null` for an open loan |

### LoanRowOut

| Field | Type | Meaning |
|---|---|---|
| `source` | text | Sheet and row |
| `number` | text | Inventory number |
| `recipient` | text | Name as in the file |
| `action` | text | `create`, `skip`, or `error` |
| `messages` | text[] | Reasons, in the language of the request |

### MaintenancePlanOut

A maintenance entry that the import creates for an item.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [MaintenanceKind](#maintenancekind) | Kind |
| `status` | [MaintenanceStatus](#maintenancestatus) | Status |
| `description` | text | Damage or work |
| `reported_on` | date | Day of the report |
| `done_on` | date? | Day of completion |
| `provider` | text? | Company or person |
| `cost` | text? | Euros with cents as text, e.g. `120.50` |
| `next_due_on` | date? | Date of the next maintenance |
| `note` | text? | Note (with "Vorgang …" if the file names a case number) |

### MaintenanceRowOut

| Field | Type | Meaning |
|---|---|---|
| `source` | text | Sheet and row |
| `number` | text | Inventory number |
| `description` | text | Damage or work |
| `kind` | [MaintenanceKind](#maintenancekind)? | planned kind, `null` for `error` |
| `status` | [MaintenanceStatus](#maintenancestatus)? | planned status, `null` for `error` |
| `action` | text | `create`, `skip` (item retired or with an error, entry already exists), or `error` |
| `messages` | text[] | Reasons and notes, in the language of the request |

### NewCategoryOut

| Field | Type | Meaning |
|---|---|---|
| `area` | text | Key of the area |
| `name` | text | Name as in the file |
| `prefix` | text | Prefix of the inventory numbers, derived from the number |

### NewValueOut

| Field | Type | Meaning |
|---|---|---|
| `area` | text | Key of the area |
| `category` | text | Name of the category |
| `field` | text | Field key, for example `size` or `colour` |
| `value` | text | Value that is newly added to the list |

### ValueListOut

A list of manufacturers, models, or locations, response of `GET /g/{slug}/inventory/value-lists` (as a list) and `PUT …/value-lists/{kind}`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `manufacturer`, `model`, or `location` |
| `area` | text? | Key of the area for manufacturers and models, otherwise `null` |
| `manufacturer` | text? | the manufacturer for a list of models, otherwise `null` |
| `values` | text[] | the values in their order |

### ValueListIn

Request of `PUT /g/{slug}/inventory/value-lists/{kind}`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `area` | text? | for `manufacturer` and `model` | Key of the area; omit for `location` |
| `manufacturer` | text? | for `model` | Manufacturer, which must be in the area's manufacturer list (case does not matter, the spelling of the list applies) |
| `values` | text[] | yes | the values in their order, each at most 200 characters, at most 200 values; repeated values count once, empty deletes the list |

### ImportOutcomeOut

| Field | Type | Meaning |
|---|---|---|
| `created` | number | new items |
| `updated` | number | updated items |
| `retired` | number | retired items |
| `loans` | number | loans created |
| `maintenance` | number | maintenance entries created |
| `categories` | number | categories created |

### MyItemOut

An item issued to the requesting member. Element of the response of `GET /g/{slug}/inventory/mine` and `POST /g/{slug}/inventory/mine/confirm`. Contains only what a member may see, never purchase data, notes, or location.

| Field | Type | Meaning |
|---|---|---|
| `item_id` | UUID | Id of the item |
| `number` | text | Inventory number |
| `name` | text | Designation |
| `area` | text | Key of the area, see `AreaOut.key` |
| `area_label` | text | Name of the area in the language of the request |
| `category_name` | text or `null` | Name of the category |
| `manufacturer` | text or `null` | Manufacturer |
| `model` | text or `null` | Model |
| `serial_number` | text or `null` | Serial number |
| `details` | list of [MyItemDetailOut](#myitemdetailout) | filled-in additional fields of the area, in the order of the area, empty without entries |
| `quantity` | number | Units the member has of the item, summed over all handovers; above 1 only for stocks. `issued_on`, `due_on`, and `condition_out` are those of the loan with the earliest date. New field |
| `unit` | text | Unit of the quantity, for example "Stück". New field |
| `issued_on` | date | Day of issue |
| `due_on` | date or `null` | agreed return, `null` without an agreement |
| `overdue` | boolean | `true` if `due_on` is before today (local time of the instance) |
| `condition_out` | [Condition](#condition) or `null` | Condition at issue |
| `confirmed_at` | timestamp or `null` | when the member confirmed receipt and the loan terms, `null` before |
| `confirmed_terms` | text or `null` | confirmed text of the loan terms, as it was then; empty before confirmation and without terms |
| `terms` | [MyItemTermsOut](#myitemtermsout) or `null` | loan terms of the area that apply now, `null` if the group has none |
| `terms_digest` | text | SHA-256 of `terms.text` (for no terms, of the empty text) as 64 hex characters, comes back unchanged in `ConfirmLineInput` |
| `reports` | list of [MyReportOut](#myreportout) | the member's own reports of damage or loss for this item, newest first, empty without a report |

### MyReportOut

A report of damage or loss as the member who made it sees it. Response of `POST /g/{slug}/inventory/mine/{item_id}/reports` and element of `MyItemOut.reports`. Never contains cost, company, invoice, result, or note.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the maintenance entry |
| `kind` | [ReportKind](#reportkind) | Damage or loss |
| `kind_label` | text | `Schaden` or `Verlust` |
| `description` | text | Text of the report as the member sent it (never the work the inventory manager enters) |
| `reported_on` | date | Day of the report |
| `status` | [MaintenanceStatus](#maintenancestatus) | Status |
| `status_label` | text | Name of the status in the language of the request, e.g. `Offen` |
| `done_on` | date or `null` | Day of completion, `null` before |

### MyItemTermsOut

Loan terms in `MyItemOut.terms`.

| Field | Type | Meaning |
|---|---|---|
| `label` | text | Designation of the area the terms apply to |
| `text` | text | plain text of the terms, never empty |

### ConfirmInput

Body of `POST /g/{slug}/inventory/mine/confirm`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `items` | list of [ConfirmLineInput](#confirmlineinput) | yes | 1 to 200 items |

### ConfirmLineInput

An item the member confirms.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `item_id` | UUID | yes | Id of the item, open and issued to the member |
| `terms_digest` | text | yes | `terms_digest` from `MyItemOut`, as last read, 64 hex characters |

### MyItemDetailOut

A filled-in additional field in `MyItemOut.details`.

| Field | Type | Meaning |
|---|---|---|
| `label` | text | Name of the field in the language of the request, for example `Größe` |
| `value` | text | entered value |

## Inventory: Stocktaking

### CountSummaryOut

Status of a stocktaking.

| Field | Type | Meaning |
|---|---|---|
| `total` | number | Entries on the list |
| `checked` | number | checked-off entries |
| `unchecked` | number | entries still open |
| `found` | number | checked-off entries of which something was found |
| `missing` | number | checked-off entries of which nothing was found |
| `deviations` | number | checked-off entries with a deviating quantity |
| `added` | number | Entries that were not on the list at the start |

### CountOut

A stocktaking without entries.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `area` | text? | Key of the area, `null` for all |
| `location` | text? | Location, `null` for all |
| `scope` | text | Description of area and location in the language of the request |
| `note` | text? | Note |
| `started_at` | timestamp | Start |
| `started_by_id` | UUID? | User who started it |
| `finished_at` | timestamp? | `null` while the stocktaking is open |
| `finished_by_id` | UUID? | User who completed it |
| `summary` | [CountSummaryOut](#countsummaryout) | Status |

### CountDetailOut

All fields of [CountOut](#countout) (`id`, `area`, `location`, `scope`, `note`, `started_at`, `started_by_id`, `finished_at`, `finished_by_id`, `summary`), plus:

| Field | Type | Meaning |
|---|---|---|
| `entries` | list of [CountEntryOut](#countentryout) | Entries, by inventory number |

### CountEntryOut

An item of a stocktaking.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry (`count_entry_id`) |
| `item_id` | UUID? | `null` if the item has since been deleted |
| `number` | text | Inventory number at the start |
| `name` | text | Designation at the start |
| `unit` | text | Unit |
| `single` | boolean | Single item (found = 1, missing = 0), otherwise stock |
| `expected_quantity` | number | Expected quantity, 0 for an item not listed at first |
| `counted_quantity` | number? | `null` until the entry is checked off, 0 for missing |
| `state` | text | `open` (open), `found` (found), `missing` (missing), `deviation` (quantity deviates) |
| `condition` | [Condition](#condition)? | condition seen, written for all found items on completion; `null` for missing and open entries |
| `note` | text? | Note |
| `checked_at` | timestamp? | when checked off |
| `checked_by_id` | UUID? | who checked it off |

### CountInput

Body of `POST /g/{slug}/inventory/counts`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `area` | text? | no | Key of an area ([AreaOut](#areaout)), `null` for all |
| `location` | text? | no | Location as for the items (case does not matter), at most 200 characters |
| `note` | text? | no | Note, at most 5000 characters |

### CountEntryPatch

Body of `PATCH …/counts/{count_id}/entries/{count_entry_id}`. Only fields that are sent change.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `counted_quantity` | number? | no | counted quantity, at least 0; 0 means missing, `null` undoes the check-off; single items only 0 or 1 (otherwise `422`) |
| `condition` | [Condition](#condition)? | no | condition seen; only for found entries, otherwise `422`. A missing or not checked-off entry has no condition |
| `note` | text? | no | Note, at most 5000 characters |

### ItemLabelInput

Body of `POST /g/{slug}/inventory/labels`. All fields are optional.

| Field | Type | Meaning |
|---|---|---|
| `layout` | text | Key from `GET /labels/layouts`, default `default` of the list |
| `start` | number 1 to 100 | Position of the first label on the sheet, default 1; at most `per_page` of the format |
| `item_ids` | list of UUID | Selected items, at most 1000. If given, area, filter, and number range do not apply. Shared and foreign items are left out |
| `area` | text? | Key of the area (`instrument`, `clothing`, …), empty for all; unknown gives `422` |
| `query` | text | Search term of the item list, up to 200 characters |
| `category_id` | UUID? | Only this category |
| `condition` | [Condition](#condition)? | Only this condition |
| `location` | text | Only this location, up to 200 characters |
| `size` | text | Only this size, only in areas with sizes, up to 100 characters |
| `cut` | text | Only this cut (#493), only in areas with a cut (clothing), up to 100 characters |
| `name` | text | Exact name, case does not matter, up to 200 characters |
| `status` | `issued`, `available`, `repair`, `retired`, `all` | as for the item list; empty gives the items in use |
| `number_from` | text | First inventory number, inclusive; applies only to the filters, up to 64 characters |
| `number_to` | text | Last inventory number, inclusive; applies only to the filters, up to 64 characters |

### CountScanInput

Body of `POST …/counts/{count_id}/scan`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `inventory_number` | text | yes | Inventory number, address of a scanned QR code, or bare code of an own item, 1 to 300 characters (previously 32) |

### CountScanOut

| Field | Type | Meaning |
|---|---|---|
| `outcome` | text | `found` (checked off), `added` (not on the list, added with an expected quantity of 0), `already` (already checked off as found, unchanged; a previously missing entry counts as found), `quantity` (stock, quantity still to be entered) |
| `entry` | [CountEntryOut](#countentryout) | the entry |

### CountFinishInput

Body of `POST …/counts/{count_id}/finish`, optional.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `adopt_quantities` | boolean | no | whether the counted quantities of stocks replace the stored ones, default `false` |

### CountRetireInput

Body of `POST …/counts/{count_id}/retire`, optional. Not to be confused with [RetireInput](#retireinput) of the items.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `entry_ids` | list of UUID? | no | missing entries whose items are retired; `null` for all missing ones |

### CountRetireProblemOut

| Field | Type | Meaning |
|---|---|---|
| `entry_id` | UUID | Entry whose item could not be retired |
| `message` | text | Reason in the language of the request, for example issued |

### CountRetireOut

| Field | Type | Meaning |
|---|---|---|
| `retired` | list of UUID | Entries whose item was retired |
| `problems` | list of [CountRetireProblemOut](#countretireproblemout) | Entries that could not be retired |

## Organization

### ProjectKind

Kind of a project in the Organization module.

| Value | Meaning |
|---|---|
| `event` | Event, with event days (`event_starts_on`, `event_ends_on`) |
| `project` | Project without event days |

### ProjectStatus

Status of a project.

| Value | Meaning |
|---|---|
| `draft` | Draft |
| `planning` | In planning |
| `running` | Running |
| `done` | Completed |
| `cancelled` | Cancelled |

### MemberChoiceOut

A member of the group who can be made responsible for something (#455).

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID | Membership in the group |
| `name` | text | Display name of the member |

### ProjectOut

A project or event of the group.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the project |
| `name` | text | Name |
| `kind` | [ProjectKind](#projectkind) | Event or project |
| `description` | text? | Description |
| `location` | text? | Location |
| `starts_on` | date? | first day of planning |
| `ends_on` | date? | last day of planning |
| `event_starts_on` | date? | first day of the event, only for `event` |
| `event_ends_on` | date? | last day of the event, `null` for a single day |
| `status` | [ProjectStatus](#projectstatus) | Status |
| `closed_on` | date? | Day of completion or cancellation, set exactly for `done` and `cancelled` |
| `lead_membership_id` | UUID? | Lead as a member of the group |
| `lead_name` | text? | Name of the lead, that of the member or entered freely |
| `origin_project_id` | UUID? | Predecessor project: the one this was copied from, or the last project of its template |
| `origin_template_id` | UUID? | Template it was created from, `null` without a template or if it was deleted |
| `progress` | [ProgressOut](#progressout) | Progress of the tasks |
| `next_milestone` | [MilestoneBriefOut](#milestonebriefout)? | earliest milestone that has not yet been reached |

### ProgressOut

How far along the tasks of a project are. Dropped tasks do not count.

| Field | Type | Meaning |
|---|---|---|
| `done` | number | completed tasks |
| `open` | number | tasks still open |
| `total` | number | Tasks that count |
| `percent` | number | Share of completed ones in whole percent, 0 without tasks |

### MilestoneBriefOut

The next milestone of a project.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the milestone |
| `name` | text | Name |
| `due_on` | date | Day |
| `due_time` | text? | Time `HH:MM`, to a quarter hour |

### ProjectInput

Body of `POST /g/{slug}/organisation/projects`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `kind` | [ProjectKind](#projectkind) | no | Default `event` |
| `description` | text? | no | Description, at most 20000 characters |
| `location` | text? | no | Location, at most 200 characters |
| `starts_on`, `ends_on` | date? | no | Planning period, the end not before the start |
| `event_starts_on`, `event_ends_on` | date? | no | Event days, only for `event`, the end needs a start and is not before it |
| `status` | [ProjectStatus](#projectstatus) | no | Default `draft` |
| `closed_on` | date? | no | only with `done` or `cancelled`, not in the future; empty takes today |
| `lead_membership_id` | UUID? | no | Membership of the group; the member's name takes precedence over `lead_name` |
| `lead_name` | text? | no | freely entered name for someone without an account, at most 200 characters |

### ProjectPatch

Body of `PATCH /g/{slug}/organisation/projects/{project_id}`. All fields are optional, only fields that are sent change, `null` clears an optional field.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, not empty |
| `kind` | [ProjectKind](#projectkind) | new kind, no `null` |
| `description`, `location` | text? | as in `ProjectInput` |
| `starts_on`, `ends_on`, `event_starts_on`, `event_ends_on` | date? | as in `ProjectInput` |
| `status` | [ProjectStatus](#projectstatus) | new status, no `null`; `done` or `cancelled` closes the project |
| `closed_on` | date? | only with `done` or `cancelled`; empty keeps the day or takes today |
| `lead_membership_id`, `lead_name` | UUID?, text? | replace the lead together, see the `PATCH` endpoint |

### TaskStatus

Status of a task.

| Value | Meaning |
|---|---|
| `open` | open |
| `in_progress` | in progress |
| `done` | done |
| `dropped` | dropped, does not count in the progress; only the organizers can set it |

### TaskPriority

Importance of a task.

| Value | Meaning |
|---|---|
| `low` | low |
| `normal` | normal (default) |
| `high` | high |

### NoteOut

A note on a task.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the `note` event |
| `note` | text | Text of the note |
| `author` | text? | Name of the writer at the time of the note |
| `written_at` | timestamp | when it was written |

### PackageOut

A work package of a project.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the package |
| `project_id` | UUID | Project |
| `name` | text | Name |
| `description` | text? | Description |
| `position` | number | Place among the packages of the project, from 0 |
| `assignee_membership_id` | UUID? | responsible member |
| `assignee_name` | text? | Name of the responsible person, member or text |
| `starts_on` | date? | first day, set by hand |
| `ends_on` | date? | last day, set by hand |
| `progress` | [ProgressOut](#progressout) | Progress of the package's tasks |

### PackageInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/packages`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `description` | text? | no | at most 20000 characters |
| `assignee_membership_id` | UUID? | no | Membership of the group; the member's name takes precedence over `assignee_name` |
| `assignee_name` | text? | no | freely entered name for someone without an account, at most 200 characters |
| `starts_on`, `ends_on` | date? | no | the end not before the start |

### PackagePatch

Body of `PATCH /g/{slug}/organisation/packages/{package_id}`. All fields optional, only fields that are sent change, `null` clears an optional field.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, not empty, no `null` |
| `description`, `starts_on`, `ends_on` | text?, date? | as in `PackageInput` |
| `assignee_membership_id`, `assignee_name` | UUID?, text? | replace the person together |
| `position` | number | new place among the packages from 0, beyond the end goes to the end, no `null` |

### PlannedTaskOut

A task of a project with what it is waiting for (#445), for readers of the whole plan. Until #445 the model was called `TaskOut`, without the last two fields.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the task |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` if none |
| `title` | text | Title |
| `description` | text? | Description |
| `position` | number | Place among the tasks of its package, ascending |
| `assignee_membership_id` | UUID? | responsible member |
| `assignee_name` | text? | Name of the responsible person, member or text |
| `starts_on` | date? | first day |
| `start_time` | text? | Time `HH:MM`, to a quarter hour |
| `due_on` | date? | due on |
| `due_time` | text? | Time `HH:MM`, to a quarter hour |
| `status` | [TaskStatus](#taskstatus) | Status |
| `priority` | [TaskPriority](#taskpriority) | Importance |
| `overdue` | bool | open or in progress and due before today |
| `completed_at` | timestamp? | when completed, only set for `done` |
| `depends_on` | list of [DependencyOut](#dependencyout) | what the task is waiting for, in the order entered |
| `schedule_conflict` | list of text | Names of predecessors not yet completed that finish only after the task begins (the start is `starts_on`, otherwise `due_on`); only a hint, dates never move |

### TaskDetailOut

All fields of [PlannedTaskOut](#plannedtaskout) (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`, `depends_on`, `schedule_conflict`), plus:

| Field | Type | Meaning |
|---|---|---|
| `notes` | list of [NoteOut](#noteout) | Notes of the task, newest first |

### OpenTaskOut

All fields of [PlannedTaskOut](#plannedtaskout) (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`, `depends_on`, `schedule_conflict`), plus:

| Field | Type | Meaning |
|---|---|---|
| `project_name` | text | Name of the project |

### TaskInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/tasks`. The task is created open.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `description` | text? | no | at most 20000 characters |
| `package_id` | UUID? | no | Package of the same project; the task goes to the end |
| `assignee_membership_id` | UUID? | no | Membership of the group; the member's name takes precedence over `assignee_name` |
| `assignee_name` | text? | no | freely entered name, at most 200 characters |
| `starts_on`, `due_on` | date? | no | the end not before the start |
| `start_time`, `due_time` | text? | no | `HH:MM` on a quarter hour, needs the corresponding day |
| `priority` | [TaskPriority](#taskpriority) | no | Default `normal` |
| `depends_on` | list of [DependencyIn](#dependencyin) | no | what the task is waiting for, only tasks and milestones of the same project, without a cycle; default empty |

### TaskPatch

Body of `PATCH /g/{slug}/organisation/tasks/{task_id}`. All fields optional, only fields that are sent change, `null` clears an optional field.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | new title, no `null` |
| `description`, `starts_on`, `start_time`, `due_on`, `due_time` | as in `TaskInput` | Times off the quarter hour are answered with `422` |
| `package_id` | UUID? | another package of the project: the task goes to the end of this package; `null` takes it out of the package |
| `assignee_membership_id`, `assignee_name` | UUID?, text? | replace the person together |
| `priority` | [TaskPriority](#taskpriority) | no `null` |
| `status` | [TaskStatus](#taskstatus) | no `null`; `done` records time and person |
| `position` | number | new place among the tasks of its package from 0, no `null` |
| `depends_on` | list of [DependencyIn](#dependencyin)? | replaces the whole list, `[]` or `null` clears it |

### NoteInput

Body of the `…/notes` routes.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `note` | text | yes | Text of the note, not empty, at most 2000 characters |

### DependencyKind

What an entry of `depends_on` points to (#445).

| Value | Meaning |
|---|---|
| `task` | a task |
| `milestone` | a milestone |

### DependencyIn

An entry of `depends_on` when sending: a task or a milestone of the same project.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [DependencyKind](#dependencykind) | yes | `task` or `milestone` |
| `id` | UUID | yes | Id of the task or milestone |

### DependencyOut

An entry of `depends_on` in responses. All fields of [DependencyIn](#dependencyin) (`kind`, `id`), plus:

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Title of the task or name of the milestone |
| `finished` | bool | Task completed or dropped, milestone reached |

### MilestoneState

State of a milestone (#445).

| Value | Meaning |
|---|---|
| `open` | open, the day is not over yet |
| `reached` | reached (`reached_on` set; for the event day: the day has come) |
| `overdue` | not reached and the day is over |

### MilestoneOut

A milestone of a project or the fixed event day.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID? | Id, `null` for the event day |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` if none |
| `name` | text | Name, for the event day "Event day" |
| `due_on` | date | Day |
| `due_time` | text? | Time `HH:MM`, to a quarter hour |
| `reached_on` | date? | Day it was reached, `null` while open |
| `state` | [MilestoneState](#milestonestate) | State |
| `fixed` | bool | `true` for the event day: comes from the project, can be neither changed nor deleted here |
| `depends_on` | list of [DependencyOut](#dependencyout) | what it is waiting for |
| `open_task_ids` | list of UUID | open tasks that lead to it, the one due first first |
| `schedule_conflict` | list of text | Names of predecessors not yet completed that finish only after its day; only a hint |

### MilestoneInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/milestones`. The milestone is created open.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `due_on` | date | yes | Day |
| `due_time` | text? | no | `HH:MM` on a quarter hour |
| `package_id` | UUID? | no | Package of the same project |
| `depends_on` | list of [DependencyIn](#dependencyin) | no | what it is waiting for, default empty |

### MilestonePatch

Body of `PATCH /g/{slug}/organisation/milestones/{milestone_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, no `null` |
| `due_on` | date | new day, no `null` |
| `due_time` | text? | `null` removes the time |
| `package_id` | UUID? | another package of the project, `null` if none |
| `reached_on` | date? | Day it was reached, not in the future; `null` reopens it |
| `depends_on` | list of [DependencyIn](#dependencyin)? | replaces the whole list, `[]` or `null` clears it |

### TimelineScale

Unit of the timeline's axis (#446).

| Value | Meaning |
|---|---|
| `day` | Days, up to a span of 31 days |
| `week` | Weeks, up to 180 days |
| `month` | Months, above that |

### RowState

State of a timeline row.

| Value | Meaning |
|---|---|
| `done` | Task completed; package whose counted tasks are all completed |
| `in_progress` | Task in progress; package where something is completed or running |
| `open` | open |
| `overdue` | still to do and the day is over; package with an overdue task or an expired end |
| `dropped` | Task dropped (tasks only) |
| `reached` | Milestone reached (milestones only) |

### TimelineRowOut

A row of the timeline: work package, task, or milestone with a calculated period.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `package`, `task`, or `milestone` |
| `id` | UUID | Id of the package, task, or milestone |
| `name` | text | Name, for tasks the title |
| `level` | number | 0 for packages and entries without a package, 1 within a package |
| `package_id` | UUID? | Package of a task or milestone, `null` without one and for packages |
| `starts_on` | date? | first day: for tasks the start day, otherwise the due day; for milestones the day; for packages the day set, otherwise the earliest day of their tasks and milestones; `null` without a day |
| `ends_on` | date? | last day inclusive: for tasks the due day, otherwise the start day; for packages the day set, otherwise the latest day of the contents; `null` without a day |
| `start_time` | text? | Time of the first day of a task, `HH:MM` |
| `end_time` | text? | Time of the due day of a task or of the day of a milestone, `HH:MM` |
| `state` | [RowState](#rowstate) | State; for tasks `done`, `in_progress`, `open`, `overdue`, `dropped`, for milestones `reached`, `open`, `overdue` |
| `assignee` | text? | Responsible person of a package or task |
| `progress` | [ProgressOut](#progressout)? | completed and counted tasks of a package, `null` for tasks and milestones |
| `schedule_conflict` | list of text | Names of uncompleted predecessors that end after the row begins; only a hint |

### TimelineLinkOut

A dependency between two rows, an arrow in the app.

| Field | Type | Meaning |
|---|---|---|
| `predecessor` | [DependencyIn](#dependencyin) | what is waited for (`kind` `task` or `milestone`, `id`) |
| `successor` | [DependencyIn](#dependencyin) | what waits |
| `violated` | bool | the successor begins before the uncompleted predecessor ends |

### TimelineOut

Response of `GET /g/{slug}/organisation/projects/{project_id}/timeline`.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `today` | date | today in the instance's time zone |
| `first_day` | date? | first day of the axis: earliest day from rows, event, and planning period; `null` if nothing has a day |
| `last_day` | date? | last day of the axis; up to today as long as the project is not completed or cancelled |
| `scale` | [TimelineScale](#timelinescale)? | Unit of the axis, `null` if nothing has a day |
| `event_starts_on` | date? | first event day |
| `event_ends_on` | date? | last event day |
| `rows` | list of [TimelineRowOut](#timelinerowout) | Rows in chart order |
| `dependencies` | list of [TimelineLinkOut](#timelinelinkout) | Dependencies as arrows |

### MyTaskOut

A task of the member. All fields of [PlannedTaskOut](#plannedtaskout) except `depends_on` and `schedule_conflict` (`id`, `project_id`, `package_id`, `title`, `description`, `position`, `assignee_membership_id`, `assignee_name`, `starts_on`, `start_time`, `due_on`, `due_time`, `status`, `priority`, `overdue`, `completed_at`): whoever sees only their own tasks does not see the other tasks of the plan. Plus:

| Field | Type | Meaning |
|---|---|---|
| `project_name` | text | Name of the project |
| `notes` | list of [NoteOut](#noteout) | Notes of the task, newest first |

### MyTasksOut

Response of `GET /g/{slug}/organisation/mine`.

| Field | Type | Meaning |
|---|---|---|
| `open` | list of [MyTaskOut](#mytaskout) | open and running tasks of projects that are not over, the next one due first |
| `recently_done` | list of [MyTaskOut](#mytaskout) | tasks completed in the last 14 days, the most recently completed first |
| `checklist_items` | list of [MyChecklistItemOut](#mychecklistitemout) | checklist items assigned to the member in projects that are not over, open ones first (new, #447) |
| `shifts` | list of [MyShiftOut](#myshiftout) | shifts and responsibilities of the member in the shift plans of projects that are not over, from today by day and time (new, #541) |

### OrganisationChangesOut

Response of `GET /g/{slug}/organisation/changes` (#451).

| Field | Type | Meaning |
|---|---|---|
| `cursor` | text | Opaque cursor for the next call as `since`. The app stores it only after it has applied the page |
| `has_more` | bool | Another page follows immediately |
| `full` | bool | The response belongs to a full sync. After its last page (`has_more` false), the app deletes all planning objects that the full sync did not mention |
| `projects` | list of [SyncProjectOut](#syncprojectout) | New or changed projects |
| `packages` | list of [SyncPackageOut](#syncpackageout) | New or changed work packages |
| `tasks` | list of [SyncTaskOut](#synctaskout) | New or changed tasks |
| `milestones` | list of [SyncMilestoneOut](#syncmilestoneout) | New or changed milestones (without the fixed event day, which comes from the project) |
| `checklists` | list of [SyncChecklistOut](#syncchecklistout) | New or changed checklists |
| `checklist_items` | list of [ChecklistItemOut](#checklistitemout) | New or changed checklist items, also after a check mark |
| `notes` | list of [ProjectNoteOut](#projectnoteout) | New or changed notes |
| `documents` | list of [DocumentOut](#documentout) | New or changed documents and photos, the files via `file_url` |
| `shift_days` | list of [SyncShiftDayOut](#syncshiftdayout) | New or changed days of the shift plan |
| `shift_areas` | list of [SyncShiftAreaOut](#syncshiftareaout) | New or changed areas of the shift plan |
| `shifts` | list of [SyncShiftOut](#syncshiftout) | New or changed shifts |
| `shift_assignments` | list of [SyncShiftAssignmentOut](#syncshiftassignmentout) | New or changed places in shifts, with names only; they also come again when the displayed name changes |
| `shift_roles` | list of [SyncShiftRoleOut](#syncshiftroleout) | New or changed people in charge, first and last, with names only; they also come again when the displayed name changes |
| `feedback` | list of [SyncFeedbackOut](#syncfeedbackout) | New or changed feedback entries (#620), only those the account noted itself, never those of other members |
| `deleted` | list of [OrganisationDeletedOut](#organisationdeletedout) | Deleted objects; a deleted project takes everything in it with it, a deleted checklist its items; rows of the shift plan always appear individually |

### OrganisationDeletedOut

An object of the planning that was deleted or that the group no longer has.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `project`, `package`, `task`, `milestone`, `checklist`, `checklist_item`, `note`, `document`, `shift_day`, `shift_area`, `shift`, `shift_assignment`, `shift_role`, or `feedback` |
| `id` | UUID | Id of the object |

### SyncProjectOut

A project as the app keeps it offline, without the page figures (progress, next milestone).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the project |
| `name` | text | Name |
| `kind` | [ProjectKind](#projectkind) | `event` with event days, `project` without |
| `description` | text? | Description |
| `location` | text? | Location |
| `starts_on` | date? | first day of planning |
| `ends_on` | date? | last day of planning |
| `event_starts_on` | date? | first day of the event, only for `event` |
| `event_ends_on` | date? | last day of the event, `null` for a single day |
| `status` | [ProjectStatus](#projectstatus) | Status |
| `closed_on` | date? | Day of completion or cancellation |
| `lead_membership_id` | UUID? | Lead as a member of the group |
| `lead_name` | text? | Name of the lead, member or entered freely |
| `updated_at` | timestamp | last change |

### SyncPackageOut

A work package as the app keeps it offline, without progress.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the package |
| `project_id` | UUID | Project |
| `name` | text | Name |
| `description` | text? | Description |
| `position` | number | Place among the packages of the project, from 0 |
| `assignee_membership_id` | UUID? | responsible member |
| `assignee_name` | text? | Name of the responsible person, member or text |
| `starts_on` | date? | first day, set by hand |
| `ends_on` | date? | last day, set by hand |

### SyncTaskOut

A task as the app keeps it offline. Without `overdue`: that depends on the day and would go stale offline; the app derives it from `status` and `due_on`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the task |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` if none |
| `title` | text | Title |
| `description` | text? | Description |
| `position` | number | Place among the tasks of its package, ascending |
| `assignee_membership_id` | UUID? | responsible member |
| `assignee_name` | text? | Name of the responsible person, member or text |
| `starts_on` | date? | first day |
| `start_time` | text? | Time `HH:MM`, to a quarter hour |
| `due_on` | date? | due on |
| `due_time` | text? | Time `HH:MM`, to a quarter hour |
| `status` | [TaskStatus](#taskstatus) | Status |
| `priority` | [TaskPriority](#taskpriority) | Importance |
| `completed_at` | timestamp? | when completed, only set for `done` |
| `depends_on` | list of [SyncDependencyOut](#syncdependencyout) | what the task is waiting for, in the order entered |

### SyncDependencyOut

A task or a milestone of the same project that a task or a milestone is waiting for in the offline sync.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [DependencyKind](#dependencykind) | `task` or `milestone` |
| `id` | UUID | Id of the task or milestone being waited for |

### SyncMilestoneOut

A stored milestone as the app keeps it offline, without state and conflicts.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` if none |
| `name` | text | Name |
| `due_on` | date | Day |
| `due_time` | text? | Time `HH:MM`, to a quarter hour |
| `reached_on` | date? | Day it was reached, `null` while open |
| `depends_on` | list of [SyncDependencyOut](#syncdependencyout) | what it is waiting for |

### SyncChecklistOut

A checklist as the app keeps it offline; its items come as separate entries in `checklist_items`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` for the project |
| `name` | text | Name |
| `position` | number | Place among the lists of the project from 0 |

### SyncShiftDayOut

A day of a project's shift plan as the app keeps it offline.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the day |
| `project_id` | UUID | Project |
| `day` | date | Day |
| `kind` | [ShiftDayKind](#shiftdaykind) | `setup` (setup), `event`, or `teardown` (teardown) |
| `title` | text? | Title of the day |

### SyncShiftAreaOut

An area of the shift plan, e.g. cash desk or dishwashing.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the area |
| `project_id` | UUID | Project |
| `name` | text | Name |
| `position` | number | Place in the order of the columns |
| `color` | text? | `blau`, `orange`, `gruen`, `akzent`, or `null` |
| `location` | text? | Place for the info sheets (#607), `null`: the project's place |
| `hint` | text? | Hint for the info sheets (#607) |

### SyncShiftOut

A shift of an area on a day; its places come as separate entries in `shift_assignments`. Without the page figures (filled places, gaps); the app calculates them from the places.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the shift |
| `project_id` | UUID | Project |
| `day_id` | UUID | Day |
| `area_id` | UUID | Area |
| `starts_at` | time | Start |
| `ends_at` | time? | End; earlier than the start means the next day, `null` for `until_close` |
| `until_close` | bool | lasts "until close" |
| `needed` | number | helpers needed |
| `label` | text? | Name of the shift, e.g. `Aufbau Zelt` |
| `version` | number | Version of the shift; send it back on changes, if stale the server answers with `409` |

### SyncShiftAssignmentOut

A filled place of a shift: a person with a name or a placeholder of a group. Without phone, email, and notes from the helper directory.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the place |
| `shift_id` | UUID | Shift |
| `kind` | text | `person`, `placeholder`, or `deleted` (person deleted from the helper directory) |
| `name` | text | Name of the person (for a linked member their display name), of the placeholder, or `Person gelöscht` |
| `person_id` | UUID? | Person of the helper directory, otherwise `null` |
| `membership_id` | UUID? | Member the person is linked to |
| `placeholder` | text? | Name of the group a placeholder stands for |
| `places` | number | occupied places, more than 1 only for a placeholder |
| `starts_at` | time? | own start within the shift, `null` for the whole one |
| `ends_at` | time? | own end within the shift, `null` for the whole one |
| `tentative` | bool | scheduled as "tentative" (shown with "?") |

### SyncShiftRoleOut

A responsibility on a day: in charge of an area, first or last, with names only.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `day_id` | UUID | Day |
| `area_id` | UUID? | Area, `null` for the whole event |
| `kind` | [ShiftRoleKind](#shiftrolekind) | `lead` (in charge), `first`, or `last` |
| `name` | text? | Name of the person or member; `null` as long as only a function is named (even if the person was deleted or the member left and the function remains), `Person gelöscht` if nothing of that remains |
| `person_id` | UUID? | Person of the helper directory |
| `membership_id` | UUID? | named member or the one the person is linked to |
| `role` | text? | Function, e.g. `Thekenchef` |

### SyncFeedbackOut

A feedback entry of the account syncing (#620), without photos and merged entries: photos come in `documents` with `feedback_id` (only when the account may see the entry), a merged entry names its target in `merged_into_id`.

| Field | Type | Meaning |
|---|---|---|
| `id`, `project_id` | UUID | Entry and project |
| `client_id` | UUID? | Id the app chose |
| `text` | text | The entry |
| `category`, `importance`, `status`, `phase` | as in [FeedbackOut](#feedbackout) | |
| `package_id`, `task_id`, `shift_id` | UUID? | Links |
| `merged_into_id` | UUID? | Entry this one was merged into |
| `author_name` | text? | Who noted it |
| `noted_at` | timestamp | When it was noted |
| `applied_template_id`, `applied_at`, `applied_change_summary` | as in [FeedbackOut](#feedbackout) | Change of the template made from the entry |
| `updated_at` | timestamp | last changed |

### MyChecklistItemOut

A checklist item of the member. All fields of [ChecklistItemOut](#checklistitemout) (`id`, `checklist_id`, `title`, `position`, `at_time`, `assignee_membership_id`, `assignee_name`, `checked`, `checked_at`, `checked_by_name`), plus:

| Field | Type | Meaning |
|---|---|---|
| `checklist_name` | text | Name of the checklist |
| `project_id` | UUID | Project |
| `project_name` | text | Name of the project |

### MyShiftOut

A shift or responsibility of the member in the shift plan (#541), read-only.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `project_name` | text | Name of the project |
| `day` | date | Day of the plan |
| `kind` | text | `shift` for a place in a shift, otherwise the responsibility: `lead`, `first`, or `last` |
| `title` | text | Area of the shift or name of the responsibility, as on the page |
| `time_text` | text | Time of the shift (the member's own, if set), empty for a responsibility |
| `shift_id` | UUID? | the shift, `null` for a responsibility |
| `tentative` | boolean | scheduled as "tentative" |

### ShiftDayKind

Kind of a day in the shift plan.

| Value | Meaning |
|---|---|
| `setup` | Setup |
| `event` | Event |
| `teardown` | Teardown |

### SheetFormat

Paper format of the info sheets (query `format`).

| Value | Meaning |
|---|---|
| `a5` | A5, two sheets on A4 landscape with cut marks (default) |
| `a4` | A4, one per page |

### ShiftRoleKind

Kind of a responsibility on a day.

| Value | Meaning |
|---|---|
| `lead` | in charge of an area |
| `first` | First |
| `last` | Last |

### ShiftFiguresOut

Counted places (#541).

| Field | Type | Meaning |
|---|---|---|
| `needed` | number | places needed |
| `firm` | number | places firmly filled by people |
| `tentative` | number | places filled "tentatively" by people |
| `placeholders` | number | places held by placeholders of a group |
| `open` | number | places still free |
| `over` | number | places filled beyond the need |
| `shifts` | number | number of shifts counted |

### ShiftDayOut

A day of the shift plan.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `day` | date | Day |
| `kind` | [ShiftDayKind](#shiftdaykind) | Setup, event, or teardown |
| `title` | text? | Title of the day |

### ShiftAreaOut

An area of the shift plan, for example cash desk or dishwashing.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name |
| `position` | number | Place in the order of the columns |
| `color` | text? | `blau`, `orange`, `gruen`, `akzent`, or `null` |
| `location` | text? | Place on the info sheets (#607), `null` for the project's location |
| `hint` | text? | Hint on the info sheets, e.g. "Eingang über den Hof" |

### ShiftAssignmentOut

A filled place: a person from the directory or a placeholder.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the assignment |
| `person_id` | UUID? | Person from the directory, `null` for a placeholder or a person who has since been deleted |
| `name` | text | Name of the person or placeholder, "Person gelöscht" after deletion |
| `kind` | text | `person`, `placeholder`, or `deleted` |
| `placeholder` | text? | Name of the group a placeholder stands for |
| `places` | number | occupied places, more than 1 only for a placeholder |
| `starts_at` | time? | own start within the shift, `null` for the whole shift |
| `ends_at` | time? | own end within the shift, `null` for the whole shift |
| `tentative` | boolean | scheduled as "tentative" (the interface shows a "?") |

### ShiftOut

A shift of an area on a day with its places.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Day |
| `area_id` | UUID | Area |
| `starts_at` | time | Start |
| `ends_at` | time? | End; earlier than the start means the next day, `null` for `until_close` |
| `until_close` | boolean | lasts "until close" |
| `needed` | number | places needed |
| `label` | text? | Name of the shift, for example "Aufbau Zelt" |
| `version` | number | send it back on changes, a different one gives `409` |
| `assignments` | list of [ShiftAssignmentOut](#shiftassignmentout) | filled places |
| `figures` | [ShiftFiguresOut](#shiftfiguresout) | Figures of this shift |

### ShiftRoleOut

A responsibility of a day: in charge of an area, first or last.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Day |
| `area_id` | UUID? | Area, `null` for the whole event |
| `kind` | [ShiftRoleKind](#shiftrolekind) | `lead` (in charge), `first`, or `last` |
| `person_id` | UUID? | Person from the directory |
| `membership_id` | UUID? | Member |
| `name` | text? | Name of the person or member, `null` while open |
| `role` | text? | Function, for example "Thekenchef" |

### ShiftSummaryOut

Figures of the plan overall, per day, and per area.

| Field | Type | Meaning |
|---|---|---|
| `total` | [ShiftFiguresOut](#shiftfiguresout) | overall |
| `by_day` | object | Figures per day id, values [ShiftFiguresOut](#shiftfiguresout) |
| `by_area` | object | Figures per area id, values [ShiftFiguresOut](#shiftfiguresout) |

### ShiftPlanOut

A project's whole shift plan, response of `GET …/projects/{project_id}/shift-plan`.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `days` | list of [ShiftDayOut](#shiftdayout) | Days |
| `areas` | list of [ShiftAreaOut](#shiftareaout) | Areas |
| `shifts` | list of [ShiftOut](#shiftout) | Shifts by day and start |
| `roles` | list of [ShiftRoleOut](#shiftroleout) | Responsibilities |
| `summary` | [ShiftSummaryOut](#shiftsummaryout) | Figures |

### ShiftDutyOut

A shift or responsibility of a person.

| Field | Type | Meaning |
|---|---|---|
| `day` | date | Day |
| `title` | text | Area of the shift or name of the responsibility |
| `time_text` | text | Time, the person's own if set, empty for a responsibility |
| `shift_id` | UUID? | the shift, `null` for a responsibility |
| `shift_role_id` | UUID? | the responsibility, `null` for a shift |
| `tentative` | boolean | scheduled as "tentative" |
| `overlaps` | boolean | overlaps with another shift of the same person |

### ShiftPersonOut

A person of the plan with their shifts and responsibilities.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name |
| `person_id` | UUID? | Person from the directory, `null` for a member |
| `shifts` | number | Number of shifts, responsibilities not counted |
| `duties` | list of [ShiftDutyOut](#shiftdutyout) | Shifts and responsibilities |

### ShiftDayInput

Body of `POST …/projects/{project_id}/shift-days`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day` | date | yes | Day |
| `kind` | [ShiftDayKind](#shiftdaykind) | no | Default `event` |
| `title` | text? | no | Title |

### ShiftDayPatch

Body of `PATCH …/shift-days/{shift_day_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `day` | date? | Day |
| `kind` | [ShiftDayKind](#shiftdaykind)? | Kind |
| `title` | text? | Title |

### ShiftAreaInput

Body of `POST …/projects/{project_id}/shift-areas`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name, unique within the plan |
| `position` | number? | no | Place, 0 to 999, last if omitted |
| `color` | text? | no | `blau`, `orange`, `gruen`, or `akzent` |
| `location` | text? | no | Place on the info sheets, at most 200 characters; without it the project's location appears there |
| `hint` | text? | no | Hint on the info sheets, at most 500 characters |

### ShiftAreaPatch

Body of `PATCH …/shift-areas/{shift_area_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | Name |
| `position` | number? | Place, 0 to 999 |
| `color` | text? | Color as when creating |
| `location` | text? | Place on the info sheets, `null` clears |
| `hint` | text? | Hint on the info sheets, `null` clears |

### InfoSheetFields

Content of the info sheet for helpers (#607) and body of `PUT …/projects/{project_id}/info-sheet`. All fields are optional; what is missing is stored empty, the switches are then on.

| Field | Type | Meaning |
|---|---|---|
| `intro` | text? | Greeting at the top of the front, at most 2000 characters |
| `plan_note` | text? | Note "Zum Einteilungsplan", at most 2000 characters |
| `work_note` | text? | Note on set-up, tear-down, and food, at most 2000 characters |
| `closing` | text? | Thanks and sender, at most 2000 characters |
| `contact_name` | text? | Whom to ask, under "Questions?" |
| `contact_phone` | text? | The contact's phone number, the only one on the sheet; only digits, spaces, and `+ ( ) / . -`, at most 50 characters, needs `contact_name` |
| `image_id` | UUID? | Photo of the project's documents (PNG, JPEG, or WebP) |
| `show_setup_days` | bool | Table of the days of set-up and tear-down, default `true` |
| `show_team` | bool | "Who else is there?" on each shift, default `true` |
| `show_pledges` | bool | Pledges of the bring list, default `true` |
| `show_tentative` | bool | Shifts marked "vorläufig"; otherwise left out, default `true` |

The placeholders `{vorname}`, `{name}`, `{fest}`, `{verein}`, and `{datum}` apply in the four texts.

### InfoSheetOut

Response of `GET` and `PUT …/projects/{project_id}/info-sheet`: all fields of [InfoSheetFields](#infosheetfields) and

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `own` | bool | `false` while the project uses the texts of the group's print template |

### ShiftCreateInput

Body of `POST …/projects/{project_id}/shift-plan/shifts`. Times are on quarter hours.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day_id` | UUID | yes | Day of the project |
| `area_id` | UUID | yes | Area of the project |
| `starts_at` | time | yes | Start |
| `ends_at` | time? | no | End; earlier than the start means the next day |
| `until_close` | boolean | no | Default `false`: "until close", then without `ends_at` |
| `needed` | number | no | places needed, default 1, at least 1 |
| `label` | text? | no | Name of the shift |

### ShiftPatch

Body of `PATCH …/shifts/{shift_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `day_id` | UUID? | Day |
| `area_id` | UUID? | Area |
| `starts_at` | time? | Start |
| `ends_at` | time? | End |
| `until_close` | boolean? | "until close"; `true` without a sent `ends_at` clears the end |
| `needed` | number? | places needed, at least 1 |
| `label` | text? | Name |
| `version` | number? | version read; a different one gives `409`, if omitted the check is skipped |

### ShiftAssignmentInput

Body of `POST …/shifts/{shift_id}/assignments`. Either `person_id` or `placeholder`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `person_id` | UUID? | no | Person from the directory |
| `placeholder` | text? | no | Group a placeholder stands for |
| `places` | number | no | Places of a placeholder, default 1, at least 1 |
| `starts_at` | time? | no | own start within the shift |
| `ends_at` | time? | no | own end within the shift |
| `tentative` | boolean | no | Default `false`: "tentative" |
| `version` | number? | no | version of the shift as read; a different one gives `409` |

### ShiftAssignmentPatch

Body of `PATCH …/shift-assignments/{shift_assignment_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `placeholder` | text? | Group of the placeholder |
| `places` | number? | Places of a placeholder, at least 1 |
| `starts_at` | time? | own start |
| `ends_at` | time? | own end |
| `tentative` | boolean? | "tentative" |
| `version` | number? | version of the shift as read; a different one gives `409` |

### ShiftRoleInput

Body of `POST …/projects/{project_id}/shift-roles`. Person and member are mutually exclusive; with neither, only the function is in `role`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day_id` | UUID | yes | Day |
| `kind` | [ShiftRoleKind](#shiftrolekind) | no | Default `lead` |
| `area_id` | UUID? | no | Area, required for `lead` |
| `person_id` | UUID? | no | Person from the directory |
| `membership_id` | UUID? | no | Member |
| `role` | text? | no | Function, for example "Thekenchef" |

### BringFiguresOut

Counted pieces of a category, a day, or the whole bring list (#544).

| Field | Type | Meaning |
|---|---|---|
| `needed` | number | Need, `0` without a target |
| `firm` | number | firmly pledged pieces |
| `tentative` | number | pieces pledged as "uncertain", do not count toward the need |
| `missing` | number | missing pieces; per day the sum of the categories |
| `surplus` | number | firmly pledged pieces above the need, only for categories with a need |
| `pledges` | number | Number of pledges |

### BringPledgeOut

A pledge on the bring list: who brings what.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `category_id` | UUID | Category |
| `name` | text | Name of the person from the directory, the freely entered name, or "Person gelöscht" |
| `person_id` | UUID? | Person of the helper directory, `null` for a name or a deleted person |
| `variety` | text? | Variety, for example "Käsekuchen" |
| `quantity` | number | Count, 1 to 99 |
| `hint` | text? | Hint, for example "glutenfrei" or "für Kinder" |
| `tentative` | bool | "uncertain", the "?" after the name |
| `slip_numbers` | list of numbers | Numbers of its slips, one per piece, given on the first print and unchanged afterwards, empty before |

### BringCategoryOut

A category of a day with pledges and figures.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `day_id` | UUID | Day of the shift plan |
| `day` | date | Date of the day |
| `name` | text | Name, for example "Kuchen" |
| `needed` | number | Need, `0` without a target |
| `position` | number | Place in the order of the day |
| `slip_template_id` | UUID? | Slip template of the group, `null` without |
| `drop_off_place` | text? | Drop-off place, for `{ort}` |
| `drop_off_from` | time? | Drop-off from (`HH:MM`), for `{uhrzeit}` |
| `next_slip_number` | number | Number the next slip of the category gets |
| `figures` | [BringFiguresOut](#bringfiguresout) | Figures |
| `pledges` | list of [BringPledgeOut](#bringpledgeout) | Pledges, firm before uncertain, by name |
| `last_year` | [BringFiguresOut](#bringfiguresout)? | Figures of the category with the same name on the same day of the predecessor project, `null` if none |

### BringDayOut

A day of the shift plan with its categories.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the day |
| `day` | date | Day |
| `kind` | [ShiftDayKind](#shiftdaykind) | Setup, event, or teardown |
| `title` | text? | Title of the day |
| `figures` | [BringFiguresOut](#bringfiguresout) | Sums of the day's categories |
| `categories` | list of [BringCategoryOut](#bringcategoryout) | Categories in their order |

### BringListOut

The bring list of a project, response of `GET …/projects/{project_id}/bring-list`.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `previous_project_id` | UUID? | Predecessor project ("last year") that `last_year` comes from, `null` if none |
| `figures` | [BringFiguresOut](#bringfiguresout) | Sums of all categories |
| `days` | list of [BringDayOut](#bringdayout) | all days of the shift plan by date, also without categories |

### BringCategoryInput

Body of `POST …/projects/{project_id}/bring-categories`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day_id` | UUID | yes | Day of the project's shift plan |
| `name` | text | yes | 1 to 200 characters, unique per day |
| `needed` | number | no | Need 0 to 999, default `0` |
| `position` | number? | no | Place 0 to 999, empty to the end |
| `slip_template_id` | UUID? | no | Slip template of the group, one of another group gives `422` |
| `drop_off_place` | text? | no | Drop-off place, at most 200 characters |
| `drop_off_from` | time? | no | Drop-off from, on a quarter of an hour (`HH:MM`), otherwise `422` |

### BringCategoryPatch

Body of `PATCH …/bring-categories/{bring_category_id}`, only fields that are sent change.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day_id` | UUID? | no | another day of the same project |
| `name` | text? | no | 1 to 200 characters |
| `needed` | number? | no | 0 to 999 |
| `position` | number? | no | 0 to 999; if it is missing or `null`, the place stays, on a new day the category goes to the end |
| `slip_template_id` | UUID? | no | another slip template, `null` removes it |
| `drop_off_place` | text? | no | Drop-off place, at most 200 characters, `null` clears it |
| `drop_off_from` | time? | no | Drop-off from on a quarter of an hour, `null` clears it |

### BringPledgeInput

Body of `POST …/bring-categories/{bring_category_id}/pledges`. A person from the directory or a name is required; with a person, the name is dropped.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `person_id` | UUID? | no | Person of the helper directory |
| `name` | text? | no | Name without a person, at most 200 characters |
| `variety` | text? | no | Variety, at most 200 characters |
| `quantity` | number | no | 1 to 99, default `1` |
| `hint` | text? | no | Hint, at most 200 characters |
| `tentative` | bool | no | "uncertain", default `false` |

### BringPledgePatch

Body of `PATCH …/bring-pledges/{bring_pledge_id}`, only fields that are sent change. `name` without `person_id` removes the person link.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `person_id` | UUID? | no | Person of the helper directory |
| `name` | text? | no | Name without a person |
| `variety` | text? | no | Variety |
| `quantity` | number? | no | 1 to 99 |
| `hint` | text? | no | Hint |
| `tentative` | bool? | no | "uncertain" |

### SlipIngredient

An ingredient to tick on the back of a slip.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name, at most 60 characters, for example "Mehl" |
| `variety` | bool | followed by a line "Sorte", default `false` |

### SlipTemplateOut

A slip template of the group (#608).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name in the lists, for example "Kuchen" |
| `title` | text? | Heading on the front |
| `body` | text? | Text of the front with the placeholders `{vorname}`, `{fest}`, `{tag}`, `{ort}`, `{uhrzeit}`, `{verein}` |
| `ingredients` | list of [SlipIngredient](#slipingredient) | Ingredients on the back |
| `has_image` | bool | whether a picture is set, available at `…/image` |

### SlipTemplateInput

Body of `POST …/bring-slip-templates`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | at most 200 characters, unique per group |
| `title` | text? | no | Heading, at most 200 characters |
| `body` | text? | no | Text, at most 2000 characters |
| `ingredients` | list of [SlipIngredient](#slipingredient) | no | at most 40, default empty |

### SlipTemplatePatch

Body of `PATCH …/bring-slip-templates/{slip_template_id}`, only fields that are sent change.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | no | at most 200 characters, not `null` |
| `title` | text? | no | Heading, `null` clears it |
| `body` | text? | no | Text, `null` clears it |
| `ingredients` | list of [SlipIngredient](#slipingredient)? | no | replaces the list, at most 40 |

### MyStatusInput

Body of `POST /g/{slug}/organisation/mine/{task_id}/status`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `status` | [TaskStatus](#taskstatus) | yes | `open`, `in_progress`, or `done`; `dropped` is answered with `422` |

### ChecklistItemOut

An item of a checklist (#447).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `checklist_id` | UUID | Checklist |
| `title` | text | Title |
| `position` | number | Place in the list from 0 |
| `at_time` | text? | Time `HH:MM` on a quarter hour, `null` if none |
| `assignee_membership_id` | UUID? | responsible member |
| `assignee_name` | text? | Name of the person responsible, member or free text |
| `checked` | bool | checked off |
| `checked_at` | timestamp? | when checked off, `null` while open |
| `checked_by_name` | text? | who checked it off, `null` while open |

### ChecklistOut

A checklist of a project with its items.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` for the project |
| `name` | text | Name |
| `position` | number | Place among the lists of the project from 0 |
| `checked` | number | checked-off items |
| `total` | number | all items |
| `items` | list of [ChecklistItemOut](#checklistitemout) | Items in their order |

### ChecklistItemInput

A new item, body of `POST …/checklists/{checklist_id}/items` and element of `items` in [ChecklistInput](#checklistinput).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `at_time` | text? | no | `HH:MM` on a quarter hour |
| `assignee_membership_id` | UUID? | no | responsible member of the group |
| `assignee_name` | text? | no | Name without an account, at most 200 characters, if no member |

### ChecklistItemPatch

Body of `PATCH /g/{slug}/organisation/checklist-items/{checklist_item_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | new title, no `null` |
| `at_time` | text? | new time, `null` removes it |
| `assignee_membership_id` | UUID? | another member, `null` removes it |
| `assignee_name` | text? | another name, `null` removes it |
| `position` | number | new place from 0, no `null` |

### ChecklistInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/checklists`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `package_id` | UUID? | no | Package of the same project |
| `items` | list of [ChecklistItemInput](#checklistiteminput) | no | Items in their order, at most 500, default empty |

### ChecklistPatch

Body of `PATCH /g/{slug}/organisation/checklists/{checklist_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, no `null` |
| `package_id` | UUID? | another package of the project, `null` if none |
| `position` | number | new place in the project from 0, no `null` |

### CheckInput

Body of the `…/check` routes.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `checked` | bool | no | `true` (default) checks off, `false` removes the check mark |

### ProjectNoteOut

A note of a project (#449), not to be confused with the note on a task ([`NoteOut`](#noteout)).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `package_id` | UUID? | Work package, `null` for the project |
| `title` | text | Title |
| `body` | text? | Plain text: blank lines separate paragraphs, `# ` at the start of a line is a heading |
| `noted_on` | date | Day the note is about |
| `author_name` | text? | who wrote it, `null` if unknown |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### ProjectNoteInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/notes`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `body` | text? | no | Plain text with headings, at most 20000 characters |
| `noted_on` | date? | no | Day of the note, empty means today |
| `package_id` | UUID? | no | Work package of the same project |

### ProjectNotePatch

Body of `PATCH /g/{slug}/organisation/notes/{note_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | new title, no `null` |
| `body` | text? | new text, `null` removes it |
| `noted_on` | date | new day, `null` leaves it unchanged |
| `package_id` | UUID? | another package of the project, `null` if none |

### ReviewOut

The review of a project (#449).

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `text` | text? | Plain text with headings, `null` without a review |
| `updated_at` | timestamp? | when last written, `null` without a review |
| `updated_by_name` | text? | who last wrote it |

### ReviewInput

Body of `PUT /g/{slug}/organisation/projects/{project_id}/review`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `text` | text? | no | Plain text with headings, at most 20000 characters. Empty or `null` removes the review |

### DocumentOut

A document or photo of a project (#449).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `task_id` | UUID? | Task of the same project, `null` if none |
| `feedback_id` | UUID? | Feedback entry the photo belongs to (#620), `null` if none; such a photo is seen only by the author and those who evaluate the entry |
| `kind` | [AttachmentKind](#attachmentkind) | `photo` or `document` |
| `title` | text? | Title, `null` if none (then the app shows the file name) |
| `filename` | text | Name on download |
| `content_type` | text | Media type of the stored file |
| `size_bytes` | number | Size of the stored file |
| `sha256` | text | Checksum of the stored file, hexadecimal |
| `file_url` | text | Path to the file (`…/documents/{id}/file`), answers `Range` |
| `preview_url` | text? | Path to the JPEG preview, `null` without a preview |
| `created_at` | timestamp | uploaded |
| `updated_at` | timestamp | last changed |

### DocumentPatch

Body of `PATCH /g/{slug}/organisation/documents/{document_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `title` | text? | new title, at most 200 characters, empty or `null` removes it |
| `task_id` | UUID? | Task of the same project, `null` removes the task link |

### FeedbackCategory

`setup`, `technology`, `catering`, `staff`, `process`, `other`.

### FeedbackImportance

`low`, `normal`, `high`.

### FeedbackStatus

`new`, `adopt` (adopt), `later`, `rejected`, `done`.

### FeedbackPhase

When an entry was made, measured against the event days of the project: `before`, `during`, `after`.

### FeedbackOut

A feedback entry of a project (#620).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `client_id` | UUID? | Id the app chose when it captured the entry |
| `text` | text | The entry, plain text |
| `category` | [FeedbackCategory](#feedbackcategory)? | Category, `null` if none |
| `importance` | [FeedbackImportance](#feedbackimportance)? | Importance, `null` if none |
| `status` | [FeedbackStatus](#feedbackstatus) | State of the evaluation |
| `phase` | [FeedbackPhase](#feedbackphase)? | `null` for a project without event days |
| `package_id`, `task_id`, `shift_id` | UUID? | Work package, task, shift of the same project the entry belongs to |
| `merged_into_id` | UUID? | Entry this one was merged into, `null` while it is listed on its own |
| `merged` | list of [FeedbackMergedOut](#feedbackmergedout) | Entries merged into this one that the caller may see, oldest first |
| `author_name` | text? | Who noted it, kept when the account goes |
| `own` | bool | Noted by the caller |
| `noted_at` | timestamp | When it was noted, for offline capture the moment in the app |
| `can_evaluate` | bool | The caller evaluates the feedback of the project (`organisation.feedback` or its lead): sees all entries and sets the status; the same for every entry |
| `photos` | list of [DocumentOut](#documentout) | Photos of the entry (documents of the project with `feedback_id`); `file_url` and `preview_url` point to `…/feedback/{feedback_id}/photos/{photo_id}/…` |
| `applied_template_id` | UUID? | Template changed from the entry, `null` if none or if it is gone |
| `applied_at` | timestamp? | When the template was changed |
| `applied_change_summary` | text? | What changed, one line in the language of the caller |
| `created_at`, `updated_at` | timestamp | created and last changed |

### FeedbackMergedOut

An entry merged into another.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `text` | text | Text |
| `author_name` | text? | Who noted it |
| `own` | bool | Noted by the caller |
| `noted_at` | timestamp | When it was noted |

### FeedbackInput

Body of `POST …/projects/{project_id}/feedback`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `text` | text | yes | 1 to 2000 characters |
| `client_id` | UUID? | no | Id chosen by the app; sending the same id again returns the entry made first |
| `noted_at` | timestamp? | no | When the app captured the entry, with a zone; later than now counts as now |
| `category` | [FeedbackCategory](#feedbackcategory)? | no | Category |
| `importance` | [FeedbackImportance](#feedbackimportance)? | no | Importance |
| `package_id`, `task_id`, `shift_id` | UUID? | no | Work package, task, shift of the same project |

### FeedbackPatch

Body of `PATCH …/feedback/{feedback_id}`. All fields optional, only the ones sent change.

| Field | Type | Meaning |
|---|---|---|
| `text` | text | 1 to 2000 characters, not `null` |
| `category`, `importance` | as in `FeedbackInput` | `null` removes the value |
| `status` | [FeedbackStatus](#feedbackstatus) | only with the right to evaluate, else `403`; not `null` |
| `package_id`, `task_id`, `shift_id` | UUID? | `null` removes the link |

### FeedbackMergeInput

Body of `POST …/projects/{project_id}/feedback/merge`.

| Field | Type | Meaning |
|---|---|---|
| `target_id` | UUID | Entry that stays in the list |
| `ids` | list of UUID | Entries merged into the target, 1 to 500 |

### ChangeKind

Kind of change of a template made from a feedback entry: `task` (new task), `checklist_item` (new checklist item), `reschedule` (move a task).

### ApplyToTemplateInput

Body of `POST …/feedback/{feedback_id}/apply-to-template`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `confirm` | bool | no | `false` (default) only previews, `true` writes (needs `organisation.vorlagen`) |
| `kind` | text | yes | `task` (new task), `checklist_item` (new item) or `reschedule` (move a task) |
| `template_id` | UUID? | no | Template; empty takes the one the project was made from |
| `title` | text? | no | Empty takes the first line of the entry, at most 200 characters |
| `description` | text? | no | New task: empty takes the whole entry |
| `package_id` | text? | no | New task: work package of the template (short key such as `p1`) |
| `starts_offset`, `due_offset` | number? | no | First and due day as an offset from the event day, negative before it |
| `role` | text? | no | Function responsible for the new task or item |
| `checklist_id` | text? | no | New item: checklist of the template (short key such as `c1`) |
| `checklist_name` | text? | no | New item: name of a new checklist if none is named |
| `at_time` | time? | no | New item: time of day on a quarter hour |
| `task_id` | text? | no | Move: task of the template (short key such as `t1`) |

### TemplateChangeOut

What a change of a template does or did.

| Field | Type | Meaning |
|---|---|---|
| `template_id`, `template_name` | UUID, text | The template |
| `kind` | text | `task`, `checklist_item` or `reschedule` |
| `summary` | text | One line naming the change, in the language of the caller |
| `title` | text | Title of the new or moved task, or of the new item |
| `before` | text | Days of a moved task before, empty otherwise |
| `after` | text | Days of the new or moved task, or the time of the item |
| `target` | text | Checklist or work package it goes into, empty for none |
| `origin` | text | Name of the project the template entry names as origin |
| `applied` | bool | `true` written, `false` preview |

### ContactOut

A contact of the group (#449). The server shows `phone`, `email`, and `note` only with `organisation.helfer`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name |
| `company` | text? | Company or agency |
| `details` | bool | whether `phone`, `email`, and `note` apply for the caller (`organisation.helfer`) |
| `phone` | text? | Phone, `null` without the permission or if empty |
| `email` | text? | Email address, `null` without the permission or if empty |
| `note` | text? | Note in plain text, `null` without the permission or if empty |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### ContactInput

Body of `POST /g/{slug}/organisation/contacts`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `company` | text? | no | at most 200 characters |
| `phone` | text? | no | at most 50 characters |
| `email` | text? | no | at most 254 characters |
| `note` | text? | no | at most 20000 characters |

### ContactPatch

Body of `PATCH /g/{slug}/organisation/contacts/{contact_id}`. All fields optional, only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, no `null` |
| `company` | text? | new company, `null` or empty removes it |
| `phone` | text? | new phone, `null` or empty removes it |
| `email` | text? | new email address, `null` or empty removes it |
| `note` | text? | new note, `null` or empty removes it |

### ContactLinkOut

A contact on a project with its role there (#449).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the link (for `…/contact-links/{id}`) |
| `project_id` | UUID | Project |
| `contact_id` | UUID? | Contact, `null` if it was deleted |
| `role` | text? | Role in the project, e.g. "Liefert Getränke" |
| `contact` | [ContactOut](#contactout)? | the contact, `null` if it was deleted. `phone`, `email`, and `note` only with `organisation.helfer` |

### ContactLinkInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/contacts`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `contact_id` | UUID | yes | Contact of the same group |
| `role` | text? | no | Role in the project, at most 200 characters |

### ContactLinkPatch

Body of `PATCH /g/{slug}/organisation/contact-links/{contact_link_id}`.

| Field | Type | Meaning |
|---|---|---|
| `role` | text? | new role, at most 200 characters, empty or `null` removes it |

### RequestStatus

A helper's answer to a request (#542).

| Value | Meaning |
|---|---|
| `open` | not asked yet |
| `asked` | asked, answer pending |
| `yes` | has accepted |
| `no` | has declined |

### HelperOut

A person in the helper directory (#542). Only available with `organisation.helfer`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | name to display: display name of a linked member, otherwise first and last name |
| `first_name` | text? | First name |
| `last_name` | text | Last name |
| `phone` | text? | Phone |
| `email` | text? | Email address |
| `circle` | text? | Circle from the group's list, for example `Aktiv` |
| `affiliation` | text? | where the person is known from |
| `note` | text? | Note in plain text |
| `archived` | bool | archived |
| `membership_id` | UUID? | linked member, `null` for others |
| `last_asked` | date? | Day of the last request, `null` without a request |
| `stale` | bool | not asked for longer than the group's `retention_years`, so proposed for deletion |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### HelperInput

Body of `POST /g/{slug}/organisation/helpers`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `last_name` | text | yes | 1 to 100 characters |
| `first_name` | text? | no | at most 100 characters |
| `phone` | text? | no | at most 50 characters |
| `email` | text? | no | at most 254 characters |
| `circle` | text? | no | Circle of the group, at most 200 characters |
| `affiliation` | text? | no | at most 200 characters |
| `note` | text? | no | at most 20000 characters |
| `archived` | bool | no | Default `false` |

### HelperPatch

Body of `PATCH /g/{slug}/organisation/helpers/{helper_id}`. All fields optional, only fields that are sent change, `null` clears an optional field (not `last_name` and `archived`).

| Field | Type | Meaning |
|---|---|---|
| `last_name` | text? | 1 to 100 characters |
| `first_name` | text? | at most 100 characters |
| `phone` | text? | at most 50 characters |
| `email` | text? | at most 254 characters |
| `circle` | text? | at most 200 characters |
| `affiliation` | text? | at most 200 characters |
| `note` | text? | at most 20000 characters |
| `archived` | bool? | archived |

### MembersInput

Body of `POST /g/{slug}/organisation/helpers/from-members`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_ids` | list of UUID | yes | Memberships of the group, 1 to 500 |
| `circle` | text? | no | Circle for all, at most 200 characters |

### HelperSettingsOut

Settings of a group's helper directory.

| Field | Type | Meaning |
|---|---|---|
| `circles` | list of text | Circles in their order, preset to `Aktiv`, `Passiv`, `Extern` |
| `retention_years` | number | Years without a request until the deletion proposal |

### HelperSettingsPatch

Body of `PATCH /g/{slug}/organisation/helpers/settings`. Both fields optional.

| Field | Type | Meaning |
|---|---|---|
| `circles` | list of text? | new circles, at most 100, an empty list restores the preset |
| `retention_years` | number? | 1 to 20 |

### HelperProjectOut

A project a person was asked for, in `GET …/helpers/{helper_id}/requests`.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `project_name` | text | Name of the project |
| `event_starts_on` | date? | first day of the event |
| `request_id` | UUID | the request |
| `status` | [RequestStatus](#requeststatus) | Answer |
| `shifts` | number? | promised shifts |
| `shifts_planned` | number? | Shifts the person is scheduled for in the project's shift plan (#541), `null` as long as the project has no shift |

### HelperRequestOut

A person's request for a project. Phone and email come from the directory.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `project_id` | UUID | Project |
| `person_id` | UUID? | Person, `null` after the person is deleted |
| `name` | text | Name of the person, "Person gelöscht" after deletion |
| `circle` | text? | Circle of the person |
| `phone` | text? | Phone of the person |
| `email` | text? | Email address of the person |
| `status` | [RequestStatus](#requeststatus) | Answer |
| `requested_by_membership_id` | UUID? | Membership that asked |
| `requested_by_name` | text? | Name of the asker, as at the time of the request |
| `requested_on` | date? | Day of the request |
| `shifts` | number? | promised shifts |
| `wishes` | text? | Wishes of the person, `null` after the person is deleted |
| `note` | text? | Note on this request, does not carry over to next year; `null` after the person is deleted |
| `previous_status` | [RequestStatus](#requeststatus)? | Answer in the predecessor project |
| `previous_shifts` | number? | promised shifts in the predecessor project |
| `shifts_planned` | number? | Shifts the person is scheduled for in the project's shift plan (#541), `null` as long as the project has no shift |
| `mismatch` | text? | Promise and shift plan do not fit together (#541): `not_assigned` (promised but not scheduled), `not_promised` (scheduled without a promise), `more_than_promised` (more shifts than promised); `null` if they fit together or there is no plan |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### HelperRequestInput

Body of `POST /g/{slug}/organisation/projects/{project_id}/requests`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `person_ids` | list of UUID | yes | People from the directory, 1 to 500 |
| `status` | [RequestStatus](#requeststatus) | no | Answer at the start, default `open` |

### HelperRequestPatch

Body of `PATCH /g/{slug}/organisation/helper-requests/{helper_request_id}`. All fields optional, only fields that are sent change, `null` clears a field (not `status`).

| Field | Type | Meaning |
|---|---|---|
| `status` | [RequestStatus](#requeststatus)? | Answer |
| `requested_by_membership_id` | UUID? | Membership of the group that asked |
| `requested_on` | date? | Day of the request |
| `shifts` | number? | promised shifts, 0 to 99 |
| `wishes` | text? | at most 20000 characters |
| `note` | text? | at most 20000 characters |

### TakeOverOut

Response of `POST …/projects/{project_id}/requests/previous`.

| Field | Type | Meaning |
|---|---|---|
| `added` | number | how many requests are newly on the list |

### TemplateSummaryOut

A template in the list (`GET /g/{slug}/organisation/templates`).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the template |
| `name` | text | Name |
| `kind` | [ProjectKind](#projectkind) | `event` with event days, `project` without |
| `description` | text? | Description |
| `event_days` | number? | Number of event days, `null` for `project` |
| `lead_role` | text? | Function of the project lead |
| `source_project_id` | UUID? | Project it was last saved from, `null` if none or if it was deleted |
| `packages` | number | Work packages |
| `tasks` | number | Tasks |
| `milestones` | number | Milestones |
| `checklists` | number | Checklists |
| `projects` | number | projects created from it that still exist |
| `updated_at` | timestamp | last change |

### TemplateOut

A template with its entire content.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the template |
| `source_project_id` | UUID? | as in `TemplateSummaryOut` |
| `created_at`, `updated_at` | timestamp | created and last changed |
| `document` | [TemplateDocument](#templatedocument) | Content, the same as the export file |

### TemplateDocument

An entire template. Export file, import file, and API body are the same document. The API rejects unknown fields with `422`. Offsets are whole days relative to the anchor day (event day for `event`, first day for `project`), negative means before it, and a limited range is allowed. Times are `HH:MM` on a quarter hour. Keys (`p1`, `t1`, `m1`, `c1`, …) apply only within the document and link entries to each other. At most 1000 entries are allowed per list, and at most 2000 entries and checklist items together; dependencies must not form a cycle.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `format` | text | no | always `tutti.organisation.template` |
| `version` | number | no | always `1` |
| `name` | text | yes | 1 to 200 characters |
| `kind` | [ProjectKind](#projectkind) | no | Default `event` |
| `description` | text? | no | at most 20000 characters |
| `location` | text? | no | Location, at most 200 characters |
| `event_days` | number? | no | Number of event days, default 1, `null` for `project` |
| `starts_offset`, `ends_offset` | number? | no | first and last day of planning as an offset; for `project`, `starts_offset` is empty or `0` because the first day is the anchor day |
| `lead_role` | text? | no | Function of the project lead, at most 200 characters |
| `packages` | list of [PackageDoc](#packagedoc) | no | Work packages |
| `tasks` | list of [TaskDoc](#taskdoc) | no | Tasks |
| `milestones` | list of [MilestoneDoc](#milestonedoc) | no | Milestones |
| `checklists` | list of [ChecklistDoc](#checklistdoc) | no | Checklists |
| `extras` | object | no | Data of further parts by their key, unknown ones are dropped; `bring` (bring list, #544) has `categories` with `offset` (day as distance from the anchor day), `name`, and `needed`; `info_sheet` (info sheet, #607) has the four texts and the switches of [InfoSheetFields](#infosheetfields), never contact or picture |

### PackageDoc

| Field | Type | Required | Meaning |
|---|---|---|---|
| `key` | text | yes | Key in the document, 1 to 64 characters |
| `name` | text | yes | 1 to 200 characters |
| `description` | text? | no | Description |
| `role` | text? | no | Function of the responsible person, e.g. `Kassier` |
| `starts_offset`, `ends_offset` | number? | no | first and last day as an offset |

### TaskDoc

| Field | Type | Required | Meaning |
|---|---|---|---|
| `key` | text | yes | Key in the document |
| `title` | text | yes | 1 to 200 characters |
| `package` | text? | no | Key of its work package |
| `description` | text? | no | Description |
| `role` | text? | no | Function of the responsible person |
| `starts_offset` | number? | no | Start as an offset |
| `start_time` | text? | no | Time `HH:MM` |
| `due_offset` | number? | no | Due date as an offset |
| `due_time` | text? | no | Time `HH:MM` |
| `priority` | [TaskPriority](#taskpriority) | no | Default `normal` |
| `depends_on` | list of text | no | Keys of tasks and milestones it depends on, at most 100 |
| `origin` | text? | no | Name of the project whose feedback added or changed the task (#620), at most 300 characters; left out of the file when empty |

### MilestoneDoc

| Field | Type | Required | Meaning |
|---|---|---|---|
| `key` | text | yes | Key in the document |
| `name` | text | yes | 1 to 200 characters |
| `due_offset` | number | yes | Day as an offset |
| `due_time` | text? | no | Time `HH:MM` |
| `package` | text? | no | Key of its work package |
| `depends_on` | list of text | no | Keys of tasks and milestones |

### ChecklistDoc

| Field | Type | Required | Meaning |
|---|---|---|---|
| `key` | text | yes | Key in the document |
| `name` | text | yes | 1 to 200 characters |
| `package` | text? | no | Key of its work package |
| `items` | list of [ItemDoc](#itemdoc) | no | Items in their order |

### ItemDoc

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `role` | text? | no | Function of the responsible person |
| `at_time` | text? | no | Time `HH:MM` |
| `origin` | text? | no | Name of the project whose feedback added the item (#620), at most 300 characters; left out of the file when empty |

### PersonInput

A person: a member of the group or a name without an account.

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID? | Membership of the group, otherwise `422` |
| `name` | text? | freely entered name, at most 200 characters |

### RolePersonInput

As [PersonInput](#personinput), plus `role` (text, required): the template function the person takes on.

| Field | Type | Meaning |
|---|---|---|
| `role` | text | Template function, 1 to 200 characters |
| `membership_id` | UUID? | as in `PersonInput` |
| `name` | text? | as in `PersonInput` |

### RolePersonOut

A template function with the proposed person.

| Field | Type | Meaning |
|---|---|---|
| `role` | text | Template function |
| `membership_id` | UUID? | proposed member |
| `name` | text? | proposed name without an account, `null` for a member |

### PreviewRowOut

An entry as it would be created on the anchor day.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `package`, `task`, `milestone`, or `checklist` |
| `name` | text | Name or title |
| `package` | text? | Name of its work package |
| `starts_on` | date? | first day |
| `start_time` | text? | Time `HH:MM` |
| `due_on` | date? | Due date, day of the milestone, or last day |
| `due_time` | text? | Time `HH:MM` |
| `role` | text? | Function of the responsible person |
| `items` | number | Number of items of a checklist |

### PreviewOut

Response of `GET …/templates/{template_id}/preview`.

| Field | Type | Meaning |
|---|---|---|
| `anchor` | date | the anchor day sent |
| `starts_on`, `ends_on` | date? | first and last day of planning |
| `event_starts_on`, `event_ends_on` | date? | Event days |
| `previous_project_id` | UUID? | last project of the template, source of the proposals |
| `lead` | [RolePersonOut](#rolepersonout) | proposed lead, `role` is the function of the lead |
| `people` | list of [RolePersonOut](#rolepersonout) | each function with its proposed person |
| `rows` | list of [PreviewRowOut](#previewrowout) | Entries by day, those without a day last |

### UseInput

Body of `POST …/templates/{template_id}/projects`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `anchor` | date | yes | Event day for `event`, first day for `project` |
| `lead` | [PersonInput](#personinput)? | no | Lead; if the field is missing, the proposal applies, `{}` leaves it empty |
| `people` | list of [RolePersonInput](#rolepersoninput)? | no | Person per function, at most 200; if the field is missing, the proposals apply, a function not named stays without a person |

### RoleOfPersonInput

| Field | Type | Meaning |
|---|---|---|
| `person_key` | text | `m:<membership id>` for a member, `n:<name>` for a name without an account (from `PersonOfProjectOut`) |
| `role` | text | Function in the template, empty for none |

### SaveInput

Body of `POST …/projects/{project_id}/template`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name of the template, 1 to 200 characters |
| `template_id` | UUID? | no | Template to be replaced; if missing, a new one is created |
| `lead_role` | text? | no | Function of the lead |
| `roles` | list of [RoleOfPersonInput](#roleofpersoninput) | no | Function per person, at most 200; a person not named keeps the function their entries already have |

### CopyInput

Body of `POST …/projects/{project_id}/copy`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name of the new project, 1 to 200 characters |
| `anchor` | date | yes | new event day or first day |
| `keep_people` | boolean | no | Default `true`: entries keep their responsible people |
| `requests` | boolean | no | Default `false`: with `true`, the requests to helpers come along as open requests (additionally needs `organisation.helfer`, otherwise `403`) |

### ShiftInput

Body of `POST …/projects/{project_id}/shift`. Exactly one of the two fields.

| Field | Type | Meaning |
|---|---|---|
| `anchor` | date? | new event day or first day; the project needs one |
| `days` | number? | Days to shift by, negative earlier, not 0, limited range |

### PersonOfProjectOut

A responsible person of a project, for `roles` when saving as a template.

| Field | Type | Meaning |
|---|---|---|
| `person_key` | text | `m:<membership id>` or `n:<name>` |
| `name` | text? | Name, as stored |
| `role` | text? | Function the entries have so far |

### ItemReservationOut

A project's reservation for an item (#453), response of `GET …/inventory/items/{item_id}/reservations`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Reservation |
| `starts_on` | date | first day |
| `ends_on` | date | last day |
| `quantity` | number | reserved units, 1 for a single item |
| `project_id` | UUID? | Project, `null` for another group's reservation or without `organisation.lesen` |
| `project_name` | text? | Name of the project, `null` under the same conditions |
| `text` | text | Line (language of the request) with project (where allowed, otherwise "another group") and period |
| `may_cancel` | boolean | whether the user may cancel it or issue despite it (`inventar.schreiben` or `organisation.schreiben`, in the group that reserved) |

### ReservationHintOut

A hint on a reservation about why the item might be missing in the period.

| Field | Type | Meaning |
|---|---|---|
| `text` | text | Hint in the language of the request, for example "issued until 2027-07-05", "in repair", or "also reserved: …" |
| `serious` | boolean | `true` if the item is certain to be missing (issued, in repair), `false` for a mere hint such as a second reservation |

### ReservationOut

An item reserved for a period of a project (#453). Response of the routes under `…/organisation/…/reservations`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Reservation |
| `project_id` | UUID | Project |
| `kind` | text | Kind of the object, `inventar.item` |
| `object_id` | UUID | the item |
| `object_label` | text? | Inventory number and name, `null` if the item is missing or no longer shared with the group |
| `object_path` | text? | Page of the item below `/g/{slug}`, `null` without it |
| `quantity` | number | reserved units, above 1 only for a stock |
| `starts_on` | date | first day |
| `ends_on` | date | last day |
| `note` | text? | Note |
| `hints` | list of [ReservationHintOut](#reservationhintout) | Hints about the period |

### ReservationInput

Body of `POST …/projects/{project_id}/reservations`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | text | no | Kind of the object, at most 64 characters, default and so far only value `inventar.item` |
| `object_id` | UUID | yes | Item of the group or shared with it, otherwise `422` |
| `starts_on` | date | yes | first day |
| `ends_on` | date | yes | last day, not before `starts_on`, at most one year after it, otherwise `422` |
| `quantity` | number | no | Units, 1 to 9999, default 1. Above 1 only for a stock, at most its quantity |
| `note` | text? | no | Note, at most 500 characters |

### ReservationPatch

Body of `PATCH …/reservations/{reservation_id}`. Only fields that are sent change.

| Field | Type | Meaning |
|---|---|---|
| `starts_on` | date? | first day |
| `ends_on` | date? | last day |
| `quantity` | number? | Units, 1 to 9999 |
| `note` | text? | Note, at most 500 characters, empty text deletes it |

### MaterialChecklistOut

Response of `POST …/projects/{project_id}/reservations/checklist`.

| Field | Type | Meaning |
|---|---|---|
| `checklist_id` | UUID | the "Material" checklist |
| `added` | number | items added, 0 if it already had every item |

### ReferenceLinkOut

Another page of a linked object.

| Field | Type | Meaning |
|---|---|---|
| `label` | text | Name in the language of the request, for example "Folder" |
| `path` | text | Path below `/g/{slug}` |

### ReferenceOut

A setlist linked to a project (#453).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Link |
| `project_id` | UUID | Project |
| `kind` | text | Kind of the object, `noten.setlist` |
| `object_id` | UUID | the setlist |
| `label` | text? | Name, `null` if the setlist is deleted |
| `detail` | text? | Occasion, day, and place, for example "Concert · 2027-04-25" |
| `day` | date? | Day of the setlist |
| `path` | text? | Page of the setlist below `/g/{slug}` |
| `links` | list of [ReferenceLinkOut](#referencelinkout) | further pages, for example the folder |

### ReferenceInput

Body of `POST …/projects/{project_id}/setlists`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `setlist_id` | UUID | yes | Setlist of the group, otherwise `422` |

## Committee

### CommitteeInfoOut

Response of `GET /api/v1/g/{slug}/committee`.

| Field | Type | Meaning |
|---|---|---|
| `module` | text | Key of the module, always `ausschuss` |
| `enabled` | boolean | always `true`, a group without the module answers `404` |
