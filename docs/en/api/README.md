# Tutti API (version 1)

This documentation describes the JSON API at `/api/v1` on which the native apps (iOS, iPadOS, macOS in Swift, Android in Kotlin) are built. It is complete: Every endpoint is listed in [endpunkte.md](endpunkte.md), every data model in [modelle.md](modelle.md), and typical flows in [ablaeufe.md](ablaeufe.md). The authoritative source for generators is the OpenAPI schema [openapi-v1.json](../../api/openapi-v1.json), which is generated from the code. A test ensures that the schema and this documentation match the code.

| File | Contents |
|---|---|
| `README.md` | Basics: authentication, conventions, errors, permissions, versioning |
| [endpunkte.md](endpunkte.md) | All endpoints with permissions, parameters, responses, and errors |
| [modelle.md](modelle.md) | All fields of all request and response models and all enumerations |
| [ablaeufe.md](ablaeufe.md) | Flows for the app: add a server, sign in to the demo, getting started, offline sync, offline folder, import wizard, stock import, forScore sync, scan a QR code |
| [openapi-v1.json](../../api/openapi-v1.json) | Machine-readable schema (`make api-schema`) |

## Base address

`<BASE_URL>/api/v1`, where `BASE_URL` is the public address of the installation, for example `https://noten.example.org`. The paths in this documentation always begin with `/api/v1`.

The short name of a group (`slug`) can be changed (#830, feature `group_slug_redirects` in `GET /server`). For users with access to the group, an old short name answers with `302` (`GET`, `HEAD`) or `307` (other methods) to the same path with the new one. Clients follow redirects and then reload the group list (`GET /me`) to store the new short name.

If `OIDC_API_AUDIENCE` is not set on the server, the API is switched off and **every** route under `/api/v1` responds with `404`.

## Authentication

The app is its own public OIDC client at the identity provider (PocketID): authorization code flow with PKCE, for example via `ASWebAuthenticationSession`. The operator creates the client, see [Signing in to the API](../api-anmelden.md). Every call carries the access token:

```
Authorization: Bearer <access_token>
```

Tutti validates the token itself:

- Signature via the provider's keys (`jwks_uri` of the discovery); RS256, RS384, RS512, PS256, ES256, ES384, and EdDSA are permitted
- `iss` is `OIDC_API_ISSUER`, if empty the issuer `OIDC_ISSUER`; `aud` is `OIDC_API_AUDIENCE`
- `exp` has not passed (30 seconds tolerance), `sub` is present

The token's `groups` claim (depending on provider and the setting `OIDC_GROUPS_CLAIM` a different claim, for Entra e.g. `roles`) decides only two things: whether the user is app admin (`is_admin`, groups from `OIDC_ADMIN_GROUPS`) and whether they may sign in at all (`OIDC_REQUIRED_GROUPS`, otherwise `401`). **The provider does not assign memberships and roles in groups:** They live in the app: The group's board adds members on the web (Administration → Members, section “Logged in but not in the group”) and assigns their roles. The API has no endpoint for this. Groups in the token such as `tutti-<slug>` or `tutti-<slug>-editor` grant nothing. If the claim is missing from the token, the server queries the provider's userinfo endpoint with the same token and caches the response for one minute. If it is missing there too, the user counts as “in no group” (not app admin, rejected if `OIDC_REQUIRED_GROUPS` is set). If the email address or the name is missing from the token and the userinfo endpoint gives no answer either, the stored details of the user stay unchanged. A changed admin group takes effect at the latest when the token expires, with userinfo after one minute. This applies to requests with this token. In the browser and in the calendar subscription, what the last login in the browser gave counts: a token never grants the permission there. If it names the groups and no admin group is among them (an empty list as well), it takes the permission away there. If the claim is missing altogether, it stays there as it was. Permissions in a group that an owner changes take effect immediately.

**Demo installations:** With `DEMO_MODE`, `GET /api/v1/server` lists the value `demo` in `features`. The app then obtains a demo token without an identity provider via `GET /api/v1/demo/users` and `POST /api/v1/demo/token` (HS256, issuer `<BASE_URL>/demo`, audience `tutti-demo`, subject `demo:<key>`, 12 hours, no refresh) and sends it like any token as a bearer. All routes accept it only in demo mode, otherwise `401`, and likewise for a user that does not exist. The two demo endpoints respond with `404` without `DEMO_MODE`. See [Signing in to the demo](ablaeufe.md#signing-in-to-the-demo).

There are no cookies, no CSRF protection, and no separate passwords or tokens. A session cookie of the web interface never opens the API.

On the first call with a token, the server creates the user, as on the first login on the web.

Issuer, client ID, and audience differ per installation. The app reads them without signing in from `GET /api/v1/server` (see [Adding a server and signing in](ablaeufe.md#adding-a-server-and-signing-in)); none of these values is hard-coded in the app. Besides the demo endpoints (`/demo/users`, `/demo/token`, only with `DEMO_MODE`), this is the only endpoint without a token.

## Permissions

Within a group, **permissions** (for example `noten.schreiben`) decide. A group bundles them into roles, and the permissions of all of a member's roles add up. Every group has the default roles Member (`member`), Board (`board`), Committee (`committee`), Music librarian (`editor`), Inventory manager (`inventar`), Organization (`organisation`), Membership secretary (`mitglieder`), Treasurer (`kassier`), and Auditor (`kassenpruefer`), plus custom roles maintained by the group's owners. Which permissions the user has is shown in `GET /api/v1/me` (per group `permissions`, plus `role` as a summary and `is_admin`). The following table shows the default roles and the app admin.

| Level | Meaning |
|---|---|
| Member (`member`) | Reads everything in their group, writes comments, downloads their folder, checks off their own tasks in the Organization module (`organisation.eigene`) |
| Board (`board`) | Runs the group and may do everything: all permissions of the core (settings, members, roles) and of all modules |
| Committee (`committee`) | All permissions of all modules, including future ones (in `mitglieder` only `mitglieder.lesen`, in `buchhaltung` only `buchhaltung.auslagen`), but none of the core (`gruppe.*`): settings including group design, members, roles, "Instruments & parts", statistics, usage, and the signature lines of the loan terms answer `403` |
| Music librarian (`editor`) | All permissions of the modules `noten` and `import`: manage score sets, parts, setlists, imports, lend sheet music (`noten.ausleihen`), see history and purchase data |
| Inventory manager (`inventar`) | All permissions of the module `inventar` |
| Organization (`organisation`) | All permissions of the module `organisation`, plus `buchhaltung.budget` |
| Membership secretary (`mitglieder`) | All permissions of the module `mitglieder` except `mitglieder.beitraege` |
| Treasurer (`kassier`) | All permissions of the module `buchhaltung` except `buchhaltung.pruefen`, plus `mitglieder.lesen` and `mitglieder.beitraege` |
| Auditor (`kassenpruefer`) | `buchhaltung.lesen` and `buchhaltung.pruefen` |
| App admin (`is_admin`) | Holds **every permission in every group of the instance**, even without membership. In addition there is global functionality outside the API (create groups, instrument list) |

The permissions of the roles add up. The server derives the default roles from the catalog; a new module adds them in all groups. The value `role` in `GET /me` is only a summary (`editor` for the role music librarian, otherwise `member`); the `permissions` are what counts.

Every request under `/api/v1/g/{slug}/…` is checked against the user's membership in exactly this group. The following applies:

- Anyone who is not a member gets `404`. A group that does not exist for the user is indistinguishable from an unknown one. **Exception app admin:** They get through in every group of the instance (except in accounts in state `deletion`) with all permissions, even without membership. Without membership they have no instruments of their own, so folder and parts are empty for them.
- An object (score set, setlist, file …) of another group in a path of one's own group also results in `404`.
- If the role is insufficient, the server responds with `403`.
- If the group has switched off the module of the endpoint, the server responds with `404`, as if it did not exist. Which modules a group uses is shown in `GET /api/v1/me`.

## Modules

A group's functionality consists of modules that the music librarian switches on. `GET /api/v1/me` lists the switched-on modules per group (`modules[].key`). The app builds its navigation from this.

| Module (`key`) | Endpoints |
|---|---|
| Core | `/server`, `/me`, `/me/avatar`, `/ping`, `/links/{code}…` (short links, 404 without a module of that kind), `/labels/layouts`, `/accounts…`, `/g/{slug}/ping`, `/g/{slug}/loans…` (loans, 404 without a lending module), `/g/{slug}/accounting-status` (state of purchases in the accounting, 404 without the module of the kind), `/g/{slug}/permissions`, `/g/{slug}/roles…`, `/g/{slug}/members…` |
| `noten` | `/g/{slug}/scores…` (with labels `…/labels`, history `…/events`, and receipt `…/receipt`), `/g/{slug}/pieces/suggest`, `/g/{slug}/setlists…`, `/g/{slug}/folder…`, `/g/{slug}/stock-import`, `/g/{slug}/sync` |
| `import` | `/g/{slug}/imports…` |
| `inventar` | `/g/{slug}/inventory/items…` (items), `/g/{slug}/inventory/categories…` (areas and categories), `/g/{slug}/inventory/shares…` (shares with other groups of the account), `/g/{slug}/inventory/import…` (import from a workbook), `/g/{slug}/inventory/loans…` (issues, also `loans/batch` for several items at once), `/g/{slug}/inventory/maintenance…` (maintenance, repairs, inspections), `/g/{slug}/inventory/mine` (My equipment: the items issued to oneself). Permissions `inventar.lesen`, `inventar.schreiben`, `inventar.ausgeben`, `inventar.freigeben`, `inventar.eigene` (does not need `inventar.lesen`, off by default for the role Member; visible in `/g/{slug}/permissions` when the group has switched on the module) |
| `organisation` | `/g/{slug}/organisation…` (projects and events under `…/organisation/projects…`, work packages and tasks to follow). Permissions `organisation.lesen`, `organisation.schreiben`, `organisation.vorlagen`, `organisation.feedback` (evaluate feedback on projects, merge it and adopt it into templates, roles Organization and Board; whoever has `organisation.lesen` or is assigned in the project may note it, under `…/organisation/projects/{project_id}/feedback…` and `…/organisation/feedback…`), `organisation.schichten` (set up the shift plan and assign helpers, roles Organization and Board, under `…/organisation/projects/{project_id}/shift-plan…`, `…/shift-days…`, `…/shift-areas…`, `…/info-sheet…`, `…/info-sheets.pdf`, `…/shifts…`, `…/shift-assignments…`, and `…/shift-roles…`; reading needs only `organisation.lesen`), `organisation.helfer` (maintain contacts and see their phone, email, and note; also covers the helper directory and the requests to helpers under `…/organisation/helpers…`, `…/projects/{project_id}/requests…`, and `…/helper-requests…`, every route needs the permission even for reading; also changes the bring list under `…/projects/{project_id}/bring-list`, `…/bring-categories…`, and `…/bring-pledges…`, which can be read with `organisation.lesen`), `organisation.kasse` (set up cash registers, see all of them and reopen them, roles Organization and Board, under `…/organisation/projects/{project_id}/cash-registers`, `…/organisation/cash-registers…`, and `…/cash-choices`, also the drinks by consumption under `…/organisation/projects/{project_id}/drinks…`, `…/drink-articles…`, and `…/drink-deliveries…`; whoever is responsible for a register may count and confirm it too), `organisation.eigene` (does not need `organisation.lesen`); the role Member has `organisation.lesen` and `organisation.eigene` |
| `ausschuss` | `/g/{slug}/committee…` (module info, rubrics, templates, line-up, and meetings with an agenda, the statute and regulations below `…/committee/bylaws`, and the offline sync `GET /g/{slug}/committee/sync`). Permissions `ausschuss.lesen`, `ausschuss.satzung` (read the statute and regulations, also for "Member"), `ausschuss.schreiben`, `ausschuss.freigeben`, `ausschuss.vertraulich`, `ausschuss.vorlagen`, `ausschuss.eigene` (own tasks from meetings, also without the read permission; also for "Member"). No role of its own, the default role Committee and the board hold all of them |
| `mitglieder` | `/g/{slug}/register` (module info of the member records, offline sync of the card index `GET /g/{slug}/register/sync`, overview `…/register/upcoming`, lists of the board `…/register/lists/{list_kind}`) |
| `buchhaltung` | `/g/{slug}/accounting` (module info), `/g/{slug}/accounting/setup/…` (setup: settings, VAT status, chart of accounts, account groups, money accounts, cost centers, fiscal years, budget, recurring entries, bank rules, donation receipts), `/g/{slug}/accounting/overview` (start page: figures and what there is to do), `/g/{slug}/accounting/search` (search over entries, receipts and donations), `/g/{slug}/accounting/sync` (offline sync for the app of the treasurer) and `…/my-expenses/sync` (own claims), `/g/{slug}/accounting/reports/budget` (plan and actual), `…/reports/annual` (annual report) and `…/reports/spheres` (income and expenses by area), `/g/{slug}/accounting/entries` (entries), `/g/{slug}/accounting/money-accounts/{money_account_id}/ledger` (account ledger), `/g/{slug}/accounting/documents` (receipts), `/g/{slug}/accounting/bank`, `…/bank-transactions` and `…/bank-imports` (bank reconciliation, transactions, statements), `/g/{slug}/accounting/proposals` (proposals from purchases), `/g/{slug}/accounting/my-expenses` (own expense claims) and `…/my-expenses/drafts` (drafts of them), `/g/{slug}/accounting/expenses` and `…/expense-payments` (claims of the club, payment files), `/g/{slug}/accounting/donations`, `…/donors` and `…/donation-receipts` (donations, donors, donation receipts), `/g/{slug}/accounting/locking`, `…/integrity` and `…/audit-log` (locking, check, audit log), `/g/{slug}/accounting/audits` (audit by the auditors of the club). Runs in exactly one group of the account, the leading one (`PUT /accounts/{account_id}/modules/{key}/group`). Permissions `buchhaltung.lesen`, `buchhaltung.buchen`, `buchhaltung.festschreiben`, `buchhaltung.einrichten`, `buchhaltung.pruefen`, `buchhaltung.budget`, `buchhaltung.freigeben` (second approval of large expenses), `buchhaltung.auslagen` (own expenses, also without the read permission; in every default role) |
| Module of the field | `/g/{slug}/suggest/{field}` (suggestions, `field` = `<module>.<field>`) |

## Conventions

- **Format:** Requests and responses are JSON (`application/json`, UTF-8); files are uploaded as `multipart/form-data` and downloaded as binary data.
- **Names:** Fields in `snake_case`. Enumerations are lowercase strings (see [modelle.md](modelle.md)). A field or filter with an id ends in `_id` (`status_id`, `duplicate_of_id`), a list of ids in a request in `_ids` (`topic_ids`, `replaces_ids`, repeated as a filter like `pledge_ids`). `starts_on` and `ends_on` are beginning and end (of a period, an event, a filter), `valid_from` and `valid_to` say from when until when something applies. The place in an order is called `position`. Free text about an entry is called `note`, only in the card index of the members `remark`. The search term is called `q` (#1275, #1285). Named differently are a reference day, as it is no period (`on` in the card index of the members, `day` for statutes and printing, `cutoff` for elections and honours), and two names for several ids: `id` for the chosen items in `GET /g/{slug}/inventory/export` (can be repeated) and `retired` in the response to retiring items after a stocktake.
- **IDs:** UUIDs as strings (`3fa85f64-5717-4562-b3fc-2c963f66afa6`).
- **Times:** A moment (`…_at`) is a `date-time` in ISO 8601 with time zone (UTC), a day (`…_on`) a `date` as `YYYY-MM-DD`, a time of day (`…_time`) text `HH:MM` with two digits each and without seconds, in the local time of the club.
- **Amounts and other decimal numbers:** always text with a point (`"12.50"`), in requests as in answers, since #1275 without exception: shares, millimeters, years and the values of the charts too. A JSON number in an answer is always whole. The server refuses a JSON number (`12.5`) with `422`, it would pass through floating point on the way.
- **Year of a day:** The server takes a newly entered day from 1900-01-01 to 100 years from today, otherwise it is `422` at the field (`0026` instead of `2026`). Fields for events that may be long ago (birthday, periods and honours of a member, meetings and elections, terms of office, bylaws, purchase date) take days from the year 1000. Which rule applies is part of the description of the field in [openapi-v1.json](../../api/openapi-v1.json). A day the object holds already may come back unchanged, and filters of lists do not know the limit.
- **Fixed values and limits:** [openapi-v1.json](../../api/openapi-v1.json) names what the server takes for each input (#1233): fields with fixed values as `enum`, texts with `maxLength`, lists with `maxItems`, numbers with `maximum`. The server counts texts without the spaces around them. More is `422` at the field, unless the object has the value already and it comes back unchanged. Where the values differ between clubs (units, kinds of inspection, own fields) it stays a text and the description names the list. Where a field of an answer has fixed values but is only text in the schema, the description names them. **Enumerations may grow with every release**, those with `enum` too and also within v1: The app needs a fallback for each of them and shows an unknown value as text instead of discarding the whole answer.
- **Durations:** always whole seconds (`duration_seconds`), at most 59999 (999:59 minutes).
- **Empty values:** In an answer all fields are always there (`required` in the schema, #1275). Only models an app also sends (e.g. the parts of a project template) keep their defaults in the schema. A value that is not present is `null`, never an empty text. In requests, empty texts or texts consisting only of spaces count as `null`.
- **Changing (`PATCH`):** A field left out stays, `null` empties it. A field that always has a value (without `null` in the schema) may be left out, `null` and an empty text are `422` there.
- **Unknown fields:** A request with a field the server does not know is `422` and changes nothing. In answers, however, the app must ignore unknown fields (see [Versioning](#versioning)). A query parameter the server does not know is passed over without an error: A misspelled filter returns the unfiltered list.
- **Texts:** Leading and trailing spaces are removed from texts. Messages from the server are meant for humans and arrive in the language of the request (see [Language](#language)); the app displays them but does not interpret them. The status code is what counts.
- **Sorting:** Lists state their order at the endpoint. Where texts are sorted, German collation applies (umlauts like their base letters).
- **Pages:** Lists that grow over the years come in pages, always in the same form: `items` (the entries), `total` (number of all matches), `page` and `per_page`. The request names `page` (from 1, default 1) and `per_page` (1 to 200, default 50), other values are `422`. A page beyond the last has empty `items`, so the app reads until `page × per_page` is at least `total`. The endpoint then says "Pages". Lists bounded by one object or by the setup of the club (parts of a set, rubrics, roles) arrive in full as a plain list. `GET /g/{slug}/accounting/audits` has no pages either: it only holds one entry per financial year and audit. The offline syncs go on with `since` and `cursor` instead.
- **Caching:** PDFs arrive with `Cache-Control: private, no-cache`, profile pictures and the personal lists without offline sync (`GET …/mine/tasks`, `…/mine/blocks`, `…/organisation/mine`, `…/committee/mine/tasks`, `…/committee/mine/signatures`, `…/inventory/mine`) with `ETag` (a conditional request with `If-None-Match` yields `304`).
- **Sizes:** An upload may be at most `MAX_UPLOAD_MB` (default 100) in size; only for the account import an app admin may send up to 4 GB. Larger requests are aborted by the server on receipt with `413`.
- **Rate limiting:** The server limits the API per user, default 1200 requests per minute. Above that it responds with `429`; `Retry-After` gives the seconds until the next attempt (see [Errors](#errors)). Operators switch the limits off with `RATE_LIMITS_ENABLED` or change them with `RATE_LIMITS`, see [Configuration](../konfiguration.md).

## Language

The interface and the API speak German (`de`) and English (`en`). Which languages the server offers and which it uses when the request expresses no preference is given in `languages` and `default_language` of [`GET /server`](endpunkte.md#get-apiv1server) (`DEFAULT_LANGUAGE`).

- **Request:** `Accept-Language` determines the language (`de` or `en`, also with weighting such as `en;q=0.8`). If the header is missing or names only other languages, `default_language` applies. The cookie `tutti_language` and the language stored at the user (`language` in `GET /me`, changeable with `PATCH /me`) apply only to the web interface; the API ignores them.
- **Response:** Every response carries `Content-Language` with the chosen language and `Vary: Accept-Language`.
- **Translated:** Error messages (`message`, `error`) and displayed labels (`label`, `kind_label`, `description`, and similar fields). Keys, `code` values (e.g. `quota_exceeded`), and enumeration values are the same in every language.
- **Not translated:** Stored data such as names, titles, notes, and defaults such as role names stay as they were created.

## Writing without duplicates

If an answer gets lost without reception, the app does not know whether the server saved its change. With the header `Idempotency-Key` it may send every writing request (`POST`, `PUT`, `PATCH`, `DELETE`) again, the server carries it out only once (#1061, feature `idempotency_keys` in `GET /server`).

- **Key:** The app creates its own random value for each change (ideally a UUID, at most 128 printable ASCII characters) and stores it with the request before sending. When repeating, it sends the same key with the same request. The header is optional, without it everything stays as before.
- **Repetition:** If the first request succeeded, its answer comes once more, with the same status and `Idempotency-Replayed: true`. The server changes nothing any more. The answer shows the state of that time.
- **Duration:** The server remembers the key for 7 days, per user. After that the request counts as new.
- **Refused:** After an answer with `4xx` the key is free again, nothing was saved. The app may send the corrected request with the same or a new key.
- **After `5xx` or without an answer:** Repeat the same request with the same key.
- **Rights:** Whoever has left the group in the meantime gets `404` instead of the stored answer. Single permissions are not checked again when repeating: the answer went to the same user before, and nothing is carried out.

| Status | `code` | Meaning and what the app does |
|---|---|---|
| `409` | `request_in_progress` | The first request is still running. Wait `Retry-After` seconds and repeat |
| `409` | `request_already_done` | The request arrived, its answer is no longer available (the server was stopped in between, or it was a file or larger than 1 MB). Do not repeat, reload the state |
| `422` | `idempotency_key_reused` | The key belongs to another request (method, address or content differ). A mistake of the app |
| `422` | `idempotency_key_invalid` | Empty or overlong key, or characters other than printable ASCII |

The `client_id` fields of single endpoints (expense claims, cash register, feedback) stay valid, both work together.

## Errors

Every error (status 400 and above) arrives as JSON in the same form ([ErrorOut](modelle.md#errorout), #1111):

```json
{"detail": {"code": "already_exists", "message": "Diese Archivnummer ist in der Gruppe schon vergeben.", "errors": []}}
```

- **`code`:** What the app acts on. It treats an unknown code like the status; new ones can be added.
- **`message`:** Text to display, in the language of the request. What the format check refuses (wrong type, missing field) is described in English in `errors`; the app better shows a text of its own at the field.
- **`errors`:** The refused fields of the request as a list of `field` and `message`, empty when it is about no single field. `field` is the name of the field or parameter, inside lists and objects the path to it (`entries.2.title`). If the body itself is a list, the path starts with the place (`1.url`):

```json
{"detail": {"code": "invalid", "message": "Die Eingabe ist ungültig.", "errors": [{"field": "title", "message": "Field required"}]}}
```

Some codes bring further keys in `detail`; they are listed below and at the endpoint. Input that does not fit is always `422`. When the state and not the request stands in the way, it is always `409` with one of these codes, or with `conflict` when there is nothing for the app to tell apart:

| `code` | Status | Meaning |
|---|---|---|
| `version_conflict` | 409 | Somebody changed the object since it was read. Load it again, merge both versions, send again. The agenda item also returns `current` (state on the server) and `submitted` (fields sent) |
| `already_exists` | 409 | Name, number, or link is taken already, the same file is there already |
| `possible_duplicate` | 409 | There is a person with the same name and date of birth already. `duplicates` lists the hits (`id`, `member_number`, `name`), `confirm_duplicate` creates it anyway |
| `already_done` | 409 | The step was taken already (posted, reversed, signed, confirmed). `404` when confirming an import, its job no longer exists then |
| `already_lent` | 409 | The item or score set is issued, take it back first |
| `reserved` | 409 | A project reserved the object in this period |
| `in_use` | 409 | Something else depends on it (last type, account with entries, assigned role). Archive it or detach that first |
| `archived` | 409 | The chosen entry is archived |
| `closed` | 409 | Closed and no longer changeable (played setlist, minutes, fiscal year, locked entry, locked account, fee run, part request that was dealt with) |
| `managed` | 409 | Managed by Tutti itself: a standard role or a membership from the member register |
| `last_owner` | 409 | The group or account needs at least one owner |
| `running` | 409 | An import, export, or stock count is still running. Try again later |
| `failed` | 409 | The import failed, its `error` says why. Do not repeat, upload the file again |
| `limit_reached` | 409 | A fixed upper limit is reached |
| `quota_exceeded` | 409 | The quota of the account is full: `metric` (e.g. `storage`), `limit`, `used`. Only freeing up space or a larger quota helps |
| `open_loans` | 409 | The member still has loans: `total`, `phrase`. `confirm` removes them anyway |
| `nothing_open` | 409 | The person has nothing on loan |
| `nothing_to_download` | 409 | The folder has no part for this member, none of the chosen part requests has a PDF, or the fee run has no file for the bank |
| `terms_changed` | 409 | The loan terms changed since they were read |
| `too_many_reports` | 409 | Too many open reports of the member or photos about this item |
| `client_id_taken` | 409 | The `client_id` belongs to another entry |
| `ambiguous` | 409 | Several partner groups have an item with this number |
| `no_year` | 409 | The accounting has no fiscal year yet |
| `module_off` | 409 | No group of the club has the module it needs |
| `data_locked` | 409 | The server lacks `DATA_ENCRYPTION_KEY`, bank data is locked |
| `creditor_id_changed` | 409 | The creditor identifier changed since the last collection with one of the mandates. `confirm_creditor_id` closes the fee run anyway |
| `collection_ahead` | 409 | The day of the debit is still ahead. `confirm_refused` writes the returned debit down anyway, when the bank refused it |
| `collection_due` | 409 | The day of the debit has come. `confirm_not_collected` takes the fee run back anyway, when the bank collected nothing |
| `file_damaged` | 409 | A stored file is missing or was changed |
| `mail_not_configured` | 409 | The server sends no email |
| `request_in_progress` | 409 | The same request is still running, see `Idempotency-Key` |
| `request_already_done` | 409 | The same request was carried out already, its answer cannot be repeated |
| `idempotency_key_reused` | 422 | The key belongs to another request |
| `idempotency_key_invalid` | 422 | The key has a form that is not allowed |
| `cursor_expired` | 410 | The cursor of a sync is too old or unknown, rights or instruments changed, or a server update added a field. Sync in full |

Without a code of its own, an error carries the one of the status: `unauthorized` (401), `forbidden` (403), `not_found` (404), `method_not_allowed` (405), `conflict` (409), `gone` (410), `too_large` (413), `range_not_satisfiable` (416), `invalid` (422), `too_many_requests` (429), `server_error` (500), `upstream_failed` (502), `unavailable` (503), otherwise `error`.

| Status | Meaning |
|---|---|
| `401` | No token, or an invalid, expired, or wrongly addressed token. The response carries `WWW-Authenticate: Bearer`. The app obtains a new token and repeats the call once |
| `403` | The role in the group is insufficient (for example Member on a music librarian route), or one may not delete someone else's object |
| `404` | Does not exist **or** may not be seen (other group, other object, switched-off module, switched-off API) |
| `409` | The state does not allow this, `code` says why (table above) |
| `410` | Only the syncs: The cursor is no longer valid (`cursor_expired`): it is too old, unknown or of another member, the own rights or instruments changed, or a server update added a field that is needed for all entries. The app then syncs in full |
| `413` | The request is larger than `MAX_UPLOAD_MB` (account import by an app admin: 4 GB) |
| `422` | The input is invalid: wrong type, missing field, a value against a rule, an unreadable file, or a character that cannot be stored (NUL) |
| `429` | Too many requests in a short time (default 1200 per minute and user, uploads 300 per hour, short links `/links/…` 120 per minute, labels, loan slips with return receipts, and inventory export 30 per minute each, reports of damage or loss 10 per day, committee PDFs 30 per minute, sending to the committee 10 per hour). `Retry-After` gives the seconds until the next attempt. The app waits that long and then retries; other downloads are never limited |
| `503` | Every route with a bearer token: The server needs the identity provider to validate the token and cannot reach it right now (the token's key is unknown or older than 24 hours, or the groups are only in the userinfo endpoint and it is unreachable or overloaded). `message` is “Der Anmeldedienst ist gerade nicht erreichbar. Bitte versuche es gleich noch einmal.”, and the header `Retry-After: 30` gives the seconds until the next attempt. The token is not invalid: The app **does not discard it**, does not sign out, and does not obtain a new one, but waits `Retry-After` and repeats the call with the same token. Previously these cases returned `401` “Token ungültig.”; `401` still means that the token really is not valid. Every route: The server's database is briefly unreachable or read-only, for example while it fails over to a replica. `message` is “Die Datenbank ist gerade nicht erreichbar. Bitte in ein paar Sekunden noch einmal versuchen.”, `Retry-After: 5`. The server has then already retried read calls (`GET`, `HEAD`) once itself. A write call may have been saved before the abort: With an `Idempotency-Key` the app simply repeats it (see [Writing without duplicates](#writing-without-duplicates)). Without a key it rereads the state (or sends the change only if sending it twice does no harm) before repeating it |

`5xx` means the server has a problem. The app tries again later but changes nothing about its state.

## Schema for generated clients

[`openapi-v1.json`](../../api/openapi-v1.json) is made for generating the client of an app from it:

- **Names:** `operationId` is `<area>_<function>` (`noten_get_setlist_detail`), unique and part of the contract. The generator turns it into the name of the method. Uploaded forms are named after their method with `_form`.
- **Files** are listed with their media type and `format: binary`, uploads of any type as `*/*` (the type is in `Content-Type`). Where there is a `206`, the route accepts `Range`, where there is a `304`, `If-None-Match`.
- **Fixed values** (status, kind, result) are enumerations. Values can be added within `v1`, see "Versioning": the client needs an "unknown" case for every enumeration and must not fail on a new value.
- **Descriptions** say after `Errors:` when a route refuses.
- `security: []` marks the routes that work without a token (`/server`, `/demo/*`).
- `Accept-Language` applies to every route and is therefore not listed for each one.

## Versioning

The path carries the version (`/api/v1`). **Within a version only extensions are added**: new endpoints, new optional request fields, new fields in responses, new values in enumerations. The app must therefore ignore unknown fields in responses and tolerate unknown enumeration values.

Anything that breaks existing clients (removing or renaming a field, changing a type, a new required parameter, a changed meaning) gets a new path `/api/v2`. `v1` then remains in place for a transition period.

**Frozen since 2026-12-25 (#1207), first published with the next release after that.** Before, the alpha phase also changed what already existed; those changes are listed as "Breaking change" in [endpunkte.md](endpunkte.md). A test compares the schema with the frozen one ([`openapi-v1-released.json`](../../api/openapi-v1-released.json), without descriptions; `make api-freeze` renews it before every release) and fails when a change breaks an installed app:

- a route, a parameter, a field, a value of an enum (also in responses), a media type or a success response is removed
- a type, a model name, an `operationId` or a default value changes
- something becomes required, or a limit of the input becomes tighter
- a field of a response can newly be missing or `null`
- signing in changes, or an error contains less than before

The test does not detect what is not in the schema: a changed meaning, another `code` of an error, headers such as `Retry-After` and `ETag`. The rule applies to them all the same.

**Preliminary routes.** New routes can be published before they are frozen. Until then they may change even within `v1`; [endpunkte.md](endpunkte.md) marks them as "Preliminary". At the moment these are the missing parts (#1467): `GET /api/v1/g/{slug}/part-requests`, `POST /api/v1/g/{slug}/part-requests`, `POST /api/v1/g/{slug}/part-requests/status`, `GET /api/v1/g/{slug}/part-requests/print.pdf`, `DELETE /api/v1/g/{slug}/part-requests/{request_id}`, `GET /api/v1/g/{slug}/part-requests/mine`, `POST /api/v1/g/{slug}/part-requests/mine`, `DELETE /api/v1/g/{slug}/part-requests/mine/{request_id}`.

## Maintaining this documentation

Whoever changes the API changes in the same step:

1. Code and `make api-schema` (generates `openapi-v1.json`), then `uv run pytest -q tests/test_api_contract.py`: does the change break an installed app?
2. [endpunkte.md](endpunkte.md): each endpoint as a section `### METHODE /pfad`
3. [modelle.md](modelle.md): each model as a section with all fields
4. [ablaeufe.md](ablaeufe.md), if a flow changes

The test `tests/test_api_docs.py` fails if an endpoint, a model, or a field is missing from the documentation.
