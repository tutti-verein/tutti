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

Kind of a setlist. What an event is (concert, rehearsal, parade ...) is in the type.

| Value | Meaning |
|---|---|
| `event` | Performance or rehearsal, with a type of the group ([SetlistTypeOut](#setlisttypeout)). Replaces `concert`, `rehearsal` and `parade` (breaking, #853) |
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
| `features` | list of text | Enabled features. Known: `changes` (offline sync via `GET /g/{slug}/changes`), `inventory_changes` (offline sync of the inventory via `GET /g/{slug}/inventory/changes`, where the group has enabled the module), `organisation_changes` (offline sync of planning via `GET /g/{slug}/organisation/changes`, where the group has enabled the module, #451), `committee_changes` (offline sync of the committee via `GET /g/{slug}/committee/sync`, where the group has enabled the module, #601), `quotas` (quotas apply, `409` with `quota_exceeded` is possible), `short_links` (short links in QR codes, `GET /links/{code}`), `group_slug_redirects` (former slugs of a group redirect to the current one: `/g/{old}/…` and `/api/v1/g/{old}/…` answer authorised users with 302 for GET/HEAD, 307 otherwise, and `Location` with the new slug, everybody else with 404 as for an unknown slug; the app follows the redirect and stores the new slug, #830), `calendar_feed` (calendar subscription by secret link via `/me/calendar`, only while the operator has enabled it, #604), `demo` (demo installation: the app shows the demo users from `GET /demo/users` instead of logging in at the provider, see [Login in the demo](ablaeufe.md#signing-in-to-the-demo)). The app ignores unknown values. The former key `app_membership` is gone: the board adds members on the web, the API has no endpoint for it. An app shows no way to join and does not assume a key for it |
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
| `color_mode` | text? | Own color mode of the interface: `light`, `dark` or `system`. `null`: no choice, the device decides. New optional field (#922) |
| `language` | text? | Own language of the web interface: `de` or `en`. `null`: the browser decides. The API answers according to `Accept-Language` regardless. New optional field (#922) |
| `start_group` | text? | Slug of the group the start page opens right away, `null` shows the list of groups. New optional field (#922) |
| `avatar_url` | text? | Path of the profile picture (fetch with token), `null` means: show initials |
| `score_columns` | list of text? | Fields of the score list next to the title, `null` for the default |
| `onboarding` | [OnboardingInfo](#onboardinginfo) | Setting up the profile after the first login, as on the web |
| `show_recordings` | boolean | "My folder" shows the link to the recording for each piece, chosen on the folder page or with `PUT /g/{slug}/folder/recordings`. New optional field (#530) |
| `groups` | list of [GroupInfo](#groupinfo) | Groups of the user |

### MePatch

Body of `PATCH /me` (#922). Only the fields that are sent change; all are optional.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `accent` | text | no | Key of an accent color of the palette (see `accent` in [Me](#me)). The server rejects `null` and unknown values with `422` |
| `color_mode` | text? | no | `light`, `dark` or `system`. `null` takes the choice back |
| `language` | text? | no | `de` or `en`. `null` leaves the language to the browser again |

### StartGroupIn

Body of `PUT /g/{slug}/profile/start-group`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `start` | boolean | yes | `true` opens this group right after sign-in, `false` takes that back (only if it is the start group) |

### StartGroupOut

| Field | Type | Meaning |
|---|---|---|
| `start` | boolean | whether this group is the start group now |

### OwnInstrumentIn

Body of `POST /g/{slug}/profile/instruments`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `instrument_id` | UUID | yes | ID of an instrument, see `GET /g/{slug}/profile/instruments/options` |
| `tuning` | text? | no | Tuning, e.g. "B". Empty for every tuning. At most 20 characters. Ignored for the score |
| `part` | text? | no | Part, e.g. "2" or "Solo". Empty for every part. At most 20 characters. Ignored for the score |

### OwnInstrumentOut

An instrument in the own profile.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the entry (for `DELETE …/profile/instruments/{member_instrument_id}`) |
| `instrument_id` | UUID | ID of the instrument |
| `instrument_name` | text | Name of the instrument |
| `tuning` | text? | Tuning, `null` for every one |
| `part` | text? | Part, `null` for every one |

### InstrumentOptionOut

An instrument a member can add to their profile.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the instrument |
| `name` | text | Name of the instrument |
| `is_score` | boolean | the score, which takes neither tuning nor part |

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
| `id` | UUID | Id of the group, for requests that name a group by id (e.g. the recipient of an inventory share) |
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
| `modules` | list of [ModuleStatsOut](#modulestatsout) | Figures of the enabled modules that report any (currently `noten`, `inventar`, `organisation`, and `ausschuss`, keys see [Endpoints, noten](endpunkte.md#metrics-of-the-noten-module), [Endpoints, inventar](endpunkte.md#metrics-of-the-inventar-module), [Endpoints, organisation](endpunkte.md#metrics-of-the-organisation-module), and [Endpoints, ausschuss](endpunkte.md#metrics-of-the-ausschuss-module)). New field, always present |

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

### InstrumentSection

Register of an instrument (#904), in the order of a score.

| Value | Meaning |
|---|---|
| `partitur` | Score/Conductor |
| `holz` | Woodwinds |
| `blech` | Brass |
| `schlagwerk` | Percussion |
| `sonstiges` | Other |

### InstrumentSynonymOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the synonym |
| `synonym` | text | the spelling |
| `tuning` | text? | the tuning the spelling carries (e.g. `B`), else `null` |
| `scope` | text | `standard` applies in every account, `own` only in the account of the group |

### InstrumentOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the instrument |
| `name` | text | name without tuning |
| `section` | [InstrumentSection](#instrumentsection) | register |
| `sort_order` | number | place in the list, ascending |
| `synonyms` | list of [InstrumentSynonymOut](#instrumentsynonymout) | the synonyms that apply to the caller, alphabetical |

### InstrumentListOut

| Field | Type | Meaning |
|---|---|---|
| `instruments` | list of [InstrumentOut](#instrumentout) | the list in score order |
| `can_add` | bool | whether the caller may change the list itself: `false` for a group in an installation with several accounts |

### InstrumentCreateIn

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | name without tuning, unique ignoring case |
| `section` | [InstrumentSection](#instrumentsection) | register, default `sonstiges` |
| `after` | text | place: empty for after the last instrument of the register, `start` for the top, otherwise the ID of the instrument it follows |

### InstrumentOrderIn

| Field | Type | Meaning |
|---|---|---|
| `ids` | list of UUID, **required** | the instruments first to last, missing ones follow behind |

### InstrumentMoveIn

| Field | Type | Meaning |
|---|---|---|
| `direction` | text, **required** | `up` or `down` |

### InstrumentSectionIn

| Field | Type | Meaning |
|---|---|---|
| `section` | [InstrumentSection](#instrumentsection), **required** | the new register |

### InstrumentUpdateIn

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | new name without tuning |
| `section` | [InstrumentSection](#instrumentsection)? | new register |

At least one of the fields is required, otherwise `422`.

### SynonymIn

| Field | Type | Meaning |
|---|---|---|
| `synonym` | text, **required** | the spelling, unique within its scope |

### AccountOwnerOut

An owner of an account.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the user, `user_id` of the owner endpoints |
| `display_name` | text |  |
| `email` | text or `null` |  |

### AdminAccountOut

An account as the app admin sees it.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID |  |
| `name` | text |  |
| `state` | [AccountState](#accountstate) | state of the account |
| `owners` | list of [AccountOwnerOut](#accountownerout) | owners |
| `groups` | list of [AccountGroupOut](#accountgroupout) | groups of the account |
| `quota_profile_id` | UUID or `null` | quota profile, `null` for none |
| `quota_overrides` | object | limits of the account that win over its profile: counter ([QuotaMetric](#quotametric)) to value (bytes for `storage`) |

### AdminAccountDetailOut

An account with everything its page in the app administration shows (#970). It has all fields of [AdminAccountOut](#adminaccountout) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID |  |
| `name` | text |  |
| `state` | [AccountState](#accountstate) | state of the account |
| `owners` | list of [AccountOwnerOut](#accountownerout) | owners |
| `groups` | list of [AccountGroupOut](#accountgroupout) | groups of the account |
| `quota_profile_id` | UUID or `null` | quota profile, `null` for none |
| `quota_overrides` | object | limits of the account that win over its profile |
| `usage` | list of [UsageOut](#usageout) | all counters of the account with their limits |
| `quota_history` | object name → list of [DayValue](#dayvalue) | history of the last 90 days per counter: `quota_storage`, `quota_members`, `quota_groups`, `quota_import_pages` |
| `exports` | list of [ExportOut](#exportout) | exports of the account, newest first |

### AdminAccountStatsOut

The figures of one account in the overview of the app admin, never a title or a person (#970).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID? | id of the account, for `GET /admin/accounts/{account_id}` |
| `name` | text |  |
| `groups` | number | number of groups of the account |
| `figures` | object | newest values summed over the groups: `sets_complete`, `sets_incomplete`, `sets_missing`, `parts`, `storage_bytes`, `setlists`, `members`, `active_7`, `active_30` |
| `quota` | object | newest quota values of the account by name (`quota_storage` and so on) |
| `modules` | list of [ModuleStatsOut](#modulestatsout) | figures of the modules at least one group has switched on |

### AdminGeneralOut

The general data of the installation (#970).

| Field | Type | Meaning |
|---|---|---|
| `instance_name` | text | name of the installation (`INSTANCE_NAME`) |
| `base_url` | text | public address (`BASE_URL`) |
| `oidc_provider` | text | `pocketid`, `authentik`, `authelia`, `entra` or `generic` |
| `build` | [AdminBuildOut](#adminbuildout) | the running build |
| `changelog_url` | text? | page of the release or list of releases, `null` without `SOURCE_URL` |
| `source_url` | text? | `SOURCE_URL` of the installation, `null` when unset |
| `license` | text | SPDX identifier of the licence of Tutti, `AGPL-3.0-or-later` |
| `license_url` | text? | licence text in the source repository, `null` without `SOURCE_URL` |
| `mail` | [AdminMailOut](#adminmailout) | state of the email relay |

### AdminBuildOut

What the running build knows about itself (#970).

| Field | Type | Meaning |
|---|---|---|
| `version` | text? | version `YYYY.MM.N`, `null` for a development build |
| `revision` | text? | full commit, `null` when unknown |
| `created` | text? | build time as ISO 8601, `null` when unknown |
| `previous_tag` | text? | release the changes count from, `null` for none |
| `changes` | list of [AdminChangeOut](#adminchangeout) | changes since `previous_tag`, newest first |

### AdminChangeOut

One change of the changelog (#970).

| Field | Type | Meaning |
|---|---|---|
| `subject` | text | subject of the commit |
| `commit` | text | short hash, empty in the public image |
| `category` | text? | key of the release-notes category, `null` for builds without categories |

### AdminMailOut

The email relay of the installation without its password (#970).

| Field | Type | Meaning |
|---|---|---|
| `enabled` | boolean | `false` without `SMTP_HOST` and `SMTP_FROM_ADDRESS` |
| `host` | text | address of the relay |
| `port` | number | port of the connection |
| `security` | text | `starttls`, `ssl` or `none` |
| `login` | boolean | whether a user name is set |
| `sender` | text | sender address, empty while sending is off |
| `verify_tls` | boolean | whether the certificate is checked |
| `plain_login` | boolean | `true` when the password goes over the net unencrypted |

### AccountCreateIn

Body of `POST /admin/accounts`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | name of the account |
| `owner_email` | text, **required** | email address of the first owner, who has logged in before |

### AccountUpdateIn

Body of `PATCH /admin/accounts/{account_id}`; at least one field, otherwise `422`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name |
| `state` | [AccountState](#accountstate) | new state: `active`, `read_only` or `deletion` |

### AccountGroupMoveIn

Body of `POST /admin/accounts/{account_id}/groups`.

| Field | Type | Meaning |
|---|---|---|
| `group_id` | UUID, **required** | group that moves into the account with its pieces |

### AccountOwnerIn

Body of `POST /admin/accounts/{account_id}/owners`.

| Field | Type | Meaning |
|---|---|---|
| `email` | text, **required** | email address of a user who has logged in before |

### AccountImportOut

Response of `POST /admin/accounts/import`.

| Field | Type | Meaning |
|---|---|---|
| `account` | [AdminAccountOut](#adminaccountout) | the new account |
| `notes` | list of text | what could not be taken over, in German, often empty |

### GroupCreateIn

Body of `POST /admin/groups`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | display name of the group |
| `slug` | text | short name for the address, derived from the name when left out |
| `account_id` | UUID or `null` | account of the group, the oldest account when left out |

### AdminGroupOut

A group created by the app admin.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID |  |
| `slug` | text |  |
| `name` | text |  |
| `account_id` | UUID | account of the group |

### QuotaProfileIn

Body of `POST /admin/quota-profiles` and `PUT /admin/quota-profiles/{profile_id}`. A limit without a value (`null` or left out) is unlimited.

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | name, unique among the profiles |
| `max_storage_bytes` | number or `null` | storage in bytes |
| `max_members` | number or `null` | members |
| `max_groups` | number or `null` | groups |
| `max_import_pages_month` | number or `null` | import pages a month |
| `max_vision_pages_month` | number or `null` | pages of the image analysis a month |
| `modules` | list of text | keys of the included modules, empty for all modules |

### QuotaProfileOut

A quota profile: the fields of [QuotaProfileIn](#quotaprofilein) and the id.

| Field | Type | Meaning |
|---|---|---|
| `name` | text, **required** | name, unique among the profiles |
| `max_storage_bytes` | number or `null` | storage in bytes |
| `max_members` | number or `null` | members |
| `max_groups` | number or `null` | groups |
| `max_import_pages_month` | number or `null` | import pages a month |
| `max_vision_pages_month` | number or `null` | pages of the image analysis a month |
| `modules` | list of text | keys of the included modules, empty for all modules |
| `id` | UUID |  |

### AccountQuotaIn

Body of `PUT /admin/accounts/{account_id}/quota`.

| Field | Type | Meaning |
|---|---|---|
| `profile_id` | UUID or `null` | quota profile of the account, `null` for none |
| `overrides` | object | own limits that win over the profile: counter ([QuotaMetric](#quotametric)) to value (bytes for `storage`) |

### CatalogPieceIn

Body of `POST /admin/catalog` and `PUT /admin/catalog/{piece_id}`; a field left out is emptied.

| Field | Type | Meaning |
|---|---|---|
| `title` | text, **required** | title of the piece |
| `composer` | text or `null` | composer |
| `arranger` | text or `null` | arranger |
| `publisher` | text or `null` | publisher |
| `genre` | text or `null` | genre |
| `gema_work_number` | text or `null` | GEMA work number |

### CatalogPieceOut

A reference piece: the fields of [CatalogPieceIn](#catalogpiecein) and the id.

| Field | Type | Meaning |
|---|---|---|
| `title` | text, **required** | title of the piece |
| `composer` | text or `null` | composer |
| `arranger` | text or `null` | arranger |
| `publisher` | text or `null` | publisher |
| `genre` | text or `null` | genre |
| `gema_work_number` | text or `null` | GEMA work number |
| `id` | UUID |  |

### CatalogListOut

Response of `GET /admin/catalog`.

| Field | Type | Meaning |
|---|---|---|
| `pieces` | list of [CatalogPieceOut](#catalogpieceout) | at most 200 pieces by title |
| `total` | number | number of all reference pieces, not only the matches |

### GroupModulesIn

Body of `PUT /g/{slug}/settings/modules` (#918).

| Field | Type | Meaning |
|---|---|---|
| `modules` | list of text | keys of the modules that are on afterwards; modules not named are off, their data stays |

### GroupModuleSwitchOut

A module with its state in `GroupSettingsOut` (#918).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | identifier of the module |
| `label` | text | name of the module in the interface |
| `enabled` | boolean | switched on for the group |
| `available` | boolean | the quota profile of the account includes the module; one that is not cannot be switched on |

### GroupSettingsIn

Body of `PUT /g/{slug}/settings` (#918).

| Field | Type | Meaning |
|---|---|---|
| `name` | text | display name of the group, not empty |
| `print_primary_color` | text | primary color of printouts as `#rrggbb` |
| `print_accent_color` | text | accent color of printouts as `#rrggbb` |
| `print_font` | text | font of printouts, a key of `print_fonts` of the settings |

### GroupSettingsOut

Settings of a group under Administration → General (#918), response of `GET /g/{slug}/settings` and of every writing route below it.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | display name |
| `slug` | text | short name, part of every group path |
| `print_primary_color` | text | `#rrggbb` |
| `print_accent_color` | text | `#rrggbb` |
| `print_font` | text | key of the print font, one of `print_fonts` |
| `print_fonts` | list of text | keys of the print fonts to choose from |
| `modules` | list of [GroupModuleSwitchOut](#groupmoduleswitchout) | every module in default order |
| `logo_name` | text or `null` | name of the uploaded logo file, empty without a logo or when unknown |
| `has_logo` | boolean | the group has a logo |
| `logo_uploaded_at` | timestamp or `null` | when the logo was uploaded |
| `heading_font_name` | text or `null` | display name of the heading font, empty without one |

### GroupSlugIn

Body of `PUT /g/{slug}/settings/slug` (#918).

| Field | Type | Meaning |
|---|---|---|
| `slug` | text | new short name, normalised like at creation; the old address keeps redirecting |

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

An export job of an account or, since #924, of a part of a group (`/g/{slug}/export/{module}`); the fields are the same.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | |
| `state` | [ExportState](#exportstate) | Progress |
| `created_at` | timestamp | |
| `finished_at` | timestamp? | when it finished or failed |
| `expires_at` | timestamp? | until when the ZIP is available |
| `size_bytes` | number? | Size of the ZIP |
| `error` | text? | why an export failed, in the language of the request |

### ExportPartOut

A part of a group that the member may export on its own (`GET /g/{slug}/export`, #924).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | Module key or `allgemein` for the group's core data; the value for `{module}` in `/g/{slug}/export/{module}` |
| `name` | text | Name of the part, in German |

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
| `register_role_ids` | list of UUID | The part of `role_ids` the member administration gave because a function runs (source `register`, #714). These roles end with the function and cannot be taken away by hand; all others were given by hand (`manual`). Empty if no function gives a role |
| `from_oidc` | bool | Always `false`: memberships live in the app, the provider assigns none. Only present for v1 clients, optional (default `false`), do not evaluate |

### MemberRolesInput

| Field | Type | Meaning |
|---|---|---|
| `role_ids` | list of UUID, **required** | the roles the member holds from now on, at least one |

### MemberCandidateOut

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the user, `user_id` of `POST /members` |
| `display_name` | text | |
| `email` | text? | |

### MemberAddInput

| Field | Type | Meaning |
|---|---|---|
| `user_id` | UUID, **required** | a user of `GET /members/candidates` |
| `role_ids` | list of UUID | the roles of the new member, only for a caller with `gruppe.rollen` (else `403`). Left out, the member starts as `Mitglied` |

### OpenLoansOut

| Field | Type | Meaning |
|---|---|---|
| `total` | number | number of open loans over all kinds |
| `phrase` | text | the numbers by kind as a sentence part, empty without open loans |

### LeaveOut

| Field | Type | Meaning |
|---|---|---|
| `open_loans` | [OpenLoansOut](#openloansout) | what the member still has to give back, leaving counts anyway |

### RoleLogEntry

| Field | Type | Meaning |
|---|---|---|
| `at` | timestamp | |
| `actor` | text | Name of the user who made the change, at the time of the change |
| `action` | text | `role.create`, `role.update`, `role.delete`, `member.add` (added on the web or by the member records), `member.roles`, `member.remove`, `member.role_added` and `member.role_removed` (role given or taken away because of a function of the member records, #714; the detail names role and function), `register.link` (login linked to a person of the member records) or `register.unlink` |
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

### PersonalTaskOut

An open task of the member from any module (`tasks` in `PersonalTasksOut`, #597).

| Field | Type | Meaning |
|---|---|---|
| `module` | text | key of the module: `organisation` or `ausschuss` |
| `id` | UUID | id of the task in its module |
| `title` | text | title |
| `due_on` | date? | due day |
| `status` | text | `open` or `in_progress` |
| `status_label` | text | name of the status in the language of the request |
| `context` | text | where it comes from, in the language of the request: the project or the day of the meeting, never the text of an agenda item |
| `path` | text | page of the task below `/g/{slug}` of the web app, where it is worked on |
| `overdue` | bool | the due day lies before today |

### PersonalTasksOut

Response of `GET /g/{slug}/mine/tasks` (#597).

| Field | Type | Meaning |
|---|---|---|
| `tasks` | list of [PersonalTaskOut](#personaltaskout) | the next due first, those without a day last |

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

## Start pages of the modules

The start pages of the modules Noten, Inventory and Organisation as data (#969), endpoints `GET …/music/overview`, `GET …/inventory/overview` and `GET …/organisation/overview` (see [Endpoints](endpunkte.md#get-apiv1gslugmusicoverview)). All texts are in the language of the request, every `path` is a page of the web app below `/g/{slug}`.

### ModuleOverviewOut

The start page of a module.

| Field | Type | Meaning |
|---|---|---|
| `figures` | list of [OverviewFigureOut](#overviewfigureout) | the current figures; those about loans, condition and money only with the permission |
| `charts` | list of [OverviewChartOut](#overviewchartout) | the charts the reader may see |
| `attention` | list of [AttentionBlockOut](#attentionblockout) | what needs attention or is coming up, blocks without entries included; empty for a module without such blocks |

### OverviewFigureOut

A current figure.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable name, starts with the key of the module, e.g. `noten.sets` |
| `label` | text | name |
| `value` | number | the count, whole euros with the unit `€` |
| `unit` | text | `€` for an amount, empty for a count |
| `path` | text or `null` | page the figure leads to |

### OverviewChartOut

A column chart as data.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable name, starts with the key of the module, e.g. `inventar.costs` |
| `title` | text | title |
| `categories` | list of text | short labels of the columns |
| `details` | list of text | long labels of the same categories |
| `series` | list of [OverviewSeriesOut](#overviewseriesout) | the series, stacked bottom to top |
| `unit` | text | `€` for amounts, empty for counts |
| `path` | text or `null` | page the title leads to |
| `note` | text | short note on what does not count, may be empty |
| `alert_index` | number or `null` | index of the category the page marks as overdue |

### OverviewSeriesOut

A series of a chart.

| Field | Type | Meaning |
|---|---|---|
| `label` | text | name of the series |
| `values` | list of number or decimal text | one value per category: counts as numbers, euros as decimal text |

### AttentionBlockOut

A list of what needs attention or is coming up.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | stable key of the block |
| `title` | text | heading |
| `soon` | bool | `true` for "coming up", `false` for "needs attention" |
| `total` | number | number of all matching entries |
| `entries` | list of [AttentionEntryOut](#attentionentryout) | the first entries, at most five |
| `more_path` | text or `null` | page with the full list |

### AttentionEntryOut

A line of an attention block.

| Field | Type | Meaning |
|---|---|---|
| `label` | text | name of the object |
| `path` | text | page of the object |
| `detail` | text | short addition (recipient, reason), may be empty |
| `on` | date or `null` | due or event day |
| `on_label` | text | word before the day (`overdue since`), empty without a day |
| `overdue` | bool | whether the page marks the line as overdue |

## Score sets

### ScoreColumnsIn

Body and response of `PUT /g/{slug}/profile/columns` (#922).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `columns` | list of text? | yes | Keys of the fields next to the title, see `score_columns` in [Me](#me). Unknown keys are dropped, an empty list means "title only", `null` the default. In the response: what is stored, in column order |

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
| `register` | Person of the member register (module Mitgliederverwaltung), for example a child without an account (#721) |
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
| `recipient_kind` | [RecipientKind](#recipientkind) | Member, person of the member register or free text |
| `recipient_membership_id` | UUID? | Membership for `member`, `null` for free text or after leaving |
| `recipient_register_person_id` | UUID? | Person of the member register for `register`, otherwise `null`. New field (#721) |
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
| `recipient` | text | without `register_person_id` | Name, at most 200 characters, default empty. If it matches exactly one member, it becomes `member`; if it matches exactly one person of the member register (module switched on), it becomes `register`, otherwise `text`. If both `recipient` and `register_person_id` are missing, the server answers `422` "Bitte angeben, wer es bekommt." |
| `register_person_id` | UUID? | no | Person of the group's member register (`recipient_kind` = `register`). Needs the module Mitgliederverwaltung, otherwise and for a person of another club `422`. Replaces `recipient`. New optional field (#721) |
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
| `recipient` | text | without `register_person_id` | Name, at most 200 characters, default empty. If it matches exactly one member, it becomes `member`; if it matches exactly one person of the member register (module switched on), it becomes `register`, otherwise `text`. If both `recipient` and `register_person_id` are missing, the server answers `422` "Bitte angeben, wer es bekommt." |
| `register_person_id` | UUID? | no | Person of the group's member register (`recipient_kind` = `register`). Needs the module Mitgliederverwaltung, otherwise and for a person of another club `422`. Replaces `recipient`. New optional field (#721) |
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

### HandoverReturnInput

Request of `POST /g/{slug}/loans/{loan_id}/handover` (#925).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `returned_on` | date? | no | Default today, not before the issue date, applies to all lines |
| `note` | text? | no | Note, at most 2000 characters, appended to every loan taken back |
| `lines` | list of [HandoverLineInput](#handoverlineinput) | yes | the objects that come back, at least 1, at most 500 |

### HandoverLineInput

One object of a handover that comes back.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `loan_id` | UUID | yes | Loan of the object, one from `GET …/handover` |
| `condition` | [Condition](#condition)? | no | Condition at return of this object: value or German meaning (`Gut`), anything else `422`. Empty leaves it unset |
| `quantity` | number? | no | only for stocks: units that come back, at least 1, at most the issued ones. Empty means all |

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
| `kind` | [SetlistKind](#setlistkind) | `event`, or `repertoire` for a folder |
| `type_id` | UUID? | Type of the event ([SetlistTypeOut](#setlisttypeout)), `null` for a folder. New field |
| `type_name` | text? | Name of the type as the group wrote it (e.g. Konzert), `null` for a folder. New field |
| `status` | [SetlistStatus](#setliststatus) | planned or played (a folder is always `planned`) |
| `played_at` | timestamp? | when marked as played |
| `sort_mode` | [SetlistSortMode](#setlistsortmode) | Order of the pieces. New field |
| `recordings` | list of [RecordingOut](#recordingout) | Recordings of the setlist, in stored order, empty if none, always empty for a folder (recordings exist only for events). Also in the sync (`GET /changes`). New field |

### RecordingOut

A recording of a setlist (for example a video of the performance).

| Field | Type | Meaning |
|---|---|---|
| `label` | text? | Label such as "Part 1", `null` if none |
| `url` | text | Web address (`http` or `https`), e.g. `https://video.example/performance-1` |

### SetlistDetail

A setlist with rows. Has all fields of [SetlistSummary](#setlistsummary) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `rows` | list of [RowOut](#rowout) | Rows in order, for played setlists the frozen state |
| `total_duration_seconds` | number | Sum of the known durations, pieces without a duration count 0 |
| `missing_durations` | number | Number of pieces without a duration (the sum is then incomplete) |
| `sections` | list of [SectionOut](#sectionout) | Duration per section (#995), empty if the setlist has no heading |

### SectionOut

Duration of one section of a setlist: a heading and the pieces up to the next heading. Rows that the forScore import writes into a draft as a hint ("Not imported yet: …") do not start a section. The durations of all sections add up to `total_duration_seconds`.

| Field | Type | Meaning |
|---|---|---|
| `row_index` | number? | Position of the heading in `rows`, counted from 0. `null` for the pieces before the first heading |
| `text` | text? | Text of the heading, `null` for the pieces before the first heading |
| `piece_count` | number | Number of pieces in the section |
| `duration_seconds` | number | Sum of the known durations, pieces without a duration count 0 |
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
| `kind` | [SetlistKind](#setlistkind) | yes | `event`, or `repertoire` for a folder. Cannot be changed after creation |
| `type_id` | UUID? | no | Type of the event, one of the types of the group. Omitted: the first type on create, the type stays on a change. Ignored for a folder. A type of another group or an unknown one gives `422`, a different type on a played setlist `409`. New optional field |
| `event_date` | date? | no | Day of the event, ignored for a folder |
| `location` | text? | no | Place, ignored for a folder |
| `sort_mode` | [SetlistSortMode](#setlistsortmode)? | no | Order of the pieces of a folder. If omitted: keep (`manual` for new ones). Other setlists are always `manual`. New optional field |
| `entries` | list of [EntryInput](#entryinput)? | no | all entries in order. Omitted or `null`: entries unchanged (when creating: empty). `[]`: remove all. Must be absent for a played setlist |
| `template_id` | UUID? | no | Only on create: template whose entries the new setlist gets (#854). A setlist template for `event`, a folder template for `repertoire`, otherwise `422`; not together with `entries`. Ignored on a change. New optional field |
| `recordings` | list of [RecordingInput](#recordinginput)? | no | all recordings, at most 10. Omitted or `null`: unchanged (when creating: none). `[]`: delete all. Replaces the whole list. Also allowed for played setlists. Events only: non-empty for a folder (`kind` = `repertoire`) gives `422`. To change only the recordings use `PUT …/recordings`. New optional field |

### RecordingInput

A recording when saving a setlist.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `label` | text? | no | Label, at most 100 characters, empty means none |
| `url` | text | yes | Web address, only `http` or `https` with a host, otherwise `422` |

### SetlistShareIn

Request of `PUT /g/{slug}/setlists/{setlist_id}/share` (#925).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `expires_on` | date? | no | last day the link works (until the end of the day), `null` or omitted: no expiry |
| `show_recordings` | boolean | no | Default `false`; `true` shows the recordings of the setlist on the public page |

### SetlistShareOut

The share link of a setlist (#925).

| Field | Type | Meaning |
|---|---|---|
| `active` | boolean | whether the setlist has a link that works; an expired one does not count |
| `url` | text? | public address (`<BASE_URL>/s/<token>`), `null` without a link |
| `expires_at` | timestamp? | end of the last day the link works, `null` without expiry or without a link |
| `show_recordings` | boolean | whether the page shows the recordings, `false` without a link |

### SetlistCreated

Response of `POST /g/{slug}/setlists`. Has all fields of [SetlistDetail](#setlistdetail) and additionally:

| Field | Type | Meaning |
|---|---|---|
| `dropped_pieces` | list of text | Titles of the pieces of the template that were left out because their score set was deleted since. Empty without a template. New field |

### SetlistTemplateOut

A template for setlists or folders (#854).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the template |
| `name` | text | Name, at most 100 characters, unique per kind in the group (case does not matter) |
| `kind` | [SetlistKind](#setlistkind) | `event` for a setlist template, `repertoire` for a folder template |
| `entries` | list of [TemplateEntryOut](#templateentryout) | Lines in order |

### TemplateEntryOut

One line of a template.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [SetlistEntryKind](#setlistentrykind) | Piece or heading |
| `score_set_id` | UUID? | Score set of a piece. `null` for headings and for a piece whose score set was deleted (it is left out when the template is used) |
| `title` | text? | Title of the piece when the template was saved |
| `text` | text? | Text of a heading |

### TemplateNameInput

Request of `POST /g/{slug}/setlists/{setlist_id}/template` and `PUT /g/{slug}/setlist-templates/{setlist_template_id}`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name of the template, at most 100 characters |

### SetlistCopyInput

Request of `POST /g/{slug}/setlists/{setlist_id}/copy`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | no | Name of the copy, at most 100 characters (else 422). Omitted: `Kopie von <name>` |
| `event_date` | date? | no | Date of the copy, ignored for a folder |
| `location` | text? | no | Place of the copy, ignored for a folder |

### SetlistTypeOut

A type a setlist can have (#853). Each group keeps its own list; new groups start with Konzert, Probe and Umzug.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | ID of the type |
| `name` | text | Name, at most 100 characters, unique in the group (case is ignored) |
| `position` | number | Place in the list, from 0 |
| `setlist_count` | number | how many setlists have the type |

### SetlistTypeInput

Request of `POST` and `PUT /g/{slug}/setlist-types…`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | on create | Name. Omitted on a change: stays |
| `position` | number? | no | new place in the list from 0, past the end means "to the end". Omitted: stays, on create the type goes last |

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

### ShowRecordingsIn

Body and response of `PUT /g/{slug}/folder/recordings` (#922).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `show` | boolean | yes | `true` shows the links to the recordings, `false` hides them |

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
| `description` | text? | no | Description, at most 40000 characters |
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
| `description` | text? | no | at most 40000 characters |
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
| `description` | text? | no | at most 40000 characters |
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

A task of the planning.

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

Response of `GET`, `PUT` and `DELETE …/projects/{project_id}/info-sheet`: all fields of [InfoSheetFields](#infosheetfields) and

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | Project |
| `own` | bool | `false` while the project uses the texts of the group's print template |

### PrintTemplateOut

A group's default texts for one kind of sheet, response of `GET …/print-templates` (as a list), `PUT` and `DELETE …/print-templates/{print_kind}`.

| Field | Type | Meaning |
|---|---|---|
| `key` | text | key of the kind, for example `info_sheet` (the value for `{print_kind}`) |
| `label` | text | name of the kind, in the language of the request |
| `description` | text | short description of what the kind is printed for |
| `own` | bool | `false` while the built-in texts apply |
| `max_length` | number | most characters of one text (2000) |
| `fields` | list of [PrintTextFieldOut](#printtextfieldout) | the texts of the kind |

### PrintTextFieldOut

One text of a kind of sheet, in [PrintTemplateOut](#printtemplateout).

| Field | Type | Meaning |
|---|---|---|
| `key` | text | key of the text, for example `intro`; the same key is used in the body of `PUT` |
| `label` | text | name of the text |
| `builtin` | text | built-in text, in the language of the request |
| `value` | text? | text in force; `null` if saved empty (left out of the sheet) |

### PrintTemplateIn

Body of `PUT …/print-templates/{print_kind}`. Replaces everything.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `texts` | object key to text? | yes | text per key of `fields`, at most `max_length` characters; omitted keys and `null` are saved empty, unknown keys are ignored. The placeholders are the same as for the info sheet |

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
| `body` | text? | no | Plain text with headings, at most 40000 characters |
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
| `text` | text? | no | Plain text with headings, at most 40000 characters. Empty or `null` removes the review |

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
| `note` | text? | no | at most 40000 characters |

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
| `register_person_id` | UUID? | linked person of the member register (#721), `null` without a link and while the member management module is off. With a link, `first_name`, `last_name`, `phone` and `email` show the register values (phone and email only if the record shares them with the club) |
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
| `note` | text? | no | at most 40000 characters |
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
| `note` | text? | at most 40000 characters |
| `archived` | bool? | archived |

### MembersInput

Body of `POST /g/{slug}/organisation/helpers/from-members`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_ids` | list of UUID | yes | Memberships of the group, 1 to 500 |
| `circle` | text? | no | Circle for all, at most 200 characters |

### RegisterInput

Body of `POST /g/{slug}/organisation/helpers/from-register`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `register_person_ids` | list of UUID | yes | People of the club's member register, 1 to 500 |
| `circle` | text? | no | Circle for all, at most 200 characters |

### RegisterLinkInput

Body of `PUT /g/{slug}/organisation/helpers/{helper_id}/register-person`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `register_person_id` | UUID? | yes | Person of the member register, `null` removes the link |

### RegisterCandidatesOut

Response of `GET /g/{slug}/organisation/helpers/register-candidates`.

| Field | Type | Meaning |
|---|---|---|
| `people` | list of [`RegisterCandidateOut`](#registercandidateout) | register people who are not in the directory yet |
| `matches` | list of [`RegisterMatchOut`](#registermatchout) | directory people without a link whose name matches exactly one register person |

### RegisterCandidateOut

| Field | Type | Meaning |
|---|---|---|
| `register_person_id` | UUID | Person in the register |
| `name` | text | Name |

### RegisterMatchOut

| Field | Type | Meaning |
|---|---|---|
| `helper_id` | UUID | Directory person without a link |
| `register_person_id` | UUID | matching person in the register |
| `name` | text | Name in the register |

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

### HelperImportResult

Response of `POST …/helpers/import`: the report of the check and, after a real run, what was written.

| Field | Type | Meaning |
|---|---|---|
| `headers` | list of text | column headers of the file |
| `mapping` | object field key to number | the mapping used, field to column index from 0 |
| `project_id` | UUID? | project that gets the answers |
| `new_circles` | list of text | circles the group's list gets |
| `rows` | list of [HelperImportRow](#helperimportrow) | one entry per data row of the file |
| `importable` | number | new people, plus existing ones when a project is chosen |
| `errors` | number | rows with `action` `error` |
| `created` | number | new people written, 0 for a check |
| `requests` | number | new requests written, 0 for a check |
| `skipped` | number | rows written without an invalid phone number or email, 0 for a check |

### HelperImportRow

What happens with one row of the list, in [HelperImportResult](#helperimportresult).

| Field | Type | Meaning |
|---|---|---|
| `row` | number | row number as in a spreadsheet, the header is row 1 |
| `action` | text | `create` (new person), `existing` (already in the card index), `skip` (no name, or repeated further up in the list) or `error` |
| `name` | text | recognised name |
| `answer` | [RequestStatus](#requeststatus) | answer for the project's request list |
| `messages` | list of text | notes on the row, in German |
| `person_id` | UUID? | the person for `existing` |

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
| `wishes` | text? | at most 40000 characters |
| `note` | text? | at most 40000 characters |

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
| `description` | text? | no | at most 40000 characters |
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

### CommitteeOrderInput

Body of `POST …/committee/rubrics/order`, `POST …/committee/seats/order` and `POST …/committee/offices/order`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `ids` | list of UUID | yes | Ids in the wanted order, at most 500, each once. Whatever is missing follows in the previous order |

### RubricOut

A rubric of the agenda (#593).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name, unique per group |
| `position` | number | Place in the order, from 0 |
| `archived` | bool | archived rubrics are no longer offered for new meetings and templates |
| `meetings` | number | Sections of meetings that were made from it |
| `templates` | number | Templates that list it |
| `responsible_ids` | list of UUID | members responsible for the rubric and all its topics (#842), by name |
| `responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | the same members with their names |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### RubricInput

Body of `POST /g/{slug}/committee/rubrics`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |

### RubricPatch

Body of `PATCH /g/{slug}/committee/rubrics/{rubric_id}`. All fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, no `null` |
| `archived` | bool | archive or restore, no `null` |
| `responsible_ids` | list of UUID | members of the group responsible for the rubric and all its topics (at most 50); replaces the list, `[]` empties it, a member of another group and `null` are `422`. Needs `ausschuss.vorlagen` like any change of a rubric |

### CommitteeTemplateSectionIn

A rubric in `CommitteeTemplateInput` and `CommitteeTemplatePatch`; the order of the list is the order of the rubrics.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `rubric_id` | UUID | yes | Rubric of the group, not archived (unless the template already lists it), each at most once |
| `blocks` | list of text | no | Building blocks: `appointments` (dates and invitations), `birthdays` |
| `preset` | text? | no | Markdown the preparation of a new item starts with, at most 50000 characters |

### CommitteeTemplateSectionOut

A rubric of a template.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `rubric_id` | UUID | Rubric |
| `rubric_name` | text | Current name of the rubric |
| `position` | number | Place in the template, from 0 |
| `blocks` | list of text | Building blocks: `appointments`, `birthdays` |
| `preset` | text? | Text preset |

### CommitteeRulesOut

Rules of procedure of a template or a meeting (#754).

| Field | Type | Meaning |
|---|---|---|
| `quorum_mode` | [QuorumMode](#quorummode) | `share`: a share of the members has to be there, `any`: any number is enough |
| `quorum_numerator` | number | Numerator of the share, default 1 |
| `quorum_denominator` | number | Denominator of the share, default 2; required are members times numerator over denominator, rounded up |
| `online_counts` | bool | people taking part online count as present, default `true` |
| `default_majority` | [Majority](#majority) | majority a new decision starts with, default `simple` |
| `casting_vote` | bool | the chair decides a tie, default `false` |
| `chair_from_offices` | bool | the chair comes from the offices, default `false` |
| `signature_lines` | list of [SignatureRole](#signaturerole) | lines to sign under the minutes, default `[chair, minutes]` |

### CommitteeRulesInput

`rules` in the body of `POST` and `PATCH …/committee/templates`. All fields optional; on creation what is left out takes the default, on change it stays. `null` counts as not sent.

| Field | Type | Meaning |
|---|---|---|
| `quorum_mode` | [QuorumMode](#quorummode) | default `share`; for a template of the kind `general_assembly` only `any` (the default of that kind, a sent `share` is `422`) |
| `quorum_numerator` | number | 1 to 100 |
| `quorum_denominator` | number | 1 to 100; the share may not exceed 1 or fall below 1/100 (else `422`) |
| `online_counts` | bool | default `true` |
| `default_majority` | [Majority](#majority) | default `simple` |
| `casting_vote` | bool | default `false` |
| `chair_from_offices` | bool | default `false` |
| `signature_lines` | list of [SignatureRole](#signaturerole) | each role at most once, default `[chair, minutes]` |

### CommitteeQuorumOut

Quorum of a meeting (#754), `quorum` in `CommitteeMeetingOut` and `MinutesMeetingOut`.

| Field | Type | Meaning |
|---|---|---|
| `mode` | [QuorumMode](#quorummode) | mode of the rules; always `any` for a general meeting |
| `members` | number | Members on the day of the meeting: people with a seat at an office that belongs to the committee (`in_committee`), each person once; a group without offices counts every seat |
| `present` | number | there (`present`, and `online` when `online_counts` is set); for a general meeting the entered number of people entitled to vote |
| `required` | number | fewest that have to be there: members times numerator over denominator rounded up, at least 1, `0` for the mode `any` (12 members and 1/2: 6) |
| `met` | bool | `true` when `present` reaches `required`; always `true` for a general meeting (`required` is 0, the app computes no "needed" value) |

### CommitteeCastingVoteOut

Deciding vote of the chair (#754), `casting_vote` in decisions and minutes.

| Field | Type | Meaning |
|---|---|---|
| `used` | bool | the chair decided a tie |
| `result` | [DecisionResult](#decisionresult)? | `accepted` or `rejected`; `null` when not used |

### MinutesCastingVoteOut

Deciding vote of the chair as the minutes show it (#754), `casting_vote` in [MinutesDecisionOut](#minutesdecisionout).

| Field | Type | Meaning |
|---|---|---|
| `used` | bool | the chair decided a tie |
| `result` | text? | `accepted` or `rejected`; `null` when not used |

### CommitteeCastingVoteInput

`casting_vote` in the body of a decision (#754).

| Field | Type | Meaning |
|---|---|---|
| `used` | bool | default `false`; `true` without `result` answers `422` |
| `result` | [DecisionResult](#decisionresult)? | needed when `used`; cleared if not |

### CommitteeTemplateOut

A meeting template with its rubrics (#593).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name of the template |
| `title` | text? | Title a meeting made from it starts with |
| `location` | text? | Place |
| `starts_at` | text? | Start `HH:MM`, on a quarter of an hour |
| `ends_at` | text? | End `HH:MM`, on a quarter of an hour |
| `is_default` | bool | Default template of the group, at most one |
| `sections` | list of [CommitteeTemplateSectionOut](#committeetemplatesectionout) | Rubrics in order |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Rules of procedure (#754): quorum, majority, deciding vote, lines to sign; a meeting made from the template copies them |
| `assembly` | [AssemblyRulesOut](#assemblyrulesout) | Kind of meeting and rules of a general meeting (#755): periods for the invitation and for motions; a meeting made from the template copies them |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeTemplateInput

Body of `POST /g/{slug}/committee/templates`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `title` | text? | no | at most 200 characters |
| `location` | text? | no | at most 200 characters |
| `starts_at` | time? | no | `HH:MM`, on a quarter of an hour |
| `ends_at` | time? | no | `HH:MM`, on a quarter of an hour, not before `starts_at` |
| `is_default` | bool | no | default of the group, default `false`; the first template becomes the default anyway |
| `sections` | list of [CommitteeTemplateSectionIn](#committeetemplatesectionin) | no | Rubrics in order, at most 50 |
| `rules` | [CommitteeRulesInput](#committeerulesinput) | no | Rules of procedure; fields left out take the default (half of the members, online counts, simple majority, no deciding vote, chair not from offices, signatures `chair` and `minutes`) |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput)? | no | Kind and rules of a general meeting; what is left out takes the default (committee sitting, no periods, not extraordinary) |

### CommitteeTemplatePatch

Body of `PATCH /g/{slug}/committee/templates/{committee_template_id}`. All fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, no `null` |
| `title` | text? | new title, `null` or empty removes it |
| `location` | text? | new place, `null` or empty removes it |
| `starts_at` | time? | new start, `null` removes it |
| `ends_at` | time? | new end, `null` removes it |
| `is_default` | bool | `true` takes the mark from the previous default, `false` leaves the group without a default, no `null` |
| `sections` | list of [CommitteeTemplateSectionIn](#committeetemplatesectionin) | replaces all rubrics; left out they stay |
| `rules` | [CommitteeRulesInput](#committeerulesinput) | only the fields sent inside `rules` change; no `null` for the fields |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput) | only the fields sent change; periods and form can be emptied with `null` |

### CommitteeTemplateCopyInput

Body of `POST …/committee/templates/{committee_template_id}/copy`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text? | no | Name of the copy, at most 200 characters; without it "<name> (Kopie)" |

### SeatOut

A seat of the line-up of the committee (#593).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | Member of the group, `null` for a free-text name |
| `name` | text? | Free-text name, `null` for a member |
| `display_name` | text? | Display name of the member or the free text |
| `short_name` | text? | Nickname for the minutes ("Toni", "Anna B."), unique per group |
| `function` | text? | Function in the committee, e.g. "Kassier" |
| `office_id` | UUID? | Office of the seat (`…/offices`), `null` without an office or after the office was deleted |
| `kind` | [SeatKind](#seatkind) | Kind of seat |
| `elected_on` | date? | Day of the election or appointment |
| `elected_until` | date? | End of the term |
| `position` | number | Place in the order, from 0 |
| `active_from` | date? | First day |
| `active_to` | date? | Last day, empty while the seat is held |
| `current` | bool | `false` once the last day has passed |
| `lacks_read` | bool? | `true` when the member has no role with `ausschuss.lesen` and cannot open the minutes; `null` for a name, an ended seat, and callers without `ausschuss.vorlagen` |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### SeatInput

Body of `POST /g/{slug}/committee/seats`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_id` | UUID? | no | Member of the same group; wins over `name` |
| `name` | text? | no | Free-text name without an account, at most 200 characters; required when no member is named |
| `short_name` | text? | no | Nickname, at most 100 characters, unique per group (case does not matter) |
| `function` | text? | no | Function, at most 200 characters; empty takes the name of the office, if there is one |
| `active_from` | date? | no | First day |
| `active_to` | date? | no | Last day, not before `active_from` |
| `office_id` | UUID? | no | Office of the same group |
| `elected_on` | date? | no | Day of the election or appointment |
| `elected_until` | date? | no | End of the term, not before `elected_on`; empty is suggested from `term_years` with an office and `elected_on` (only for `elected` and `appointed`) |
| `kind` | [SeatKind](#seatkind) | no | Kind of seat, default `elected` |

### SeatPatch

Body of `PATCH /g/{slug}/committee/seats/{seat_id}`. All fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID? | new member; sending `membership_id` or `name` replaces the person, only what is sent counts |
| `name` | text? | new free-text name |
| `short_name` | text? | new nickname, `null` or empty removes it |
| `function` | text? | new function, `null` or empty removes it |
| `active_from` | date? | new first day, `null` removes it |
| `active_to` | date? | last day; a date lets somebody step down, `null` makes the seat held again |
| `office_id` | UUID? | new office, `null` detaches the seat from its office |
| `elected_on` | date? | new day of the election, `null` removes it |
| `elected_until` | date? | new end of the term, `null` removes it (nothing is suggested when changing) |
| `kind` | [SeatKind](#seatkind)? | new kind of seat; `null` leaves it unchanged |

### OfficeOut

An office of the committee (#753). Offices grant no permissions.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | Name, unique per group (case does not matter) |
| `seats_min` | number | Fewest people who hold the office |
| `seats_max` | number | Most people who hold it |
| `in_committee` | bool | `false` for offices outside the committee, e.g. auditing |
| `appointment` | [OfficeAppointment](#officeappointment) | elected or appointed |
| `term_years` | number | Term in years |
| `is_chair` | bool | Chair office |
| `position` | number | Place in the order, from 0 |
| `bylaw_ref` | text? | Place in the regulations as typed, e.g. "§ 8 Abs. 2" |
| `held` | number | People who hold it now (seats that have not ended) |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### OfficeInput

Body of `POST /g/{slug}/committee/offices`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | Name, 1 to 200 characters, unique per group |
| `seats_min` | number | no | Default 1, 0 to 50 |
| `seats_max` | number | no | Default 1, not below `seats_min`, at most 50 |
| `in_committee` | bool | no | Default `true` |
| `appointment` | [OfficeAppointment](#officeappointment) | no | Default `elected` |
| `term_years` | number | no | Default 2, 1 to 10 |
| `is_chair` | bool | no | Default `false` |
| `bylaw_ref` | text? | no | Place in the regulations, short text |

### OfficePatch

Body of `PATCH /g/{slug}/committee/offices/{office_id}`. All fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | new name |
| `seats_min` | number? | new minimum |
| `seats_max` | number? | new maximum |
| `in_committee` | bool? | new |
| `appointment` | [OfficeAppointment](#officeappointment)? | new |
| `term_years` | number? | new term |
| `is_chair` | bool? | new |
| `bylaw_ref` | text? | new reference, `null` removes it |

### MeetingKind

Kind of a meeting (#755), value of `kind` in the meetings.

| Value | Meaning |
|---|---|
| `committee` | sitting of the committee |
| `general_assembly` | general meeting |

### DecisionKind

Kind of a decision (#755), value of `kind` in the decisions.

| Value | Meaning |
|---|---|
| `general` | ordinary decision |
| `discharge` | discharge of a body (`discharge_body`) |
| `bylaw_change` | change of the statute; adopts the draft `bylaw_version_id` and is taken over with `POST …/decisions/{decision_id}/adopt-bylaw` |

### AssemblyRulesOut

Kind of a meeting and rules of a general meeting (#755), in templates and meetings.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [MeetingKind](#meetingkind) | `committee` or `general_assembly` |
| `notice_days` | number? | days before the meeting by which the invitation has to be published; `null`: no period |
| `notice_form` | text? | form of publication, free text, e.g. "official gazette" |
| `motion_days` | number? | days before the meeting by which motions of members have to be in; `null`: no period |
| `extraordinary` | bool | extraordinary general meeting |

### AssemblyRulesInput

Kind and rules of a general meeting in the body; what is left out stays as it is. `notice_days`, `notice_form` and `motion_days` can be emptied with `null`, a `null` for `kind` or `extraordinary` counts as not sent.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [MeetingKind](#meetingkind)? | no | default `committee` |
| `notice_days` | number? | no | 0 to 365 |
| `notice_form` | text? | no | up to 200 characters |
| `motion_days` | number? | no | 0 to 365 |
| `extraordinary` | bool? | no | default `false` |

### AssemblyWarningOut

A hint about the preparation of a general meeting; it blocks nothing.

| Field | Type | Meaning |
|---|---|---|
| `code` | text | `notice_late` (invitation published too late), `notice_overdue` (no invitation and the period has run out), `late_motion` (motion after the period) or `bylaw_not_announced` (change of the statute the invitation did not name) |
| `message` | text | text of the hint in the language of the request |
| `topic_id` | UUID? | motion the hint is about |
| `decision_id` | UUID? | decision the hint is about |

### AssemblyMotionOut

A motion of a member for the meeting.

| Field | Type | Meaning |
|---|---|---|
| `topic_id` | UUID | topic of the motion |
| `title` | text | title |
| `motion_by` | text? | who puts the motion |
| `received_on` | date? | day it came in |
| `late` | bool | came in after the period for motions (late; Tutti does not judge whether it is admissible) |

### AssemblyTimelineOut

The periods of a general meeting.

| Field | Type | Meaning |
|---|---|---|
| `meeting_day` | date | day of the meeting |
| `notice_deadline` | date? | latest day to publish the invitation: day of the meeting minus `notice_days`; `null` without a period |
| `motion_deadline` | date? | last day for motions: day of the meeting minus `motion_days` |
| `published_on` | date? | day the invitation was published |
| `motions` | list of [AssemblyMotionOut](#assemblymotionout) | motions for the meeting: topics with `is_motion` that are on its agenda or wanted for its day; confidential ones only with `ausschuss.vertraulich` |
| `warnings` | list of [AssemblyWarningOut](#assemblywarningout) | hints |

### MeetingAssemblyOut

What a general meeting adds to a meeting.

| Field | Type | Meaning |
|---|---|---|
| `rules` | [AssemblyRulesOut](#assemblyrulesout) | kind and rules |
| `published_on` | date? | day the invitation was published |
| `voters_present` | number? | people entitled to vote present |
| `guests` | number? | guests |
| `timeline` | [AssemblyTimelineOut](#assemblytimelineout) | periods with hints |

### ElectionCandidateOut

A candidate of an election.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | member of the group |
| `name` | text? | free-text name, `null` for a member |
| `display_name` | text? | display name |
| `votes` | number? | votes |
| `elected` | bool | the elected person; at most one per election |

### ElectionCandidateInput

A candidate in the body: a member or a name.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_id` | UUID? | no | member of the group |
| `name` | text? | no | free-text name, up to 200 characters |
| `votes` | number? | no | votes, from 0 |
| `elected` | bool | no | default `false` |

### ElectionOut

The result of one election of a general meeting (#755).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | meeting |
| `office_id` | UUID? | office of the group, if there is one |
| `office_name` | text | name of the office as the minutes show it |
| `seat_id` | UUID? | seat of the predecessor the election replaces |
| `by_election` | bool | by-election |
| `term_starts_on` | date? | first day of the term; `null`: day of the meeting |
| `accepted` | bool? | whether the elected person accepts; `null`: open |
| `position` | number | order in the meeting |
| `adopted_seat_id` | UUID? | seat made by taking the result over; `null` before |
| `adopted` | bool | whether the result was taken over into the line-up |
| `candidates` | list of [ElectionCandidateOut](#electioncandidateout) | candidates |

### ElectionInput

Body of `POST …/meetings/{meeting_id}/elections`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `office_id` | UUID? | no | office of the group |
| `office_name` | text? | no | up to 200 characters; left out: the name of the office |
| `seat_id` | UUID? | no | seat of the predecessor |
| `by_election` | bool | no | default `false` |
| `term_starts_on` | date? | no | first day of the term |
| `accepted` | bool? | no | whether the elected person accepts |
| `candidates` | list of [ElectionCandidateInput](#electioncandidateinput) | no | candidates, default empty |

### ElectionPatch

Body of `PATCH …/meetings/{meeting_id}/elections/{election_id}`. All fields optional, only fields sent change; `candidates` replaces the list.

| Field | Type | Meaning |
|---|---|---|
| `office_id` | UUID? | office of the group |
| `office_name` | text? | name of the office, up to 200 characters |
| `seat_id` | UUID? | seat of the predecessor |
| `by_election` | bool | by-election |
| `term_starts_on` | date? | first day of the term |
| `accepted` | bool? | whether the elected person accepts |
| `candidates` | list of [ElectionCandidateInput](#electioncandidateinput) | replaces the candidates |

### ElectionPointOut

A seat or place the general meeting has to elect on the day of the meeting.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `seat` (a term ends) or `vacancy` (a place is missing) |
| `office_id` | UUID? | office |
| `office_name` | text | name of the office, else the function of the seat |
| `seat_id` | UUID? | seat, for `seat` |
| `reason` | text? | why the seat is due, as `reason` in [DueSeatOut](#dueseatout) |
| `missing` | number? | places missing, for `vacancy` |

### AssemblyOut

Response of `GET …/meetings/{meeting_id}/assembly`: the preparation of a general meeting.

| Field | Type | Meaning |
|---|---|---|
| `assembly` | [MeetingAssemblyOut](#meetingassemblyout) | kind, rules, periods and hints |
| `elections_due` | list of [ElectionPointOut](#electionpointout) | what the point "Elections" has to cover on the day of the meeting |
| `elections` | list of [ElectionOut](#electionout) | results noted so far |

### AssemblyTemplateOut

Response of `POST …/templates/general-assembly-default`.

| Field | Type | Meaning |
|---|---|---|
| `created` | bool | `false` when the group had the template already |
| `template` | [CommitteeTemplateOut](#committeetemplateout) | the template |

### BylawAdoptedOut

Response of `POST …/decisions/{decision_id}/adopt-bylaw`.

| Field | Type | Meaning |
|---|---|---|
| `version_id` | UUID | adopted version of the regulations |
| `status` | text | state of the version, here `adopted` |
| `adopted_on` | date? | day of the decision |

### AssemblySummaryOut

A general meeting in the list for members who read the regulations.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | title |
| `day` | date | day |
| `status` | [MeetingStatus](#meetingstatus) | state |
| `published_on` | date? | day the invitation was published |
| `extraordinary` | bool | extraordinary |
| `minutes_available` | bool | whether the closed minutes can be read |

### AssemblyAgendaItemOut

A non-confidential point of the agenda, without preparation text.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | title |

### AssemblyAgendaSectionOut

A heading of the agenda with its points.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | name |
| `items` | list of [AssemblyAgendaItemOut](#assemblyagendaitemout) | points |

### AssemblyDetailOut

A general meeting a member reads. Plus all fields of [AssemblySummaryOut](#assemblysummaryout).

| Field | Type | Meaning |
|---|---|---|
| `location` | text? | place |
| `agenda` | list of [AssemblyAgendaSectionOut](#assemblyagendasectionout)? | headings and non-confidential points; `null` before the invitation was published (readers of the committee see it before) |
| `minutes` | [CommitteeMinutesOut](#committeeminutesout)? | the closed minutes without confidential items; without `ausschuss.lesen` no tasks, appointments, birthdays, links or topic lists; `null` until they are closed |

### AssemblyInvitationOut

The invitation to a general meeting (#971).

| Field | Type | Meaning |
|---|---|---|
| `group_name` | text | name of the group |
| `title` | text | title of the meeting |
| `extraordinary` | bool | extraordinary meeting |
| `day` | date | day of the meeting |
| `starts_at` | text? | start `HH:MM:SS`; `null` without a time |
| `ends_at` | text? | end `HH:MM:SS`; `null` without a time |
| `location` | text? | place |
| `online_url` | text? | address to join online |
| `notice_form` | text? | form of publication, e.g. "gazette" |
| `published_on` | date? | day of the invitation; `null` before |
| `motion_deadline` | date? | last day for motions; `null` without a deadline |
| `sections` | list of [AssemblyInvitationSectionOut](#assemblyinvitationsectionout) | agenda without confidential points |
| `announcements` | list of [AssemblyInvitationAnnouncementOut](#assemblyinvitationannouncementout) | announced changes of the statute |
| `text` | text | the invitation as text for the gazette or the website, UTF-8, as on the page and in the text file |
| `filename` | text | file name of the PDF of the invitation |

### AssemblyInvitationSectionOut

A heading of the agenda in the invitation.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | name of the heading |
| `points` | list of text | titles of the points that are not confidential |

### AssemblyInvitationAnnouncementOut

A change of the statute the agenda announces.

| Field | Type | Meaning |
|---|---|---|
| `statute` | text | title of the regulations |
| `version` | text | name of the new version |

### MinutesAssemblyOut

Periods, day of the invitation and head counts of a general meeting in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `extraordinary` | bool | extraordinary |
| `notice_days` | number? | days before the meeting for the invitation |
| `notice_form` | text? | form of publication |
| `motion_days` | number? | days before the meeting for motions |
| `published_on` | date? | day the invitation was published |
| `voters_present` | number? | people entitled to vote present |
| `guests` | number? | guests |

### MinutesCandidateOut

A candidate of an election in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | display name |
| `votes` | number? | votes |
| `elected` | bool | elected |

### MinutesElectionOut

An election result in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `office` | text | name of the office as the minutes show it |
| `by_election` | bool | by-election |
| `term_starts_on` | date? | first day of the term |
| `accepted` | bool? | whether the elected person accepted |
| `adopted` | bool | whether the result was taken over into the line-up |
| `candidates` | list of [MinutesCandidateOut](#minutescandidateout) | candidates |

### ElectionsDueOut

Response of `GET …/committee/elections-due`.

| Field | Type | Meaning |
|---|---|---|
| `cutoff` | date | the cut-off day applied |
| `source` | text | where it comes from: `given` (parameter `cutoff`), `setting` (setting `next_assembly_on`) or `default` (today plus one year) |
| `seats` | list of [DueSeatOut](#dueseatout) | seats that are due |
| `vacancies` | list of [VacancyOut](#vacancyout) | offices below their minimum |

### DueSeatOut

A seat that is up for election.

| Field | Type | Meaning |
|---|---|---|
| `seat_id` | UUID | Id of the seat |
| `office_id` | UUID? | Office, `null` without one |
| `office_name` | text? | Name of the office, else the function of the seat |
| `membership_id` | UUID? | Member, `null` for a free-text name |
| `person` | text? | Name of the person |
| `kind` | [SeatKind](#seatkind) | Kind of seat |
| `elected_on` | date? | Day of the election |
| `elected_until` | date? | End of the term |
| `reason` | text | `term_ends` (term ends by the cut-off), `by_election` or `acting` (always due) |
| `overdue` | bool | the term has ended and the person still holds the seat |
| `appointed` | bool | `true`: the committee appoints the office itself, `false`: the general meeting elects (also without an office) |

### VacancyOut

An office below its minimum.

| Field | Type | Meaning |
|---|---|---|
| `office_id` | UUID | Id of the office |
| `office_name` | text | Name |
| `held` | number | How many hold it now |
| `missing` | number | How many are missing up to `seats_min` |
| `appointed` | bool | `true`: the committee appoints the office itself, `false`: the general meeting elects |

### HintOut

A hint on the occupation of the offices; it blocks nothing.

| Field | Type | Meaning |
|---|---|---|
| `code` | text | `many_offices` (people who hold more than two offices), `chair_staffing` (chair offices held by fewer than two people), `auditor_in_committee` (an office outside the committee and one inside it), `no_read` (people on the committee without a role with `ausschuss.lesen`; only for callers with `ausschuss.vorlagen`), `overstaffed` (offices with more current seats than `seats_max`, always active; `people` names the offices) |
| `message` | text | Message in the language of the request |
| `people` | list of text | people concerned |

### ChronicleOut

One person in one office for one period, entry of `GET …/offices/history`.

| Field | Type | Meaning |
|---|---|---|
| `seat_id` | UUID | Id of the seat |
| `office_id` | UUID? | Office, `null` without one or after it was deleted |
| `office_name` | text | Name of the office, else the function |
| `membership_id` | UUID? | Member, `null` for a free-text name |
| `person` | text? | Name of the person |
| `kind` | [SeatKind](#seatkind) | Kind of seat |
| `starts_on` | date? | First day: `active_from` of the seat, else the election day |
| `ends_on` | date? | Last day, empty while the seat is held |
| `elected_on` | date? | Day of the election |
| `elected_until` | date? | End of the term |
| `current` | bool | the seat is still held |

### OfficeSettingsBody

Settings of the offices of a group, response and body of `…/office-settings`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `next_assembly_on` | date? | no | Day of the next general meeting, by hand; empty means a year from today |
| `hint_many_offices` | bool | no | Show the hint `many_offices`, default `true` |
| `hint_chair_staffing` | bool | no | Show the hint `chair_staffing`, default `true` |
| `hint_auditor_in_committee` | bool | no | Show the hint `auditor_in_committee`, default `true` |

### OfficeAppointment

How an office is filled, `appointment` in `OfficeOut`.

| Value | Meaning |
|---|---|
| `elected` | elected by the general meeting |
| `appointed` | appointed by the committee |

### SeatKind

Kind of seat, `kind` in `SeatOut`, `DueSeatOut` and `ChronicleOut`.

| Value | Meaning |
|---|---|
| `elected` | elected |
| `appointed` | appointed |
| `by_election` | By-election; holds until the next ordinary general meeting and is due at every one |
| `acting` | Acting; holds until the next ordinary general meeting and is due at every one |

### MeetingStatus

State of a meeting (#594), value of `status` in `CommitteeMeetingSummaryOut`.

| Value | Meaning |
|---|---|
| `planned` | planned |
| `running` | running |
| `review` | minutes under review |
| `signing` | minutes closed, waiting for the signatures (#756); after the last one they become `final` |
| `final` | final; closed |
| `cancelled` | cancelled |

In `signing` and `final` the minutes are closed: changes answer `409`. From `signing` the minutes become `final` after the last signature; reopening from either leads to `review` and revokes the signatures. The header of an earlier version (`GET …/versions/{version_id}/minutes`) additionally says `status: superseded`.

### AttendanceStatus

How a person took part in a meeting, `status` in `CommitteeAttendanceOut`.

| Value | Meaning |
|---|---|
| `expected` | expected (initial value from the line-up) |
| `present` | present |
| `online` | online |
| `excused` | excused |
| `absent` | absent |
| `guest` | guest |

`PUT …/attendance/me` accepts only `present`, `online` and `excused`.

### CommitteePersonOut

A person of the minutes: a member of the group or a free-text name.

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID? | member of the group, `null` for a name |
| `name` | text? | free-text name, `null` for a member |
| `display_name` | text? | name of the member or the free text |

### CommitteeItemOut

An agenda item (#594).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `section_id` | UUID | section of the meeting |
| `topic_id` | UUID? | topic of the topic store it deals with |
| `number` | number | number among the items the caller sees, from 1 (confidential items without `ausschuss.vertraulich` do not count); it orders the items across the whole agenda, without gaps. There is no raw position, it would reveal confidential items as gaps |
| `title` | text | title |
| `preparation` | text? | Markdown written before the meeting |
| `result` | text? | Markdown added in the meeting |
| `confidential` | bool | confidential; visible only with `ausschuss.vertraulich` |
| `outcome` | text | outcome: `open`, `done` or `deferred` |
| `version` | number | counts every change; send it back with a change |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |
| `links` | list of [CommitteeProjectLinkOut](#committeeprojectlinkout) | linked projects of the organization (#772), in the order they were made |

### CommitteeSectionOut

A rubric inside a meeting with its items.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the section |
| `rubric_id` | UUID? | rubric it came from |
| `name` | text | name, copied from the rubric on creation |
| `position` | number | place in the order, from 0 |
| `blocks` | list of text | building blocks: `appointments`, `birthdays` |
| `appointments` | list of [BlockAppointmentOut](#blockappointmentout) | content of the block `appointments`: the accepted appointments ahead from the day of the meeting and every invitation without a decision; empty without the block. A closed meeting shows the state when it was closed |
| `birthdays` | list of [BlockBirthdayOut](#blockbirthdayout) | content of the block `birthdays`: from the day of the meeting until the next meeting (six weeks without one); empty without the block |
| `items` | list of [CommitteeItemOut](#committeeitemout) | the items the caller sees, in order |

### AppointmentOrigin

Origin of an appointment (#596), `origin` in the appointment models.

| Value | Meaning |
|---|---|
| `own` | the committee's own appointment; status only `accepted` or `cancelled` |
| `invitation` | invitation from outside; goes through `open`, `polling`, `accepted`, `declined`, `cancelled` |

### AppointmentStatus

State of an appointment, `status` in the appointment models and filter of `GET …/committee/appointments`.

| Value | Meaning |
|---|---|
| `open` | invitation without a decision |
| `polling` | the committee is still finding out who can come |
| `accepted` | accepted (own appointment: takes place) |
| `declined` | declined (invitation only) |
| `cancelled` | does not take place |

### Serenade

Serenade at a birthday, `serenade` in the birthday models.

| Value | Meaning |
|---|---|
| `wanted` | wanted |
| `unwanted` | not wanted |
| `unknown` | unknown (default) |

### BlockAppointmentOut

An appointment or invitation in the block `appointments` of a meeting (`CommitteeSectionOut.appointments`). A closed meeting shows the state when it was closed. Times of day as `HH:MM`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | title |
| `host` | text? | host |
| `location` | text? | place |
| `starts_on` | date | first day |
| `ends_on` | date? | last day |
| `starts_at` | text? | start `HH:MM` |
| `ends_at` | text? | end `HH:MM` |
| `meeting_point` | text? | meeting point |
| `meeting_at` | text? | time of the meeting `HH:MM` |
| `origin` | text | [`AppointmentOrigin`](#appointmentorigin) |
| `status` | text | [`AppointmentStatus`](#appointmentstatus) |
| `reply_sent` | bool? | reply sent |
| `terms` | text? | conditions |

### BlockBirthdayOut

A birthday in the block `birthdays` of a meeting (`CommitteeSectionOut.birthdays`).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | name |
| `day` | date | day |
| `age` | number? | age that is turned |
| `member_kind` | text? | `active`, `supporting` or `honorary` (honorary member) |
| `gift_amount` | text? | amount in euros, e.g. `30.00` |
| `serenade` | text? | [`Serenade`](#serenade) |
| `visitors` | text? | who goes there |
| `done` | bool? | done |

### CommitteeProjectOut

The project of the organisation an appointment belongs to.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the project |
| `name` | text | name |

### CommitteeAppointmentHintOut

A note that an appointment collides with or lies close to another one.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `overlap` (same day, times cross or are unknown) or `same_weekend` |
| `appointment_id` | UUID | the other appointment |
| `title` | text | title of the other appointment |

### CommitteeAppointmentOut

An appointment or invitation (#596). No `version`: the last change wins.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | title |
| `host` | text? | host |
| `location` | text? | place |
| `starts_on` | date | first day |
| `ends_on` | date? | last day of an appointment over several days |
| `starts_at` | text? | start `HH:MM` |
| `ends_at` | text? | end `HH:MM` |
| `meeting_point` | text? | where the group meets before leaving |
| `meeting_at` | text? | when the group meets or leaves, `HH:MM` |
| `origin` | text | [`AppointmentOrigin`](#appointmentorigin) |
| `status` | text | [`AppointmentStatus`](#appointmentstatus) |
| `reply_sent` | bool | whether the reply to the invitation was sent; only possible for an accepted or declined invitation, a change of status resets it |
| `terms` | text? | conditions: fee, discount, return visit (Markdown) |
| `note` | text? | Markdown |
| `project` | [CommitteeProjectOut](#committeeprojectout)? | project of the organisation; `null` without one and for callers without `organisation.lesen` |
| `hints` | list of [CommitteeAppointmentHintOut](#committeeappointmenthintout) | collisions with the other appointments of the same response |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeAppointmentInput

Body of `POST /g/{slug}/committee/appointments`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `starts_on` | date | yes | first day |
| `ends_on` | date? | no | last day, not before `starts_on` |
| `starts_at` | time? | no | `HH:MM`, on a quarter of an hour |
| `ends_at` | time? | no | `HH:MM`, on a quarter of an hour |
| `host` | text? | no | at most 200 characters |
| `location` | text? | no | at most 200 characters |
| `meeting_point` | text? | no | at most 200 characters |
| `meeting_at` | time? | no | `HH:MM`, on a quarter of an hour |
| `origin` | text | no | `own` (default) or `invitation`; cannot change later |
| `status` | text? | no | default: `accepted` for an own appointment, `open` for an invitation; an own appointment is only `accepted` or `cancelled` |
| `reply_sent` | bool | no | default `false`; only for an accepted or declined invitation |
| `terms` | text? | no | Markdown, at most 50000 characters |
| `note` | text? | no | Markdown, at most 50000 characters |
| `project_id` | UUID? | no | project of the organisation; needs `organisation.lesen`, otherwise `422` |

### CommitteeAppointmentPatch

Body of `PATCH /g/{slug}/committee/appointments/{appointment_id}`. All fields optional, only the fields sent change; `null` empties the optional fields, `title`, `starts_on` and `reply_sent` do not take it.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | 1 to 200 characters |
| `starts_on` | date | first day |
| `ends_on` | date? | last day |
| `starts_at` | time? | `HH:MM`, on a quarter of an hour |
| `ends_at` | time? | `HH:MM`, on a quarter of an hour |
| `host` | text? | at most 200 characters |
| `location` | text? | at most 200 characters |
| `meeting_point` | text? | at most 200 characters |
| `meeting_at` | time? | `HH:MM`, on a quarter of an hour |
| `status` | text | [`AppointmentStatus`](#appointmentstatus); a change resets `reply_sent` unless it is sent too |
| `reply_sent` | bool | only for an accepted or declined invitation |
| `terms` | text? | Markdown, at most 50000 characters |
| `note` | text? | Markdown, at most 50000 characters |
| `project_id` | UUID? | `null` removes the project; setting one needs `organisation.lesen` |

### CommitteeBirthdayOut

A birthday (#596). No `version`, no history. It is deleted one year after its day.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `name` | text | name |
| `day` | date | day of the birthday |
| `age` | number? | age that is turned |
| `member_kind` | text? | `active`, `supporting` or `honorary` (honorary member) |
| `gift_amount` | text? | amount for the gift in euros as text with two decimals, e.g. `30.00` |
| `serenade` | text | [`Serenade`](#serenade) |
| `visitors` | text? | who goes there |
| `done` | bool | done |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### RegisterBirthdayOut

A round birthday from the member records (#721, #960), response of `GET …/committee/birthdays/register`. Without the year of birth.

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | id of the person in the records |
| `name` | text | first and last name |
| `day` | date | the birthday in the year it falls on |
| `age` | number | age that is turned |
| `member_kind` | text | `active`, `supporting` or `honorary` |
| `taken` | bool | the committee has a birthday with this name and day already |

### RegisterBirthdayTake

Body of `POST …/committee/birthdays/from-register` (#960).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | id of the person, from `GET …/committee/birthdays/register` |
| `day` | date | day of the birthday as the list shows it |

### CommitteeBirthdayInput

Body of `POST /g/{slug}/committee/birthdays`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | 1 to 200 characters |
| `day` | date | yes | day |
| `age` | number? | no | 0 to 150 |
| `member_kind` | text? | no | `active`, `supporting` or `honorary`, otherwise `422` |
| `gift_amount` | decimal? | no | euros, not negative |
| `serenade` | text | no | `wanted`, `unwanted` or `unknown` (default) |
| `visitors` | text? | no | at most 50000 characters |
| `done` | bool | no | default `false` |

### CommitteeBirthdayPatch

Body of `PATCH /g/{slug}/committee/birthdays/{birthday_id}`. All fields optional, only the fields sent change; `null` empties `age`, `member_kind`, `gift_amount` and `visitors`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | 1 to 200 characters |
| `day` | date | day |
| `age` | number? | 0 to 150 |
| `member_kind` | text? | `active`, `supporting` or `honorary` |
| `gift_amount` | decimal? | euros, not negative |
| `serenade` | text | `wanted`, `unwanted` or `unknown` |
| `visitors` | text? | at most 50000 characters |
| `done` | bool | done |

### CommitteeAttendanceOut

How a person is expected at or took part in a meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `membership_id` | UUID? | member, `null` for a name |
| `name` | text? | free-text name |
| `display_name` | text? | display name |
| `status` | [AttendanceStatus](#attendancestatus) | attendance |

### CommitteeMeetingSummaryOut

A meeting in the list (#594).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | title |
| `day` | date | day |
| `starts_at` | text? | start `HH:MM` |
| `ends_at` | text? | end `HH:MM` |
| `location` | text? | place |
| `online_url` | text? | link for online attendance |
| `status` | [MeetingStatus](#meetingstatus) | state |
| `items` | number | items the caller sees |
| `imported` | bool | taken-over meeting (old minutes, #603): no line-up, the original as a document; while open it has the status `review`, it is closed with `import-close` |
| `kind` | [MeetingKind](#meetingkind) | Kind of meeting (#755) |
| `published_on` | date? | Day the invitation to the general meeting was published (#755) |
| `voters_present` | number? | People entitled to vote who were at the general meeting (#755) |
| `guests` | number? | Guests of the general meeting, optional (#755) |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeMeetingOut

A meeting with sections, items and attendance. Plus all fields of [CommitteeMeetingSummaryOut](#committeemeetingsummaryout).

| Field | Type | Meaning |
|---|---|---|
| `template_id` | UUID? | template it came from |
| `previous_meeting_id` | UUID? | meeting before |
| `chair` | [CommitteePersonOut](#committeepersonout)? | chair |
| `minutes_by` | [CommitteePersonOut](#committeepersonout)? | minute-taker |
| `sections` | list of [CommitteeSectionOut](#committeesectionout) | sections in order |
| `attendance` | list of [CommitteeAttendanceOut](#committeeattendanceout) | attendance, oldest first |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Rules of procedure, copied from the template when the meeting was made (#754) |
| `quorum` | [CommitteeQuorumOut](#committeequorumout)? | Quorum, live from the line-up and the attendance; closed minutes show the state when they were closed. `null` for taken-over minutes and minutes closed before #754 |
| `assembly` | [MeetingAssemblyOut](#meetingassemblyout)? | Kind and rules of a general meeting with the periods (latest day to publish the invitation, end of the period for motions) and warnings (#755); `null` for a committee sitting |

### CommitteeMeetingInput

Body of `POST /g/{slug}/committee/meetings`. What is left out comes from the template.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day` | date | yes | day |
| `title` | text? | no | at most 200 characters; default the title of the template, `422` without either |
| `template_id` | UUID? | no | template of the group; left out, the default template (if any) |
| `starts_at` | time? | no | `HH:MM`, on a quarter of an hour |
| `ends_at` | time? | no | `HH:MM`, on a quarter of an hour, not before `starts_at` |
| `location` | text? | no | at most 200 characters |
| `online_url` | text? | no | at most 500 characters, only `http://` or `https://` (else `422`) |
| `chair_membership_id` | UUID? | no | chair, member of the group |
| `chair_name` | text? | no | chair as free-text name, at most 200 characters |
| `minutes_by_membership_id` | UUID? | no | minute-taker, member of the group |
| `minutes_by_name` | text? | no | minute-taker as free-text name, at most 200 characters |
| `imported` | bool | no | default `false`; `true` creates a taken-over meeting (#603): status `review`, day not in the future (else `422`), no line-up entered as expected, default template not applied |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput)? | no | Kind and rules of a general meeting on top of those of the template; what is left out stays as the template has it (#755) |
| `published_on` | date? | no | Day the invitation was published |
| `voters_present` | number? | no | People entitled to vote who were present, from 0 |
| `guests` | number? | no | Guests, from 0 |

### CommitteeMeetingPatch

Body of `PATCH /g/{slug}/committee/meetings/{meeting_id}`. All fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `day` | date | moves the meeting, no `null`; only in status `planned` (else `422`) |
| `title` | text | 1 to 200 characters, no `null` |
| `starts_at` | time? | start, `null` removes it |
| `ends_at` | time? | end, `null` removes it |
| `location` | text? | place, `null` removes it |
| `online_url` | text? | link (`http://` or `https://`), `null` removes it |
| `chair_membership_id`, `chair_name` | UUID?, text? | replace the chair; the field not sent is emptied |
| `minutes_by_membership_id`, `minutes_by_name` | UUID?, text? | replace the minute-taker like the chair |
| `assembly` | [AssemblyRulesInput](#assemblyrulesinput) | only the fields sent change; periods and form can be emptied with `null` (#755) |
| `published_on` | date? | day of the invitation, `null` removes it |
| `voters_present` | number? | people entitled to vote present, `null` removes it |
| `guests` | number? | guests, `null` removes it |

### CommitteeSectionInput

Body of `POST …/committee/meetings/{meeting_id}/sections`. At least one of the two fields is needed (otherwise `422`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `rubric_id` | UUID? | no | rubric of the group whose name is copied; wins over `name`; a rubric of another group is `404` |
| `name` | text? | no | name of a rubric of its own, 1 to 200 characters; only used without `rubric_id` |

### CommitteeItemInput

Body of `POST …/committee/meetings/{meeting_id}/items`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `section_id` | UUID | yes | section of the meeting, the item goes to the end |
| `title` | text | yes | 1 to 200 characters |
| `preparation` | text? | no | Markdown, at most 50000 characters; left out, the preset of the template |
| `confidential` | bool | no | default `false`; `true` needs `ausschuss.vertraulich` (`403`) |

### CommitteeItemPatch

Body of `PATCH /g/{slug}/committee/items/{committee_item_id}`. Only the fields sent change.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `version` | number | yes | version the caller saw; another one answers `409` |
| `title` | text | no | 1 to 200 characters, no `null` |
| `preparation` | text? | no | Markdown, at most 50000 characters, `null` empties |
| `result` | text? | no | Markdown, at most 50000 characters, `null` empties |
| `outcome` | text? | no | outcome: `open`, `done` or `deferred`; `deferred` puts the item into the topic store. Left out, it stays |
| `confidential` | bool | no | no `null`; `true` needs `ausschuss.vertraulich` (`403`) |

### CommitteeMeetingOrderInput

Body of `POST …/committee/meetings/{meeting_id}/order`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `sections` | list of UUID | no | sections in order, at most 200; those not listed keep their place |
| `items` | object | no | item ids by section id, in order; an item listed under another section moves there, items not listed stay |

### CommitteeCarryOverOut

An open item of the meeting before that can be taken over.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the item of the meeting before |
| `section_id` | UUID | its section there |
| `section_name` | text | name of that section |
| `title` | text | title |
| `preparation` | text? | preparation |
| `confidential` | bool | confidential; such items appear only with `ausschuss.vertraulich` |

### CommitteeCarryOverInput

Body of `POST …/committee/meetings/{meeting_id}/carry-over`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `item_ids` | list of UUID | yes | ids from `GET …/carry-over`, 1 to 200, each once |

### CommitteeOwnAttendanceInput

Body of `PUT …/committee/meetings/{meeting_id}/attendance/me`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `status` | [AttendanceStatus](#attendancestatus) | yes | `present`, `online` or `excused`, otherwise `422` |

### CommitteeSaveAsTemplateInput

Body of `POST …/committee/meetings/{meeting_id}/save-as-template`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | text | yes | name of the template, 1 to 200 characters |

### CommitteeItemConflictOut

Body of the `409` answer of `PATCH /g/{slug}/committee/items/{committee_item_id}` when the item was changed meanwhile (#595).

| Field | Type | Meaning |
|---|---|---|
| `detail` | text | message, German |
| `current` | [CommitteeItemOut](#committeeitemout) | the item as it is on the server now, with its new `version` |
| `submitted` | object | the fields the caller sent (without `version`), so the app can show both states |

### CommitteeAttendanceEntryInput

One person of the attendance list of `PUT …/committee/meetings/{meeting_id}/attendances`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_id` | UUID? | no | member of the group |
| `name` | text? | no | free-text name (guest), at most 200 characters; one of the two is needed |
| `status` | [AttendanceStatus](#attendancestatus) | yes | attendance |

### CommitteeAttendancesInput

Body of `PUT …/committee/meetings/{meeting_id}/attendances`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `entries` | list of [CommitteeAttendanceEntryInput](#committeeattendanceentryinput) | yes | the whole list, at most 200; whoever is missing is removed; no person twice |

### CommitteeNextMeetingInput

The next meeting to plan while closing.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `day` | date | yes | day after the day of this meeting |
| `template_id` | UUID? | no | template of the group; left out, the default template (if any) |

### CommitteeStatusInput

Body of `POST …/committee/meetings/{meeting_id}/status`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | yes | wanted status: `planned`, `running`, `review` or `final`; closing (`final`) leads to `signing` when a signature is asked |
| `reason` | text? | no | at most 2000 characters; required when reopening (`signing` or `final` to `review`) |
| `next_meeting` | [CommitteeNextMeetingInput](#committeenextmeetinginput)? | no | plan the next meeting; only when closing (`final`) |

### CommitteeCheckOut

A hint before closing; hints never block.

| Field | Type | Meaning |
|---|---|---|
| `code` | text | `items_without_result`, `tasks_without_person` or `no_next_meeting` |
| `message` | text | text of the hint, German |
| `ids` | list of UUID | items or tasks the hint is about; empty for `no_next_meeting` |

### MinutesMeetingOut

Header of the minutes in [CommitteeMinutesOut](#committeeminutesout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the meeting |
| `title` | text | title |
| `day` | date | day |
| `starts_at` | text? | time of day `HH:MM` |
| `ends_at` | text? | time of day `HH:MM` |
| `location` | text? | place |
| `online_url` | text? | online link |
| `chair` | text? | display name of the chair |
| `minutes_by` | text? | display name of the minute taker |
| `status` | text | status of the meeting, see [MeetingStatus](#meetingstatus) |
| `finalised_at` | timestamp? | set once the minutes are closed |
| `snapshot_sha256` | text? | checksum of the closed minutes |
| `imported` | bool | taken-over meeting (#603), the original is attached to the meeting as a document |
| `quorum` | [CommitteeQuorumOut](#committeequorumout)? | Quorum (#754): live while the minutes are open, the state at closing afterwards; `null` for taken-over minutes and minutes closed before #754 |
| `rules` | [CommitteeRulesOut](#committeerulesout)? | Rules of procedure of the meeting; `null` in minutes closed before #754 |
| `kind` | [MeetingKind](#meetingkind)? | kind of meeting (#755); `null` in minutes closed earlier |
| `assembly` | [MinutesAssemblyOut](#minutesassemblyout)? | periods, day of the invitation and head counts of a general meeting; otherwise `null` |

### MinutesAttendanceOut

One person of the attendance list in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | name |
| `membership_id` | UUID? | member, `null` for a guest |
| `status` | text | attendance, see [AttendanceStatus](#attendancestatus) |

### MinutesItemOut

An item in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `number` | number | from 1 over the items the reader sees |
| `title` | text | title |
| `preparation` | text? | Markdown, empty in old closed minutes |
| `result` | text? | Markdown, empty in old closed minutes |
| `outcome` | text | `open`, `done` or `deferred` |
| `confidential` | bool | confidential |

### MinutesSectionOut

A section (rubric) in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the section |
| `name` | text | name |
| `position` | number | place in the order |
| `blocks` | list of text | blocks: `appointments`, `birthdays` |
| `items` | list of [MinutesItemOut](#minutesitemout) | the visible items in order |

### MinutesDecisionOut

A decision of the meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `item_id` | UUID? | the item it belongs to, empty in old closed minutes |
| `item_number` | number? | its number in the minutes |
| `number` | text? | decision number `YYYY-NNN` (e.g. `2026-007`), assigned when the meeting is closed, `null` before |
| `text` | text | text of the decision |
| `result` | text | result |
| `votes_yes` | number? | votes in favour |
| `votes_no` | number? | votes against |
| `votes_abstain` | number? | abstentions |
| `amount` | text? | amount |
| `condition` | text? | condition |
| `majority` | text? | `simple`, `two_thirds` or `three_quarters` ([Majority](#majority)); `null` in minutes closed before #754 |
| `casting_vote` | [MinutesCastingVoteOut](#minutescastingvoteout)? | Deciding vote of the chair; `null` in minutes closed before #754 |
| `quorate` | bool? | whether the committee was quorate when the decision was noted; `null` when unknown |
| `kind` | [DecisionKind](#decisionkind)? | kind of the decision (#755); `null` in minutes closed earlier |
| `discharge_body` | text? | body that is discharged |
| `announced` | bool? | whether the invitation named the change of the statute |
| `confidential` | bool | confidential |

### MinutesAssigneeOut

A person responsible for a task in the minutes.

| Field | Type | Meaning |
|---|---|---|
| `name` | text? | name |
| `tentative` | bool | assigned only tentatively |

### MinutesTaskOut

A task of the meeting or one still open from an earlier meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `meeting_id` | UUID | meeting it arose in |
| `item_id` | UUID? | the item it belongs to, empty in old closed minutes |
| `item_number` | number? | its number in the minutes |
| `title` | text | title |
| `note` | text? | note, empty in old closed minutes |
| `due_on` | date? | due on |
| `status` | text | status of the task |
| `completed_at` | timestamp? | completed at |
| `assignees` | list of [MinutesAssigneeOut](#minutesassigneeout) | people responsible |
| `confidential` | bool | confidential |

### MinutesAppointmentOut

An appointment ahead of the day of the meeting, as it was when the minutes were made.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `host` | text? | host |
| `location` | text? | place |
| `starts_on` | date | start |
| `ends_on` | date? | end |
| `starts_at` | text? | time of start |
| `ends_at` | text? | time of end |
| `meeting_point` | text? | meeting point |
| `meeting_at` | text? | time at the meeting point |
| `origin` | text | origin of the appointment |
| `status` | text | status of the appointment |
| `reply_sent` | bool? | reply sent |
| `terms` | text? | terms |

### MinutesBirthdayOut

A birthday after the day of the meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `name` | text | name |
| `day` | date | day |
| `age` | number? | age |
| `member_kind` | text? | kind of membership |
| `gift_amount` | text? | amount for the gift |
| `serenade` | text? | serenade |
| `visitors` | text? | visitors |
| `done` | bool? | done |

### MinutesLinkOut

An object of another module an item links to.

| Field | Type | Meaning |
|---|---|---|
| `item_id` | UUID | item |
| `kind` | text | kind of the object |
| `ref_id` | text? | id of the object; `null` without `organisation.lesen` (#772) |
| `label` | text | label |
| `taken_at` | timestamp? | when the state was taken |
| `status_snapshot` | object? | state of the object back then |
| `confidential` | bool | confidential |

### MinutesDecisionLinkOut

A project of the organization a decision is linked to (#772).

| Field | Type | Meaning |
|---|---|---|
| `decision_id` | UUID | decision |
| `kind` | text | kind of the object, `organisation.project` |
| `ref_id` | text? | id of the project; `null` without `organisation.lesen` |
| `label` | text | name when linked, `Verknüpftes Projekt` without `organisation.lesen` |
| `confidential` | bool | confidential |

### LinkableProjectOut

A project of the organization that can be linked (#772).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `name` | text | name |
| `status` | text | `draft`, `planning`, `running`, `done` or `cancelled` |
| `status_label` | text | translated name of the status |
| `detail` | text | kind and day of the event, e.g. `Veranstaltung · 12.06.2027` |
| `path` | text | page of the project below `/g/{slug}` of the web app |

### CommitteeProjectLinkInput

The project to link (#772).

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | project of the organization in the group |

### CommitteeProjectLinkOut

A project an item or decision is linked to (#772).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the link (for `…/links/{id}`) |
| `kind` | text | `organisation.project` |
| `project_id` | UUID? | id of the project; `null` without `organisation.lesen` |
| `label` | text | name of the project now, the name kept when linked for a deleted project, `Verknüpftes Projekt` without `organisation.lesen` |
| `visible` | bool | `false` when the caller may not see into the organization |
| `gone` | bool | the project was deleted, the link stays |
| `status` | text? | status of the project; `null` when not `visible` or `gone` |
| `status_label` | text? | translated status |
| `detail` | text? | kind and day of the event |
| `path` | text? | page of the project below `/g/{slug}`, otherwise `null` |
| `taken_at` | timestamp? | when the state was taken over, `null` if never |
| `adopted` | [ProjectStandOut](#projectstandout)? | the state taken over (the parts chosen), kept with the minutes; `null` if never or without `organisation.lesen` |
| `created_at` | timestamp | created |

### ProjectStandOut

The state of a project as the minutes take it over; never helpers, shifts or contacts.

| Field | Type | Meaning |
|---|---|---|
| `project_id` | UUID | project |
| `name` | text | name |
| `status` | text | status of the project |
| `status_label` | text | translated status |
| `since` | timestamp? | moment of the previous meeting that linked the project; `null` without one, then the "since" parts are empty |
| `checklists` | list of [ChecklistStandOut](#checkliststandout) | checklists with progress |
| `tasks_done` | number | tasks done; dropped tasks do not count |
| `tasks_total` | number | tasks that count |
| `done_tasks` | list of [TaskEntryOut](#taskentryout) | tasks done since `since` |
| `open_tasks` | list of [TaskEntryOut](#taskentryout) | open tasks, the next due first, at most 15 |
| `open_tasks_total` | number | all open tasks, also those not listed |
| `reached_milestones` | list of [MilestoneEntryOut](#milestoneentryout) | milestones reached on or after the day of `since` |
| `next_milestones` | list of [MilestoneEntryOut](#milestoneentryout) | the next three open milestones |
| `notes` | list of [NoteEntryOut](#noteentryout) | the newest three notes |

### ChecklistStandOut

How far a checklist of the project is.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | name of the checklist |
| `checked` | number | items ticked off |
| `total` | number | all items |
| `newly_checked` | list of text | titles of the items ticked off since the previous meeting |

### TaskEntryOut

A task of the project, without the person in charge.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | title |
| `due_on` | date? | due on |
| `done_on` | date? | local day it was done, `null` for an open task |

### MilestoneEntryOut

A milestone of the project.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | name |
| `due_on` | date | due on |
| `reached_on` | date? | reached on |

### NoteEntryOut

A note of the project, cut short.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | title |
| `noted_on` | date | day of the note |
| `excerpt` | text | the first characters of the text without Markdown signs, `""` without text |

### CommitteeProjectStatusOut

The state of a linked project now, to look at before taking it over.

| Field | Type | Meaning |
|---|---|---|
| `link_id` | UUID | link |
| `gone` | bool | the project was deleted, `stand` is `null` |
| `since` | timestamp? | moment of the previous meeting of the group that linked the project |
| `stand` | [ProjectStandOut](#projectstandout)? | the state |

### CommitteeProjectAdoptInput

What to take over from the state of a project.

| Field | Type | Meaning |
|---|---|---|
| `parts` | list of text? | parts to write down: `checklists`, `tasks`, `milestones`, `notes`; left out, all of them |
| `version` | number? | version of the item the caller saw; another one answers `409` |

### CommitteeProjectAdoptOut

The item with the text taken over and the link with the kept state.

| Field | Type | Meaning |
|---|---|---|
| `item` | [CommitteeItemOut](#committeeitemout) | the item with its new result and new `version` |
| `link` | [CommitteeProjectLinkOut](#committeeprojectlinkout) | the link |

### ProjectDecisionOut

A decision of the committee linked to the project.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `number` | text? | e.g. `2026-007`, `null` while its minutes are open |
| `text` | text | the beginning of the decision |
| `result` | text | `accepted` or `rejected` |

### ProjectDiscussionOut

One place in the minutes where the project was dealt with ("Discussed in the committee").

| Field | Type | Meaning |
|---|---|---|
| `meeting_id` | UUID | meeting |
| `day` | date | day of the meeting |
| `meeting_title` | text | title of the meeting |
| `item_id` | UUID? | item linked to the project, `null` when only a decision is |
| `item_title` | text? | title of the item |
| `path` | text | page of the item below `/g/{slug}` of the web app |
| `decisions` | list of [ProjectDecisionOut](#projectdecisionout) | linked decisions |

### CommitteeMinutesOut

The minutes in one piece. A closed meeting reads from its snapshot and never changes.

| Field | Type | Meaning |
|---|---|---|
| `meeting` | [MinutesMeetingOut](#minutesmeetingout) | header |
| `attendance` | list of [MinutesAttendanceOut](#minutesattendanceout) | attendance |
| `sections` | list of [MinutesSectionOut](#minutessectionout) | sections with their items |
| `decisions` | list of [MinutesDecisionOut](#minutesdecisionout) | decisions |
| `tasks` | list of [MinutesTaskOut](#minutestaskout) | tasks |
| `appointments` | list of [MinutesAppointmentOut](#minutesappointmentout) | appointments |
| `birthdays` | list of [MinutesBirthdayOut](#minutesbirthdayout) | birthdays |
| `links` | list of [MinutesLinkOut](#minuteslinkout) | links of the items |
| `decision_links` | list of [MinutesDecisionLinkOut](#minutesdecisionlinkout) | projects the decisions are linked to (#772); empty in minutes closed earlier and in the sync |
| `deferred_topics` | list of [MinutesTopicOut](#minutestopicout) | section "Deferred": the topics `deferred` when the minutes were closed (live while open); a topic deleted since is missing, one flagged confidential since is missing without `ausschuss.vertraulich` (#795); empty in minutes closed before #598 |
| `wanted_topics` | list of [MinutesTopicOut](#minutestopicout) | section "Wanted topics": the topics `requested`, like `deferred_topics` |
| `elections` | list of [MinutesElectionOut](#minuteselectionout) | election results of a general meeting (#755); otherwise and in minutes closed earlier empty |

### ItemOutcome

Outcome of an item (#595), `outcome` in `CommitteeItemOut`, `CommitteeItemPatch` and `MinutesItemOut`.

| Value | Meaning |
|---|---|
| `open` | open |
| `done` | done |
| `deferred` | postponed; the item lies in the topic store |

### CommitteeTaskStatus

State of a committee task (#597), `status` in `CommitteeTaskOut` and `CommitteeTaskPatch` and filter of `GET …/committee/tasks`.

| Value | Meaning |
|---|---|
| `open` | open (default on creation) |
| `in_progress` | in progress |
| `done` | done; `completed_at` is set |
| `dropped` | dropped; does not count as overdue |

### DecisionResult

Result of a decision (#597), `result` in the decision models.

| Value | Meaning |
|---|---|
| `accepted` | accepted (default on creation) |
| `rejected` | rejected |

### QuorumMode

Mode of the quorum (#754), `quorum_mode` and `mode`.

| Value | Meaning |
|---|---|
| `share` | a share of the members (`quorum_numerator` over `quorum_denominator`) has to be present |
| `any` | any number is enough, `required` is 0 |

### Majority

Majority of a decision (#754), `majority` and `default_majority`; the valid votes count, abstentions do not.

| Value | Meaning |
|---|---|
| `simple` | simple majority |
| `two_thirds` | two-thirds majority |
| `three_quarters` | three-quarters majority |

### SignatureRole

Role of a line to sign (#754), `signature_lines`.

| Value | Meaning |
|---|---|
| `chair` | chair |
| `minutes` | minute-taker |
| `other` | another person |


### CommitteeTaskAssigneeOut

A person responsible for a task (`assignees` in `CommitteeTaskOut`).

| Field | Type | Meaning |
|---|---|---|
| `label` | text? | name of the member, the free text or the seat (`Kassier (Anna Beispiel)`); `null` when the member left or the seat was deleted |
| `tentative` | bool | not settled yet, the minutes write `Max?` |
| `membership_id` | UUID? | set when the person is a member |
| `seat_id` | UUID? | set when the person is a seat of the line-up; the task then belongs to whoever holds the seat |
| `name` | text? | set when the person is a free-text name |

### CommitteeTaskOut

A task that came out of a meeting (#597).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `meeting_id` | UUID | meeting it came out of |
| `meeting_day` | date | day of that meeting |
| `item_id` | UUID? | agenda item it came out of |
| `title` | text | title |
| `note` | text? | note, Markdown |
| `due_on` | date? | due day |
| `suggested_due` | date? | only for an open task without `due_on`: the day of the next meeting as a suggestion, never stored |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | state |
| `overdue` | bool | not done or dropped and the due day lies before today |
| `completed_at` | timestamp? | done at |
| `assignees` | list of [CommitteeTaskAssigneeOut](#committeetaskassigneeout) | people responsible |
| `handover` | [CommitteeTaskHandoverOut](#committeetaskhandoverout)? | set when the task was handed over to a project (then it is `done`) |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeTaskHandoverOut

Where a task was handed over to (`handover` in `CommitteeTaskOut`, #597).

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | kind of the new task, `organisation.task` |
| `id` | UUID | id of the new task in its module |
| `label` | text? | title and project of the new task; `null` without `organisation.lesen`, while the organisation is off or after the task was deleted there |
| `path` | text? | page of the new task below `/g/{slug}` of the web app, `null` like `label` |

### CommitteeTaskHandoverInput

Body of `POST /g/{slug}/committee/tasks/{committee_task_id}/handover`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `project_id` | UUID | yes | open project of the organisation in the group |

### CommitteeMyTaskOut

An own task from a meeting (#597): nothing of the minutes besides the day of the meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `due_on` | date? | due day |
| `meeting_day` | date | day of the meeting the task came out of |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | state |
| `note` | text? | note, Markdown |
| `overdue` | bool | not done or dropped and the due day lies before today |
| `completed_at` | timestamp? | done at |

### CommitteeMyTasksOut

Response of `GET /g/{slug}/committee/mine/tasks`.

| Field | Type | Meaning |
|---|---|---|
| `open` | list of [CommitteeMyTaskOut](#committeemytaskout) | open and in progress, the next due first |
| `recently_done` | list of [CommitteeMyTaskOut](#committeemytaskout) | done in the last 14 days, the latest first |

### CommitteeOverviewItemOut

An item of the agenda of the next meeting (#600).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the item |
| `number` | number | number among the items the caller sees, from 1 |
| `title` | text | title |
| `confidential` | bool | confidential (visible only with `ausschuss.vertraulich`) |
| `outcome` | text | outcome: `open`, `done` or `deferred` |

### CommitteeOverviewSectionOut

A section (rubric) of the next meeting with the items the caller sees (#600).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the section |
| `rubric_id` | UUID? | rubric, `null` without |
| `name` | text | name |
| `items` | list of [CommitteeOverviewItemOut](#committeeoverviewitemout) | the items of the section |

### CommitteeNextMeetingOut

The next meeting with its agenda (#600).

| Field | Type | Meaning |
|---|---|---|
| `meeting` | [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | the meeting |
| `sections` | list of [CommitteeOverviewSectionOut](#committeeoverviewsectionout) | all sections in order, also those without an item the caller sees |

### CommitteeOverdueTaskOut

A task of the committee past its due day (#600).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `due_on` | date | due day |
| `meeting_id` | UUID | meeting the task came out of |
| `meeting_day` | date | day of that meeting |
| `status` | text | `open` or `in_progress` |
| `assignees` | list of text | names of the people responsible |

### CommitteeClosedMinutesOut

The latest closed minutes (#600).

| Field | Type | Meaning |
|---|---|---|
| `meeting` | [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | the meeting |
| `decisions` | number | decisions the caller sees |
| `tasks` | number | tasks the caller sees |

### CommitteeOverviewOut

Response of `GET /g/{slug}/committee/overview` (#600). Without `ausschuss.vertraulich` everything confidential is missing, also from the totals.

| Field | Type | Meaning |
|---|---|---|
| `next_meeting` | [CommitteeNextMeetingOut](#committeenextmeetingout)? | the running meeting, else the next planned one; `null` without |
| `own_tasks` | list of [CommitteeMyTaskOut](#committeemytaskout) | the caller's own open tasks, the next due first, at most 10; empty without membership |
| `own_total` | number | number of the caller's own open tasks |
| `overdue_tasks` | list of [CommitteeOverdueTaskOut](#committeeoverduetaskout) | overdue tasks of the committee, the longest overdue first, at most 10 |
| `overdue_total` | number | number of overdue tasks the caller sees |
| `open_total` | number | number of open tasks the caller sees, overdue included |
| `invitations` | list of [BlockAppointmentOut](#blockappointmentout) | invitations without a decision (`open` or `polling`) whose day has not passed |
| `birthdays` | list of [BlockBirthdayOut](#blockbirthdayout) | birthdays from today to the day of the next meeting, included |
| `birthdays_until` | date | last day of that stretch: the day of the next meeting, six weeks from today without one |
| `last_minutes` | [CommitteeClosedMinutesOut](#committeeclosedminutesout)? | the latest meeting with status `final`; `null` before the first |
| `drafts` | list of [CommitteeMeetingSummaryOut](#committeemeetingsummaryout) | other meetings that are `running`, in `review` or `signing`, newest first |
| `topics_requested` | number | topics submitted and not yet on an agenda, as the caller sees them |

### CommitteeExcerptPartOut

A piece of the excerpt of a hit (#600). Never HTML: the client highlights the parts with `marked` itself.

| Field | Type | Meaning |
|---|---|---|
| `text` | text | plain text, no HTML and no Markdown syntax (list, heading and quote signs at the start of a line become a separator ` · `, emphasis signs go, a link keeps its text; other characters stay) |
| `marked` | bool | whether it is a word the search found |

### CommitteeSearchHitOut

A hit of the search (#600).

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `item`, `decision`, `task`, `topic` or `bylaw` (paragraph of a regulation in force) |
| `id` | UUID | id of the item, decision, task, topic or paragraph |
| `title` | text | title; the beginning of the text for a decision |
| `title_parts` | list of [CommitteeExcerptPartOut](#committeeexcerptpartout) | the title in parts, found words with `marked: true`; one part if nothing in the title was found |
| `excerpt` | list of [CommitteeExcerptPartOut](#committeeexcerptpartout) | where the words were found; empty without a text |
| `year` | number | year of the meeting, of the submission for a topic, of coming into force for a regulation |
| `meeting_id` | UUID? | meeting; `null` for a topic |
| `meeting_title` | text? | title of the meeting |
| `meeting_day` | date? | day of the meeting |
| `meeting_status` | [MeetingStatus](#meetingstatus)? | status of the meeting (`planned`, `running`, `review`, `signing` or `final`); `null` for a topic |
| `item_id` | UUID? | the agenda item it is or hangs at |
| `bylaw_id` | UUID? | the regulation of a hit in the text of a regulation in force (`bylaw`), else `null` |
| `bylaw_title` | text? | title of that regulation, e.g. `Satzung`, else `null` |
| `rubric_name` | text? | rubric of the section or of the topic |
| `path` | text | page of the hit below `/g/{slug}` of the web app, with the anchor `#item-<id>` |

### CommitteeSearchOut

Response of `GET /g/{slug}/committee/search`: one page of hits (#600).

| Field | Type | Meaning |
|---|---|---|
| `query` | text | the text searched, blanks collapsed |
| `total` | number | number of hits the caller may see, over all pages |
| `limit` | number | hits per page |
| `offset` | number | hits skipped |
| `hits` | list of [CommitteeSearchHitOut](#committeesearchhitout) | the best hits first |

### CommitteeMyTaskPatch

Body of `PATCH /g/{slug}/committee/mine/tasks/{committee_task_id}`. Both fields optional, only those sent change.

| Field | Type | Meaning |
|---|---|---|
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | only `open`, `in_progress` or `done`; `dropped` and `null` are `422`. A task handed over to a project stays `done` (`422` when reopening) |
| `note` | text? | Markdown, at most 50000 characters, `null` clears it |

### SignatureRole

Line in which somebody signs the minutes (#756).

| Value | Meaning |
|---|---|
| `chair` | chair (for a general assembly "Versammlungsleitung") |
| `minutes` | keeper of the minutes |
| `other` | other role; not asked for, only occurs in existing signatures |

### SignatureKind

How a signature was given (#756).

| Value | Meaning |
|---|---|
| `drawn` | drawn on the screen, stored as an SVG path |
| `confirmed` | confirmation without a drawing; only where the group allows it (`sign_without_drawing`) |

### CommitteeSignInput

Body of `POST …/committee/meetings/{meeting_id}/signatures` (#756).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `role` | [SignatureRole](#signaturerole) | yes | the line: `chair` or `minutes` |
| `kind` | [SignatureKind](#signaturekind) | no | default `drawn` |
| `svg` | text? | for `drawn` | drawing as SVG path data: only the commands `M L C Q Z` with numbers, no markup, at most 40000 characters; not allowed with `confirmed` |
| `snapshot_sha256` | text | yes | checksum (64 lowercase hex characters) of the snapshot the person saw; from the minutes or from `GET …/signatures` |

### CommitteeSignatureOut

A signature under the minutes (#756).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `role` | [SignatureRole](#signaturerole) | line |
| `label` | text | label of the line, e.g. "Versammlungsleitung" |
| `person` | text? | display name of the person who signed |
| `membership_id` | UUID? | member; empty for a free-text name |
| `kind` | [SignatureKind](#signaturekind) | kind |
| `drawing` | text? | SVG path data of a drawn signature, only for the caller's own signature (own account or given on their own device); `null` for a confirmation, for the signature of another person and always `null` for a call through the MCP server |
| `snapshot_sha256` | text | checksum of the snapshot that was signed |
| `signed_at` | timestamp | when it was signed |
| `on_device_name` | text? | set when the person without an account signed on the device of this member (keeper of the minutes) |
| `revoked_at` | timestamp? | set when the minutes were reopened (the signature lapsed) |
| `revoked_reason` | text? | reason for reopening |

### CommitteeRequiredSignatureOut

A line somebody has to sign (#756).

| Field | Type | Meaning |
|---|---|---|
| `role` | [SignatureRole](#signaturerole) | `chair` or `minutes` |
| `label` | text | label of the line |
| `person` | text | display name of the person who has to sign |
| `membership_id` | UUID? | member |
| `name` | text? | free-text name of a person without an account |
| `signed` | boolean | the line is signed |
| `can_sign` | boolean | the caller may sign now: the person themselves, or the keeper of the minutes on the device for a person without an account where the group allows it; always `false` for the MCP server and once signed |
| `on_device` | boolean | the person has no account, the signature is given on a device |

### CommitteeSignaturesOut

State of the signatures of a meeting (#756). Answer of `GET` and `POST …/signatures`.

| Field | Type | Meaning |
|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | state of the meeting |
| `snapshot_sha256` | text? | checksum of the stored snapshot; empty before the minutes are closed |
| `complete` | boolean | every required signature is there |
| `required` | list of [CommitteeRequiredSignatureOut](#committeerequiredsignatureout) | the required lines |
| `signatures` | list of [CommitteeSignatureOut](#committeesignatureout) | valid signatures |
| `revoked` | list of [CommitteeSignatureOut](#committeesignatureout) | revoked signatures of earlier versions, the latest revoked first; empty for a caller without `ausschuss.lesen` |

### CommitteeVerifySignatureOut

The check of one valid signature (#756).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the signature |
| `role` | [SignatureRole](#signaturerole) | line |
| `person` | text? | display name |
| `snapshot_sha256` | text | checksum stored with the signature |
| `matches` | boolean | true only if the checksum is that of the snapshot stored now and the checksum over the signature's own fields (role, person, account, device, kind, drawing, time) still holds |

### CommitteeVerifyOut

Answer of `GET …/meetings/{meeting_id}/verify` (#756).

| Field | Type | Meaning |
|---|---|---|
| `status` | [MeetingStatus](#meetingstatus) | state of the meeting |
| `ok` | boolean | true when the minutes are closed, every valid signature fits (`matches`) and, once `final`, none is missing |
| `snapshot_sha256` | text? | checksum of the snapshot stored now |
| `signatures` | list of [CommitteeVerifySignatureOut](#committeeverifysignatureout) | result per valid signature |
| `missing` | list of [SignatureRole](#signaturerole) | lines still to sign |

### CommitteeMeetingVersionOut

An earlier closed version of reopened minutes (#756).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the version |
| `snapshot_sha256` | text | checksum of the snapshot of the version |
| `finalised_at` | timestamp? | when it was closed |
| `reopened_at` | timestamp | when the minutes were reopened |
| `reopened_reason` | text | reason for reopening |
| `signatures` | list of [CommitteeSignatureOut](#committeesignatureout) | the signatures given for it, revoked (linked to this version); `drawing` only for the caller's own |

### CommitteeSigningSettingsBody

What the group allows when signing (#756). Answer and body of `GET` and `PUT …/committee/signing-settings`.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `sign_without_drawing` | boolean | `false` | a confirmation (`confirmed`) without a drawing is accepted |
| `sign_on_device` | boolean | `true` | the keeper of the minutes collects the signature of a person without an account on their device |

### CommitteeReminderSettingsBody

Settings of the reminder to the people responsible for topics (#842). Answer and body of `GET` and `PUT …/committee/reminder-settings`.

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | boolean | `false` | the reminder is sent by email (needs the mail relay) |
| `days_before` | number | `3` | days before the day of the meeting from which it is due (1 to 14) |
| `hour` | number | `18` | hour (local time of the instance) from which it is due on that day (0 to 23) |

### CommitteeMySignatureOut

A signature asked of the member (#756). Element of the answer of `GET …/committee/mine/signatures`.

| Field | Type | Meaning |
|---|---|---|
| `meeting_id` | UUID | meeting |
| `title` | text | title of the meeting |
| `meeting_day` | date | day of the meeting |
| `role` | [SignatureRole](#signaturerole) | line: `chair` or `minutes` |
| `label` | text | label of the line |
| `person` | text | who signs: the member themselves or the person named |
| `on_device` | boolean | the member holds the device for a person without an account |

### CommitteeTaskAssigneeInput

A person responsible in `CommitteeTaskInput` and `CommitteeTaskPatch`: exactly one of `membership_id`, `seat_id` and `name` (otherwise `422`).

| Field | Type | Required | Meaning |
|---|---|---|---|
| `membership_id` | UUID? | no | member of the group |
| `seat_id` | UUID? | no | seat of the line-up |
| `name` | text? | no | free-text name without an account, at most 200 characters |
| `tentative` | bool | no | default `false`; not settled yet (`Max?`) |

### CommitteeTaskInput

Body of `POST /g/{slug}/committee/tasks`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `item_id` | UUID | yes | agenda item the task comes out of |
| `title` | text | yes | 1 to 200 characters |
| `note` | text? | no | Markdown, at most 50000 characters |
| `due_on` | date? | no | due day; without it the response suggests the next meeting (`suggested_due`) |
| `assignees` | list of [CommitteeTaskAssigneeInput](#committeetaskassigneeinput) | no | may stay empty, the minutes then hint at it |

### CommitteeTaskPatch

Body of `PATCH /g/{slug}/committee/tasks/{committee_task_id}`. All fields optional, only those sent change; `title`, `status` and `assignees` do not take `null`.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | 1 to 200 characters; not after the minutes are closed |
| `note` | text? | Markdown, at most 50000 characters, `null` clears |
| `due_on` | date? | due day, `null` clears |
| `status` | [CommitteeTaskStatus](#committeetaskstatus) | ticking off (`done`) sets `completed_at`, any other status clears it |
| `assignees` | list of [CommitteeTaskAssigneeInput](#committeetaskassigneeinput) | replaces the people |

### CommitteeDecisionRefOut

An earlier or later decision a decision points to.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the decision |
| `number` | text? | `2026-007`, `null` while its minutes are open |

### CommitteeDecisionOut

A decision of a meeting (#597).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `meeting_id` | UUID | meeting |
| `meeting_day` | date | day of the meeting |
| `item_id` | UUID? | agenda item it belongs to |
| `item_title` | text? | its title |
| `rubric_id` | UUID? | rubric of the section of its item |
| `rubric_name` | text? | name of that section as the minutes show it |
| `year` | number | year of the meeting |
| `number` | text? | `YYYY-NNN`, e.g. `2026-007`; assigned when the meeting is closed, `null` before |
| `text` | text | text of the decision |
| `result` | [DecisionResult](#decisionresult) | result |
| `votes_yes` | number? | yes votes |
| `votes_no` | number? | no votes |
| `votes_abstain` | number? | abstentions |
| `amount` | text? | amount in euros with two decimals, e.g. `349.90` |
| `condition` | text? | condition, e.g. "only after a second quote" |
| `majority` | [Majority](#majority) | Majority of the valid votes (abstentions do not count) the decision needed (#754) |
| `casting_vote` | [CommitteeCastingVoteOut](#committeecastingvoteout) | whether the chair broke a tie with the deciding vote, and for which result |
| `quorate` | bool? | whether the committee was quorate when the decision was noted; a mark only, it never blocks. `null` when unknown (taken-over minutes, decisions before #754) |
| `kind` | [DecisionKind](#decisionkind) | Kind: `general`, `discharge` or `bylaw_change` (change of the statute), see [DecisionKind](#decisionkind) (#755) |
| `discharge_body` | text? | body that is discharged, e.g. "Vorstand"; only for `discharge` |
| `bylaw_version_id` | UUID? | draft of the new version of the regulations a `bylaw_change` adopts; `null` without `ausschuss.vorlagen` (drafts are not for everyone) |
| `announced` | bool | whether the invitation to the general meeting named the change of the statute; the day of publication of the meeting sets it |
| `replaced_by` | [CommitteeDecisionRefOut](#committeedecisionrefout)? | the later decision that replaces or revokes this one |
| `replaces` | list of [CommitteeDecisionRefOut](#committeedecisionrefout) | the earlier decisions this one replaces or revokes |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeDecisionInput

Body of `POST /g/{slug}/committee/items/{committee_item_id}/decisions`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `text` | text | yes | 1 to 50000 characters, kept short |
| `result` | [DecisionResult](#decisionresult) | no | default `accepted` |
| `votes_yes` | number? | no | from 0 |
| `votes_no` | number? | no | from 0 |
| `votes_abstain` | number? | no | from 0 |
| `amount` | number? | no | amount in euros, if the decision is about money |
| `condition` | text? | no | condition, at most 50000 characters |
| `majority` | [Majority](#majority)? | no | left out, the `default_majority` of the rules of the meeting |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput)? | no | Deciding vote of the chair; left out, none |
| `replaces` | list of UUID | no | earlier decisions this one replaces or revokes |
| `kind` | [DecisionKind](#decisionkind) | no | default `general`; `bylaw_change` needs `bylaw_version_id` and `ausschuss.vorlagen` (#755) |
| `discharge_body` | text? | no | body that is discharged, up to 200 characters; only for `discharge` |
| `bylaw_version_id` | UUID? | no | draft of the new version; only for `bylaw_change` |
| `announced` | bool | no | named in the invitation, default `false` |

### CommitteeDecisionPatch

Body of `PATCH /g/{slug}/committee/decisions/{decision_id}`. All fields optional, only those sent change; `text`, `result` and `replaces` do not take `null`, the others clear with `null`.

| Field | Type | Meaning |
|---|---|---|
| `text` | text | 1 to 50000 characters |
| `result` | [DecisionResult](#decisionresult) | result |
| `votes_yes` | number? | yes votes, from 0 |
| `votes_no` | number? | no votes, from 0 |
| `votes_abstain` | number? | abstentions, from 0 |
| `amount` | number? | amount in euros |
| `condition` | text? | condition, at most 50000 characters |
| `majority` | [Majority](#majority) | Majority, no `null` |
| `casting_vote` | [CommitteeCastingVoteInput](#committeecastingvoteinput) | Deciding vote, no `null`; `used: false` clears the result |
| `replaces` | list of UUID | replaces the list of earlier decisions; sent alone it also works after the meeting is closed |
| `kind` | [DecisionKind](#decisionkind) | kind, as when creating |
| `discharge_body` | text? | body that is discharged |
| `bylaw_version_id` | UUID? | draft of the version; without `ausschuss.vorlagen` only unchanged or with the value already set (else `422`) |
| `announced` | bool | named in the invitation |

### TopicStatus

Status of a topic in the topic store (#598), `status` in `CommitteeTopicOut` and `CommitteeTopicPatch` and filter of `GET …/committee/topics`.

| Value | Meaning |
|---|---|
| `requested` | wanted, waits in the topic store |
| `scheduled` | is on the agenda of a meeting |
| `deferred` | deferred from a meeting |
| `done` | done |

### CommitteeResponsibleOut

A member responsible for a rubric or a topic (#842).

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID | member of the group |
| `name` | text | display name of the member |

### CommitteeTopicPersonOut

Who submitted a topic.

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID? | member of the group, `null` for a name |
| `name` | text? | free-text name, `null` for a member |
| `display_name` | text? | name of the member or the free text |

### CommitteeTopicOut

A topic of the topic store (#598).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `description` | text? | Markdown |
| `rubric_id` | UUID? | rubric the topic belongs to |
| `status` | [TopicStatus](#topicstatus) | status |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | submitter; `null` for none (e.g. a topic from a deferred item) |
| `wanted_for` | date? | day of the wanted meeting, or a day of the wanted month (by convention the first); a meeting of that day or month matches |
| `confidential` | boolean | confidential; visible only with `ausschuss.vertraulich` |
| `is_motion` | bool | motion of a member for a general meeting (#755) |
| `motion_by` | text? | who puts the motion, as text |
| `received_on` | date? | day the motion came in; today for a motion without a day |
| `responsible_ids` | list of UUID | members responsible for the topic itself, in addition to those of its rubric (#842) |
| `responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | the same members with their names |
| `effective_responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | everyone responsible: the members of the rubric plus its own, each once, by name |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeTopicDecisionOut

A decision taken while the topic was on the agenda.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the decision |
| `number` | text? | `2026-007`; `null` while the minutes are open |
| `text` | text | text of the decision |
| `result` | text | `accepted` or `rejected` |

### CommitteeTopicTaskOut

A task that came out of a topic's item.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the task |
| `title` | text | title |
| `status` | text | `open`, `in_progress`, `done` or `dropped` |
| `due_on` | date? | due day |

### CommitteeTopicHistoryOut

What happened with a topic in one meeting.

| Field | Type | Meaning |
|---|---|---|
| `meeting_id` | UUID | meeting |
| `meeting_day` | date | day of the meeting |
| `meeting_title` | text? | title of the meeting |
| `section_name` | text | name of the section the item is in |
| `item_id` | UUID | item |
| `item_title` | text | title of the item |
| `outcome` | text | outcome of the item: `open`, `done` or `deferred`, see [ItemOutcome](#itemoutcome) |
| `preparation` | text? | Markdown |
| `result` | text? | Markdown |
| `decisions` | list of [CommitteeTopicDecisionOut](#committeetopicdecisionout) | decisions of the item |
| `tasks` | list of [CommitteeTopicTaskOut](#committeetopictaskout) | tasks of the item |

### CommitteeTopicDetailOut

A topic with its course through the meetings. All fields of [CommitteeTopicOut](#committeetopicout) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `description` | text? | Markdown |
| `rubric_id` | UUID? | rubric the topic belongs to |
| `status` | [TopicStatus](#topicstatus) | status |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | submitter; `null` for none (e.g. a topic from a deferred item) |
| `wanted_for` | date? | day of the wanted meeting, or a day of the wanted month (by convention the first); a meeting of that day or month matches |
| `confidential` | boolean | confidential; visible only with `ausschuss.vertraulich` |
| `is_motion` | bool | motion of a member for a general meeting (#755) |
| `motion_by` | text? | who puts the motion, as text |
| `received_on` | date? | day the motion came in; today for a motion without a day |
| `responsible_ids` | list of UUID | members responsible for the topic itself, in addition to those of its rubric (#842) |
| `responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | the same members with their names |
| `effective_responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | everyone responsible: the members of the rubric plus its own, each once, by name |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |
| `history` | list of [CommitteeTopicHistoryOut](#committeetopichistoryout) | every item that dealt with the topic, newest meeting first, with decisions and tasks; confidential items are missing without `ausschuss.vertraulich` |

### CommitteeTopicSuggestionOut

A topic suggested for a meeting. All fields of [CommitteeTopicOut](#committeetopicout) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `title` | text | title |
| `description` | text? | Markdown |
| `rubric_id` | UUID? | rubric the topic belongs to |
| `status` | [TopicStatus](#topicstatus) | status |
| `requested_by` | [CommitteeTopicPersonOut](#committeetopicpersonout)? | submitter; `null` for none (e.g. a topic from a deferred item) |
| `wanted_for` | date? | day of the wanted meeting, or a day of the wanted month (by convention the first); a meeting of that day or month matches |
| `confidential` | boolean | confidential; visible only with `ausschuss.vertraulich` |
| `is_motion` | bool | motion of a member for a general meeting (#755) |
| `motion_by` | text? | who puts the motion, as text |
| `received_on` | date? | day the motion came in; today for a motion without a day |
| `responsible_ids` | list of UUID | members responsible for the topic itself, in addition to those of its rubric (#842) |
| `responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | the same members with their names |
| `effective_responsibles` | list of [CommitteeResponsibleOut](#committeeresponsibleout) | everyone responsible: the members of the rubric plus its own, each once, by name |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |
| `reason` | text | `wanted` (wanted for the day or month of the meeting), `deferred` or `open` |

### CommitteeTopicInput

Body of `POST /g/{slug}/committee/topics`. The caller is noted as the submitter.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | text | yes | 1 to 200 characters |
| `description` | text? | no | Markdown |
| `rubric_id` | UUID? | no | rubric of the group; the agenda item lands in its section |
| `wanted_for` | date? | no | day of the wanted meeting, or a day (the first) of the wanted month |
| `confidential` | boolean | no | default `false`; `true` needs `ausschuss.vertraulich` |
| `is_motion` | bool | no | motion for a general meeting, default `false` (#755) |
| `motion_by` | text? | no | who puts the motion, up to 200 characters |
| `received_on` | date? | no | day it came in, default today |

### CommitteeTopicPatch

Body of `PATCH /g/{slug}/committee/topics/{topic_id}`. All fields optional, only those sent change; `title`, `confidential` and `status` take no `null`, the others are cleared with `null`.

| Field | Type | Meaning |
|---|---|---|
| `title` | text | 1 to 200 characters |
| `description` | text? | Markdown |
| `rubric_id` | UUID? | rubric of the group |
| `wanted_for` | date? | day or month the topic is wanted for |
| `confidential` | boolean | `true` needs `ausschuss.vertraulich` |
| `is_motion` | bool | motion or not, no `null` |
| `motion_by` | text? | who puts the motion |
| `received_on` | date? | day it came in |
| `responsible_ids` | list of UUID | members of the group responsible for the topic, in addition to those of its rubric (at most 50); replaces the list, `[]` empties it, a member of another group and `null` are `422` |
| `status` | [TopicStatus](#topicstatus) | only `requested` (take a finished topic back) or `done` (settle it); `scheduled` and `deferred` come from the agenda, and a `scheduled` topic cannot be changed by hand (`422`) |

### CommitteeTopicsInput

Body of `POST /g/{slug}/committee/meetings/{meeting_id}/topics`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `topic_ids` | list of UUID | yes | at least one topic, in the order they are put on the agenda |

### MinutesTopicOut

A topic of the topic store at the end of the minutes (`deferred_topics`, `wanted_topics` in [CommitteeMinutesOut](#committeeminutesout)).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the topic |
| `title` | text | title |
| `description` | text? | Markdown |
| `rubric` | text? | name of the rubric |
| `requested_by` | text? | name of the submitter |
| `wanted_for` | text? | day or month the topic is wanted for |
| `confidential` | boolean | confidential |

### CommitteeDocumentOut

A document, photo or link of a meeting or one of its items (#599).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `meeting_id` | UUID | meeting |
| `item_id` | UUID? | item of the meeting, `null` for the meeting itself |
| `confidential` | bool | only for a document of the meeting itself (#603, the original of a takeover): confidential. Without `ausschuss.vertraulich` it is missing from lists, the download answers `404`, and it never appears in the offline sync |
| `kind` | [AttachmentKind](#attachmentkind) | `photo` or `document`; a link is a `document` |
| `title` | text? | title, `null` without |
| `filename` | text | name on download; the title or address of a link |
| `url` | text? | address of a link, `null` for a file |
| `content_type` | text | media type of the stored file, `text/uri-list` for a link |
| `size_bytes` | number | size, `0` for a link |
| `sha256` | text | checksum of the file, hex; empty for a link |
| `file_url` | text? | path of the file (`…/documents/{id}/file`), answers `Range`; `null` for a link |
| `preview_url` | text? | path of the JPEG preview, `null` without one |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeRecipientOut

A person the agenda or minutes can be sent to.

| Field | Type | Meaning |
|---|---|---|
| `membership_id` | UUID | membership, sent in `member_ids` of [CommitteeSendInput](#committeesendinput) |
| `name` | text | name as the line-up shows it |

### CommitteeRecipientsOut

Response of `GET /g/{slug}/committee/meetings/{meeting_id}/recipients`.

| Field | Type | Meaning |
|---|---|---|
| `what` | text | `agenda` before and during the meeting, else `minutes` |
| `recipients` | list of [CommitteeRecipientOut](#committeerecipientout) | people of the current line-up with an email address who may read the minutes |

### CommitteeSendInput

Body of `POST /g/{slug}/committee/meetings/{meeting_id}/send`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `member_ids` | list of UUID | yes | at least one membership from `recipients`, one mail per person |
| `attach_pdf` | boolean | no | default `false`; `true` attaches the PDF without confidential items, otherwise only a link goes |

### CommitteeSendOut

Response of `POST /g/{slug}/committee/meetings/{meeting_id}/send`.

| Field | Type | Meaning |
|---|---|---|
| `what` | text | `agenda` or `minutes` |
| `sent` | list of text | names of the people the mail went to |
| `failed` | list of text | names of the people the mail server did not take it for |
| `attached` | boolean | whether the PDF was attached |

## Committee: statute and regulations

The statute and regulations of the club with their versions (#752). The routes are below `/g/{slug}/committee/bylaws`.

### BylawKind

Kind of a regulation, `kind` in `CommitteeBylawOut`, `CommitteeBylawCreate` and `CommitteeBylawPatch`.

| Value | Meaning |
|---|---|
| `statute` | statute; at most one per group |
| `procedure` | rules of procedure |
| `youth` | youth regulation |
| `fees` | fee regulation |
| `other` | other regulation |

### BylawStatus

State of a version, `status` in `CommitteeBylawVersionOut` and `CommitteeBylawStatusIn`. The path is `draft` → `adopted` → `in_force` → `superseded`.

| Value | Meaning |
|---|---|
| `draft` | draft, can be changed; at most one per regulation |
| `adopted` | adopted, not in force yet |
| `in_force` | applies; at most one per regulation |
| `superseded` | superseded by a newer version in force |

### Change

Kind of change in a comparison, `change` in `CommitteeBylawSectionDiffOut` and `CommitteeBylawParagraphDiffOut`.

| Value | Meaning |
|---|---|
| `added` | new in the later version |
| `changed` | the text differs (for a section: heading or a paragraph) |
| `removed` | gone in the later version |
| `moved` | same content in another place |
| `unchanged` | the same |

### CommitteeBylawOut

A regulation of the club.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `kind` | [BylawKind](#bylawkind) | kind |
| `title` | text | title |
| `sort` | number | place in the list |
| `in_force_version_id` | UUID? | the version with status `in_force`; `null` while there is none |
| `draft_version_id` | UUID? | the draft; only with `ausschuss.vorlagen`, `null` for every other reader |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeBylawVersionOut

A version of a regulation without its text.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id |
| `bylaw_id` | UUID | regulation |
| `status` | [BylawStatus](#bylawstatus) | state |
| `label` | text? | name, e.g. “Version 2027” |
| `adopted_on` | date? | day of the decision; `null` for a draft |
| `adopted_by` | text? | body that decided, e.g. “general assembly” |
| `in_force_from` | date? | first day it applies; set once the version is in force |
| `decision_id` | UUID? | decision of the committee that adopted it; only for readers with `ausschuss.lesen` who may see that decision, else `null` |
| `based_on_id` | UUID? | version it was copied from |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeBylawParagraphOut

A paragraph of a section.

| Field | Type | Meaning |
|---|---|---|
| `number` | text? | “1”, “2a” …; `null` for an unnumbered paragraph |
| `text` | text | restricted Markdown; lists are Markdown lists inside it |

### CommitteeBylawSectionOut

A section (§) of a version.

| Field | Type | Meaning |
|---|---|---|
| `number` | text | number as text: “8”, “8a” |
| `heading` | text? | heading |
| `paragraphs` | list of [CommitteeBylawParagraphOut](#committeebylawparagraphout) | paragraphs in order |

### CommitteeBylawVersionDetailOut

A version with its outline. Answer of `GET …/bylaws/{bylaw_id}/at`, `GET`, `PATCH` and `POST …/versions` and of `POST …/status`. All fields of [CommitteeBylawVersionOut](#committeebylawversionout) (`id`, `bylaw_id`, `status`, `label`, `adopted_on`, `adopted_by`, `in_force_from`, `decision_id`, `based_on_id`, `created_at`, `updated_at`, with the same meaning) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `sections` | list of [CommitteeBylawSectionOut](#committeebylawsectionout) | sections in order |

### CommitteeBylawParagraphDiffOut

A paragraph in a comparison.

| Field | Type | Meaning |
|---|---|---|
| `number` | text? | number of the paragraph |
| `change` | [Change](#change) | kind of change |
| `before` | text? | text in the earlier version; `null` for `added` |
| `after` | text? | text in the later version; `null` for `removed` |

### CommitteeBylawSectionDiffOut

A section in a comparison.

| Field | Type | Meaning |
|---|---|---|
| `number` | text | number of the section |
| `change` | [Change](#change) | kind of change (`changed` when the heading or a paragraph differs, `moved` when only the place differs) |
| `heading_before` | text? | heading in the earlier version |
| `heading_after` | text? | heading in the later version |
| `paragraphs` | list of [CommitteeBylawParagraphDiffOut](#committeebylawparagraphdiffout) | paragraphs of the comparison |

### CommitteeBylawDiffOut

Answer of `GET …/versions/{version_id}/diff`.

| Field | Type | Meaning |
|---|---|---|
| `from_version` | [CommitteeBylawVersionOut](#committeebylawversionout) | the earlier version (the path) |
| `to_version` | [CommitteeBylawVersionOut](#committeebylawversionout) | the later version (`to`) |
| `sections` | list of [CommitteeBylawSectionDiffOut](#committeebylawsectiondiffout) | per section number, in the order of the later version; removed sections stand after the one that preceded them |

### CommitteeBylawCreate

Body of `POST …/committee/bylaws`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `kind` | [BylawKind](#bylawkind) | yes | kind; a group has one `statute` (`422` for a second) |
| `title` | text | yes | title, at most 200 characters |
| `sort` | number | no | place, 0 to 100000; default last |

### CommitteeBylawPatch

Body of `PATCH …/committee/bylaws/{bylaw_id}`. All fields optional, only the fields sent change; `kind` and `title` take no `null`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [BylawKind](#bylawkind) | kind |
| `title` | text | title, at most 200 characters |
| `sort` | number | place, 0 to 100000 |

### CommitteeBylawParagraphIn

A paragraph in the body of `PATCH …/versions/{version_id}`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `number` | text | no | number, at most 20 characters; unique per section |
| `text` | text | yes | restricted Markdown, not empty |

### CommitteeBylawSectionIn

A section in the body of `PATCH …/versions/{version_id}`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `number` | text | yes | number, at most 20 characters; unique in the version |
| `heading` | text | no | heading, at most 300 characters |
| `paragraphs` | list of [CommitteeBylawParagraphIn](#committeebylawparagraphin) | no | paragraphs, at most 200; default empty |

### CommitteeBylawVersionCreate

Body of `POST …/bylaws/{bylaw_id}/versions`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `label` | text | no | name of the version, at most 200 characters |

### CommitteeBylawVersionPatch

Body of `PATCH …/versions/{version_id}`. All fields optional, only the fields sent change.

| Field | Type | Meaning |
|---|---|---|
| `label` | text? | name; `null` clears it |
| `sections` | list of [CommitteeBylawSectionIn](#committeebylawsectionin) | the whole outline; it replaces the existing one, at most 500 sections; no `null` |

### CommitteeBylawParseIn

Body of `POST …/versions/{version_id}/parse`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `text` | text | yes | plain text from a PDF or Word file, at most 500000 characters (`422` above) |

### CommitteeBylawParseOut

Response of `POST …/versions/{version_id}/parse`: the proposal, nothing is stored.

| Field | Type | Meaning |
|---|---|---|
| `sections` | list of [CommitteeBylawSectionOut](#committeebylawsectionout) | the recognised outline; `sections` in the body of `PATCH …/versions/{version_id}` accepts it after correction |
| `warnings` | list of text | hints for the review (German, independent of `Accept-Language`): missing or doubled section numbers, text before the first §, sections without text |
| `ignored` | text | text before the first `§`, which the proposal leaves out; empty if there is none |

### CommitteeBylawStatusIn

Body of `POST …/versions/{version_id}/status`.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `status` | [BylawStatus](#bylawstatus) | yes | only `adopted` (for a draft) and `in_force` (for an adopted version), else `422` |
| `adopted_on` | date | for `adopted` | day of the decision |
| `adopted_by` | text | no | for `adopted`: body that decided, at most 200 characters |
| `decision_id` | UUID | no | for `adopted`: decision of the group that adopted it (`422` for an unknown, foreign or invisible one, also without `ausschuss.lesen`); shown again only to readers with `ausschuss.lesen` |
| `in_force_from` | date | for `in_force` | first day it applies; after that of the current version |

## Committee: offline sync

### CommitteeChangesOut

Response of `GET /g/{slug}/committee/sync` (#601).

| Field | Type | Meaning |
|---|---|---|
| `cursor` | text | Opaque cursor for the next call as `since`. The app stores it only after it has applied the page |
| `has_more` | bool | Another page follows at once |
| `full` | bool | The response belongs to a full sync. After its last page (`has_more` false) the app deletes every object of the committee that the full sync did not list |
| `meetings` | list of [SyncMeetingOut](#syncmeetingout) | New or changed meetings with sections and attendance |
| `topics` | list of [CommitteeTopicOut](#committeetopicout) | New or changed topics that are not confidential |
| `items` | list of [SyncItemOut](#syncitemout) | New or changed items that are not confidential |
| `decisions` | list of [SyncDecisionOut](#syncdecisionout) | New or changed decisions (not those of a confidential item) |
| `tasks` | list of [CommitteeSyncTaskOut](#committeesynctaskout) | New or changed tasks (not those of a confidential item) |
| `documents` | list of [CommitteeDocumentOut](#committeedocumentout) | New or changed documents, photos and links as metadata, files through `file_url` |
| `appointments` | list of [SyncAppointmentOut](#syncappointmentout) | New or changed appointments and invitations |
| `bylaw_versions` | list of [SyncBylawVersionOut](#syncbylawversionout) | New or changed versions of the regulations in the state `in_force` or `superseded` with their outline; a version that leaves these states comes in `deleted` |
| `minutes` | list of [CommitteeMinutesOut](#committeeminutesout) | The closed minutes (state `signing` or `final`) of the meetings in `meetings`, without confidential entries, with `birthdays` and `links` empty and `deferred_topics` and `wanted_topics` limited to the topics that are public today. A meeting that is no longer closed comes without minutes; the app then drops the ones it holds |
| `deleted` | list of [CommitteeDeletedOut](#committeedeletedout) | Deleted objects and those that became confidential; a deleted meeting takes its sections, attendance, items, decisions, tasks, documents and minutes along, an item that became confidential comes with its decisions, tasks and documents one by one; a deleted regulation comes as one `bylaw_version` for each of its versions in force or superseded |

### CommitteeDeletedOut

An object of the committee that was deleted or that the app may no longer keep.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `meeting`, `topic`, `item`, `decision`, `task`, `document`, `appointment` or `bylaw_version` |
| `id` | UUID | Id of the object |

### SyncMeetingOut

A meeting with sections and attendance; its items come as entries of their own.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | Title |
| `day` | date | Day |
| `starts_at` | text? | Start `HH:MM` |
| `ends_at` | text? | End `HH:MM` |
| `location` | text? | Place |
| `online_url` | text? | Address for joining online |
| `status` | text | [`MeetingStatus`](#meetingstatus); in `signing` and `final` the minutes come along in `minutes` |
| `previous_meeting_id` | UUID? | previous meeting |
| `chair` | [CommitteePersonOut](#committeepersonout)? | chair |
| `minutes_by` | [CommitteePersonOut](#committeepersonout)? | minute taker |
| `finalised_at` | timestamp? | when the minutes were closed |
| `sections` | list of [SyncSectionOut](#syncsectionout) | Sections of the meeting |
| `attendance` | list of [SyncAttendanceOut](#syncattendanceout) | Attendance |
| `rules` | [CommitteeRulesOut](#committeerulesout) | Rules of procedure of the meeting (#754); the app counts the quorum from the attendance, or reads it from `minutes.meeting.quorum` of closed minutes |
| `assembly` | [AssemblyRulesOut](#assemblyrulesout) | kind and rules of a general meeting (#755) |
| `published_on` | date? | day of the invitation |
| `voters_present` | number? | people entitled to vote present |
| `guests` | number? | guests |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### SyncSectionOut

A section inside a meeting, with the name it had when the meeting was made.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `rubric_id` | UUID? | Rubric it came from |
| `name` | text | Name |
| `position` | number | Place in the order, from 0 |
| `blocks` | list of text | Building blocks: `appointments` (the app fills it from the appointments it holds) and `birthdays` (birthdays stay online) |

### SyncAttendanceOut

How a person is expected at or took part in a meeting.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `membership_id` | UUID? | Member of the group, `null` for a name |
| `name` | text? | Free name, `null` for a member |
| `display_name` | text? | Name of the member or the free text, as at the last change of the meeting |
| `status` | text | [`AttendanceStatus`](#attendancestatus): `expected`, `present`, `online`, `excused`, `absent` or `guest` |

### SyncItemOut

An agenda item that is not confidential.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Meeting |
| `section_id` | UUID | Section of the meeting |
| `topic_id` | UUID? | Topic it deals with; a topic the app does not hold (confidential) is ignored |
| `position` | number | Place in its section, from 0. With the `position` of the section it gives the order of the agenda, the number is the place among the items the app holds, from 1 |
| `title` | text | Title |
| `preparation` | text? | Written before the meeting (Markdown) |
| `result` | text? | Added in the meeting (Markdown) |
| `outcome` | text | [`ItemOutcome`](#itemoutcome): `open`, `done` or `deferred` |
| `version` | number | counts every change; send it back with a change |
| `links` | list of [CommitteeProjectLinkOut](#committeeprojectlinkout) | linked projects (#772), in the order they were made; redacted without `organisation.lesen` (`label` = `Verknüpftes Projekt`, no `project_id`, `status` or `adopted`). Changing a link does not raise `version`, but renumbers the item in the sync |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### SyncDecisionOut

A decision of a meeting, not one of a confidential item.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Meeting |
| `item_id` | UUID? | Item |
| `year` | number | Year of the meeting |
| `number` | text? | `2026-007`, given on closing; `null` before |
| `text` | text | Text of the decision |
| `result` | text | [`DecisionResult`](#decisionresult): `accepted` or `rejected` |
| `votes_yes` | number? | Yes votes |
| `votes_no` | number? | No votes |
| `votes_abstain` | number? | Abstentions |
| `amount` | text? | Amount in euros, e.g. `349.90` |
| `condition` | text? | Condition |
| `majority` | [Majority](#majority) | Majority of the valid votes (abstentions do not count) the decision needed (#754) |
| `casting_vote` | [CommitteeCastingVoteOut](#committeecastingvoteout) | whether the chair broke a tie with the deciding vote, and for which result |
| `quorate` | bool? | whether the committee was quorate when the decision was noted; a mark only, it never blocks. `null` when unknown (taken-over minutes, decisions before #754) |
| `kind` | [DecisionKind](#decisionkind) | kind of the decision (#755) |
| `discharge_body` | text? | body that is discharged |
| `announced` | bool | named in the invitation |
| `replaced_by_id` | UUID? | The later decision that replaces this one; `null` when that one is confidential. What a decision replaces the app finds by this field on the others |
| `links` | list of [CommitteeProjectLinkOut](#committeeprojectlinkout) | linked projects (#772), in the order they were made; redacted without `organisation.lesen` (`label` = `Verknüpftes Projekt`, no `project_id`, `status` or `adopted`). Changing a link does not raise `version`, but renumbers the decision in the sync |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### CommitteeSyncTaskOut

A task that came out of a meeting, not one of a confidential item.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `meeting_id` | UUID | Meeting it came out of |
| `item_id` | UUID? | Item |
| `title` | text | Title |
| `note` | text? | Note (Markdown) |
| `due_on` | date? | due on |
| `status` | text | [`CommitteeTaskStatus`](#committeetaskstatus): `open`, `in_progress`, `done` or `dropped` |
| `completed_at` | timestamp? | when it was completed |
| `assignees` | list of [CommitteeTaskAssigneeOut](#committeetaskassigneeout) | responsible people; `label` as at the last change of the task |
| `handover` | [SyncTaskHandoverOut](#synctaskhandoverout)? | set when the task was handed over to a project (then it is `done`) |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### SyncTaskHandoverOut

Where a task was handed over to; the title lies in the other module.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | Kind of the new task, `organisation.task` |
| `id` | UUID | Id of the new task in its module |

### SyncBylawVersionOut

A version of a regulation in the state `in_force` or `superseded` with its outline (#800). All fields of [CommitteeBylawVersionDetailOut](#committeebylawversiondetailout) (`id`, `bylaw_id`, `status`, `label`, `adopted_on`, `adopted_by`, `in_force_from`, `decision_id`, `based_on_id`, `created_at`, `updated_at`, `sections`, with the same meaning; `decision_id` only while the decision enters the sync) and in addition:

| Field | Type | Meaning |
|---|---|---|
| `bylaw_kind` | text | [`BylawKind`](#bylawkind) of the regulation: `statute`, `procedure`, `youth`, `fees` or `other` |
| `bylaw_title` | text | Title of the regulation, e.g. `Satzung` |
| `bylaw_sort` | number | Place of the regulation in the list |

### SyncAppointmentOut

An appointment or invitation without the figures the pages compute (`hints`, project).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id |
| `title` | text | Title |
| `host` | text? | Host |
| `location` | text? | Place |
| `starts_on` | date | first day |
| `ends_on` | date? | last day of a multi-day appointment |
| `starts_at` | text? | Start `HH:MM` |
| `ends_at` | text? | End `HH:MM` |
| `meeting_point` | text? | Meeting point |
| `meeting_at` | text? | Meeting time `HH:MM` |
| `origin` | text | [`AppointmentOrigin`](#appointmentorigin): `own` or `invitation` |
| `status` | text | [`AppointmentStatus`](#appointmentstatus): `open`, `polling`, `accepted`, `declined` or `cancelled` |
| `reply_sent` | bool | Reply to the invitation sent |
| `terms` | text? | Terms (Markdown) |
| `note` | text? | Markdown |
| `link_kind` | text? | Kind of the linked object, `organisation.project` |
| `link_id` | UUID? | Id of that object in its module |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

## Member records

### RegisterInfoOut

Response of `GET /api/v1/g/{slug}/register`.

| Field | Type | Meaning |
|---|---|---|
| `module` | text | Key of the module, always `mitglieder` |
| `enabled` | boolean | always `true`, a group without the module answers `404` |
| `scope` | text | whose records these are, always `account`: every group of the club with the module on shows the same card index |

### RegisterValueOut

An entry of a value list of the card index (#710). Response of `GET`, `POST`, `PATCH …/register/values` and a row of the response of `PUT …/register/values/order`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `kind` | text | List: `status`, `area`, `function`, `qualification` or `relation` |
| `name` | text | Name, unique within the list (ignoring case) |
| `position` | number | Place in the list; the first running status is the main status |
| `group_id` | UUID? | Group an area stands for, only for `area` |
| `role_id` | UUID? | Role the holder of a function has while it runs, only for `function` |
| `archived` | boolean | no longer offered for choosing, kept on old periods |
| `reverse_name` | text | only for `relation`: the name from the other side ("Child" to "Parent"), empty if both sides carry the same name ("Siblings") (#716). New field |
| `guardian` | boolean | only for `relation`: person A is guardian of person B and keeps B's data up to date while B is a minor without a login of their own (#716). New field |
| `usage` | number | Number of periods (status, area, function) and relations that use the entry |

### RegisterValueIn

Body of `POST …/register/values`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | List, see `RegisterValueOut` |
| `name` | text | Name, at most 120 characters |
| `group_id` | UUID? | Group of the same account, only for `area` |
| `role_id` | UUID? | Role of a group of the same account, only for `function` |
| `reverse_name` | text? | only for `relation`: name from the other side, at most 120 characters; left out or empty means both sides are the same (#716) |
| `guardian` | boolean | only for `relation`, default `false`: person A is guardian (#716) |

### RegisterValuePatch

Body of `PATCH …/register/values/{value_id}`; fields left out stay, `null` on `group_id` and `role_id` removes the link.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name, at most 120 characters |
| `archived` | boolean | `true` archives, `false` restores |
| `group_id` | UUID? | Group of the same account, only for `area` |
| `role_id` | UUID? | Role of a group of the same account, only for `function` |
| `reverse_name` | text? | name from the other side, only for `relation`, at most 120 characters (#716) |
| `guardian` | boolean? | guardian, only for `relation` (#716) |

### RegisterValueOrder

Body of `PUT …/register/values/order`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | List whose order is set |
| `ids` | list of UUID | Ids in the new order, at most 1000; those not named follow in their old order |

### ValueKind

Which value list of the card index an entry ([RegisterValueOut](#registervalueout)) belongs to.

| Value | Meaning |
|---|---|
| `status` | Status of a member (active, honorary member ...) |
| `area` | Area (section, youth, supporters ...), may point at a group |
| `function` | Function (chair, treasurer ...), may point at a role |
| `qualification` | Qualification (badges, courses) |
| `relation` | Relation between people (parent, spouse ...) |

### ValueRefOut

Reference to an entry of the value lists (status or area), see [RegisterValueOut](#registervalueout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry, see `/register/values` |
| `name` | text | Name of the entry |

### PersonRowOut

One row of the list of people (#711), element of `people` in [PersonPageOut](#personpageout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the person |
| `member_number` | text | Member number, unique in the club |
| `first_name` | text | First name |
| `last_name` | text | Last name |
| `name` | text | First and last name as the list shows them |
| `main_status` | [ValueRefOut](#valuerefout)? | the first running status in the order of the status list on the day, `null` without a running status |
| `areas` | list of [ValueRefOut](#valuerefout) | Areas the person belongs to on the day |
| `city` | text | City |
| `age` | number? | Full years on the day, `null` without a birth date |
| `birthday` | text? | Day and month of the birth date as `MM-DD`, only for a person with the consent `birthday` ("Birthday in lists", #715), else `null` |
| `remark` | text | Short note shown in lists |
| `has_photo` | boolean | Whether a picture of the person is available to the caller (`GET …/people/{id}/photo`): the photo of the card index (with the consent `photo_tutti`, always for `mitglieder.bearbeiten`), else the profile picture of the linked login (#716). New optional field |
| `minor` | boolean | Under 18 on the day, computed from the birth date, never stored (#716). New field |
| `guardian_missing` | boolean | A minor without a relation of a kind with `guardian` (#716). New field |

### PersonPageOut

Response of `GET /api/v1/g/{slug}/register/people`.

| Field | Type | Meaning |
|---|---|---|
| `people` | list of [PersonRowOut](#personrowout) | People of this page |
| `total` | number | Number of people matching the filters |
| `page` | number | Page from 1 (the last one if one that is too large was requested) |
| `per_page` | number | Page size |
| `on` | date | The day of the filters, the age and the running values |

### ContactIn

A phone number or email address of a person, in [PersonIn](#personin) and [PersonPatch](#personpatch).

| Field | Type | Meaning |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Kind of contact |
| `scope` | [ContactScope](#contactscope) | private or business, default `private` |
| `value` | text | Number or address, at most 255 characters; a valid address for `email` |
| `remark` | text | Remark, at most 255 characters, default empty |
| `sharing` | [Sharing](#sharing) | Up to which level the contact may be passed on, default `intern` |

### RegisterContactOut

A stored contact with the same fields as [ContactIn](#contactin). The order of the list is the order of the person.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [ContactKind](#contactkind) | Kind of contact |
| `scope` | [ContactScope](#contactscope) | private or business |
| `value` | text | Number or address |
| `remark` | text | Remark |
| `sharing` | [Sharing](#sharing) | Up to which level the contact may be passed on |

### ActiveYearsOut

The time of a person that counts for the honours (#712). Part of `RegisterPersonOut` and `PeriodResultOut`.

| Field | Type | Meaning |
|---|---|---|
| `since` | date? | start of the first status period that counts, `null` when none does yet |
| `total_days` | number | days of all status periods with `counts_for_honours` up to the day `on`, overlaps counted once, gaps not; both end days of a period count |
| `total_years` | number | `total_days` divided by 365.25, rounded to one decimal |

### PeriodItemOut

A period of one of the four histories.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the period |
| `kind` | text | `status`, `areas`, `functions` or `instruments` |
| `value_id` | UUID? | entry of the value list; `null` for an instrument |
| `instrument_id` | UUID? | instrument of the catalog; `null` for the other histories |
| `name` | text | name of the value or instrument |
| `valid_from` | date? | start; `null` only for an instrument ("from the beginning") |
| `valid_to` | date? | end, `null` while it is still running |
| `remark` | text | remark |
| `current` | Boolean | holds today |
| `counts_for_honours` | Boolean? | only for a status: whether the time counts for the honours |
| `rank` | number? | only for an instrument: 1 is the main instrument |

### PeriodResultOut

Response of `POST` and `PATCH` of a period and of the switch (#712).

| Field | Type | Meaning |
|---|---|---|
| `period` | [PeriodItemOut](#perioditemout) | the period as it is now |
| `ended` | [PeriodItemOut](#perioditemout)? | only for a switch: the period that was ended, `null` when none was running |
| `warnings` | list of text | overlaps with a period of the same value; the change is saved anyway |
| `active_years` | [ActiveYearsOut](#activeyearsout) | time for the honours today, after the change |

### PeriodIn

Body of `POST …/register/people/{person_id}/{period_kind}`.

| Field | Type | Meaning |
|---|---|---|
| `value_id` | UUID? | status, area or function (id from `/register/values`) |
| `instrument_id` | UUID? | only `instruments`: id of the catalog instrument |
| `instrument_name` | text? | only `instruments`: name in the catalog instead of the id |
| `valid_from` | date? | start, today when left out; for an instrument `null` means "from the beginning" |
| `valid_to` | date? | end, `null` for a period that runs on |
| `remark` | text | remark, at most 255 characters |
| `counts_for_honours` | Boolean? | only a status: whether the time counts for the honours; when left out it follows the status (off for "Aushilfe" and "Gast") |
| `rank` | number? | only an instrument: 1 to 99, the next free one when left out |

### PeriodPatch

Body of `PATCH …/register/people/{person_id}/{period_kind}/{period_id}`. Fields left out stay, `valid_to: null` reopens the period.

| Field | Type | Meaning |
|---|---|---|
| `value_id` | UUID? | new value, not archived |
| `instrument_id` | UUID? | only `instruments`: new instrument |
| `instrument_name` | text? | only `instruments`: new instrument by name |
| `valid_from` | date? | start; may be `null` only for instruments |
| `valid_to` | date? | end, `null` reopens the period |
| `remark` | text? | remark, at most 255 characters |
| `counts_for_honours` | Boolean? | only a status |
| `rank` | number? | only an instrument, 1 to 99 |

### SwitchIn

Body of `POST …/register/people/{person_id}/{period_kind}/switch`.

| Field | Type | Meaning |
|---|---|---|
| `value_id` | UUID? | the new status, area or function |
| `instrument_id` | UUID? | only `instruments`: the new instrument |
| `instrument_name` | text? | only `instruments`: name in the catalog instead of the id |
| `on` | date? | cut-off day: the new period starts on it, the old one ends the day before; today when left out |
| `period_id` | UUID? | the period that ends; needed when several run on the cut-off day |
| `valid_to` | date? | end of the new period, `null` = runs on |
| `remark` | text | remark of the new period |
| `counts_for_honours` | Boolean? | only a status; when left out as when adding (off for "Aushilfe" and "Gast") |
| `rank` | number? | only an instrument; the rank of the ended one when left out |

### BulkPeriodsIn

Body of `POST …/register/people/bulk-periods`.

| Field | Type | Meaning |
|---|---|---|
| `action` | text | `assign` gives the value from `valid_from`, `end` ends it on `valid_to` |
| `kind` | text | `status` or `areas` |
| `person_ids` | list of UUID | the people, 1 to 500 |
| `value_id` | UUID | the status or area |
| `valid_from` | date? | only `assign`: start, today when left out |
| `valid_to` | date? | only `end`: last day, today when left out |
| `dry_run` | Boolean | change nothing and only report what would happen; default `false` |

### BulkRowOut

Outcome of a bulk action for one person.

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | the id that was asked for |
| `name` | text? | name of the person, `null` for an unknown id |
| `ok` | Boolean | changed (in a dry run: would be changed) |
| `reason` | text? | why the person was skipped, otherwise `null` |
| `warnings` | list of text | overlaps of the added period |

### BulkPeriodsOut

Response of the bulk action.

| Field | Type | Meaning |
|---|---|---|
| `dry_run` | Boolean | whether it was a dry run |
| `done` | number | people changed (or that would be changed) |
| `skipped` | number | people skipped |
| `results` | list of [BulkRowOut](#bulkrowout) | one line per person in the order asked |

### PeriodOut

A status, area or function of a person for a time.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the period |
| `value_id` | UUID | Id of the entry of the value list |
| `name` | text | Name of the entry |
| `valid_from` | date | Start |
| `valid_to` | date? | End, `null` while the period is still running |
| `remark` | text | Remark |
| `current` | boolean | Holds on the day `on` of the request |
| `counts_for_honours` | boolean? | Only for statuses: whether the time counts for honours, else `null` |

### PersonInstrumentOut

An instrument a person plays.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the assignment |
| `instrument_id` | UUID | Id of the instrument in the catalog |
| `name` | text | Name of the instrument |
| `rank` | number | 1 is the main instrument |
| `valid_from` | date? | Start, `null` when not given |
| `valid_to` | date? | End, `null` when not given |
| `remark` | text | Remark |
| `current` | boolean | Holds on the day |

### RegisterPersonOut

The master sheet of a person. Response of `GET`, `POST` and `PATCH …/register/people`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the person |
| `member_number` | text | Member number, unique in the club |
| `salutation` | text | Salutation |
| `first_name` | text | First name |
| `last_name` | text | Last name |
| `birth_name` | text | Name at birth |
| `birth_date` | date? | Birth date |
| `birth_place` | text | Place of birth |
| `marital_status` | text | Marital status |
| `wedding_date` | date? | Wedding date |
| `occupation` | text | Occupation |
| `street` | text | Street and house number |
| `postal_code` | text | Postal code |
| `city` | text | City |
| `district` | text | District |
| `country` | text | Country |
| `remark` | text | Short note shown in lists |
| `memo` | text? | Long note; `null` for everyone without `mitglieder.bearbeiten` |
| `gema_free` | boolean | Exempt from the GEMA report |
| `user_id` | UUID? | Login of the person, if there is one |
| `linked_user` | [LinkedUserOut](#linkeduserout)? | The linked login with its name, `null` without one |
| `access_link` | [AccessLinkInfoOut](#accesslinkinfoout)? | The open access link, `null` without one and without the right to edit (`mitglieder.bearbeiten`); the token is never shown here |
| `age` | number? | Full years on the day `on`, `null` without a birth date |
| `minor` | boolean | Under 18 on the day `on`, computed from the birth date (#716). New field |
| `guardian_missing` | boolean | A minor without a relation of a kind with `guardian` (#716). New field; the relations are `GET …/people/{id}/relations` |
| `on` | date | The day `current`, `age` and `main_status` refer to |
| `main_status` | [ValueRefOut](#valuerefout)? | First running status in the order of the status list |
| `active_years` | [ActiveYearsOut](#activeyearsout) | time that counts for the honours up to the day `on` |
| `contacts` | list of [RegisterContactOut](#registercontactout) | Contacts in their order |
| `consents` | list of [ConsentOut](#consentout) | The four consents with date and author (#715) |
| `photo` | [PhotoOut](#photoout)? | The photo the caller gets, `null` without one; the picture itself is `GET …/people/{id}/photo` (#716). New optional field |
| `fields` | list of [FieldValueOut](#fieldvalueout) | The custom fields of the card index the caller may see, with the person's values; fields with visibility `bearbeiten` only for `mitglieder.bearbeiten` (#716). New optional field |
| `statuses` | list of [PeriodOut](#periodout) | All statuses, newest start first |
| `areas` | list of [PeriodOut](#periodout) | All areas, newest start first |
| `functions` | list of [PeriodOut](#periodout) | All functions, newest start first |
| `instruments` | list of [PersonInstrumentOut](#personinstrumentout) | Instruments of the person |
| `created_at` | timestamp | created |
| `updated_at` | timestamp | last changed |

### RelationOtherOut

The other person of a relation (#716). Part of `RelationOut`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the person |
| `member_number` | text | Member number |
| `name` | text | Name as the list shows it |
| `external` | boolean | The person has the status "Extern": outside the club, not a member |

### RelationOut

A relation as the sheet of one person shows it (#716). Response of `GET` and `POST …/register/people/{person_id}/relations`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the stored relation, to remove it |
| `kind_id` | UUID | The relation kind, see `/register/values` |
| `label` | text | What the other person is to this one: the name of the kind or its `reverse_name`, depending on the side |
| `other` | [RelationOtherOut](#relationotherout) | The other person |
| `guardian` | boolean | The other person is guardian of this one (a kind with `guardian`) |

### NewExternalPerson

A person outside the club, created together with a relation (#716). They get the status "Extern" and do not count as a member. Part of `RelationIn`.

| Field | Type | Meaning |
|---|---|---|
| `first_name` | text | First name, at most 120 characters; first or last name must be filled |
| `last_name` | text | Last name, at most 120 characters |
| `contact_kind` | text | Kind of the contact, default `phone` (values as in [ContactIn](#contactin)) |
| `contact_value` | text | Number or address, at most 255 characters; empty creates no contact |

### RelationIn

Body of `POST …/register/people/{person_id}/relations` (#716). Exactly one of `other_id` and `new_person` must be given, else `422`.

| Field | Type | Meaning |
|---|---|---|
| `kind_id` | UUID | Relation kind (list `relation`), not archived |
| `label` | text | `name` (default): the other person is called by the name of the kind, they are person A; `reverse`: they are called by the `reverse_name`, this person is person A. A kind without `reverse_name` reads the same |
| `other_id` | UUID? | A person of the club |
| `new_person` | [NewExternalPerson](#newexternalperson)? | Instead of `other_id`: a new person with the status "Extern" |

### MaintainedOut

An entry the caller keeps up to date: their own or a minor child's (#716). Element of the response of `GET …/register/me/people`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the person, also in `…/register/me/people/{id}` |
| `member_number` | text | Member number |
| `name` | text | Name |
| `own` | boolean | `true` for the caller's own entry |
| `minor` | boolean | Under 18 today |

### LinkedUserOut

The login linked to a person (#713). Part of `RegisterPersonOut`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the login |
| `display_name` | text | Display name |

### AccessLinkInfoOut

The open access link of a person (#713). Part of `RegisterPersonOut`, never with the token.

| Field | Type | Meaning |
|---|---|---|
| `expires_at` | timestamp | Until when the link works |

### AccessLinkOut

Answer of `POST …/register/people/{person_id}/access-link` (#713).

| Field | Type | Meaning |
|---|---|---|
| `url` | text | Absolute address for the person; it holds the token and is never shown again |
| `expires_at` | timestamp | Until when the link works (14 days), usable once |

### UserCandidateOut

A login a person may be linked to (#713). Answer of `GET …/register/users`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the login |
| `display_name` | text | Display name, no e-mail address |

### UserLinkIn

Body of `PUT …/register/people/{person_id}/user` (#713).

| Field | Type | Meaning |
|---|---|---|
| `user_id` | UUID | Login from `GET …/register/users` |

### PersonIn

Body of `POST …/register/people`. A first or last name is required, all other texts are optional and empty when left out.

| Field | Type | Meaning |
|---|---|---|
| `member_number` | text? | Member number, 1 to 32 characters; the next free one when left out |
| `salutation` | text | Salutation, at most 64 characters |
| `first_name` | text | First name, at most 120 characters |
| `last_name` | text | Last name, at most 120 characters |
| `birth_name` | text | Name at birth, at most 120 characters |
| `birth_date` | date? | Birth date, not in the future |
| `birth_place` | text | Place of birth, at most 120 characters |
| `marital_status` | text | Marital status, at most 64 characters |
| `wedding_date` | date? | Wedding date |
| `occupation` | text | Occupation, at most 120 characters |
| `street` | text | Street, at most 200 characters |
| `postal_code` | text | Postal code, at most 32 characters |
| `city` | text | City, at most 120 characters |
| `district` | text | District, at most 120 characters |
| `country` | text | Country, at most 120 characters |
| `remark` | text | Short note, at most 255 characters |
| `memo` | text | Long note, at most 20000 characters |
| `gema_free` | boolean | Exempt from the GEMA report, default `false` |
| `contacts` | list of [ContactIn](#contactin) | Contacts, at most 50 |
| `initial_status_id` | UUID? | Status to start with (an entry of the status list, not archived); none when left out |
| `initial_status_from` | date? | Start day of that status, today when left out |
| `confirm_duplicate` | boolean | Create although a person with the same name and birth date exists (otherwise `409` with the hits), default `false` |

### PersonPatch

Body of `PATCH …/register/people/{person_id}`. Fields left out stay, `null` empties a text or date (but not `member_number`).

| Field | Type | Meaning |
|---|---|---|
| `member_number` | text? | New member number, 1 to 32 characters, not empty |
| `salutation`, `first_name`, `last_name`, `birth_name`, `birth_date`, `birth_place`, `marital_status`, `wedding_date`, `occupation`, `street`, `postal_code`, `city`, `district`, `country`, `remark`, `memo`, `gema_free` | as in [PersonIn](#personin) | The fields with the same limits; first and last name must not both be empty afterwards |
| `contacts` | list of [ContactIn](#contactin)? | Replaces all contacts of the person in this order, at most 50; `null` empties the list |

### ContactKind

Kind of a contact ([ContactIn](#contactin)).

| Value | Meaning |
|---|---|
| `phone` | Phone (landline) |
| `mobile` | Mobile phone |
| `fax` | Fax |
| `email` | Email address |

### ContactScope

Whether a contact is private or business.

| Value | Meaning |
|---|---|
| `private` | private |
| `business` | business |

### Sharing

Up to which level a contact may be passed on.

| Value | Meaning |
|---|---|
| `intern` | internal only, for the club's administration |
| `verein` | within the club |
| `verband` | also to the association |

### OwnRegisterOut

The own master sheet, response of `GET` and `PATCH …/register/me` (#715). All fields of [RegisterPersonOut](#registerpersonout) except `memo`, `user_id`, `linked_user`, `access_link`, `on` and the links, plus the consents and the bank data.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `member_number` | text | Member number |
| `salutation` | text | Salutation |
| `first_name` | text | First name |
| `last_name` | text | Last name |
| `birth_name` | text | Birth name |
| `birth_date` | date? | Date of birth |
| `birth_place` | text | Place of birth |
| `marital_status` | text | Marital status |
| `wedding_date` | date? | Wedding date |
| `occupation` | text | Occupation |
| `street` | text | Street and number |
| `postal_code` | text | Postal code |
| `city` | text | City |
| `district` | text | District |
| `country` | text | Country |
| `remark` | text | Short note for lists |
| `gema_free` | boolean | Exempt from the GEMA report |
| `age` | number? | Full years today, `null` without a birth date |
| `main_status` | [ValueRefOut](#valuerefout)? | First running status in the order of the status list |
| `active_years` | [ActiveYearsOut](#activeyearsout) | Time that counts for the honours |
| `contacts` | list of [OwnContactOut](#owncontactout) | Contacts in their order, with id |
| `consents` | list of [ConsentOut](#consentout) | All four consents, also those never set |
| `photo` | [PhotoOut](#photoout)? | Your own photo (the one of the card index, else the profile picture), `null` without one; the picture is `GET …/register/me/photo` (#716). New optional field |
| `fields` | list of [FieldValueOut](#fieldvalueout) | The custom fields of the card index with visibility `lesen` and your values, read only; fields with visibility `bearbeiten` are not listed (#716). New optional field |
| `statuses` | list of [PeriodOut](#periodout) | All statuses, newest start first |
| `areas` | list of [PeriodOut](#periodout) | All areas, newest start first |
| `functions` | list of [PeriodOut](#periodout) | All functions, newest start first |
| `instruments` | list of [PersonInstrumentOut](#personinstrumentout) | Instruments of the person |
| `bank` | list of text | Bank data, masked like `DE…7158`; empty until bank data exist (#719) |
| `created_at` | timestamp | Created |
| `updated_at` | timestamp | Last changed |

### OwnPatch

Body of `PATCH …/register/me` (#715): what a member may change in their own entry. Any other field, such as a name, the birth date, the status or the memo, is refused with `422`.

| Field | Type | Meaning |
|---|---|---|
| `street` | text? | Street and number, at most 200 characters; `null` empties |
| `postal_code` | text? | Postal code, at most 32 characters |
| `city` | text? | City, at most 120 characters |
| `district` | text? | District, at most 120 characters |
| `country` | text? | Country, at most 120 characters |
| `consents` | [ConsentChanges](#consentchanges)? | Consents to give or withdraw; those left out stay |

### OwnContactOut

A contact of the own entry with its id: all fields of [ContactIn](#contactin), plus:

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the contact, for the routes `…/register/me/contacts/{own_contact_id}` |
| `position` | number | Place in the list, the first is 0 |

### OwnContactPatch

Body of `PATCH …/register/me/contacts/{own_contact_id}`. Fields left out stay; an unknown field is refused with `422`.

| Field | Type | Meaning |
|---|---|---|
| `kind` | [ContactKind](#contactkind)? | Kind of the contact |
| `scope` | [ContactScope](#contactscope)? | Private or business |
| `value` | text? | Number or address, at most 255 characters |
| `remark` | text? | Remark, at most 255 characters |
| `sharing` | [Sharing](#sharing)? | Up to which level the contact may be passed on |

### ConsentOut

A consent of a person (#715), element of `consents` in [OwnRegisterOut](#ownregisterout) and [RegisterPersonOut](#registerpersonout).

| Field | Type | Meaning |
|---|---|---|
| `kind` | [ConsentKind](#consentkind) | Which consent |
| `granted` | boolean | Whether it is given now; never set means `false` |
| `changed_at` | timestamp? | When it was last given or withdrawn, `null` while it was never set |
| `changed_by_id` | UUID? | Who set it last (the person themselves or the membership secretary on paper) |
| `changed_by_name` | text | Name of that user, empty without one |

### ConsentChanges

Body of `PUT …/register/people/{person_id}/consents` and field `consents` of [OwnPatch](#ownpatch). `true` gives, `false` withdraws; fields left out and `null` leave the consent as it is. Unknown fields are answered with `422`.

| Field | Type | Meaning |
|---|---|---|
| `photo_web` | boolean? | Photo on the website |
| `photo_tutti` | boolean? | Photo in Tutti |
| `association` | boolean? | Passing on to the association |
| `birthday` | boolean? | Birthday in lists |

### ConsentKind

Which consent is meant ([ConsentOut](#consentout)).

| Value | Meaning |
|---|---|
| `photo_web` | Photo on the website |
| `photo_tutti` | Photo in Tutti |
| `association` | Passing on to the association; for the association export, which checks it before passing a person on (#723) |
| `birthday` | Birthday in lists; without it the member list (column "Birthday") shows no date of birth |

### ChangeNoticeOut

A notice "Changed data" (#715): a member changed a part of their entry. Never with the values.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the notice |
| `person_id` | UUID | Id of the person |
| `person_name` | text | Name of the person |
| `member_number` | text | Member number |
| `part` | [ChangeGroup](#changegroup) | What changed |
| `changed_at` | timestamp | Time of the last change of this part |
| `changed_by_id` | UUID? | Account that made the change |
| `changed_by_name` | text | Name of that account, empty without one |
| `done_at` | timestamp? | When the notice was done, `null` while it is open |

### ChangeGroup

Which part of the entry changed ([ChangeNoticeOut](#changenoticeout)).

| Value | Meaning |
|---|---|
| `address` | Address |
| `contact` | A contact was added, changed or deleted |
| `sharing` | The sharing level of a contact |
| `consent` | A consent |
| `photo` | The own photo was uploaded or removed (#716) |

### FieldOut

A custom field of the card index (#716). Answer of the routes below `…/register/fields`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the field |
| `name` | text | Name, unique in the club (ignoring case) |
| `kind` | [FieldKind](#fieldkind) | Kind of the field |
| `choices` | list of text | The options of a `choice` field, empty for other kinds |
| `visibility` | [FieldVisibility](#fieldvisibility) | Who sees the values |
| `position` | number | Place in the list, the first is 0 |
| `usage` | number | Number of people with a value in this field |

### FieldIn

Body of `POST …/register/fields`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name, unique in the club |
| `kind` | [FieldKind](#fieldkind) | Kind of the field |
| `choices` | list of text | Options, required for `choice` and ignored for every other kind; default empty |
| `visibility` | [FieldVisibility](#fieldvisibility) | Default `lesen` |

### FieldPatch

Body of `PATCH …/register/fields/{field_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | New name |
| `kind` | [FieldKind](#fieldkind) | Only the stored kind is accepted, any other is refused with `422` |
| `choices` | list of text | New options of a `choice` field; an option that values still use cannot be removed (`409`) |
| `visibility` | [FieldVisibility](#fieldvisibility) | New visibility |

### FieldOrder

Body of `PUT …/register/fields/order`.

| Field | Type | Meaning |
|---|---|---|
| `ids` | list of UUID | Field ids in the new order; those not named follow in their old order |

### FieldValueOut

The value of one custom field for one person (#716). Element of `fields` in [RegisterPersonOut](#registerpersonout) and [OwnRegisterOut](#ownregisterout), answer of `PUT …/people/{person_id}/fields`.

| Field | Type | Meaning |
|---|---|---|
| `field_id` | UUID | Id of the field |
| `name` | text | Name of the field |
| `kind` | [FieldKind](#fieldkind) | Kind of the field |
| `choices` | list of text | The options of a `choice` field |
| `visibility` | [FieldVisibility](#fieldvisibility) | Who sees the values |
| `value` | text? | Stored notation: text as entered, numbers with a dot (`12.5`), dates as `YYYY-MM-DD`, yes/no as `1` or `0`, a choice by its name; `null` without a value |

### FieldValuesIn

Body of `PUT …/register/people/{person_id}/fields`.

| Field | Type | Meaning |
|---|---|---|
| `values` | object | New value by field id; `null` or empty text removes a value, fields left out stay. A number as number or text, yes/no as bool, `1`/`0` or `ja`/`nein` |

### FieldKind

Kind of a custom field ([FieldOut](#fieldout)).

| Value | Meaning |
|---|---|
| `text` | Text |
| `number` | Number |
| `date` | Date |
| `bool` | Yes/no |
| `choice` | Choice from `choices` |

### FieldVisibility

Who sees the values of a custom field ([FieldOut](#fieldout)).

| Value | Meaning |
|---|---|
| `lesen` | Everybody who may read the card index, and the person themselves in "My data" |
| `bearbeiten` | Only members with `mitglieder.bearbeiten` or `mitglieder.einrichten`; for everybody else the field does not exist, not even by its id (`404`) |

### PhotoOut

The photo a caller gets for a person (#716). Answer of `POST …/photo`, part of `RegisterPersonOut` and `OwnRegisterOut`.

| Field | Type | Meaning |
|---|---|---|
| `source` | text | `register` for the photo of the card index, `profile` for the profile picture of the linked login (applies when the person has no photo of their own) |
| `consent` | boolean | Whether the person consented to "Photo in Tutti" (`photo_tutti`); `false` is only seen by members with `mitglieder.bearbeiten` and by the person themselves |
| `version` | text | Changes with every new picture, for cache busting |

### HonourOut

An honour of the catalogue (#717). Answer of the routes below `…/register/honour-catalog`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the honour |
| `name` | text | Name, unique in the club (ignoring case) |
| `issuer` | [HonourIssuer](#honourissuer) | who awards it |
| `basis` | [HonourBasis](#honourbasis) | what the years count |
| `years` | number? | full years that must be reached, `null` without a rule |
| `function_value_id` | UUID? | function of a `function_years` rule, `null` for any function |
| `function_name` | text | name of that function, empty without one |
| `position` | number | place in the catalogue, the first is 0 |
| `archived` | boolean | an archived honour is no longer offered or computed |
| `usage` | number | number of people who hold the honour (planned or awarded) |

### HonourIn

Body of `POST …/register/honour-catalog`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | name, unique in the club |
| `issuer` | [HonourIssuer](#honourissuer) | default `verein` |
| `basis` | [HonourBasis](#honourbasis) | default `none` |
| `years` | number? | 1 to 100, required with a rule, not allowed without one (`422`) |
| `function_value_id` | UUID? | only with `function_years`: id of a function from `…/register/values` |

### HonourPatch

Body of `PATCH …/register/honour-catalog/{honour_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | new name |
| `issuer` | [HonourIssuer](#honourissuer) | new issuer |
| `basis` | [HonourBasis](#honourbasis) | new basis; `none` drops years and function |
| `years` | number | new years |
| `function_value_id` | UUID? | new function, `null` for any function |
| `archived` | boolean | archive or offer again |

### HonourOrder

Body of `PUT …/register/honour-catalog/order`.

| Field | Type | Meaning |
|---|---|---|
| `ids` | list of UUID | ids of the honours in the new order; honours not named follow in their old order |

### PersonHonourOut

An honour of a person (#717). Answer of the routes below `…/register/people/{person_id}/honours` and of `plan` and `award`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the entry |
| `honour_id` | UUID | id of the honour in the catalogue |
| `honour_name` | text | name of the honour |
| `issuer` | [HonourIssuer](#honourissuer) | who awards it |
| `state` | [HonourState](#honourstate) | `planned` or `awarded` |
| `year` | number? | year of the honour, the planned year when planned |
| `awarded_on` | date? | day of the award, only when awarded |
| `occasion` | text | where it was or will be handed over |
| `remark` | text | remark |
| `has_certificate` | boolean | whether a certificate is stored |
| `certificate_name` | text | file name of the certificate, empty without one |
| `created_at` | time | time of creation |

### PersonHonourIn

Body of `POST …/register/people/{person_id}/honours`.

| Field | Type | Meaning |
|---|---|---|
| `honour_id` | UUID | id of the honour in the catalogue |
| `state` | [HonourState](#honourstate) | `planned` or `awarded` |
| `year` | number? | year of the honour, required when `planned`, the year of the day when `awarded` and left out |
| `awarded_on` | date? | day of the award, required when `awarded`, not in the future (`422`) |
| `occasion` | text? | occasion, at most 200 characters |
| `remark` | text? | remark, at most 255 characters |

### PersonHonourPatch

Body of `PATCH …/register/people/{person_id}/honours/{honour_entry_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `state` | [HonourState](#honourstate) | from `planned` to `awarded` and back; the day goes when `planned` |
| `year` | number | year of the honour |
| `awarded_on` | date | day of the award |
| `occasion` | text | occasion |
| `remark` | text | remark |

### HonourDueListOut

What falls due in a year and what is planned for it (#717). Answer of `GET …/register/honours/due`.

| Field | Type | Meaning |
|---|---|---|
| `year` | number | the year |
| `cutoff` | date | day of reckoning, 31 December of the year |
| `due` | list of [HonourDueOut](#honourdueout) | people who reach an honour they neither hold nor have planned |
| `planned` | list of [HonourPlannedOut](#honourplannedout) | the honours planned for the year |

### HonourDueOut

A person who reaches an honour in the year (#717). Element of `due` in [HonourDueListOut](#honourduelistout).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | id of the person |
| `person_name` | text | name of the person |
| `member_number` | text | member number |
| `honour_id` | UUID | id of the honour |
| `honour_name` | text | name of the honour |
| `issuer` | [HonourIssuer](#honourissuer) | who awards it |
| `years` | number | full calendar years the basis counts on the day of reckoning |
| `years_exact` | number | the same time with one decimal: full years plus the tenths of the running one, cut |
| `since` | date? | first day the basis counts |
| `joined` | date? | first day of a status as a member (the entry) |

### HonourPlannedOut

An honour planned for the year (#717). Element of `planned` in [HonourDueListOut](#honourduelistout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the entry, for `unplan` |
| `person_id` | UUID | id of the person |
| `person_name` | text | name of the person |
| `member_number` | text | member number |
| `honour_id` | UUID | id of the honour |
| `honour_name` | text | name of the honour |
| `issuer` | [HonourIssuer](#honourissuer) | who awards it |
| `year` | number | the year it is planned for |
| `occasion` | text | occasion |

### HonourPairIn

A selected person with an honour (#717). Element of `items` in [HonourPlanIn](#honourplanin) and [HonourAwardIn](#honourawardin).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | id of the person |
| `honour_id` | UUID | id of the honour |

### HonourPlanIn

Body of `POST …/register/honours/plan`.

| Field | Type | Meaning |
|---|---|---|
| `year` | number | year of the honour, 1900 to 2200 |
| `items` | list of [HonourPairIn](#honourpairin) | the selection, 1 to 500 pairs without doubles |

### HonourAwardIn

Body of `POST …/register/honours/award`.

| Field | Type | Meaning |
|---|---|---|
| `year` | number | the year the list was made for |
| `items` | list of [HonourPairIn](#honourpairin) | the selection, 1 to 500 pairs without doubles |
| `awarded_on` | date | day of the award, not in the future (`422`) |
| `occasion` | text? | occasion, at most 200 characters |

### HonourUnplanIn

Body of `POST …/register/honours/unplan`.

| Field | Type | Meaning |
|---|---|---|
| `entry_ids` | list of UUID | ids of planned entries (`HonourPlannedOut.id`), 1 to 500 |

### HonourTopicIn

Body of `POST …/register/honours/topic`.

| Field | Type | Meaning |
|---|---|---|
| `year` | number? | the year, 1900 to 2200 (default: this year) |

### HonourTopicOut

Response of `POST …/register/honours/topic`.

| Field | Type | Meaning |
|---|---|---|
| `topic_id` | UUID | id of the topic in `/committee/topics` |
| `title` | text | `Ehrungen <year>`, in the language of the request |
| `confidential` | boolean | `true` when the member holds the right for confidential items; only then the text names the day of joining |

### HonourIssuer

Who awards an honour ([HonourOut](#honourout)).

| Value | Meaning |
|---|---|
| `verband` | the association |
| `verein` | the club |
| `kreis` | the district |

### HonourBasis

What the years of an honour count ([HonourOut](#honourout)).

| Value | Meaning |
|---|---|
| `active_years` | active years: status periods that count for honours |
| `member_years` | years of membership: all status periods of a member |
| `function_years` | function years: the periods of one function or of all functions |
| `none` | no rule, the honour never falls due and is only entered by hand |

### HonourState

State of an honour of a person ([PersonHonourOut](#personhonourout)).

| Value | Meaning |
|---|---|
| `planned` | planned for a year |
| `awarded` | awarded on a day |

### QualificationOut

A qualification of a person (#718). Answer of the routes below `…/register/people/{person_id}/qualifications`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the entry |
| `kind_value_id` | UUID | Entry of the value list `qualification` of the club |
| `name` | text | Name of that entry |
| `obtained_on` | date | Day it was earned, for the certificate of good conduct the day of inspection |
| `valid_to` | date? | Last day it counts, `null` when it never expires |
| `state` | [QualificationState](#qualificationstate) | Where it stands today |
| `days_left` | number? | Days until `valid_to`, negative when over, `null` without an end |
| `remark` | text | Remark |
| `has_proof` | boolean | Whether a proof is stored |
| `proof_name` | text | File name of the proof, empty without |
| `created_at` | time | Time of creation |

### QualificationRowOut

An entry of the overview of the club (`GET …/register/qualifications`): all fields of [QualificationOut](#qualificationout) plus the person.

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | Id of the person |
| `person_name` | text | Name of the person |
| `member_number` | text | Member number |

### QualificationIn

Body of `POST …/register/people/{person_id}/qualifications`.

| Field | Type | Meaning |
|---|---|---|
| `kind_value_id` | UUID | Id of an entry of the value list `qualification` (`GET …/register/values?kind=qualification`) |
| `obtained_on` | date | Day it was earned, not in the future (`422`) |
| `valid_to` | date? | Last day it counts, not before `obtained_on` (`422`) |
| `remark` | text? | Remark, at most 255 characters |

### QualificationPatch

Body of `PATCH …/register/people/{person_id}/qualifications/{entry_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `obtained_on` | date | Day it was earned |
| `valid_to` | date? | Last day it counts, `null` removes the end |
| `remark` | text | Remark |

### TeacherOut

The teacher data of a person (#718). Answer of the routes below `…/register/people/{person_id}/teacher`.

| Field | Type | Meaning |
|---|---|---|
| `exists` | boolean | `false` when nothing is stored for the person |
| `instruments` | text | Instruments taught, free text |
| `students` | number? | Number of students, `null` when not stated |
| `weekly_hours` | decimal as text? | Hours per week, `null` when not stated |
| `hourly_rate` | decimal as text? | Rate per hour in euros; `null` when not stated or when the member lacks `mitglieder.beitraege` |
| `hourly_rate_visible` | boolean | Whether the member may see and change the hourly rate |
| `remark` | text | Remark |

### TeacherPatch

Body of `PATCH …/register/people/{person_id}/teacher`; fields left out stay, `null` clears a number.

| Field | Type | Meaning |
|---|---|---|
| `instruments` | text | Instruments taught, at most 255 characters |
| `students` | number? | Number of students, 0 to 10000 |
| `weekly_hours` | decimal? | Hours per week, at most 168, two decimals |
| `hourly_rate` | decimal? | Rate per hour in euros, at most 9999.99, two decimals; only with `mitglieder.beitraege` (`403` without) |
| `remark` | text | Remark, at most 255 characters |

### FeeKindOut

A fee kind of the club (#719). Answer of the routes below `…/register/fee-kinds`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the kind |
| `name` | text | Name, unique in the club |
| `amount` | decimal as text | Euros per payment |
| `rhythm` | [FeeRhythm](#feerhythm) | Rhythm of the payment |
| `due_month` | number | Month it falls due (first month of the cycle), 1 to 12 |
| `due_day` | number | Day of that month, 1 to 28 |
| `suggest_max_age` | number? | Suggested up to this age, `null` for no suggestion |
| `suggest_status_id` | UUID? | Suggested for people with this status |
| `family` | boolean | One person pays for several |
| `archived` | boolean | Archived kinds cannot be assigned |
| `in_use` | number | How many fees of people use the kind |

### FeeKindIn

Body of `POST …/register/fee-kinds`.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | Name, 1 to 100 characters, unique in the club (`409`) |
| `amount` | decimal | Euros, 0 to 99999.99, two decimals |
| `rhythm` | [FeeRhythm](#feerhythm) | Default `yearly` |
| `due_month` | number | Default 1, 1 to 12 |
| `due_day` | number | Default 1, 1 to 28 |
| `suggest_max_age` | number? | 0 to 120 |
| `suggest_status_id` | UUID? | Status of the club |
| `family` | boolean | Default `false` |

### FeeKindPatch

Body of `PATCH …/register/fee-kinds/{fee_kind_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `name` | text | As in [FeeKindIn](#feekindin) |
| `amount` | decimal | As in [FeeKindIn](#feekindin) |
| `rhythm` | [FeeRhythm](#feerhythm) | Rhythm |
| `due_month` | number | 1 to 12 |
| `due_day` | number | 1 to 28 |
| `suggest_max_age` | number? | 0 to 120, `null` removes the suggestion |
| `suggest_status_id` | UUID? | `null` removes the suggestion |
| `family` | boolean | Family kind |
| `archived` | boolean | Archives the kind or brings it back |

### FeeRhythm

Rhythm of a fee kind ([FeeKindOut](#feekindout)).

| Value | Meaning |
|---|---|
| `yearly` | every year |
| `half_yearly` | every half year |
| `quarterly` | every quarter |
| `monthly` | every month |

### FeeSettingsOut

Settings of the fees (#719). Answer of the routes below `…/register/fee-settings`.

| Field | Type | Meaning |
|---|---|---|
| `creditor_id` | text | Creditor identifier for direct debits, empty when unset |
| `data_encryption_available` | boolean | `false` while `DATA_ENCRYPTION_KEY` is not set: IBANs can be neither stored nor changed |

### FeeSettingsPatch

Body of `PATCH …/register/fee-settings`.

| Field | Type | Meaning |
|---|---|---|
| `creditor_id` | text | Creditor identifier of the shape `DE98ZZZ09999999999`, at most 40 characters; empty removes it (`422` for a wrong shape) |

### PersonFeeOut

A fee of a person (#719). Answer of the routes below `…/register/people/{person_id}/fees`.

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | Id of the fee |
| `fee_kind_id` | UUID | Id of the fee kind |
| `fee_kind_name` | text | Name of the kind |
| `valid_from` | date | First day |
| `valid_to` | date? | Last day, `null` for no end |
| `amount` | decimal as text | Euros per payment: 0 when exempt, else `own_amount` or the amount of the kind |
| `own_amount` | decimal as text? | Own amount of this assignment, `null` for the kind's |
| `exempt` | boolean | Exempt |
| `payer_person_id` | UUID? | Who pays for a family kind |
| `payer_name` | text | Name of the payer, empty for none |
| `remark` | text | Remark |

### PersonFeeIn

Body of `POST …/register/people/{person_id}/fees`.

| Field | Type | Meaning |
|---|---|---|
| `fee_kind_id` | UUID | Fee kind of the club, not archived (`409`) |
| `valid_from` | date | First day |
| `valid_to` | date? | Last day, not before `valid_from` (`422`) |
| `amount` | decimal? | Own amount, 0 to 99999.99; `null` takes the kind's |
| `exempt` | boolean | Default `false` |
| `payer_person_id` | UUID? | Another person of the club who pays (`422` for the person itself) |
| `remark` | text? | Remark, at most 255 characters |

### PersonFeePatch

Body of `PATCH …/register/people/{person_id}/fees/{fee_id}`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `fee_kind_id` | UUID | Another kind |
| `valid_from` | date | First day |
| `valid_to` | date? | `null` removes the end |
| `amount` | decimal? | `null` takes the amount of the kind |
| `exempt` | boolean | Exempt |
| `payer_person_id` | UUID? | `null` removes the payer |
| `remark` | text | Remark, at most 255 characters |

### BankOut

The bank data of a person (#719), the IBAN only masked. Answer of the routes below `…/register/people/{person_id}/bank`.

| Field | Type | Meaning |
|---|---|---|
| `exists` | boolean | `false` when nothing is stored for the person |
| `data_encryption_available` | boolean | `false` while `DATA_ENCRYPTION_KEY` is not set |
| `payment_method` | [PaymentMethod](#paymentmethod) | Payment method, `transfer` without data |
| `has_iban` | boolean | Whether an IBAN is stored |
| `iban_hint` | text | Country and last four digits, for example `DE•• •••• 3000`, empty without an IBAN |
| `bic` | text | BIC, empty for none |
| `holder_name` | text | Name of the account holder |
| `holder_person_id` | UUID? | Person who is the account holder |
| `mandate_reference` | text? | Mandate reference |
| `mandate_date` | date? | Day it was signed |
| `mandate_first_used` | date? | First use |
| `mandate_last_used` | date? | Last use |
| `mandate_state` | [MandateState](#mandatestate) | State of the mandate |

### BankPatch

Body of `PATCH …/register/people/{person_id}/bank`; fields left out stay.

| Field | Type | Meaning |
|---|---|---|
| `payment_method` | [PaymentMethod](#paymentmethod) | Payment method |
| `iban` | text | New IBAN, checked and stored encrypted; empty leaves the stored one (`409` without `DATA_ENCRYPTION_KEY`, `422` for an invalid IBAN) |
| `clear_iban` | boolean | `true` removes the IBAN (`409` without `DATA_ENCRYPTION_KEY`) |
| `bic` | text | BIC, at most 20 characters |
| `holder_name` | text | Account holder, at most 100 characters |
| `holder_person_id` | UUID? | `null` removes it |
| `mandate_reference` | text | At most 35 characters, unique in the club (`409`); empty: made from the member number once a mandate day is set |
| `mandate_date` | date? | Day it was signed |
| `mandate_first_used` | date? | First use |
| `mandate_last_used` | date? | Last use |

### PaymentMethod

Payment method of a person ([BankOut](#bankout)).

| Value | Meaning |
|---|---|
| `direct_debit` | direct debit |
| `transfer` | bank transfer |
| `cash` | cash |

### MandateState

State of the direct debit mandate ([BankOut](#bankout)).

| Value | Meaning |
|---|---|
| `none` | no mandate |
| `active` | mandate present and usable |
| `expired` | not used for 36 months, a new mandate is needed |

### QualificationState

State of a qualification ([QualificationOut](#qualificationout)).

| Value | Meaning |
|---|---|
| `valid` | counts, the end lies more than 60 days away or is missing |
| `expiring` | ends soon: the end lies within the next 60 days |
| `expired` | over: the end lies before today |
| `superseded` | renewed: a later entry of the same qualification replaced it |

### RegisterChangesOut

Response of `GET /g/{slug}/register/sync` (#726).

| Field | Type | Meaning |
|---|---|---|
| `cursor` | text | Opaque cursor for the next call as `since`. The app stores it only once it has taken over the page |
| `has_more` | bool | Another page follows right away |
| `full` | bool | The page belongs to a full sync (the call had no cursor). After its last page (`has_more` false) the app deletes all people that the full sync did not name |
| `people` | list of [RegisterPersonOut](#registerpersonout) | New or changed people as whole master sheets, without `memo` and `access_link` (both `null`). Fields with visibility `bearbeiten` and photos of people who have not shared them only with `mitglieder.bearbeiten`. Values that depend on the day (`age`, `minor`, `main_status`, `current`, `active_years`) refer to the day of the answer |
| `deleted` | list of UUID | Ids of deleted people; the app removes them with everything it keeps locally for them |

### UpcomingOut

Response of `GET …/register/upcoming` (#727). A part the member may not see is empty or `0`.

| Field | Type | Meaning |
|---|---|---|
| `occasions` | list of [OccasionOut](#occasionout) | Birthdays (only with the consent "Geburtstag") and anniversaries of the next 14 days, by day |
| `honours_due` | number | People reaching an honour this year, not yet planned |
| `qualifications` | list of [QualificationRowOut](#qualificationrowout) | Proofs that end soon, soonest first, at most 8 |
| `mandates` | list of [MandateDueOut](#mandatedueout) | Mandates that expire soon; only with `mitglieder.beitraege`, else empty |
| `open_changes` | number | Open notices "Geänderte Daten"; only with `mitglieder.bearbeiten`, else `0` |
| `erasures_due` | number | People whose retention period is over; only with `mitglieder.einrichten`, else `0` |

### OccasionOut

A birthday or anniversary in [UpcomingOut](#upcomingout).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | Id of the person |
| `name` | text | Name of the person |
| `day` | date | Day of the occasion |
| `years` | number | Age turned (birthday) or full years of membership (anniversary) |
| `kind` | text | `birthday` or `anniversary` |

### MandateDueOut

A SEPA mandate that expires soon, in [UpcomingOut](#upcomingout).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | Id of the person |
| `name` | text | Name of the person |
| `expires_on` | date | Day the mandate expires |

### PrivacyOut

Response of `GET …/register/privacy` (#724).

| Field | Type | Meaning |
|---|---|---|
| `retention` | [RetentionOut](#retentionout) | retention periods of the club |
| `due` | list of [DuePersonOut](#duepersonout) | people whose period is over (erasure due) |

### RetentionIn

Body of `PUT …/register/privacy` (#960). All three values are replaced.

| Field | Type | Meaning |
|---|---|---|
| `left_months` | number | months after leaving, 1 to 240 |
| `deceased_months` | number? | months after death, 1 to 600, `null` or left out for never |
| `keep_chronicle` | boolean | whether name, number, honours and periods stay after an erasure, default `false` |

### RetentionOut

Retention periods in [PrivacyOut](#privacyout).

| Field | Type | Meaning |
|---|---|---|
| `left_months` | number | months after leaving until the data may be erased |
| `deceased_months` | number? | months after death until the data may be erased, `null` for never |
| `keep_chronicle` | boolean | whether name, number, honours and periods stay after an erasure |

### DuePersonOut

A person whose retention period is over, in [PrivacyOut](#privacyout).

| Field | Type | Meaning |
|---|---|---|
| `person_id` | UUID | id of the person |
| `name` | text | name of the person |
| `member_number` | text | member number |
| `status` | text | name of the leaving status |
| `left_on` | date | first day of that status |
| `due_on` | date | day the period ended |

### BankLogOut

Response of `GET …/register/bank-log` (#928): one page of the log, newest first. No entry holds a bank value.

| Field | Type | Meaning |
|---|---|---|
| `rows` | list of [BankAccessOut](#bankaccessout) | entries of this page |
| `page` | number | number of this page, from 1 |
| `pages` | number | number of pages |
| `total` | number | number of entries |

### BankAccessOut

One access to bank data in [BankLogOut](#banklogout).

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | id of the entry |
| `person_id` | UUID? | id of the person, `null` after the person was erased |
| `member_number` | text | member number of the person |
| `user_id` | UUID? | id of the user, `null` after the user was deleted |
| `user_name` | text | name of the user |
| `action` | text | `view`, `change`, `delete` or `information` (disclosure) |
| `at` | timestamp | when |

### LineupOut

Response of `GET …/register/lineup`: the lineup of the club on a day.

| Field | Type | Meaning |
|---|---|---|
| `on` | date | the day the numbers are for |
| `total` | number | sum of `total` over all instruments |
| `rows` | list of [LineupRowOut](#lineuprowout) | one row per instrument |

### LineupRowOut

The people playing one instrument in [LineupOut](#lineupout).

| Field | Type | Meaning |
|---|---|---|
| `instrument_id` | UUID | id of the instrument (entry of the value list) |
| `instrument_name` | text | name of the instrument |
| `total` | number | people with a running entry for the instrument |
| `main` | number | of those, people for whom it has the lowest rank |
| `without_login` | number | of those, people without a linked login |

### RegisterListOut

Response of `GET …/register/lists/{list_kind}` (#727): one list as a table of text, without bank data and memo.

| Field | Type | Meaning |
|---|---|---|
| `kind` | text | `address`, `phone`, `birthdays`, `anniversaries`, `areas` or `report` |
| `title` | text | Heading of the list |
| `columns` | list of text | Column headings |
| `rows` | list of lists of text | One list of text per row, as long as `columns` |
| `note` | text | What the list leaves out (missing consents, a cut), empty for nothing |
| `first` | date? | First day of the period, only for `birthdays` and `anniversaries`, else `null` |
| `last` | date? | Last day of the period |
| `on` | date? | Reference day of the filters |
