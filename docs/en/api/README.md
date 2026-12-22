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

The token's `groups` claim (depending on provider and the setting `OIDC_GROUPS_CLAIM` a different claim, for Entra e.g. `roles`) decides only two things: whether the user is app admin (`is_admin`, groups from `OIDC_ADMIN_GROUPS`) and whether they may sign in at all (`OIDC_REQUIRED_GROUPS`, otherwise `401`). **The provider does not assign memberships and roles in groups:** They live in the app: The group's board adds members on the web (Administration → Members, section “Logged in but not in the group”) and assigns their roles. The API has no endpoint for this. Groups in the token such as `tutti-<slug>` or `tutti-<slug>-editor` grant nothing. If the claim is missing from the token, the server queries the provider's userinfo endpoint with the same token and caches the response for one minute. If it is missing there too, the user counts as “in no group” (not app admin, rejected if `OIDC_REQUIRED_GROUPS` is set). A changed admin group takes effect at the latest when the token expires, with userinfo after one minute. Permissions in a group that an owner changes take effect immediately.

**Demo installations:** With `DEMO_MODE`, `GET /api/v1/server` lists the value `demo` in `features`. The app then obtains a demo token without an identity provider via `GET /api/v1/demo/users` and `POST /api/v1/demo/token` (HS256, issuer `<BASE_URL>/demo`, audience `tutti-demo`, subject `demo:<key>`, 12 hours, no refresh) and sends it like any token as a bearer. All routes accept it only in demo mode, otherwise `401`, and likewise for a user that does not exist. The two demo endpoints respond with `404` without `DEMO_MODE`. See [Signing in to the demo](ablaeufe.md#signing-in-to-the-demo).

There are no cookies, no CSRF protection, and no separate passwords or tokens. A session cookie of the web interface never opens the API.

On the first call with a token, the server creates the user, as on the first login on the web.

Issuer, client ID, and audience differ per installation. The app reads them without signing in from `GET /api/v1/server` (see [Adding a server and signing in](ablaeufe.md#adding-a-server-and-signing-in)); none of these values is hard-coded in the app. Besides the demo endpoints (`/demo/users`, `/demo/token`, only with `DEMO_MODE`), this is the only endpoint without a token.

## Permissions

Within a group, **permissions** (for example `noten.schreiben`) decide. A group bundles them into roles, and the permissions of all of a member's roles add up. Every group has the default roles Member (`member`), Board (`board`), Committee (`committee`), Music librarian (`editor`), Inventory manager (`inventar`), and Organization (`organisation`), plus custom roles maintained by the group's owners. Which permissions the user has is shown in `GET /api/v1/me` (per group `permissions`, plus `role` as a summary and `is_admin`). The following table shows the default roles and the app admin.

| Level | Meaning |
|---|---|
| Member (`member`) | Reads everything in their group, writes comments, downloads their folder, checks off their own tasks in the Organization module (`organisation.eigene`) |
| Board (`board`) | Runs the group and may do everything: all permissions of the core (settings, members, roles) and of all modules |
| Committee (`committee`) | All permissions of all modules, including future ones (in `mitglieder` only `mitglieder.lesen`), but none of the core (`gruppe.*`): settings including group design, members, roles, "Instruments & parts", statistics, usage, and the signature lines of the loan terms answer `403` |
| Music librarian (`editor`) | All permissions of the modules `noten` and `import`: manage score sets, parts, setlists, imports, lend sheet music (`noten.ausleihen`), see history and purchase data |
| Inventory manager (`inventar`) | All permissions of the module `inventar` |
| Organization (`organisation`) | All permissions of the module `organisation` |
| Membership secretary (`mitglieder`) | All permissions of the module `mitglieder` except `mitglieder.beitraege` |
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
| Core | `/server`, `/me`, `/me/avatar`, `/ping`, `/links/{code}…` (short links, 404 without a module of that kind), `/labels/layouts`, `/accounts…`, `/g/{slug}/ping`, `/g/{slug}/loans…` (loans, 404 without a lending module), `/g/{slug}/permissions`, `/g/{slug}/roles…`, `/g/{slug}/members…` |
| `noten` | `/g/{slug}/scores…` (with labels `…/labels`, history `…/events`, and receipt `…/receipt`), `/g/{slug}/pieces/suggest`, `/g/{slug}/setlists…`, `/g/{slug}/folder…`, `/g/{slug}/stock-import`, `/g/{slug}/changes` |
| `import` | `/g/{slug}/imports…` |
| `inventar` | `/g/{slug}/inventory/items…` (items), `/g/{slug}/inventory/categories…` (areas and categories), `/g/{slug}/inventory/shares…` (shares with other groups of the account), `/g/{slug}/inventory/import…` (import from a workbook), `/g/{slug}/inventory/loans…` (issues, also `loans/batch` for several items at once), `/g/{slug}/inventory/maintenance…` (maintenance, repairs, inspections), `/g/{slug}/inventory/mine` (My equipment: the items issued to oneself). Permissions `inventar.lesen`, `inventar.schreiben`, `inventar.ausgeben`, `inventar.freigeben`, `inventar.eigene` (does not need `inventar.lesen`, off by default for the role Member; visible in `/g/{slug}/permissions` when the group has switched on the module) |
| `organisation` | `/g/{slug}/organisation…` (projects and events under `…/organisation/projects…`, work packages and tasks to follow). Permissions `organisation.lesen`, `organisation.schreiben`, `organisation.vorlagen`, `organisation.feedback` (evaluate feedback on projects, merge it and adopt it into templates, roles Organization and Board; whoever has `organisation.lesen` or is assigned in the project may note it, under `…/organisation/projects/{project_id}/feedback…` and `…/organisation/feedback…`), `organisation.schichten` (set up the shift plan and assign helpers, roles Organization and Board, under `…/organisation/projects/{project_id}/shift-plan…`, `…/shift-days…`, `…/shift-areas…`, `…/info-sheet…`, `…/info-sheets.pdf`, `…/shifts…`, `…/shift-assignments…`, and `…/shift-roles…`; reading needs only `organisation.lesen`), `organisation.helfer` (maintain contacts and see their phone, email, and note; also covers the helper directory and the requests to helpers under `…/organisation/helpers…`, `…/projects/{project_id}/requests…`, and `…/helper-requests…`, every route needs the permission even for reading; also changes the bring list under `…/projects/{project_id}/bring-list`, `…/bring-categories…`, and `…/bring-pledges…`, which can be read with `organisation.lesen`), `organisation.eigene` (does not need `organisation.lesen`); the role Member has `organisation.lesen` and `organisation.eigene` |
| `ausschuss` | `/g/{slug}/committee…` (module info, rubrics, templates, line-up, and meetings with an agenda, the statute and regulations below `…/committee/bylaws`, and the offline sync `GET /g/{slug}/committee/sync`). Permissions `ausschuss.lesen`, `ausschuss.satzung` (read the statute and regulations, also for "Member"), `ausschuss.schreiben`, `ausschuss.freigeben`, `ausschuss.vertraulich`, `ausschuss.vorlagen`, `ausschuss.eigene` (own tasks from meetings, also without the read permission; also for "Member"). No role of its own, the default role Committee and the board hold all of them |
| `mitglieder` | `/g/{slug}/register` (module info of the member records, offline sync of the card index `GET /g/{slug}/register/sync`, overview `…/register/upcoming`, lists of the board `…/register/lists/{list_kind}`) |
| Module of the field | `/g/{slug}/suggest/{field}` (suggestions, `field` = `<module>.<field>`) |

## Conventions

- **Format:** Requests and responses are JSON (`application/json`, UTF-8); files are uploaded as `multipart/form-data` and downloaded as binary data.
- **Names:** Fields in `snake_case`. Enumerations are lowercase strings (see [modelle.md](modelle.md)).
- **IDs:** UUIDs as strings (`3fa85f64-5717-4562-b3fc-2c963f66afa6`).
- **Times:** `date-time` per ISO 8601 with time zone (UTC), `date` as `YYYY-MM-DD`.
- **Durations:** always whole seconds (`duration_seconds`).
- **Empty values:** A value that is not present is `null`, never an empty text. In requests, empty texts or texts consisting only of spaces become `null`.
- **Texts:** Leading and trailing spaces are removed from texts. Messages from the server are meant for humans and arrive in the language of the request (see [Language](#language)); the app displays them but does not interpret them. The status code is what counts.
- **Sorting:** Lists state their order at the endpoint. Where texts are sorted, German collation applies (umlauts like their base letters).
- **Pages:** Only the score set list is paginated (`page`, `per_page`); all other lists arrive in full.
- **Caching:** PDFs arrive with `Cache-Control: private, no-cache`, profile pictures with `ETag` (a conditional request with `If-None-Match` yields `304`).
- **Sizes:** An upload may be at most `MAX_UPLOAD_MB` (default 100) in size. Larger requests are aborted by the server on receipt with `413`.
- **Rate limiting:** The server limits the API per user, default 1200 requests per minute. Above that it responds with `429`; `Retry-After` gives the seconds until the next attempt (see [Errors](#errors)). Operators switch the limits off with `RATE_LIMITS_ENABLED` or change them with `RATE_LIMITS`, see [Configuration](../konfiguration.md).

## Language

The interface and the API speak German (`de`) and English (`en`). Which languages the server offers and which it uses when the request expresses no preference is given in `languages` and `default_language` of [`GET /server`](endpunkte.md#get-apiv1server) (`DEFAULT_LANGUAGE`).

- **Request:** `Accept-Language` determines the language (`de` or `en`, also with weighting such as `en;q=0.8`). If the header is missing or names only other languages, `default_language` applies. The cookie `tutti_language` and the language stored at the user (`language` in `GET /me`, changeable with `PATCH /me`) apply only to the web interface; the API ignores them.
- **Response:** Every response carries `Content-Language` with the chosen language and `Vary: Accept-Language`.
- **Translated:** Error messages (`detail`, `message`, `error`) and displayed labels (`label`, `kind_label`, `description`, and similar fields). Keys, `code` values (e.g. `quota_exceeded`), and enumeration values are the same in every language.
- **Not translated:** Stored data such as names, titles, notes, and defaults such as role names stay as they were created.

## Errors

Errors always arrive as JSON, with the appropriate status code:

```json
{"detail": "Diese Archivnummer ist in der Gruppe schon vergeben."}
```

For `422` (invalid input, such as a missing required field or a wrong type), `detail` is a list with `loc` (location of the error), `msg`, and `type`:

```json
{"detail": [{"loc": ["body", "title"], "msg": "Field required", "type": "missing"}]}
```

Individual endpoints (inventory) also reject a value that the service checks with `422`; then `detail` is a text to display (in the language of the request) instead of the list. The app therefore checks the type of `detail`.

| Status | Meaning |
|---|---|
| `400` | The input is invalid in substance (not a valid PDF, invalid assignment, unreadable file). `detail` gives the reason |
| `401` | No token, or an invalid, expired, or wrongly addressed token. The response carries `WWW-Authenticate: Bearer`. The app obtains a new token and repeats the call once |
| `403` | The role in the group is insufficient (for example Member on a music librarian route), or one may not delete someone else's object |
| `404` | Does not exist **or** may not be seen (other group, other object, switched-off module, switched-off API) |
| `409` | The state does not allow this (played setlist, score set is on a setlist, archive number taken, import is running or not finished, no parts for the folder, role already assigned, last owner, running export) or the account's quota is full. Then `detail` is an object instead of a text: `{"code": "quota_exceeded", "metric": "storage", "limit": 1000, "used": 1000, "message": "…"}`. The app displays `message` and recognizes from `code` that only freeing up space or a larger quota helps. Further codes: `terms_changed` (loan terms changed since they were read) and `too_many_reports` (too many open reports by a member about the item or too many photos from reports), each with `message` |
| `410` | Only `GET /g/{slug}/changes`: The cursor is too old or unknown, `detail` is `{"code": "cursor_expired", "message": "…"}`. The app then syncs in full |
| `413` | The request is larger than `MAX_UPLOAD_MB` |
| `422` | The request does not match the schema |
| `429` | Too many requests in a short time (default 1200 per minute and user, uploads 300 per hour, short links `/links/…` 120 per minute, labels, loan slips with return receipts, and inventory export 30 per minute each, reports of damage or loss 10 per day, committee PDFs 30 per minute, sending to the committee 10 per hour). `Retry-After` gives the seconds until the next attempt. The app waits that long and then retries; other downloads are never limited |
| `503` | Every route with a bearer token: The server needs the identity provider to validate the token and cannot reach it right now (the token's key is unknown or older than 24 hours, or the groups are only in the userinfo endpoint and it is unreachable or overloaded). `detail` is “Der Anmeldedienst ist gerade nicht erreichbar. Bitte versuche es gleich noch einmal.”, and the header `Retry-After: 30` gives the seconds until the next attempt. The token is not invalid: The app **does not discard it**, does not sign out, and does not obtain a new one, but waits `Retry-After` and repeats the call with the same token. Previously these cases returned `401` “Token ungültig.”; `401` still means that the token really is not valid. Every route: The server's database is briefly unreachable or read-only, for example while it fails over to a replica. `detail` is “Die Datenbank ist gerade nicht erreichbar. Bitte in ein paar Sekunden noch einmal versuchen.”, `Retry-After: 5`. The server has then already retried read calls (`GET`, `HEAD`) once itself. A write call may have been saved before the abort: The app rereads the state (or sends the change only if sending it twice does no harm) before repeating it |

`5xx` means the server has a problem. The app tries again later but changes nothing about its state.

## Versioning

The path carries the version (`/api/v1`). **Within a version only extensions are added**: new endpoints, new optional request fields, new fields in responses, new values in enumerations. The app must therefore ignore unknown fields in responses and tolerate unknown enumeration values.

Anything that breaks existing clients (removing or renaming a field, changing a type, a new required parameter, a changed meaning) gets a new path `/api/v2`. `v1` then remains in place for a transition period.

Exception in the alpha phase, approved by the project's operator: Since #492, the `condition` fields of the loans accept only values of [`Condition`](modelle.md#condition) or their German meaning (otherwise `422`), `condition_out` and `condition_in` return the value instead of free text, and the enumeration is called `Condition` in the schema instead of `ItemCondition` (same values).

## Maintaining this documentation

Whoever changes the API changes in the same step:

1. Code and `make api-schema` (generates `openapi-v1.json`)
2. [endpunkte.md](endpunkte.md): each endpoint as a section `### METHODE /pfad`
3. [modelle.md](modelle.md): each model as a section with all fields
4. [ablaeufe.md](ablaeufe.md), if a flow changes

The test `tests/test_api_docs.py` fails if an endpoint, a model, or a field is missing from the documentation.
