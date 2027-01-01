# Endpoints

All paths begin with `/api/v1`. The basics (sign-in, errors, permissions, conventions) are in the [README](README.md), the model fields in [modelle.md](modelle.md). `{slug}` is the short name of the group from `GET /me` (`groups[].slug`).

Each endpoint lists its **role** (who may call it) and its **module** (without the group's module switched on, it answers `404`). The errors that apply to every call are not repeated each time: `401` without a valid token, `404` for other groups (except for app admins, who have all rights in every group) and objects, `403` if the role is too low, `422` for schema violations, `503` with `Retry-After` if the sign-in service is needed for the token and unreachable or the database briefly fails (see [README](README.md#errors)).

**Breaking change (2026-12-23, #1111):** Every error now has the same shape, `{"detail": {"code", "message", "errors"}}` ([ErrorOut](modelle.md#errorout)). `detail` is never a text or a list any more: the text to show is in `detail.message`, the refused fields in `detail.errors`, `current` and `submitted` of a changed agenda item are in `detail` as well. A refused input is always `422`, never `400` any more; when the state is in the way (name taken, last owner, still in use), it is `409` with a `code`. Tutti is in alpha, the change was made within `/api/v1` as an exception.

**Breaking change (2026-12-23, #1111):** Fields follow the same [rules](README.md#conventions) everywhere now:

- A request with an unknown field is `422`, it was passed over before.
- Amounts and other decimal numbers are text (`"12.50"`), in requests as well; a JSON number is `422`.
- Times of day are `HH:MM` without seconds and are called `…_time`: `starts_at` → `start_time`, `ends_at` → `end_time`, `meeting_at` → `meeting_time`, `drop_off_from` → `drop_off_time` (appointments, meetings and templates of the committee, shifts, the list to bring, each in the sync as well).
- An empty value in an answer is `null`, never `""` any more.
- In a change `null` empties a field; where there must be a value, `null` and an empty text are `422` instead of being passed over. `clear_iban` is gone, `iban: null` removes a stored IBAN.

**Breaking change (2026-12-23, #1111):** Lists that grow over the years now all have the same shape, with `items`, `total`, `page` and `per_page` (see [Conventions](README.md#conventions)):

- What used to be plain lists are pages now: data exports, role log, setlists, imports, maintenance and stocktakings, projects, open tasks, contacts and helpers of the organisation, meetings, decisions, tasks, topics, appointments and the history of the offices in the committee, change notices and qualifications of the card index.
- `limit` and `offset` are called `page` and `per_page` (loans and their people, role log, search and topics of the committee).
- The entries are always called `items`, so far also `people`, `hits`, `pieces`, `rows`, `entries`, `documents`, `transactions`, `imports`, `proposals`, `expenses`, `donors`, `donations` and `receipts`. `pages` is gone.
- A stocktaking only tells how far it is. Its entries come in pages from `GET /g/{slug}/inventory/counts/{count_id}/entries`, a single one from `…/entries/{count_entry_id}`. `CountDetailOut` is gone, starting, reading and finishing answer [CountOut](modelle.md#countout) (#1076).
- A page beyond the last is empty, some lists used to answer the last one again.
- `per_page` goes from 1 to 200 everywhere, default 50. `total` of the catalog counts the matches of the search.

**Breaking change (2026-12-23, #1111):** Names and methods are the same everywhere, and whoever replaces a whole object has to name the state they read:

- `version` is required for the `PUT` of a score set and its lineup, a setlist, a project template, a cash register with its counts and expenses, a drink item and a delivery, for what is left of the drinks and for `sections` of a version of a regulation. When it is missing the answer is `422`, when it is outdated `409` with `version_conflict`. New is `version` of the score set (in the sync as well), of the project template and of the version of a regulation. The project template is now in `document` of the `PUT`.
- The sync is called `…/sync` everywhere: `GET /g/{slug}/changes`, `…/inventory/changes` and `…/organisation/changes` are now `GET /g/{slug}/sync`, `…/inventory/sync` and `…/organisation/sync`. In `features`, `changes` is now `score_sync`; `inventory_changes`, `organisation_changes`, `committee_changes` and `accounting_changes` are now `inventory_sync`, `organisation_sync`, `committee_sync` and `accounting_sync`; `register_sync` is new.
- `deleted` names `kind` and `id` in `…/register/sync` and `…/accounting/my-expenses/sync` as in every sync, so far only ids.
- `PUT …/order` sets an order everywhere, in the committee it used to be `POST` (agenda, offices, rubrics, seats).
- Paths without a host are called `…_path`: `file_url` → `file_path`, `preview_url` → `preview_path`, `avatar_url` → `avatar_path`. File sizes are called `size_bytes` (`size` in the accounting so far), the state of an export `status` (so far `state`).
- `part_number` (use `part`), `missing` of the lineup (use `missing_parts`), `from_oidc` of the members and `enabled` in the information about committee, members and accounting are gone.
- `POST …/loans/batch` answers in the same way for sheet music and inventory ([LoanBatchOut](modelle.md#loanbatchout)) and saves all or nothing everywhere. `detail.problems` names the object as `object_id`, so far `item_id` in the inventory, also for `…/parts`.
- The `PUT` of a setlist has no `template_id` any more, it used to be ignored.
- `POST …/offices/defaults`, `…/rubrics/defaults` and `…/drinks/copy` answer with `201`.

**Breaking change (2026-12-24, #722):** The start of a status, an area and a function (`valid_from`) and the day of a qualification (`obtained_on`) may be `null` in answers because nobody knows it any more. When a period is added or changed `valid_from: null` now means "unknown", for these three histories it used to be today. When the field is left out it is still today. In `bulk-periods` and in `initial_status_from` of a new person `null` is still today. Honours falling due have the new field `incomplete`, the order list the column "Note".

**Breaking change (2026-12-24, #1060):** In `GET /g/{slug}/accounting/overview`, `balance` and `total_balance` only count entries up to and including today. They used to contain entries with a later date too. What is booked for later days already now is in `upcoming` and `total_upcoming`. `upcoming` covers every later entry, also those of a following fiscal year, which used to be missing. So both fields together are the former value only while nothing is booked in the following fiscal year.

**Breaking change (2026-12-24, #1183, #1077, #1222):** Three inputs that used to be accepted are now `422` with the name of the field in `detail.errors`. Stored data does not change:

- **Year of a day (#1183):** A new day before 1900 or more than 100 years from today is refused. Fields for things long ago take days from the year 1000 (see [Conventions](README.md#conventions)). A day outside the limits that was stored earlier does not block other changes to the same object, and imports take it over.
- **Names of the fields (#1183):** `detail.errors` names the field as the request does. In a recurring entry a wrong next day is now `next_on` (so far `booked_on`), in `…/proposals/catch-up` the days are `starts_on` and `ends_on` (so far `first` and `last`).
- **Issue and return (#1077):** `issued_on` and `returned_on` of a loan are never in the future. This applies to sheet music and inventory, for one object, for several (`…/loans/batch`) and for a whole handover (`…/handover`). The planned return `due_on` may still be in the future.
- **Playing time (#1222):** `duration_seconds` of a score set is at most 59999 (999:59 minutes), it used to be 2147483647. A longer duration that is stored already may come back unchanged in a `PUT`.

**Breaking change (2026-12-24, #1233):** For each input the [schema](../../api/openapi-v1.json) now names the fixed values (`enum`) or the limit (`maxLength`, `maxItems`, `maximum`) the server checks. No fixed value that was valid is gone. The following fields had no limit at all; beyond the new one the request is now `422` with the name of the field. What is stored already may come back unchanged. All other limits in the schema were checked before, or a larger value still changes nothing (`position`, `version`):

- **Texts of a score set (500 characters):** `title`, `composer`, `arranger`, `publisher`, `genre`, `gema_work_number`, `difficulty`, each tag in `tags`, `archive_number` and `storage_location`. When an import is confirmed this goes for `title`, `composer`, `arranger` and `archive_number`, in the piece catalog for `title`, `composer`, `arranger`, `publisher`, `genre` and `gema_work_number`. A heading in a setlist (`text`) has 500 characters as well.
- **Names and places (200 characters):** `name` of groups, instruments, setlists and quota profiles, `synonym` of an instrument, `location` of a setlist, also when copying. The short name `slug` of a new group has at most 100 characters.
- **Lists in sheet music and setlists:** 1000 `entries` of a setlist, 500 `lines` of a lineup, 100 `tags`, 1000 `parts` when an import is confirmed, 5000 `decisions` when syncing with forScore.
- **Lists in the committee:** 100 `replaces_ids` of a decision, 50 `assignees` of a task, 50 `topic_ids` at once (as on the page), 200 sections in `item_ids` of the order of a meeting, 1000 `member_ids` of a mail, 4 `parts` when taking over the state of a project.
- **Other lists:** 100 `role_ids` of a member, 100 `depends_on` of a task or milestone, 100 `texts` of a print template, 100 `kinds` of the calendar link, 10000 `entry_ids` when retiring after an inventory count.
- **Numbers:** votes of a decision (`votes_yes`, `votes_no`, `votes_abstain`) and of an election (`votes`) at most 1000000. The `year` of an awarded honour is between 1900 and 2200, like that of a planned one, or it is the year of `awarded_on`.
- **Search and filters (200 characters):** `q` of `GET /g/{slug}/scores`, `GET /g/{slug}/committee/decisions` (also `.csv`) and `GET /admin/catalog`, `name` of `GET /g/{slug}/committee/tasks`, `part` of `GET /g/{slug}/folder/{setlist_id}` (also `/download` and `/forscore`). `composer` and `genre` of `GET /g/{slug}/scores` and `title` of `GET /g/{slug}/pieces/suggest` have no limit on purpose, so they also find longer values stored earlier.
- **Forms (100000 characters):** `mapping` when importing the sheet music stock and helpers, `plan` when importing the inventory.
- **Too large for the database:** When a writing request is about to store a value that still does not fit into its column, it is now `422` instead of `500`, without a field in `detail.errors`.

**Breaking change (2026-12-24, #1071):** When `keep_chronicle` is missing in `PUT /g/{slug}/register/privacy`, it now counts as `true`, it used to be `false`: name, number, honours and periods stay as a chronicle after an erasure, as preset for a new club. Send `false` to erase them too.

**Breaking change (2026-12-24, #1240):** `bank` in `GET` and `PATCH /g/{slug}/register/me` is now an object ([OwnBankOut](modelle.md#ownbankout)) or `null`, it used to be a list of texts that always stayed empty. It holds your own bank data with the shortened IBAN. On the sheet of a minor it is always `null`, for the minor themselves and under `…/register/me/people/{person_id}`.

**Breaking change (2026-12-24, #1275):** Last alignment before v1 is frozen. The old name of a filter is no error, the server passes over it and returns the list without that filter. Clients therefore have to change every name listed here:

- **Decimal numbers as text:** Shares, millimeters and years are text now too (`"0.9"`, `"70.0"`, `"3.4"`), before they were a JSON number: `suggestion_confidence` and `confidence` in the review of an import, `label_width_mm` and `label_height_mm` of the label formats, `total_years` of the active time, `years_exact` of the honours due and every value in `values` of a chart of the overviews, a count included (`"12"`).
- **The fields of a response are always there:** The schema now names them as required, a value that is missing is `null`. Only models an app sends as well (such as the parts of a project template) keep their defaults in the schema, they arrive just as complete. The responses themselves do not change, only code generated from the schema.
- **Filters that take an id end in `_id`:** `GET /g/{slug}/register/people` and `…/register/lists/{list_kind}`: `status` → `status_id`, `area` → `area_id`, `function` → `function_id`, `instrument` → `instrument_id`, for `people` also `field` → `field_id`. `GET /g/{slug}/committee/decisions` (also `.csv`): `rubric` → `rubric_id`, `meeting` → `meeting_id`. `…/committee/topics`: `rubric` → `rubric_id`. `…/committee/tasks`: `person` → `membership_id`, `meeting` → `meeting_id`. `…/versions/{version_id}/diff` (also `.pdf`) of a regulation: `to` → `to_version_id`, here the old name is `422`. `…/organisation/projects/{project_id}/feedback`: `author` → `author_id`.
- **Periods are called `starts_on` and `ends_on`:** `from`/`to` at `GET /g/{slug}/committee/appointments`, `…/committee/birthdays` and `…/committee/birthdays/register`, `first`/`last` at `…/register/lists/{list_kind}`.
- **The place in an order is called `position`:** `sort_order` of [InstrumentOut](modelle.md#instrumentout) and `sort` of a regulation ([CommitteeBylawOut](modelle.md#committeebylawout), also when creating and changing one).
- **Four lists come in pages**, with `items`, `total`, `page` and `per_page` (see [Conventions](README.md#conventions)): `GET /g/{slug}/organisation/helpers/{helper_id}/requests`, `…/organisation/projects/{project_id}/drinks/sources` (at most 50 projects before), `…/committee/birthdays` and `…/committee/assemblies`.

**Breaking change (2026-12-25, #1285):** Thirteen names that differed from the [Conventions](README.md#conventions) follow them now. In the body of a request the old name is `422`, `detail.errors` names it, and nothing changes. In a response the old name is gone.

- **Periods are called `starts_on` and `ends_on`:** `first`/`last` of [RegisterListOut](modelle.md#registerlistout), `active_from`/`active_to` of a seat in the committee ([SeatOut](modelle.md#seatout), [SeatInput](modelle.md#seatinput), [SeatPatch](modelle.md#seatpatch)), `period_start`/`period_end` of a donation receipt ([DonationReceiptOut](modelle.md#donationreceiptout)), `first_day`/`last_day` of the schedule ([TimelineOut](modelle.md#timelineout)), `due_from`/`due_to` of a fee run ([FeeRunOut](modelle.md#feerunout), [FeeRunIn](modelle.md#feerunin), [FeeRunPatch](modelle.md#feerunpatch)) and `period_from`/`period_to` of a charge and of an item of the preview ([FeeChargeOut](modelle.md#feechargeout), [FeeItemOut](modelle.md#feeitemout)). The table export and the change log keep their names.
- **The place in an order is called `position`:** `order` of an area of the overview ([OverviewAreaOut](modelle.md#overviewareaout)).
- **Fields with ids end in `_id` or `_ids`:** `duplicate_of` → `duplicate_of_id` when a receipt is uploaded ([UploadedDocumentOut](modelle.md#uploadeddocumentout)), `replaces` → `replaces_ids` when a decision is created or changed. The response still gives the decisions themselves under `replaces`. When a meeting is sorted ([CommitteeMeetingOrderInput](modelle.md#committeemeetingorderinput)), `sections` → `section_ids` and `items` → `item_ids`.
- **Filters with several ids end in `_ids`:** `pledge_id` → `pledge_ids` for the slips of the bring list and `source_id` → `source_ids` for the status in the accounting. The server ignores an old query parameter like every unknown one: without `source_ids` the answer is `422`, without `pledge_ids` it prints the slips of all firm commitments of the selection and gives them numbers.
- **The search term is called `q`** as in the lists: `query` of [LabelInput](modelle.md#labelinput) and [ItemLabelInput](modelle.md#itemlabelinput), in the response `query` of [CommitteeSearchOut](modelle.md#committeesearchout).

Overview:

| Method and path | Role | Module |
|---|---|---|
| `GET /server` | no sign-in | Core |
| `GET /demo/users` | no sign-in, demo only | Core |
| `POST /demo/token` | no sign-in, demo only | Core |
| `GET /ping` | signed in | Core |
| `GET /links/{code}` | Member with the right for the type | module of the type |
| `GET /links/{code}/qr` | Member with the right for the type | module of the type |
| `GET /labels/layouts` | signed in | Core |
| `GET /me` | signed in | Core |
| `PATCH /me` | signed in | Core |
| `GET /me/avatar` | signed in | Core |
| `PUT /me/avatar` | signed in | Core |
| `DELETE /me/avatar` | signed in | Core |
| `PUT /me/onboarding` | signed in | Core |
| `GET /me/calendar` | signed in | Core |
| `POST /me/calendar` | signed in | Core |
| `PUT /me/calendar/kinds` | signed in | Core |
| `DELETE /me/calendar` | signed in | Core |
| `GET /g/{slug}/ping` | Member | Core |
| `PUT /g/{slug}/profile/start-group` | Member | Core |
| `GET /g/{slug}/profile/instruments` | Member | Core |
| `POST /g/{slug}/profile/instruments` | Member | Core |
| `GET /g/{slug}/profile/instruments/options` | Member | Core |
| `DELETE /g/{slug}/profile/instruments/{member_instrument_id}` | Member | Core |
| `PUT /g/{slug}/profile/columns` | Member | noten |
| `GET /g/{slug}/overview` | Member | Core |
| `GET /g/{slug}/mine/tasks` | Member (404 when no module gives tasks) | Core |
| `PUT /g/{slug}/overview/preferences` | Member | Core |
| `DELETE /g/{slug}/overview/preferences` | Member | Core |
| `GET /g/{slug}/mine/blocks` | Member | Core |
| `PUT /g/{slug}/mine/blocks/preferences` | Member | Core |
| `DELETE /g/{slug}/mine/blocks/preferences` | Member | Core |
| `GET /accounts` | Account owner | Core |
| `GET /accounts/{account_id}/exports` | Account owner | Core |
| `POST /accounts/{account_id}/exports` | Account owner | Core |
| `GET /accounts/{account_id}/exports/{export_id}/download` | Account owner | Core |
| `PUT /accounts/{account_id}/modules/{key}/group` | Account owner or app admin | Core |
| `GET /accounts/{account_id}/books` | Account owner or app admin | `buchhaltung` |
| `POST /accounts/{account_id}/books` | Account owner or app admin | `buchhaltung` |
| `PATCH /accounts/{account_id}/books/{books_id}` | Account owner or app admin | `buchhaltung` |
| `DELETE /accounts/{account_id}/books/{books_id}` | Account owner or app admin | `buchhaltung` |
| `POST /accounts/{account_id}/books/{books_id}/groups` | Account owner or app admin | `buchhaltung` |
| `GET /g/{slug}/export` | Member with the setup and read permission of a part | Core |
| `GET /g/{slug}/export/{module}` | Member with the setup and read permission of the part | Part `{module}` |
| `POST /g/{slug}/export/{module}` | Member with the setup and read permission of the part | Part `{module}` |
| `GET /g/{slug}/export/{module}/{module_export_id}/download` | Member with the setup and read permission of the part | Part `{module}` |
| `PUT /g/{slug}/modules/order` | Group administrator | Core |
| `DELETE /g/{slug}/modules/order` | Group administrator | Core |
| `GET /g/{slug}/settings` | Group administrator | Core |
| `PUT /g/{slug}/settings` | Group administrator | Core |
| `PUT /g/{slug}/settings/slug` | Group administrator | Core |
| `PUT /g/{slug}/settings/modules` | Group administrator | Core |
| `PUT /g/{slug}/settings/logo` | Group administrator | Core |
| `DELETE /g/{slug}/settings/logo` | Group administrator | Core |
| `PUT /g/{slug}/settings/heading-font` | Group administrator | Core |
| `DELETE /g/{slug}/settings/heading-font` | Group administrator | Core |
| `GET /g/{slug}/usage` | Group administrator | Core |
| `GET /g/{slug}/stats` | Group administrator or member with a write permission in a module | Core |
| `GET /accounts/{account_id}/stats` | Account owner | Core |
| `GET /g/{slug}/instruments` | Member with write permission in the score archive or the inventory | Core |
| `POST /g/{slug}/instruments` | Member with write permission in the score archive | Core |
| `PUT /g/{slug}/instruments/order` | Member with write permission in the score archive | Core |
| `POST /g/{slug}/instruments/{instrument_id}/move` | Member with write permission in the score archive | Core |
| `PATCH /g/{slug}/instruments/{instrument_id}` | Member with write permission in the score archive | Core |
| `POST /g/{slug}/instruments/{instrument_id}/synonyms` | Member with write permission in the score archive | Core |
| `DELETE /g/{slug}/instruments/{instrument_id}/synonyms/{synonym_id}` | Member with write permission in the score archive | Core |
| `GET /admin/instruments` | App admin | Core |
| `POST /admin/instruments` | App admin | Core |
| `PUT /admin/instruments/order` | App admin | Core |
| `POST /admin/instruments/{instrument_id}/move` | App admin | Core |
| `PATCH /admin/instruments/{instrument_id}` | App admin | Core |
| `DELETE /admin/instruments/{instrument_id}` | App admin | Core |
| `POST /admin/instruments/{instrument_id}/synonyms` | App admin | Core |
| `DELETE /admin/instruments/{instrument_id}/synonyms/{synonym_id}` | App admin | Core |
| `GET /admin/accounts` | App admin | Core |
| `GET /admin/accounts/{account_id}` | App admin | Core |
| `GET /admin/groups` | App admin | Core |
| `GET /admin/stats` | App admin | Core |
| `GET /admin/general` | App admin | Core |
| `POST /admin/accounts` | App admin | Core |
| `POST /admin/accounts/import` | App admin | Core |
| `PATCH /admin/accounts/{account_id}` | App admin | Core |
| `POST /admin/accounts/{account_id}/groups` | App admin | Core |
| `POST /admin/accounts/{account_id}/owners` | App admin | Core |
| `DELETE /admin/accounts/{account_id}/owners/{user_id}` | App admin | Core |
| `PUT /admin/accounts/{account_id}/quota` | App admin | Core |
| `POST /admin/groups` | App admin | Core |
| `GET /admin/quota-profiles` | App admin | Core |
| `POST /admin/quota-profiles` | App admin | Core |
| `PUT /admin/quota-profiles/{profile_id}` | App admin | Core |
| `DELETE /admin/quota-profiles/{profile_id}` | App admin | Core |
| `GET /admin/catalog` | App admin | Core |
| `POST /admin/catalog` | App admin | Core |
| `PUT /admin/catalog/{piece_id}` | App admin | Core |
| `DELETE /admin/catalog/{piece_id}` | App admin | Core |
| `GET /g/{slug}/loans` | Member with lending right | Core |
| `POST /g/{slug}/loans` | Member with lending right | Core |
| `POST /g/{slug}/loans/batch` | Member with lending right for the type | Core |
| `GET /g/{slug}/loans/people` | Member with lending right | Core |
| `GET /g/{slug}/loans/people/members/{membership_id}` | Member with lending right | Core |
| `GET /g/{slug}/loans/people/members/{membership_id}/statement` | Member with lending right | Core |
| `GET /g/{slug}/loans/people/loans/{loan_id}` | Member with lending right for the type | Core |
| `GET /g/{slug}/loans/people/loans/{loan_id}/statement` | Member with lending right for the type | Core |
| `GET /g/{slug}/loans/{loan_id}` | Member with lending right | Core |
| `POST /g/{slug}/loans/{loan_id}/extend` | Member with lending right | Core |
| `POST /g/{slug}/loans/{loan_id}/return` | Member with lending right | Core |
| `POST /g/{slug}/loans/{loan_id}/write-off` | Member with lending right and the right to change the object | Core |
| `GET /g/{slug}/loans/{loan_id}/handover` | Member with lending right for the type | Core |
| `POST /g/{slug}/loans/{loan_id}/handover` | Member with lending right for the type | Core |
| `GET /g/{slug}/loans/{loan_id}/slip` | Member with lending right for the type | Core |
| `GET /g/{slug}/loans/{loan_id}/receipt` | Member with lending right for the type | Core |
| `GET /g/{slug}/loan-terms` | Member | Core |
| `PUT /g/{slug}/loan-terms/{scope}` | Member with write right for the area | Core |
| `GET /g/{slug}/shops` | Member | Core |
| `PUT /g/{slug}/shops` | Member with write right for a module with purchase data | Core |
| `GET /g/{slug}/addresses` | Member with `ausschuss.lesen` or `buchhaltung.buchen` | Core |
| `POST /g/{slug}/addresses` | Member with `ausschuss.lesen` and `ausschuss.schreiben` or `buchhaltung.buchen` | Core |
| `PATCH /g/{slug}/addresses/{address_id}` | Member with `ausschuss.lesen` and `ausschuss.schreiben` or `buchhaltung.buchen` | Core |
| `DELETE /g/{slug}/addresses/{address_id}` | Member with `ausschuss.lesen` and `ausschuss.schreiben` or `buchhaltung.buchen` | Core |
| `GET /g/{slug}/slip-settings` | Member | Core |
| `PUT /g/{slug}/slip-settings` | Group administrator or member with the write permission of a lending module | Core |
| `GET /g/{slug}/accounting-status` | Member with `noten.schreiben`, `inventar.schreiben` or `organisation.kasse` | noten, inventar, organisation |
| `GET /g/{slug}/permissions` | Owner | Core |
| `GET /g/{slug}/roles` | Owner | Core |
| `POST /g/{slug}/roles` | Owner | Core |
| `PUT /g/{slug}/roles/{role_id}` | Owner | Core |
| `DELETE /g/{slug}/roles/{role_id}` | Owner | Core |
| `GET /g/{slug}/roles/log` | Owner | Core |
| `GET /g/{slug}/change-log` | Member with `gruppe.protokoll` | Core |
| `GET /g/{slug}/change-log.csv` | Member with `gruppe.protokoll` | Core |
| `GET /g/{slug}/change-log/filters` | Member with `gruppe.protokoll` | Core |
| `GET /g/{slug}/members` | Owner | Core |
| `PUT /g/{slug}/members/{membership_id}/roles` | Owner | Core |
| `GET /g/{slug}/members/candidates` | Group admin | Core |
| `POST /g/{slug}/members` | Group admin (roles: owner only) | Core |
| `DELETE /g/{slug}/members/{membership_id}` | Group admin | Core |
| `PUT /g/{slug}/roles/{role_id}/members/{membership_id}` | Owner | Core |
| `DELETE /g/{slug}/roles/{role_id}/members/{membership_id}` | Owner | Core |
| `POST /g/{slug}/leave` | Member | Core |
| `GET /g/{slug}/music/overview` | Member with `noten.lesen` | noten |
| `GET /g/{slug}/scores` | Member | noten |
| `POST /g/{slug}/scores` | Music librarian | noten |
| `POST /g/{slug}/scores/labels` | Music librarian | noten |
| `GET /g/{slug}/scores/{score_set_id}` | Member | noten |
| `PUT /g/{slug}/scores/{score_set_id}` | Music librarian | noten |
| `DELETE /g/{slug}/scores/{score_set_id}` | Music librarian | noten |
| `GET /g/{slug}/scores/{score_set_id}/events` | Music librarian | noten |
| `POST /g/{slug}/scores/{score_set_id}/events` | Music librarian | noten |
| `PUT /g/{slug}/scores/{score_set_id}/receipt` | Music librarian | noten |
| `GET /g/{slug}/scores/{score_set_id}/receipt` | Music librarian | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/receipt` | Music librarian | noten |
| `POST /g/{slug}/scores/{score_set_id}/files` | Music librarian | noten |
| `GET /g/{slug}/scores/{score_set_id}/files/{file_id}` | Member | noten |
| `PATCH /g/{slug}/scores/{score_set_id}/files/{file_id}` | Music librarian | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/files/{file_id}` | Music librarian | noten |
| `PUT /g/{slug}/scores/{score_set_id}/lineup` | Music librarian | noten |
| `POST /g/{slug}/scores/{score_set_id}/lineup/from-files` | Music librarian | noten |
| `POST /g/{slug}/scores/{score_set_id}/comments` | Member | noten |
| `DELETE /g/{slug}/scores/{score_set_id}/comments/{comment_id}` | Author or Music librarian | noten |
| `GET /g/{slug}/pieces/suggest` | Music librarian | noten |
| `GET /g/{slug}/suggest/{field}` | Member with permission for the field | module of the field |
| `GET /g/{slug}/setlist-types` | Member | noten |
| `POST /g/{slug}/setlist-types` | Music librarian | noten |
| `PUT /g/{slug}/setlist-types/{type_id}` | Music librarian | noten |
| `DELETE /g/{slug}/setlist-types/{type_id}` | Music librarian | noten |
| `GET /g/{slug}/setlist-templates` | Music librarian | noten |
| `PUT /g/{slug}/setlist-templates/{setlist_template_id}` | Music librarian | noten |
| `DELETE /g/{slug}/setlist-templates/{setlist_template_id}` | Music librarian | noten |
| `POST /g/{slug}/setlists/{setlist_id}/template` | Music librarian | noten |
| `POST /g/{slug}/setlists/{setlist_id}/copy` | Music librarian | noten |
| `GET /g/{slug}/setlists` | Member | noten |
| `POST /g/{slug}/setlists` | Music librarian | noten |
| `GET /g/{slug}/setlists/{setlist_id}` | Member | noten |
| `PUT /g/{slug}/setlists/{setlist_id}` | Music librarian | noten |
| `PUT /g/{slug}/setlists/{setlist_id}/recordings` | Music librarian | noten |
| `DELETE /g/{slug}/setlists/{setlist_id}` | Music librarian | noten |
| `GET /g/{slug}/setlists/{setlist_id}/share` | Music librarian | noten |
| `PUT /g/{slug}/setlists/{setlist_id}/share` | Music librarian | noten |
| `DELETE /g/{slug}/setlists/{setlist_id}/share` | Music librarian | noten |
| `POST /g/{slug}/setlists/{setlist_id}/played` | Music librarian | noten |
| `POST /g/{slug}/setlists/{setlist_id}/reopen` | Music librarian | noten |
| `GET /g/{slug}/setlists/{setlist_id}/events` | Member | noten |
| `POST /g/{slug}/setlists/{setlist_id}/events` | Music librarian | noten |
| `GET /g/{slug}/setlists/{setlist_id}/gema.csv` | Music librarian | noten |
| `GET /g/{slug}/setlists/{setlist_id}/toc` | Member | noten |
| `PUT /g/{slug}/folder/recordings` | Member | noten |
| `GET /g/{slug}/folder/{setlist_id}` | Member | noten |
| `GET /g/{slug}/folder/{setlist_id}/parts` | `noten.schreiben` | noten |
| `GET /g/{slug}/folder/{setlist_id}/download` | Member | noten |
| `GET /g/{slug}/folder/{setlist_id}/forscore` | Member | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}` | Member (requester) | noten |
| `GET /g/{slug}/folder/{setlist_id}/exports/{export_id}/file` | Member (requester) | noten |
| `GET /g/{slug}/part-requests` | Music librarian | noten |
| `POST /g/{slug}/part-requests` | Music librarian | noten |
| `POST /g/{slug}/part-requests/status` | Music librarian | noten |
| `GET /g/{slug}/part-requests/print.pdf` | Music librarian | noten |
| `DELETE /g/{slug}/part-requests/{request_id}` | Music librarian | noten |
| `GET /g/{slug}/part-requests/mine` | Member | noten |
| `POST /g/{slug}/part-requests/mine` | Member | noten |
| `DELETE /g/{slug}/part-requests/mine/{request_id}` | Member | noten |
| `POST /g/{slug}/stock-import` | Music librarian | noten |
| `POST /g/{slug}/forscore-sync/read` | Music librarian | noten |
| `POST /g/{slug}/forscore-sync` | Music librarian | noten |
| `GET /g/{slug}/sync` | Member | noten |
| `GET /g/{slug}/imports` | Music librarian | import |
| `POST /g/{slug}/imports` | Music librarian | import |
| `GET /g/{slug}/imports/{job_id}` | Music librarian | import |
| `DELETE /g/{slug}/imports/{job_id}` | Music librarian | import |
| `GET /g/{slug}/imports/{job_id}/review` | Music librarian | import |
| `GET /g/{slug}/imports/{job_id}/pages/{page}/preview.png` | Music librarian | import |
| `POST /g/{slug}/imports/{job_id}/confirm` | Music librarian | import |
| `GET /g/{slug}/inventory/overview` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/by-number/{inventory_number}` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/export` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/sizes` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}` | Member with `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/items` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/labels` | Member with `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/items/{item_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/part-candidates` | Member with `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/parts` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/retire` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/restore` | Member with `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments` | Member with `inventar.lesen` (documents only with `inventar.schreiben`) | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/attachments` | Member with `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}` | Member with `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/file` | Member with `inventar.lesen` (documents only with `inventar.schreiben`) | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/preview` | Member with `inventar.lesen` (documents only with `inventar.schreiben`) | inventar |
| `GET /g/{slug}/inventory/loans` | Member with `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/loans` | Member with `inventar.ausgeben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/reservations` | Member with `inventar.lesen` | inventar |
| `DELETE /g/{slug}/inventory/items/{item_id}/reservations/{reservation_id}` | Member with `inventar.schreiben` or `organisation.schreiben` | inventar |
| `POST /g/{slug}/inventory/loans/batch` | Member with `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/return` | Member with `inventar.ausgeben` | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/write-off` | Member with `inventar.ausgeben` and `inventar.schreiben` on the item | inventar |
| `POST /g/{slug}/inventory/loans/{item_loan_id}/extend` | Member with `inventar.ausgeben` | inventar |
| `GET /g/{slug}/inventory/mine` | Member with `inventar.eigene` (without `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/mine/statement` | Member with `inventar.eigene` (without `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/confirm` | Member with `inventar.eigene` (without `inventar.lesen`) | inventar |
| `POST /g/{slug}/inventory/mine/{item_id}/reports` | Member with `inventar.eigene` (without `inventar.lesen`) | inventar |
| `GET /g/{slug}/inventory/sync` | Member with `inventar.lesen` | inventar |
| `GET /g/{slug}/inventory/categories` | Member with `inventar.lesen` | inventar |
| `POST /g/{slug}/inventory/categories` | Member with `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/categories/{category_id}` | Member with `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/categories/{category_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/value-lists` | Member with `inventar.lesen` | inventar |
| `PUT /g/{slug}/inventory/value-lists/{kind}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/shares` | Member with `inventar.freigeben` | inventar |
| `PUT /g/{slug}/inventory/shares` | Member with `inventar.freigeben` | inventar |
| `DELETE /g/{slug}/inventory/shares/{share_id}` | Member with `inventar.freigeben` | inventar |
| `GET /g/{slug}/inventory/maintenance` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/maintenance` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/maintenance` | Member with `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/maintenance/{maintenance_id}` | Member with `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/maintenance/{maintenance_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/items/{item_id}/events` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/items/{item_id}/events` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/import/analyze` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/import/apply` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/organisation/members` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/overview` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/projects/{project_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/projects/{project_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/events` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/events` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/committee` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/cost-center` | Member with `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/cost-center` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/budget` | Member with `organisation.lesen` and `buchhaltung.budget` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/packages` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/packages` | Member with `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/packages/{package_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/packages/{package_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/tasks` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/tasks` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/tasks` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/tasks/{task_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/tasks/{task_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/tasks/{task_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/tasks/{task_id}/events` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/events` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/done` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/tasks/{task_id}/notes` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/milestones` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/milestones` | Member with `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/milestones/{milestone_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/milestones/{milestone_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/timeline` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/checklists` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/checklists` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/checklists/{checklist_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/checklists/{checklist_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/checklists/{checklist_id}` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/checklists/{checklist_id}/reset` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/checklists/{checklist_id}/items` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/checklists/{checklist_id}/items` | Member with `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/checklist-items/{checklist_item_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/checklist-items/{checklist_item_id}` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/checklist-items/{checklist_item_id}/check` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/notes` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/notes` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/notes/{note_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/notes/{note_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/notes/{note_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/review` | Member with `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/review` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/documents` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/documents` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/documents/{document_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/documents/{document_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}/file` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/documents/{document_id}/preview` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/contacts` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/contacts` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/contacts/{contact_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/contacts/{contact_id}` | Member with `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/contacts/{contact_id}` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/contacts` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/contacts` | Member with `organisation.schreiben` | organisation |
| `PATCH /g/{slug}/organisation/contact-links/{contact_link_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/contact-links/{contact_link_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/helpers` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helpers` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helpers/from-members` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/register-candidates` | Member with `organisation.helfer` and `mitglieder.lesen` | organisation (and mitglieder) |
| `POST /g/{slug}/organisation/helpers/from-register` | Member with `organisation.helfer` and `mitglieder.lesen` | organisation (and mitglieder) |
| `POST /g/{slug}/organisation/helpers/import` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/settings` | Member with `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helpers/settings` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helpers/{helper_id}` | Member with `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helpers/{helper_id}` | Member with `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/helpers/{helper_id}` | Member with `organisation.helfer` | organisation |
| `PUT /g/{slug}/organisation/helpers/{helper_id}/register-person` | Member with `organisation.helfer` | organisation (and mitglieder) |
| `GET /g/{slug}/organisation/helpers/{helper_id}/requests` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/requests` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/requests` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/requests/previous` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/requests/export` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helper-requests/{helper_request_id}` | Member with `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/helper-requests/{helper_request_id}` | Member with `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/helper-requests/{helper_request_id}` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/helper-requests/{helper_request_id}/events` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/helper-requests/{helper_request_id}/events` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan.pdf` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan/people` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/shift-plan/elsewhere` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/shifts/{shift_id}` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-days` | Member with `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-days/{shift_day_id}` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-days/{shift_day_id}` | Member with `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-areas` | Member with `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-areas/{shift_area_id}` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-areas/{shift_area_id}` | Member with `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/info-sheet` | Member with `organisation.schichten` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/info-sheet` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/projects/{project_id}/info-sheet` | Member with `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/print-templates` | Member with `organisation.schichten` | organisation |
| `PUT /g/{slug}/organisation/print-templates/{print_kind}` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/print-templates/{print_kind}` | Member with `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/info-sheets.pdf` | Member with `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-plan/shifts` | Member with `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shifts/{shift_id}` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shifts/{shift_id}` | Member with `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/shifts/{shift_id}/assignments` | Member with `organisation.schichten` | organisation |
| `PATCH /g/{slug}/organisation/shift-assignments/{shift_assignment_id}` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-assignments/{shift_assignment_id}` | Member with `organisation.schichten` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift-roles` | Member with `organisation.schichten` | organisation |
| `DELETE /g/{slug}/organisation/shift-roles/{shift_role_id}` | Member with `organisation.schichten` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/bring-list` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/bring-categories` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/bring-categories/{bring_category_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/bring-categories/{bring_category_id}` | Member with `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/bring-categories/{bring_category_id}` | Member with `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/bring-categories/{bring_category_id}/pledges` | Member with `organisation.helfer` | organisation |
| `PATCH /g/{slug}/organisation/bring-pledges/{bring_pledge_id}` | Member with `organisation.helfer` | organisation |
| `DELETE /g/{slug}/organisation/bring-pledges/{bring_pledge_id}` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/bring-slip-templates` | Member with `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/bring-slip-templates/example` | Member with `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Member with `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/bring-slip-templates/{slip_template_id}` | Member with `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Member with `organisation.lesen` | organisation |
| `PUT /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Member with `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image` | Member with `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/bring-slips.pdf` | Member with `organisation.helfer` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/reservations` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/reservations` | Member with `organisation.schreiben` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/reservations/checklist` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/reservations/{reservation_id}` | Member with `organisation.lesen` | organisation |
| `PATCH /g/{slug}/organisation/reservations/{reservation_id}` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/reservations/{reservation_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/setlists` | Member with `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/setlists` | Member with `organisation.schreiben` | organisation |
| `DELETE /g/{slug}/organisation/references/{reference_id}` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/mine` | Member with `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/{task_id}/status` | Member with `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/{task_id}/notes` | Member with `organisation.eigene` | organisation |
| `POST /g/{slug}/organisation/mine/checklist-items/{checklist_item_id}/check` | Member with `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/mine/info-sheet.pdf` | Member with `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/sync` | Member with `organisation.lesen` | organisation |
| `GET /g/{slug}/committee` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/overview` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/search` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/rubrics` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/rubrics` | Member with `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/rubrics/order` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/rubrics/defaults` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/rubrics/{rubric_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/rubrics/{rubric_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/rubrics/{rubric_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/rubrics/{rubric_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/rubrics/{rubric_id}/events` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/templates` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates/{committee_template_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/templates/{committee_template_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/templates/{committee_template_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/templates/{committee_template_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/templates/{committee_template_id}/events` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/templates/{committee_template_id}/copy` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/templates/general-assembly-default` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/seats` | Member with `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/seats/order` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats/{seat_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/seats/{seat_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/seats/{seat_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/seats/{seat_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/seats/{seat_id}/events` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/offices` | Member with `ausschuss.vorlagen` | ausschuss |
| `PUT /g/{slug}/committee/offices/order` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/offices/defaults` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices/history` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/offices/hints` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/offices/{office_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/offices/{office_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/offices/{office_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/offices/{office_id}/events` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/elections-due` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/office-settings` | Member with `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/office-settings` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/meetings` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/import` | Member with `ausschuss.schreiben` (immediate closing: `ausschuss.freigeben`) | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/import-close` | Member with `ausschuss.freigeben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/meetings/{meeting_id}` | Member with `ausschuss.schreiben`, for `rules` with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}` | Member with `ausschuss.freigeben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/events` | Member with `ausschuss.freigeben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/cancel` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/reinstate` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/save-as-template` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/sections` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}/sections/{section_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/items` | Member with `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/items/{committee_item_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/items/{committee_item_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/linkable-projects` | Member with `ausschuss.lesen` and `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/items/{committee_item_id}/links` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/links` | Member with `ausschuss.schreiben` and `organisation.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}` | Member with `ausschuss.schreiben` and `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status` | Member with `ausschuss.lesen` and `organisation.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt` | Member with `ausschuss.schreiben` and `organisation.lesen` | ausschuss |
| `GET /g/{slug}/committee/decisions/{decision_id}/links` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/decisions/{decision_id}/links` | Member with `ausschuss.schreiben` and `organisation.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/decisions/{decision_id}/links/{committee_decision_link_id}` | Member with `ausschuss.schreiben` and `organisation.lesen` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/order` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/carry-over` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/carry-over` | Member with `ausschuss.schreiben` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/attendance/me` | Member with `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/meetings/{meeting_id}/attendances` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/status` | Member with `ausschuss.schreiben` (closing and reopening: `ausschuss.freigeben`) | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/checks` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/assembly` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/invitation` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/invitation.pdf` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/elections` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections/prepare` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}/adopt` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/minutes` | Member with `ausschuss.lesen`, or for closed minutes a person who is asked to sign (also with `ausschuss.eigene` alone) | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/agenda.pdf` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/minutes.pdf` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/documents` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/documents` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}` | Member with `ausschuss.lesen` | ausschuss |
| `DELETE /g/{slug}/committee/documents/{committee_document_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}/file` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/documents/{committee_document_id}/preview` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/recipients` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/send` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/appointments` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/appointments` | Member with `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/appointments/{appointment_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/appointments/{appointment_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/birthdays` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/birthdays` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/birthdays/register` | Member with `ausschuss.schreiben` and `mitglieder.lesen` | ausschuss |
| `POST /g/{slug}/committee/birthdays/from-register` | like `GET …/register` | ausschuss |
| `PATCH /g/{slug}/committee/birthdays/{birthday_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/birthdays/{birthday_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letters` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/letters/{letter_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/letters/{letter_id}` | Member with `ausschuss.schreiben` (sent letter: also `ausschuss.freigeben`) | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/mark-sent` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/copy` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}/events` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letters/{letter_id}/events` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/letters/{letter_id}/pdf` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/letter-templates` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/letter-templates` | Member with `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/letter-templates/{letter_template_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/letter-templates/{letter_template_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/letter-settings` | Member with `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/letter-settings` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/tasks` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/tasks` | Member with `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/tasks/{committee_task_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/tasks/{committee_task_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/tasks/{committee_task_id}/handover` | Member with `ausschuss.schreiben` and `organisation.schreiben` | ausschuss |
| `GET /g/{slug}/committee/mine/tasks` | Member with `ausschuss.eigene` | ausschuss |
| `PATCH /g/{slug}/committee/mine/tasks/{committee_task_id}` | Member with `ausschuss.eigene` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/signatures` | Member with `ausschuss.lesen`, or a person who is asked to sign (also with `ausschuss.eigene` alone) | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/signatures` | Member with `ausschuss.lesen`, or a person who is asked to sign; never through the MCP server | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/verify` | Member with `ausschuss.lesen`, or a person who is asked to sign | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/versions` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/signing-settings` | Member with `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/signing-settings` | Member with `ausschuss.vorlagen`; never through the MCP server | ausschuss |
| `GET /g/{slug}/committee/reminder-settings` | Member with `ausschuss.lesen` | ausschuss |
| `PUT /g/{slug}/committee/reminder-settings` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/mine/signatures` | Member with `ausschuss.eigene` | ausschuss |
| `GET /g/{slug}/committee/decisions` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/decisions.csv` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/items/{committee_item_id}/decisions` | Member with `ausschuss.schreiben` | ausschuss |
| `PATCH /g/{slug}/committee/decisions/{decision_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/decisions/{decision_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `POST /g/{slug}/committee/decisions/{decision_id}/adopt-bylaw` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/topics` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/topics` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/topics/{topic_id}` | Member with `ausschuss.lesen` | ausschuss |
| `PATCH /g/{slug}/committee/topics/{topic_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `DELETE /g/{slug}/committee/topics/{topic_id}` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/meetings/{meeting_id}/topic-suggestions` | Member with `ausschuss.lesen` | ausschuss |
| `POST /g/{slug}/committee/meetings/{meeting_id}/topics` | Member with `ausschuss.schreiben` | ausschuss |
| `GET /g/{slug}/committee/bylaws` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/bylaws/{bylaw_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/bylaws/{bylaw_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/at` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `PATCH /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `DELETE /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/parse` | Member with `ausschuss.vorlagen` | ausschuss |
| `POST /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/status` | Member with `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/current.pdf` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}.pdf` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/sync` | Member with `ausschuss.lesen` | ausschuss |
| `GET /g/{slug}/committee/assemblies` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/invitation` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/invitation.pdf` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf` | Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen` | ausschuss |
| `GET /g/{slug}/register` | Member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/values` | Member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/values` | Member with `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/values/order` | as `POST` | mitglieder |
| `PATCH /g/{slug}/register/values/{value_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/values/{value_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/fields` | Member with `mitglieder.lesen`; fields with visibility `bearbeiten` only with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/fields` | Member with `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/fields/order` | as `POST` | mitglieder |
| `PATCH /g/{slug}/register/fields/{field_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/fields/{field_id}` | as `POST` | mitglieder |
| `POST /g/{slug}/register/import/analyze` | Member with `mitglieder.einrichten` and `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/import/apply` | like `analyze` | mitglieder |
| `POST /g/{slug}/register/import/photos` | like `analyze` | mitglieder |
| `POST /g/{slug}/register/import/history/analyze` | like `analyze` | mitglieder |
| `POST /g/{slug}/register/import/history/apply` | like `analyze` | mitglieder |
| `GET /g/{slug}/register/people` | Member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people` | Member with `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}` | Member with `mitglieder.lesen`; `memo` only with `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/erasure` | Member with `mitglieder.bearbeiten` or `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/sync` | Member with `mitglieder.lesen`; fields with visibility `bearbeiten` and photos that are not shared only with `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/upcoming` | Member with `mitglieder.lesen`; mandates only with `mitglieder.beitraege`, open notices only with `mitglieder.bearbeiten`, erasures due only with `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/lists/{list_kind}` | Member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/own-lists` | Member with `mitglieder.lesen`; custom fields with visibility `bearbeiten` only with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/own-lists` | Member with `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/own-lists/{own_list_id}` | Member with `mitglieder.lesen`; custom fields with visibility `bearbeiten` only with `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/own-lists/{own_list_id}/table` | Member with `mitglieder.lesen`; custom fields with visibility `bearbeiten` only with `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/own-lists/{own_list_id}` | as for `POST` | mitglieder |
| `POST /g/{slug}/register/own-lists/{own_list_id}/copy` | as for `POST` | mitglieder |
| `DELETE /g/{slug}/register/own-lists/{own_list_id}` | as for `POST` | mitglieder |
| `GET /g/{slug}/register/privacy` | Member with `mitglieder.einrichten` | mitglieder |
| `PUT /g/{slug}/register/privacy` | Member with `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/privacy/{person_id}/erase` | Member with `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/bank-log` | Member with `mitglieder.protokoll` | mitglieder |
| `GET /g/{slug}/register/lineup` | Member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/events` | Member with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/events` | Member with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/access-link` | Member with `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/access-link` | as `POST` | mitglieder |
| `GET /g/{slug}/register/users` | as `POST` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/user` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/user` | as `POST` | mitglieder |
| `GET /g/{slug}/register/admissions` | Member with `gruppe.verwalten` and `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/admissions` | as `GET` | mitglieder |
| `POST /g/{slug}/register/people/bulk-periods` | Member with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/{period_kind}` | as `POST` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/{period_kind}/switch` | as `POST` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/{period_kind}/{period_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/{period_kind}/{period_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/me` | member with `mitglieder.selbst` | mitglieder |
| `PATCH /g/{slug}/register/me` | as `GET` | mitglieder |
| `POST /g/{slug}/register/me/contacts` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/contacts/{own_contact_id}` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/contacts/{own_contact_id}` | as `GET` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/relations` | member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/relations` | member with `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/relations/{relation_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/me/people` | member with `mitglieder.selbst` | mitglieder |
| `GET /g/{slug}/register/me/photo` | as `GET` | mitglieder |
| `POST /g/{slug}/register/me/photo` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/photo` | as `GET` | mitglieder |
| `GET /g/{slug}/register/me/people/{person_id}` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/people/{person_id}` | as `GET` | mitglieder |
| `POST /g/{slug}/register/me/people/{person_id}/contacts` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}` | as `GET` | mitglieder |
| `GET /g/{slug}/register/me/people/{person_id}/photo` | as `GET` | mitglieder |
| `POST /g/{slug}/register/me/people/{person_id}/photo` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/me/people/{person_id}/photo` | as `GET` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/consents` | member with `mitglieder.bearbeiten` | mitglieder |
| `PUT /g/{slug}/register/people/{person_id}/fields` | as `PUT` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/photo` | member with `mitglieder.lesen`; without the consent "Photo in Tutti" only with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/photo` | as `PUT` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/photo` | as `PUT` | mitglieder |
| `GET /g/{slug}/register/honour-catalog` | member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/honour-catalog` | member with `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/honour-catalog/defaults` | as `POST` | mitglieder |
| `PUT /g/{slug}/register/honour-catalog/order` | as `POST` | mitglieder |
| `PATCH /g/{slug}/register/honour-catalog/{honour_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/honour-catalog/{honour_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/honour-settings` | member with `mitglieder.lesen` | mitglieder |
| `PATCH /g/{slug}/register/honour-settings` | member with `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/honours` | member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours` | member with `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | member with `mitglieder.bearbeiten` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate` | as `POST` | mitglieder |
| `GET /g/{slug}/register/honours/honorary` | member with `mitglieder.lesen` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/honorary-status` | member with `mitglieder.bearbeiten` | mitglieder |
| `GET /g/{slug}/register/honours/due` | member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/honours/due.csv` | as `GET` | mitglieder |
| `POST /g/{slug}/register/honours/plan` | member with `mitglieder.bearbeiten` | mitglieder |
| `POST /g/{slug}/register/honours/award` | as `POST` | mitglieder |
| `POST /g/{slug}/register/honours/unplan` | as `POST` | mitglieder |
| `POST /g/{slug}/register/honours/topic` | member with `mitglieder.lesen` and `ausschuss.schreiben` | mitglieder |
| `GET /g/{slug}/register/qualifications` | member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/qualifications` | as `GET` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/qualifications` | member with `mitglieder.bearbeiten` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | as `GET` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof` | as `POST` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/teacher` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/teacher` | as `POST`; the hourly rate also needs `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/teacher` | as `POST` | mitglieder |
| `GET /g/{slug}/register/fee-kinds` | member with `mitglieder.beitraege` or `mitglieder.einrichten` | mitglieder |
| `POST /g/{slug}/register/fee-kinds` | member with `mitglieder.einrichten` | mitglieder |
| `PATCH /g/{slug}/register/fee-kinds/{fee_kind_id}` | as `POST` | mitglieder |
| `DELETE /g/{slug}/register/fee-kinds/{fee_kind_id}` | as `POST` | mitglieder |
| `GET /g/{slug}/register/fee-settings` | member with `mitglieder.beitraege` or `mitglieder.einrichten` | mitglieder |
| `PATCH /g/{slug}/register/fee-settings` | member with `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/joining-forms` | member with `mitglieder.lesen` | mitglieder |
| `PATCH /g/{slug}/register/joining-forms/{books_id}` | member with `mitglieder.einrichten` | mitglieder |
| `GET /g/{slug}/register/joining-forms/{books_id}/form.pdf` | member with `mitglieder.lesen` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/fees` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/people/{person_id}/fees` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/fees/{fee_id}` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/fees/{fee_id}` | as `GET` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/bank` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/bank` | as `GET` | mitglieder |
| `DELETE /g/{slug}/register/people/{person_id}/bank` | as `GET` | mitglieder |
| `PATCH /g/{slug}/register/people/{person_id}/bank/mandates/{books_id}` | as `GET` | mitglieder |
| `GET /g/{slug}/register/fee-runs` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}` | member with `mitglieder.beitraege` | mitglieder |
| `PATCH /g/{slug}/register/fee-runs/{fee_run_id}` | member with `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-runs/{fee_run_id}` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/preview` | member with `mitglieder.beitraege` | mitglieder |
| `PUT /g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}` | member with `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/close` | member with `mitglieder.beitraege`, not for AI assistants | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/cancel` | member with `mitglieder.beitraege`, not for AI assistants | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/file` | member with `mitglieder.beitraege`, not for AI assistants | mitglieder |
| `GET /g/{slug}/register/fee-runs/{fee_run_id}/debits` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-charges` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/fee-charges/bank-matches` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-charges/payments` | member with `mitglieder.beitraege` | mitglieder |
| `PATCH /g/{slug}/register/fee-charges/{fee_charge_id}` | member with `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-charges/{fee_charge_id}/payment` | member with `mitglieder.beitraege` | mitglieder |
| `POST /g/{slug}/register/fee-charges/{fee_charge_id}/waiver` | member with `mitglieder.beitraege` | mitglieder |
| `DELETE /g/{slug}/register/fee-charges/{fee_charge_id}/waiver` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/people/{person_id}/fee-account` | member with `mitglieder.beitraege` | mitglieder |
| `GET /g/{slug}/register/changes` | as `PUT` | mitglieder |
| `POST /g/{slug}/register/changes/{notice_id}/done` | as `PUT` | mitglieder |
| `GET /g/{slug}/accounting` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/settings` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/settings` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/checklist` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/vat-periods` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/vat-periods` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/vat-periods/{vat_period_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/tax-keys` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/ledger-accounts` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-accounts` | Member with `buchhaltung.einrichten` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-accounts/load-chart` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/ledger-groups` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/ledger-groups` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/proposal-accounts` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/proposal-accounts` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/money-accounts` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/money-accounts` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/money-accounts/{money_account_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/money-accounts/{money_account_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Member with `buchhaltung.lesen` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/cost-centers` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/cost-centers` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/cost-centers/{cost_center_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/cost-centers/{cost_center_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/recurring-entries` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/recurring-entries` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/skip` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/bank-rules` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/bank-rules` | Member with `buchhaltung.buchen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/bank-rules/{bank_rule_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances` | Member with `buchhaltung.lesen` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget` | Member with `buchhaltung.einrichten` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/budget-lines/{budget_line_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/budget-lines/{budget_line_id}` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/setup/donations` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations/signature` | Member with `buchhaltung.einrichten` | buchhaltung |
| `PUT /g/{slug}/accounting/setup/donations/signature` | Member with `buchhaltung.einrichten` | buchhaltung |
| `DELETE /g/{slug}/accounting/setup/donations/signature` | Member with `buchhaltung.einrichten` | buchhaltung |
| `GET /g/{slug}/accounting/setup/donations/sample` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/close` | Member with `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired` | Member with `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/import/analyze` | Member with `buchhaltung.einrichten` and `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/import/apply` | like `analyze` | buchhaltung |
| `GET /g/{slug}/accounting/sync` | member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/overview` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/search` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/budget` | Member with `buchhaltung.lesen` or `buchhaltung.budget` | buchhaltung |
| `GET /g/{slug}/accounting/reports/budget/export` | Member with `buchhaltung.lesen` or `buchhaltung.budget` | buchhaltung |
| `GET /g/{slug}/accounting/reports/annual` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/annual/export` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/spheres` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/reports/spheres/export` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/entries` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/entries` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/entries/{accounting_entry_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/entries/{accounting_entry_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/entries/{accounting_entry_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/book` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/reverse` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/entries/{accounting_entry_id}/events` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/entries/{accounting_entry_id}/events` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/money-accounts/{money_account_id}/ledger` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/documents` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/documents` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/documents/{accounting_document_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/documents/{accounting_document_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}/file` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/documents/{accounting_document_id}/events` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/documents/{accounting_document_id}/events` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions/{bank_transaction_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/candidates` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-transactions/{bank_transaction_id}/donation` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-imports` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/bank-imports` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/bank-imports/{bank_import_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `DELETE /g/{slug}/accounting/bank-imports/{bank_import_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/catch-up` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals/{accounting_proposal_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/proposals/{accounting_proposal_id}/candidates` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reject` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/reopen` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/confirm` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/proposals/{accounting_proposal_id}/link` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses` | Member with `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/sync` | member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/cost-centers` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/payout-details` | Member with `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/payout-details` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts` | Member with `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses/drafts` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `PATCH /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file` | Member with `buchhaltung.auslagen` | buchhaltung |
| `PUT /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file` | Member with `buchhaltung.auslagen` | buchhaltung |
| `POST /g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `PATCH /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `DELETE /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file` | Member with `buchhaltung.auslagen` | buchhaltung |
| `PUT /g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file` | Member with `buchhaltung.auslagen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-sheet.pdf` | member with `buchhaltung.auslagen`, `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben` | buchhaltung |
| `GET /g/{slug}/accounting/expenses` | Member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/members` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}` | Member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben` | buchhaltung |
| `PATCH /g/{slug}/accounting/expenses/{accounting_expense_claim_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file` | Member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben` | buchhaltung |
| `PUT /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/ask` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve-second` | Member with `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-back` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/reject` | Member with `buchhaltung.buchen` or `buchhaltung.freigeben` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/pay` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-out` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expense-payments` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/file` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/book` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donors` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors/people` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donors/{accounting_donor_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/donors/{accounting_donor_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/donors/{accounting_donor_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donations` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/entries` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/{accounting_donation_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `PATCH /g/{slug}/accounting/donations/{accounting_donation_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `DELETE /g/{slug}/accounting/donations/{accounting_donation_id}` | Member with `buchhaltung.buchen` | buchhaltung |
| `PUT /g/{slug}/accounting/donations/{accounting_donation_id}/entry` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/donations/{accounting_donation_id}/receipt` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donations/{accounting_donation_id}/events` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donations/{accounting_donation_id}/events` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/file` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/mail` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/file` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/cancel` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/mail` | Member with `buchhaltung.buchen` | buchhaltung |
| `GET /g/{slug}/accounting/locking` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/locking` | Member with `buchhaltung.festschreiben` | buchhaltung |
| `POST /g/{slug}/accounting/integrity` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audit-log` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audits` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/audits` | Member with `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}` | Member with `buchhaltung.lesen` | buchhaltung |
| `DELETE /g/{slug}/accounting/audits/{accounting_audit_id}` | Member with `buchhaltung.pruefen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/samples` | Member with `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/entries` | Member with `buchhaltung.lesen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark` | Member with `buchhaltung.pruefen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer` | Member with `buchhaltung.buchen` | buchhaltung |
| `POST /g/{slug}/accounting/audits/{accounting_audit_id}/close` | Member with `buchhaltung.pruefen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/report` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/accounting/audits/{accounting_audit_id}/receipts` | Member with `buchhaltung.lesen` | buchhaltung |
| `GET /g/{slug}/organisation/cash-registers` | Member with `organisation.eigene` | organisation |
| `GET /g/{slug}/organisation/cash-choices` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/cash-registers` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/cash-registers` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}` | Member with `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}` | Member with `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/counts` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `PUT /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `DELETE /g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/files/{cash_file_id}` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/sheet` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/split` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/confirm` | Member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/reopen` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/cash-registers/{cash_register_id}/events` | Member with `organisation.kasse` and `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/cash-registers/{cash_register_id}/events` | Member with `organisation.kasse` and `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/sheet` | Member with `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/articles` | Member with `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/drink-articles/{drink_article_id}` | Member with `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/drink-articles/{drink_article_id}` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/sources` | Member with `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/copy` | Member with `organisation.kasse` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/deliveries` | Member with `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}` | Member with `organisation.kasse` | organisation |
| `DELETE /g/{slug}/organisation/drink-deliveries/{drink_delivery_id}` | Member with `organisation.kasse` | organisation |
| `PUT /g/{slug}/organisation/projects/{project_id}/drinks/rest` | Member with `organisation.kasse` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/drinks/events` | Member with `organisation.kasse` and `organisation.lesen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/drinks/events` | Member with `organisation.kasse` and `organisation.lesen` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/feedback` | Member with `organisation.lesen`, or with `organisation.eigene` and assigned in the project; without `organisation.feedback` and not the lead only own entries | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/feedback` | as `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}` | as `GET` | organisation |
| `PATCH /g/{slug}/organisation/feedback/{feedback_id}` | as `GET`, a changed status needs `organisation.feedback` or the project lead | organisation |
| `DELETE /g/{slug}/organisation/feedback/{feedback_id}` | as `GET` | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/photo` | as `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/file` | as `GET` | organisation |
| `GET /g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/preview` | as `GET` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/feedback/merge` | Member with `organisation.feedback` or the project lead | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/unmerge` | Member with `organisation.feedback` or the project lead | organisation |
| `POST /g/{slug}/organisation/feedback/{feedback_id}/apply-to-template` | Member with `organisation.feedback` or the project lead, with `confirm: true` also `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates` | Member with `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/templates` | Member with `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates/{template_id}` | Member with `organisation.vorlagen` | organisation |
| `PUT /g/{slug}/organisation/templates/{template_id}` | Member with `organisation.vorlagen` | organisation |
| `DELETE /g/{slug}/organisation/templates/{template_id}` | Member with `organisation.vorlagen` | organisation |
| `GET /g/{slug}/organisation/templates/{template_id}/preview` | Member with `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/templates/{template_id}/projects` | Member with `organisation.vorlagen` and `organisation.schreiben` | organisation |
| `GET /g/{slug}/organisation/projects/{project_id}/people` | Member with `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/template` | Member with `organisation.vorlagen` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/copy` | Member with `organisation.schreiben`, with `requests: true` additionally `organisation.helfer` | organisation |
| `POST /g/{slug}/organisation/projects/{project_id}/shift` | Member with `organisation.schreiben` | organisation |
| `GET /g/{slug}/inventory/counts` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}` | Member with `inventar.schreiben` | inventar |
| `DELETE /g/{slug}/inventory/counts/{count_id}` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}/entries` | Member with `inventar.schreiben` | inventar |
| `GET /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}` | Member with `inventar.schreiben` | inventar |
| `PATCH /g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/scan` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/finish` | Member with `inventar.schreiben` | inventar |
| `POST /g/{slug}/inventory/counts/{count_id}/retire` | Member with `inventar.schreiben` | inventar |

---

## Core

### GET /api/v1/server

Describes the installation for the app's sign-in. Needs **no** token: the app calls this endpoint after the user has typed in the address of their server or scanned it as a QR code, and signs in with the details from it (see [Add a server and sign in](ablaeufe.md#adding-a-server-and-signing-in)).

- **Response `200`:** [`ServerInfo`](modelle.md#serverinfo). Contains no secrets and nothing about users or groups. The `mcp` field ([`McpInfo`](modelle.md#mcpinfo)) is `null` as long as `MCP_OIDC_CLIENT_ID` and `MCP_GATEWAY_URL` are empty; otherwise it names the address to enter (behind a gateway, the gateway's address and no client ID), the client ID, and the assistants, so the app can show members the same instructions as the profile page for connecting an AI assistant. `app_redirect_uri` is always `tutti://oauth`; the operator registers it with the identity provider. `languages` (`de`, `en`) and `default_language` (`DEFAULT_LANGUAGE`) name the languages of the API; the language is chosen with `Accept-Language`, see [Language](README.md#language).
- **Errors:** `404` (API switched off). An address where no Tutti is running also does not answer with `200` and valid `ServerInfo`; the app then reports "Kein Tutti-Server unter dieser Adresse" (no Tutti server at this address).

### GET /api/v1/demo/users

Lists the demo users the app can sign in as in a demo installation. Needs **no** token. Exists only with `DEMO_MODE`, see [Signing in to the demo](ablaeufe.md#signing-in-to-the-demo).

- **Role:** no sign-in. **Module:** Core.
- **Response `200`:** list of [`DemoUserInfo`](modelle.md#demouserinfo) in a fixed order.
- **Errors:** `404` without `DEMO_MODE` or without `OIDC_API_AUDIENCE` (the app then also does not see the `demo` flag in `GET /server`)

### POST /api/v1/demo/token

Issues an access token for a demo user, without signing in at the identity provider. The token is valid for 12 hours and is sent like any token as `Authorization: Bearer`. There is no refresh: after it expires, the app fetches a new token.

- **Role:** no sign-in. **Module:** Core.
- **Body:** [`DemoTokenRequest`](modelle.md#demotokenrequest)
- **Response `200`:** [`DemoToken`](modelle.md#demotoken)
- **Errors:** `404` without `DEMO_MODE` or without `OIDC_API_AUDIENCE`, `422` for an unknown user or a schema violation, `429` for too many sign-ins from the same address (limit "login", `Retry-After` gives the seconds)
- **Note:** The other routes accept the demo token only if the API is switched on (`OIDC_API_AUDIENCE` set, otherwise `404`) and `DEMO_MODE` applies (otherwise `401`). A token whose user no longer exists results in `401`.

### GET /api/v1/links/{code}

Resolves the code of a short link (QR code on a folder or score set). The app calls it after scanning a link of the server (`short_link_url` from `GET /server`), see [Scan a QR code](ablaeufe.md#scanning-a-qr-code). The code has 10 characters from `23456789ABCDEFGHJKMNPQRSTUVWXYZ`; upper and lower case, hyphens, and spaces do not matter.

- **Role:** member of the object's group with the read permission of the type (for `noten.score_set` the permission `noten.lesen`, for `inventar.item` `inventar.lesen`). **Module:** that of the type (`noten` or `inventar`). Types: `noten.score_set` (score set) and `inventar.item` (`kind_label` "Gegenstand", `api_path` `/api/v1/g/{slug}/inventory/items/{id}`). An item resolves only for members of its main group, not for groups it is shared with (`404`).
- **Response `200`:** [`LinkOut`](modelle.md#linkout). The call counts in the statistics as "opened via QR code" (`<module>.link_opens`, that is `noten.link_opens` or `inventar.link_opens`).
- **Errors:** `404` for an unknown code, a group the user is not a member of, a switched-off module, and a deleted object (all the same, so nothing is revealed about other groups), `403` without the permission of the type, `429` for more than 120 calls per minute and user (limit "links", shared with `…/qr`, `Retry-After` gives the seconds)

### GET /api/v1/links/{code}/qr

Draws the QR code of a short link, for example to display or share it.

- **Role, module, code:** as for `GET /links/{code}`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `format` | `svg`, `png` | Image type, default `svg` |
| `size` | number 64 to 2048 | Edge length of the PNG in pixels, default 512, no effect for `svg` |
| `sign` | boolean | Tutti sign in the middle (#1342), default `false`. For large codes on screen: the code then has the highest error correction and more modules. Printed small, the code without the sign reads better |

- **Response `200`:** `image/svg+xml` or `image/png`. Does **not** count as a call in the statistics.
- **Errors:** `404`, `403`, `429` as above, `422` if `format` or `size` is outside the range

### GET /api/v1/labels/layouts

Lists the label formats for `POST /g/{slug}/scores/labels`. Contains nothing about groups; only a token is required.

**Breaking change (#1275):** `label_width_mm` and `label_height_mm` are text instead of a number.

- **Role:** signed in. **Module:** Core.
- **Response `200`:** [`LayoutsOut`](modelle.md#layoutsout). Formats (`key`): `a4-3x8`, `a4-2x7`, `a4-4x10` (sheets), `roll-62x40`, `roll-29x90` (label printers).

### GET /api/v1/ping

Checks whether a token is accepted, for example right after sign-in.

- **Response `200`:** `{"status": "ok", "sub": "<subject of the user>"}`
- **Errors:** `401`, `404` (API switched off)

### GET /api/v1/me

The app's entry point: profile, groups with roles and modules. The app builds its navigation from it.

- **Response `200`:** [`Me`](modelle.md#me). `groups` contains only groups the user is a member of, sorted by name (German collation), without groups from accounts in the `deletion` state (those answer with `404` anyway). A group the user is not a member of appears nowhere. **App admins** (`is_admin`), on the other hand, see all groups of the instance (without accounts in the `deletion` state), even without membership. For each group they have all permissions in `permissions`, and `role` is `editor` if there is no membership.
- `role_names` lists, for each group, the user's roles for display (since 2026-12-05, #535): first Board, then the roles of the modules, then custom roles by name, "Member" only without any other role. `role` is only the level `editor`/`member` and knows neither the Board nor module roles, so the app shows `role_names`.
- `membership_id` names the user's own membership in each group (since 2026-12-27, #1347), the same id as in `GET /g/{slug}/members`. It is `null` for an app admin without a membership in the group.
- In the MCP server (AI assistant, #602) `groups[].permissions` leaves out the permissions an assistant never holds (`ausschuss.vertraulich`), for the app admin too; in the app and the API without an assistant they are listed as usual.
- `accent` is the user's accent color from the fixed palette (`petrol`, `red`, `orange`, `yellow`, `blue`, `purple`). If they have not chosen one, the installation's applies; unknown values become `petrol`. It can be changed with [`PATCH /me`](#patch-apiv1me).
- `color_mode` (`light`, `dark`, `system`, `null`), `language` (`de`, `en`, `null`) and `start_group` (slug of the group the start page opens right away, otherwise `null`) are new optional fields (#922). `null` means: no choice of their own, the device or browser decides and the start page shows the list of groups. They are changed with `PATCH /me` and `PUT /g/{slug}/profile/start-group`.
- `score_columns` are the fields the user sees in the score list next to the title: a list of `composer`, `arranger`, `publisher`, `genre`, `difficulty`, `gema_work_number`, `duration`, `status`, `archive_number`, `storage_location`. `null` means the default (composer and status), an empty list means "title only".
- `show_recordings` says whether "My folder" shows the link to the recording for each piece (#530). The user chooses this on the folder page in the web app; the choice applies on all devices.
- `avatar_path` is a path (`/api/v1/me/avatar?v=<checksum>`) that the app fetches with the same token. The checksum changes with the image, so the app can cache it.
- `onboarding` says whether the app should guide a new user to their profile (#534): with `pending` `true` it shows the hint, with `state` `welcome` as a welcome with "Set up profile", "Later", and "Skip", with `open` discreetly. The state applies to web and apps together.
- **Errors:** `401`, `404` (API switched off)

### PATCH /api/v1/me

Changes the user's personal settings (#922): accent color, color mode, and language. They belong to the account, so they apply on every device and in the web interface.

- **Role:** signed in. **Module:** Core.
- **Body:** [`MePatch`](modelle.md#mepatch). Only the fields that are sent change; the others stay. An explicit `null` takes the choice back for `color_mode` and `language` (the device or browser decides again). The accent color cannot be taken back.
- **Response `200`:** [`Me`](modelle.md#me) after the change, like `GET /me`.
- **Errors:** `401`, `404` (API switched off), `422` for an accent color that is not in the palette, for `accent: null`, and for a `color_mode` or `language` other than those listed. On `422` nothing changes, not even another field of the same request.
- The language stored at the user applies only to the web interface. The API keeps answering in the language of `Accept-Language` (see [Language](README.md#language)).

### GET /api/v1/me/avatar

The user's own profile picture.

- **Response `200`:** the image (`image/png`, `image/jpeg`, or `image/webp`) with `ETag`. With `If-None-Match`, the server answers `304` without content.
- **Errors:** `404` without a profile picture (the app then shows initials)

### PUT /api/v1/me/avatar

Uploads an own profile picture and replaces an earlier one (#611). It takes precedence over the picture of the sign-in service and Gravatar, no login replaces it. Tutti checks the content and shrinks the picture to at most 256 px, a smaller one stays small.

- **Role:** signed in. **Module:** core.
- **Body:** `multipart/form-data` with the field `file`, PNG, JPEG or WebP, at most 1 MB, no SVG
- **Response `200`:** [`AvatarOut`](modelle.md#avatarout) with the path of the new picture
- **Errors:** `401`, `404` (uploading switched off with `PROFILE_PICTURE_UPLOAD=false`), `422` (too large, not a PNG, JPEG or WebP file, damaged, too many pixels), `429` (upload limit)

### DELETE /api/v1/me/avatar

Removes the picture the member uploaded. The next login fetches the picture of the sign-in service or Gravatar again. Works with uploading switched off, too.

- **Role:** signed in. **Module:** core.
- **Response `204`:** no content
- **Errors:** `401`, `404` (no uploaded picture)

### PUT /api/v1/me/onboarding

Saves a choice in onboarding (#534): later, set up, or skipped. Web and apps share the state; a hint dismissed in the app no longer appears in the web app either.

- **Role:** signed in. **Module:** Core.
- **Body:** [`OnboardingInput`](modelle.md#onboardinginput)
- **Response `200`:** [`OnboardingInfo`](modelle.md#onboardinginfo). `open` does not bring back a finished onboarding (`done`, `skipped`); the response then shows the unchanged state. If the user adds an instrument in the web app, onboarding ends by itself with `done`.
- **Errors:** `401`, `404` (API switched off), `422` for a value other than `open`, `done`, or `skipped`

### GET /api/v1/me/calendar

Calendar subscription by secret link (#604): state of the user's own link and the kinds of entries the user can choose. The link itself is never in this response.

- **Role:** signed in, each user for themselves. **Module:** Core, no module needs to be enabled.
- **Response `200`:** [`CalendarInfo`](modelle.md#calendarinfo). `kinds` lists the kinds offered to the user: those of the modules at least one of their groups has enabled and for which they have the permission there. General meetings (`ausschuss.assemblies`) need no permission, only the membership and the committee module switched on (#1223). Without a link `exists` is `false` and `selected` is `false` everywhere.
- **Errors:** `401`, `404` if the operator has switched the calendar subscription off (`CALENDAR_FEEDS_ENABLED=false`; `calendar_feed` is then also missing from `features` of `GET /server`)

### POST /api/v1/me/calendar

Creates the link or creates it anew. A new link makes the old one invalid at once; the subscription in the calendar must then be set up again.

- **Role:** signed in. **Module:** Core.
- **Body (optional):** [`CalendarLinkInput`](modelle.md#calendarlinkinput) with `kinds`. Without `kinds` a new link gets only the own tasks and the general meetings (`organisation.tasks`, `ausschuss.tasks`, `ausschuss.assemblies`, as far as offered), an existing link keeps its choice.
- **Response `201`:** [`CalendarLink`](modelle.md#calendarlink): the state as in `GET`, plus `url` (https) and `webcal_url`. The link is **only in this response**; the server stores only a hash. The app shows or hands it over at once (see [Subscribing to the calendar](ablaeufe.md#subscribing-to-the-calendar)).
- **Errors:** `401`, `404` while the calendar subscription is off, `422` for a kind that is not offered to the user. `errors` names the place in the list (`kinds.1`)

### PUT /api/v1/me/calendar/kinds

Changes what the calendar shows. The link stays the same; the calendar picks up the choice at its next refresh.

- **Role:** signed in. **Module:** Core.
- **Body:** [`CalendarKindsInput`](modelle.md#calendarkindsinput), `kinds` may be empty (the calendar then stays empty).
- **Response `200`:** [`CalendarInfo`](modelle.md#calendarinfo). Kinds chosen earlier that are not offered right now (the permission is missing for the time being) stay stored and appear again once the permission is back.
- **Errors:** `401`, `404` without a link or while the calendar subscription is off, `422` for an unknown kind or one that is not offered. `errors` names the place in the list (`kinds.1`)

### DELETE /api/v1/me/calendar

Deletes the link and the choice. The calendar then gets no more entries; the user removes the subscription there themselves.

- **Role:** signed in. **Module:** Core.
- **Response `204`**, also if there was no link.
- **Errors:** `401`, `404` while the calendar subscription is off

The calendar itself is **not** an API endpoint: `GET /calendar/{token}.ics` lies outside `/api/v1`, needs no sign-in (the token in the path is the access), returns `text/calendar` with `ETag` (`304` for `If-None-Match`), is limited to 120 fetches per hour per link (failed attempts per address) and answers `404` for an invalid link. It is therefore not in the OpenAPI schema. Entries hold only title, day or time, place, group and a link to Tutti. Confidential matters of the committee are never in them, not even the own task about a confidential item (`GET …/committee/mine/tasks` names it). Members without `ausschuss.lesen` get a general meeting from the day its invitation was published (`published_on`), or with the closed minutes, as with `GET …/committee/assemblies`, and without a link; with the permission it is in the calendar while it is being planned. The server checks the permissions anew at every fetch.

### GET /api/v1/g/{slug}/ping

Checks whether the user has access to the group and names their role.

- **Response `200`:** `{"slug": "<slug>", "role": "member" | "editor"}`
- **Errors:** `404` (no membership and not an app admin). An app admin without membership gets `200` with `role` `editor`, as in `GET /me`. For permissions, `permissions` from `GET /me` counts.

### PUT /api/v1/g/{slug}/profile/start-group

Makes this group the user's start group or takes that back (#255, #922). The start page then opens this group right after sign-in. `start_group` in `GET /me` shows the state.

- **Role:** Member. **Module:** Core.
- **Body:** [`StartGroupIn`](modelle.md#startgroupin)
- **Response `200`:** [`StartGroupOut`](modelle.md#startgroupout) with the state afterwards. `start: false` only takes effect while this group is the start group; if another one is, it stays, and the response is `start: false`.
- **Errors:** `401`, `404` (no membership, foreign group), `422` (`start` missing or not a boolean)

### GET /api/v1/g/{slug}/profile/instruments

The instruments the member plays in this group (#922). "My folder" is based on them.

- **Role:** Member. **Module:** Core.
- **Response `200`:** list of [`OwnInstrumentOut`](modelle.md#owninstrumentout), in the order of the instruments, then tuning and part.
- **Errors:** `401`, `404` (no membership, foreign group)

### POST /api/v1/g/{slug}/profile/instruments

Adds an instrument to the own profile in this group (#922). It is a step of the onboarding (#534): with the instrument the onboarding can end (`done`).

- **Role:** Member. **Module:** Core.
- **Body:** [`OwnInstrumentIn`](modelle.md#owninstrumentin). Tuning and part do not apply to the score and are ignored there.
- **Response `201`:** [`OwnInstrumentOut`](modelle.md#owninstrumentout) for a new entry. If the member already has exactly this entry, it is kept and the server answers `200` with it.
- **Errors:** `401`, `404` (no membership, foreign group, unknown instrument), `422` (invalid ID, tuning or part too long)

### GET /api/v1/g/{slug}/profile/instruments/options

The instruments a member can choose from for their profile, in score order (#922). The shared list `GET /g/{slug}/instruments` requires a write right in the score archive or the inventory, adding an own instrument does not, hence this separate list.

- **Role:** Member. **Module:** Core.
- **Response `200`:** list of [`InstrumentOptionOut`](modelle.md#instrumentoptionout)
- **Errors:** `401`, `404` (no membership, foreign group)

### DELETE /api/v1/g/{slug}/profile/instruments/{member_instrument_id}

Removes an instrument from the own profile (#922).

- **Role:** Member. **Module:** Core.
- **Path:** `member_instrument_id` is the `id` of an entry from `GET …/profile/instruments`.
- **Response `204`:** no content
- **Errors:** `401`, `404` (no membership, foreign group, the entry does not exist or belongs to another member)

### PUT /api/v1/g/{slug}/profile/columns

Stores which fields the score list shows next to the title (#922). The choice belongs to the user and applies in all groups and on all devices; `score_columns` in `GET /me` shows it.

- **Role:** Member. **Module:** `noten`.
- **Body:** [`ScoreColumnsIn`](modelle.md#scorecolumnsin). Unknown keys are dropped (not an error), repeated ones too. An empty list means "title only", `null` goes back to the default (composer and status).
- **Response `200`:** [`ScoreColumnsIn`](modelle.md#scorecolumnsin) with what is stored: the known keys in column order, `null` for the default.
- **Errors:** `401`, `404` (no membership, foreign group, module `noten` off), `422` (`columns` missing or not a list of text)

### GET /api/v1/g/{slug}/overview

Lists the tiles of the overview of the group, sorted into areas (#668): everything the user may open in this group. The start page on the web has shown no tiles since #1365 but the member's own things from [`GET …/mine/blocks`](#get-apiv1gslugmineblocks). The tile `calendar` (calendar subscription) in the area `mine` exists only here: on the web the profile leads there, its `path` is `/profile/calendar` (#1364).

**Breaking change (#1285):** `order` of an area is called `position`.

- **Role:** member. **Module:** Core.
- **Query:** `include_hidden` (boolean, default `false`): include hidden tiles.
- **Response `200`:** list of [`OverviewAreaOut`](modelle.md#overviewareaout) in the order of the sidebar (#735: "Für mich", modules, "Ausleihe", "Weiteres"), the tiles of an area in the member's own order (#672). Only tiles of enabled modules that the user may open appear (the tiles "Statute" and "General meetings" also without `ausschuss.lesen`, for holders of the statute rights); areas without a tile are left out. Tiles the member hid are left out by default (`hidden` is then always `false`, older apps keep working unchanged; an area whose tiles are all hidden is left out too). With `include_hidden=true` they are in the list with `hidden: true`, for the edit mode of the app (for example dimmed) so they can be shown again. The order of the list is what counts; `position` of the areas rises along the list and is the position in that order, not a fixed value of the area. The member's own things (issued equipment, own tasks) are in the area `mine` as long as there is something. Titles and descriptions follow `Accept-Language`. The tile `addresses` ("Adressbuch", #1435) is in the area of the committee after "Schreiben", in a group without the committee in the area of the accounting.
- **Paths:** `path` is relative to the group (`/music`); the web path has `/g/{slug}` in front.
- **Icons:** `icon` is the name of a Bootstrap Icons icon without prefix (`file-music`). The apps map it to a symbol of their own (SF Symbols, Material); an unknown name gets a neutral symbol.
- **Keys:** `key` of area and tile is stable and never reused for another meaning; title and path may change.
- **Errors:** `404` (no membership and not an app admin).

### PUT /api/v1/g/{slug}/overview/preferences

Sets the member's own layout of the overview in this group as a whole (#672): order the tiles of each area, hide tiles. The order of the areas is fixed (#735). The layout belongs to the membership and applies to this group only. The web shows no tiles any more since #1365, the layout only takes effect here; the blocks of the start page have their own (`PUT …/mine/blocks/preferences`).

- **Role:** member. **Module:** Core.
- **Body:** [`OverviewPreferencesIn`](modelle.md#overviewpreferencesin).
- **Response `200`:** [`OverviewAreaOut`](modelle.md#overviewareaout), like `GET /g/{slug}/overview?include_hidden=true`, with the new tile layout; hidden tiles are included because the app is in its edit mode and needs them. Keys that are not named (new modules too) follow behind their default predecessor.
- **Permissions:** keys the member does not have right now (module off, no permission) are stored and ignored until they come back. A layout never grants a permission.
- **Errors:** `401`, `404` (no membership, also for the app admin without membership, who has no layout of their own), `422` for a key of the wrong shape (lower case, digits, `-`, `_`, at most 40 characters) or lists that are too long (at most 50 areas in `tiles`, 100 tiles per area, 500 hidden); nothing is stored then. `errors` names the list or the place in it, e.g. `tiles.music.1` or `hidden.2`.

### DELETE /api/v1/g/{slug}/overview/preferences

Resets the member's layout of the overview of this group to the default (#672): order of the modules, nothing hidden.

- **Role:** member. **Module:** Core.
- **Response `200`:** [`OverviewAreaOut`](modelle.md#overviewareaout), like `GET /g/{slug}/overview?include_hidden=true`. Without a stored layout nothing changes.
- **Errors:** `401`, `404` as for `PUT`.

### GET /api/v1/g/{slug}/mine/tasks

Lists the member's own open tasks from all modules of the group in one list (#597): tasks of the organisation and of the committee. The list is sorted by due day, tasks without a due day come last. It only reads; ticking off and notes stay with the module the task belongs to (`path` names its page, `module` and `id` identify the task for endpoints of the module). A module contributes only when the group has switched it on and the member has its own permission: `organisation.eigene` for the organisation, `ausschuss.eigene` for the committee. The text of an agenda item never comes from the committee.

- **Role:** any member of the group. **Module:** Core.
- **Response `200`:** [`PersonalTasksOut`](modelle.md#personaltasksout). With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed (#1064).
- **Errors:** `401`, `404` without membership (also for the app admin and service user without membership) and when no module of the group gives the member tasks (module switched off or the own permission missing).

### GET /api/v1/g/{slug}/mine/blocks

Lists the blocks of the start page "For me" with the member's own open things (#1365): tasks, next shifts, open signatures, own expenses with a question and drafts, issued equipment without a confirmed receipt, and the folder. The start page on the web shows the same blocks but leaves out those without an entry.

- **Role:** any member of the group. **Module:** Core.
- **Query:** `include_hidden` (boolean, default `false`): include hidden blocks, then with `hidden: true`.
- **Response `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), the blocks in the member's order, empty ones too (`total` is `0` then). A block is missing when the group has switched its module off or the member lacks the permission: `tasks` as in `GET …/mine/tasks`, `shifts` with `organisation.eigene`, `signatures` with `ausschuss.eigene`, `expenses` with `buchhaltung.auslagen`, `receipts` with `inventar.eigene`, `folder` with `noten.lesen`. With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed.
- **Entries:** every block names at most 5 entries and the number of all in `total`. The whole list is behind `more_path` (web page), for apps in the endpoints of the modules, e.g. `GET …/mine/tasks` or `GET …/inventory/mine`.
- **Errors:** `401`, `404` without membership (also for the app admin and service user without membership, who have no own things).

### PUT /api/v1/g/{slug}/mine/blocks/preferences

Sets the member's own layout of the start page "For me" in this group as a whole (#1365): order and hide blocks. The layout belongs to the membership and applies to this group only; the web and the apps share it. It is independent of the layout of the tiles (`…/overview/preferences`).

- **Role:** any member of the group. **Module:** Core.
- **Body:** [`HomePreferencesIn`](modelle.md#homepreferencesin).
- **Response `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), like `GET …/mine/blocks?include_hidden=true`. Blocks missing from `blocks` (new ones too) follow behind their default predecessor.
- **Permissions:** keys of blocks the member does not have right now (module off, no permission) are stored and ignored until the block comes back. A layout never grants a permission.
- **Errors:** `401`, `403` (account read-only), `404` without membership, `422` for a key of the wrong shape (lower case, digits, `-`, `_`, at most 40 characters) or more than 50 keys per list; nothing is stored then.

### DELETE /api/v1/g/{slug}/mine/blocks/preferences

Resets the member's layout of the start page "For me" of this group to the default (#1365): tasks, shifts, signatures, expenses, confirm receipt, folder, nothing hidden.

- **Role:** any member of the group. **Module:** Core.
- **Response `200`:** [`HomeBlocksOut`](modelle.md#homeblocksout), like `GET …/mine/blocks?include_hidden=true`. Without a stored layout nothing changes.
- **Errors:** `401`, `403`, `404` as for `PUT`.

### Instruments

The **instrument list** applies to the whole installation and steers part recognition and the lineup (#920). Two sets of endpoints maintain it with the same functions as the web interface: those of the **group** (`/g/{slug}/instruments`) and those of the **app admin** (`/admin/instruments`, outside any group, `403` for everyone else). Errors of the shared functions come as `409` with `already_exists` (name or synonym taken) or `in_use` (instrument still in use) and as `422` (a tuning in the name such as "Klarinette in B", it belongs to the part). An unknown instrument, synonym or `after` is `404`.

Whoever may maintain the list (`noten.schreiben`, the group administrator while the module Noten is off) may, in the group, read the list, add and delete synonyms of its account and, as long as the installation has a single account, add, order and sort instruments into a register. With several accounts only the app admin maintains the list itself (`403`, `can_add` is `false`). A group sees the standard synonyms and those of its account (`scope` = `standard` or `own`), never those of another account. The app admin sees and maintains only the standard synonyms, they apply in every account.

### GET /api/v1/g/{slug}/instruments

Reads the instrument list in score order with the synonyms that apply to the account of the group. Whoever only writes in the inventory chooses the instrument of an item from it (`instrument_id`, #1398), `can_add` is `false` then.

**Breaking change (#1275):** `sort_order` is called `position`.

- **Role:** member with `noten.schreiben`, the group administrator while the module Noten is off, or with `inventar.schreiben` while the module Inventar is on. **Module:** Core.
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Errors:** `403` without the permission, `404` for non-members

### POST /api/v1/g/{slug}/instruments

Adds an instrument at a place of the list.

- **Role:** member with `noten.schreiben`, the group administrator while the module Noten is off, only with a single account. **Module:** Core.
- **Body:** [`InstrumentCreateIn`](modelle.md#instrumentcreatein)
- **Response `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `403` with several accounts, `409` (name taken), `422` (name with a tuning), `404` for an unknown `after`

### PUT /api/v1/g/{slug}/instruments/order

Saves a new order of the list. Instruments missing from `ids` follow behind in their order.

- **Role:** like `POST /g/{slug}/instruments`. **Module:** Core.
- **Body:** [`InstrumentOrderIn`](modelle.md#instrumentorderin)
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Errors:** `403` with several accounts, `422` for an unknown or repeated id. `errors` names the place in the list (`ids.1`)

### POST /api/v1/g/{slug}/instruments/{instrument_id}/move

Moves an instrument one place up or down. The first and the last stay where they are.

- **Role:** like `POST /g/{slug}/instruments`. **Module:** Core.
- **Body:** [`InstrumentMoveIn`](modelle.md#instrumentmovein)
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Errors:** `403` with several accounts, `404`

### PATCH /api/v1/g/{slug}/instruments/{instrument_id}

Changes the register of an instrument.

- **Role:** like `POST /g/{slug}/instruments`. **Module:** Core.
- **Body:** [`InstrumentSectionIn`](modelle.md#instrumentsectionin)
- **Response `200`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `403` with several accounts, `404`, `422` for an unknown register

### POST /api/v1/g/{slug}/instruments/{instrument_id}/synonyms

Adds a spelling that applies in the account of the group. If it carries a tuning ("Klarinette in B"), the synonym remembers it.

- **Role:** member with `noten.schreiben`, the group administrator while the module Noten is off, also with several accounts. **Module:** Core.
- **Body:** [`SynonymIn`](modelle.md#synonymin)
- **Response `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `409` when an instrument or a synonym that applies there has the spelling already (case ignored), `404`

### DELETE /api/v1/g/{slug}/instruments/{instrument_id}/synonyms/{synonym_id}

Deletes a synonym of the account of the group. Standard synonyms and synonyms of other accounts stay and answer `404`.

- **Role:** member with `noten.schreiben`, the group administrator while the module Noten is off. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `404`

### GET /api/v1/admin/instruments

Reads the instrument list with the standard synonyms.

- **Role:** app admin. **Module:** Core.
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout), `can_add` is always `true`
- **Errors:** `401`, `403`

### POST /api/v1/admin/instruments

Adds an instrument at a place of the list.

- **Role:** app admin. **Module:** Core.
- **Body:** [`InstrumentCreateIn`](modelle.md#instrumentcreatein)
- **Response `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `403`, `409` (name taken), `422` (name with a tuning), `404` for an unknown `after`

### PUT /api/v1/admin/instruments/order

Saves a new order of the list, like `PUT /g/{slug}/instruments/order`.

- **Role:** app admin. **Module:** Core.
- **Body:** [`InstrumentOrderIn`](modelle.md#instrumentorderin)
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Errors:** `403`, `422` for an unknown or repeated id. `errors` names the place in the list (`ids.1`)

### POST /api/v1/admin/instruments/{instrument_id}/move

Moves an instrument one place up or down.

- **Role:** app admin. **Module:** Core.
- **Body:** [`InstrumentMoveIn`](modelle.md#instrumentmovein)
- **Response `200`:** [`InstrumentListOut`](modelle.md#instrumentlistout)
- **Errors:** `403`, `404`

### PATCH /api/v1/admin/instruments/{instrument_id}

Renames an instrument for all groups and/or changes its register.

- **Role:** app admin. **Module:** Core.
- **Body:** [`InstrumentUpdateIn`](modelle.md#instrumentupdatein), at least one field
- **Response `200`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `403`, `409` (name taken), `422` (name with a tuning), `404`, `422` also without a field

### DELETE /api/v1/admin/instruments/{instrument_id}

Deletes an instrument that no file and no member uses.

- **Role:** app admin. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `403`, `409` while the instrument is in use, `404`

### POST /api/v1/admin/instruments/{instrument_id}/synonyms

Adds a standard synonym that applies in every account. The spelling must not exist anywhere, not even in an account (the refusal does not say whose it is).

- **Role:** app admin. **Module:** Core.
- **Body:** [`SynonymIn`](modelle.md#synonymin)
- **Response `201`:** [`InstrumentOut`](modelle.md#instrumentout)
- **Errors:** `403`, `409`, `404`

### DELETE /api/v1/admin/instruments/{instrument_id}/synonyms/{synonym_id}

Deletes a standard synonym. Synonyms of an account belong to its owners and answer `404`.

- **Role:** app admin. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `403`, `404`

### App administration

The **app administration** belongs to the app admin of the installation (#921): accounts, new groups, quota profiles and the shared catalog. Since #970 the routes that only read exist too: all groups, one account with its usage, the figures of all accounts and the general data of the installation. The endpoints lie below `/admin`, outside any group, and call the same functions as the pages below `/admin` in the web interface. Anyone who is not an app admin gets `403`, without a token `401`. Errors of the shared functions come as `422`, or as `409` when the state is in the way (name taken, last owner, still in use), an unknown object is `404`. **Deleting an account for good** and the **factory reset** exist only in the web interface: they remove data for good. Through the API `PATCH /admin/accounts/{account_id}` sets the state `deletion`. There are no tools for the MCP server, it reaches only routes below a group.

### GET /api/v1/admin/accounts

Lists all accounts by name, with owners, groups and quota.

- **Role:** app admin. **Module:** Core.
- **Response `200`:** list of [`AdminAccountOut`](modelle.md#adminaccountout)
- **Errors:** `401`, `403`

### GET /api/v1/admin/accounts/{account_id}

One account with owners, groups, quota, usage of all counters, the history of the last 90 days and its exports, as the page of the account under `/admin/accounts/{id}` shows it (#970).

- **Role:** app admin. **Module:** Core.
- **Response `200`:** [`AdminAccountDetailOut`](modelle.md#adminaccountdetailout)
- **Errors:** `401`, `403`, `404` for an unknown id

### POST /api/v1/admin/accounts

Creates an account with its first owner. The owner must have logged in before.

- **Role:** app admin. **Module:** Core.
- **Body:** [`AccountCreateIn`](modelle.md#accountcreatein)
- **Response `201`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Errors:** `403`, `422` (no user with this address, invalid name)

### POST /api/v1/admin/accounts/import

Creates a new account from the ZIP of an account export. The import cannot be undone; what could not be taken over is listed in `notes`.

- **Role:** app admin. **Module:** Core.
- **Body:** `multipart/form-data` with the file in the field `file` and optionally `owner_email` (the owner, the caller when left out)
- **Response `201`:** [`AccountImportOut`](modelle.md#accountimportout)
- **Size:** up to 4 GB, regardless of `MAX_UPLOAD_MB`. Invalid colors or fonts of the print design are replaced by the default and named in `notes`.
- **Errors:** `403`, `413` (too large, without an app admin already above `MAX_UPLOAD_MB`), `422` (not a ZIP, not an export of Tutti, unknown owner)

### PATCH /api/v1/admin/accounts/{account_id}

Renames an account and/or sets its state (`active`, `read_only`, `deletion`).

- **Role:** app admin. **Module:** Core.
- **Body:** [`AccountUpdateIn`](modelle.md#accountupdatein), at least one field
- **Response `200`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Errors:** `403`, `404`, `422` (invalid name, name of a further legal entity of the account or no field)

### POST /api/v1/admin/accounts/{account_id}/groups

Hangs a group on the account. The pieces of its score sets move along, the old and the new account do not see each other's catalog. Member records and accounting stay with the old account: both modules are off in the group afterwards, its members and their roles stay (#1041). The history of member records and accounting goes to another group of the old account. Inventory shares between the group and the groups of the old account end with the move.

- **Role:** app admin. **Module:** Core.
- **Body:** [`AccountGroupMoveIn`](modelle.md#accountgroupmovein)
- **Response `200`:** [`AdminAccountOut`](modelle.md#adminaccountout), the target account
- **Errors:** `403`, `409` with `in_use` (last group of an account with member records or accounting), `already_lent` (something is still issued through a share between the group and a partner group, #1189, `message` gives only the number) or `conflict` (the group has just moved already), `404` (unknown account or group)

### POST /api/v1/admin/accounts/{account_id}/owners

Makes a user an owner of the account.

- **Role:** app admin. **Module:** Core.
- **Body:** [`AccountOwnerIn`](modelle.md#accountownerin)
- **Response `201`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Errors:** `403`, `422` (no user with this address), `404`

### DELETE /api/v1/admin/accounts/{account_id}/owners/{user_id}

Takes an owner away. The last one stays.

- **Role:** app admin. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `403`, `409` with `last_owner` (last owner), `404` (unknown account, or the user is no owner)

### PUT /api/v1/admin/accounts/{account_id}/quota

Sets the quota profile of the account and own limits that win over the profile. The limits apply only with `QUOTAS_ENABLED`.

- **Role:** app admin. **Module:** Core.
- **Body:** [`AccountQuotaIn`](modelle.md#accountquotain)
- **Response `200`:** [`AdminAccountOut`](modelle.md#adminaccountout)
- **Errors:** `403`, `422` (limit not allowed), `404` (account or profile). `errors` names the limit, e.g. `overrides.members`

### GET /api/v1/admin/groups

Lists all groups of the installation by name, like the page under `/admin/groups`, without the groups of accounts in the `deletion` state (#970).

- **Role:** app admin. **Module:** Core.
- **Response `200`:** list of [`AdminGroupOut`](modelle.md#admingroupout)
- **Errors:** `401`, `403`

### GET /api/v1/admin/stats

The figures of all accounts by name, like the page under `/admin/stats`: numbers only, never titles or names of people. The values come from the nightly table, they are at most a day old (#970).

- **Role:** app admin. **Module:** Core.
- **Response `200`:** list of [`AdminAccountStatsOut`](modelle.md#adminaccountstatsout)
- **Errors:** `401`, `403`

### GET /api/v1/admin/general

The general data of the installation, like the page under `/admin/general`: name, address, sign-in provider, version with changes, source code and licence, and the state of the email relay, never its password (#970). Sending a test email stays in the web interface.

- **Role:** app admin. **Module:** Core.
- **Response `200`:** [`AdminGeneralOut`](modelle.md#admingeneralout)
- **Errors:** `401`, `403`

### POST /api/v1/admin/groups

Creates a group with the standard roles. The caller becomes its first member with the editor role (`editor`) and takes the first members in afterwards.

- **Role:** app admin. **Module:** Core.
- **Body:** [`GroupCreateIn`](modelle.md#groupcreatein)
- **Response `201`:** [`AdminGroupOut`](modelle.md#admingroupout)
- **Errors:** `403`, `422` (slug empty, unknown account), `409` with `already_exists` (slug taken) or `quota_exceeded` when the account may not have another group. `errors` names `slug` even when the short name was made from `name`

### GET /api/v1/admin/quota-profiles

Lists the quota profiles by name.

- **Role:** app admin. **Module:** Core.
- **Response `200`:** list of [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Errors:** `401`, `403`

### POST /api/v1/admin/quota-profiles

Creates a quota profile. A limit without a value is unlimited.

- **Role:** app admin. **Module:** Core.
- **Body:** [`QuotaProfileIn`](modelle.md#quotaprofilein)
- **Response `201`:** [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Errors:** `403`, `409` (name taken), `422` (name empty, limit not allowed)

### PUT /api/v1/admin/quota-profiles/{profile_id}

Replaces a profile. Accounts with this profile get the new limits at once.

- **Role:** app admin. **Module:** Core.
- **Body:** [`QuotaProfileIn`](modelle.md#quotaprofilein)
- **Response `200`:** [`QuotaProfileOut`](modelle.md#quotaprofileout)
- **Errors:** `403`, `409` (name taken), `422`, `404`

### DELETE /api/v1/admin/quota-profiles/{profile_id}

Deletes a profile. Accounts that had it are unlimited afterwards.

- **Role:** app admin. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `403`, `404`

### GET /api/v1/admin/catalog

Lists the reference pieces of the shared catalog by title. The search ignores case and accents.

- **Role:** app admin. **Module:** Core.
- **Parameters:** `q` (search text, empty for all)
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CatalogListOut`](modelle.md#cataloglistout)
- **Errors:** `401`, `403`

### POST /api/v1/admin/catalog

Adds a reference piece.

- **Role:** app admin. **Module:** Core.
- **Body:** [`CatalogPieceIn`](modelle.md#catalogpiecein)
- **Response `201`:** [`CatalogPieceOut`](modelle.md#catalogpieceout)
- **Errors:** `403`, `422` (title missing)

### PUT /api/v1/admin/catalog/{piece_id}

Replaces a reference piece; a field left out is emptied. Copies that accounts already have stay.

- **Role:** app admin. **Module:** Core.
- **Body:** [`CatalogPieceIn`](modelle.md#catalogpiecein)
- **Response `200`:** [`CatalogPieceOut`](modelle.md#catalogpieceout)
- **Errors:** `403`, `422` (title missing), `404` (also for the piece of an account)

### DELETE /api/v1/admin/catalog/{piece_id}

Deletes a reference piece that no score set uses.

- **Role:** app admin. **Module:** Core.
- **Response `204`:** empty
- **Errors:** `403`, `409` (still in use in score sets), `404`

### Accounts

An **account** is the customer, usually a club, and owns one or more groups. Accounts are created by the app admin (web interface or `POST /admin/accounts`, see “App administration”). The endpoints in this section are for the **owners** of an account: anyone who is not an owner gets `404`, as if the account did not exist. In an account in the `read_only` state, every write request in its groups answers with `403` (`GET /me` shows this per group as `read_only`); reading and export continue to work. An account in the `deletion` state hides its groups (`404`).

### GET /api/v1/accounts

Lists the accounts the user owns.

- **Role:** account owner. **Module:** Core.
- **Response `200`:** list of [`AccountOut`](modelle.md#accountout), by name. `usage` gives all counters of the account with limit and fill level, `leading_groups` the modules that run in one group of the account only.

### PUT /api/v1/accounts/{account_id}/modules/{key}/group

Makes another group of the account the leading group of a module that belongs to the whole club and runs in one group only (#691, so far only `buchhaltung`). The module goes off in the old group and on in the new one, the data stays with the account. From then on the roles of the new group decide who sees it. When no group has the module yet, it is switched on in the named one. When the body names the group that already leads the module, the only change is that it is on there. When several legal entities keep books of their own (#1390), the group leads those it belongs to, the others stay as they are.

- **Role:** account owner or app admin. **Module:** Core.
- **Parameters:** `key` in the path is the key of the module.
- **Body:** [`LeadingGroupIn`](modelle.md#leadinggroupin).
- **Response `200`:** list of [`LeadingGroupOut`](modelle.md#leadinggroupout), the state after the change.
- **Errors:** `401`, `403` for an assistant on the MCP server, `404` for an account of somebody else, a group outside the account, an unknown key or a module without a leading group, `409` when the account is read only or marked for deletion, its quota profile does not include the module, or the group has just moved to another account.

### GET /api/v1/accounts/{account_id}/books

Lists the books of the legal entities of an account (#1390), e.g. those of the club and those of its friends' association. Those of the club come first, the others by name. Without a further legal entity it is exactly one entry.

- **Role:** account owner or app admin. **Module:** `buchhaltung`, it need not be on in any group.
- **Response `200`:** list of [`AccountBooksOut`](modelle.md#accountbooksout).
- **Errors:** `401`, `404` for an account of somebody else.

### POST /api/v1/accounts/{account_id}/books

Creates the books of a further legal entity (#1390). The named group belongs to them from now on and leads them, the accounting is on there. What is already booked for it stays in its former books, open suggestions come along. The group then sets up chart of accounts, money accounts and fiscal year.

- **Role:** account owner or app admin. **Module:** `buchhaltung`.
- **Body:** [`AccountBooksIn`](modelle.md#accountbooksin).
- **Response `201`:** [`AccountBooksOut`](modelle.md#accountbooksout).
- **Errors:** `401`, `403` for an assistant on the MCP server, `404` for an account of somebody else or a group outside the account, `409` when the group leads other books that are already in use (`in_use`), the account is read only or marked for deletion (`closed`), it already has 20 legal entities (`limit_reached`) or its quota profile does not include the accounting, `422` for an empty or too long name or one that is taken.

### PATCH /api/v1/accounts/{account_id}/books/{books_id}

Renames a further legal entity (#1390). The audit log of the books keeps the former name. New reports carry the new name, donation receipts that are already issued do not change. The books of the club are called like the account and cannot be renamed here.

- **Role:** account owner or app admin. **Module:** `buchhaltung`.
- **Body:** [`AccountBooksPatch`](modelle.md#accountbookspatch).
- **Response `200`:** [`AccountBooksOut`](modelle.md#accountbooksout).
- **Errors:** `401`, `403` for an assistant on the MCP server, `404` for an account of somebody else or unknown books, `409` for the books of the club or an account that is not active, `422` for an empty or too long name or one that is taken.

### DELETE /api/v1/accounts/{account_id}/books/{books_id}

Deletes the books of a further legal entity with their setup as long as nobody has worked in them (`deletable`, #1390). Their groups then belong to the books of the club again, open suggestions come along.

- **Role:** account owner or app admin. **Module:** `buchhaltung`.
- **Response `204`:** no body.
- **Errors:** `401`, `403` for an assistant on the MCP server, `404` for an account of somebody else or unknown books, `409` for the books of the club, for books with bookings, receipts, expense claims, donations or bank statements (`in_use`) or an account that is not active.

### POST /api/v1/accounts/{account_id}/books/{books_id}/groups

Assigns a group of the account to other books (#1389, #1390). What is booked and submitted expense claims stay in the former ones, open suggestions and new purchases go to the new ones. Which group leads books is changed with `PUT /accounts/{account_id}/modules/buchhaltung/group`: the named group leads the books it belongs to.

- **Role:** account owner or app admin. **Module:** `buchhaltung`.
- **Body:** [`BooksGroupIn`](modelle.md#booksgroupin).
- **Response `200`:** list of [`AccountBooksOut`](modelle.md#accountbooksout), all books of the account after the change.
- **Errors:** `401`, `403` for an assistant on the MCP server, `404` for an account of somebody else, unknown books or a group outside the account, `409` when the group leads its former books and they are already in use (`in_use`, choose another leading group first) or the account is not active.

### GET /api/v1/accounts/{account_id}/exports

Lists the exports of an account, newest first.

- **Role:** account owner. **Module:** Core.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ExportPage`](modelle.md#exportpage)
- **Errors:** `404`

### POST /api/v1/accounts/{account_id}/exports

Starts the export of all the account's data in the background: a ZIP with all PDFs under readable names and the metadata as CSV and JSON. Of the logins it holds only names and roles, never data from the sign-in service. The member records and the books come along complete, with the IBANs in clear text. The flow is described in [ablaeufe.md](ablaeufe.md#exporting-an-account).

- **Role:** account owner. **Module:** Core.
- **Response `202`:** [`ExportOut`](modelle.md#exportout) with `status` = `queued`
- **Errors:** `404`, `409` if an export for the account is already waiting or running (there is at most one at a time)

### GET /api/v1/accounts/{account_id}/exports/{export_id}/download

Downloads the finished export.

- **Role:** account owner. **Module:** Core.
- **Response `200`:** the ZIP (`application/zip`), `Cache-Control: no-store`
- **Errors:** `404` for an export of another account, an unfinished, failed, or expired one (the file is available for seven days)

### Exporting a part of the group

What *Administration → Export* of the web interface does is also possible through the API (#924): export one **part** of a group on its own, without the whole group or the account. A part is a module key (`noten`, `inventar`, `organisation`, `ausschuss`, `import`, and any module that declares a table export) or `allgemein` for the group's core data. The job is the same as for the account export (background run, `ExportState`, kept for seven days); the ZIP has the layout of the account export for exactly this part and this group (tables as XLSX and CSV, plus the files).

**Permissions** (for `{module}` in all three paths that take a part, same rules): You need the **setup permission** of the part and its **read permission**. The setup permission per part: `allgemein` `gruppe.verwalten`, `noten` `noten.schreiben`, `inventar` `inventar.schreiben`, `organisation` `organisation.vorlagen`, `ausschuss` `ausschuss.vorlagen`, `import` `import.verwenden`. The read permission is `noten.lesen`, `inventar.lesen`, `organisation.lesen` or `ausschuss.lesen`; `allgemein` and `import` have none of their own. The order of the checks: first `404` if the module is switched off in the group or the part is unknown or cannot be exported on its own (before any permission is looked at, so it reveals nothing), then `403` without the setup or without the read permission. What someone may read also decides the content: the ZIP holds only rows, columns, and files for which the requester held the permissions at the start (the account export leaves nothing out). That is why the list and the download show only exports whose permissions the caller now holds in full; an export built with more permissions is invisible to them (`404` on download).

### GET /api/v1/g/{slug}/export

Lists the parts of the group that the member may export on their own, `allgemein` first, then the modules in the order of the app. Switched-off modules and parts for which a permission is missing are left out; for a plain member the list is empty.

- **Role:** member. **Module:** Core.
- **Response `200`:** list of [`ExportPartOut`](modelle.md#exportpartout). `key` is the value for `{module}` in the following paths.

### GET /api/v1/g/{slug}/export/{module}

Lists the exports of one part, newest first, without those whose permissions the member does not hold.

- **Role:** member with the setup and read permission of the part (see [above](#exporting-a-part-of-the-group)). **Module:** the part (`allgemein`: Core).
- **Path:** `module`, module key or `allgemein`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ExportPage`](modelle.md#exportpage)
- **Errors:** `403` without the setup or read permission, `404` for a switched-off module, an unknown part or one that cannot be exported on its own, another group

### POST /api/v1/g/{slug}/export/{module}

Starts the export of the part in the background. Flow: [ablaeufe.md](ablaeufe.md#exporting-a-part-of-the-group).

- **Role:** member with the setup and read permission of the part. **Module:** the part (`allgemein`: Core).
- **Path:** `module`, module key or `allgemein`.
- **Response `202`:** [`ExportOut`](modelle.md#exportout) with `status` = `queued`
- **Errors:** `403`, `404` as above, `409` if an export of this part of this group is already waiting or running (at most one at a time; an export of another part does not interfere)
- Also works in an account that is read-only (`read_only`). An export that gives no sign of life for 15 minutes appears in the list as `failed` and does not block a new one.

### GET /api/v1/g/{slug}/export/{module}/{module_export_id}/download

Downloads a finished export of the part.

- **Role:** member with the setup and read permission of the part. **Module:** the part (`allgemein`: Core).
- **Path:** `module`, module key or `allgemein`; `module_export_id` is the `id` from the list.
- **Response `200`:** the ZIP (`application/zip`, file name `tutti-<part>-<group>.zip`), `Cache-Control: no-store`
- **Errors:** `403` and `404` as above; `404` also for an export of another group or part, an unfinished, failed, or expired one, and one built with permissions the member does not (or no longer) hold

### Lending

Modules can let objects be lent out, currently `noten` (type `noten.score_set`, a score set) and `inventar` (type `inventar.item`, an item; a stock with `quantity` above 1 is issued in parts, see [Inventory: Lending](#inventory-issuing)). The routes are core and apply to all modules of the group that lend something. The **permission** comes from the type of the object: for `noten.score_set` it is `noten.ausleihen` (default role Music librarian), for `inventar.item` `inventar.ausgeben`. For items there are additional routes with module paths, see [Inventory: Lending](#inventory-issuing). A type can reject issuing: with `409` when it does not hand out the object right now (for `inventar.item`: item retired, share at level `read`), with `422` for a quantity that does not fit (above 1 for a single piece or above the free units). Events of the lending of a shared item appear in the log of the primary group. If no switched-on module of the group lends anything, all routes answer with `404`. Anyone who may not lend any type gets `403`. An object or a loan of another group results in `404`. A single piece can be lent out at most once at a time, a stock to several recipients at once as long as units are free. Every issue, extension, return, and write-off appears in the object's log (for score sets `GET …/events`, events `loaned`, `extended`, `returned`, for written-off units `written_off`) and, for score sets and for items, raises the change number (`change_seq`) for the [offline sync](#get-apiv1gslugsync).

**Recipient:** If the name in `recipient` matches exactly one member of the group (display name, case-insensitive), `recipient_kind` = `member` and `recipient_membership_id` is set. Otherwise it is `text`, a person without an account, optionally with `contact`. With `register_person_id` (person of the member register, module Mitgliederverwaltung, #721), `recipient_kind` = `register` and `recipient_register_person_id` is set; this also applies if `recipient` matches exactly one person of the register. If the module is off or the person belongs to another club, the issue answers `422`.

### GET /api/v1/g/{slug}/loans

Lists the group's open loans (or the returned ones) across all types the user may lend.

- **Role:** member with the permission of at least one type (for sheet music `noten.ausleihen`). **Module:** Core.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `module` | text | only loans of this module, for example `noten` |
| `recipient` | text | only recipients whose name contains this text |
| `overdue` | boolean | only overdue ones, default `false` |
| `returned` | boolean | returned instead of open ones, newest first, default `false` |

- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`LoanPage`](modelle.md#loanpage)
- **Errors:** `404` if no module of the group lends anything, `403` without lending right, `422` for values outside the range

### POST /api/v1/g/{slug}/loans

Issues an object. For a stock, `quantity` gives the units (default 1).

- **Role:** member with the permission of the type (for sheet music `noten.ausleihen`). **Module:** Core.
- **Body:** [`LoanInput`](modelle.md#loaninput)
- **Response `201`:** [`LoanOut`](modelle.md#loanout)
- **Errors:** `404` (unknown type, module switched off, or object of another group), `403` without permission, `409` if the object is reserved by a project in the period (#453, `message` names the project and period; `override_reservation: true` skips this only for users with `organisation.schreiben` or `inventar.schreiben`), `409` if the single piece is already lent out or no unit of a stock is free anymore (for stocks "Alle Einheiten sind schon ausgegeben."), `409` with `conflict` if somebody deletes the score set at the same moment ("Das gibt es nicht mehr."), `422` for wrong values (neither `recipient` nor `register_person_id`: "Bitte angeben, wer es bekommt.", `register_person_id` with the module Mitgliederverwaltung off or a person of another club, return date before the issue date, issue in the future, `quantity` above 1 for a single piece, `quantity` above the free units: "Es sind nur noch N <unit> frei.", an empty stock with quantity 0: "Der Bestand ist leer. Trag erst wieder eine Menge ein."), an unknown `condition` (only values of [`Condition`](modelle.md#condition) or their German meaning), or schema violations

### POST /api/v1/g/{slug}/loans/batch

Issues several objects of one type to the same recipient, for example items or score sets. Each object gets its own loan with its own condition (`condition`); together they form one handover and thus one slip. All or nothing, as with `POST /g/{slug}/inventory/loans/batch`: if one sent object cannot be issued, nothing is saved, and `problems` names all that cannot. This route applies to every lendable type. The page "Mehrere ausgeben" still issues the remaining objects.

- **Role:** member with the permission of the type (`inventar.ausgeben` for `inventar.item`, `noten.ausleihen` for score sets). **Module:** Core; the module of the type must be switched on.
- **Body:** [`LoanManyInput`](modelle.md#loanmanyinput). `items` has 1 to 200 entries. The recipient is `recipient` (name) or `membership_id`; one of the two is required; with `membership_id`, `recipient` is ignored.
- **`with_parts: true`:** The parts of sets go out with their main object (`parts` in the response). If a part is also listed in `items` itself, it goes out only once, with its own condition. Parts nobody sent that cannot go along appear in `skipped` with a reason; the rest goes out.
- **Reasons in `problems`:** already issued, retired, reserved by a project (#453, `reserved` is `true` if the user could issue it anyway with `override_reservation`), and the like. An unknown ID and the ID of an object of another group answer the same: `error` "Nicht gefunden.", `label` "Unbekanntes Objekt".
- **Response `201`:** [`LoanBatchOut`](modelle.md#loanbatchout)
- **Errors:** `404` for a non-member and if no switched-on module of the group lends the type, `403` without lending right for the type. `422` for wrong shared data (recipient missing or empty, return date before the issue date, issue in the future, `membership_id` unknown or from another group). `422` with `detail.problems` = `[{"object_id", "label", "error", "reserved"}]` if at least one object cannot be issued. `errors` names the field with its place in the list, such as `items.1.quantity` or `items.1.object_id`. In both cases nothing is saved. `422` with the fields in `errors` for no entries or more than 200, an unknown `condition` (only values of [`Condition`](modelle.md#condition) or their German meaning), and if neither `recipient` nor `membership_id` is sent.

### GET /api/v1/g/{slug}/loans/people

Lists all people with open loans in the group, by name, with counters. Only types the user may lend count (sheet music only with `noten.ausleihen`, inventory only with `inventar.ausgeben`). Partner groups see only their own loans.

- **Role:** member with the permission of at least one type. **Module:** Core.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `q` | text | only people whose name contains this text (at most 200 characters) |
| `overdue` | boolean | only people with an overdue loan, default `false` |

- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`PersonPage`](modelle.md#personpage)
- **Errors:** `404` if no module of the group lends anything or the user is not a member, `403` without lending right, `422` for values outside the range

A member is summarized by membership (`name` is the current display name). Free-text recipients and members who have left count as one person per type, name, and contact. A person without membership is addressed through `anchor_loan_id` and `GET …/loans/people/loans/{loan_id}`.

### GET /api/v1/g/{slug}/loans/people/members/{membership_id}

The open loans of a member of the group, in the types the user may lend. If the member has none, `loans` is empty and `total` is 0.

- **Role:** member with the permission of at least one type. **Module:** Core.
- **Response `200`:** [`PersonLoansOut`](modelle.md#personloansout)
- **Errors:** `404` (no module lends, user not a member, membership unknown or from another group), `403` without lending right

### GET /api/v1/g/{slug}/loans/people/loans/{loan_id}

The open loans of the person a loan went to (the anchor, open or already returned). This is how a person without membership can be addressed. For a member, the route answers directly like the member route, without a redirect.

- **Role:** member with the permission of the anchor's type. **Module:** Core.
- **Response `200`:** [`PersonLoansOut`](modelle.md#personloansout)
- **Errors:** `404` (loan unknown or from another group, no module lends), `403` without permission for the anchor's type (as for `GET /loans/{loan_id}`) or without any lending right

### GET /api/v1/g/{slug}/loans/people/members/{membership_id}/statement

Draws the combined slip of a member: all the person's open loans in the types the user may lend (sheet music only with `noten.ausleihen`, inventory only with `inventar.ausgeben`), one section per type. For inventory items, the manufacturer and model, serial number or size, as far as entered, appear in small print below, never purchase data. The loan terms of each area appear once (see [Loan terms](#loan-terms)); the signature lines follow the group's switches (`slip_signatures`, `slip_guardian_line`, see [Signatures on the slip](#signatures-on-the-slip)). The slip is redrawn on every call and never stored.

- **Role:** member with the permission of at least one type. **Module:** Core.
- **Response `200`:** the PDF (`application/pdf`), `Content-Disposition: inline` with the file name `Gesamtschein-<date>.pdf` (without the person's name), `Cache-Control: private, no-store`
- **Errors:** `404` (no module lends, caller not a member, membership unknown or from another group), `403` without any lending right, `409` without an open loan in the permitted types, `429` above the `slips` limit (shared with the issue slip and return receipt, 30 per 60 seconds and user)

### GET /api/v1/g/{slug}/loans/people/loans/{loan_id}/statement

Draws the combined slip of the person a loan went to (the anchor, open or already returned), for people without membership. Content and layout as for `GET …/loans/people/members/{membership_id}/statement`. If the anchor is the loan of a current member, the route returns that member's slip. The slip is redrawn on every call and never stored.

- **Role:** member with the permission of the anchor's type. **Module:** Core.
- **Response `200`:** the PDF (`application/pdf`), file name `Gesamtschein-<date>.pdf`, otherwise as above
- **Errors:** `404` (loan unknown or from another group, no module lends, caller not a member), `403` without permission for the anchor's type or without any lending right, `409` without an open loan, `429` above the `slips` limit

### GET /api/v1/g/{slug}/loans/{loan_id}

A loan of the group, open or returned.

- **Role:** member with the permission of the type. **Module:** Core.
- **Response `200`:** [`LoanOut`](modelle.md#loanout)
- **Errors:** `404` (unknown or foreign), `403` without permission

### POST /api/v1/g/{slug}/loans/{loan_id}/extend

Changes the planned return date of an open loan.

- **Role:** member with the permission of the type. **Module:** Core.
- **Body:** [`ExtendInput`](modelle.md#extendinput)
- **Response `200`:** [`LoanOut`](modelle.md#loanout)
- **Errors:** `404`, `403`, `422` if the date is before the issue date, `409` if the loan is already returned (`already_done`) or the new date is later and reaches into a project reservation (#453, also without a date = open; `message` names the project and period, `override_reservation: true` overrides it only for users with `organisation.schreiben` or `inventar.schreiben` in the reserving group). An earlier or equal date is not checked

### POST /api/v1/g/{slug}/loans/{loan_id}/return

Takes the object back. For a stock, `quantity` takes back only part: the rest stays as an open loan under the ID from the path, and the response is the new, closed loan with the returned units (own ID, `quantity` = returned amount). Without `quantity`, all units of the loan come back.

- **Role:** member with the permission of the type. **Module:** Core.
- **Body:** [`ReturnInput`](modelle.md#returninput)
- **Response `200`:** [`LoanOut`](modelle.md#loanout)
- **Errors:** `404`, `403`, `409` (`already_done`) if the loan is already returned, `422` if `returned_on` is before the issue date or in the future, or `quantity` exceeds the units issued in the loan ("Es sind nur N Einheiten ausgegeben."), or for an unknown `condition` (only values of [`Condition`](modelle.md#condition) or their German meaning)

### POST /api/v1/g/{slug}/loans/{loan_id}/write-off

Writes off lost units of a stock (event `written_off`): the units count as returned (`written_off` = `true`), and the item's quantity decreases by them. Only for stocks.

- **Role:** member with the permission of the type, as for return, and only the group that issued. **Module:** Core.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Without `quantity`, it is all units of the loan; if fewer, the rest stays as an open loan under the ID from the path.
- **Response `200`:** [`LoanOut`](modelle.md#loanout) of the written-off, closed loan (for a part, the new loan)
- **Errors:** `404` (loan unknown or from another group, module off), `403` without lending right for the type or without the right to change the object (inventory: `inventar.schreiben` on the item, for a shared one level `write`), `409` with `already_done` for an already closed loan, `422` for a single piece ("Nur Bestände lassen sich als verloren ausbuchen."), `quantity` above the units issued in the loan or more units than the stock has. The stock may drop to 0 in the process

### GET /api/v1/g/{slug}/loans/{loan_id}/handover

Shows what of a handover is still out (#925): the open loans that were issued together with the loan from the path (same type, same day, same recipient, same issuing person, as on the issue slip). This is the list behind the QR code of the slip. The loan from the path may be open or already taken back.

- **Role:** member with the permission of the type (`noten.ausleihen` for scores, `inventar.ausgeben` for items). **Module:** Core.
- **Response `200`:** list of [`LoanOut`](modelle.md#loanout) in the order they were issued, at most 500. Empty once everything is back.
- **Errors:** `404` (loan unknown or of another group, caller not a member), `403` without permission for the type

### POST /api/v1/g/{slug}/loans/{loan_id}/handover

Takes back the chosen objects of a handover, each with its own condition (#925). Only loans still open in the handover count (see `GET …/handover`); other ids in `lines` are ignored. `returned_on` and `note` apply to all lines. For a stock, `quantity` takes back only part (as with `…/return`). If one return is refused, nothing is taken back.

- **Role:** member with the permission of the type, as for `…/return`. **Module:** Core.
- **Body:** [`HandoverReturnInput`](modelle.md#handoverreturninput)
- **Response `200`:** list of [`LoanOut`](modelle.md#loanout) of the loans taken back in the order they were issued; for part of a stock the new, closed loan with the returned units
- **Errors:** `404` (loan unknown or of another group), `403` without permission for the type, `422` if no line names an open loan of the handover ("Wähle mindestens eine Zeile."), `returned_on` is before the issue date or in the future, `quantity` exceeds the issued units, a `condition` is unknown (only values of [`Condition`](modelle.md#condition) or their German meaning), or `lines` is empty or has more than 500 rows. `errors` names the field, in a line with its place in the list (`lines.1.quantity`)

### GET /api/v1/g/{slug}/loans/{loan_id}/slip

Draws the loan slip or issue slip for the recipient. It lists all open loans of the same type that went to the same recipient from the same person on the same day (parts of a set, issue by scan), with group (logo only PNG, JPEG, or WebP), recipient, contact, issue date, issuer, the list (name, condition at issue, return; for inventory items, manufacturer and model, serial number or size, as far as entered, in small print below, never purchase data), notes, the loan terms of the areas involved (see [Loan terms](#loan-terms), set small, on further pages if needed, never shortened), with signature lines switched on a confirmation of receipt with lines to sign (see [Signatures on the slip](#signatures-on-the-slip)), and a QR code with the address of the return in the web app (`<BASE_URL>/g/<slug>/loans/<loan_id>/handover`). The slip is redrawn on every call and never stored.

- **Role:** member with the permission of the type (for sheet music `noten.ausleihen`, for items `inventar.ausgeben`). **Module:** Core.
- **Response `200`:** the PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`
- **Errors:** `404` (loan unknown or from another group, caller not a member), `403` without permission for the type, `409` for an already returned loan, `429` above the `slips` limit (30 per 60 seconds and user)

### GET /api/v1/g/{slug}/loans/{loan_id}/receipt

Draws the return receipt of a returned loan. It lists all loans of the same handover (as for the slip: same type, same day, same recipient, same issuing person) that were taken back on the same day by the same person, the requested one first. It shows group (logo only PNG, JPEG, or WebP), recipient, contact, issue and return date, who took it back, whether everything is back, the list with condition at issue and at return (for inventory items, manufacturer and model, serial number or size in small print below, never purchase data), under "Noch nicht zurück" (not yet returned) the items of the same handover that are still open (with planned return, state at the time of the call), and the notes. If the group's signature lines are switched on (see [Signatures on the slip](#signatures-on-the-slip)), a return confirmation follows with lines for "Ort, Datum", "Unterschrift Rückgebender", and "Unterschrift Zurücknehmender", without a line for guardians. Loan terms and QR code are not on it. The receipt is redrawn on every call and never stored.

- **Role:** member with the permission of the type (for sheet music `noten.ausleihen`, for items `inventar.ausgeben`). **Module:** Core.
- **Response `200`:** the PDF (`application/pdf`), `Content-Disposition: inline` with the file name `Rücknahmebeleg-<return date>.pdf` (as `filename*`), `Cache-Control: private, no-store`
- **Errors:** `404` (loan unknown or from another group, also a partner group, caller not a member), `403` without permission for the type, `409` for a loan that is still open, `429` above the `slips` limit (shared with the slips, 30 per 60 seconds and user)

### Loan terms

Each group can store its own loan terms text per area, which the loan or issue slip prints below the list. The areas come from the switched-on modules: `noten` (score sets, permission `noten.schreiben`) and, per inventory area, `inventar.<area>` (`inventar.instrument`, `inventar.clothing`, `inventar.office`, `inventar.technology`, `inventar.event`, `inventar.other`, permission `inventar.schreiben`). The Board has all permissions. The text is plain text without HTML: blank lines separate paragraphs, single line breaks are kept, a line that begins with `# ` is a heading. An empty text means: no terms. Tutti supplies no sample text; the club is responsible for the content. A slip shows the texts of all areas of its objects, each once; the lending group's texts apply, also for shared items.

### GET /api/v1/g/{slug}/loan-terms

Lists all areas of the switched-on modules with their text, including those without text. Members read them because the terms concern them.

- **Role:** member. **Module:** Core (areas only from switched-on modules; without any, the list is empty).
- **Response `200`:** list of [`LoanTermsOut`](modelle.md#loantermsout), sheet music before the inventory areas, these in the order of the areas

### PUT /api/v1/g/{slug}/loan-terms/{scope}

Replaces the text of an area. Whitespace at the start, at the end, and at line ends is dropped, line breaks become `\n`, more than one blank line becomes one. An empty text deletes the terms; the slip then looks as without. A read-only account rejects with `403`.

- **Role:** member with the permission of the area (`noten.schreiben` for `noten`, `inventar.schreiben` for `inventar.<area>`). **Module:** Core; the area must belong to a switched-on module.
- **Path:** `scope` key of the area, for example `inventar.clothing`
- **Body:** [`LoanTermsIn`](modelle.md#loantermsin)
- **Response `200`:** [`LoanTermsOut`](modelle.md#loantermsout) with the saved text (empty and `updated_at` `null` after deleting)
- **Errors:** `404` for an unknown area or an area of a switched-off module, `403` without the permission of the area (also for a text that is too long; the permission is checked first), `422` if the text is longer than 20,000 characters after trimming or longer than 80,000 characters as sent

### GET /api/v1/g/{slug}/shops

Reads the group's shop list (#490). The shop in the purchase data of a score set and of an item is chosen from this one list; it applies to all modules. The list is closed: a shop that is not in it is rejected (`422` for `purchase.purchase_shop`), unless it is the shop the object already had (old values stay until someone changes them). Imports (Excel, stock import of the sheet music, account import) never reject; they add unknown shops to the list. Removing a shop from the list does not change any object.

- **Role:** member. **Module:** Core.
- **Response `200`:** [`ShopsOut`](modelle.md#shopsout), the shops in their order, empty without a list

### PUT /api/v1/g/{slug}/shops

Replaces the shop list. Spaces at the edges are dropped, multiple spaces become one, a value that differs only in upper and lower case counts once (the first spelling applies). An empty list deletes the list. A read-only account rejects with `403`.

- **Role:** member with `noten.schreiben` or `inventar.schreiben`, depending on which modules the group has switched on. **Module:** Core.
- **Body:** [`ShopsIn`](modelle.md#shopsin)
- **Response `200`:** [`ShopsOut`](modelle.md#shopsout) with the saved list
- **Errors:** `403` without the permission, `422` for a value over 200 characters or more than 200 shops

### GET /api/v1/g/{slug}/addresses

Lists the address book of the group by name: other clubs, companies and offices it writes to. The committee and the accounting share it (#1435); it is there while the group has at least one of the two modules on, and a permission only counts while its module is on. The contacts of the organisation are a list of their own.

- **Role:** member with `ausschuss.lesen` or `buchhaltung.buchen`. **Module:** core.
- **Parameters:** `q` (text, no): text in name, contact person, address or email address.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AddressPage`](modelle.md#addresspage)
- **Errors:** `403` without the permission, `404` when both modules are off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/addresses

Adds an entry to the address book, at most 1000 per group.

- **Role:** member with `ausschuss.lesen` and `ausschuss.schreiben`, or with `buchhaltung.buchen`. **Module:** core.
- **Body:** [`AddressInput`](modelle.md#addressinput)
- **Response `201`:** [`AddressOut`](modelle.md#addressout)
- **Errors:** `403` without the permission, `404` when both modules are off, `422` for a broken rule: more than six lines of address, not an email address, too many entries.

### PATCH /api/v1/g/{slug}/addresses/{address_id}

Changes an entry; only the fields sent change, `null` empties all but `name`. Drafts of letters to this entry follow, sent letters stay as they were.

- **Role:** member with `ausschuss.lesen` and `ausschuss.schreiben`, or with `buchhaltung.buchen`. **Module:** core.
- **Body:** [`AddressPatch`](modelle.md#addresspatch)
- **Response `200`:** [`AddressOut`](modelle.md#addressout)
- **Errors:** `403` without the permission, `404` for an unknown or foreign entry, `422` for a broken rule.

### DELETE /api/v1/g/{slug}/addresses/{address_id}

Deletes an entry. Letters keep the address they were given.

- **Role:** member with `ausschuss.lesen` and `ausschuss.schreiben`, or with `buchhaltung.buchen`. **Module:** core.
- **Response `204`:** no content.
- **Errors:** `403` without the permission, `404` for an unknown or foreign entry.

### Signatures on the slip

A group can have its loan and issue slip printed with lines to sign (#420); the default is off. Then a confirmation of receipt follows after the loan terms: "Mit meiner Unterschrift bestätige ich, die oben aufgeführten Gegenstände (bzw. Notensätze) erhalten zu haben.", with loan terms on the slip "… erhalten und die Leihbedingungen zur Kenntnis genommen zu haben." Below are lines for "Ort, Datum", "Unterschrift Empfänger", and "Unterschrift Ausgebender", with `guardian_line` additionally "Unterschrift Erziehungsberechtigte/r (bei Minderjährigen)". Tutti stores no date of birth, so this line appears on every slip as long as it is switched on, and only together with the other lines. The block always sits entirely on one page. The signed slip is not stored in Tutti.

### GET /api/v1/g/{slug}/slip-settings

Reads whether the group's slip prints signature lines.

- **Role:** member. **Module:** Core.
- **Response `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout)
- **Errors:** `404` if the caller is not a member

### PUT /api/v1/g/{slug}/slip-settings

Sets both switches. `guardian_line` is stored as sent, even if `signatures` is off; the line is printed only when `signatures` is also on (`guardian_line_printed`). A read-only account rejects with `403`.

- **Role:** group administrator (permission `gruppe.verwalten`, Board) or whoever has the write permission of a switched-on module with loan terms (`noten.schreiben`, `inventar.schreiben`, #666; the setting applies to the whole group). **Module:** Core.
- **Body:** [`SlipSettingsIn`](modelle.md#slipsettingsin)
- **Response `200`:** [`SlipSettingsOut`](modelle.md#slipsettingsout) with the saved values
- **Errors:** `404` if the caller is not a member, `403` without the permission or in a read-only account, `422` if a field is missing or not a boolean

### PUT /api/v1/g/{slug}/modules/order

Sets the order of the modules of the group (#738), like the administration in the web. It applies to the sidebar, the start page, the administration menus and the statistics. Apps read it from `modules` in `GET /me` (display order of the enabled modules).

- **Role:** group administrator (permission `gruppe.verwalten`). **Module:** core.
- **Body:** [`ModuleOrderIn`](modelle.md#moduleorderin). Keys of switched-off modules are allowed, the order is kept while a module is off. Modules not named follow in the default order.
- **Response `200`:** [`ModuleOrderOut`](modelle.md#moduleorderout): the enabled modules in the new display order.
- **Errors:** `401`, `403` without the permission or in a read-only account, `404` without access to the group, `422` for an unknown or repeated key or more entries than there are modules; nothing is stored then. `errors` names the place in the list (`modules.1`), for too many entries `modules`.

### DELETE /api/v1/g/{slug}/modules/order

Resets the order of the modules of the group to the default (#738).

- **Role:** group administrator (permission `gruppe.verwalten`). **Module:** core.
- **Response `200`:** [`ModuleOrderOut`](modelle.md#moduleorderout) in the default order. Without a stored order nothing changes.
- **Errors:** `401`, `403`, `404` as for `PUT`.

### GET /api/v1/g/{slug}/settings

Reads the settings of the group as under Administration → General (#918): name, short name, print design, every module with its state, logo and heading font.

- **Role:** group administrator (permission `gruppe.verwalten`). **Module:** core.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Errors:** `401`, `403` without the permission, `404` without access to the group.

### PUT /api/v1/g/{slug}/settings

Saves name and print design of the group (#918).

- **Role:** group administrator. **Module:** core.
- **Body:** [`GroupSettingsIn`](modelle.md#groupsettingsin), all fields are required.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout) with the stored values.
- **Errors:** `401`, `403` without the permission or in a read-only account, `404`, `422` for an empty name, a color not of the form `#rrggbb` or an unknown font; nothing is stored then. `errors` names the first wrong field.

### PUT /api/v1/g/{slug}/settings/slug

Changes the short name of the group (#830, #918). The old address keeps redirecting. After that all paths of the group use the new `slug` of the response.

- **Role:** group administrator. **Module:** core.
- **Body:** [`GroupSlugIn`](modelle.md#groupslugin), normalised like at creation.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout) with the new `slug`.
- **Errors:** `401`, `403`, `404`, `422` when no letter or digit is left, `409` when another group has the name or has it as an old address.

### PUT /api/v1/g/{slug}/settings/modules

Switches the modules of the group on or off (#918). Only the visibility changes, the data stays. The order is set with `PUT /g/{slug}/modules/order`.

- **Role:** group administrator. **Module:** core.
- **Body:** [`GroupModulesIn`](modelle.md#groupmodulesin): the keys of the modules that are on afterwards.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout), `modules` shows the new state.
- **Errors:** `401`, `403` for a newly requested module the quota profile of the account does not include (`available` is `false` there; a module that is already on and no longer included is switched off silently, the inventory only once no other group has shared items issued any more, until then it stays on and in `modules`) and, only through the MCP server (AI assistant, #1078), for a module that only one group of the account may lead (bookkeeping) while none leads it yet, `404`, `409` for a module that another group of the account leads (`leading_group` names it, #691), `409` with `already_lent` when switching the inventory off while another group has shared items issued (#1110, `message` gives only the number), `409` with `conflict` when the group has just moved to another account, `422` for an unknown key; nothing is stored then.

### PUT /api/v1/g/{slug}/settings/logo

Replaces the logo of the group (#918), the old one is deleted. The check is that of the administration in the web.

- **Role:** group administrator. **Module:** core.
- **Body:** `multipart/form-data` with the file in the field `file`: PNG, JPEG, WebP or SVG up to 2 MB.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Errors:** `401`, `403`, `404`, `409` with `quota_exceeded` when the storage of the account is full, `422` for a file that is too large or no supported image.

### DELETE /api/v1/g/{slug}/settings/logo

Removes the logo of the group (#918).

- **Role:** group administrator. **Module:** core.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout). Without a logo nothing changes.
- **Errors:** `401`, `403`, `404` as with `PUT`.

### PUT /api/v1/g/{slug}/settings/heading-font

Replaces the decorative font for headings in print (#918). The file is checked and written anew as WOFF2, the file of the client is not kept.

- **Role:** group administrator. **Module:** core.
- **Body:** `multipart/form-data` with the file in the field `file`: WOFF2, WOFF, TTF or OTF up to 2 MB.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout), `heading_font_name` names the font.
- **Errors:** `401`, `403`, `404`, `409` with `quota_exceeded` when the storage is full, `422` when the file is no usable font (also for a license that forbids embedding).

### DELETE /api/v1/g/{slug}/settings/heading-font

Removes the decorative font, print uses the print font for headings again (#918).

- **Role:** group administrator. **Module:** core.
- **Response `200`:** [`GroupSettingsOut`](modelle.md#groupsettingsout).
- **Errors:** `401`, `403`, `404` as with `PUT`.

### Quota

An account can have limits (storage, members, groups, import pages, and image-analysis pages per month). The limits apply only if the operator has switched them on (`QUOTAS_ENABLED`); the counters always run. From 80 percent, `level` is `warning`, at 100 percent `full`: then the server rejects new uploads and imports with `409` and the error code `quota_exceeded` (see [README, Errors](README.md#errors)). Reading, deleting, and export continue to work; no limit locks out members who are already in.

### GET /api/v1/g/{slug}/usage

Shows the consumption of the group's account so the app can warn before the limit is reached. Counting is for the whole account.

- **Role:** group administrator (permission `gruppe.verwalten`). **Module:** Core.
- **Response `200`:** list of [`UsageOut`](modelle.md#usageout), one entry per counter
- **Errors:** `403` without the permission

### Statistics

The statistics only count: stock, usage, downloads, and imports per group. Tutti does not store who downloaded what. "Active" comes from the last day of use per member, accurate to the day; it is set at most once a day, never output, and deleted with the membership. A download counts when a part is retrieved as a file (not merely viewing it in the browser). The values are refreshed daily and are at most one day old. Days are calculated in UTC. The pages and the API read only this table.

### GET /api/v1/g/{slug}/stats

The group's statistics.

- **Role:** group administrator (permission `gruppe.verwalten`) or whoever has a write permission in at least one switched-on module (any permission of the module except its read permission, the permissions of the standard role Member, and purely personal permissions such as `inventar.eigene`, #666). **Module:** Core.
- **Response `200`:** [`StatsOut`](modelle.md#statsout). Before the first night, `snapshot_day` is `null` and the values are empty. `modules` contains metrics of the switched-on modules that report any (currently `noten`, `inventar`, `organisation`, and `ausschuss` report some, see [Metrics of the noten module](#metrics-of-the-noten-module), [Metrics of the inventar module](#metrics-of-the-inventar-module), [Metrics of the organisation module](#metrics-of-the-organisation-module), and [Metrics of the ausschuss module](#metrics-of-the-ausschuss-module)); `current` and `last_30_days` remain the core metrics. Whoever does not manage the group gets only the figures of the modules they may write in: `modules` without the others, stock and downloads of the scores (`sets_*`, `parts`, `storage_bytes`, `setlists`, `downloads`, `top_score_sets`) only with a write permission in the `noten` module, the `import_*` figures only with one in the `import` module; member and activity figures go to everyone.
- **Errors:** `403` without the permission (members and pure readers)

#### Metrics of the noten module

In `modules` of the statistics, `noten` reports (kind `snapshot`, except where "counting" is stated; those are sums of the last 30 days):

| Key | Meaning |
|---|---|
| `noten.loans_open` | score sets that are currently lent out |
| `noten.loans_overdue` | of these, overdue ones |
| `noten.loans_out` | loans issued (counting) |
| `noten.loans_returned` | returns (counting) |
| `noten.purchase_cost_year` | spending on sheet music in the current year, euros, rounded |
| `noten.with_purchase` | score sets with purchase data |
| `noten.without_purchase` | score sets without purchase data |
| `noten.link_opens` | calls via QR code (counting): calls of `GET /links/{code}` and the page `/l/{code}`, not the drawing of the QR code |

#### Metrics of the inventar module

In `modules` of the statistics, `inventar` reports (kind `snapshot`, except where "counting" is stated; those are sums of the last 30 days). Only the group's own items are counted; an entry with a quantity (20 chairs) counts as one item. Shared items of other groups count at their primary group and here only as `inventar.items_shared`. Imports do not count as newly added. The areas are fixed (`<area>` is `instrument`, `clothing`, `office`, `technology`, `event`, or `other`); the keys contain no names a group has assigned. If the module is switched off, it is missing from `modules`.

| Key | Meaning |
|---|---|
| `inventar.items_total` | items in use (not retired) |
| `inventar.items_<area>` | items in use in the area |
| `inventar.items_available` | items in use that are neither issued nor in repair |
| `inventar.items_issued` | own items that are currently issued (in repair: `inventar.repairs_open`) |
| `inventar.items_retired_total` | retired items in total |
| `inventar.items_shared` | items of other groups shared with this group |
| `inventar.items_with_photos` | items in use with at least one photo |
| `inventar.value_purchase` | sum of the purchase prices of the items in use, whole euros |
| `inventar.value_<area>` | the same per area, whole euros |
| `inventar.value_replacement` | sum of the replacement values, whole euros |
| `inventar.items_added` | newly added items (counting) |
| `inventar.items_retired` | retired items (counting) |
| `inventar.loans_open` | issued items (including shared ones the group issued) |
| `inventar.loans_overdue` | of these, overdue ones |
| `inventar.loans_out` | issues (counting) |
| `inventar.loans_returned` | returns (counting) |
| `inventar.checks_overdue` | overdue inspections |
| `inventar.checks_due` | due inspections |
| `inventar.repairs_open` | items in repair |
| `inventar.counts_open` | open stocktakes |
| `inventar.counts_finished_year` | stocktakes completed in the current year |
| `inventar.count_missing` | items the year's last stocktake did not find |
| `inventar.sizes_free` | free clothing items (neither issued nor in repair, stocks with their quantity) |
| `inventar.link_opens` | calls via QR code (counting) |

#### Metrics of the organisation module

In `modules` of the statistics, `organisation` reports (#450, all of kind `snapshot`). Only projects, tasks, and milestones are counted, never people: who carries or has completed a task appears in no metric. Open and overdue tasks and upcoming milestones count only in projects that are not completed or canceled; dropped tasks never count. If the module is switched off, it is missing from `modules`.

| Key | Meaning |
|---|---|
| `organisation.projects_open` | running and planned projects (draft, in planning, running) |
| `organisation.projects_done_year` | projects completed in the current year (without canceled ones) |
| `organisation.tasks_open` | open tasks (open or in progress) |
| `organisation.tasks_overdue` | of these, overdue ones (due before today) |
| `organisation.milestones_next` | milestones not yet reached from today to 30 days ahead |
| `organisation.tasks_done_month` | tasks completed in the current month |

#### Metrics of the mitglieder module

In `modules` of the statistics, `mitglieder` reports (#725, all of kind `snapshot`). Only people of the card index are counted, never their data: no name and no birth date appears in a figure. A person counts as a member with a running status whose meaning is none of `external`, `guest`, `helper`, `left` or `deceased` (its name does not matter, #1066). All groups of a club with the module switched on report the same card index. If the module is switched off, it is missing from `modules`.

| Key | Meaning |
|---|---|
| `mitglieder.members` | members today |
| `mitglieder.active` | of these, with a status of the meaning `active` |
| `mitglieder.joined_year` | people whose first membership status begins in the current year |
| `mitglieder.left_year` | people with a status of the meaning `left` or `deceased` that begins in the current year |
| `mitglieder.average_age` | average age of the members with a birth date in whole years, 0 with fewer than three birth dates |

#### Metrics of the ausschuss module

In `modules` of the statistics, `ausschuss` reports (#600, all of kind `snapshot`). Only meetings, tasks, and decisions are counted, never people: who carries a task or how someone voted appears in no metric. Confidential matter does not count: tasks and decisions of confidential items are missing for everyone. Canceled meetings never count. If the module is switched off, it is missing from `modules`.

| Key | Meaning |
|---|---|
| `ausschuss.meetings_year` | meetings in the current year (without canceled ones) |
| `ausschuss.tasks_open` | open tasks from meetings (open or in progress) |
| `ausschuss.tasks_overdue` | of these, overdue ones (due before today) |
| `ausschuss.decisions_year` | decisions in the current year |

### GET /api/v1/accounts/{account_id}/stats

The statistics of all groups of an account and the trend of the last 90 days against the quota.

- **Role:** account owner. **Module:** Core.
- **Response `200`:** [`AccountStatsOut`](modelle.md#accountstatsout). The embedded statistics per group contain `modules` as above.
- **Errors:** `404` for an account the user does not own

### GET /api/v1/g/{slug}/accounting-status

Tells what became of purchases, repairs and cash reports of the group in the accounting of the club (#697, #698). The group need not be the one that keeps the books. Whoever may edit the purchase sees the state; number, ids, reason and link only come with `buchhaltung.lesen` in the leading group.

**Breaking change (#1285):** `source_id` is called `source_ids`.

- **Role:** member with `noten.schreiben` (for `noten.score_set`) `inventar.schreiben` (for `inventar.item` and `inventar.maintenance`) or `organisation.kasse` (for `organisation.cash_register`). **Module:** that of the kind (`noten`, `inventar` or `organisation`), not `buchhaltung`.
- **Parameters:** `kind` ([`SourceKind`](modelle.md#sourcekind), required), `source_ids` (UUID, required, may be repeated, at most 200).
- **Response `200`:** [`AccountingStatusOut`](modelle.md#accountingstatusout). Objects the group does not have are left out. When the club keeps no books, `keeps_books` is `false`.
- **Errors:** `403` without the permission of the kind, `404` when the module of the kind is off, `422` for an unknown kind, without ids or with more than 200.

### Group roles and permissions

The endpoints in this section are needed by whoever maintains the group's roles: they require the permission `gruppe.rollen` ("Owners"). Anyone without it gets `403`. The user's permissions are in `GET /me` (`groups[].permissions`). The default roles `member`, `board`, `committee`, `editor`, `inventar`, and `organisation` are managed by the app; they can be neither changed nor deleted (`409`). The group always keeps at least one owner: a change after which nobody would have `gruppe.rollen` is rejected by the server with `409`. Every change appears in the change log.

### GET /api/v1/g/{slug}/permissions

Lists the permissions a role of the group can grant: those of the core and those of the switched-on modules.

- **Role:** Owner. **Module:** Core.
- **Response `200`:** list of [`PermissionOut`](modelle.md#permissionout)

### GET /api/v1/g/{slug}/roles

Lists the group's roles, default roles first, then custom ones by name.

- **Role:** Owner. **Module:** Core.
- **Response `200`:** list of [`RoleOut`](modelle.md#roleout)

### POST /api/v1/g/{slug}/roles

Creates a custom role.

- **Role:** Owner. **Module:** Core.
- **Body:** [`RoleInput`](modelle.md#roleinput). The name must not be empty and at most 60 characters long; upper and lower case do not matter in the comparison.
- **Response `201`:** [`RoleOut`](modelle.md#roleout)
- **Errors:** `403` always for a call through the MCP server (AI assistant, #865: a person changes roles and rights), `422` for an empty or too long name or an unknown permission, `409` if the name already exists in the group. `errors` names `name` or the place of the permission (`permissions.1`)

### PUT /api/v1/g/{slug}/roles/{role_id}

Renames a custom role and replaces its permissions.

- **Role:** Owner. **Module:** Core.
- **Body:** [`RoleInput`](modelle.md#roleinput)
- **Response `200`:** [`RoleOut`](modelle.md#roleout)
- **Errors:** `403` always for a call through the MCP server (AI assistant, #865), `422` as for creating, `404` for a role of another group, `409` for a default role, a duplicate name, or if the group would have no owner afterwards

### DELETE /api/v1/g/{slug}/roles/{role_id}

Deletes a custom role that no member holds.

- **Role:** Owner. **Module:** Core.
- **Response `204`** without content
- **Errors:** `403` always for a call through the MCP server (AI assistant, #865), `404`, `409` for a default role or a role still assigned to members

### GET /api/v1/g/{slug}/roles/log

The change log: who changed which role or assignment and when.

- **Role:** Owner. **Module:** Core.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`RoleLogPage`](modelle.md#rolelogpage), the newest entry first

### GET /api/v1/g/{slug}/change-log

The changes of all modules of the group in one list (#1458): who changed what and when. An entry appears only if the caller may read the history of its object, `total` counts only these. Of objects of the whole club (member records, accounting) the changes made in this group are listed. What belongs to no module has the key `gruppe` as `module`: `gruppe.settings` (settings, value lists, loan terms), `gruppe.address` (address book) and `gruppe.role` (the same entries as [`GET …/roles/log`](#get-apiv1gslugroleslog), here `object_id` is the ID of the entry).

- **Role:** Member with `gruppe.protokoll`. **Module:** Core.
- **Query parameters**, all freely combined; a value that is unknown or not visible to the caller gives an empty list:
  - `starts_on`, `ends_on`: first and last day (`YYYY-MM-DD`)
  - `person`: ID of a user, `name:<name>` for somebody whose account is deleted, `none` for entries without a person
  - `module`: key of a module
  - `kind`: kind of the object, for example `inventar.item`
  - `event`: what happened, for example `deleted`
  - `origin`: `web`, `app`, `assistant` or `none` for entries without an origin
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ChangeLogPage`](modelle.md#changelogpage), the newest entry first
- **Errors:** `422` for an invalid day or an unknown `origin`

### GET /api/v1/g/{slug}/change-log.csv

The change log as a CSV file (semicolon, UTF-8 with BOM), with the same filters and the same restrictions as the list. Columns: day, time (both local), person, origin, module, kind of object, object, condition ("no longer exists" or empty), event, details and note, all in the language of the request. The file holds at most the newest 10,000 hits; `total` of the list tells how many there are.

- **Role:** Member with `gruppe.protokoll`. **Module:** Core.
- **Query parameters:** `starts_on`, `ends_on`, `person`, `module`, `kind`, `event`, `origin` as for the list, without pages
- **Response `200`:** `text/csv`
- **Errors:** `422` for an invalid day or an unknown `origin`, `429` for too many exports (limit “export”)

### GET /api/v1/g/{slug}/change-log/filters

What the filters of the change log take, with names in the language of the request. Here too only what the caller may see: somebody who only worked in a hidden module is missing among the people.

- **Role:** Member with `gruppe.protokoll`. **Module:** Core.
- **Response `200`:** [`ChangeLogFiltersOut`](modelle.md#changelogfiltersout)

### GET /api/v1/g/{slug}/members

Lists the group's members with their roles, by name (German collation).

- **Role:** Owner. **Module:** Core.
- **Response `200`:** list of [`MemberOut`](modelle.md#memberout)

### PUT /api/v1/g/{slug}/members/{membership_id}/roles

Sets which roles a member holds. The permissions of all roles add up.

- **Role:** Owner. **Module:** Core.
- **Body:** [`MemberRolesInput`](modelle.md#memberrolesinput)
- **Response `200`:** [`MemberOut`](modelle.md#memberout)
- **Errors:** `403` always for a call through the MCP server (AI assistant, #865), `422` without a role, `404` for a member or a role of another group, `409` if the group would have no owner afterwards or if the list leaves out a role from the member's `register_role_ids` (the role comes from a function of the member records and ends with it, #714). `errors` names `role_ids`, for a role of another group with the place in the list (`role_ids.1`)

### GET /api/v1/g/{slug}/members/candidates

Lists the signed-in users who are not yet members of the group and can be taken in, by name. The same choice as on the member page of the web interface (#919).

**Breaking change (2026-12-23, #1125):** If the installation has several accounts (several clubs), users who wait without a group are missing from the list. They only appear when `email` names their exact address, or for an app admin. With a single account everything stays as it was.

- **Role:** Group admin (`gruppe.verwalten`). **Module:** Core.
- **Query:** `email` = exact e-mail address (at most 254 characters, upper and lower case do not matter): only users with this address, empty for all.
- **Response `200`:** list of [`MemberCandidateOut`](modelle.md#membercandidateout)
- **Errors:** `403` always for a call through the MCP server (AI assistant): only a person takes members in

### POST /api/v1/g/{slug}/members

Takes a signed-in user into the group, like the "Add member" dialog (#919). Without `role_ids` the member starts as `Mitglied`.

- **Role:** Group admin (`gruppe.verwalten`). Only someone who may manage roles (`gruppe.rollen`, owner) may send roles. **Module:** Core.
- **Body:** [`MemberAddInput`](modelle.md#memberaddinput)
- **Response `201`:** [`MemberOut`](modelle.md#memberout)
- **Errors:** `403` for a call through the MCP server and when `role_ids` is sent without `gruppe.rollen`, `404` for an unknown user, also one that `GET /members/candidates` does not offer (without a group and with several accounts: send `email`, #1125), or a role of another group, `409` when the user is a member already, `409` with the quota error (`code` `quota_exceeded`) when the member limit is reached

### DELETE /api/v1/g/{slug}/members/{membership_id}

Removes a member from the group. Open loans stay with the name of the member (#919).

- **Role:** Group admin (`gruppe.verwalten`). Only an owner removes an owner. **Module:** Core.
- **Parameters:** `confirm` (bool, default `false`): removes although the member still has loans
- **Response `204`:** empty
- **Errors:** `403` for a call through the MCP server and when a group admin without `gruppe.rollen` tries to remove an owner, `404` for a member of another group, `409` with `last_owner` for the last owner, `409` with `open_loans` and the fields `total` and `phrase` while the member has open loans and `confirm` is missing (`phrase` is the sentence part of the web interface, e.g. "2 score sets and 1 item")

### PUT /api/v1/g/{slug}/roles/{role_id}/members/{membership_id}

Gives a member one more role. If they hold it already, nothing changes (#919).

- **Role:** Owner. **Module:** Core.
- **Response `200`:** [`MemberOut`](modelle.md#memberout)
- **Errors:** `403` always for a call through the MCP server, `404` for a role or member of another group

### DELETE /api/v1/g/{slug}/roles/{role_id}/members/{membership_id}

Takes a role from a member. If they do not hold it, nothing changes (#919).

- **Role:** Owner. **Module:** Core.
- **Response `200`:** [`MemberOut`](modelle.md#memberout) with the remaining roles
- **Errors:** `403` always for a call through the MCP server, `404` for a role or member of another group, `422` for the last role of the member, `409` when the group would have no owner left

### POST /api/v1/g/{slug}/leave

The calling member leaves the group (#919). Open loans do not stop it, the response names them.

- **Role:** Member. Works in a read-only account too, like in the web. **Module:** Core.
- **Response `200`:** [`LeaveOut`](modelle.md#leaveout)
- **Errors:** `403` always for a call through the MCP server, `404` for non-members (also app admins without a membership), `409` for the last owner

---

## Sheet music: score sets

A **score set** belongs to a group and has a **piece** (title, composer …) that several groups can share, as well as **parts** (PDF files) and **comments**.

### GET /api/v1/g/{slug}/music/overview

The start page of the Noten module as data (#969): the current figures (score sets by status, parts, setlists, with the permission also loans and spending), the charts and the hints (score sets with gaps, overdue loans, next setlists). The same numbers as the page `/g/{slug}/music`, for the rights of the reader, without HTML, icons and colors. Every `path` is a page of the web app below `/g/{slug}`. Overdue loans with the name of the recipient appear only with `noten.ausleihen`; the figures about loans and money need their permission as well (`noten.ausleihen`, `noten.schreiben`).

- **Role:** member with `noten.lesen`. **Module:** `noten`.
- **Response `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Errors:** `403` without `noten.lesen`, `404` when the module is off or for a token without membership in the group.

### GET /api/v1/g/{slug}/scores

Searches and lists the group's score sets, page by page.

- **Role:** Member. **Module:** `noten`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `q` | text | Search term across title, composer, and arranger. Upper and lower case and accents do not matter; small typos are tolerated (partial word or trigram similarity). |
| `composer` | text | Only score sets with exactly this composer |
| `genre` | text | Only score sets with exactly this genre |
| `status` | `complete`, `incomplete`, `missing` | Only score sets with this status |
| `loan` | `lent`, `overdue` | Only lent or overdue score sets |
| `sort` | `title`, `purchase_date` | Order, default `title`. `purchase_date` (purchase date, newest first) only with `noten.schreiben`, otherwise `title` applies |

- **Order:** with `q` the best matches first, otherwise by `sort` (title with German collation).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ScoreSetPage`](modelle.md#scoresetpage). `total` is the number of all matches across all pages. `items[].loan` shows the open loan, recipient and ID only with `noten.ausleihen`.
- **Errors:** `422` for an invalid `status`, `loan`, or `sort` or `page` below 1.

### POST /api/v1/g/{slug}/scores

Creates a score set, with a new piece or an existing one.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`ScoreSetInput`](modelle.md#scoresetinput). With `piece_id`, the existing piece is used and all piece fields (`title`, `composer` …) are ignored. Without `piece_id`, `title` is required. `purchase` (purchase data) is optional, as are `tempo_bpm`, `time_signature`, and `musical_key` (code only) as well as the links `publisher_url` and `recording_url` (#530). `tags` are stored without duplicates and alphabetically (#1312).
- **Response `201`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Errors:** `404` (`piece_id` does not exist), `422` (no title, wrong purchase data (`errors` names the field inside `purchase`, such as `purchase.purchase_date`), a `purchase.purchase_shop` outside the group's shop list (#490), tempo outside 1 to 400, duration over 59999 seconds, unknown key code, or a link that is not an `http` or `https` address), `409` (archive number taken in the group)

### POST /api/v1/g/{slug}/scores/labels

Draws labels with QR code (short link), archive number, and title for a selection of score sets and returns them as a PDF. Creates missing short links.

**Breaking change (#1285):** `query` is called `q`.

- **Role:** Music librarian (permission `noten.schreiben`). **Module:** `noten`.
- **Body:** [`LabelInput`](modelle.md#labelinput). The selection consists of `score_set_ids`; if none are given, the filters of the score list apply (`q`, `composer`, `genre`, `status`, `loan`), narrowed by `archive_from` and `archive_to` (both inclusive, only together with the filters). The labels come in natural order of the archive numbers (`A-9` before `A-10`).
- **Response `200`:** `application/pdf`, `Content-Disposition: attachment; filename="etiketten-<slug>.pdf"`
- **Errors:** `403` without the permission or in a read-only account, `429` for more than 30 PDFs per minute, `422` for an unknown `layout`, `start` above `per_page` of the format, an empty selection, or more than 1000 score sets

### GET /api/v1/g/{slug}/scores/{score_set_id}

A score set with all parts and comments.

- **Role:** Member. **Module:** `noten`.
- **Response `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail). `files` are sorted in the order of a score (score first, then by instrument order and part number, other last). `own` marks the parts of the user's own instruments (profile in the web interface). `comments` appear in chronological order. `loan` shows the open loan (recipient and ID only with `noten.ausleihen`), `purchase` the purchase data, only with `noten.schreiben`, otherwise `null`. `short_code` is the code of the short link: this call creates it the first time (not in a read-only account); other responses (create, update) show it only once it exists, otherwise `null`.
- **Errors:** `404`

### PUT /api/v1/g/{slug}/scores/{score_set_id}

Replaces the details of a score set **and its piece**. Fields that are missing become empty (`null`, `[]`) or get the default (`status` becomes `complete`). The app therefore always sends all fields.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`ScoreSetUpdate`](modelle.md#scoresetupdate), `title` and `version` (from the score set you read) are required, `piece_id` is ignored. One exception to replacing is `purchase`: if omitted (or `null`), the stored purchase data remains unchanged; if given, it replaces all four fields. The receipt always stays (see `PUT …/receipt`). A second exception are `tempo_bpm`, `time_signature`, `musical_key`, `publisher_url`, and `recording_url` (#530): they change only if they are in the body (`null` deletes them); if missing, the old value stays. `tags` are stored without duplicates and alphabetically, as on the page; sent back unchanged, they stay as they are (#1312).
- **Response `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)
- **Status:** If the score set has a lineup (`lineup` not empty), `status` is **ignored**: the status then follows from the parts (see `PUT …/lineup`). This way the app may send the `status` it has read back unchanged.
- **Errors:** `404`, `422` (no title, wrong purchase data, tempo outside 1 to 400, duration over 59999 seconds, unknown key code, or a link that is not an `http` or `https` address), `409` (archive number taken, or `version_conflict`: somebody saved since this `version`, nothing is changed)
- **Caution:** The piece may also belong to other groups; a change applies to all who use it.

### DELETE /api/v1/g/{slug}/scores/{score_set_id}

Deletes the score set together with parts and comments. The piece stays in the catalog as long as another group uses it, otherwise it is deleted too.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `204`**
- **Errors:** `409` if the score set is still on a setlist (`message` names the setlists, remove it there first) or if it is lent out (take it back first).

### GET /api/v1/g/{slug}/scores/{score_set_id}/events

The score set's log: who changed what and when. Entries are immutable; a mistake is set right with a correction as a new entry.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Query:** `event` (text, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Events (`event`): `created`, `updated` (`data.changes` = `{field: [old, new]}`), `deleted`, `files_added`, `files_removed`, `files_changed` (`data.files`), `lineup_changed`, `loaned`, `extended`, `returned`, `correction`. Without `noten.ausleihen`, `loaned`, `extended`, and `returned` contain only the dates (`issued_on`, `due_on`, `returned_on`); recipient, contact, condition, and `note` are missing.
- **Errors:** `404` (foreign score set), `403` without `noten.schreiben`

### POST /api/v1/g/{slug}/scores/{score_set_id}/events

Adds a correction to the log (`event` = `correction`). Earlier entries remain unchanged.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404`, `403`, `422` for an empty note or more than 2000 characters

### PUT /api/v1/g/{slug}/scores/{score_set_id}/receipt

Stores the score set's receipt (invoice) and replaces an earlier one.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** `multipart/form-data` with `file` (PDF, JPEG, or PNG, at most 10 MB). The server checks the content, not the name.
- **Response `200`:** [`PurchaseOut`](modelle.md#purchaseout) with the details of the new receipt
- **Errors:** `404`, `403`, `409` with error code `quota_exceeded` (account storage full), `422` for a wrong file (type, size), `429` at the "upload" limit

### GET /api/v1/g/{slug}/scores/{score_set_id}/receipt

Downloads the receipt.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Response `200`:** the file with its media type (`application/pdf`, `image/jpeg`, or `image/png`)
- **Errors:** `404` without a receipt or for a foreign score set, `403`

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/receipt

Deletes the receipt; the remaining purchase data stays.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Response `204`**
- **Errors:** `404` without a receipt or for a foreign score set, `403`

### POST /api/v1/g/{slug}/scores/{score_set_id}/files

Uploads a part (PDF).

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `file` | yes | the PDF |
| `instrument_id` | no | Instrument of the part. Without it, it is "Other" (`role` = `other`) |
| `part` | no | Part designation (`2`, `Solo`, `1+2`), at most 20 characters, ignored for the score (new, #282) |
| `tuning` | no | Tuning (`B`, `Es`), at most 20 characters, ignored for the score (new, #282) |

The `role` follows from the instrument (`score` for the score, otherwise `part`). The server checks content (not the file name) and size and assigns the name itself.
- **Response `201`:** [`ScoreFileOut`](modelle.md#scorefileout)
- **Errors:** `404` (instrument unknown, or the score set was deleted during the upload), `409` with `already_exists` (the same file already exists in this score set) or `quota_exceeded` (account storage full), `413`, `422` (not a valid PDF, encrypted, too large, `part` or `tuning` too long)

### GET /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Downloads a part.

- **Role:** Member (every member may download every part of the group). **Module:** `noten`.
- **Response `200`:** `application/pdf` as an attachment. The name is in `Content-Disposition` (`filename*=utf-8''…`) and is built only on delivery from archive number, title, and part: `<archive no>_<title>_<part>.pdf`. Without an archive number, the first part is omitted. The same value is in `ScoreFileOut.filename`.
- **Query:** `metadata` (boolean, default `false`, new, #345). Without it, the server delivers the stored bytes unchanged: `sha256` and `size_bytes` from `SyncFile`, `ScoreFileOut` and `FolderFile` describe exactly this file; the app may compare the download's checksum with it.
- **Metadata (`metadata=true`):** The server delivers a copy of the PDF whose info dictionary holds the score set's data: `Title` = title of the piece, `Author` = composer and arranger (comma-separated), `Subject` = genre, `Keywords` = part designation (instrument, tuning, part), the piece's tags and, if a duration is set, `duration:<seconds>` (forScore's special key). Commas within a value become spaces. The stored file stays unchanged. The copy has a different checksum and usually a different size than the stored file: `Content-Length` can differ from `size_bytes` (larger because of the appended update, for a repaired file that the server rewrites completely also equal or smaller) and `sha256` does not apply to the copy. If the server cannot write the metadata (password protection, unreadable file), it delivers the stored file unchanged. The `ETag` is a stable key of the copy; it changes only if the file or metadata change, and an interrupted download can be resumed with `If-Range`.
- **Range:** `Range: bytes=<start>-` works (response `206`), relative to the bytes delivered, so with `metadata=true` to the copy.
- **Errors:** `404` (unknown, the file is missing from the server's storage, foreign group, or the `noten` module is switched off for the group)

### PUT /api/v1/g/{slug}/scores/{score_set_id}/lineup

Sets the score set's lineup, that is, which instruments with how many parts a complete score set has (trumpet in B with 3 expects parts 1 to 3). An instrument may appear several times, but only once per tuning (clarinet in B and clarinet in Es). The parts of a line are given by `parts` (also `Solo` or `1+2`); without `parts` they are named `1` to `part_count`. Replaces the previous lineup completely.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`LineupInputBody`](modelle.md#lineupinputbody), `lines` as the complete list and the `version` of the score set. An empty list removes the lineup; the status then stays as it is and is set by hand again.
- **Response `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail) with `lineup` and the recalculated `status`
- **Calculation:** `complete` if every line of the lineup is satisfied. `missing` if no file of an instrument of the lineup exists. Otherwise `incomplete`. A line with one part is satisfied as soon as a file of the instrument exists, whatever its number. With several parts, every designation from `parts` must be present; a file without a part designation counts for all parts of its instrument in the same tuning. What is missing is in `missing_parts`. The score always counts as one part. The status is recalculated on every change: set the lineup, upload or delete a file, confirm an import.
- **Errors:** `422` if an instrument is unknown or appears twice with the same tuning; `part_count` outside 1 to 99 is also reported by input validation with `422`. `errors` names the field with the place of the line (`lines.1.instrument_id`). `404` for a foreign score set, `409` `version_conflict` when somebody saved since this `version`

### POST /api/v1/g/{slug}/scores/{score_set_id}/lineup/from-files

Turns the existing parts into the lineup: per instrument the highest part number (1 without a number and for the score), files without an instrument are left out. Replaces an existing lineup.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `200`:** [`ScoreSetDetail`](modelle.md#scoresetdetail)

### PATCH /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Changes instrument, tuning, or part of an existing file, for example to correct a wrong import. The PDF stays untouched.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** [`ScoreFilePatch`](modelle.md#scorefilepatch). Only fields sent change; a field not sent stays as it is.
- **Rules:** The `role` follows the instrument (`score`, `part`, or `other` for `instrument_id` = `null`, "Other"). Score and other lose tuning and part. If the score set has a lineup, the `status` is recalculated. Log and offline sync (`GET /sync`) contain the change.
- **Response `200`:** [`ScoreFileOut`](modelle.md#scorefileout)
- **Errors:** `404` (instrument unknown, file or score set belongs to another group, not a member, or module switched off), `403` (member without permission), `422` (invalid body, for example `tuning` or `part` longer than 20 characters)

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/files/{file_id}

Deletes a part.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `204`**

### POST /api/v1/g/{slug}/scores/{score_set_id}/comments

Writes a comment on the score set.

- **Role:** Member. **Module:** `noten`.
- **Body:** [`CommentInput`](modelle.md#commentinput), at most 2000 characters
- **Response `201`:** [`CommentOut`](modelle.md#commentout)
- **Errors:** `422` for empty text or more than 2000 characters

### DELETE /api/v1/g/{slug}/scores/{score_set_id}/comments/{comment_id}

Deletes a comment.

- **Role:** the author, or a Music librarian. **Module:** `noten`.
- **Response `204`**
- **Errors:** `403` for other members

### GET /api/v1/g/{slug}/pieces/suggest

Finds pieces in the catalog so the Music librarian uses an existing one instead of creating a duplicate. The catalog belongs to the group's account: matches are the pieces of the own account (including those of other groups of the same account) and the pieces of the operator's reference catalog, never pieces of other accounts.

- **Role:** Music librarian. **Module:** `noten`.
- **Query:** `title` (text), the input so far. Under two characters, an empty list comes back.
- **Response `200`:** list of [`PieceOut`](modelle.md#pieceout), at most 8, best first (typos are tolerated). The `id` can serve as `piece_id` when creating a score set.
- **Reference pieces:** If a `PUT /scores/{score_set_id}` changes a reference piece, the score set gets a copy in the group's account (copy-on-write); the original and the score sets of other groups stay unchanged. `PieceOut.id` of the score set switches to the copy.

### GET /api/v1/g/{slug}/suggest/{field}

Suggests existing values for an input field so a spelling does not fall apart into variants (for example a composer in three spellings).

- **Role:** member with the permission the field requires. For the fields of the `noten` module this is `noten.schreiben`; only `noten.loan_recipient` requires `noten.ausleihen` and `noten.part_request_piece` `noten.lesen`. **Module:** the field's module.
- **Path:** `field` is `<module>.<field>`. Currently: `noten.composer`, `noten.arranger`, `noten.publisher`, `noten.genre`, `noten.storage_location`, `noten.loan_recipient` (members of the group and earlier free-text recipients), `noten.part_request_person` (members of the group, #1467), and `noten.part_request_piece` (score sets of the group, #1467). The shop no longer has suggestions; it is chosen from the shop list (`GET /g/{slug}/shops`, #490). In the `inventar` module, among others, `inventar.maintenance_provider` (companies of earlier maintenance and repairs, permission `inventar.schreiben`). In the `organisation` module (permission `organisation.schreiben`): `organisation.location` (locations of the group's projects) and `organisation.person` (names of people without an account entered as text as a project's lead or on work packages and tasks; members are chosen from the member list and are not in it).
- **Query:** `q` (text, optional, at most 200 characters), the input so far.
- **Response `200`:** list of [`SuggestionOut`](modelle.md#suggestionout), at most 10. Order: matches that begin with `q` first, then similar spellings, then more frequent ones. Without `q`, the most-used values come. Composer, arranger, publisher, and genre come from the pieces of the own account and the reference catalog, the storage location from the group's score sets.
- **Errors:**
  - `404` for an unknown field, a switched-off module, or a missing read permission of the module (the field is searched only among the usable modules)
  - `403` without the field's permission
  - `422` for a `q` over 200 characters
  - `429` when the "suggest" limit is exceeded (600 per minute and user, adjustable via `RATE_LIMITS`)

---

## Sheet music: setlists

A **folder** (`kind` = `repertoire`) is a setlist for the current repertoire: without date and place, it is never played, every score set appears in it only once, and its kind cannot be changed after creation. With `sort_mode` = `alphabetical`, the server keeps the pieces between two headings sorted by title. The sync (`GET /sync`) returns folders in the same model as setlists.

A **setlist** is the ordered list of pieces for a performance, with subheadings. It is **planned** (`planned`) or **played** (`played`). A played setlist shows the state of back then (snapshot) and is write-protected until a Music librarian reopens it.

The **type** of a setlist (concert, rehearsal, parade or custom ones, #853) is a list per group. A group without types gets Konzert, Probe and Umzug on first use. A folder has no type (`type_id` = `null`).

### GET /api/v1/g/{slug}/setlist-types

Lists the setlist types of the group in their order.

- **Role:** Member. **Module:** `noten`.
- **Response `200`:** list of [`SetlistTypeOut`](modelle.md#setlisttypeout)

### POST /api/v1/g/{slug}/setlist-types

Creates a type at the end of the list.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`SetlistTypeInput`](modelle.md#setlisttypeinput) with `name` (required); `position` puts the type at that place right away.
- **Response `201`:** [`SetlistTypeOut`](modelle.md#setlisttypeout)
- **Errors:** `409` if the group already has a type with this name (case is ignored), `422` for an empty or too long name (over 100 characters).

### PUT /api/v1/g/{slug}/setlist-types/{type_id}

Renames a type and/or moves it (to change the order, send only `position`). The setlists follow because they point at the type.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`SetlistTypeInput`](modelle.md#setlisttypeinput). What is omitted stays. A `position` past the end means "to the end", the other types move up.
- **Response `200`:** [`SetlistTypeOut`](modelle.md#setlisttypeout)
- **Errors:** `404` (unknown or in another group), `409` (another type has this name), `422` (empty or too long name).

### DELETE /api/v1/g/{slug}/setlist-types/{type_id}

Deletes a type that no setlist uses. The gap in the order closes.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `204`**
- **Errors:** `404` (unknown or in another group), `409` (setlists still use the type, their number is in `message`, or it is the last type of the group).

### GET /api/v1/g/{slug}/setlists

Lists all setlists and folders of the group, without rows.

- **Role:** Member. **Module:** `noten`.
- **Parameter:** `kind` (optional, [`SetlistKind`](modelle.md#setlistkind)): only this kind, `event` for performances and rehearsals or `repertoire` for the folders, any other value gives `422`. Omitted: all.
- **Order:** the most recent event date first, setlists without a date last, for the same date the most recently created first.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`SetlistPage`](modelle.md#setlistpage)

### POST /api/v1/g/{slug}/setlists

Creates a setlist, optionally right away with entries or from a template (#854).

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`SetlistInput`](modelle.md#setlistinput). With `entries`, the entries are created in the given order; without, the setlist stays empty. With `template_id` it starts with the entries of the template (a setlist template for a setlist, a folder template for a folder), not together with `entries`. Pieces of the template whose score set was deleted since are missing and listed in `dropped_pieces`. The history names the template.
- **Response `201`:** [`SetlistCreated`](modelle.md#setlistcreated) (a `SetlistDetail` with `dropped_pieces`)
- **Errors:** `422` for invalid entries (heading without text, piece without `score_set_id`, score set does not belong to the group or does not exist). Then **nothing** is created. For a folder additionally `422` if a score set appears more than once. `422` (no name, only spaces, or `type_id` is not a type of the group). Also `422` for an unknown template, a template of the other kind or `template_id` together with `entries`, and for `recordings` with an invalid address or on a folder. `errors` names the field, for an entry or a recording with its place in the list (`entries.1.score_set_id`, `recordings.0.url`). Without `type_id` an event gets the first type of the group.

### GET /api/v1/g/{slug}/setlists/{setlist_id}

A setlist with all rows.

- **Role:** Member. **Module:** `noten`.
- **Response `200`:** [`SetlistDetail`](modelle.md#setlistdetail). Planned setlists show the current state (titles and details of the pieces can change), played ones the frozen state: there `RowOut.score_set_id` is always `null`, and `tempo_bpm`, `time_signature`, and `musical_key` are `null` for snapshots from before these fields. Only pieces are numbered (`number` from 1); headings have `number` = `null`. `total_duration_seconds` counts pieces without a duration as 0, `missing_durations` says how many that is. `sections` gives the duration per section (heading up to the next one, a section without heading before the first heading), empty without headings.
- **Errors:** `404`

### PUT /api/v1/g/{slug}/setlists/{setlist_id}

Saves details and, if sent along, **all** entries and **all** recordings in one step. A played setlist accepts only the recordings (see `409`).

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`SetlistUpdate`](modelle.md#setlistupdate). `entries` omitted (or `null`) leaves the entries unchanged, an empty list removes all, a list replaces all (order = order of the list). `recordings` omitted (or `null`) leaves the recordings unchanged, an empty list deletes all, a list replaces all (at most 10). Everything is saved completely or not at all. Every change raises the sync state (`GET /sync` returns the setlist again).
- **Concurrent change:** `version` from the last response is required. The server saves only if nobody else has saved since, otherwise `409` `version_conflict` (#1083).
- **Played setlist:** Only the recordings are allowed. `name`, `kind`, `type_id` (if given), `event_date`, `location` (and `sort_mode`, if given) must equal the stored values, and `entries` must be absent. So the app can send the details it has read back unchanged and change only `recordings` without calling `reopen` first.
- **Response `200`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Errors:** `422` (invalid entry, nothing is changed), `409` (the setlist is played and the request changes more than the recordings: other details, including another type, or `entries`, otherwise `reopen` first, or the `version` sent is no longer the current one, nothing is changed), `422` (no name, or only spaces, a recording without a valid web address (only `http` or `https` with a host), more than 10 recordings, a label over 100 characters, non-empty `recordings` for a folder (recordings exist only for events), or the setlist would become a folder or a folder a setlist: `kind` is fixed, or `type_id` is not a type of the group). For a folder, `422` also for duplicates (a score set twice in `entries`). `errors` names the field as on creation

### PUT /api/v1/g/{slug}/setlists/{setlist_id}/recordings

Replaces only the recordings of a setlist (#778). The narrow way for clients that only edit recordings: details and entries are not sent and so are not overwritten if they changed concurrently.

- **Role:** Music librarian. **Module:** `noten` (switched off: `404`).
- **Body:** JSON list of [`RecordingInput`](modelle.md#recordinginput), at most 10, in display order. The list replaces all stored recordings, an empty list deletes all. Also works for a played setlist. Applies to events only, not to folders (`kind` = `repertoire`). The change raises the sync state (`GET /sync` returns the setlist again).
- **Query:** `version` (text, no): `version` of the setlist the list was made from (#1304). When somebody saved since, the server answers `409`. Without it the list replaces whatever is stored.
- **Response `200`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Errors:** `404` (setlist unknown or of another group), `409` `version_conflict` (the `version` sent is no longer the current one), `422` (a recording without a valid web address (only `http` or `https` with a host), more than 10 recordings, a label over 100 characters, or the setlist is a folder). `errors` names the place of a recording in the list (`1.url`). On an error nothing is changed.

### DELETE /api/v1/g/{slug}/setlists/{setlist_id}

Deletes the setlist with all entries, including a played one.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `204`**

### GET /api/v1/g/{slug}/setlists/{setlist_id}/share

Shows the public share link of a setlist (#925). The link is a secret of those who share, so only music librarians see it.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten` (switched off: `404`).
- **Response `200`:** [`SetlistShareOut`](modelle.md#setlistshareout), `active` = `false` without a link
- **Errors:** `404` (setlist unknown or of another group), `403` without write permission

### PUT /api/v1/g/{slug}/setlists/{setlist_id}/share

Creates a public share link (#925). Every call creates a new link, an earlier one stops working at once.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** [`SetlistShareIn`](modelle.md#setlistsharein), all fields optional
- **Response `200`:** [`SetlistShareOut`](modelle.md#setlistshareout) with the new link
- **Errors:** `404` (setlist unknown or of another group), `403` without write permission, `422` for invalid values (e.g. not a date)

### DELETE /api/v1/g/{slug}/setlists/{setlist_id}/share

Revokes the share link, the page is no longer reachable afterwards (#925). Without a link nothing happens.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Response `204`**, also if there was no link
- **Errors:** `404` (setlist unknown or of another group), `403` without write permission

### POST /api/v1/g/{slug}/setlists/{setlist_id}/played

Marks the setlist as played and freezes its rows.

- **Role:** Music librarian. **Module:** `noten`. **Body:** none.
- **Response `200`:** [`SetlistDetail`](modelle.md#setlistdetail) with `status` = `played`, `played_at`, and the snapshot in `rows`
- **Errors:** `409` if it is already played or is a folder (folders are never played)

### POST /api/v1/g/{slug}/setlists/{setlist_id}/reopen

Makes a played setlist editable again. At the next "played", the snapshot is replaced by the then-current state.

- **Role:** Music librarian. **Module:** `noten`. **Body:** none.
- **Response `200`:** [`SetlistDetail`](modelle.md#setlistdetail) with `status` = `planned`. For a setlist that is planned anyway, nothing changes.

### GET /api/v1/g/{slug}/setlists/{setlist_id}/events

Returns the history of the setlist or folder (log kind `noten.setlist`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member (`noten.lesen`). **Module:** `noten`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign setlist (also when the module is switched off), `403` without `noten.lesen`.

### POST /api/v1/g/{slug}/setlists/{setlist_id}/events

Adds a correction to the history of the setlist or folder (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `noten.schreiben`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### GET /api/v1/g/{slug}/setlist-templates

Lists the templates of the group by name (#854). A template holds only the entries (pieces and headings in order) of a setlist or a folder, not type, date, place or sort order.

- **Role:** Music librarian (as for editing setlists). **Module:** `noten`.
- **Parameters:** `kind` (optional, [`SetlistKind`](modelle.md#setlistkind)): `event` for setlist templates, `repertoire` for folder templates. Omitted: both.
- **Response `200`:** list of [`SetlistTemplateOut`](modelle.md#setlisttemplateout)

### PUT /api/v1/g/{slug}/setlist-templates/{setlist_template_id}

Renames a template.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`TemplateNameInput`](modelle.md#templatenameinput)
- **Response `200`:** [`SetlistTemplateOut`](modelle.md#setlisttemplateout)
- **Errors:** `404` (unknown or in another group), `409` (another template of the same kind has the name, case does not matter), `422` (empty or too long name, over 100 characters).

### DELETE /api/v1/g/{slug}/setlist-templates/{setlist_template_id}

Deletes a template. Setlists made from it stay unchanged.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `204`**
- **Errors:** `404` (unknown or in another group)

### POST /api/v1/g/{slug}/setlists/{setlist_id}/template

Saves the entries of a setlist or folder as a template of the same kind (`event` or `repertoire`). A played setlist works too, its stored entries count.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`TemplateNameInput`](modelle.md#templatenameinput)
- **Response `201`:** [`SetlistTemplateOut`](modelle.md#setlisttemplateout)
- **Errors:** `404` (setlist unknown or in another group), `409` (the group has a template of this kind with the name already), `422` (empty or too long name).

### POST /api/v1/g/{slug}/setlists/{setlist_id}/copy

Copies a setlist or folder into a new planned one (#854), a played one too. The copy takes entries, type and sort order. It does not take recordings, share link, played state, nor the date and place of the original. A folder stays a folder and takes only the name (`event_date` and `location` are ignored). The history of the copy names the original.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** [`SetlistCopyInput`](modelle.md#setlistcopyinput), all fields optional (`{}` is enough). Without `name` the copy is called `Kopie von <name>` (`Copy of <name>` for requests in English). Without `event_date` and `location` both stay empty.
- **Response `201`:** [`SetlistDetail`](modelle.md#setlistdetail)
- **Errors:** `404` (setlist unknown or in another group), `422` when a score set in it is being deleted at that moment

### GET /api/v1/g/{slug}/setlists/{setlist_id}/gema.csv

The music sequence for GEMA as CSV.

- **Role:** Music librarian. **Module:** `noten`.
- **Response `200`:** `text/csv; charset=utf-8` as an attachment (`GEMA_<name>_<date>.csv`). UTF-8 with byte order mark, semicolon separator, CRLF line endings, so Excel opens umlauts correctly. Header line `Titel;Komponist;Arrangeur;Verlag;GEMA-Werknummer;Dauer`, then one line per piece in setlist order. Duration as `M:SS`. Subheadings are missing, there is no total line. A played setlist returns the frozen state. Cells that begin with `=`, `+`, `-`, `@`, tab, or line break get a leading `'` (protection against formula injection).
- **Errors:** `404`

### GET /api/v1/g/{slug}/setlists/{setlist_id}/toc

The table of contents of a repertoire folder as a PDF (new, #408). Other setlists have none.

- **Role:** Member. **Module:** `noten`.
- **Response `200`:** `application/pdf` as an attachment "Inhaltsverzeichnis <name>.pdf" (unsafe characters in the name become `-`), A4, `Cache-Control: private, no-store`. Content: title "Inhaltsverzeichnis" (table of contents), name of the folder, logo of the group, the pieces in two columns, one section per heading of the setlist, at the bottom "Stand <month year>" (as of).
- **Errors:** `404` (non-member, foreign group or setlist, setlist is not a repertoire folder, module off), `429` for more than 30 calls per minute and user (limit "toc", shared with the page, `Retry-After` gives the seconds)

---

## Sheet music: My folder

"My folder" collects for a member the parts of **their** instruments (profile in the web interface) for a setlist, in the order of the setlist. This includes parts whose instrument matches and whose number matches or is missing (a part without a number belongs to every number, and vice versa). It uses the setlist's current entries, also for played ones.

### PUT /api/v1/g/{slug}/folder/recordings

Shows or hides the link to the recording of each piece in "My folder" (#530, #922). The choice belongs to the user, not to a group or setlist, and applies in every folder and on every device. `show_recordings` in `GET /me` shows it.

- **Role:** Member. **Module:** `noten`.
- **Body:** [`ShowRecordingsIn`](modelle.md#showrecordingsin)
- **Response `200`:** [`ShowRecordingsIn`](modelle.md#showrecordingsin) with the stored choice
- **Errors:** `401`, `404` (no membership, foreign group, module `noten` off), `422` (`show` missing or not a boolean)

### GET /api/v1/g/{slug}/sync

What has changed in the group since the last sync: new and changed score sets (with all files and their checksums) and setlists, plus deleted ones. The basis of the app's offline folder, see [Offline sync](ablaeufe.md#offline-sync).

- **Role:** Member. **Module:** `noten`.
- **Query:** `since` = cursor from the previous response (omitted or empty: full sync), `limit` = entries per page, 1 to 1000, default 200 (score sets, setlists, and deletions together).
- **Response `200`:** [`ScoreSyncOut`](modelle.md#scoresyncout). Entries come in the order of their change, an object at most once per page with its current state. A score set counts as changed if it itself, one of its files, its piece, or its loan (issue, extension, return) changes or it gets its short link (`short_code`, #1339: when the score set is first retrieved or a label is printed); a setlist if it itself, an entry, or the piece of an entry changes. `has_more` true means: query again immediately with `cursor`.
- **Errors:** `410` with the code `cursor_expired` if the cursor is too old (deletions are kept for 90 days), does not belong to this group, or is unreadable, and if the member's own rights in the group or own instruments have changed since (#1062, `loan` and `own` depend on them). A server update can cause it once as well, when it adds a field that is needed for all score sets (`short_code`, #1339). The app then does a full sync without `since`. `422` for a `limit` outside the range.

### GET /api/v1/g/{slug}/folder/{setlist_id}

Which parts belong in the folder and for which pieces one is missing.

- **Role:** Member (every member, for their own instruments). **Module:** `noten`.
- **Query:** `part` (optional, new, #392): key of a part from `GET …/parts`. Then the folder of this part applies instead of the own instruments. Only with `noten.schreiben`.
- **Query:** `since` (date `YYYY-MM-DD`, optional, new, #408): only pieces that were added to the setlist on or after this day (`added_at`, in local time). The numbers stay those of the whole setlist. `pieces`, `missing`, and `page_count` then concern only these pieces; `since` appears in the response.
- **Response `200`:** [`Folder`](modelle.md#folder), `part` names the chosen part (otherwise `null`). All pieces of the setlist are in `pieces`, numbered as in the setlist. If a piece has no matching part, `files` is empty and the number is in `missing`. If the member has entered no instruments, `has_instruments` is false and all pieces are missing.
- Each part names its `download_path`. This is the path of the single download (`GET /scores/{id}/files/{file_id}`), which the app fetches with the same token. This way it loads the folder piece by piece and can keep it offline.
- **Errors:** `404` (non-member, foreign group or setlist, module off, unknown `part`), `403` (`part` without `noten.schreiben`), `422` (`since` is not a date)
- **Flow for new pieces (#408):** The app first fetches the new pieces with PDFs (`GET …/forscore?since=<date>`), then the whole folder without PDFs (`GET …/forscore?pdfs=false`), so forScore connects the rows of the old pieces with the PDFs already present.

### GET /api/v1/g/{slug}/folder/{setlist_id}/parts

The parts of a setlist from which a Music librarian can load the folder of another instrument (new, #392).

- **Role:** permission `noten.schreiben`. **Module:** `noten`.
- **Response `200`:** list of [`FolderPart`](modelle.md#folderpart). The `key` is the value for `part` in `folder`, `download`, and `forscore`.
- **Errors:** `403` (without `noten.schreiben`), `404` (non-member, foreign group or setlist, module off)

### GET /api/v1/g/{slug}/folder/{setlist_id}/download

The whole folder as one file.

- **Role:** Member. **Module:** `noten`.
- **Query:** `format` = `pdf` (default, one merged PDF with a bookmark per piece) or `zip` (individual PDFs, named `01_<archive no>_<title>_<part>.pdf` with the piece's number first).
- **Query:** `part` (optional, new, #392): as for `GET …/folder/{setlist_id}`, only with `noten.schreiben`.
- **Query:** `since` (date `YYYY-MM-DD`, optional, new, #408): as for `GET …/folder/{setlist_id}`. The file is then named `Mappe_<setlist>_neu-seit-YYYY-MM-DD.pdf` or `.zip`, also for jobs with `background=true`. For repertoire folders, the table of contents keeps the whole folder.
- **Query:** `metadata` (boolean, default `false`, new, #345): without it, PDF and ZIP contain the parts as they are stored. With `true`, the merged PDF carries the setlist's name as `Title` (with `since` "<setlist> – neu seit DD.MM.YYYY") and each PDF in the ZIP the metadata of its part (see `metadata` for the single download).
- **Query:** `background` (boolean, default `false`, new, #408): with `true`, the client can wait for a job. If the folder is large (over 30 MB) and not yet built, the server answers with `202` (see below), and the worker builds it in the background. With `background=true`, the files always carry the metadata, as with `metadata=true`, even if the file comes immediately because it is already in the cache or is small. At most three jobs of a member are open at the same time; another gets `409`. Without `background`, nothing changes.
- **Response `202` (only with `background=true`, #408):** [`FolderExportOut`](modelle.md#folderexportout) and the `Location` header with the job's path (`status_path`). Flow: query `status_path` until `status` = `done` and `file_path` is set, then fetch the file from `file_path`.
- **Response `200`:** `application/pdf` or `application/zip` as an attachment (`Mappe_<setlist>.pdf` / `.zip`), `Cache-Control: private, no-store`, with `Content-Length` and `ETag`. A folder with the same parts is built by the server only once and then served from a cache; an interrupted download can be resumed with `Range: bytes=<start>-` (response `206`).
- **Metadata:** Only with `metadata=true` (see above). Size and `ETag` then apply to the delivered file; the parts in the ZIP can differ from `size_bytes` and `sha256` of the stored files. Without `metadata`, the parts correspond to the stored files.
- **Table of contents (#408):** Only for repertoire folders (`kind` = `repertoire`) the file begins with the table of contents (see `GET …/setlists/{setlist_id}/toc`): in the PDF it is the first pages with a bookmark, in the ZIP the file `00_<name>.pdf`. Other setlists stay unchanged.
- **Errors:** `409` (no part of the own instruments, nothing to load, or the parts together are larger than 500 MB and thus too large even for the worker), `404` (unknown, a file is missing from storage, or `part` unknown), `403` (`part` without `noten.schreiben`), `422` (unknown `format` or `since` is not a date)

### GET /api/v1/g/{slug}/folder/{setlist_id}/forscore

The folder as a forScore setlist (`.4ss`) to open in forScore (new, #392).

- **Role:** Member (for the own instruments), with `part` additionally `noten.schreiben`. **Module:** `noten`.
- **Query:** `pdfs` (boolean, default `true`): with `true`, the file contains the PDFs, multiple files of a part are merged. This counts as a download and is subject to the rate limit `forscore` (10 calls per 60 seconds and user, then `429`). With `false`, it contains only the rows; forScore connects them via identical file names with PDFs already on the device.
- **Query:** `part` (optional): as for `GET …/folder/{setlist_id}`, only with `noten.schreiben`.
- **Query:** `since` (date `YYYY-MM-DD`, optional, new, #408): as for `GET …/folder/{setlist_id}`. The forScore setlist is then named "<setlist> – neu seit DD.MM.YYYY" (`….4ss`) and is its own setlist in forScore next to the whole folder. Headings without new pieces are dropped; for repertoire folders, the table of contents of the whole folder stays the first entry.
- **Query:** `background` (boolean, default `false`, new, #408): as for `GET …/download`, works only with `pdfs=true`. A large export that is not yet built answers with `202` and [`FolderExportOut`](modelle.md#folderexportout) including `Location`. The rate limit `forscore` also applies to this call.
- **Response `200`:** `application/octet-stream` as an attachment, `Content-Disposition` with the setlist's name (`<setlist>.4ss`, with `part` `<setlist> – <part>.4ss`). Each part is a row "<piece> – <part>" with title, composer, genre, keywords, difficulty, duration, tempo, time signature, key, label (instrument), and library (group). A piece without a part and every heading of the setlist appear in it as separators. For played setlists, titles and details come from the snapshot.
- **Table of contents (#408):** For repertoire folders (`kind` = `repertoire`), it is the first entry of the forScore setlist; other setlists stay unchanged.
- **Errors:** `409` (no part, or the PDFs together are larger than 100 MB, with `background=true` only above 500 MB), `404` (file missing from storage, non-member, foreign group or setlist, module off, unknown `part`), `403` (`part` without `noten.schreiben`), `422` (`since` is not a date), `429` (rate limit, only with `pdfs=true`)

### GET /api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}

State of a job created by a download with `background=true` (new, #408).

- **Role:** Member who created the job. **Module:** `noten`.
- **Response `200`:** [`FolderExportOut`](modelle.md#folderexportout). `file_path` is set only when the file can be fetched (`status` = `done` and still in the cache). For `failed`, `message` gives the reason.
- **Errors:** `404` (job of another member, another setlist or group, unknown ID, non-member, module off)

### GET /api/v1/g/{slug}/folder/{setlist_id}/exports/{export_id}/file

The finished file of a job (new, #408).

- **Role:** Member who created the job. **Module:** `noten`.
- **Response `200`:** depending on the job's format `application/pdf`, `application/zip`, or `application/octet-stream` (`.4ss`) as an attachment, as for `download` and `forscore`. This counts as a download.
- **Errors:** `404` (job foreign or unknown, not yet finished, or the file has disappeared from the cache: then request the download again, non-member, module off)

---

## Sheet music: Missing parts

Who needs a part on paper, because it was lost or because somebody cannot print it (#1467). The music librarian sees all requests of the group and enters some as well; a member asks for themselves below `…/part-requests/mine` and reads there how far they are. Tutti sends no e-mail about it: what is ready appears in "For me" (block `my-part-requests` in [`GET …/mine/blocks`](#get-apiv1gslugmineblocks)). Tutti deletes requests that were handed over or rejected after a year.

### GET /api/v1/g/{slug}/part-requests

Lists the missing parts of the group, ordered by person or by piece.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Query:** `which` ([`PartRequestFilter`](modelle.md#partrequestfilter), default `pending`), `q` (text in the name or title, at most 200 characters), `membership_id` (only this member), `score_set_id` (only this score set), `sort` ([`PartRequestSort`](modelle.md#partrequestsort), default `person`), `page`, `per_page`.
- **Response `200`:** [`PartRequestPage`](modelle.md#partrequestpage). `files` names the PDFs of the part in the archive; when the list is empty, the music librarian has to get the music some other way.
- **Errors:** `403` without `noten.schreiben`, `404` (non-member, foreign group, module off), `422` for an invalid parameter.

### POST /api/v1/g/{slug}/part-requests

Enters one or several parts somebody needs. Either all of them or none.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Body:** [`PartRequestsIn`](modelle.md#partrequestsin). The person is `membership_id` or `person_name`. When the name matches exactly one member, the request is for that member; otherwise it stays text.
- **Response `201`:** list of [`PartRequestOut`](modelle.md#partrequestout) in the order of `items`.
- **Errors:** `403` without `noten.schreiben`, `404` (non-member, foreign group, module off), `409` with `already_exists` when the member already waits for the same part of the same score set, or `limit_reached` for more than 200 open requests of the member, `422` without a person, without a piece, or with an unknown member, score set, or instrument. `errors` names the field (`items.0.title`).

### POST /api/v1/g/{slug}/part-requests/status

Sets the status of one or several requests, for example "ready for pickup". Either all of them or none. Every change is allowed, also back.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Body:** [`PartRequestStatusIn`](modelle.md#partrequeststatusin). `answer` belongs to the new status: without one the earlier answer goes. It is required when rejecting.
- **Response `200`:** list of [`PartRequestOut`](modelle.md#partrequestout), by person and piece.
- **Errors:** `403` without `noten.schreiben`, `404` (a request is unknown or belongs to a foreign group, non-member, module off), `409` with `already_exists` when a finished request is opened again although the member has asked for the same part anew, `422` without `answer` for `declined` or for a text that is too long.

### GET /api/v1/g/{slug}/part-requests/print.pdf

Merges the PDFs of the chosen requests into one file to print, by person and piece. Requests without a PDF in the archive are missing from it. This counts as a download.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Query:** `request_ids` (UUID, repeatable, 1 to 100).
- **Response `200`:** `application/pdf`, shown in the browser (`inline`).
- **Errors:** `403` without `noten.schreiben`, `404` (a request is unknown or belongs to a foreign group, non-member, module off), `409` with `nothing_to_download` when no request has a PDF, or `limit_reached` when the parts have more than 30 MB together, `422` without `request_ids` or with too many, `429` above the limit `slips` (`Retry-After` gives the seconds).

### DELETE /api/v1/g/{slug}/part-requests/{request_id}

Deletes a request in any status, for example one entered by mistake.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Response `204`:** without content.
- **Errors:** `403` without `noten.schreiben`, `404` (request unknown or of a foreign group, non-member, module off).

### GET /api/v1/g/{slug}/part-requests/mine

Lists what the member asked for or what the music librarian entered for the member: first what is ready, then what is open, then what is done.

- **Role:** Member. **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Query:** `page`, `per_page`.
- **Response `200`:** [`PartRequestPage`](modelle.md#partrequestpage).
- **Errors:** `404` (non-member, also an app admin without membership, foreign group, module off).

### POST /api/v1/g/{slug}/part-requests/mine

Asks for one or several parts on paper. Either all of them or none.

- **Role:** Member. **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Body:** [`MyPartRequestsIn`](modelle.md#mypartrequestsin). Without `instrument_id` the instrument of the profile counts, with its tuning and part where `tuning` and `part` are missing; with several instruments first one the score set has a PDF for. For a piece that is not in the archive, `title` is enough.
- **Response `201`:** list of [`PartRequestOut`](modelle.md#partrequestout) in the order of `items`.
- **Errors:** `404` (non-member, also an app admin without membership, foreign group, module off), `409` with `already_exists` for a part already asked for, or `limit_reached` for more than 200 open requests, `422` without a piece or with an unknown score set or instrument. `errors` names the field.

### DELETE /api/v1/g/{slug}/part-requests/mine/{request_id}

Withdraws an own request while it is open.

- **Role:** Member. **Module:** `noten`.
- **Preliminary:** may still change, see [Versioning](README.md#versioning).
- **Response `204`:** without content.
- **Errors:** `404` (request unknown or of another member, non-member, module off), `409` with `closed` once the music librarian has dealt with it.

---

## Sheet music: stock import

### POST /api/v1/g/{slug}/stock-import

Checks a table with the existing stock (CSV or Excel) and, on request, creates the score sets. The file is not stored.

- **Role:** Music librarian. **Module:** `noten`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `file` | yes | CSV (separator semicolon, comma, tab, or `\|`, UTF-8 or Windows-1252) or Excel (`.xlsx`, first sheet only). The type follows the extension. The first row contains the headings |
| `mapping` | no | JSON object: field key to column index (from 0) or column heading. Without it, the server guesses the mapping from the headings |
| `dry_run` | no | `true` (default) only checks, `false` creates |

Field keys: `title` (required), `composer`, `arranger`, `publisher`, `genre`, `archive_number`, `storage_location`, `duration` (minutes or `M:SS`), `gema_work_number`, `difficulty`, `tags` (comma-separated).
- **Limits:** at most 2000 rows (without heading), 40 columns, 500 characters per cell. Empty rows do not count.
- **Check per row** (`rows[].action`):

| Value | Meaning |
|---|---|
| `create` | New piece and new score set |
| `reuse` | The piece exists in the catalog (same title, composer, and arranger, ignoring case and accents); it is used instead of creating a duplicate |
| `skip` | Not created: the same piece is already in the file once without an archive number, or the group already has it and the row has no archive number |
| `error` | Not created: title missing, duration invalid, archive number duplicated in the group or in the file |

`messages` gives the reasons (German), `row` is the row number as in a spreadsheet (heading = row 1).
- **Response `200`:** [`ImportResult`](modelle.md#importresult). `importable` counts `create` and `reuse`. With `dry_run=false`, the server creates all these rows in **one transaction** (`created`); rows with `error` or `skip` stay out. New score sets have the status `missing` because there are no parts yet.
- **Errors:** `422` (file unreadable, empty, or too large, `mapping` not a JSON object or with an unknown field or unknown column, required field `title` not mapped, limits exceeded), `409` (an archive number was taken while creating, nothing was created), `413`, `429` for too many uploads by the same user (limit "upload", shared with the other uploads, `Retry-After` gives the seconds)

## Sheet music: forScore sync

Reconciles a forScore backup (`.4sb`) or a setlist export (`.4ss`) with the group's stock (#391). **No score sets** are created: works without a score set are only reported. What is written are empty fields of existing pieces and, on request, setlists as drafts. Flow for the app: [Compare a forScore backup with the stock](ablaeufe.md#reconciling-a-forscore-backup-with-the-stock).

General rules for both endpoints:

- **Permissions:** permission `noten.schreiben` (Music librarian). Without it `403`, for non-members `404`. If the `noten` module is switched off in the group, both answer with `404`. In a read-only account (`read_only`), writing is blocked.
- **Limit:** both count toward the "upload" limit (shared with the other uploads); when exceeded, `429` with `Retry-After`.
- **Error format:** `422`, the app can display `message`.

### POST /api/v1/g/{slug}/forscore-sync/read

Reads the forScore file into JSON. The file is not stored; PDFs of an export are discarded.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** `multipart/form-data` with the field `file` (`.4sb` or `.4ss`).
- **Response `200`:** [`SourceRead`](modelle.md#sourceread). `source` is passed back unchanged to `POST /forscore-sync`. `library` and `setlists` are suggestions: the library named like the group, otherwise the largest; for a setlist export its setlist, for a backup none.
- **Errors:** `422` if the file is not a forScore file or is too large, `429` at the limit. A backup with PDFs is not an error here, unlike `POST /g/{slug}/imports`, which rejects backups with `422`.

### POST /api/v1/g/{slug}/forscore-sync

Compares the file that was read with the stock and, on request, writes. The body is plain JSON, so the call also works via `call_api` of the MCP server.

- **Role:** Music librarian (`noten.schreiben`). **Module:** `noten`.
- **Body:** [`SyncRequest`](modelle.md#syncrequest) (JSON)

| Field | Required | Meaning |
|---|---|---|
| `source` | yes | `source` from the response of `…/read`. The server checks it like a file; changes do not bypass the checks |
| `library` | no | Library whose PDFs count, `null` for all |
| `setlists` | no | Indexes of the setlists (from `source.setlists`) to be created |
| `decisions` | no | Decisions per work, the key is `works[].key` of an earlier report (see below) |
| `prefer_forscore` | no | `true` takes forScore's value for every field, even if Tutti has a different one. Default `false` |
| `seen` | no | `seen` from the report the decisions were made from (see below) |
| `dry_run` | no | `true` (default) only reports, `false` writes |

- **Concurrent change** (#1304): With `seen` from the last report, a value somebody changed or cleared since then stays as it is, also with `take` and `prefer_forscore`. The response marks it in `changes` with `changed` = `true`, everything else is written. Without `seen` the values stored at the time of writing count.
- **Decision per work** ([`WorkDecision`](modelle.md#workdecision)): `score_set_id` omitted keeps the automatic assignment, `null` assigns the work to no score set, a UUID chooses a score set of the group. `take` names the field names whose forScore value replaces a differing value in Tutti. Empty fields are always filled; differing ones otherwise stay untouched.
- **Writing (`dry_run: false`):** Everything in one transaction. The chosen setlists are created as a **draft** (status `geplant`, first type of the group); rows for works with a score set refer to it, the others become note rows (headings): "Nicht zugeordnet: <title>" (not assigned) for an uncertain work (candidates, but no choice), "Nicht im Bestand: <title>" (not in stock) for a work without candidates. Works without a score set stay untouched.
- **Response `200`:** [`SyncResultOut`](modelle.md#syncresultout). With `dry_run`, `pieces_changed` = 0 and `created_setlist_ids` is empty; the report shows what would happen.
- **Errors:** `422` for a broken `source`, an unknown library, a setlist that does not exist in the file or the chosen library, or a score set of another group (also in `decisions`) or a source beyond the limits (at most 5000 files, 500 setlists, 1000 rows per setlist, and 20000 rows across all setlists together). `errors` names the field, such as `setlists.0` or `decisions.<key>.score_set_id`. `429` at the limit.

---

## Import assistant

The import assistant splits PDFs (individual parts or a full-score PDF) into parts. Uploading creates a **job** that runs in the background: read the text of the page headers (text layer or OCR), assign pages to parts, suggest title, composer, and arranger. Afterwards a Music librarian checks the result and confirms it. Only the confirmation saves score sets and parts. Flow: [ablaeufe.md](ablaeufe.md#import-wizard).

### GET /api/v1/g/{slug}/imports

Lists the group's jobs, newest first.

- **Role:** Music librarian. **Module:** `import`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ImportJobPage`](modelle.md#importjobpage)

### POST /api/v1/g/{slug}/imports

Uploads one or more PDFs or forScore setlist exports; each PDF creates a job in the queue.

- **Role:** Music librarian. **Module:** `import`.
- **Body:** `multipart/form-data` with the field `files` (repeated for multiple files). Each file must be a valid, unencrypted PDF or a forScore setlist export (see below). Optionally the field `target_score_set_id` (UUID of a score set of the group): all jobs of this call remember the score set as the target, `ImportJobOut.target_score_set_id` names it, and `target_score_sets` of the review offers it first. `target_score_set_id` does not apply to the PDFs of a forScore export.
- **forScore setlist export (`.4ss`, #390):** It is recognized by the extension `.4ss` or by gzip data. Each `.4ss` creates a **planned setlist** (first type of the group, name = file name without `.4ss`): separators become headings, each piece initially a note row "Noch nicht importiert: <title>" (not yet imported), rows without a PDF in the export are called "Ohne PDF im Export: <title>" (without PDF in the export). Each PDF in the export creates a job with `source` = `forscore` and the setlist's `setlist_id`. The jobs are in the response list. Whoever uploads an export additionally needs the permission `noten.schreiben`.
- **Response `201`:** list of [`ImportJobOut`](modelle.md#importjobout) with `status` = `queued`, in the order of the files (for an export, the jobs of its PDFs at the position of the file)
- **Errors:** `422` if a file is not a valid PDF or is too large (`message` names the file name, `errors` the place of the file, such as `files.1`). Files before it stay accepted; from the faulty one on, nothing is processed. `404` if `target_score_set_id` is not a score set of the group (then nothing is accepted). `422` also for a forScore backup (`.4sb`, not accepted, only setlist exports `.4ss`; the text points to the [forScore sync](#sheet-music-forscore-sync)), for a broken `.4ss` export, and for an export with more than 200 PDFs (then no setlist is created). `403` if a setlist export is uploaded without `noten.schreiben` (nothing is created from the export, files before it stay accepted). `409` with error code `quota_exceeded` if the storage or the month's import pages are used up (files before it stay accepted; if the quota is already full before an export, no setlist is created, if it runs out in the middle of an export, the setlist and the jobs created so far remain). `413` for a request that is too large overall.

### GET /api/v1/g/{slug}/imports/{job_id}

A job, for polling progress (every few seconds as long as `status` is `queued` or `running`). While it waits, `queue_position` gives its place in the group's queue.

- **Role:** Music librarian. **Module:** `import`.
- **Response `200`:** [`ImportJobOut`](modelle.md#importjobout)
- **Errors:** `404`

### DELETE /api/v1/g/{slug}/imports/{job_id}

Discards a job together with the uploaded PDF and all intermediate results. The way for "Cancel" and for failed jobs.

- **Role:** Music librarian. **Module:** `import`.
- **Response `204`**
- **Errors:** `409` while the job is running (`running`)

### GET /api/v1/g/{slug}/imports/{job_id}/review

Everything the review of a finished job needs: parts found, suggestions, and the choices.

**Breaking change (#1275):** `suggestion_confidence` and `confidence` are text instead of a number.

- **Role:** Music librarian. **Module:** `import`.
- **Response `200`:** [`Review`](modelle.md#review). The `parts` are in the order in the PDF. A part without `instrument_id` was not recognized (for example a title page) and must be assigned or discarded. `uncertain` marks parts a human should look at (confidence below 0.9 or no instrument). `instruments` is the complete instrument list for selection. `target_score_sets` names score sets of the group to which the parts can be added: first the target chosen on upload (`target_score_set_id` of the job), then the score sets of the piece the catalog already knows (`suggested_piece_id`). For jobs from a forScore export (`job.source` = `forscore`), `suggested_piece_id` and `target_score_sets` are searched anew in the catalog on every call: the second part of a piece thus finds the piece that was created with the first. `forscore` names the details from forScore (otherwise `null`). Any other score set is found by the app via `GET /g/{slug}/scores` and given as `target_score_set_id` on `confirm`.
- **Errors:** `409` while the job is not `done` (also for `failed`), `404`

### GET /api/v1/g/{slug}/imports/{job_id}/pages/{page}/preview.png

A small preview (60 dpi, grayscale) of a page of the uploaded PDF, for the review.

- **Role:** Music librarian. **Module:** `import`.
- **Path:** `page` is the page number from 1.
- **Response `200`:** `image/png`, `Cache-Control: private, max-age=3600`
- **Errors:** `404` (the page does not exist)

### POST /api/v1/g/{slug}/imports/{job_id}/confirm

Saves the reviewed import as a score set with parts and deletes the job.

- **Role:** Music librarian. **Module:** `import`.
- **Body:** [`ConfirmBody`](modelle.md#confirmbody). The app sends the parts as they look after the review: instrument and number changed, pages reassigned, parts discarded with `discard`.
- **Target:**
  - `target_score_set_id` set: the parts go into this existing score set of the group, `title` and the other details are ignored.
  - otherwise `piece_id` set: new score set for this existing piece.
  - otherwise a new score set with a new piece from `title` (required), `composer`, `arranger`. `archive_number` applies to a new score set.
  New score sets get the status `incomplete`.
- **Rules:** At least one part must remain. Every kept part needs an instrument and at least one page, the pages must exist in the PDF, a page may appear in only one part, the number is between 1 and 99 (ignored for the score). Pages that are in no part are discarded. Each part is cut out of the PDF and stored as its own file; a part the score set already has exactly like this is not stored twice.
- **forScore jobs (#390):** Key, time signature, tempo, duration, genre, keywords, and difficulty from `forscore` go into the piece. For an existing piece of the account, only empty fields are filled; the reference catalog stays unchanged. If the job belongs to a draft setlist (`setlist_id`), its note row becomes the score set, but only as long as the setlist is still planned.
- **Synonyms:** If a part passes `learn_synonym`, the text is remembered as a synonym of the instrument (not if it already exists or is an instrument name, at most 60 characters). This way the next import reads the same header correctly.
- **Response `201`:** [`Confirmed`](modelle.md#confirmed). The job and the uploaded PDF are deleted afterwards; further calls to it result in `404`, even when two calls arrive at the same time. `404` with `already_done` also comes when somebody deleted the score set right after it was saved (#1304); `message` then says so.
- **Errors:** `422` for invalid input or a foreign target score set (`errors` names the field, for a part with its place in the list, such as `parts.1.pages`), `409` with `already_exists` for a taken archive number. Then **nothing** is saved and the job is kept for a new attempt. `409` while the job is not `done`.

---

## Inventory: Items and Categories

A group's inventory has fixed **areas** (`instrument`, `clothing`, `office`, `technology`, `event`, `other`, see [`AreaOut`](modelle.md#areaout)), each with its own additional fields, which are stored in an item's `details` field. Within an area, **categories** organize the items. The API uses the same services as the web interface.

**Breaking change (2026-12-03, #466):** The area `sheet_music` ("Noten & Zubehör", path `sheet-music`, additional fields `kind`, `title`, `publisher`) is now called `office` ("Office supplies", path `office-supplies`, single additional field `kind` "Kind", default category "Office supplies" with prefix `BM`). This applies everywhere an area appears: `area` in items and filters, import role `area:office`, counts, export, the statistics keys `inventar.items_office` and `inventar.value_office`, and the loan-terms area `inventar.office`. Tutti is in alpha; the change was made, with explicit permission, within `/api/v1` as an exception. The migration moved existing items (title and publisher are now in the remark) and forces a full offline sync. Older account exports can still be imported; the former key is mapped to `office`.

**Breaking change (2026-12-03, #494):** The area `uniform` ("Uniforms", path `uniforms`) is now called `clothing` ("Clothing", path `clothing`), because polos, shirts, trousers, and helmets are being added. The additional fields (`size`, `colour`, `cut`), the abbreviation `U`, and the default category "Uniform" remain. This applies everywhere an area appears: `area` in items, categories, and filters (including the default of `GET …/inventory/sizes`), import role `area:clothing`, counts, export, labels, the statistics keys `inventar.items_clothing` and `inventar.value_clothing`, and the loan-terms area `inventar.clothing`. The old key `uniform` is no longer accepted in the API (`422` or `404`, like any unknown area). Tutti is in alpha; the change was made, with explicit permission, within `/api/v1` as an exception. Migration 0064 moved all stored keys and forces a full offline sync. Older account exports and inventory lists can still be imported; `uniform` is mapped to `clothing`. Old web interface addresses under `/g/{slug}/inventory/uniforms…` redirect with `308` to `…/clothing…`.

**Breaking change (2026-12-03, #490):** The manufacturer, model, and location of an item and the shop in the purchase data of items and score sets are no longer free text. They can only be chosen from lists that the group maintains (`GET` and `PUT /g/{slug}/inventory/value-lists`, `GET` and `PUT /g/{slug}/shops`). Anyone who sends a value outside the list when creating or changing something gets `422` (`POST` and `PATCH …/inventory/items`, `POST` and `PUT …/scores`); a value that the object already had remains allowed until someone changes it. A model needs a manufacturer from the list and must appear in that manufacturer's model list. Imports never reject; they add unknown values to the lists. The suggestion fields `inventar.manufacturer`, `inventar.model`, `inventar.location`, `inventar.purchase_shop`, and `noten.purchase_shop` of `GET /g/{slug}/suggest/{field}` are removed (`404`). Migration 0065 fills the lists from the existing values (at most 200 per list, the most frequent ones), so nobody is locked out after the update. Account exports carry the lists under `value_lists`; older exports can still be imported. Tutti is in alpha; the change was made, with explicit permission, within `/api/v1` as an exception.

**Breaking change (2026-12-04, #512):** Categories no longer have a `size_label` field ("size label"). It is missing from the responses of `GET …/inventory/sizes` and from the categories under `…/inventory/items`; in inputs it is ignored. Sizes are called "Size" everywhere. Migration 0067 discards the stored values; older account exports can still be imported. Tutti is in alpha; the change was made, with explicit permission, within `/api/v1` as an exception.

**Breaking change (2026-12-05, #527):** An item's unit (`unit`) is no longer free text but a closed list per category (`value_options.unit`). "Stück" (or empty) is always allowed. Any other unit when creating and changing (`POST` and `PATCH …/inventory/items`) returns `422` on the field `unit`, unless the category lists `unit` in `free_fields` ("Allow other units") or the item already had exactly that unit. Without a category, only "Stück" is possible. The server stores the unit in the spelling of the list (`paar` becomes `Paar`). Account exports carry the list; older exports can still be imported. Tutti is in alpha; the change was made, with explicit permission, within `/api/v1` as an exception.

**Breaking change (2026-12-11, #735):** The order of the areas of the overview is fixed and follows the sidebar ("Für mich", the modules in module order, "Ausleihe", "Weiteres"); a member can no longer change it. The field `areas` of `PUT /g/{slug}/overview/preferences` is gone (`OverviewPreferencesIn`); a field that is still sent is a `422` since #1111, an area order stored earlier no longer has any effect. Tiles can still be ordered and hidden. New is the area `loans` ("Ausleihe") with the tiles `loans` and `loan-people`, visible like the menu of the same name. Tutti is in the alpha, the change was made within `/api/v1` as an exception.

**Breaking change (2026-12-12, #756):** Closing minutes (`POST /g/{slug}/committee/meetings/{meeting_id}/status` with `final`) now answers `status: signing` instead of `final` when the meeting names a person for the signature line chair or keeper of the minutes; only the last signature (`POST …/signatures`) sets `final`. Without a named person it stays `final`. Clients that expect `final` after closing must treat `signing` as a closed state (changes answer `409` as before). Reopening also works from `signing` and revokes all signatures. New are the routes under `…/signatures`, `…/verify`, `…/versions`, `…/signing-settings` and `…/mine/signatures` and the earlier version with status `superseded` in the header of the minutes. Tutti is in alpha, the change was made exceptionally within `/api/v1`.

**Breaking change (2026-12-14, #853):** `kind` of setlists now knows only `event` (performance or rehearsal, with a type) and `repertoire` (folder). The values `concert`, `rehearsal` and `parade` are gone from `SetlistSummary`, `SetlistDetail`, `SetlistInput` and the filter `GET /g/{slug}/setlists?kind=` (`422`). What they expressed is now the type of the group: `type_id` and `type_name` in responses, `type_id` in `SetlistInput` (omitted: the first type on create, the type stays on a change; ignored for folders; a type of another group or an unknown one `422`; a different type on a played setlist `409`). New are the routes under `/g/{slug}/setlist-types`. The migration turned the old kinds into types. Tutti is in the alpha, the change was made within `/api/v1` as an exception.

**Breaking change (2026-12-23, #1073):** `DELETE /g/{slug}/inventory/items/{item_id}` no longer deletes an issued item together with its open loan but answers `409`. Take it back first, then delete it, as with retiring. Stored data does not change. Tutti is in alpha, the change happened by way of exception within `/api/v1`.

**Breaking change (2026-12-23, #1113):** Taking helpers over from the member register or linking them (`GET …/organisation/helpers/register-candidates`, `POST …/helpers/from-register`, `PUT …/helpers/{helper_id}/register-person`) now needs `mitglieder.lesen` besides `organisation.helfer`, else `403`. Removing a link still works without the second permission. People who left, died or were erased are no longer offered. Tutti is in alpha, the change was made exceptionally within `/api/v1`.

**Breaking change (2026-12-23, #1112):** `DELETE /g/{slug}/committee/meetings/{meeting_id}` now answers `409` for reopened minutes and for a meeting with numbered decisions as well; until now minutes could be deleted after reopening them. `birthdays` is empty in `GET …/minutes` and in the sections of a meeting once the minutes are closed; minutes closed earlier stay unchanged. Tutti is in alpha, the change was made exceptionally within `/api/v1`.



General rules for all endpoints in this section:

- **Permissions:** Reading requires `inventar.lesen`, writing `inventar.schreiben`. If the permission is missing, the server responds with `403`. If the `inventar` module is switched off in the group, all endpoints respond with `404`. A non-member gets `404`. In a read-only account (`read_only`), all writing calls are `403`.
- **Own and shared items:** The group sees its own items and those that other groups of the account share with it (see [Shares](#inventory-shares)). Shared items carry `shared: true`, `owner_name`, and `share_level`. An item that the group does not see, including an item of a foreign group, responds with `404`. What a member may do with a shared item is given in the item's `permissions` (share level and own permissions). Changing, retiring, and restoring a shared item require the level `write` and `inventar.schreiben`, otherwise `403`. Only the primary group can delete.
- **Purchase data:** `purchase` appears in the output only if the member may change the item (`inventar.schreiben` in `permissions`), otherwise it is `null`.
- **Error format:** As everywhere (see README): the app can display `message`, `errors` names the refused fields of a `422`. `409` means: value already taken or state does not fit.

### GET /api/v1/g/{slug}/inventory/overview

The start page of the inventory as data (#969): the number of items per area, with the permission further figures and charts (condition, inspections, spending), and the hints. The same numbers as the page `/g/{slug}/inventory`, from the same function, without HTML, icons and colors. Overdue issues with the name of the recipient appear only with `inventar.ausgeben`, due inspections and repairs only with `inventar.schreiben`; whoever may only read gets the numbers per area and no hints (`attention` is empty).

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Response `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Errors:** `403` without `inventar.lesen`, `404` when the module is off or for a token without membership in the group.

### GET /api/v1/g/{slug}/inventory/items

Lists the items that the group sees (own and shared), page by page.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `area` | text | Only this area (`AreaOut.key`). If omitted, all areas |
| `q` | text | Search term across inventory number, name, serial number, manufacturer, and model, at most 200 characters |
| `category_id` | UUID | Only items of this category |
| `condition` | [`Condition`](modelle.md#condition) | Only items in this condition |
| `location` | text | Only items at this location, case is ignored |
| `origin` | `own`, `shared` | Only own items or items shared by other groups, respectively. Empty or omitted: both |
| `status` | `retired`, `all`, `issued`, `available`, `repair` | Empty or omitted: only items in use; `retired`: only retired items; `all`: both; `issued`: only items in use with an open issue; `available`: only those without an open issue (regardless of which group issued); `repair`: only items in use with an open or ongoing repair (`ItemOut.in_repair`) |
| `size` | text | Only items with this size (additional field `size`, e.g., for clothing). Exact comparison; case and whitespace at the edges are ignored. Empty or omitted: all sizes |
| `cut` | text | Only items with this cut (additional field `cut`, for clothing, e.g., `Herren`, #493). Compared as with `size`. Empty or omitted: all cuts |
| `name` | text | Only items with exactly this name (`SizeRowOut.name`). Case and repeated spaces are ignored. Unlike `q`, not a substring. Empty or omitted: all |
| `sort` | `number`, `name`, `category`, `condition`, `location`, `checked` | Order, default `number` |

- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ItemPage`](modelle.md#itempage). `total` is the number of all hits across all pages.
- **Errors:** `422` for an unknown `area`, `origin`, `status`, or `sort`, `condition`, or `category_id`.

### GET /api/v1/g/{slug}/inventory/export

Downloads the items that the group sees (own and shared) as a CSV or Excel file, for example for the insurance, the treasury audit, or the general assembly. The same file as the web interface's export.

- **Role:** member with `inventar.lesen`. **Module:** `inventar` (switched off: `404`).
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `format` | `csv`, `xlsx` | File format, default `xlsx` |
| `id` | UUID, repeatable | Only these selected items (from the hits of the other filters), at most 20000. If omitted, all hits |
| `area` | text | Only this area (`AreaOut.key`). If omitted, all areas |
| `q` | text | Search term as in `GET …/inventory/items`, at most 200 characters |
| `category` | UUID | Only items of this category. As in the list, `category_id` also works |
| `condition` | [`Condition`](modelle.md#condition) | Only items in this condition |
| `location` | text | Only items at this location |
| `size` | text | Only items with this size. Only takes effect with an `area` that has sizes, otherwise it is ignored |
| `cut` | text | Only items with this cut (#493). Only takes effect with an `area` that has a cut (clothing), otherwise it is ignored |
| `name` | text | Only items with exactly this name |
| `origin` | `own`, `shared` | Only own or shared items |
| `status` | `retired`, `all`, `issued`, `available`, `repair` | As in `GET …/inventory/items`, empty: only items in use |
| `sort` | `number`, `name`, `category`, `condition`, `location`, `checked` | Order, default `number` |

`page` and `per_page` do not exist; the file contains all hits.

- **Response `200`:** the file (`text/csv; charset=utf-8` or `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`) with `Content-Disposition: attachment; filename="inventar-<slug>-<bereichspfad|alle>-<YYYY-MM-DD>.<csv|xlsx>"` and `Cache-Control: private, no-store` (purchase data and names do not belong in any shared cache). One row per item.
- **Columns:** first the columns that the Excel import recognizes, so the file can be imported again unchanged: `Inventarnummer`, `Bereich`, `Kategorie`, `Bezeichnung`, `Hersteller`, `Modell`, `Seriennummer`, `Anzahl`, `Einheit`, `Zustand`, `Standort`, `Letzte Prüfung`, `Wiederbeschaffungswert`, `Anschaffungsdatum`, `Anschaffungswert`, `Händler`, `Rechnungsnummer`, `Zugeordnet an`, `Ausgabedatum`, `Geplante Rückgabe`, `Bemerkungen`. Then the additional fields of the area (without `area`, the additional fields of all areas, each once), and finally `Status` (`Verfügbar`, `Teilweise ausgegeben`, `Ausgegeben`, `Reparatur offen` (reported only), `In Reparatur` (under way), `Leer` for a stock with quantity 0, `Ausgesondert`), `Ausgesondert am`, `Grund der Aussonderung`, and `Gehört zu` (the group that owns a shared item).
- **Permissions in the content:** The file contains only what the list also shows. `Anschaffungsdatum`, `Anschaffungswert`, `Händler`, and `Rechnungsnummer` are filled in only with write permission on the item (for shared items, the share level counts). `Zugeordnet an`, `Ausgabedatum`, and `Geplante Rückgabe` only with issue permission and only if the own group issued the item. Otherwise the cells are empty.
- **Errors:** `403` without `inventar.lesen`, `404` for a non-member or if the module is switched off, `422` for an unknown `format`, `area`, `category`, `condition`, `origin`, `status`, or `sort` (unlike the web interface, which ignores unknown values), for an invalid `id`, and for more than 20000 items (`message` names the limit; then filter), `429` above the "export" limit (30 per 60 seconds and user, shared with the web interface's export, `Retry-After` gives the seconds).

### GET /api/v1/g/{slug}/inventory/sizes

Counts the stock per category, name, and size, for example for the question "Which uniform jackets are free in size 52?". The web interface has no page of its own for this; it filters the clothing list by size and status.

- **Role:** member with `inventar.lesen`. **Module:** `inventar` (switched off: `404`).
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `area` | text | Area with sizes, at most 32 characters, default `clothing`. So far only `clothing` has sizes |

- **Response `200`:** [`SizesOut`](modelle.md#sizesout). Counted are the items in use that the group sees (own and shared), a stock with its quantity. `free` is what is available: neither issued nor in repair, and either own or shared with level `issue` or `write` (pieces shared read-only count only in `total`). A stock (e.g., ten ties) counts as free with its quantity until units are issued. The numbers depend on permissions: `free` and `issued` are `null` without `inventar.ausgeben`, `in_repair` is `null` without `inventar.ausgeben` and without `inventar.schreiben`. Every reader sees `total`.
- **Errors:** `403` without `inventar.lesen`, `404` for a non-member. `422` for an area without sizes (including unknown), `message` "In diesem Bereich gibt es keine Größen."

### GET /api/v1/g/{slug}/inventory/items/by-number/{inventory_number}

Finds an item by the inventory number on its label, for example when a label has no readable QR code. Case is ignored, whitespace at the edges is ignored.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Path:** `inventory_number` may contain slashes (`A/12` is a valid value and appears unchanged in the path; other special characters are URL-encoded). Inventory numbers have at most 32 characters; a longer value finds nothing and responds with `404`.
- **Order:** If an own item matches, it comes first and wins, even if other groups share an item with the same number. Numbers are unique only within a group.
- **Response `200`:** [`ItemOut`](modelle.md#itemout). Retired items are searched too; `retired_on` shows it.
- **Errors:** `404` if the group sees no item with the number (also for more than 32 characters). `409` if the group has no own item with the number but shared items of several groups match; the app should then search in the list (`q`).

### POST /api/v1/g/{slug}/inventory/labels

Draws labels with QR code (short link), inventory number, and name for a selection of own items and returns them as a PDF. Creates missing short links. Formats as in `GET /labels/layouts`.

**Breaking change (#1285):** `query` is called `q`.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`ItemLabelInput`](modelle.md#itemlabelinput). The selection consists of `item_ids`; if none are given, the area and filters of the item list apply, narrowed by `number_from` and `number_to`. Labels come sorted by inventory number. Only own items get a label; shared items and foreign ids are silently left out.
- **Response `200`:** `application/pdf`, `Content-Disposition: attachment; filename="inventar-etiketten-<slug>.pdf"`
- **Errors:** `403` without the permission or in a read-only account, `404` if the module is switched off or for a foreign group, `429` above the "labels" limit (`Retry-After`), `422` for an unknown `layout`, unknown `area`, `start` above `per_page` of the format, an empty selection (no own items), or more labels than allowed (1000)

### GET /api/v1/g/{slug}/inventory/items/{item_id}

Returns an item that the group sees.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Response `200`:** [`ItemOut`](modelle.md#itemout)
- **Errors:** `404` for an unknown item and for one that the group does not see (including a foreign group)
- **Short link:** For an own item, this call creates the short link's code the first time (`short_code`, not in a read-only account). The list and other responses show it once it exists, otherwise `null`. Shared items have none (`null`).

### POST /api/v1/g/{slug}/inventory/items

Creates an item in the group. It belongs to the group in the path.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`ItemInput`](modelle.md#iteminput). Without `number`, the server assigns the next free number after the prefix of the category (or the area), for example `BL-0012`.
- **Response `201`:** [`ItemOut`](modelle.md#itemout)
- **Errors:** `422` also for `manufacturer`, `model`, `location`, or `purchase.purchase_shop` outside the group's lists (see `GET …/inventory/value-lists`, #490). `409` if the inventory number is already taken in the group (case is ignored). `422` for an unknown `area`, a category that does not match the area or the group, an additional field that the area does not know, a last inspection or a purchase date in the future, an instrument that does not exist (only area `instrument`), a size (`details.size`) outside the `size_options`, a color (`details.colour`) or a cut (`details.cut`, #493) outside the category's `value_options.colour` or `value_options.cut`, respectively, as long as the field is not in the category's `free_fields` (without a category, no value is possible), an inspection kind (`check_kind`) outside the `check_kinds` or an inspection interval (`check_interval_months`) outside the category's `check_intervals` (without a category, none is possible), a unit (`unit`) other than "Stück" that is not in the category's `value_options.unit`, as long as `unit` is not in `free_fields` (without a category only "Stück", #527), or values that are too long or invalid. The server stores values of a value list and inspection kinds in the spelling of the list (case). With `parent_id` (new, #631), the new item goes directly into the set of the main item, with the rules of `parent_id` at `PATCH`; if the set refuses it (main item unknown or from a foreign group, itself a part, retired, or a stock, `quantity` above 1), the server answers `422` and creates nothing. `409` does not occur for this, a new item is in no other set.

### PATCH /api/v1/g/{slug}/inventory/items/{item_id}

Changes an item. Only the fields sent change; what is missing stays.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write` of the share. **Module:** `inventar`.
- **Body:** [`ItemPatch`](modelle.md#itempatch). Rules:
  - A field that is missing stays unchanged. A field with `null` is cleared. This does not apply to `name`, `number`, `quantity`, `unit`, and `details`: there `null` is an error (`422`), `{}` clears `details`.
  - `number`: An empty number (`""` or only whitespace) and `null` keep the previous number; an existing item never loses its label.
  - `unit`: `null` or empty sets `Stück` again. Otherwise the unit must be in the category's `value_options.unit`, unless `unit` is in `free_fields` or the item already had exactly that unit (#527).
  - `manufacturer`, `model`, `location`, and `purchase.purchase_shop` must be in the group's lists, otherwise `422` (#490). A value that the item already had remains allowed; a model only together with its manufacturer; if the manufacturer changes, a model from its list must be sent too. For a shared item, the lists of its primary group apply.
  - `details` replaces **all** additional fields at once. What is not in the object sent is cleared. `null` clears all.
  - `purchase` replaces **all four** purchase data fields (`purchase_date`, `purchase_shop`, `invoice_number`, `purchase_cost`); if a field is missing in `purchase`, it is cleared. If `purchase` is missing in the body or is `null`, the purchase data stay unchanged. The receipt stays in any case.
  - `category_id`: only a category of the same area, for a shared item only one that the share allows, otherwise `422`. `null` removes the category.
  - `check_kind` and `check_interval_months`: only values from the category's lists (`check_kinds`, `check_intervals`), otherwise `422`. A value that the item already has remains allowed, even if the list no longer contains it.
  - An item's area (`area`) cannot be changed and is not in the body.
  - `parent_id` (new optional field, sets): id of the main item whose set the item joins. `null` takes it out of the set. A set has exactly one level (one main item, parts below it); only single pieces (quantity 1) and only items that are not retired can be a main item or a part. Only the primary group changes the set. A quantity above 1 for an item of a set is an error. With `parent_id: null` and `quantity` in the same request, the item is first taken out, then the quantity is set.
- **Response `200`:** [`ItemOut`](modelle.md#itemout)
- **Errors:**
  - `403` for a shared item without level `write` ("Die Freigabe erlaubt deiner Gruppe nicht, diesen Gegenstand zu ändern.") and for a shared item with `parent_id` in the body ("Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.").
  - `404` for an item that the group does not see.
  - `409` for an inventory number that is already taken in the item's group, and if the item already belongs to another set (first take it out with `parent_id: null`, then set the new main item). Also for a new category while a partner group still has the item issued and could no longer see it afterwards (#1074).
  - `422` on the field `quantity` for a quantity below the issued units of a stock ("N Stück sind ausgegeben, die Menge kann nicht darunter liegen. …"),
  - `422` for `name`, `number`, `quantity`, `unit`, or `details` with `null`, an empty `number`, a category into which the group may not move the item ("In diese Kategorie kann deine Gruppe den Gegenstand nicht verschieben."), a last inspection or a purchase date in the future, for `parent_id` of a main item that does not exist in the group (including a foreign group), of the item itself, of a main item that is itself a part or retired, of an item that itself has parts, is retired, or is not a single piece, for `quantity` above 1 for an item of a set, a new size (`details.size`), color (`details.colour`), or a new cut (`details.cut`) outside the category's list, as long as the field is not in `free_fields` (without a category no new value is possible; the item's unchanged previous value remains allowed), a new unit (`unit`) other than "Stück" outside `value_options.unit` under the same condition (#527), and otherwise invalid values. The server stores values of a value list in the spelling of the list.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/part-candidates

Lists the searched items of the group that can become part of the set of this main item (new, #631). These are exactly the ones `POST …/items/{item_id}/parts` accepts: single pieces (quantity 1), not retired, in no set, without parts themselves, and not the main item. Only the group's own items, no shared ones.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Query:** `q` (search text in inventory number, name, serial number, manufacturer, and model, at most 200 characters), `area` (key of an area, all if omitted), `category_id`. Sorted by inventory number.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ItemPage`](modelle.md#itempage), the page as for `GET …/inventory/items`. The list is empty if the item itself cannot be a main item (it is itself a part of a set, retired, or a stock with quantity above 1).
- **Errors:** `403` for a shared item ("Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.", only the primary group forms the set), `404` for an unknown item and one the group does not see (including a foreign group), `422` for an unknown `area`. A switched-off module `inventar` answers `404`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/parts

Makes several items parts of the set of this main item at once, all or nothing (new, #631). `GET …/items/{item_id}/part-candidates` supplies the candidates.

- **Role:** member with `inventar.schreiben`. Only the primary group of the main item forms the set. **Module:** `inventar`.
- **Body:** [`PartsInput`](modelle.md#partsinput), 1 to 100 ids. An id that occurs twice counts once. The rules of `parent_id` at `PATCH …/inventory/items/{item_id}` apply.
- **Response `200`:** [`ItemOut`](modelle.md#itemout) of the main item, `part_ids` names the parts including the new ones. The history of each part gets an entry "added to the set".
- **Errors:**
  - `403` for a shared item ("Nur die Gruppe, der der Gegenstand gehört, kann seinen Satz ändern.") and without `inventar.schreiben`.
  - `404` for an unknown item and one the group does not see.
  - `422` for an empty list, more than 100 ids, or an id that is not a UUID (schema error as everywhere).
  - `422` with `detail.problems` if the set rejects at least one id. `problems` has one entry `{object_id, label, error, reserved}` per rejected id: `label` is the inventory number, empty for an unknown or foreign id, `error` the reason (for example already in a set, itself a main item with parts, retired, not a single piece, the main item itself). If the main item itself cannot head a set (itself a part, retired, a stock), every id is rejected. Nothing is changed. An item that is a part of another set is also a `422` at that id, not `409`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/retire

Retires an item: it disappears from the "in use" lists, its log remains.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write`. **Module:** `inventar`.
- **Body:** [`RetireInput`](modelle.md#retireinput), both fields optional (empty body `{}`). Without `retired_on`, today applies.
- **Response `200`:** [`ItemOut`](modelle.md#itemout) with `retired_on` and `retired_reason`
- **Loans:** An issued item (open loan) cannot be retired. Free-text recipients of returned loans are anonymized (the name is removed, also in the log); members stay linked.
- **Errors:** `403` without level `write`, `404` for an item that the group does not see, `409` if the item is already retired or still issued ("Der Gegenstand ist ausgegeben. Nimm ihn vor dem Aussondern zurück."), `422` for a date in the future.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/restore

Reverses a retirement; the item is in use again.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write`. **Module:** `inventar`.
- **Body:** none
- **Response `200`:** [`ItemOut`](modelle.md#itemout)
- **Errors:** `403` without level `write`, `404` for an item that the group does not see, `409` if the item is not retired.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}

Permanently deletes an item that was created by mistake. Everything else is retired (`…/retire`).

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Loans:** An issued item (open loan, also one of a partner group, or a stock with units issued) cannot be deleted, it has to be returned first. The returned loans are deleted too, as are the free-text names of the recipients.
- **Attachments:** The item's photos and documents are deleted too, including files and previews. The account's storage is freed again.
- **Response `204`** without content
- **Errors:** `403` for an item that another group shares, even with level `write` (message "Nur die Gruppe, der der Gegenstand gehört, kann ihn löschen."). `404` for an item that the group does not see. `409` while the item is issued ("Der Gegenstand ist ausgegeben. Nimm ihn vor dem Löschen zurück.").

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments

Lists the photos and documents of an item.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`. Photos are seen by everyone who sees the item, also for a share. Documents (manuals, invoices, inspection reports) are seen only by those who may write to the item, that is, who have `inventar.schreiben` in the item's `permissions` (for a shared item only with level `write`). Without this permission, the documents are silently missing from the list.
- **Response `200`:** list of [`AttachmentOut`](modelle.md#attachmentout), photos first, then documents, each by `position`. The same list is in `ItemOut.attachments`.
- **Errors:** `404` for an item that the group does not see.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/attachments

Uploads a photo or document for an item.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write`. **Module:** `inventar`.
- **Body:** `multipart/form-data`

  | Field | Type | Required | Meaning |
  |---|---|---|---|
  | `file` | file | yes | At most the server's `MAX_UPLOAD_MB`. The server checks the content, not the name |
  | `kind` | `photo` or `document` | yes | A photo is an image (JPEG, PNG, WebP, HEIC), a document a PDF or an image |
  | `title` | text | no | Title instead of the file name, at most 200 characters |
  | `purchase_receipt` | boolean | no | Default `false`. `true` marks the document as the invoice of the purchase and replaces an earlier mark |

- **Processing:** Photos are rotated upright (EXIF orientation), stored without metadata (no EXIF, no GPS), and scaled down to at most 4000 pixels on the long edge. HEIC and MPO (photos from iPhones and cameras) become JPEG; PNG and WebP keep their format. PDFs stay unchanged; their first page is drawn as a JPEG preview. `content_type`, `size_bytes`, and `sha256` of the response describe the stored file, not the upload. An item's first photo becomes its cover image (`is_cover`).
- **Response `201`:** [`AttachmentOut`](modelle.md#attachmentout)
- **Errors:**
  - `403` without the permission or without level `write`.
  - `404` for an item that the group does not see.
  - `409` with error code `quota_exceeded` if the account's storage is full.
  - `422` for an empty, damaged, or disallowed file (other format, unreadable PDF, too many pixels, larger than `MAX_UPLOAD_MB`), a PDF as a photo, `purchase_receipt` for a photo and a title that is too long. For more than 50 attachments on the item `409` with `limit_reached`.
  - `429` above the "upload" limit (`Retry-After`).

### PATCH /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}

Changes the title, order, cover image, purchase receipt, or maintenance entry of an attachment. Only the fields sent change; the file stays.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write`. **Module:** `inventar`.
- **Body:** JSON, all fields optional ([`AttachmentPatch`](modelle.md#attachmentpatch)): `title` (empty or `null` removes it), `position`, `is_cover`, `purchase_receipt`, `maintenance_id`.
  - `is_cover: true` makes the photo the cover image; the previous one loses it. `false` changes nothing; a cover image changes only by another photo receiving it.
  - `purchase_receipt: true` marks the document as the invoice of the purchase and removes the mark from another document, `false` removes it.
  - `maintenance_id` assigns the attachment to a maintenance entry of the same item, `null` removes the link. If the cover image is assigned to a member's report (`MaintenanceOut.report` set), it loses the cover status and the next photo takes over.
- **Response `200`:** [`AttachmentOut`](modelle.md#attachmentout)
- **Errors:**
  - `403` without level `write` and for `maintenance_id` on a shared item ("Den Wartungseintrag ordnet nur die Gruppe zu, der der Gegenstand gehört."). Only the primary group changes the link.
  - `404` for an attachment that does not exist on this item (including one of another item), for a document without write permission, and for a `maintenance_id` that belongs to another item.
  - `422` for `is_cover` on a document or a photo from a member's report, `purchase_receipt: true` for a photo, a title that is too long, and `position` outside 0 to 10000.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}

Deletes an attachment with its file and preview. The account's storage is freed.

- **Role:** member with `inventar.schreiben`, for a shared item additionally level `write`. **Module:** `inventar`.
- **Response `204`** without content. If the attachment was the cover image, the next photo that does not come from a member's report takes over. If it was the purchase receipt, the `receipt_*` fields of `purchase` are empty again.
- **Errors:** `403` without level `write`, `404` for an attachment that does not exist on this item, and for a document without write permission.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/file

Downloads an attachment's file, also in parts with `Range`.

- **Role:** member with `inventar.lesen`, a document only with `inventar.schreiben` on the item. **Module:** `inventar`.
- **Request header:** `Range: bytes=…` (optional).
- **Response `200`:** the file with the attachment's media type (`image/jpeg`, `image/png`, `image/webp`, or `application/pdf`), the file name in `Content-Disposition`, and `Cache-Control: private, max-age=86400`. With `Range`, the server responds `206` with the excerpt (`Content-Range`). An attachment's file never changes; a new upload is a new attachment, so the app may cache it (`sha256` shows whether it still matches).
- **Errors:** `404` for an attachment that does not exist on this item, for a document without write permission, and if the file is missing.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/attachments/{attachment_id}/preview

Downloads an attachment's JPEG preview (for a PDF, the first page).

- **Role:** like the file. **Module:** `inventar`.
- **Response `200`:** `image/jpeg` with `Cache-Control: private, max-age=86400`, also responds to `Range`. `preview_path` in `AttachmentOut` is set only if a preview exists.
- **Errors:** `404` without a preview, otherwise like the file.

### GET /api/v1/g/{slug}/inventory/sync

What has changed in the group's inventory since the last sync: new and changed items (own and shared, including retired ones) and categories, plus entries that are gone for the group. The basis of the app's offline inventory, see [Sync inventory offline](ablaeufe.md#syncing-inventory-offline). Read only; writing stays online with the routes above.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`. If the module is switched off in the group, the server responds with `404`.
- **Query:** `since` = cursor from the previous response (omitted or empty: full sync), `limit` = entries per page, 1 to 1000, default 200 (items, categories, and deletions together).
- **Response `200`:** [`InventorySyncOut`](modelle.md#inventorysyncout). `items` are [`ItemOut`](modelle.md#itemout) as in `GET …/inventory/items`, that is, with `permissions` and `purchase` according to the member's permissions (purchase data only with `inventar.schreiben`). `categories` are [`CategoryOut`](modelle.md#categoryout), only the group's own categories, never those of a partner group. An object appears at most once per page with its current state. `has_more` true means: continue querying immediately with `cursor`.
  - **Full sync** (without `since`): first all categories, then all items by `id`, `full` is true on all pages.
  - **Delta** (with `since`): entries in the order of their change. An item comes back when it is changed, issued or taken back, gets maintenance or a short link (`short_code`), a part joins or leaves its set, the number, category, or group of a part or of the main item changes, or its category is renamed or gets a different inspection interval, and when a photo or document of the item is added, changes, or is removed. `ItemOut.attachments` in the delta shows only what the member may see (documents only with `inventar.schreiben`). `deleted` lists entries that are gone for this group: deleted, moved to another group, or no longer shared; for categories, deleted.
- **Errors:** `410` with the code `cursor_expired` if the cursor is unreadable, comes from the future, or is older than the state from which the group still knows changes. This is the case when deleted entries were removed after 90 days, when a share, a module switch, an account change, or the name of a partner group has changed, or when the members of the group or your own permissions have changed (#1120). The app then does a full sync without `since`. `422` for a `limit` outside the range. `401` without a valid token, `403` without `inventar.lesen`, `404` for a non-member and if the module is switched off.

### GET /api/v1/g/{slug}/inventory/categories

Returns the areas with their additional fields and the group's categories. The app needs both for an item's form.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Response `200`:** [`CategoriesOut`](modelle.md#categoriesout). The categories are ordered by area and `position`. If the group has no category yet, the first call creates the default categories (like the web interface, with the default values from `ItemFieldOut.default_options`), unless the account is read-only: then the list stays empty. Categories of other groups, including shared ones, are not in it.

### POST /api/v1/g/{slug}/inventory/categories

Creates a category at the end of its area.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CategoryInput`](modelle.md#categoryinput). Without `value_options`, the category starts with the default values of its area (`ItemFieldOut.default_options`, currently the cuts Herren, Damen, Unisex, and Kinder for clothing, #493). With `value_options`, only the lists sent apply; an omitted field then has no list. Under `value_options.unit` are the units other than "Stück" (the server discards a "Stück" that is sent); `unit` in `free_fields` allows other units (#527).
- **Response `201`:** [`CategoryOut`](modelle.md#categoryout)
- **Errors:** `409` if a category with the name already exists in the area (case is ignored). `422` for an unknown `area`, an empty or too long name, sizes (`size_options`) in an area without sizes, an unknown key in `value_options` or `free_fields`, a value that is too long or more than 60 values per field, an inspection kind over 100 characters, an inspection interval outside 1 to 120 months, a `check_interval_months` that is not in the `check_intervals` sent, or a prefix that does not consist of uppercase letters and digits (one letter, then up to nine uppercase letters or digits). Without `check_intervals`, `check_interval_months` is added to the list; this is how clients from before #488 keep creating categories with an inspection interval.

### PATCH /api/v1/g/{slug}/inventory/categories/{category_id}

Renames a category or changes its prefix, inspection kinds and inspection intervals, sizes, and value lists. Existing inventory numbers stay as they are; items keep their inspection kind, inspection interval, and values, even if the lists no longer contain them.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CategoryPatch`](modelle.md#categorypatch). Unlike for items, `null` for `name` and `number_prefix` **does not clear**: a missing field and `null` leave the value the same. A prefix therefore cannot be cleared. `null` clears the other fields (see [`CategoryPatch`](modelle.md#categorypatch)). `value_options` that are sent replace all value lists; only the units (`unit`, #527) stay if the key is missing, so a client that does not know `unit` does not delete the units.
- **Response `200`:** [`CategoryOut`](modelle.md#categoryout)
- **Errors:** `404` for a category that does not belong to the group. `409` if the new name is already taken in the area. `422` for an empty or too long name, a wrong prefix, sizes (`size_options`) in an area without sizes, an unknown key in `free_fields`, invalid `value_options` (unknown key, value too long, more than 60 values), invalid `check_kinds` or `check_intervals`, or a `check_interval_months` that is sent together with `check_intervals` and is not in it.

### DELETE /api/v1/g/{slug}/inventory/categories/{category_id}

Deletes a category that no item uses.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `204`** without content
- **Errors:** `404` for a category that does not belong to the group. `409` as long as items are in the category, including retired ones (the message gives the number; the items must be reassigned first). Deleting ends shares that concerned only this category, and this is recorded in the log.

### GET /api/v1/g/{slug}/inventory/value-lists

Reads the group's lists of manufacturers, models, and locations (#490). An item's manufacturer and model, location, and (score sets and items together, see `GET /g/{slug}/shops`) shop are chosen only from these lists. Manufacturers apply per area, models per area and manufacturer, locations for the whole group. The lists are closed: when creating and changing an item, a value outside the list gives `422` (the message names the field, see `ItemInput`), unless the item already had exactly this value (old values stay until someone changes them; a model stays only together with its manufacturer). A model needs a manufacturer. Imports (Excel, account import) never reject and add unknown values to the lists. A value that is removed from a list does not change any item.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Response `200`:** list of [`ValueListOut`](modelle.md#valuelistout), only lists with values: per area the manufacturers (`manufacturer`) in the order of the areas, then the models of each manufacturer (`model`), finally the locations (`location`). Lists of other groups, including those of shared items, are not in it.

### PUT /api/v1/g/{slug}/inventory/value-lists/{kind}

Replaces a list. Values are cleaned up as in `PUT /g/{slug}/shops`. An empty list deletes it. If a new manufacturer list removes a manufacturer, its model list is dropped as well.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Path:** `kind` is `manufacturer`, `model`, or `location`. The shop has its own endpoint (`PUT /g/{slug}/shops`).
- **Body:** [`ValueListIn`](modelle.md#valuelistin). `area` is required for `manufacturer` and `model`, `manufacturer` for `model` (it must be in the area's manufacturer list; the spelling of the list applies), both are absent for `location`.
- **Response `200`:** [`ValueListOut`](modelle.md#valuelistout) with the stored list
- **Errors:** `404` for an unknown `kind` (including `shop`). `403` without `inventar.schreiben`. `422` for a missing or unknown `area`, `area` or `manufacturer` for `location`, `manufacturer` for `manufacturer`, a missing or unlisted manufacturer for `model`, a value over 200 characters, or more than 200 values.

---

## Inventory: Shares

Every item belongs to exactly one group, its **primary group**. It can share its entire stock or individual categories with other groups **of the same account**, at one of three levels ([`ShareLevel`](modelle.md#sharelevel)): view, issue, edit. What a member of the receiving group may do with a shared item is the intersection of the level and their own inventory permissions in their group: someone who has only `inventar.lesen` there can only view even at level `write`, and level `read` does not allow issuing even if the member has `inventar.ausgeben`. If several shares cover an item (entire stock and a category), the highest level counts. A share takes effect only as long as the primary group has the module `inventar` switched on and both groups belong to the same account. Deleting and moving an item stay with the primary group. Every change to a share is recorded in the primary group's log.

All endpoints in this section require the permission `inventar.freigeben` (default role Inventory manager), `403` without it. If the module is switched off in the path's group, they respond with `404`.

### GET /api/v1/g/{slug}/inventory/shares

Lists the group's shares in both directions.

- **Role:** member with `inventar.freigeben`. **Module:** `inventar`.
- **Response `200`:** [`SharesOut`](modelle.md#sharesout). `given` contains all shares that the group has granted, by name of the receiving group, per group the entire stock before the categories. `received` contains only **effective** shares from other groups to this group (primary group in the same account, module switched on there), by name of the primary group.

### PUT /api/v1/g/{slug}/inventory/shares

Grants a share to another group of the account or changes the level of an existing one. A share is uniquely identified by receiving group and scope (entire stock or one category): if one already exists for it, the call only changes its level (nothing if the level is the same) and returns it with the same `id`. The call can therefore be repeated safely.

- **Role:** member with `inventar.freigeben`. **Module:** `inventar`.
- **Body:** [`ShareInput`](modelle.md#shareinput). Without `category_id`, the share applies to the entire stock.
- **Response `200`:** [`ShareOut`](modelle.md#shareout), the new or changed share
- **Errors:** `422` with `message` "Diese Gruppe gibt es in diesem Konto nicht." if `recipient_group_id` is the group itself, belongs to another account, or does not exist. The message is the same in all cases so that nothing reveals whether a group exists in a foreign account. `404` with `message` "Diese Kategorie gibt es nicht." if `category_id` is not a category of this group.

### DELETE /api/v1/g/{slug}/inventory/shares/{share_id}

Revokes a share. The receiving group then no longer sees the items it covered, unless another share continues to cover them.

- **Role:** member with `inventar.freigeben`. **Module:** `inventar`.
- **Response `204`** without content
- **Errors:** `404` for a share that the group did not grant itself, including a received one: only the primary group can revoke.
  `409` as long as the receiving group has issued items of this share; the issues must be taken back first.

---

## Inventory: Issuing

Items can be issued to a member or to a person without an account (kind `inventar.item` of the [Loans](#lending), `LoanOut`). The routes here have paths of the module; the core routes `/g/{slug}/loans` apply to this kind as well. Rules:

- **Permissions:** All four routes require `inventar.ausgeben` (default role Inventory manager), otherwise `403`. Issuing a shared item additionally requires a share of level `issue` or `write` (`403` if the level is only `read`). If the module `inventar` is switched off, all respond with `404`, as they do for non-members.
- **Stocks:** An item with `quantity` other than 1 (for example ties; 0 is an empty stock) is issued in parts to several recipients at the same time, one loan with `quantity` per issue. At most the free units across all groups (`ItemOut.free_quantity`), checked under a row lock so that two simultaneous issues do not hand out more than the stock. More is `422` ("Es sind nur noch N <unit> frei."), no free unit `409` ("Alle Einheiten sind schon ausgegeben."). A single piece accepts only quantity 1. Stocks are never part of a set. Taking back works in full or in parts (`quantity`); lost units are written off by `…/write-off`, which lowers the item's quantity. Retired items cannot be issued (`409`). Flow: [Issue stock in parts](ablaeufe.md#issuing-stock-in-part).
- **Who owns the issue:** An issue belongs to the group that made it. Only this group lists it and takes the item back or extends it. A group to which the item is shared sees only `issued` and `issued_until` on `ItemOut`, but no `loan`. A foreign issue or a loan of another kind (for example a score set) results in `404`.
- **Reservation (#453):** If an Organization project reserves an item for a period, this is a real reservation: during this period it goes to no one else by any route (web, API, scan, "Mehrere ausgeben", including the parts of a set). Issuing responds with `409`, and `message` names the project and period, for example "Vorgemerkt: Projekt „Sommerfest“ vom 16.12.2026 bis 18.12.2026. In diesem Zeitraum geht es nicht an andere.". Anyone who has `organisation.schreiben` or `inventar.schreiben` (in the group that made the reservation) may still issue with `override_reservation: true`; the exception is recorded in the history (`overridden_reservations`). A project reserves only items of its own group, never shared items of another. If a partner group issues a shared item that the owning group has reserved, the reservation is only called "another group". Issuing to the reserving project itself also requires `override_reservation`. An extension into the period counts like an issue (`409`, `override_reservation` in [`ExtendInput`](modelle.md#extendinput)). Canceled and completed projects do not block; stocks reserve units (`quantity`), only the remaining units stay issuable. Cancel: `DELETE …/items/{item_id}/reservations/{reservation_id}`.
- **Log:** Issue, extension, and return appear in the primary group's history, even if another group issued.
- **Recipient:** as with [Loans](#lending) (`member` on an exact match with a display name, otherwise `text`).

### GET /api/v1/g/{slug}/inventory/loans

Lists the open (or returned) issues of items that the group has issued.

- **Role:** member with `inventar.ausgeben`. **Module:** `inventar`.
- **Query:** `recipient` (text, at most 200 characters, part of the recipient's name), `overdue` (boolean, only overdue, default `false`, no effect with `returned`), `returned` (boolean, returned instead of open, newest first, default `false`).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`LoanPage`](modelle.md#loanpage)
- **Errors:** `403` without `inventar.ausgeben`, `404` (module off, non-member), `422` for values outside the range

### POST /api/v1/g/{slug}/inventory/items/{item_id}/loans

Issues an item that the group sees (own or shared).

- **Role:** member with `inventar.ausgeben`, for a shared item additionally level `issue` or `write`. **Module:** `inventar`.
- **Body:** [`IssueInput`](modelle.md#issueinput). With `with_parts: true`, the parts of a set go along: each part gets its own loan with the recipient, issue date, and due date of the main loan and can be taken back individually. Parts that the group does not see and retired parts silently do not go along. Parts that are already issued (including by another group) and parts without level `issue` or `write` of the share are listed with a reason in `skipped`. The others go anyway.
- **Response `201`:** [`ItemLoanOut`](modelle.md#itemloanout) with `kind` = `inventar.item`, `parts` and `skipped` are empty without `with_parts`
- **Errors:** `403` without permission or without a sufficient share, `404` for an item that the group does not see (including a foreign group, before the body is read), `409` if the item is reserved by a project in the period (and `override_reservation` is missing or the user may not use it, see "Reservation"), `409` if the item is already issued (including by another group, `message` "Das ist schon ausgegeben.", for scores "… ausgeliehen.", for a stock without a free unit "Alle Einheiten sind schon ausgegeben."), `409` with `conflict` for a retired item and an empty stock (quantity 0, all units written off as lost), `422` for a missing recipient (neither `recipient` nor `register_person_id`), `register_person_id` with the module Mitgliederverwaltung off or a person of another club, a quantity above 1 for a single piece or above the free units of a stock, a return date before the issue date, an issue in the future, an unknown `condition` (only values of [`Condition`](modelle.md#condition) or their German meaning), or schema violations

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/return

Takes back an issued item. For a stock, `quantity` takes back only some units: the rest stays as an open loan under the id from the path; the response is the new, closed loan with the returned units.

- **Role:** member with `inventar.ausgeben`. **Module:** `inventar`.
- **Body:** [`ItemReturnInput`](modelle.md#itemreturninput). With `with_parts: true`, the server also takes back the open loans of the set's parts that went to the same recipient on the same day as the main piece. A part that was issued only after that day stays out.
- **Response `200`:** [`ItemLoanOut`](modelle.md#itemloanout), `parts` lists the parts taken back along with it, `skipped` is empty
- **Errors:** `404` (loan unknown, of another group, or of another kind, before the permission check), `403` without `inventar.ausgeben` for the loan of an item, `409` (`already_done`) if the loan is already returned, `422` if `returned_on` is before the issue date or in the future, or `quantity` exceeds the issued units, or for an unknown `condition` (only values of [`Condition`](modelle.md#condition) or their German meaning)

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/write-off

Writes off lost units of an issued stock (event `written_off`): the loan (or the part) is closed with `written_off` = `true`, and the item's quantity decreases by the lost units. Only for stocks and only for issues of this group.

- **Role:** member with `inventar.ausgeben` and `inventar.schreiben` on the item (for a shared item level `write`), because writing off changes the item's quantity. **Module:** `inventar`.
- **Body:** [`WriteOffInput`](modelle.md#writeoffinput). Without `quantity`, all units of the loan; with fewer, the rest stays as an open loan under the id from the path.
- **Response `200`:** [`LoanOut`](modelle.md#loanout) of the written-off, closed loan
- **Errors:** `404` (as for return, before the permission check), `403` without `inventar.ausgeben` or without `inventar.schreiben` on the item (also at level `issue` or a revoked share), `409` with `already_done` for an already closed loan, `422` for a single piece, `quantity` above the issued units, or more units than the stock has. The stock may drop to 0 in the process

### POST /api/v1/g/{slug}/inventory/loans/{item_loan_id}/extend

Changes the planned return date of an open issue.

- **Role:** member with `inventar.ausgeben`. **Module:** `inventar`.
- **Body:** [`ExtendInput`](modelle.md#extendinput)
- **Response `200`:** [`LoanOut`](modelle.md#loanout)
- **Errors:** `404` (as above, before the permission check), `403` without `inventar.ausgeben`, `422` if the date is before the issue date, `409` if the loan is already returned (`already_done`) or the new date is later and reaches into a project's reservation (#453, also without a date = open; `message` names the project and period, `override_reservation: true` overrides it only for users with `organisation.schreiben` or `inventar.schreiben` in the reserving group). An earlier or equal date is not checked

### GET /api/v1/g/{slug}/inventory/items/{item_id}/reservations

Lists the reservations by Organization projects for an item that are not yet over (#453), by first day. During this period the item is issued to no one else, see "Reservation" above.

- **Role:** member with `inventar.lesen`. **Module:** `inventar`.
- **Response `200`:** list of [`ItemReservationOut`](modelle.md#itemreservationout), empty without a reservation. The project (`project_id`, `project_name`) appears only if the user may read it: another group's reservation on a shared item is only called "another group" (`text`), as is any reservation without `organisation.lesen`. Canceled and completed projects do not count.
- **Errors:** `403` without `inventar.lesen`, `404` for an item that the group does not see, if the module is switched off, and for non-members.

### DELETE /api/v1/g/{slug}/inventory/items/{item_id}/reservations/{reservation_id}

Cancels a project's reservation for the item, from the inventory side. The item is then free again in this period; the project loses the row.

- **Role:** member with `inventar.schreiben` or `organisation.schreiben`, in the group that made the reservation. **Module:** `inventar`.
- **Response `204`:** empty
- **Errors:** `403` without both permissions (also for another group's reservation), `404` for a reservation that the item does not have, for an unknown item, if the module is switched off, and for non-members.

### POST /api/v1/g/{slug}/inventory/loans/batch

Issues several items to the same recipient or takes several items back, for example after scanning the labels (see [Issue by scan](ablaeufe.md#issuing-by-scan)). All or nothing: if even one item does not work, nothing is saved.

- **Role:** member with `inventar.ausgeben`. **Module:** `inventar`.
- **Body:** [`LoanBatchInput`](modelle.md#loanbatchinput). `items` has 1 to 200 entries; a duplicate `item_id` counts once.
- **Issue (`action` = `issue`):** `recipient` is required. Each item gets its own loan to the same recipient with the same data (`issued_on`, `due_on`, `condition`, `note`). The rules are those of a single issue: for a stock at most the free units (`quantity` per row, default 1), not retired, not already issued (not even by another group), a shared item only with level `issue` or `write`.
- **Return (`action` = `return`):** Only items that this group issued come back. For a stock, `quantity` per row takes back units (without `quantity` all), and only as long as the group has exactly one open loan of it. `returned_on` applies to all. `condition` and `note` per entry of `items` apply to that item: the condition is a value of [`Condition`](modelle.md#condition) or its German meaning and is stored as a value on the loan (since #492; before that, the German label). If the user additionally has `inventar.schreiben` and, for a shared item, level `write`, it also becomes the item's condition (`ItemOut.condition`), otherwise only the loan's.
- **`with_parts: true`:** The parts of sets are issued along or come back along. A part whose main item is also in the list is not issued twice. On return, first all items sent come back with their own condition, then the parts that are still with the same recipient. Parts that cannot be issued are listed with a reason in `skipped` on issue; the others go anyway.
- **Response `201`:** [`LoanBatchOut`](modelle.md#loanbatchout)
- **Errors:** `403` without `inventar.ausgeben`, `404` for a non-member and if the module is switched off. `422` with `detail.problems` = `[{"object_id", "label", "error", "reserved"}]` if at least one item does not work; `problems` lists all: unknown or not visible to the group (`label` empty), already issued, retired, reserved by a project in the period (`reserved` is `true` if the user could override it with `override_reservation`; the batch issue stays all or nothing), quantity above the free units (for single pieces above 1), no issue share, on return not issued by this group, wrong data (return date before the issue date or return before the issue). `errors` names the field with its place in the list as well, such as `items.1.quantity` or `items.1.item_id`. `422` with the fields in `errors` for a missing `recipient` for `issue`, `issued_on` or `returned_on` in the future, no entries or more than 200, an unknown `action` or `condition` (on issue and return), and other schema violations.

### GET /api/v1/g/{slug}/inventory/mine

Lists the items that the group has issued to the requesting member and not yet taken back ("My equipment", the same information as the web interface's page).

- **Role:** member with `inventar.eigene`. **Module:** `inventar`. The permission does **not** need `inventar.lesen`: whoever has it sees only what was issued to themselves, not the stock. By default, the roles Inventory manager and Board have it; the role Member does not. A group whose members use the app grants it to the role Member itself. It appears in `GET /g/{slug}/permissions` and in `permissions` of `GET /me` as soon as the group has switched the module on.
- **Selection:** Open issues of this group to the requester's own membership (recipient `member`). Issues to free-text recipients, to other members, returned issues, and issues of other groups never appear, not even for an item that another group has shared.
- **Sorting:** next return (`due_on`) first, issues without a return date last, for the same date by `name` (case-insensitive).
- **Not included:** purchase data, notes, location, and replacement value. There are no fields for them.
- **Reports:** `reports` lists the damage or loss reports that the member made about this item, with status, never with costs, company, or notes (`POST …/inventory/mine/{item_id}/reports`).
- **Confirmation:** Each entry carries the state of the receipt confirmation (`confirmed_at`, `confirmed_terms`) and the loan terms that now apply to the area (`terms`, with `terms_digest`). The app shows them and confirms with `POST …/inventory/mine/confirm`. The fields are new; existing clients can ignore them.
- **Response `200`:** list of [`MyItemOut`](modelle.md#myitemout), empty without issues. An app admin without membership in the group gets an empty list, because nothing can be issued to them. With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed (#1064).
- **Errors:** `403` without `inventar.eigene`, `404` for a non-member (not an app admin) and if the module is switched off

### GET /api/v1/g/{slug}/inventory/mine/statement

Draws the member's own combined slip: all open loans to their own membership, one section per kind. The kinds count according to the member's own permissions: inventory with `inventar.eigene`, scores only with `noten.lesen`. Manufacturer, serial number, and size appear small under the items, loan terms once per area, signature lines according to the group's switches. The slip is drawn anew on every call and never stored.

- **Role:** member with `inventar.eigene` (without `inventar.lesen`). **Module:** `inventar`.
- **Response `200`:** the PDF (`application/pdf`), file name `Gesamtschein-<Datum>.pdf`, `Cache-Control: private, no-store`
- **Errors:** `403` without `inventar.eigene`, `404` for a non-member, if the module is switched off, and for an app admin without membership, `409` without an open loan, `429` above the `slips` limit (shared with the slips)

### POST /api/v1/g/{slug}/inventory/mine/confirm

In the app, the member confirms receipt of the items issued to them and the loan terms. What is stored is the time and a copy of the text of the area's terms that applied at that moment (group that issued). If there are no terms, the member only confirms receipt. The confirmation is not an electronic signature in the legal sense.

- **Role:** member with `inventar.eigene` (without `inventar.lesen`). **Module:** `inventar`.
- **Body:** [`ConfirmInput`](modelle.md#confirminput). `items` has 1 to 200 entries ([`ConfirmLineInput`](modelle.md#confirmlineinput)): `item_id` and `terms_digest`, the `terms_digest` from `MyItemOut` as last read (64 hex characters; without terms, the SHA-256 of the empty text).
- **All or nothing:** If one item does not work, nothing is saved.
- **Already confirmed:** An item that the member has already confirmed stays unchanged (the first confirmation with time and text stays, no new event).
- **Log:** The event `confirmed` ("Receipt confirmed") is created on the item, `data` as for other loan events plus `terms` (name of the area of the terms or `null`). Without loan permission, only the data and `terms` of loan events are visible.
- **Response `200`:** list of [`MyItemOut`](modelle.md#myitemout) in the order of the request.
- **Errors:** `403` without `inventar.eigene`, for a write-protected account (`read_only`), and for an AI assistant on the MCP server (it never confirms for a person, #862). `404` for a non-member, if the module is switched off, and for any item that is not openly issued to this group's own membership (foreign issue, taken back, free-text recipient, other group; also for an app admin without membership). `409` with the code `terms_changed` if the loan terms have changed since reading: the app reads `GET …/inventory/mine` again, shows the text, and sends again. `422` for an invalid body (empty or too long list, `terms_digest` not 64 hex characters).

### POST /api/v1/g/{slug}/inventory/mine/{item_id}/reports

The member reports damage or loss of an item issued to them. The report becomes an open maintenance entry of kind `repair` in the group that owns the item, even if a partner group issued it. Whoever looks after the inventory sees it on the "Maintenance" page, on the item, and in `MaintenanceOut` (`report`, `reported_by`, `report_text`). The member's text stays unchanged in `report_text`; the inventory manager can add to the work (`description`); the member sees only their own text. Like any open repair, it sets the item to `in_repair`.

- **Role:** member with `inventar.eigene` (without `inventar.lesen`). **Module:** `inventar`. Only the member to whom the item is currently openly issued may report.
- **Body:** `multipart/form-data` with `kind` ([`ReportKind`](modelle.md#reportkind), required), `description` (1 to 500 characters, required), and optionally `photo` (one photo, same formats and limits as for attachments, `MAX_UPLOAD_MB`). The photo becomes a photo of the item without EXIF data, linked to the entry, and never the cover image, not even if the cover image is deleted (`PATCH …/attachments/{attachment_id}` with `is_cover` answers `422` for this). It counts toward the account's storage.
- **Log:** The event `damage_reported` ("Damage reported") is created on the item, `data` with `report` ("Schaden" or "Verlust"), `description`, `status`, and `reported_by` (name of the member). If a partner group issued, `lending_group` (name of that group) appears instead of the name.
- **Response `201`:** [`MyReportOut`](modelle.md#myreportout). The report then also appears in `MyItemOut.reports`.
- **Errors:** `403` without `inventar.eigene` and for a write-protected account (`read_only`). `404` for a non-member, if the module is switched off, and for any item that is not openly issued to this group's own membership (foreign issue, taken back, other group; also for an app admin without membership). `409` with error code `quota_exceeded` (account storage full, only with a photo). `409` with error code `too_many_reports` if the member already has 3 open reports for this item or the item already carries 10 photos from reports (then report again without a photo). `422` for an unknown `kind`, an empty or too long `description`, and for a photo that is not an image, is broken, or is one too many for the item. `429` for too many reports (limit `reports`, 10 per day and user).

## Inventory: Stocktaking

A **stocktaking** checks the items of an area and/or location of the group and writes the result into the items when it is completed. The API uses the same services as the web interface. Rules:

- **Permissions:** All routes require `inventar.schreiben`, otherwise `403`. If the module `inventar` is switched off, all respond with `404`, as they do for non-members. A stocktaking of a foreign group or an entry of another stocktaking responds with `404`.
- **Scope:** Only own items of the primary group that are in use are counted. Shared items are never counted. The list of entries is fixed at the start (inventory number, name, and target quantity at that time).
- **State:** An open stocktaking accepts results. Any change to a completed stocktaking (changing an entry, scan, completing, deleting) responds with `409`, as does retiring while a stocktaking is still open. Other rejected values respond with `422`.

### GET /api/v1/g/{slug}/inventory/counts

Lists the group's stocktakings, open ones first, then the newest.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CountPage`](modelle.md#countpage) (without entries)
- **Errors:** `403`, `404` (module off, non-member)

### POST /api/v1/g/{slug}/inventory/counts

Starts a stocktaking with the own items in use of an area and/or location.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CountInput`](modelle.md#countinput), all fields optional (without `area` and `location`, the entire stock)
- **Response `201`:** [`CountOut`](modelle.md#countout)
- **Errors:** `403`, `404`, `422` for an unknown `area` or if there is nothing to count

### GET /api/v1/g/{slug}/inventory/counts/{count_id}

Reads a stocktaking and how far it is. The entries come from `…/entries`.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `200`:** [`CountOut`](modelle.md#countout)
- **Errors:** `403`, `404` (also for a stocktaking of a foreign group)

### GET /api/v1/g/{slug}/inventory/counts/{count_id}/entries

Lists the entries of a stocktaking, sorted by inventory number.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Filters:** `state` with `open` (not checked yet), `found` (something was found, a differing quantity too), `missing` (nothing was found) or `deviation` (the quantity differs from the target, missing ones too). `inventory_number` gives only the entry with this number, case is ignored.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CountEntryPage`](modelle.md#countentrypage)
- **Errors:** `403`, `404`, `422` for an unknown `state`

### GET /api/v1/g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}

Reads one entry.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `200`:** [`CountEntryOut`](modelle.md#countentryout)
- **Errors:** `403`, `404` (also for an entry of another stocktaking)

### DELETE /api/v1/g/{slug}/inventory/counts/{count_id}

Deletes an open stocktaking that was started by mistake.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `204`:** empty
- **Errors:** `403`, `404`, `409` for a completed stocktaking

### PATCH /api/v1/g/{slug}/inventory/counts/{count_id}/entries/{count_entry_id}

Enters the result of an entry. Fields not sent keep their value. A missing or unchecked entry has no condition.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CountEntryPatch`](modelle.md#countentrypatch)
- **Response `200`:** [`CountEntryOut`](modelle.md#countentryout)
- **Errors:** `403`, `404` (stocktaking or entry unknown, entry of another stocktaking), `409` for a completed stocktaking, `422` for a quantity that a single piece cannot have (only 0 or 1), and for a `condition` on a missing (counted 0) or not yet checked entry ("Einen Zustand gibt es nur für gefundene Gegenstände.")

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/scan

Checks off an entry via a scanned or typed inventory number (case is ignored). `inventory_number` may also be the address of a scanned QR code (`…/l/{code}`) or the bare code of an own item; the server resolves it to the inventory number. An entry previously marked as missing counts as found in the process (single piece: `found`, stock: `quantity`). An own item in use that is not on the list is added with target quantity 0.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CountScanInput`](modelle.md#countscaninput)
- **Response `200`:** [`CountScanOut`](modelle.md#countscanout). `outcome` says what happened: `found` (checked off), `added` (added), `already` (already checked off as found, unchanged), `quantity` (stock whose quantity is still to be entered via `PATCH`).
- **Errors:** `403`, `404`, `409` for a completed stocktaking, `422` if the number is not an own item in use (including a shared, retired, or unknown one)

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/finish

Completes the stocktaking and writes the result into the items: `last_checked_on` (forward only, at most today; only for found items without an inspection interval, on the item or on the category, because a stocktaking does not replace a safety inspection), the observed condition (for all found items), and, with `adopt_quantities`, the counted quantity for stocks (also 0). What is taken over is the difference to the target at the moment of counting, so anything issued, returned or changed afterwards stays right. Each checked item gets the event `counted` ("Stocktaking") in its history.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CountFinishInput`](modelle.md#countfinishinput), optional (if empty, the defaults apply)
- **Response `200`:** [`CountOut`](modelle.md#countout) with `finished_at`
- **Errors:** `403`, `404`, `409` if the stocktaking is already completed

### POST /api/v1/g/{slug}/inventory/counts/{count_id}/retire

Retires the items of missing entries of a completed stocktaking (reason "Bei der Inventur am TT.MM.JJJJ nicht gefunden"). Issued items cannot be retired and are listed in `problems`; the others are retired anyway. Items that have since been retired, moved, or deleted no longer count as missing entries.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CountRetireInput`](modelle.md#countretireinput), optional (if empty, all missing entries)
- **Response `200`:** [`CountRetireOut`](modelle.md#countretireout)
- **Errors:** `403`, `404`, `409` for a stocktaking that is still open, `422` for an id that is not a missing entry of this stocktaking (even if the item has since been retired, moved, or deleted)

## Inventory: Maintenance

Maintenance, repairs, and inspections of an item (kind [`MaintenanceKind`](modelle.md#maintenancekind)). Rules for all five routes:

- **Permissions:** `inventar.schreiben`, otherwise `403`. If the module `inventar` is switched off, they respond with `404`, as they do for non-members.
- **Only the primary group:** An item that another group shares (even with level `write`) and an entry of another group respond with `404`, and that comes before the `403`. A group to which the item is shared sees only on `ItemOut` whether it is in repair (`in_repair`) and when the next inspection is due (`next_check_on`).
- **Effect on the item:** A completed maintenance or inspection (`status` = `done`, kind `maintenance` or `inspection`) sets the item's `last_checked_on` to `done_on` if that is later than before. An open or ongoing repair (`open`, `in_progress`) sets the item's `in_repair`.
- **Only inspected categories:** An item is inspected only if its category has inspection kinds or inspection intervals (`ItemOut.checks_enabled`). Otherwise, and without a category, it is never due: `next_check_on` is `null`, `never_checked` is `false`, even with an agreed date, and it is missing from the "Due" list (unless it is in repair). An inspection (`inspection`) names with `check_kind` an inspection kind from the category's `check_kinds`; for other kinds, the server discards the value.
- **Next inspection (`next_check_on`):** The agreed date `next_due_on` of the most recent completed maintenance or inspection is decisive, unless someone has since entered a later last inspection (`last_checked_on`) by hand. Otherwise `last_checked_on` plus the inspection interval applies (`check_interval_months` of the item, otherwise of the category). `never_checked` is `true` if there is no inspection yet. "Due" means: within the next 30 days or never inspected.
- **Error `422`:** `description` empty, `reported_on` in the future, `status` = `done` without `done_on`, `done_on` with another status, `done_on` before `reported_on`, `cost` outside 0 to 99999999.99 or with more than two decimal places, an inspection kind (`check_kind`) that the item's category does not list (a value of an entry sent unchanged stays), texts that are too long.

### GET /api/v1/g/{slug}/inventory/maintenance

Lists the own items whose inspection is overdue or due within the next 30 days, then those that are only in repair. Shared items are missing.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `200`:** [`DueListOut`](modelle.md#duelistout). Order: overdue, due, only in repair.
- **Errors:** `403` without `inventar.schreiben`.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Lists the entries of an item, open ones first, then the newest.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`MaintenanceRecordPage`](modelle.md#maintenancerecordpage)
- **Errors:** `404` for an unknown item, a shared one, or one of a foreign group. `403` without `inventar.schreiben`.

### POST /api/v1/g/{slug}/inventory/items/{item_id}/maintenance

Enters a maintenance, repair, or inspection.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`MaintenanceInput`](modelle.md#maintenanceinput). Without `reported_on`, today applies.
- **Response `201`:** [`MaintenanceOut`](modelle.md#maintenanceout)
- **Errors:** `404` and `403` as above. `422` for the values above. `409` with `closed` for a retired item.

### PATCH /api/v1/g/{slug}/inventory/maintenance/{maintenance_id}

Changes an entry. Only the fields sent change; a field with `null` is cleared (not `kind`, `status`, `description`, and `reported_on`: there `422`). The rules apply to the state after the change, so an entry with `done` needs `done_on`.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`MaintenancePatch`](modelle.md#maintenancepatch)
- **Response `200`:** [`MaintenanceOut`](modelle.md#maintenanceout)
- **Errors:** `404` for an unknown entry or one of another group, `403` without `inventar.schreiben`, `422` for invalid values.

### DELETE /api/v1/g/{slug}/inventory/maintenance/{maintenance_id}

Deletes an entry that was created by mistake. The item's history keeps it.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Response `204`** without content
- **Errors:** `404` for an unknown entry or one of another group, `403` without `inventar.schreiben`.

---

## Inventory: History of an Item

An item's history (kind `inventar.item`) shows who changed what and when. It is created when the item is saved, whether through the interface or the API. Entries are immutable; a mistake is corrected with a correction as a new entry. Both endpoints require `inventar.schreiben` (default role Inventory manager), `403` without the permission. They apply only in the item's **primary group**: an item of another group, even one that is shared with this group, results in `404`, as does an unknown id. If the module `inventar` is switched off, both respond with `404`. A deleted item is no longer reachable, so its `deleted` entry is not delivered through the API.

### GET /api/v1/g/{slug}/inventory/items/{item_id}/events

Returns the item's history, newest entries first.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Events (`event`) for `inventar.item`: `created`, `updated` (`data.changes` = `{field: [old, new]}`, for field names see [`EventOut`](modelle.md#eventout)), `retired` (`data.on`, `data.reason`), `restored` (`data.on` = day of the earlier retirement), `moved` (`data.from`, `data.to` = names of the groups), `loaned` (`label` "Ausgegeben"), `extended`, `returned` (also for issues by other groups to which the item is shared; for own issues, recipient, contact, condition, and `note` appear in the entry only with `inventar.ausgeben`, otherwise only the dates `issued_on`, `due_on`, `returned_on`. For issues by another group, `recipient_name`, `recipient_kind`, `recipient_contact`, and `note` are always missing; instead `data.lending_group` names the issuing group), `counted` (stocktaking, for `data` see [`EventOut`](modelle.md#eventout)), `confirmed`, `deleted`, `correction`.
- **Errors:** `404` (foreign, shared, or unknown item, module off), `403` without `inventar.schreiben`

### POST /api/v1/g/{slug}/inventory/items/{item_id}/events

Adds a correction to the history (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `inventar.schreiben`. **Module:** `inventar`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` (as above), `403`, `422` for an empty note or one consisting only of whitespace (`message` "Bitte eine Notiz angeben.") or more than 2000 characters

### POST /api/v1/g/{slug}/inventory/import/analyze

Checks a workbook against the existing inventory and reports what `apply` would do. Nothing is changed (only missing default categories of the group are created). The file is not stored.

- **Role:** member with `inventar.schreiben`. The import takes over loans only with additionally `inventar.ausgeben`; otherwise a warning appears on the affected items and no loans are created. **Module:** `inventar`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `file` | yes | Excel (`.xlsx`, all sheets) or CSV (one sheet). The first row contains the headings |
| `plan` | no | JSON object: sheet name to `{"role": …, "columns": {heading or column index: field key}}`. Missing sheets or details keep the guessed mapping (from sheet name and headings). If a sheet specifies `columns`, that replaces the sheet's guessed column mapping entirely. If a sheet changes only the role, the columns are guessed anew for the new role, as on the web page |
| `create_categories` | no | `true` (default) creates unknown categories, `false` leaves the items without a category then |

Roles of a sheet (`role`): `items` (items, the area is in the column "Kategorie"), `area:<key>` (items of an area, `<key>` is `instrument`, `clothing`, `office`, `technology`, `event`, or `other`), `loans` (issues and returns), `maintenance` (maintenance and repairs), and `skip` (do not import).

- **Behavior:**
  - Rows of all item sheets are merged into one item via the **inventory number**. An empty entry is filled from another sheet; with two different values there is a warning, and the area's sheet (`area:<key>`) wins.
  - An inventory number that is already taken in the group **updates** the item (`update`, or `unchanged`). A second import therefore creates no duplicates. Empty cells never delete an existing value.
  - "Zugeordnet an" with "Ausgabedatum" yields an **open** loan; the sheet "Ausgabe-Rückgabe" (role `loans`) yields **returned** loans (with "Tatsächliche Rückgabe") and open loans. Loans of retired items are not imported; an item issued in Tutti is not retired. Only single pieces (quantity 1) are issued. A name of the form "Nachname, Vorname" is assigned to a member if exactly one matches (`member` = `true`), otherwise it stays a free-text recipient. The location "Musiker" only meant "issued" and is then dropped.
  - The sheet "Reparaturen-Wartung" (role `maintenance`, recognized by the sheet name) yields **maintenance entries** for items from the file or already in Tutti (`items[].maintenance`, per row `maintenance[]`). Fields: `number`, `reference` (case no., appears as "Vorgang …" in the remark), `kind`, `description`, `reported_on`, `provider`, `cost`, `status`, `done_on`, `next_due_on`, `note`. If "Art" is missing, it is guessed from the work (inspection, maintenance, otherwise repair). If the status is missing, it is `done` with "Erledigt am", otherwise `open`. If the report date is missing, the day of completion applies; for `done` without a completion day, the report date (note in `messages`). Rows with `error`: missing inventory number, description, or date, unknown number (neither in the file nor in Tutti), unreadable cell, unknown kind or status. Rows with `skip`: item with an error or retired, or the entry (item, report date, description) is already in Tutti, so a second import creates no duplicates. Maintenance needs only `inventar.schreiben`.
  - The condition "Ausgemustert" retires the item (`retire`, reason "Ausgemustert (Import)").
  - New categories (`new_categories`) get the beginning of the inventory number as prefix (`IN-0012` yields `IN`).
  - Sheets without items (stocktaking, musicians, labels, start) are skipped; the reason is in `sheets[].note`.
- **Response `200`:** [`InventoryImportResult`](modelle.md#inventoryimportresult) with `outcome` = `null`. `importable` counts new and to-be-updated items plus loans and maintenance entries of unchanged items, `errors` items, loan rows, and maintenance rows with an error (these stay out).
- **Errors:** `422` for an unreadable file or an invalid `plan` (not JSON, not an object, unknown sheet, unknown role, unknown column). `403` without `inventar.schreiben`. `404` if the module is switched off or for a foreign group. `429` at the "upload" limit (300 per hour and user, shared with the other uploads, `Retry-After` gives the seconds).

### POST /api/v1/g/{slug}/inventory/import/apply

Checks the workbook like `analyze` and writes everything without errors in **one transaction**: new categories, items, retirements, loans, and maintenance entries. Items, loan rows, and maintenance rows with an error stay out. The file must be sent along as with `analyze`; the server does not keep it.

- **Role, body, behavior:** as for `analyze` (`file`, `plan`, `create_categories`).
- **Response `200`:** [`InventoryImportResult`](modelle.md#inventoryimportresult), `outcome` states what was written.
- **Errors:** as for `analyze` (also `429`), plus `409` if the inventory changed between the check and the write (for example, a number or category was created in the meantime). Nothing was written; the app checks again.

---

## Organization: Projects

Projects and events of the group (#443). The routes use the same rules and write the same log as the app's pages. Rules for all five routes:

- **Permissions:** Reading requires `organisation.lesen` (members have it); creating, changing, and deleting require `organisation.schreiben` (roles Organization and Board). Maintaining contacts and seeing their phone numbers, email addresses, and notes additionally requires the permission `organisation.helfer` (see "Organization: Contacts"). Without the permission they respond with `403`.
- **Module and group:** If the group's module `organisation` is switched off, all routes respond with `404`, as they do for non-members. An unknown project or one of another group responds with `404`.
- **Error `422`:** Reasons: `closed_on` with a status other than `done` and `cancelled`, `closed_on` in the future, `event_starts_on` for the kind `project` (projects have no event days), an event end without a start, an end before the start (planning period and event days), a `lead_membership_id` that does not belong to a member of the group, an empty name, and texts that are too long.

### GET /api/v1/g/{slug}/organisation/overview

The figures and charts of the start page of the organisation as data (#969). The other parts of the page have their own routes: the projects with their progress in `GET …/organisation/projects`, the member's own open tasks in `GET …/organisation/mine`. The module has no hint blocks, `attention` is empty.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ModuleOverviewOut`](modelle.md#moduleoverviewout)
- **Errors:** `403` without `organisation.lesen`, `404` when the module is off or for a token without membership in the group.

### GET /api/v1/g/{slug}/organisation/members

Lists the group's members from whom a responsible person is chosen, sorted by name: the same list as the forms' person fields. With it, a client (such as the [MCP server](../mcp.md), #455) turns a name into a membership for `assignee_membership_id` or `lead_membership_id`.

- **Role:** member with `organisation.schreiben` (only those who write assign people). **Module:** `organisation`.
- **Response `200`:** list of [`MemberChoiceOut`](modelle.md#memberchoiceout).
- **Errors:** `403` without `organisation.schreiben`, `404` for non-members of the group and if the module is switched off.

### GET /api/v1/g/{slug}/organisation/projects

Lists the group's projects: ongoing ones by their next day, then the completed ones.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Query:**
  - `q` (text, optional, at most 200 characters): search in name, place, and description, ignoring case and accents.
  - `kind` (optional): `event` or `project`, see [`ProjectKind`](modelle.md#projectkind).
  - `show` (text, optional, at most 16 characters): empty shows what is not over (everything except `done` and `cancelled`), `closed` the completed and canceled ones, `all` all, or a single status ([`ProjectStatus`](modelle.md#projectstatus)).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ProjectPage`](modelle.md#projectpage), with progress and next milestone.
- **Errors:** `403` without `organisation.lesen`, `422` for an unknown `show` (`message` "Diesen Filter gibt es nicht.") or an unknown `kind`.

### POST /api/v1/g/{slug}/organisation/projects

Creates a project or event and records it in the log.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ProjectInput`](modelle.md#projectinput). Only `name` is required. `kind` defaults to `event`, `status` to `draft`. For `done` or `cancelled` without `closed_on`, today applies.
- **Response `201`:** [`ProjectOut`](modelle.md#projectout)
- **Errors:** `403` without `organisation.schreiben`, `422` see above.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}

Reads a project.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ProjectOut`](modelle.md#projectout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/projects/{project_id}

Changes a project, only the fields sent. `null` clears an optional field; `name`, `kind`, and `status` need a value.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ProjectPatch`](modelle.md#projectpatch)
- **Behavior:**
  - Completing or canceling happens via `status` (`done`, `cancelled`). `closed_on` then takes the day sent, otherwise the previous one, otherwise today. A status other than these two clears the day again (reopening).
  - `lead_membership_id` and `lead_name` replace the lead together: if one of them is sent, only what is in the body applies. Without both, the lead stays.
  - A changed status appears as its own event in the log.
- **Response `200`:** [`ProjectOut`](modelle.md#projectout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` see above, plus for a `null` sent for `name`, `kind`, or `status` ("Das Feld … braucht einen Wert.").

### DELETE /api/v1/g/{slug}/organisation/projects/{project_id}

Permanently deletes a project that was created by mistake, with its work packages, tasks, and milestones and the log of the project and tasks (it may contain freely entered names). To end a real project, use `status` = `done` or `cancelled`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben` and, when the project has cash registers, without `organisation.kasse` (#698), and for a call through the MCP server when a cash register of the project is closed (#1124).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/events

Returns the history of the project (log kind `organisation.project`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign project (also when the module is switched off), `403` without `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/events

Adds a correction to the history of the project (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `organisation.schreiben`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

---

## Organization: Work Packages and Tasks

Work packages and tasks of a project (#444), the same rules and the same log as the app's pages. The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, foreign project, package, or task `404`, `403` without permission, `422` with a text in `message`). Reading requires `organisation.lesen`, writing `organisation.schreiben`. The API does not send notifications (decision of 2026-12-05).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/packages

Lists a project's work packages in their order, each with progress.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`PackageOut`](modelle.md#packageout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/packages

Creates a work package at the end of the project.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`PackageInput`](modelle.md#packageinput). Only `name` is required.
- **Response `201`:** [`PackageOut`](modelle.md#packageout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for an empty name, texts that are too long, an end before the start, or an `assignee_membership_id` that does not belong to the group.

### PATCH /api/v1/g/{slug}/organisation/packages/{package_id}

Changes a work package, only the fields sent.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`PackagePatch`](modelle.md#packagepatch)
- **Behavior:** `position` moves the package among the project's packages (from 0, beyond the end goes to the end). `assignee_membership_id` and `assignee_name` replace the responsible person together: if one is sent, only what is in the body applies.
- **Response `200`:** [`PackageOut`](modelle.md#packageout)
- **Errors:** `404` for an unknown or foreign package, `403` without `organisation.schreiben`, `422` as for creating, plus for a `null` sent for `name` or `position` ("Das Feld … braucht einen Wert.").

### DELETE /api/v1/g/{slug}/organisation/packages/{package_id}

Deletes a work package. Its tasks and milestones stay in the project, without a package.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign package, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/tasks

Lists a project's tasks: by the order of the packages, within them by `position`, tasks without a package last.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Query:**
  - `person` (text, optional, at most 250 characters): `m:<membership id>`, `n:<name>` (freely entered name), or `none` for tasks without a person.
  - `status` (text, optional): empty all, `open` (open and in progress), `done`, or `dropped`; see [`TaskStatus`](modelle.md#taskstatus). Any other value responds with `422`.
  - `overdue` (bool, default `false`): `true` shows only tasks that are still open or in progress after their due day.
- **Response `200`:** list of [`PlannedTaskOut`](modelle.md#plannedtaskout), with `depends_on` and `schedule_conflict` (#445).
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`, `422` for an unknown `status` (`message` "Diesen Filter gibt es nicht.").

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/tasks

Creates an open task, at the end of its package.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`TaskInput`](modelle.md#taskinput). Only `title` is required. `depends_on` names what the task waits for (#445).
- **Response `201`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for an empty title, texts that are too long, times outside the quarter-hour grid or without a day, an end before the start, a package of another project, an `assignee_membership_id` that does not belong to the group, or an entry in `depends_on` that does not belong to the same project (foreign and unknown ids get the same message).

### GET /api/v1/g/{slug}/organisation/tasks

Lists the tasks that are still to be done (open and in progress) from all projects that are not `done` or `cancelled`, the next one due first.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`OpenTaskPage`](modelle.md#opentaskpage), with `project_name`.
- **Errors:** `403` without `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/tasks/{task_id}

Reads a task with its notes.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Errors:** `404` for an unknown or foreign task, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/tasks/{task_id}

Changes a task, only the fields sent. `null` clears an optional field.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`TaskPatch`](modelle.md#taskpatch)
- **Behavior:**
  - `status` sets the state; `done` records time and person (`completed_at`). A new person, new days, and a new status appear as their own events in the log.
  - `position` moves the task among the tasks of its package (from 0). A different `package_id` puts it at the end of that package, `null` takes it out of the package.
  - `assignee_membership_id` and `assignee_name` replace the person together, as for the project.
  - `depends_on` replaces the whole list of what the task waits for (#445), `[]` or `null` clears it; without the field it stays. Dates never shift in the process, not even when a predecessor shifts (decision of 2026-12-05); `schedule_conflict` in the response only names what finishes too late.
- **Response `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Errors:** `404` for an unknown or foreign task, `403` without `organisation.schreiben`, `422` as for creating, plus for a `null` sent for `title`, `priority`, `status`, or `position` ("Das Feld … braucht einen Wert.") and for a dependency that would form a cycle ("… wartet schon auf …, das ergäbe einen Kreis.").

### DELETE /api/v1/g/{slug}/organisation/tasks/{task_id}

Deletes a task that was created by mistake, with its dependencies. To end a task, use the status `done` or `dropped`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign task, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/tasks/{task_id}/events

Returns the history of the task (log kind `organisation.task`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign task (also when the module is switched off), `403` without `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/events

Adds a correction to the history of the task (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `organisation.schreiben`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/done

Checks off a task. If it is already done, it stays unchanged (idempotent, no new event).

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** none
- **Response `200`:** [`TaskDetailOut`](modelle.md#taskdetailout)
- **Errors:** `404` for an unknown or foreign task, `403` without `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/tasks/{task_id}/notes

Adds an organizers' note to the task. It appears as the event `note` in the task's history; the author is the token's user.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`NoteInput`](modelle.md#noteinput)
- **Response `201`:** [`TaskDetailOut`](modelle.md#taskdetailout), with the new note at the top.
- **Errors:** `404` for an unknown or foreign task, `403` without `organisation.schreiben`, `422` for an empty or too long note.

---

## Organization: Milestones and Dependencies

Milestones of a project with state and what they wait for (#445). The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, foreign project or milestone `404`, `403` without permission, `422` with a text in `message`). Reading requires `organisation.lesen`, writing `organisation.schreiben`.

- **Dependencies:** Tasks and milestones have the field `depends_on`, a list of [`DependencyIn`](modelle.md#dependencyin) (`kind` `task` or `milestone`, `id`). Only tasks and milestones of the same project are allowed; an entry of another project, of another group, and an unknown id get the same message. An entry that would make tasks and milestones wait on each other in a cycle, and an entry pointing to itself, respond with `422`. When sent, `depends_on` replaces the whole list.
- **Dates:** Dates are never adjusted automatically (decision of 2026-12-05). If a task starts or a milestone falls before the end of a predecessor that is not yet done, `schedule_conflict` names its name, as a hint. Days are compared; on the same day only if both have a time.
- **Event day:** If the project has an event day (`event_starts_on`), it appears as a fixed milestone in the list (`fixed` `true`, `id` `null`, name "Veranstaltungstag"). It can be neither changed nor deleted here; its day comes from the project. It is `reached` as soon as the day arrives, never `overdue`; open tasks leading to it are all open tasks due up to that day.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/milestones

Lists a project's milestones by day and time, with the event day as a fixed entry (first on the same day).

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`MilestoneOut`](modelle.md#milestoneout). `open_task_ids` names the open tasks that lead to the milestone: everything it waits for, directly or via other tasks and milestones; a completed task or a reached milestone ends the chain.
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/milestones

Creates an open milestone.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`MilestoneInput`](modelle.md#milestoneinput). `name` and `due_on` are required.
- **Response `201`:** [`MilestoneOut`](modelle.md#milestoneout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for an empty name, a missing day, a time outside the quarter-hour grid, a package of another project, or an invalid entry in `depends_on` (see above).

### PATCH /api/v1/g/{slug}/organisation/milestones/{milestone_id}

Changes a milestone, only the fields sent.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`MilestonePatch`](modelle.md#milestonepatch)
- **Behavior:** `reached_on` marks the milestone as reached on that day, `null` reopens it. `depends_on` replaces the whole list, `[]` or `null` clears it, without the field it stays.
- **Response `200`:** [`MilestoneOut`](modelle.md#milestoneout)
- **Errors:** `404` for an unknown or foreign milestone, `403` without `organisation.schreiben`, `422` as for creating, plus for a `null` sent for `name` or `due_on` ("Das Feld … braucht einen Wert."), a `reached_on` in the future, and a cycle.

### DELETE /api/v1/g/{slug}/organisation/milestones/{milestone_id}

Deletes a milestone. What waited for it no longer waits afterward; what it waited for itself is dropped with it.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign milestone, `403` without `organisation.schreiben`.

---

## Organization: Schedule

A project's schedule for a Gantt chart (#446). The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, foreign project `404`, `403` without permission). The server computes periods and states; the app draws the chart itself.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/timeline

Returns the schedule's rows with computed period and state, the dependencies, the event days, and the axis that the web page would choose. Read only, nothing changes.

**Breaking change (#1285):** `first_day` and `last_day` are called `starts_on` and `ends_on`.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Parameters:** `slug` (group) and `project_id` (project) in the path, no query parameters.
- **Response `200`:** [`TimelineOut`](modelle.md#timelineout).
  - `rows` are in the chart's order: first each work package in its order (`level` 0), below it its tasks and milestones (`level` 1), then tasks and milestones without a package (`level` 0). Each row is a [`TimelineRowOut`](modelle.md#timelinerowout).
  - `dependencies` are the arrows ([`TimelineLinkOut`](modelle.md#timelinelinkout)), `violated` `true` if the successor starts before the unfinished predecessor ends.
  - `starts_on` and `ends_on` are the axis range. It covers all rows, the event days, and the planning period, and today, as long as the project is neither completed nor canceled. `scale` is `day` up to 31 days, `week` up to 180 days, otherwise `month`. If nothing has a day, `starts_on`, `ends_on`, and `scale` are `null`.
- **Errors:** `404` for an unknown or foreign project, a switched-off module, or missing membership, `403` without `organisation.lesen`.

---

## Organization: Checklists

Checklists of a project with items that can be checked off, e.g., for the festival day (#447). The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, foreign project, checklist, or item `404`, `403` without permission, `422` with a text in `message`). Reading requires `organisation.lesen`, writing and `…/check` `organisation.schreiben`. Members with only `organisation.eigene` check off their own items via `POST …/mine/checklist-items/{checklist_item_id}/check` (see "Organization: My Tasks").

- **Order:** An item with `at_time` is placed by time among the items with a time when created and when the time changes; one without a time goes to the end. With `position` in the `PATCH`, it can be moved deliberately.
- **Checkmark:** A checkmark that is already set keeps time and person (`checked_at`, `checked_by_name`), even if it is set again. `reset` deletes all checkmarks of a checklist, for example for the second festival day.
- **Responsible persons:** Either a member (`assignee_membership_id`) or a name without an account (`assignee_name`). A member of another group responds with `422`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/checklists

Lists a project's checklists in their order, each with its items.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`ChecklistOut`](modelle.md#checklistout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/checklists

Creates a checklist at the end of the project, optionally with items right away.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ChecklistInput`](modelle.md#checklistinput). `name` is required, at most 500 items.
- **Response `201`:** [`ChecklistOut`](modelle.md#checklistout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for an empty or too long name or title, a time outside the quarter-hour grid, a package of another project, or a member of another group. With `422`, nothing is saved. For an item, `errors` names the place in the list (`items.1.title`).

### GET /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Reads a checklist with its items.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ChecklistOut`](modelle.md#checklistout)
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Changes a checklist, only the fields sent.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ChecklistPatch`](modelle.md#checklistpatch)
- **Response `200`:** [`ChecklistOut`](modelle.md#checklistout)
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.schreiben`, `422` for a `null` sent for `name` or `position` ("Das Feld … braucht einen Wert."), an empty or too long name, or a package of another project.

### DELETE /api/v1/g/{slug}/organisation/checklists/{checklist_id}

Deletes a checklist with all items.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/checklists/{checklist_id}/reset

Deletes all checkmarks of a checklist. The items stay.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** none
- **Response `200`:** [`ChecklistOut`](modelle.md#checklistout) without checkmarks
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/checklists/{checklist_id}/items

Lists a checklist's items in their order.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/checklists/{checklist_id}/items

Adds an item: with a time, by time among the items with a time; otherwise at the end.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ChecklistItemInput`](modelle.md#checklistiteminput). `title` is required.
- **Response `201`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Errors:** `404` for an unknown or foreign checklist, `403` without `organisation.schreiben`, `422` for an empty or too long title, a time outside the quarter-hour grid, or a member of another group.

### PATCH /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}

Changes an item, only the fields sent. If `at_time` changes, the item is reordered; a checkmark that is set stays unchanged.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ChecklistItemPatch`](modelle.md#checklistitempatch)
- **Response `200`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Errors:** `404` for an unknown or foreign item, `403` without `organisation.schreiben`, `422` as for creating, plus for a `null` sent for `title` or `position`.

### DELETE /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}

Deletes an item.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign item, `403` without `organisation.schreiben`.

### POST /api/v1/g/{slug}/organisation/checklist-items/{checklist_item_id}/check

Checks off an item or removes the checkmark. The checkmark carries the token's time and person; a checkmark that is already set keeps both.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`CheckInput`](modelle.md#checkinput), default `checked: true`.
- **Response `200`:** [`ChecklistItemOut`](modelle.md#checklistitemout)
- **Errors:** `404` for an unknown or foreign item, `403` without `organisation.schreiben`.

---

## Organization: Notes and Review

Notes and the review of a project (#449). The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, foreign project or note `404`, `403` without permission, `422` with a text in `message`). Reading requires `organisation.lesen`, writing `organisation.schreiben`.

- **Texts:** `body` and `text` are plain text: a blank line separates paragraphs, a line starting with `# ` is a heading (as with the loan terms). The app draws them itself; the server never returns HTML. At most 40000 characters.
- **Note or task note:** These notes belong to the project or a work package. A task's notes (`…/tasks/{task_id}/notes`) are something different.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/notes

Lists a project's notes, newest day first.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/notes

Adds a note to the project. The author is the token's user.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ProjectNoteInput`](modelle.md#projectnoteinput). `title` is required; without `noted_on`, today applies.
- **Response `201`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for an empty or too long title, a text that is too long, or a package of another project.

### GET /api/v1/g/{slug}/organisation/notes/{note_id}

Reads a note.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Errors:** `404` for an unknown note or one of another group, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/notes/{note_id}

Changes a note, only the fields sent. The author stays.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ProjectNotePatch`](modelle.md#projectnotepatch)
- **Response `200`:** [`ProjectNoteOut`](modelle.md#projectnoteout)
- **Errors:** `404` for an unknown or foreign note, `403` without `organisation.schreiben`, `422` as for creating, plus for a `null` sent for `title` or `noted_on` ("Das Feld braucht einen Wert.").

### DELETE /api/v1/g/{slug}/organisation/notes/{note_id}

Deletes a note.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign note, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/review

Reads a project's review (what went well, what should go differently next time). Without a review, `text` is `null`; the route still responds with `200`.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ReviewOut`](modelle.md#reviewout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/review

Writes the review and replaces the previous one. An empty or missing `text` removes it.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ReviewInput`](modelle.md#reviewinput)
- **Response `200`:** [`ReviewOut`](modelle.md#reviewout) in the stored state
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for a text that is too long.

---

## Organization: Documents and Photos

Documents and photos of a project (#449), structured like the attachments in the inventory. Reading requires `organisation.lesen`, uploading, changing, and deleting `organisation.schreiben`. Photos of a feedback entry (`feedback_id`, #620) are an exception: list, single read, file, preview and sync show them only to the author and those who evaluate the entry, everybody else misses them in lists and gets `404`. A project, task, or document of another group responds with `404`, as does a switched-off module or a non-member.

- **Files:** A photo is rotated upright and rewritten without metadata (EXIF, GPS), HEIC becomes JPEG. A document is a PDF or an image. A new file is always a new document; a document's file never changes.
- **Limits:** At most 200 documents and photos per project, each file at most the server's `MAX_UPLOAD_MB`. The upload counts toward the account's storage.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/documents

Lists a project's documents, then its photos, each newest first.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`DocumentOut`](modelle.md#documentout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/documents

Uploads a document or photo to a project.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** `multipart/form-data`

  | Field | Type | Required | Meaning |
  |---|---|---|---|
  | `file` | file | yes | At most the server's `MAX_UPLOAD_MB`. The server checks the content, not the name |
  | `kind` | `photo` or `document` | yes | [`AttachmentKind`](modelle.md#attachmentkind). A photo is an image (JPEG, PNG, WebP, HEIC), a document a PDF or an image |
  | `title` | text | no | Title instead of the file name, at most 200 characters |
  | `task_id` | UUID | no | Task of the same project to which the file belongs |

- **Response `201`:** [`DocumentOut`](modelle.md#documentout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `409` with error code `quota_exceeded` (account storage full, see [README, Errors](README.md#errors)) and with `limit_reached` if the project already has 200 documents, `422` for a wrong file (type, content, size) or a task of another project, `429` at the "upload" limit.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}

Reads a document's details.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`DocumentOut`](modelle.md#documentout)
- **Errors:** `404` for an unknown or foreign document, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/documents/{document_id}

Changes a document's title or task, only the fields sent. An empty `title` removes it, `task_id: null` detaches the task.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`DocumentPatch`](modelle.md#documentpatch)
- **Response `200`:** [`DocumentOut`](modelle.md#documentout)
- **Errors:** `404` for an unknown or foreign document, `403` without `organisation.schreiben`, `422` for a title that is too long or a task of another project.

### DELETE /api/v1/g/{slug}/organisation/documents/{document_id}

Deletes a document with file and preview. The account's storage is freed.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign document, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}/file

Downloads a document's file. The route answers `Range` with `206`; the response may be cached privately for one day (`Cache-Control: private, max-age=86400`), because the file never changes.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200` or `206`:** the file with `Content-Type` and file name (`content_type`, `filename` from [`DocumentOut`](modelle.md#documentout))
- **Errors:** `404` for an unknown or foreign document or if the file is missing, `403` without `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/documents/{document_id}/preview

Downloads a document's JPEG preview (`inline`). It exists only if `preview_path` in [`DocumentOut`](modelle.md#documentout) is set. This route also answers `Range`.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200` or `206`:** `image/jpeg`
- **Errors:** `404` for an unknown or foreign document or without a preview, `403` without `organisation.lesen`.

---

## Organization: Contacts

A group's contacts (suppliers, authorities, helpers) and their link to projects (#449).

- **Permissions:** Reading the list, a contact, and a project's contacts requires `organisation.lesen`. Creating, changing, and deleting a contact requires `organisation.helfer` (default roles Organization and Board, not Member); linking, changing the role, and removing on the project require `organisation.schreiben`. Without the permission `403`.
- **Personal data:** `phone`, `email`, and `note` are `null` in every response if the caller does not have `organisation.helfer`; `details` is then `false`. Name, company, and the role on the project are seen by everyone with `organisation.lesen`. Anyone who needs `phone` in the client checks `details`, not for `null` (an empty field is also `null`).
- **Module and group:** If the module is switched off or the caller is not a member, all routes respond with `404`, as they do for an unknown or foreign contact, a foreign link, or a foreign project. `422` with a text in `message` for values that break a rule.
- **Deleting:** A deleted contact disappears from the list. Its links on projects remain with their role; `contact_id` and `contact` are then `null` ("Kontakt gelöscht").

### GET /api/v1/g/{slug}/organisation/contacts

Lists the group's contacts by name.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Parameters:** `q` (text, at most 200 characters, no) searches name and company.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ContactPage`](modelle.md#contactpage)
- **Errors:** `403` without `organisation.lesen`, `422` for a `q` that is too long.

### POST /api/v1/g/{slug}/organisation/contacts

Creates a contact.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`ContactInput`](modelle.md#contactinput). `name` is required.
- **Response `201`:** [`ContactOut`](modelle.md#contactout) with `details: true`
- **Errors:** `403` without `organisation.helfer`, `422` for an empty or too long name or fields that are too long.

### GET /api/v1/g/{slug}/organisation/contacts/{contact_id}

Reads a contact.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ContactOut`](modelle.md#contactout), `phone`, `email`, and `note` only with `organisation.helfer`
- **Errors:** `404` for an unknown or foreign contact, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/contacts/{contact_id}

Changes a contact, only the fields sent.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`ContactPatch`](modelle.md#contactpatch)
- **Response `200`:** [`ContactOut`](modelle.md#contactout) with `details: true`
- **Errors:** `404` for an unknown or foreign contact, `403` without `organisation.helfer`, `422` as for creating, plus for a `null` sent for `name` ("Das Feld braucht einen Wert.").

### DELETE /api/v1/g/{slug}/organisation/contacts/{contact_id}

Deletes a contact. Its links remain on the projects without a contact; the role stays.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign contact, `403` without `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/contacts

Lists a project's contacts with their role there, deleted contacts last.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`ContactLinkOut`](modelle.md#contactlinkout), `contact.phone`, `contact.email`, and `contact.note` only with `organisation.helfer`
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/contacts

Links a contact of the group to the project.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ContactLinkInput`](modelle.md#contactlinkinput). `contact_id` is required.
- **Response `201`:** [`ContactLinkOut`](modelle.md#contactlinkout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` for a contact of another group (or unknown) or a role that is too long.

### PATCH /api/v1/g/{slug}/organisation/contact-links/{contact_link_id}

Changes a contact's role on the project. An empty role removes it.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ContactLinkPatch`](modelle.md#contactlinkpatch)
- **Response `200`:** [`ContactLinkOut`](modelle.md#contactlinkout)
- **Errors:** `404` for an unknown or foreign link, `403` without `organisation.schreiben`, `422` for a role that is too long.

### DELETE /api/v1/g/{slug}/organisation/contact-links/{contact_link_id}

Removes a contact from the project. The contact stays in the group.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign link, `403` without `organisation.schreiben`.

---

## Organization: Helper Directory and Requests

A group's helper directory (people with and without an account) and the projects' request lists (#542): who was asked for which project, with reply, shifts, wishes, and who asked.

- **Permissions:** All routes in this section require `organisation.helfer` (default roles Organization and Board, not Member), `403` without it. This applies to reading, too: the directory holds phone, email, and notes of people without an account; they are never visible without this permission, not even to members with `organisation.lesen`.
- **Module and group:** If the module is switched off or the caller is not a member, all routes respond with `404`, as they do for an unknown or foreign person, request, or a foreign project. `422` with a text in `message` for values that break a rule (for example a member or person of another group).
- **Deleting:** If a person is deleted, their requests on the projects are kept but anonymized: `person_id`, `note`, and `wishes` are then `null`, `name` is "Person gelöscht".

### GET /api/v1/g/{slug}/organisation/helpers

Lists the group's helper directory by last name.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `q` | text, at most 200 characters | searches name, affiliation, phone, and email |
| `circle` | text, at most 200 characters | only this circle |
| `affiliation` | text, at most 200 characters | only this affiliation |
| `archived` | bool, default `false` | `true` returns the archived instead of the active people |
| `stale` | bool, default `false` | only people who are proposed for deletion (neither asked nor planned in for longer than `retention_years`) |

- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`HelperPage`](modelle.md#helperpage)
- **Errors:** `403` without `organisation.helfer`, `422` for a search text that is too long.

### POST /api/v1/g/{slug}/organisation/helpers

Creates a person in the helper directory.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`HelperInput`](modelle.md#helperinput). `last_name` is required.
- **Response `201`:** [`HelperOut`](modelle.md#helperout)
- **Errors:** `403` without `organisation.helfer`, `422` for an empty or too long name, fields that are too long, or a circle that is not in the group's list.

### POST /api/v1/g/{slug}/organisation/helpers/from-members

Adds members to the directory. The person is linked to the membership; their name follows the display name. Members who are already in the directory are skipped.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`MembersInput`](modelle.md#membersinput)
- **Response `201`:** list of [`HelperOut`](modelle.md#helperout) of the newly created people (empty if all were already there)
- **Errors:** `403` without `organisation.helfer`, `422` for a membership of another group (or unknown), an unknown circle, or an empty or too long list.

### GET /api/v1/g/{slug}/organisation/helpers/register-candidates

Lists what can be taken over or linked from the member register (#721): register people who are not in the directory yet (without people who left, died or were erased), and directory people without a link whose name matches exactly one register person.

- **Role:** member with `organisation.helfer` and `mitglieder.lesen` (since #1113). **Module:** `organisation`, plus `mitglieder` in the group.
- **Response `200`:** [`RegisterCandidatesOut`](modelle.md#registercandidatesout)
- **Errors:** `403` without one of the two permissions, `404` while the member management module is off in the group.

### POST /api/v1/g/{slug}/organisation/helpers/from-register

Adds people of the member register to the directory, linked to their record. Name, phone and email come from the register (phone and email only if the record shares them with the club). People who are already in the directory are skipped.

- **Role:** member with `organisation.helfer` and `mitglieder.lesen` (since #1113). **Module:** `organisation`, plus `mitglieder`.
- **Body:** [`RegisterInput`](modelle.md#registerinput)
- **Response `201`:** list of [`HelperOut`](modelle.md#helperout) of the newly created people (empty if all were already there)
- **Errors:** `403` without one of the two permissions, `404` while the member management module is off, `422` for a person of another club (or unknown), a person who left or died, an unknown circle, or an empty or too long list.
### POST /api/v1/g/{slug}/organisation/helpers/import

Checks an Excel (`.xlsx`) or CSV list of helpers and, with `dry_run=false`, writes it to the card index. The default is the check (`dry_run=true`): it writes nothing and reports per row what a real run would do. People who are already in the card index are not added again, and a circle the group's list does not know yet is added (`new_circles`). With `project_id` the request list of that project takes the "answer" column, and then people already in the card index count as importable too. Everything is written in one transaction, the file is never stored.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** `multipart/form-data`

| Field | Type | Meaning |
|---|---|---|
| `file` | file, required | CSV or `.xlsx`, at most `MAX_UPLOAD_MB` of the server |
| `mapping` | text (JSON), optional | field to column, as a column index (from 0) or column name, for example `{"last_name": 1, "email": "E-Mail"}`. Fields: `first_name`, `last_name`, `name` (first and last name in one column), `phone`, `email`, `circle`, `affiliation`, `note`, `answer`. Without it, it is guessed from the column headers |
| `project_id` | UUID, optional | project of the group whose request list gets the answers |
| `dry_run` | bool, default `true` | `true` only checks, `false` writes |

- **Response `200`:** [`HelperImportResult`](modelle.md#helperimportresult)
- **Errors:** `422` for an unreadable file or a mapping that is not a JSON object. `403` without `organisation.helfer`. `404` for a project of another group. `422` if neither `name` nor `last_name` is mapped to a column, and in a real run if there is nothing to import (`importable` is 0). `429` above the limit `upload`. Rows with an invalid phone number or email are not an error of the route: they appear with a note in `rows`, and in a real run the old text goes to the person's note while the field stays empty (`skipped`). Valid values of the same row are kept.

### GET /api/v1/g/{slug}/organisation/helpers/settings

Reads the directory's circles and retention period.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `200`:** [`HelperSettingsOut`](modelle.md#helpersettingsout)
- **Errors:** `403` without `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helpers/settings

Changes circles and retention period, only the fields sent. A person keeps their circle even if it drops out of the list.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`HelperSettingsPatch`](modelle.md#helpersettingspatch)
- **Response `200`:** [`HelperSettingsOut`](modelle.md#helpersettingsout) as stored
- **Errors:** `403` without `organisation.helfer`, `422` for a circle that is too long or a number outside 1 to 20.

### GET /api/v1/g/{slug}/organisation/helpers/{helper_id}

Reads a person in the directory.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `200`:** [`HelperOut`](modelle.md#helperout)
- **Errors:** `404` for an unknown or foreign person, `403` without `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helpers/{helper_id}

Changes a person, only the fields sent. A `null` sent clears an optional field.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`HelperPatch`](modelle.md#helperpatch)
- **Response `200`:** [`HelperOut`](modelle.md#helperout)
- **Errors:** `404` for an unknown or foreign person, `403` without `organisation.helfer`, `422` as for creating, plus for a `null` sent for `last_name` or `archived` ("Das Feld braucht einen Wert.").

### DELETE /api/v1/g/{slug}/organisation/helpers/{helper_id}

Deletes a person. Their requests remain anonymized (see above).

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign person, `403` without `organisation.helfer`.

### PUT /api/v1/g/{slug}/organisation/helpers/{helper_id}/register-person

Links a directory person to a record of the member register, or removes the link (#721). Afterwards `first_name`, `last_name`, `phone` and `email` of [`HelperOut`](modelle.md#helperout) show the register values.

- **Role:** member with `organisation.helfer`, for a new link also `mitglieder.lesen` (since #1113). **Module:** `organisation`, plus `mitglieder`.
- **Body:** [`RegisterLinkInput`](modelle.md#registerlinkinput). `register_person_id` = `null` removes the link.
- **Response `200`:** [`HelperOut`](modelle.md#helperout)
- **Errors:** `403` without `organisation.helfer` and for a new link without `mitglieder.lesen`, `404` while the member management module is off or for an unknown or foreign person, `422` if the register person does not belong to this club, has left or died, `409` with `already_exists` if the person is already a helper in the group or the helper is a member of the group.

### GET /api/v1/g/{slug}/organisation/helpers/{helper_id}/requests

Lists the projects for which the person was asked, newest first, with reply and shifts.

**Breaking change (#1275):** The list comes in pages.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`HelperProjectPage`](modelle.md#helperprojectpage)
- **Errors:** `404` for an unknown or foreign person, `403` without `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/requests

Reads a project's request list by name, with the replies of the predecessor project ("previous year").

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `status` | [`RequestStatus`](modelle.md#requeststatus) | only this reply |
| `mine` | bool, default `false` | only requests that the caller made ("asked by me"); an app admin without membership gets an empty list |
| `circle` | text, at most 200 characters | only people of this circle |
| `q` | text, at most 200 characters | searches the names |

- **Response `200`:** list of [`HelperRequestOut`](modelle.md#helperrequestout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `422` for an unknown `status` or a text that is too long.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/requests

Puts people from the directory on the request list. Anyone already on it is skipped.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`HelperRequestInput`](modelle.md#helperrequestinput)
- **Response `201`:** list of [`HelperRequestOut`](modelle.md#helperrequestout) of the new requests
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `422` for a person of another group (or unknown) or an empty or too long list.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/requests/previous

"Take over previous year": puts every person of the predecessor project openly on the list. The people's notes stay; notes and wishes of the old requests do not come along. Anyone already on the list is skipped.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `200`:** [`TakeOverOut`](modelle.md#takeoverout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `422` if the project has no predecessor project.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/requests/export

Downloads the request list as an Excel or CSV file, a working list for those who ask. It contains phone, email, and notes.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Query:** `format` (`xlsx` or `csv`, default `xlsx`).
- **Response `200`:** the file (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` or `text/csv; charset=utf-8`) with `Content-Disposition: attachment`. The columns carry names that the directory's import recognizes: `Vorname`, `Nachname`, `Telefon`, `E-Mail`, `Kreis`, `Zuordnung`, `Antwort`, `Angefragt von`, `Angefragt am`, plus shifts, wishes, note, and the previous year's reply.
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `422` for an unknown `format`, `429` above the "export" limit (30 per 60 seconds and user, shared with the other exports, `Retry-After` gives the seconds).

### GET /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Reads a request.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `200`:** [`HelperRequestOut`](modelle.md#helperrequestout)
- **Errors:** `404` for an unknown or foreign request, `403` without `organisation.helfer`.

### PATCH /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Changes a request, only the fields sent. If the reply changes from `open` to another and the requester is missing, the caller and today's date are entered.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`HelperRequestPatch`](modelle.md#helperrequestpatch)
- **Response `200`:** [`HelperRequestOut`](modelle.md#helperrequestout)
- **Errors:** `404` for an unknown or foreign request, `403` without `organisation.helfer`, `422` for a value that breaks a rule (for example shifts outside 0 to 99 or a requester from another group), and for a `null` sent for `status` ("Das Feld braucht einen Wert."), also when the person was deleted from the card index at the same moment (#1057).

### DELETE /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}

Removes a request from the list. The person stays in the directory.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign request, `403` without `organisation.helfer`.

### GET /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}/events

Returns the request's history (log kind `organisation.request`), newest entries first.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe created and changed requests with `data.changes` = `{field: [old, new]}`.
- **Errors:** `404` for an unknown or foreign request, `403` without `organisation.helfer`.

### POST /api/v1/g/{slug}/organisation/helper-requests/{helper_request_id}/events

Adds a correction to the history (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above, `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

---

## Organization: Templates and Recurrence

Templates for recurring events (#448). A template holds work packages, tasks, milestones, and checklists with days relative to the event day (for `project`, to the first day) and with roles instead of people. The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, `422` with a text in `message`).

- **Permissions:** All template routes require `organisation.vorlagen`, `403` without it. Creating a project from a template additionally requires `organisation.schreiben`. `copy` and `shift` require only `organisation.schreiben`.
- **Info sheets:** Texts, switches, and place and hint of the areas (#607) come along with "Plan next time" and in templates (part `info_sheet` in `extras`, see "Organization: Info Sheets"). The contact (name and phone) comes along only with `copy`, never into a template, and the picture never does.
- **Foreign groups:** An unknown template, an unknown project, or one of another group responds with `404`. This also applies to `template_id` in the body of `POST …/projects/{project_id}/template`.
- **Document:** A template is the same document as the file for export and import ([`TemplateDocument`](modelle.md#templatedocument), format `tutti.organisation.template`, version 1). The API rejects unknown fields with `422`.
- **Error `422` when writing a template:** violation of a rule, e.g., an offset outside the allowed range, a time that is not on a quarter hour, a reference to an unknown key, or a cycle in `depends_on`. `errors` names the path in the document of the template, such as `tasks.2.due_offset`, with `document.` before it when replacing. A cycle and too many entries together belong to no single field.

### GET /api/v1/g/{slug}/organisation/templates

Lists the group's templates by name.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `200`:** list of [`TemplateSummaryOut`](modelle.md#templatesummaryout) with the number of entries and the projects created from it.
- **Errors:** `403` without `organisation.vorlagen`.

### POST /api/v1/g/{slug}/organisation/templates

Creates a template from a document, such as an exported file.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`TemplateDocument`](modelle.md#templatedocument)
- **Response `201`:** [`TemplateOut`](modelle.md#templateout)
- **Errors:** `403` without `organisation.vorlagen`, `422` see above.

### GET /api/v1/g/{slug}/organisation/templates/{template_id}

Reads a template with its entire content.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `200`:** [`TemplateOut`](modelle.md#templateout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`.

### PUT /api/v1/g/{slug}/organisation/templates/{template_id}

Replaces a template's entire content. Projects that were already created do not change.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`TemplateReplaceInput`](modelle.md#templatereplaceinput): the content as `document` and the `version` you read
- **Response `200`:** [`TemplateOut`](modelle.md#templateout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`, `409` `version_conflict` when somebody saved since this `version`, `422` see above.

### DELETE /api/v1/g/{slug}/organisation/templates/{template_id}

Deletes a template. Projects that were created from it remain.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/templates/{template_id}/preview

Converts the template's days to an anchor day and suggests people. The suggestions come from the template's latest project: for each role, the person who most often held it there. The route writes nothing.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Query:** `anchor` (date `YYYY-MM-DD`, required): event day for `event`, first day for `project`.
- **Response `200`:** [`PreviewOut`](modelle.md#previewout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`, `422` for a missing or invalid `anchor` or if a day would then lie outside the limits for date fields (#1057, #1183, see [Conventions](README.md#conventions)).

### POST /api/v1/g/{slug}/organisation/templates/{template_id}/projects

Creates a project from a template. The project afterward no longer depends on the template: it remembers `origin_template_id` and the template's latest project as `origin_project_id`; later changes to the template do not affect it.

- **Role:** member with `organisation.vorlagen` and `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`UseInput`](modelle.md#useinput). If `people` or `lead` are missing, the suggestions apply as in the preview; `lead` as `{}` leaves the lead empty, roles not named in `people` stay without a person.
- **Response `201`:** [`ProjectOut`](modelle.md#projectout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen` or without `organisation.schreiben`, `422` without `anchor` (required), if a `membership_id` does not belong to a member of the group or if a day would then lie outside the limits for date fields (#1183, see [Conventions](README.md#conventions)). For a person, `errors` names the place in the list (`people.1.membership_id`).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/people

Lists the people who are responsible for something in the project, with their previous role. The `person_key` values are the keys for `roles` when saving as a template.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `200`:** list of [`PersonOfProjectOut`](modelle.md#personofprojectout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.vorlagen`, `422` if the project has days but no day to which it is anchored (event day or first day), or an event has days but no event day yet.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/template

Saves a project as a template: days become offsets to the event day, people become roles, states, checkmarks, and completion days are dropped.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`SaveInput`](modelle.md#saveinput). With `template_id`, the route replaces the content of that template; otherwise it creates a new one.
- **Response `201`:** [`TemplateOut`](modelle.md#templateout)
- **Errors:** `404` for an unknown or foreign project or a `template_id` of another group, `403` without `organisation.vorlagen`, `422` if the project has days but no anchor day, if an event has days but no event day yet, or a value violates a rule. Without `organisation.schreiben`, the project stays unchanged; with the permission, the route also writes the roles into the project's entries so that the next project can suggest the people.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/copy

"Plan next time": plans a project without a template once more on a new day. The days move with the anchor day, contacts come along, states, checkmarks, and completion days do not. The original appears in the result as `origin_project_id`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`CopyInput`](modelle.md#copyinput). With `requests: true`, the requests to helpers (#542) come into the new project as open requests. This additionally requires `organisation.helfer`, because the requests carry names from the helper directory.
- **Response `201`:** [`ProjectOut`](modelle.md#projectout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben` or, with `requests: true`, without `organisation.helfer`, `422` without `anchor` (required) or for an event that has days but no event day yet, or if a day would then lie outside the limits for date fields (#1057, #1183, see [Conventions](README.md#conventions)). A day stored earlier with a typing error in the year comes along and does not hold up the copy. If the typing error is in the event day or first day of the old project, the answer is `422` until it is corrected there, as soon as a right day would become wrong by it.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift

Shifts all of a project's days, to a new anchor day or by a number of days. The project's log carries the event `shifted`.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ShiftInput`](modelle.md#shiftinput), exactly one of `anchor` and `days`.
- **Response `200`:** [`ProjectOut`](modelle.md#projectout) with the new days
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schreiben`, `422` if neither or both values are sent ("Bitte entweder anchor oder days angeben."), if `anchor` comes with a project without an anchor day, if `days` is 0, or if a day would then lie outside the limits for date fields (#1057, #1183, see [Conventions](README.md#conventions)). `detail.errors` names `anchor` or `days`, whichever was sent. Nothing changes then. A day stored earlier with a typing error in the year moves along and does not hold up the project.

---

## Organization: Shift Plan

A project's shift plan (#541): days, areas, shifts with assigned people and placeholders, and responsibilities (persons in charge, first, last). The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, `422` with a text in `message`).

- **Permissions:** Reading requires only `organisation.lesen`; the plan contains names, never phone numbers. Every change requires `organisation.schichten`, `403` without it. The roles Organization and Board have the permission, the role Member does not. It is independent of `organisation.schreiben` and `organisation.helfer`.
- **Foreign groups:** An unknown project, an unknown day, area, shift, assignment, or responsibility, or one of another group responds with `404`.
- **Version:** Every shift carries a `version` that increases with every change to the shift or its places. Whoever changes the shift or places or deletes the shift sends the `version` that was read (in the body, for `DELETE` as a query). If it differs, the API responds with `409` and the text in `message`; this way two organizers do not overwrite each other. Without `version`, the check is skipped.
- **Changing with `PATCH`:** Only fields sent change. `null` clears only fields that may be empty (title of a day, color of an area, end and label of a shift, placeholder and own time of a place); `null` for a required field such as `needed`, `kind`, `places`, or `tentative` responds with `422`. A changed shift resets own times that are no longer within it to the whole shift. An own end time "until close" extends at most to 03:00 the next day. Archived people cannot be reassigned.
- **Times:** Times are on quarter hours. An end before the start means the next day; `until_close` ("until close") appears without `end_time`.
- **More than needed:** More people may be assigned than needed (`over`). Overlaps of a person with other shifts, also in other projects of the group, are shown by `…/shift-plan/people`, before assigning by `…/shift-plan/elsewhere`; they prevent nothing.
- **Helper directory:** The number of shifts per person flows into the requests as `shifts_planned`; `mismatch` shows where acceptance and plan diverge (see [`HelperRequestOut`](modelle.md#helperrequestout)).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan

Reads the whole plan: days, areas, shifts with places (by day and start), responsibilities, and the figures overall, per day, and per area.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ShiftPlanOut`](modelle.md#shiftplanout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan.pdf

Draws the shift plan as a PDF in the print design of the group: logo at the top right, group name and title in the decorative font, primary color of the group. One page per day as long as the day fits on one page (column width by content, smaller header, font down to 6.5 pt); otherwise the day continues on further pages with the note "<weekday> does not fit on A4, print on A3". An SVG logo is printed through the print PNG made when it was uploaded. No phone numbers are included. It is the same file as that of the web page `…/shifts.pdf`, meant for sharing and printing in the apps.

- **Role:** member with `organisation.lesen`. **Module:** `organisation` (switched off: `404`).
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `day` | date `YYYY-MM-DD`, optional | only this day; every day of the plan without |
| `paper` | `a4` (default) or `a3` | paper, always landscape |
| `marks` | [`ShiftMarks`](modelle.md#shiftmarks), default `none` | marks: `gaps` red bar and "N missing" on a red highlight on shifts with open places, `unasked` yellow highlight behind assigned people not asked yet (only with `organisation.helfer`, otherwise nothing is marked and there is no error), `both` both; with marks a legend is in the bottom margin; without `marks` the PDF is unchanged |

- **Response `200`:** the PDF (`application/pdf`) as a download: `Content-Disposition: attachment` with the file name "Schichtplan <project>[ <day>].pdf" (in English "Shift plan <project>[ <day>].pdf"), `Cache-Control: private, no-store`
- **Errors:** `404` for a day that is not in the plan and for an unknown or foreign project, `403` without `organisation.lesen`, `422` for an unknown `paper` or `marks` or an invalid date, `429` above the limit `shifts`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/people

Lists every person in the plan (directory person or member) with their shifts and responsibilities by name. Shifts of the same directory person at the same time in other projects of the group that are not done or cancelled are listed under `overlaps_elsewhere` (#1182), like the warning when assigning on the web.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `overlaps` | bool, default `false` | only people whose shifts overlap, also with another project |

- **Response `200`:** list of [`ShiftPersonOut`](modelle.md#shiftpersonout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/elsewhere

Lists the shifts of the named directory persons in the other projects of the group, for a warning before somebody is assigned (#1257). The persons need not be in the plan yet; for assigned ones `…/shift-plan/people` names the same shifts under `overlaps_elsewhere`. Only projects that are not done or cancelled count, and only the days of this plan with the day before and after each.

Two times overlap when each starts before the other ends. A shift that directly follows the other is no overlap.

**Breaking change (#1325):** `person_id` is called `person_ids`.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `person_ids` | UUID, 1 to 100 times | persons of the helper directory; repeat for several |

- **Response `200`:** list of [`PersonShiftElsewhereOut`](modelle.md#personshiftelsewhereout), those of one person together and by start. Whoever has no such shift or is not in the directory of the group is missing.
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`, `422` without `person_ids`, for more than 100 or an invalid UUID.

### GET /api/v1/g/{slug}/organisation/shifts/{shift_id}

Reads a shift with its places and `version`.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Errors:** `404` for an unknown or foreign shift, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-days

Adds a day to the plan (setup, event, or teardown).

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftDayInput`](modelle.md#shiftdayinput)
- **Response `201`:** [`ShiftDayOut`](modelle.md#shiftdayout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`, `409` with `already_exists` for a day that the plan already has, and with `limit_reached` when the upper limit is reached.

### PATCH /api/v1/g/{slug}/organisation/shift-days/{shift_day_id}

Changes a day, only the fields sent.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftDayPatch`](modelle.md#shiftdaypatch)
- **Response `200`:** [`ShiftDayOut`](modelle.md#shiftdayout)
- **Errors:** `404` for an unknown or foreign day, `403` without `organisation.schichten`, `422` as for creating.

### DELETE /api/v1/g/{slug}/organisation/shift-days/{shift_day_id}

Deletes a day with its shifts, places, and responsibilities. If the bring list (#544) has categories on that day, it stays: first delete the categories or move them to another day.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign day, `403` without `organisation.schichten`, `409` (`in_use`) as long as the bring list has categories on that day.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-areas

Adds an area to the plan, for example cash desk or dishwashing.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftAreaInput`](modelle.md#shiftareainput); `location` and `hint` appear on the info sheets (#607)
- **Response `201`:** [`ShiftAreaOut`](modelle.md#shiftareaout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`, `409` with `already_exists` for a name that the plan already has, and with `limit_reached` when the upper limit is reached, `422` for an unknown color.

### PATCH /api/v1/g/{slug}/organisation/shift-areas/{shift_area_id}

Changes an area, only the fields sent.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftAreaPatch`](modelle.md#shiftareapatch)
- **Response `200`:** [`ShiftAreaOut`](modelle.md#shiftareaout)
- **Errors:** `404` for an unknown or foreign area, `403` without `organisation.schichten`, `422` as for creating.

### DELETE /api/v1/g/{slug}/organisation/shift-areas/{shift_area_id}

Deletes an area with its shifts, places, and persons in charge.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign area, `403` without `organisation.schichten`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-plan/shifts

Adds a shift to an area on a day.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftCreateInput`](modelle.md#shiftcreateinput)
- **Response `201`:** [`ShiftOut`](modelle.md#shiftout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`, `422` for times off the quarter hours or a day or area of another project, `409` with `limit_reached` when the upper limit is reached.

### PATCH /api/v1/g/{slug}/organisation/shifts/{shift_id}

Changes a shift, only the fields sent. The places stay.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftPatch`](modelle.md#shiftpatch), with the `version` that was read.
- **Response `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Errors:** `404` for an unknown or foreign shift, `403` without `organisation.schichten`, `409` if the shift has changed since it was read, `422` as for creating.

### DELETE /api/v1/g/{slug}/organisation/shifts/{shift_id}

Deletes a shift with its places.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `version` | number, optional | version of the shift that was read; a different one results in `409` |

- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign shift, `403` without `organisation.schichten`, `409` for a differing `version`.

### POST /api/v1/g/{slug}/organisation/shifts/{shift_id}/assignments

Fills places of a shift with a person from the directory or a placeholder (a group that gets names only later).

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftAssignmentInput`](modelle.md#shiftassignmentinput), with the `version` of the shift that was read.
- **Response `201`:** [`ShiftOut`](modelle.md#shiftout), the shift with all places and new `version`.
- **Errors:** `404` for an unknown or foreign shift, `403` without `organisation.schichten`, `409` if the shift has changed since it was read (`version_conflict`), the person is already in the shift (`already_exists`) or archived (`archived`), `422` for a person of another group, an own time outside the shift, or if neither person nor placeholder is sent.

### PATCH /api/v1/g/{slug}/organisation/shift-assignments/{shift_assignment_id}

Changes own time, "tentative", or the number of places of a placeholder.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftAssignmentPatch`](modelle.md#shiftassignmentpatch), with the `version` of the shift that was read.
- **Response `200`:** [`ShiftOut`](modelle.md#shiftout)
- **Errors:** `404` for an unknown or foreign assignment, `403` without `organisation.schichten`, `409` for a differing `version`, `422` for a value that violates a rule.

### DELETE /api/v1/g/{slug}/organisation/shift-assignments/{shift_assignment_id}

Frees a place again.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `version` | number, optional | version of the shift that was read; a different one results in `409` |

- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign assignment, `403` without `organisation.schichten`, `409` for a differing `version`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/shift-roles

Enters a person in charge, a first, or a last person for a day.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`ShiftRoleInput`](modelle.md#shiftroleinput)
- **Response `201`:** [`ShiftRoleOut`](modelle.md#shiftroleout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`, `422` for `lead` without an area, person and member at the same time, a person or member of another group, neither person nor role, `409` with `limit_reached` when the upper limit is reached.

### DELETE /api/v1/g/{slug}/organisation/shift-roles/{shift_role_id}

Deletes a responsibility.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign responsibility, `403` without `organisation.schichten`.

---

## Organization: Info Sheets

The info sheet for helpers (#607): per person a front with greeting, assignment, tasks, and contact and a back with notes, printed as PDF. The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, `422` with a text in `message`).

- **Permissions:** Setting up and printing for others requires `organisation.schichten`, `403` without it. A member's own sheet requires `organisation.eigene` (see "Organization: My Tasks").
- **Foreign groups:** An unknown project or one of another group responds with `404`.
- **Texts:** `intro`, `plan_note`, `work_note`, and `closing` may contain the placeholders `{vorname}`, `{name}`, `{fest}`, `{verein}`, and `{datum}`, at most 2000 characters. While the project has no texts of its own (`own` is `false`), the API returns the texts of the group's print template ("Print templates" in the administration).
- **Phone:** The sheet carries only the contact's number, never a number from the helper directory.
- **Areas:** Place (`location`) and hint (`hint`) of an area are fields of the area in the shift plan; without a place the sheet shows the project's location.
- **Copies and templates:** Texts and switches come along with "Plan next time" and in templates (part `info_sheet` in `extras`), as do place and hint of the areas. The contact comes along only with `copy`, never into a template, and the picture never does.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Reads texts, picture, contact, and switches of the info sheet.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `200`:** [`InfoSheetOut`](modelle.md#infosheetout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Stores the project's info sheet. The body replaces everything: omitted texts are stored empty, omitted switches are on. Afterwards `own` is `true`.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`InfoSheetFields`](modelle.md#infosheetfields)
- **Response `200`:** [`InfoSheetOut`](modelle.md#infosheetout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`, `422` for a text that is too long, a phone number with letters or without `contact_name`, or an `image_id` that is not a photo (PNG, JPEG, WebP) of the project's documents.

### DELETE /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheet

Deletes the project's own texts: it uses the texts of the group's print template again (`own` is `false`). If the project has no texts of its own, nothing changes and the response is the same.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `200`:** [`InfoSheetOut`](modelle.md#infosheetout) with the info sheet that now applies
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.schichten`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/info-sheets.pdf

Draws the info sheets of the people in the shift plan as PDF, by last name. Every print remembers what the sheets showed, for "Changed since the last print" on the web page.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `person_id` | UUID, optional | only this person of the card index (with the member it is linked to) |
| `membership_id` | UUID, optional | only this member, also when they are entered only through a duty |
| `day` | date `YYYY-MM-DD`, optional | only people with a shift on this day |
| `area_id` | UUID, optional | only people with a shift in this area |
| `format` | `a5` (default) or `a4` | `a5`: two sheets on A4 landscape with cut marks, `a4`: one per page |
| `duplex` | bool, default `true` | double-sided; with `a5` the backs are swapped for turning over the short edge |

- **Response `200`:** the PDF (`application/pdf`) as a download with `Content-Disposition: attachment`, `Cache-Control: private, no-store`
- **Errors:** `404` for an unknown or foreign project and whenever the selection yields nobody with a sheet (`person_id` without a sheet, `day` or `area_id` without duties of people, an empty plan), `403` without `organisation.schichten`, `422` for an unknown `format`, an invalid date or more than 1000 sheets in one PDF (then print by day or area), `429` above the limit `shifts`.

---

## Organization: Bring List

A project's bring list (#544): per day of the shift plan, categories such as cake or salad with the need and the commitments with person, kind, quantity, note, and "uncertain". The rules of the section "Organization: Projects" apply (module switched off or non-member `404`, `422` with a text in `message`).

- **Permissions:** Reading requires only `organisation.lesen`; the list contains names, never phone numbers. Every change requires `organisation.helfer` (roles Organization and Board), `403` without it. Members do not sign themselves up.
- **Foreign groups:** An unknown project, an unknown category or commitment, or one of another group responds with `404`.
- **Days:** A category belongs to a day of the same project's shift plan (`day_id`, see "Organization: Shift Plan"). A name appears only once per day (case-insensitive).
- **Figures:** Uncertain commitments (`tentative`) count separately and do not cover the need. `missing` and `surplus` of a day are the sums of its categories; a surplus of cake does not offset missing salads. A need of `0` means "no target": nothing is missing, nothing is too much.
- **Previous year:** If the project has a predecessor project (#448), each category carries in `last_year` the figures of the category of the same name on the same day (distance to the anchor day) of the predecessor.
- **Deleted people:** If a person is deleted from the helper directory, their commitments remain with `person_id` `null` and the name "Person gelöscht" and keep counting as before; `tentative` stays.
- **Copies and templates:** "Plan next time" and templates take over categories and need (part `bring` in `extras`), never commitments.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/bring-list

Reads the list: each day of the shift plan with its categories (in their order), their commitments and figures, the sums per day and overall, and the previous year's figures.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`BringListOut`](modelle.md#bringlistout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/bring-categories

Creates a category on a day.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`BringCategoryInput`](modelle.md#bringcategoryinput)
- **Response `201`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `409` with `already_exists` for a name that the day already has, and with `limit_reached` for more than 200 categories per project, `422` for a day of another project.

### GET /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Reads a category with commitments, figures, and the previous year's.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Errors:** `404` for an unknown or foreign category, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Changes day, name, need, or order, only the fields sent. The commitments stay with the category, even on another day. Without `position` (or with `null`), the category keeps its place; on a new day it goes to the end.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`BringCategoryPatch`](modelle.md#bringcategorypatch)
- **Response `200`:** [`BringCategoryOut`](modelle.md#bringcategoryout)
- **Errors:** `404` for an unknown or foreign category, `403` without `organisation.helfer`, `422` as for creating and for `null` in `day_id`, `name`, or `needed`.

### DELETE /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}

Deletes a category with all commitments.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign category, `403` without `organisation.helfer`.

### POST /api/v1/g/{slug}/organisation/bring-categories/{bring_category_id}/pledges

Enters a commitment: a person from the helper directory or a name. The same person may commit to several kinds.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`BringPledgeInput`](modelle.md#bringpledgeinput)
- **Response `201`:** [`BringPledgeOut`](modelle.md#bringpledgeout)
- **Errors:** `404` for an unknown or foreign category, `403` without `organisation.helfer`, `422` without person and name or for a person of another group, `409` with `limit_reached` for more than 500 commitments per category.

### PATCH /api/v1/g/{slug}/organisation/bring-pledges/{bring_pledge_id}

Changes a commitment, only the fields sent. A `person_id` replaces the name, a `name` without `person_id` replaces the person. The commitment of a deleted person (`person_id` `null`, "Person gelöscht") can be changed without naming anybody and stays nameless until a `person_id` or a `name` is sent.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Body:** [`BringPledgePatch`](modelle.md#bringpledgepatch)
- **Response `200`:** [`BringPledgeOut`](modelle.md#bringpledgeout)
- **Errors:** `404` for an unknown or foreign commitment, `403` without `organisation.helfer`, `422` as for creating and for `null` in `quantity` or `tentative`.

### DELETE /api/v1/g/{slug}/organisation/bring-pledges/{bring_pledge_id}

Deletes a commitment.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign commitment, `403` without `organisation.helfer`.

### Slips of the bring list (#608)

A category can have a slip template (a front with text and placeholders, a back with ingredients to tick). The commitments become numbered slips to print. Slips never show a phone number.

- **Rights:** reading templates needs `organisation.lesen`, creating, changing and deleting them `organisation.vorlagen`, the PDF `organisation.helfer`; without it `403`. Module switched off or non-member `404`, as for a template, project or category of another group.
- **Numbers:** They run per category (`next_slip_number`). A commitment gets one number per piece on its first print (`slip_numbers` of the commitment) and keeps it on every later print. Blank slips (`blank`) draw from the same counter. The PDF leaves out categories without a slip template.
- **Placeholders in the text:** `{vorname}`, `{fest}`, `{tag}`, `{ort}`, `{uhrzeit}`, `{verein}`. `{ort}` and `{uhrzeit}` come from `drop_off_place` and `drop_off_time` of the category.
- **Storage:** A picture and the example count towards the storage of the account. When it is full, both answer `409` with `code` `quota_exceeded`.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates

Lists the slip templates of the group by name.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/bring-slip-templates

Creates a slip template without a picture.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`SlipTemplateInput`](modelle.md#sliptemplateinput)
- **Response `201`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `403` without `organisation.vorlagen`, `409` with `already_exists` for a name the group already has, and with `limit_reached` for more than 50 templates per group, `422` for texts that are too long or more than 40 ingredients.

### POST /api/v1/g/{slug}/organisation/bring-slip-templates/example

Creates the example template "Kuchen" with texts, ingredients and the drawing of a cake ("Create example cake"). If the name is taken, it gets a number. No body.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `201`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `403` without `organisation.vorlagen`, `409` with `limit_reached` for more than 50 templates and with `quota_exceeded` when the storage is full.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Reads a slip template.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Changes a slip template, only the fields that are sent. `title` and `body` may be `null`, `ingredients` replaces the whole list.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`SlipTemplatePatch`](modelle.md#sliptemplatepatch)
- **Response `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`, `422` as for creating and for `null` in `name`.

### DELETE /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}

Deletes a slip template with its picture. Categories using it are left without a template (`slip_template_id` `null`); numbers already given stay.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Downloads the picture of a template.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** the picture as `image/png`, `Cache-Control: private, no-store`
- **Errors:** `404` for an unknown or foreign template and for a template without a picture (`has_image` `false`), `403` without `organisation.lesen`.

### PUT /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Replaces the picture of a template. PNG, JPEG or WebP up to 2 MB; a PNG of at most 1200 pixels is stored.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** `multipart/form-data` with the field `file`
- **Response `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout)
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`, `422` for another type or a file that is too large or not readable, `409` (`quota_exceeded`) when the storage is full, `429` above the limit `upload`.

### DELETE /api/v1/g/{slug}/organisation/bring-slip-templates/{slip_template_id}/image

Removes the picture of a template.

- **Role:** member with `organisation.vorlagen`. **Module:** `organisation`.
- **Response `200`:** [`SlipTemplateOut`](modelle.md#sliptemplateout) with `has_image` `false`
- **Errors:** `404` for an unknown or foreign template, `403` without `organisation.vorlagen`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/bring-slips.pdf

Gives the numbers of the chosen slips and returns them as PDF. Without a selection, the firm commitments of all categories with a slip template are printed.

**Breaking change (#1285):** `pledge_id` is called `pledge_ids`. The server ignores the old name like every unknown query parameter and prints the slips of all firm commitments of the selection.

- **Role:** member with `organisation.helfer`. **Module:** `organisation`.
- **Parameters (query):**
  - `day` (date, optional): only categories of this day
  - `category_id` (UUID, optional): only this category
  - `pledge_ids` (UUID, repeatable, at most 500, optional): only these commitments, also uncertain ones
  - `tentative` (bool, default `false`): print uncertain commitments too (without `pledge_ids`)
  - `blank` (number 0 to 100, default `0`): blank slips per category, numbers go on
  - `blank_only` (bool, default `false`): only blank slips, no commitments
  - `format` (`a5` or `a4`, default `a5`): `a5` puts two on A4 landscape, `a4` one per page
  - `duplex` (bool, default `true`): both sides; the backs of A5 are swapped for turning over the short edge
- **Response `200`:** the PDF (`application/pdf`) as a download with `Content-Disposition: attachment`, `Cache-Control: private, no-store`
- **Errors:** `404` for an unknown or foreign project, `403` without `organisation.helfer`, `422` for a category or commitment that is not part of the selection, a selection without any slip, an unknown `format` or more slips than one PDF takes (nothing is numbered then), `429` above the limit `shifts`.

---

## Organization: Links with Inventory and Score Archive

A project refers to material from the inventory (reservation for a period) and to setlists from the score archive (#453). The rules of the section "Organization: Projects" apply (non-member `404`, text in `message`).

- **Permissions:** Reading requires `organisation.lesen`, every change `organisation.schreiben`, otherwise `403`.
- **Modules:** The reservation routes respond with `404` as long as the group's module `inventar` is switched off or the user may not read the inventory (`inventar.lesen`); the setlist routes as long as `noten` is off or `noten.lesen` is missing. This also applies to `GET`, `PATCH`, and `DELETE` of a single reservation or link.
- **Foreign groups:** An unknown project, an unknown reservation or link, or one of another group responds with `404`.
- **Error `422`:** for an item that the group does not see, a period with the end before the start or longer than a year, units that do not fit (above 1 for a single piece, above the stock), or a setlist of another group. One already linked is `409` with `already_exists`, a maximum that is reached `409` with `limit_reached`.
- **Reservation:** A project's reservation is a real reservation. In the period, the item is issued to no one else, see [Inventory: Issuing](#inventory-issuing). Anyone who has `organisation.schreiben` or `inventar.schreiben` may override it (`override_reservation`) or cancel it. Canceled and completed projects do not block; stocks reserve units. `hints` of a reservation warn if the item is issued or in repair during the period or was reserved twice.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/reservations

Lists the project's reserved items by first day and name, with hints.

- **Role:** member with `organisation.lesen`. **Module:** `organisation` (and `inventar`).
- **Response `200`:** list of [`ReservationOut`](modelle.md#reservationout)
- **Errors:** `404` for an unknown or foreign project and if the inventory is switched off, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/reservations

Reserves an item for a period of the project.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `inventar`).
- **Body:** [`ReservationInput`](modelle.md#reservationinput)
- **Response `201`:** [`ReservationOut`](modelle.md#reservationout)
- **Errors:** `404` for an unknown or foreign project and if the inventory is switched off, `403` without `organisation.schreiben`, `422` for an unknown or invisible item, an item of another group (shared; only own items can be reserved), an end before the start, a period longer than a year, or units that do not fit.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/reservations/checklist

Turns the reservations into the project's "Material" checklist or adds what is missing from it.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `inventar`).
- **Response `200`:** [`MaterialChecklistOut`](modelle.md#materialchecklistout), `added` is 0 if the list already had every item
- **Errors:** `404` for an unknown or foreign project and if the inventory is switched off, `403` without `organisation.schreiben`, `409` with `conflict` without reservations.

### GET /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Reads a reservation with its hints.

- **Role:** member with `organisation.lesen`. **Module:** `organisation` (and `inventar`).
- **Response `200`:** [`ReservationOut`](modelle.md#reservationout)
- **Errors:** `404` for an unknown or foreign reservation and if the inventory is switched off, `403` without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Changes a reservation's period, units, or note, only the fields sent. The item stays.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `inventar`).
- **Body:** [`ReservationPatch`](modelle.md#reservationpatch)
- **Response `200`:** [`ReservationOut`](modelle.md#reservationout)
- **Errors:** `404` as above, `403` without `organisation.schreiben`, `422` for a wrong period or units that do not fit.

### DELETE /api/v1/g/{slug}/organisation/reservations/{reservation_id}

Cancels the reservation; the item is free again in the period.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `inventar`).
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign reservation and if the inventory is switched off, `403` without `organisation.schreiben`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/committee

"Discussed in the committee" (#772): lists where the committee's minutes dealt with the project, newest meeting first, with the item and the decisions linked to the item or the project. Confidential items and their decisions never appear. Without `ausschuss.lesen` or with the module `ausschuss` off the list is empty, without an error.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** list of [`ProjectDiscussionOut`](modelle.md#projectdiscussionout)
- **Errors:** `403` without `organisation.lesen`, `404` for an unknown or foreign project.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/cost-center

Tells whether the project is a cost center of the accounting (#693). The books belong to the club and may run in another group, so nothing from them is returned, only whether they exist and the code.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`.
- **Response `200`:** [`ProjectCostCenterOut`](modelle.md#projectcostcenterout).
- **Errors:** `403` without `organisation.lesen`, `404` for an unknown project or one of another group.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/cost-center

Makes the project a cost center or stops that. Switching off deletes a cost center without bookings and archives one with bookings, what is booked stays assigned. No right in the accounting is needed.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation`.
- **Body:** [`ProjectCostCenterIn`](modelle.md#projectcostcenterin).
- **Response `200`:** [`ProjectCostCenterOut`](modelle.md#projectcostcenterout).
- **Errors:** `403` without `organisation.schreiben`, `404` for an unknown project or one of another group, `409` while no group of the club has accounting switched on.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/budget

Compares plan and actual of a project over all fiscal years (#701), only sums and never a booking. The accounting may run in another group, the right there decides.

- **Role:** member with `organisation.lesen`, plus `buchhaltung.budget` or `buchhaltung.lesen` in the leading group of the accounting. **Module:** `organisation`.
- **Response `200`:** [`ProjectBudgetOut`](modelle.md#projectbudgetout).
- **Errors:** `403` without `organisation.lesen` and without the right in the leading group, `404` for an unknown project or one of another group, `409` while no group of the club has accounting switched on.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/setlists

Lists the setlists linked to the project by their day, with the paths of the setlist and folder.

- **Role:** member with `organisation.lesen`. **Module:** `organisation` (and `noten`).
- **Response `200`:** list of [`ReferenceOut`](modelle.md#referenceout)
- **Errors:** `404` for an unknown or foreign project and if the score archive is switched off, `403` without `organisation.lesen`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/setlists

Links a setlist of the group to the project.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `noten`).
- **Body:** [`ReferenceInput`](modelle.md#referenceinput)
- **Response `201`:** [`ReferenceOut`](modelle.md#referenceout)
- **Errors:** `404` for an unknown or foreign project and if the score archive is switched off, `403` without `organisation.schreiben`, `422` for a setlist of another group or an unknown one, `409` with `already_exists` for one that is already linked and with `limit_reached` at the maximum.

### DELETE /api/v1/g/{slug}/organisation/references/{reference_id}

Removes the link to a setlist; the setlist stays.

- **Role:** member with `organisation.schreiben`. **Module:** `organisation` (and `noten`).
- **Response `204`:** empty
- **Errors:** `404` for an unknown or foreign link and if the score archive is switched off, `403` without `organisation.schreiben`.

---

## Organization: My Tasks

The tasks assigned to the token's member (#444). For members who only check off their own tasks without seeing the plan.

- **Permissions:** The routes require `organisation.eigene`, not `organisation.lesen`.
- **Module and group:** If the group's module `organisation` is switched off, all routes respond with `404`. Likewise without membership in the group, that is, for an app admin without membership. An AI assistant on the MCP server calls the routes as the signed-in member and gets that member's own tasks.
- **Foreign tasks:** A task that is assigned to another member, belongs to another group, or does not exist responds with `404`.
- Only status, notes, and checking off own checklist items are possible; the organizers may do more (see above).

### GET /api/v1/g/{slug}/organisation/mine

Lists the member's tasks: open and recently completed ones, plus the assigned checklist items and the shifts and responsibilities in the shift plan (read only, #541).

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Response `200`:** [`MyTasksOut`](modelle.md#mytasksout). With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed (#1064).
- **Errors:** `404` without membership, `403` without `organisation.eigene`.

### POST /api/v1/g/{slug}/organisation/mine/{task_id}/status

Sets the status of an own task.

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Body:** [`MyStatusInput`](modelle.md#mystatusinput): `open`, `in_progress`, or `done`.
- **Response `200`:** [`MyTaskOut`](modelle.md#mytaskout)
- **Errors:** `404` for a foreign or unknown task or without membership, `403` without `organisation.eigene`, `422` for `dropped` (`message` "Diesen Status setzen die Organisatoren.") or an unknown value, `409` with `closed` for a task that the organizers have set to "dropped", or a task of a completed or canceled project.

### POST /api/v1/g/{slug}/organisation/mine/{task_id}/notes

Adds a note to an own task.

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Body:** [`NoteInput`](modelle.md#noteinput)
- **Response `201`:** [`MyTaskOut`](modelle.md#mytaskout)
- **Errors:** `404` for a foreign or unknown task or without membership, `403` without `organisation.eigene`, `422` for an empty or too long note, `409` with `closed` for a dropped task or a task of a completed or canceled project.

### POST /api/v1/g/{slug}/organisation/mine/checklist-items/{checklist_item_id}/check

Checks off an own checklist item or removes the checkmark (#447). An item is own if its responsible person is the token's member.

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Body:** [`CheckInput`](modelle.md#checkinput)
- **Response `200`:** [`MyChecklistItemOut`](modelle.md#mychecklistitemout)
- **Errors:** `404` for a foreign or unknown item or without membership, `403` without `organisation.eigene`, `409` with `closed` for an item of a completed or canceled project ("Das Projekt ist abgeschlossen, die Liste ändert sich nicht mehr.").

### GET /api/v1/g/{slug}/organisation/mine/info-sheet.pdf

Draws the member's own info sheet as PDF (#607), the way the organizers print it. Without `project_id` it covers every project that is not over and in which the member has a shift or responsibility from today on.

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Query:**

| Parameter | Type | Meaning |
|---|---|---|
| `project_id` | UUID, optional | only this project |
| `format` | `a5` (default) or `a4` | as when printing for everybody |
| `duplex` | bool, default `false` | double-sided |

- **Response `200`:** the PDF (`application/pdf`) as a download, `Cache-Control: private, no-store`
- **Errors:** `404` without membership, with the module switched off, or when the member has no own sheet there, `403` without `organisation.eigene`, `422` for an unknown `format`, `429` above the limit `shifts`.

### GET /api/v1/g/{slug}/organisation/print-templates

Lists the group's print templates: per kind of sheet the default texts every new project starts with. Today there is the kind `info_sheet` (info sheet).

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `200`:** list of [`PrintTemplateOut`](modelle.md#printtemplateout), one entry per kind
- **Errors:** `403` without `organisation.schichten`.

### PUT /api/v1/g/{slug}/organisation/print-templates/{print_kind}

Saves the group's default texts of one kind of sheet. The body replaces everything: omitted keys are saved empty (the text is left out), unknown keys are ignored. Projects with texts of their own stay unchanged. Afterwards `own` is `true`.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Body:** [`PrintTemplateIn`](modelle.md#printtemplatein)
- **Response `200`:** [`PrintTemplateOut`](modelle.md#printtemplateout) as stored
- **Errors:** `404` for an unknown kind, `403` without `organisation.schichten`, `422` for a text that is too long (limit `max_length`). `errors` names the text (`texts.intro`).

### DELETE /api/v1/g/{slug}/organisation/print-templates/{print_kind}

Brings back the built-in texts of one kind of sheet. If the group saved none, nothing changes and the response is the same.

- **Role:** member with `organisation.schichten`. **Module:** `organisation`.
- **Response `200`:** [`PrintTemplateOut`](modelle.md#printtemplateout) with the built-in texts (`own` is `false`)
- **Errors:** `404` for an unknown kind, `403` without `organisation.schichten`.

---

## Organization: Cash Registers

Cash registers of an event (#698): count the float, the cash removed and the final count, record expenses with their receipts, split the income and close it in pairs. The sum is: income = cash removed + final count − float + expenses.

- **Setting up, seeing all and reopening:** `organisation.kasse` (default roles Organization and Board).
- **Counting, recording expenses, splitting and confirming:** also every member with `organisation.eigene` who is responsible for the register or counted it, but only at that register. This works without `organisation.lesen`.
- **`404`** for everybody else, for registers of another group and when the module is switched off: only those who deal with a register learn that it exists.
- **Response:** every change returns the whole register. `version` counts its changes. Sending an older `version` answers `409`, then load it again.
- **Amounts** are text with two decimal places in euros.

### GET /api/v1/g/{slug}/organisation/cash-registers

Lists the open registers of current projects the caller is responsible for or counted, for "My Tasks".

- **Role:** member with `organisation.eigene`. **Module:** `organisation`.
- **Response `200`:** list of [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `403` without `organisation.eigene`, `404` when the module is switched off.

### GET /api/v1/g/{slug}/organisation/cash-choices

Names the ledger accounts, money accounts, tax areas and tax keys a register may suggest for its income. Without bookkeeping `keeps_books` is `false` and the lists are empty, the register works all the same.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Response `200`:** [`CashChoicesOut`](modelle.md#cashchoicesout)
- **Errors:** `403` without `organisation.kasse`, `404` when the module is switched off.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/cash-registers

Lists the registers of a project. With `organisation.kasse` all of them, otherwise only one's own.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Response `200`:** list of [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` for a project of another group and for members who work at none of its registers.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/cash-registers

Adds a register, at most 50 per project. Without `lines` it gets one income line with its own name.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`CashRegisterInput`](modelle.md#cashregisterinput)
- **Response `201`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `403` without `organisation.kasse`, `404` for a foreign project, `422` for an empty name, a foreign area, member, ledger or money account, or a tax key that does not exist for income. `errors` names the field, in a line or for a person with the place in the list (`lines.1.tax_key`, `people.0.membership_id`).

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Reads a register with counts, expenses, confirmations and result.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` see above.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Writes name, responsible people and income lines anew. The body is the whole register: a line without `id` is new, one left out is deleted. Confirmations lapse.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`CashRegisterUpdate`](modelle.md#cashregisterupdate)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `403` without `organisation.kasse`, `404` and `409` see above, `409` with `closed` for a closed register, `422` as when adding one.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}

Deletes an open register with counts, expenses and receipts. A closed one has to be reopened first.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Query:** `version` (number, no): version the caller saw; an older one answers `409`.
- **Response `204`:** empty
- **Errors:** `403` without `organisation.kasse`, `404` see above, `409` with `closed` for a closed register.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts

Records a count: the float (`float`) and the final count (`final`) exist once, cash removed (`skim`) any number of times up to 50 counts. Tutti adds up `pieces` itself. Only the float may be an `amount` without pieces, otherwise just `0` when nothing is left in the register.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashCountInput`](modelle.md#cashcountinput)
- **Response `201`:** [`CashRegisterOut`](modelle.md#cashregisterout), `200` with the register when it already has a count with this `client_id`; nothing changes then
- **Errors:** `404` see above, `409` with error code `client_id_taken` when somebody else has already counted with this `client_id` in this register, `409` with `closed` for a closed register, with `already_exists` for a second start or end, `422` for a note or coin that does not exist, a sum that does not match, without anybody who counted or for a moment in the future. For a note or coin, `errors` names the value (`pieces.2000`).

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}

Corrects a count, the body is the whole count. Confirmations lapse.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashCountUpdate`](modelle.md#cashcountupdate)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` and `409` see above, `422` as when recording one.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/counts/{cash_count_id}

Deletes a count.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Query:** `version` (number, no): version the caller saw; an older one answers `409`.
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` see above, `409` with `closed` for a closed register.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses

Records something paid in cash out of the register, at most 38 per register, so they fit into one entry with the income. Its receipt follows with `PUT …/receipt`.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashExpenseInput`](modelle.md#cashexpenseinput)
- **Response `201`:** [`CashRegisterOut`](modelle.md#cashregisterout), `200` with the register when it already has an expense with this `client_id`; nothing changes then
- **Errors:** `404` see above, `409` with error code `client_id_taken` when somebody else has already entered an expense with this `client_id` in this register, `409` with `closed` for a closed register, `422` for an empty text or an amount of 0.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}

Corrects an expense, its receipt stays.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashExpenseUpdate`](modelle.md#cashexpenseupdate)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` and `409` see above, `422` as when recording one.

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}

Deletes an expense with its receipt.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Query:** `version` (number, no): version the caller saw; an older one answers `409`.
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` see above, `409` with `closed` for a closed register.

### PUT /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt

Stores the receipt of an expense as a photo or PDF, one that is there is replaced. Photos are turned upright and stored without metadata.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** `multipart/form-data` with `file` (required, at most `MAX_UPLOAD_MB` of the server)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` see above, `409` with error code `quota_exceeded`, `409` with `closed` for a closed register, `422` for a file that is neither a picture nor a PDF, `429` at the limit "upload".

### DELETE /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/expenses/{cash_expense_id}/receipt

Deletes the receipt of an expense.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` see above, `409` with `closed` for a closed register.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/files/{cash_file_id}

Sends a receipt or the stored report of the register.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Response `200`:** the file
- **Errors:** `404` see above and for a file that does not belong to the register.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/sheet

Sends the cash report as a PDF. Once closed it is the stored version followed by the receipts, before that the state so far. Before the first count it is a sheet to fill in by hand.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Response `200`:** PDF
- **Errors:** `404` see above.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/split

Splits the income between the lines. Only needed when the register has several lines, and only after the final count. The shares have to add up to `income`.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashSplitInput`](modelle.md#cashsplitinput)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `404` and `409` see above, `422` without a final count, when the shares do not add up, or for a line that is not one of the register. When the shares do not add up, `errors` names `shares`, for a wrong amount the place in the list (`shares.1.amount`).

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/confirm

Confirms the figures the caller saw. The second confirmation closes the register when at least one of the two neither counted nor entered or changed a count (#1126, the float at the start does not matter). That stores the report as a PDF and, if the club keeps books, makes a proposal with the project as its cost center.

- **Role:** member with `organisation.kasse`, or a member with `organisation.eigene` who is responsible for the register or counted it. **Module:** `organisation`.
- **Body:** [`CashConfirmInput`](modelle.md#cashconfirminput)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `403` through the MCP server: only a person in Tutti confirms. `404` and `409` see above, `409` with `conflict` when something is missing (`missing`), with `already_done` when the caller confirmed already, `422` when the caller is no member of the group.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/reopen

Opens a closed register to correct it. The confirmations and the stored PDF go, the reason is kept in the history. A proposal that is booked already gets the status `changed`.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`CashReopenInput`](modelle.md#cashreopeninput)
- **Response `200`:** [`CashRegisterOut`](modelle.md#cashregisterout)
- **Errors:** `403` without `organisation.kasse` and always for a call through the MCP server (AI assistant, #1078), `404` see above, `422` for an open register or without a reason.

### GET /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/events

Returns the history of the register (log kind `organisation.cash_register`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `organisation.kasse` and `organisation.lesen`. **Module:** `organisation`.
- **Query:** `event` (text, at most 32 characters).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout)
- **Errors:** `404` for members without these permissions and see above.

### POST /api/v1/g/{slug}/organisation/cash-registers/{cash_register_id}/events

Adds a correction to the history of the register (`event` = `correction`).

- **Role:** member with `organisation.kasse` and `organisation.lesen`. **Module:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` as above, `422` for an empty note or more than 2000 characters.

---

## Organization: Drinks by Consumption

Drinks of an event (#1005): what was delivered, what was left and what the registers should have taken in. The sum is: used = (delivered − returned full) × servings − left over. Sold = used − free − broken. Expected = sold × selling price.

- **Permission:** always `organisation.kasse` (default roles Organization and Board), this is about money of the club. The Accounting module is not needed.
- **`404`** for a project, item or delivery of another group and when the module is switched off, `403` without the permission.
- **Response:** every change returns the whole report. `version` counts the changes of an item or delivery. Sending an older one answers `409`, then load it again.
- **Comparison:** an item can belong to a register, to one of its income lines or to an area of the shift plan. The actual income comes from the counted registers, there is none to enter by hand.
- **Quantities:** `delivered` and `returned` count whole containers, `leftover`, `free` and `broken` servings. Amounts are text with two decimal places in euros.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks

Returns items, deliveries, consumption, expected income and the comparison with the cash registers. Without items the lists are empty.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/sheet

Sends the drinks report as a PDF in the design of the group.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Response `200`:** PDF
- **Errors:** `404` see above, `429` at the limit "shifts".

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/articles

Adds an item, it is the last one of the list.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinkArticleInput`](modelle.md#drinkarticleinput)
- **Response `201`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, `409` with `already_exists` for a name the project already has, and with `limit_reached` for more than 100 items, `422` for a register, line or area of another project.

### PUT /api/v1/g/{slug}/organisation/drink-articles/{drink_article_id}

Changes name, container, prices and register of an item, its quantities stay.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinkArticleUpdate`](modelle.md#drinkarticleupdate)
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, `409` when the item changed since `version`, `422` as when adding one.

### DELETE /api/v1/g/{slug}/organisation/drink-articles/{drink_article_id}

Deletes an item with all its quantities, those of the deliveries too. A delivery that brought nothing else goes with it.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Query:** `version` (number): the version the caller saw; the current one without it
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, `409` when it changed since `version`.

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/sources

Lists other projects of the group that have items, the latest first.

**Breaking change (#1275):** The list comes in pages and holds all projects, at most 50 before.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`DrinkSourcePage`](modelle.md#drinksourcepage)
- **Errors:** `404` see above.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/copy

Takes items with containers and prices over from another project, without quantities and registers. Items whose name is already here stay as they are.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinksCopyInput`](modelle.md#drinkscopyinput)
- **Response `201`:** [`DrinksCopiedOut`](modelle.md#drinkscopiedout)
- **Errors:** `404` see above, also for the other project, `409` with `limit_reached` when there would be too many items.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/deliveries

Records a delivery.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinkDeliveryInput`](modelle.md#drinkdeliveryinput)
- **Response `201`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, also for an item the project does not have, `422` without a number above 0. `errors` names `items` then, for a wrong number the place in the list (`items.1.quantity`).

### PUT /api/v1/g/{slug}/organisation/drink-deliveries/{drink_delivery_id}

Corrects a delivery. The body describes all of it: what is left out did not come.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinkDeliveryUpdate`](modelle.md#drinkdeliveryupdate)
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, `409` when it changed since `version`, `422` as when recording one.

### DELETE /api/v1/g/{slug}/organisation/drink-deliveries/{drink_delivery_id}

Deletes a delivery.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Query:** `version` (number): the version the caller saw; the current one without it
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, `409` when it changed since `version`.

### PUT /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/rest

Records what went back full, was left over, was given away or broke. Items not named keep their numbers.

- **Role:** member with `organisation.kasse`. **Module:** `organisation`.
- **Body:** [`DrinksRestInput`](modelle.md#drinksrestinput)
- **Response `200`:** [`DrinksOut`](modelle.md#drinksout)
- **Errors:** `404` see above, also for an item the project does not have, `409` when one changed since its `version`. Nothing is stored then. `422` for a number that does not fit, `errors` names the place in the list (`articles.1.broken`).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/events

Returns the history of the drinks (log kind `organisation.drinks`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `organisation.kasse` and `organisation.lesen`. **Module:** `organisation`.
- **Query:** `event` (text, at most 32 characters).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout)
- **Errors:** `404` for members without these permissions and see above.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/drinks/events

Adds a correction to the history of the drinks (`event` = `correction`).

- **Role:** member with `organisation.kasse` and `organisation.lesen`. **Module:** `organisation`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` as above, `422` for an empty note or more than 2000 characters.

---

## Organization: Feedback on the Event

Feedback that participants note during an event (#620): what went well or badly, what should be different next time. The entries can be evaluated later and adopted into a template as a change. An entry always has an author, anonymous is not possible.

- **Noting:** member with `organisation.lesen`, or with `organisation.eigene` if assigned in the project (project lead, responsible for a task, a work package or a checklist item, in a shift). Whoever does not evaluate sees, changes and deletes only their own entries.
- **Evaluating** (changing the status, merging, preparing a change of the template): `organisation.feedback` or the project lead. Whoever evaluates sees all entries of the project. Confirming a change of the template also needs `organisation.vorlagen`.
- **`404`** for a project or an entry of another group, for a project in which the caller may not note feedback, for another member's entry without the right to evaluate, for an entry of a project other than the one in the path, if the module is switched off, and for non-members. `403` without `organisation.lesen` and `organisation.eigene`. Noting also works offline, see [Noting feedback, also without a network](ablaeufe.md#noting-feedback-also-without-a-network).

### GET /api/v1/g/{slug}/organisation/projects/{project_id}/feedback

Lists the entries of a project. Whoever evaluates gets all, everyone else only their own. Entries merged into another are not listed on their own, they come in `merged` of the entry they were merged into.

**Breaking change (#1275):** `author` is called `author_id`.

- **Role:** see above. **Module:** `organisation`.
- **Query** (all optional): `category` ([`FeedbackCategory`](modelle.md#feedbackcategory) or `none` for entries without a category), `author_id` (UUID of the account), `status` ([`FeedbackStatus`](modelle.md#feedbackstatus)), `q` (words in the text, at most 200 characters, case does not matter), `sort` (`newest` (default), `oldest`, `category`, `status`, `importance`).
- **Response `200`:** list of [`FeedbackOut`](modelle.md#feedbackout)
- **Errors:** `404` and `403` see above, `422` for an unknown value in `category`, `status` or `sort`.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/feedback

Notes an entry, the author is the caller. With `client_id` the call is idempotent, so the app can safely resend an entry it captured offline.

- **Role:** see above. **Module:** `organisation`.
- **Body:** [`FeedbackInput`](modelle.md#feedbackinput). Only `text` is required.
- **Response `201`:** [`FeedbackOut`](modelle.md#feedbackout), the new entry. **`200`** with the entry made first if the same `client_id` already names an entry of the same project and author.
- **Errors:** `409` with error code `client_id_taken` if the `client_id` names an entry of another project or author. `422` for an empty or too long text or a work package, task or shift of another project. The same holds for a task, work package or shift that an account with only `organisation.eigene` does not have as its own. `404` and `403` see above.
- **`noted_at`:** The moment the app captured the entry. A moment in the future counts as now. Without `noted_at` the moment of the call applies.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Reads an entry with the entries merged into it and its photos.

- **Role:** see above. **Module:** `organisation`.
- **Response `200`:** [`FeedbackOut`](modelle.md#feedbackout)
- **Errors:** `404` and `403` see above.

### PATCH /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Changes an entry, only the fields sent. Author and moment stay. Whoever does not evaluate changes only their own entries (text, category, importance, links). `null` removes category, importance and links.

- **Role:** see above. **Module:** `organisation`.
- **Body:** [`FeedbackPatch`](modelle.md#feedbackpatch)
- **Response `200`:** [`FeedbackOut`](modelle.md#feedbackout)
- **Errors:** `403` for a changed `status` without `organisation.feedback` and not the project lead (sending the status it already has is accepted). `422` for a sent `null` for `text` or `status` ("Das Feld … braucht einen Wert.") and for values that break a rule. Links to other people's tasks, work packages and shifts are refused with only `organisation.eigene` (links already set stay). `404` see above.

### DELETE /api/v1/g/{slug}/organisation/feedback/{feedback_id}

Deletes an entry with its photos (files included, the account's storage is freed). Entries that were merged into it are listed again on their own.

- **Role:** see above (own entry, or whoever evaluates). **Module:** `organisation`.
- **Response `204`:** empty
- **Errors:** `404` and `403` see above.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photo

Attaches a photo to an entry. It is stored as a photo of the project and carries `feedback_id`, but is as private as the entry: the document routes (list, file, preview) and the sync show it only to the author and those who evaluate, for everybody else they answer `404` or leave it out. It is rotated upright and rewritten without metadata (EXIF, GPS), HEIC becomes JPEG.

- **Role:** see above. **Module:** `organisation`.
- **Body:** `multipart/form-data` with `file` (required, an image, at most the server's `MAX_UPLOAD_MB`)
- **Response `201`:** [`DocumentOut`](modelle.md#documentout)
- **Errors:** `409` with error code `quota_exceeded` (the account's storage is full, see [README, Errors](README.md#errors)) and with `limit_reached` if the project already has the maximum number of documents. `422` for a file that is no image. `429` at the "upload" limit. `404` and `403` see above, `404` also if the project was deleted in the meantime.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/file

Sends the file of a photo of an entry and answers `Range` with `206`. This is the way for everybody who may see the entry, also for the author without `organisation.lesen` (with `organisation.eigene` alone); `file_path` and `preview_path` in `photos` point here.

- **Role:** see above (own entry, or whoever evaluates). **Module:** `organisation`.
- **Answer `200`** (`206` with `Range`): the file with its name
- **Errors:** `404` for a document that is no photo of this entry and for an entry the caller may not see. `404` and `403` see above.

### GET /api/v1/g/{slug}/organisation/feedback/{feedback_id}/photos/{photo_id}/preview

Sends the JPEG preview of a photo of an entry, rights as for the file.

- **Role:** see above. **Module:** `organisation`.
- **Answer `200`:** `image/jpeg`
- **Errors:** `404` without a preview and as for the file.

### POST /api/v1/g/{slug}/organisation/projects/{project_id}/feedback/merge

Merges entries that say the same into one. Authors and texts stay at the target.

- **Role:** member with `organisation.feedback` or the project lead. **Module:** `organisation`.
- **Body:** [`FeedbackMergeInput`](modelle.md#feedbackmergeinput)
- **Response `200`:** [`FeedbackOut`](modelle.md#feedbackout), the target with the merged entries in `merged`
- **Errors:** `403` without the right to evaluate. `404` for an entry of another group or project. `409` with `already_done` if the target was itself merged into another. `422` if nothing is left to merge.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/apply-to-template

Turns an entry with status `adopt` into a change of a template: a new task, a new checklist item or a moved task. With `confirm: false` (default) the route writes nothing and only answers what would change, so the app can show it first. With `confirm: true` the change is written, the template entry names the project as its `origin`, and the entry turns `done` with the summary of the change.

- **Role:** member with `organisation.feedback` or the project lead (preview), with `confirm: true` also `organisation.vorlagen`. **Module:** `organisation`.
- **Body:** [`ApplyToTemplateInput`](modelle.md#applytotemplateinput). Work package, checklist and task of the template (`package_id`, `checklist_id`, `task_id`) name the short keys of the document of `GET …/templates/{template_id}` (`p1`, `c1`, `t1`). The route does not take row ids.
- **Response `200`:** [`TemplateChangeOut`](modelle.md#templatechangeout) with `applied` = `false` (preview) or `true`
- **Errors:** `403` without the right to evaluate, and for `confirm: true` without `organisation.vorlagen`. `404` see above. `422` if the entry is not `adopt`, was merged into another, a key does not belong to the template (the message names the field), no template fits (without `template_id` the template the project was made from applies) or the change breaks a rule of templates.

### POST /api/v1/g/{slug}/organisation/feedback/{feedback_id}/unmerge

Takes a merged entry out of its target: afterwards it is listed on its own again, author and text unchanged. If it was not merged, nothing changes and the response is the same (idempotent).

- **Role:** member with `organisation.feedback` or the project lead. **Module:** `organisation`.
- **Response `200`:** [`FeedbackOut`](modelle.md#feedbackout), the entry itself
- **Errors:** `403` without the right to evaluate. `404` for an entry of another group, when the module is switched off, and for non-members.

## Organization: Offline Sync

### GET /api/v1/g/{slug}/organisation/sync

What has changed in the group's planning since the last sync (#451): new and changed projects, work packages, tasks, milestones, checklists with their items, notes and documents, the shift plan (days, areas, shifts, places, and persons in charge), the account's own feedback entries (#620), the cash registers with counts, expenses and confirmations (#706), plus entries that were deleted. The basis of the app's offline planning for the festival day, see [Sync planning offline](ablaeufe.md#syncing-planning-offline). The shift plan comes with names only (decision of 2026-12-06): phone, email, and notes from the helper directory never appear in the response. **Feedback:** `feedback` contains only the entries the account noted itself, never those of other members (not even for those who evaluate); their photos are in `documents` with `feedback_id`, merged entries name their target in `merged_into_id`. **Cash registers:** `cash_registers` contains only registers the member also sees in the list of registers (all with `organisation.kasse`, otherwise those they are responsible for or have counted). A register they may no longer see is in `deleted` after its next change. `project_name`, `area_name` and the names of the people are as of the last change of the register; the app therefore takes project and area by `project_id` and `area_id` from its own rows. Who has only `organisation.eigene` does not call this route (`403`) and reads their registers via `GET …/cash-registers`. The helper directory, contacts, and bring list are not part of it; they contain data of people without an account and stay online. Read only; writing stays online with the routes above.

- **Role:** member with `organisation.lesen`. **Module:** `organisation`. If the module is switched off in the group, the server responds with `404`.
- **Query:** `since` = cursor from the previous response (omitted or empty: full sync), `limit` = entries per page, 1 to 1000, default 200 (objects of all kinds and deletions together).
- **Response `200`:** [`OrganisationSyncOut`](modelle.md#organisationsyncout). The objects come as simple rows without the figures that the pages compute (progress, next milestone, state of a milestone, overdue tasks, conflicts in the schedule); the app computes them from the rows it holds. Tasks and milestones carry in `depends_on` what they wait for. A checklist's items are in `checklist_items`, documents in `documents` as in `GET …/projects/{project_id}/documents`; the app downloads the files via `file_path`. The shift plan is in `shift_days`, `shift_areas`, `shifts`, `shift_assignments`, and `shift_roles`; shifts carry their `version` as in `PATCH …/shifts/{shift_id}`, so the app can send changes after the festival day with a conflict check. Places and persons in charge carry the displayed name (`name`): for a person from the helper directory who is linked to a member, that member's current display name, otherwise first and last name, for a placeholder the group; a deleted person appears as `kind` = `deleted` with "Person gelöscht". If a name changes (helper directory or the member's display name), the affected places and persons in charge come again. An object appears at most once per page with its current state. `has_more` true means: continue querying immediately with `cursor`.
  - **Versions of the regulations** (#800, `bylaw_versions`): only versions in the state `in_force` and `superseded` enter the sync, with their outline of sections and paragraphs in the form of the [regulations API](modelle.md#committeebylawversiondetailout) and with `bylaw_kind`, `bylaw_title` and `bylaw_position` of the regulation, so the app shows the statute offline. Drafts and versions that are only adopted stay online. Offline the version with the latest `in_force_from` up to today applies: one with a day ahead is in the state `in_force` already (#1088). `decision_id` names the decision that adopted the version only while that decision enters the sync (not one of a confidential item). A version that leaves these states and every deleted version, also when its regulation is deleted, appears in `deleted` as `bylaw_version`; renaming the regulation sends its versions again. The sync requires `ausschuss.lesen`, which includes the right to read the regulations, so everybody who may call it gets the versions. The route checks that right as a safeguard anyway (without it neither versions nor their deletion records would come); today it filters nothing. Versions that applied before migration `0112` reach every app with its next delta.
  - **Full sync** (without `since`): kind by kind (projects, packages, tasks, milestones, checklists, items, notes, documents, feedback, shift days, areas, shifts, places, persons in charge, cash registers), each by `id`, `full` is true on all pages.
  - **Delta** (with `since`): entries in the order of their change. An object comes back when it is changed itself. In addition, a task or milestone comes back when a dependency is added or removed or a predecessor is deleted, and everything that was in a deleted work package (tasks, milestones, checklists, notes, then without a package), as well as the documents of a deleted task. `deleted` names deleted objects with their kind. A deleted project takes everything in it along, a deleted checklist its items; these do not appear individually in `deleted`. Rows of the shift plan, by contrast, always appear individually in `deleted`, even if a day, an area, a shift, or the whole project takes them along.
- **Errors:** `410` with the code `cursor_expired` if the cursor is unreadable, comes from the future, is older than the state from which the group still knows deletions (90 days), or the members of the group or your own permissions have changed (#1120). The app then does a full sync without `since`. `422` for a `limit` outside the range. `401` without a valid token, `403` without `organisation.lesen`, `404` for a non-member and if the module is switched off.

---

## Committee

Meetings and minutes of the club committee (#590). Plus the setup (#593): rubrics, meeting templates, and the line-up of the committee. Plus meetings with an agenda (#594). Decisions and tasks follow with the next issues of the milestone "Ausschuss". Reading needs `ausschuss.lesen`, setup and templates `ausschuss.vorlagen`, planning meetings and items `ausschuss.schreiben`, deleting a meeting `ausschuss.freigeben`.

**Confidential items:** Without `ausschuss.vertraulich` they are missing entirely: not in lists, not in counts (`items`), not in the numbering (`number`), and their ids answer `404`. Marking an item confidential (`confidential: true`) needs the right (`403`). Closed minutes (`signing`, `final`) and a newer version of an item answer `409`, a value that breaks a rule `422`. Foreign groups and a module that is off answer `404`.

### GET /api/v1/g/{slug}/committee

Reports that the group uses the module and lets clients check whether the module is on and the token may read it.

- **Role:** member with `ausschuss.lesen` (standard roles Committee and Board, not "Member"). **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeInfoOut`](modelle.md#committeeinfoout).
- **Errors:** `403` without `ausschuss.lesen`, `404` when the group has the module off or the token is no member of the group.

### GET /api/v1/g/{slug}/committee/overview

The start page of the committee (#600): the running or next meeting with its agenda, the caller's own open tasks, the overdue tasks of the committee, invitations without a decision, birthdays up to the next meeting, the latest closed minutes, and the minutes still being worked on. Without `ausschuss.vertraulich` nothing confidential appears: no item, no task and no decision of a confidential item, neither in the lists nor in the totals (`open_total`, `overdue_total`, `own_total`, `items`, `decisions`, `tasks`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeOverviewOut`](modelle.md#committeeoverviewout)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or for a token without membership in the group.

### GET /api/v1/g/{slug}/committee/search

Searches everything the committee has dealt with (#600): items (title, preparation, result), decisions (text, condition), tasks (title, note), topics, and the text of the regulations in force (kind `bylaw`, only for readers of the bylaws, `can_read_bylaws`; drafts and superseded versions are not searched). The search is a German full-text search in web-search syntax: several words must all occur (AND), `or` offers alternatives, `-wort` excludes a word, `"genaue Phrase"` searches the exact phrase. Without such operators it also finds similar spellings, so a typo still hits the word. Canceled meetings and uploaded files are not searched. Without `ausschuss.vertraulich`, confidential items with their decisions and tasks and confidential topics are neither found nor counted: `total` and the pages are as if they did not exist. The best hits come first.

**Breaking change (#1285):** In the response `query` is now called `q`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `q` (text, yes, 1 to 200 characters): the search text; blanks at the edges are stripped before the check, so a text of blanks is empty. `year` (number, no, 1900 to 2200): year of the meeting, for topics the year of submission, for regulations the year they came into force. `rubric_id` (UUID, no): only this rubric (items, decisions, tasks, topics); hits in regulations are left out; a rubric of another group finds nothing.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeSearchOut`](modelle.md#committeesearchout). The title (`title_parts`) and the excerpt (`excerpt`) of a hit consist of parts, never HTML; the words found carry `marked: true`. `path` is the page of the hit below `/g/{slug}` of the web app, with the anchor `#item-<id>`. For `kind` = `bylaw`, `id` is the id of the paragraph, the title is `§ 8 Heading`, `bylaw_id` and `bylaw_title` name the regulation, `path` is `/committee/satzung/{bylaw_id}#p8_5` (or `#p8` without a paragraph number), `year` is the year it came into force, and the `meeting_*` fields are `null`.
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off, for a foreign group or a token without membership, `422` for a missing or empty `q` and for invalid parameters.

### GET /api/v1/g/{slug}/committee/rubrics

Lists the rubrics of the agenda in their order, with the number of meetings and templates that use them (#593).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `include_archived` (bool, no, default `true`): `false` leaves out archived rubrics.
- **Response `200`:** list of [`RubricOut`](modelle.md#rubricout)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or for a non-member.

### POST /api/v1/g/{slug}/committee/rubrics

Adds a rubric at the end of the order.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`RubricInput`](modelle.md#rubricinput). `name` is required.
- **Response `201`:** [`RubricOut`](modelle.md#rubricout)
- **Errors:** `403` without `ausschuss.vorlagen`, `422` for an empty or too long name, `409` with `already_exists` when the group already has a rubric of that name (case does not matter).

### PUT /api/v1/g/{slug}/committee/rubrics/order

Sorts the rubrics: the ids named come first in this order, all others follow in their previous order.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Response `200`:** list of all rubrics of the group in the new order, [`RubricOut`](modelle.md#rubricout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign rubric, `422` for an id that occurs twice.

### POST /api/v1/g/{slug}/committee/rubrics/defaults

Adds the usual rubrics of a club that the group still lacks: Board, Music, Youth, Organization, Finance, Marketing, Events, Other. This happens only on this call, never on its own. The names follow the language of the request (`Accept-Language`); an existing rubric, archived ones included, counts as present when its name equals the German or the English name.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `201`:** list of the rubrics that were added, [`RubricOut`](modelle.md#rubricout); empty when all exist
- **Errors:** `403` without `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Reads a rubric.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`RubricOut`](modelle.md#rubricout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign rubric.

### PATCH /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Renames a rubric, archives it or sets its responsibles (`responsible_ids`, #842: they apply to all topics of the rubric, and the topics get a new change number for the sync of the app). Past meetings keep the name they copied when they were made.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`RubricPatch`](modelle.md#rubricpatch)
- **Response `200`:** [`RubricOut`](modelle.md#rubricout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign rubric, `422` as when creating, and for a sent `null` in `name`, `archived` or `responsible_ids` and for a member of another group.

### DELETE /api/v1/g/{slug}/committee/rubrics/{rubric_id}

Deletes a rubric that no meeting and no template uses. Otherwise it can only be archived.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign rubric, `409` (`in_use`) while a meeting or a template uses the rubric (`meetings` or `templates` in `RubricOut` above 0).

### GET /api/v1/g/{slug}/committee/rubrics/{rubric_id}/events

Returns the history of the rubric (log kind `ausschuss.rubric`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign rubric (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/rubrics/{rubric_id}/events

Adds a correction to the history of the rubric (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.vorlagen`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### GET /api/v1/g/{slug}/committee/templates

Lists the meeting templates of the group with their rubrics, the default first, then by name.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/templates

Creates a template. The first template of a group becomes its default; `is_default` makes a further one the default and takes the mark from the previous one. `rules` sets the rules of procedure (quorum, majority, deciding vote, lines to sign, #754); what is left out takes the default (quorum mode `share`: half of the members, online counts, simple majority, no deciding vote, chair not from offices, `chair` and `minutes` sign). `assembly` sets the kind of meeting and the periods of a general meeting (`kind`, `notice_days`, `notice_form`, `motion_days`, `extraordinary`, #755); what is left out takes the default (committee sitting, no periods). For a template of the kind `general_assembly` only `quorum_mode` `any` is allowed in `rules` (a general meeting counts no share, the statute decides whether it is quorate); for this kind the default is therefore `any`, only an explicitly sent `share` is `422`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTemplateInput`](modelle.md#committeetemplateinput). `name` is required.
- **Response `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for a rubric of another group, `422` for an empty or too long name, times off the quarter hour, an end before the start, a rubric named twice, an unknown building block, more than 50 rubrics, a share in `rules` above 1 or below 1/100, or `rules.quorum_mode` `share` for the kind `general_assembly`. `409` with `archived` for an archived rubric. `errors` names the field with its path in the request, such as `sections.1.rubric_id` or `rules.quorum_numerator`.

### GET /api/v1/g/{slug}/committee/templates/{committee_template_id}

Reads a template with its rubrics.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign template.

### PATCH /api/v1/g/{slug}/committee/templates/{committee_template_id}

Changes a template, only the fields sent. `sections` replaces all rubrics in the order given; without `sections` they stay. `is_default: true` takes the mark from the previous default, `false` leaves the group without a default. Meetings made from the template never change, not even in their rules. For the kind `general_assembly`, `rules.quorum_mode` stays `any`; `share` is `422`, even if the kind only changes to `general_assembly` in the same call. Inside `rules` only the fields sent change. In `assembly` only the fields sent change; the periods can be emptied with `null`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTemplatePatch`](modelle.md#committeetemplatepatch)
- **Response `200`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign template or rubric, `422` as when creating, and for a sent `null` in `name` or `is_default`. An archived rubric may stay if the template already had it.

### DELETE /api/v1/g/{slug}/committee/templates/{committee_template_id}

Deletes a template. Meetings made from it stay, without the link.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign template.

### GET /api/v1/g/{slug}/committee/templates/{committee_template_id}/events

Returns the history of the meeting template (log kind `ausschuss.template`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign template (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/templates/{committee_template_id}/events

Adds a correction to the history of the meeting template (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.vorlagen`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### POST /api/v1/g/{slug}/committee/templates/{committee_template_id}/copy

Copies a template with its rubrics, building blocks, and text presets. The copy is never the default.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTemplateCopyInput`](modelle.md#committeetemplatecopyinput), may be `{}`
- **Response `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign template, `422` for a too long name.

### POST /api/v1/g/{slug}/committee/templates/general-assembly-default

Creates the template "General meeting" with the fixed points of an agenda (#755): rubrics, building blocks and `assembly` with `kind` `general_assembly`. Idempotent by kind: if the group already has a template of the kind `general_assembly`, whatever its name, it comes back unchanged and `created` is `false`. The template never becomes the default. If there is a template of the same name but another kind (e.g. a committee template called "General meeting"), nothing is created and the answer is `409`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`AssemblyTemplateOut`](modelle.md#assemblytemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is switched off, for a non-member and for a foreign group, `422` when the template cannot be created (the message gives the reason).

### GET /api/v1/g/{slug}/committee/seats

Lists the line-up of the committee in its order. The line-up grants no permissions, it is a list of people; permissions come from roles only.

**Breaking change (#1285):** `active_from` and `active_to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `current` (bool, no, default `false`): `true` leaves out seats whose last day has passed.
- **Response `200`:** list of [`SeatOut`](modelle.md#seatout)
- **Errors:** `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/seats

Adds a seat at the end of the line-up. With `office_id` the seat belongs to an office (see `…/offices`): an empty `function` then takes the name of the office, and an empty `elected_until` is suggested from the term (`term_years`) of the office when `elected_on` is given, but only for `kind` `elected` or `appointed`. By-election and acting seats (`by_election`, `acting`) get no suggested end. If the suggested end falls in a year above 9999, none is suggested (no error).

**Breaking change (#1285):** `active_from` and `active_to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`SeatInput`](modelle.md#seatinput). `membership_id` or `name` is required.
- **Response `201`:** [`SeatOut`](modelle.md#seatout)
- **Errors:** `403` without `ausschuss.vorlagen`, `422` without a member and name, for a member of another group, an office of another group, an end before the start, an end of the term (`elected_until`) before `elected_on`, or texts that are too long. `409` with `already_exists` for a nickname the group already uses (case does not matter). Without a member and a name, `errors` names `membership_id`.

### PUT /api/v1/g/{slug}/committee/seats/order

Sorts the line-up like `PUT …/rubrics/order`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Response `200`:** list of all seats of the group in the new order, [`SeatOut`](modelle.md#seatout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign seat, `422` for an id that occurs twice.

### GET /api/v1/g/{slug}/committee/seats/{seat_id}

Reads a seat.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`SeatOut`](modelle.md#seatout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign seat.

### PATCH /api/v1/g/{slug}/committee/seats/{seat_id}

Changes a seat, only the fields sent. Whoever steps down gets an end date in `ends_on`; the seat stays so old minutes read right. Sending `membership_id` or `name` replaces the person: only what is sent counts (`name` with `membership_id: null` turns a member into a free-text name). If the request sends `office_id` without `function` and the function matched the name of the old office, it follows the name of the new office; a custom function stays.

**Breaking change (#1285):** `active_from` and `active_to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`SeatPatch`](modelle.md#seatpatch)
- **Response `200`:** [`SeatOut`](modelle.md#seatout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign seat, `422` as when adding.

### DELETE /api/v1/g/{slug}/committee/seats/{seat_id}

Deletes a seat. Minutes keep the names they show. Whoever only steps down is better given an end date.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign seat.

### GET /api/v1/g/{slug}/committee/seats/{seat_id}/events

Returns the history of the seat (log kind `ausschuss.seat`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign seat (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/seats/{seat_id}/events

Adds a correction to the history of the seat (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.vorlagen`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### GET /api/v1/g/{slug}/committee/offices

Lists the offices of the committee in their order (chair, treasurer, auditing …). Offices grant no permissions.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`OfficeOut`](modelle.md#officeout)
- **Errors:** `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/offices

Adds an office at the end of the order.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`OfficeInput`](modelle.md#officeinput)
- **Response `201`:** [`OfficeOut`](modelle.md#officeout) with `held` 0
- **Errors:** `403` without `ausschuss.vorlagen`, `409` with `already_exists` for a name the group already uses (case does not matter), `422` for `seats_min` outside 0 to 50, `seats_max` below `seats_min` or above 50, `term_years` outside 1 to 10, or texts that are too long.

### PUT /api/v1/g/{slug}/committee/offices/order

Sorts the offices: the listed ids come first in that order, all others follow in their previous order.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeOrderInput`](modelle.md#committeeorderinput)
- **Response `200`:** list of all offices of the group in the new order, [`OfficeOut`](modelle.md#officeout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign office and when the module is switched off, `422` for an id that occurs twice.

### POST /api/v1/g/{slug}/committee/offices/defaults

Adds the usual offices of a club that the group does not have yet: 1st chair, 2nd chair, treasurer, secretary, conductor (appointed), youth leader, assessor (0 to 4 places) and auditor (2 places, outside the committee). This happens only on this call. The names follow the language of the request (`Accept-Language`); an office with the German or the English name counts as present.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `201`:** list of the offices that were added, [`OfficeOut`](modelle.md#officeout); empty when all exist
- **Errors:** `403` without `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/offices/history

The chronicle: who held which office when, ended seats included. Sorted by start (undated first), then by the order of the line-up. Seats without an office and without a function are left out.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `office_id` (UUID, no): only this office. `membership_id` (UUID, no): only seats of this member.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ChroniclePage`](modelle.md#chroniclepage)
- **Errors:** `403` without `ausschuss.lesen`.

### GET /api/v1/g/{slug}/committee/offices/hints

Hints on the occupation of the offices. They block nothing. `GET …/office-settings` controls which hints appear. The code `overstaffed` (offices with more current seats than `seats_max`; `people` names the offices) is always active, and so is `no_office` (people whose seat has no office although the group keeps offices, #1453): they count neither for the attendance list nor for the quorum.

- **Role:** member with `ausschuss.lesen`. The code `no_read` (people on the committee without a role that lets them read the minutes) appears only for callers with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`HintOut`](modelle.md#hintout); empty when everything is in order
- **Errors:** `403` without `ausschuss.lesen`.

### PATCH /api/v1/g/{slug}/committee/offices/{office_id}

Changes an office, only the fields sent. `bylaw_ref: null` removes the reference, for the other fields `null` is `422`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`OfficePatch`](modelle.md#officepatch)
- **Response `200`:** [`OfficeOut`](modelle.md#officeout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign office, `422` as when adding.

### DELETE /api/v1/g/{slug}/committee/offices/{office_id}

Deletes an office. Its seats stay, lose the office (`office_id` becomes `null`) and keep its name as `function`, so the chronicle stays readable (an existing `function` stays).

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign office.

### GET /api/v1/g/{slug}/committee/offices/{office_id}/events

Returns the history of the office (log kind `ausschuss.office`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign office (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/offices/{office_id}/events

Adds a correction to the history of the office (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.vorlagen`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### GET /api/v1/g/{slug}/committee/elections-due

What the next general meeting has to decide: seats whose term ends by the cut-off day, and offices below their minimum. The cut-off is the parameter `cutoff`, else the setting `next_assembly_on`, else today plus one year (`source` says which applies). By-elections (`by_election`) and acting seats (`acting`) are always due. Only seats that are still held count. `vacancies` lists offices with fewer holders than `seats_min`. Offices the committee appoints itself are listed separately: every entry in `seats` and `vacancies` has the field `appointed` (`true` = the committee appoints the office, `false` = the general meeting elects).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `cutoff` (date, no): day of the general meeting.
- **Response `200`:** [`ElectionsDueOut`](modelle.md#electionsdueout)
- **Errors:** `403` without `ausschuss.lesen`, `422` for an invalid date.

### GET /api/v1/g/{slug}/committee/office-settings

Reads the settings of the offices of the group; defaults apply while nothing was set.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`OfficeSettingsBody`](modelle.md#officesettingsbody)
- **Errors:** `403` without `ausschuss.lesen`.

### PUT /api/v1/g/{slug}/committee/office-settings

Replaces the settings of the offices. Missing fields take their default.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`OfficeSettingsBody`](modelle.md#officesettingsbody)
- **Response `200`:** [`OfficeSettingsBody`](modelle.md#officesettingsbody), as stored
- **Errors:** `403` without `ausschuss.vorlagen`.

### GET /api/v1/g/{slug}/committee/meetings

Lists the meetings of the group: the upcoming ones first, the soonest first, then the past ones, the latest first. Confidential items are missing entirely without `ausschuss.vertraulich` (not listed, not counted, not numbered).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `status` ([`MeetingStatus`](modelle.md#meetingstatus), no): only meetings in this status. `year` (number 1900 to 2200, no): only meetings of this year.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeMeetingPage`](modelle.md#committeemeetingpage); `items` counts only the items the caller sees.
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or for a non-member, `422` for an invalid `status` or `year`.

### POST /api/v1/g/{slug}/committee/meetings

Creates a meeting and enters the members of the committee on the day of the meeting as expected attendees: when the group has offices, only people at offices with `in_committee`, so no auditors, at a general meeting neither (#1448); without offices it is the whole line-up. Without `template_id` the default template of the group is used, if there is one. Title, place and times come from the template where they are left out, and so do its rubrics as sections. With `imported: true` (#603) it creates a taken-over meeting for old minutes: the day must not lie in the future, the line-up is not entered as expected and the default template is not applied. It is closed with `import-close`, not with `status`. `assembly` adds to the rules of the template for this meeting (kind `general_assembly`, periods, extraordinary); `published_on`, `voters_present` and `guests` (#755) record the day of the invitation and the head counts. For a general meeting `assembly` in the response shows the periods with warnings, otherwise it is `null`. The meeting copies `kind` and the periods from the template.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeMeetingInput`](modelle.md#committeemeetinginput)
- **Response `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout). `day` is required.
- **Errors:** `403` without `ausschuss.schreiben` and for an AI assistant that changes `published_on`, `404` for a template of another group, `422` for a value that breaks a rule, e.g. no title and no template, times off the quarter hour, or an end before the start.

### POST /api/v1/g/{slug}/committee/meetings/import

Takes over old minutes (#603) the simple way: the server creates a taken-over meeting (`imported: true`) without sections, line-up and tasks and attaches the original as a document of the meeting. A caller with `ausschuss.freigeben` who is not an AI assistant gets the meeting closed at once (`status: final`), otherwise it stays a draft (`status: review`) that somebody with the right closes through `import-close`. The upload counts towards the storage of the account.

- **Role:** member with `ausschuss.schreiben`; closing at once also needs `ausschuss.freigeben`. **Module:** `ausschuss`.
- **Body:** `multipart/form-data`

  | Field | Type | Required | Meaning |
  |---|---|---|---|
  | `day` | date | yes | day of the meeting, today or earlier |
  | `title` | text | yes | title, 1 to 200 characters |
  | `file` | file | yes | the original, a PDF or an image, at most `MAX_UPLOAD_MB` of the server; the server checks the content, not the name |
  | `confidential` | bool | no | default `false`; `true` makes the original confidential and needs `ausschuss.vertraulich` |

- **Response `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout)
- **Errors:** `403` without `ausschuss.schreiben` and for `confidential` without `ausschuss.vertraulich` (an AI assistant never has the right), `404` when the module is off or for a token without membership in the group, `409` with error code `quota_exceeded` (storage of the account full, see [README, Errors](README.md#errors)), `422` for a day in the future, a wrong file (type, content, size) or a title that breaks a rule, `429` at the "upload" limit.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/import-close

Closes a taken-over meeting ("finish the takeover", #603). The meeting goes from `review`, where taken-over meetings start, straight to `final`: no signature, no mail and no notification. Its open tasks are set to done, its decisions get the next free numbers in the year of the meeting, in the order of closing.

- **Role:** member with `ausschuss.freigeben`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) with `status: final`
- **Errors:** `403` without `ausschuss.freigeben` and always for a call through the MCP server (AI assistant, #602: an assistant only keeps the original, a person closes), `404` for an unknown or foreign meeting and when the module is off, `409` with `conflict` when the meeting was not taken over (`imported: false`) or is closed or cancelled already.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}

Reads a meeting with its sections, items and attendance. Confidential items are missing entirely without `ausschuss.vertraulich` (not listed, not counted, not numbered). The item numbers count only the visible ones. A section with the blocks `appointments` or `birthdays` carries their content in `appointments` and `birthdays` (#596); a closed meeting shows the state when it was closed.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout); `rules` is the copy of the rules from the template, `quorum` the quorum (#754): live from the line-up and the attendance, the state at closing for closed minutes, `null` for taken-over minutes and minutes closed before #754. It is a display and blocks nothing.
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting.

### PATCH /api/v1/g/{slug}/committee/meetings/{meeting_id}

Changes a meeting, only the fields sent. `day` moves it to another day. Sending `chair_membership_id` or `chair_name` replaces the chair (the field not sent is emptied); the same holds for `minutes_by_*` and the minute-taker. `assembly`, `published_on`, `voters_present` and `guests` (#755) work as when creating; in `assembly` only the fields sent change. `rules` (#1449) changes the rules of procedure (quorum, majority, deciding vote, chair, lines to sign) of a planned meeting with the same fields and checks as for the template; agenda and attendance stay. To take over the rules of the template, send the values from `GET …/committee/templates/{committee_template_id}` (`template_id` of the meeting).

- **Role:** member with `ausschuss.schreiben`; for `rules` `ausschuss.vorlagen` instead. Sending both in one request needs both rights. **Module:** `ausschuss`.
- **Body:** [`CommitteeMeetingPatch`](modelle.md#committeemeetingpatch)
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout)
- **Errors:** `403` without `ausschuss.schreiben` (for `rules` without `ausschuss.vorlagen`) and for an AI assistant that changes `published_on`, `404` for an unknown or foreign meeting, `409` when the minutes are closed (`signing`, `final`), and with `conflict` for `rules` of a meeting that is not `planned` or when `casting_vote` is switched off although a decision of the meeting was taken by the deciding vote (possible when it was cancelled and set again), `422` for a `null` sent for `day` or `title`, for a new `day` of a meeting that is not `planned`, and for a value that breaks a rule, such as a share of the members (`quorum_mode` `share`) for a general meeting.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}

Deletes a meeting with its items, decisions, tasks, documents and history. Topics of the topic store stay.

- **Role:** member with `ausschuss.freigeben`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.freigeben`, `404` for an unknown or foreign meeting, `409` while the minutes are in `signing` or `final`, and for good once they were closed (an earlier version exists) or a decision of the meeting has a number (#1112).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/events

Returns the history of the meeting (log kind `ausschuss.meeting`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign meeting (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/events

Adds a correction to the history of the meeting (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.freigeben`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.freigeben`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/cancel

Cancels a planned or running meeting. Topics that only it had scheduled become open again.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) with `status` `cancelled`
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` with `conflict` from any other status.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/reinstate

Takes a cancelled meeting back to `planned`; its topics are scheduled again.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) with `status` `planned`
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` with `conflict` when it is not cancelled.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/save-as-template

Saves the structure of a meeting as a new template: place, times, sections and blocks. No item, text, person, decision or attendance is copied. The template is never the default.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeSaveAsTemplateInput`](modelle.md#committeesaveastemplateinput)
- **Response `201`:** [`CommitteeTemplateOut`](modelle.md#committeetemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign meeting, `422` for an empty or too long name.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/sections

Adds a rubric to the end of the agenda, either from a rubric of the group (its name is copied) or with a name of its own. If both `rubric_id` and `name` are set, the rubric wins.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeSectionInput`](modelle.md#committeesectioninput)
- **Response `201`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) with the new section at the end
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, for a rubric of another group and when the module is switched off, `409` when the minutes are closed, `422` without a rubric and without a name.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}/sections/{section_id}

Removes a rubric without items from the agenda. If it still has items, confidential ones included, the answer is `409`; the message does not give the reason, so a caller without `ausschuss.vertraulich` learns nothing about confidential items.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, for a section that does not belong to this meeting (even if it exists in the group) and when the module is switched off, `409` when the minutes are closed or (`in_use`) the rubric still has items.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/items

Adds an item to the end of a section of the meeting. Without `preparation` the preparation starts with the preset of the template. `confidential: true` needs `ausschuss.vertraulich` as well.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeItemInput`](modelle.md#committeeiteminput)
- **Response `201`:** [`CommitteeItemOut`](modelle.md#committeeitemout)
- **Errors:** `403` without `ausschuss.schreiben` or, for `confidential`, without `ausschuss.vertraulich`, `404` for an unknown or foreign meeting and for a section that is not one of the meeting, `409` when the minutes are closed, `422` for a value that breaks a rule, e.g. an empty title.

### PATCH /api/v1/g/{slug}/committee/items/{committee_item_id}

Changes an item, only the fields sent. `version` is required and must be the version the caller saw; `preparation` and `result` can be emptied with `null`. The response carries the new version. `confidential: true` also holds for the topic of the item and its items in other meetings (#1087); `false` opens this item only, the topic stays confidential.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeItemPatch`](modelle.md#committeeitempatch)
- **Response `200`:** [`CommitteeItemOut`](modelle.md#committeeitemout)
- **Errors:** `403` without `ausschuss.schreiben` or, for `confidential`, without `ausschuss.vertraulich`, `404` for an unknown or foreign item and for a confidential item without `ausschuss.vertraulich`, `409` for another (newer) version or closed minutes, `422` for a value that breaks a rule, also for `null` for `title` or `confidential`.
- **Outcome:** `outcome` (`open`, `done`, `deferred`) changes together with the text under the same version check; `deferred` puts the item into the topic store. Without `outcome` in the body it stays as it is.
- **`409` for another version:** the body is [`CommitteeItemConflictOut`](modelle.md#committeeitemconflictout) with the code `version_conflict`: besides `message`, `detail` holds `current` (the item as it is on the server now, with its new `version`) and `submitted` (the fields sent), so the app can show both states. For closed minutes the code is `closed`, without the two fields.

### DELETE /api/v1/g/{slug}/committee/items/{committee_item_id}

Deletes an item. A topic that only it had scheduled becomes open again.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Parameters:** `version` (number, yes, query): the version the caller saw.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign item and for a confidential item without `ausschuss.vertraulich`, `409` for another version, closed minutes or (`in_use`) for a confidential item that still has decisions, tasks or documents.

### GET /api/v1/g/{slug}/committee/linkable-projects

Searches the projects of the organization that can be linked to an item or decision (#772). Running projects come first, at most 20 hits.

- **Role:** member with `ausschuss.lesen` and `organisation.lesen`. **Module:** `ausschuss`.
- **Parameters (query):** `q` (text, at most 100 characters, no): part of the name, empty for the most likely ones.
- **Response `200`:** list of [`LinkableProjectOut`](modelle.md#linkableprojectout)
- **Errors:** `403` without `organisation.lesen`, `404` when the group has the module `organisation` off, `422` for a `q` that is too long.

### GET /api/v1/g/{slug}/committee/items/{committee_item_id}/links

Lists the projects an item is linked to, in the order they were made. Without `organisation.lesen` (or with the organization off) they carry no name, no project and no state: `label` is `Verknüpftes Projekt`, `project_id` is `null`, `visible` is `false`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign item and for a confidential item without `ausschuss.vertraulich`.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/links

Links an item to a project of the organization. An item can have several projects, at most 10.

- **Role:** member with `ausschuss.schreiben` and `organisation.lesen`. **Module:** `ausschuss`; the module `organisation` must be switched on.
- **Body:** [`CommitteeProjectLinkInput`](modelle.md#committeeprojectlinkinput)
- **Response `201`:** [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.lesen`, `404` for an unknown or foreign item, for a project of another group and with the organization off, `409` when the minutes are closed or the project is linked already (`already_exists`), or the item has 10 projects (`limit_reached`).

### DELETE /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}

Removes the link. Text already taken over from the project's state into the item's result stays. As for linking, `organisation.lesen` is needed: whoever may not see the project does not remove it either.

- **Role:** member with `ausschuss.schreiben` and `organisation.lesen`. **Module:** `ausschuss`; the module `organisation` must be switched on.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.lesen`, `404` for a link of another item, an unknown item and with the organization off, `409` when the minutes are closed.

### GET /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status

Reads the state of the linked project now, to look at before taking it over. The state consists of checklists (progress and what was ticked off since the last meeting), tasks, milestones and notes, never helpers, shifts or contacts. "Since" is the previous meeting held by the group in which the same project was linked at a non-confidential item (`since`); without one the "since" parts stay empty. A deleted project answers `gone: true` and `stand: null`, no error.

- **Role:** member with `ausschuss.lesen` and `organisation.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeProjectStatusOut`](modelle.md#committeeprojectstatusout)
- **Errors:** `403` without `organisation.lesen`, `404` for a link of another item, an unknown item and with the organization off.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/links/{committee_item_link_id}/status/adopt

Takes the project's state over into the minutes: the chosen parts are appended as Markdown below the item's result (freely editable afterwards, the item's version rises by 1) and the state is kept with the link (`taken_at`, `adopted`), so the closed minutes keep it whatever happens to the project later. Taking over again appends a new block. Without `parts` all parts are taken. The state is taken over only while the meeting runs (`running`) or the draft is in review (`review`), as in the interface. The text then stands in the result and is visible to everyone who may read the minutes; notes appear as plain text without Markdown signs.

- **Role:** member with `ausschuss.schreiben` and `organisation.lesen`. **Module:** `ausschuss`; the module `organisation` must be switched on.
- **Body:** [`CommitteeProjectAdoptInput`](modelle.md#committeeprojectadoptinput)
- **Response `200`:** [`CommitteeProjectAdoptOut`](modelle.md#committeeprojectadoptout) with the item (new result, new `version`) and the link
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.lesen`, `404` for a link of another item and with the organization off, `409` when the minutes are closed or `version` is not the item's current one, `409` with `conflict` for a meeting that neither runs nor is in review and for a deleted project, `422` for unknown parts or nothing to take over.

### GET /api/v1/g/{slug}/committee/decisions/{decision_id}/links

Lists the projects a decision is linked to, hidden like those of an item without `organisation.lesen`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign decision and for one of a confidential item without `ausschuss.vertraulich`.

### POST /api/v1/g/{slug}/committee/decisions/{decision_id}/links

Links a decision to a project; it then shows under "Discussed in the committee" of the project. At most 10 projects per decision.

- **Role:** member with `ausschuss.schreiben` and `organisation.lesen`. **Module:** `ausschuss`; the module `organisation` must be switched on.
- **Body:** [`CommitteeProjectLinkInput`](modelle.md#committeeprojectlinkinput)
- **Response `201`:** [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.lesen`, `404` for an unknown or foreign decision, for a project of another group and with the organization off, `409` when the minutes are closed or the project is linked already (`already_exists`), or the decision has 10 projects (`limit_reached`).

### DELETE /api/v1/g/{slug}/committee/decisions/{decision_id}/links/{committee_decision_link_id}

Removes the link of a decision to a project. As for linking, `organisation.lesen` is needed.

- **Role:** member with `ausschuss.schreiben` and `organisation.lesen`. **Module:** `ausschuss`; the module `organisation` must be switched on.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.lesen`, `404` for a link of another decision, an unknown decision and with the organization off, `409` when the minutes are closed.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/order

Sorts the sections and items of a meeting in one call. Sections not listed keep their places. An item listed under another section moves there, items not listed stay where they are; confidential items the caller cannot see therefore never move.

**Breaking change (#1285):** `sections` and `items` are called `section_ids` and `item_ids`.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeMeetingOrderInput`](modelle.md#committeemeetingorderinput)
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) in the new order
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an id that is no section or visible item of the meeting, `409` when the minutes are closed, `422` for an id listed twice. `errors` names the list with the repeated id (`section_ids` or `item_ids`).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/carry-over

Lists the open items of the meeting before that can be taken over. The meeting before is the latest earlier one that is not cancelled. Items already on this agenda (taken over or scheduled from their topic) are not listed. Confidential items appear only with `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeCarryOverOut`](modelle.md#committeecarryoverout) in the agenda order of the meeting before; empty without one
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/carry-over

Takes chosen open items of the meeting before into this meeting. Every new item lands in the section of the same rubric (a section is added if there is none) and refers to the same topic, so it is not offered again.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeCarryOverInput`](modelle.md#committeecarryoverinput)
- **Response `201`:** list of [`CommitteeItemOut`](modelle.md#committeeitemout) in the order of the ids
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` when the minutes are closed, `422` for an id that is no candidate (unknown, taken already or confidential for the caller, not distinguishable) or listed twice.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/attendance/me

Answers the invitation for oneself: comes, comes online or is excused. The caller must be in the committee on the day of the meeting (as when the meeting is created) or already be on the list; their attendance entry takes the status.

- **Role:** member with `ausschuss.lesen`; an app admin without membership in the group gets `404`. **Module:** `ausschuss`.
- **Body:** [`CommitteeOwnAttendanceInput`](modelle.md#committeeownattendanceinput)
- **Response `200`:** [`CommitteeAttendanceOut`](modelle.md#committeeattendanceout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting, `409` when the minutes are closed or the meeting is not `planned` or `running` (`closed`), `422` for a status other than `present`, `online` or `excused`, and when the caller is not in the committee on the day and not on the list.

### PUT /api/v1/g/{slug}/committee/meetings/{meeting_id}/attendances

Replaces the whole attendance list of a meeting: members and guests (free-text name) with their status. Whoever is not in the list is removed, so guests are removed by leaving them out. Every change lands in the history of the meeting.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeAttendancesInput`](modelle.md#committeeattendancesinput), at most 200 entries
- **Response `200`:** list of [`CommitteeAttendanceOut`](modelle.md#committeeattendanceout) in the order sent
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting (also with the module off), `409` when the minutes are closed, `422` when a person appears twice, an entry has neither `membership_id` nor `name`, or a member belongs to another group. `errors` names the field with its place in the list (`entries.1.membership_id`).

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/status

Takes the minutes to another status. Allowed are `planned` to `running` to `review` to `final`, back from `running` to `planned` and from `review` to `running`, and `signing` or `final` to `review` (reopen). A taken-over meeting (`imported`) starts in `review`; `planned`, `running` and `final` answer `409` for it, it is closed with `import-close`. Closing (`review` to `final`) writes the snapshot of the minutes, locks the meeting and, if asked, plans the next meeting, all in one transaction. Closing leads to `signing` (#756) when the meeting names a person for a signature line (`chair`, `minutes`): the minutes are then closed and wait for the signatures ([`POST …/signatures`](#post-apiv1gslugcommitteemeetingsmeeting_idsignatures)); after the last one they become `final`. Without a named person closing leads straight to `final` as before. Reopening (from `signing` or `final`) revokes all signatures; the earlier version stays readable under `…/versions`.

- **Role:** member with `ausschuss.schreiben`; closing and reopening also need `ausschuss.freigeben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeStatusInput`](modelle.md#committeestatusinput). `status` is required; `reason` is required when reopening, `next_meeting` is allowed only when closing.
- **Response `200`:** [`CommitteeMeetingOut`](modelle.md#committeemeetingout) with the new `status`; when closing `signing` or `final`, depending on whether a signature is asked
- **Errors:** `403` always for a call through the MCP server (AI assistant) when the step is `final` or `signing` or the meeting is closed (#602: an assistant does not close, sign or reopen minutes), `403` for closing or reopening without `ausschuss.freigeben` or without `ausschuss.schreiben`, `404` for an unknown or foreign meeting and for a template of another group in `next_meeting`, `422` for a step that does not exist (such as `planned` to `review`), the step `final` on a taken-over meeting (use `import-close`), a reopen without `reason`, `next_meeting` on any step but closing, or a next meeting that does not lie after the day of this one.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/signatures

Reads who has to sign the minutes, who has done so and which signatures were revoked (#756). `required` lists the lines for which a person is named on the meeting (`chair`, `minutes`), in the order of the signature lines, with `can_sign` for the caller. `snapshot_sha256` is the checksum of the stored snapshot; a signature sends exactly this. `signatures` are the valid ones, `revoked` the revoked signatures of earlier versions (the latest revoked first); `revoked` is empty for a caller without `ausschuss.lesen` (only `ausschuss.eigene`). `drawing` is set only for the caller's own signature (own account as signer, or one given on their own device), otherwise `null`, and always `null` through the MCP server; the drawing of others appears only in the PDF, on the verification page and in the group and account export (move). `sign_without_drawing` tells whether the group accepts a confirmation without a drawing (`kind: confirmed`) (#1352), so the app does not need `GET …/signing-settings` for it. `confidential_left_out: true` means the minutes hold confidential items the caller does not get without `ausschuss.vertraulich` (#1360): the app says so before the signature, like the page to sign on the web. The API does not say how many or which; through the MCP server the field is there as well. The text to sign comes from [`GET …/minutes`](#get-apiv1gslugcommitteemeetingsmeeting_idminutes). The minutes must be `signing` or `final`.

- **Role:** member with `ausschuss.lesen`, or a person from whom a signature is asked (also with `ausschuss.eigene` alone), including the keeper of the minutes who signs on the device for a person without an account. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeSignaturesOut`](modelle.md#committeesignaturesout)
- **Errors:** `404` for an unknown or foreign meeting, for a caller without `ausschuss.lesen` who is not asked to sign, for minutes that are not `signing` or `final` (as on the web), and when the module is off.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/signatures

Gives the own signature under the minutes (#756). Only the person named can sign, logged in with their own account. A person without an account (a free-text name) signs on the device of the keeper of the minutes, who is logged in; the signature then carries `on_device_name`. The group can switch that off and can allow `confirmed` without a drawing ([`GET …/signing-settings`](#get-apiv1gslugcommitteesigning-settings)). After the last missing signature the minutes go from `signing` to `final`.

- **Role:** as for `GET …/signatures`; one always signs only for oneself. **Module:** `ausschuss`.
- **Body:** [`CommitteeSignInput`](modelle.md#committeesigninput)
- **Response `201`:** [`CommitteeSignaturesOut`](modelle.md#committeesignaturesout) after this signature
- **Errors:** `403` for the line of another person (except the keeper of the minutes on the device, where the group allows it) and always for a call through the MCP server (an AI assistant never signs), `404` for an unknown or foreign meeting, an uninvolved caller, minutes that are not `signing` or `final` (e.g. in `review`: `404` instead of `409`) and when the module is off, `409` when the minutes are no longer in `signing` (that is `final`), the line is already signed or `snapshot_sha256` is not the checksum of the stored snapshot (the minutes changed, look at the current version), `422` for a drawing that is no plain path (only the commands `M L C Q Z` with numbers are allowed, at most 40000 characters), for a missing drawing with `drawn`, for a drawing with `confirmed`, for `confirmed` where the group does not allow it, and for a role without a signature line.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/verify

Checks the checksums stored with the signatures against the snapshot as it is stored now (#756). `matches` per signature is `true` only if the snapshot fits and the checksum over the signature's own fields (role, person, account, device, kind, drawing, time) still holds; `ok` follows from it. If the person leaves the group later or their account is deleted, their signature stays valid (#1086). A change of the snapshot or of a signature in the database shows as `ok: false` and `matches: false`.

- **Role:** as for `GET …/signatures`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeVerifyOut`](modelle.md#committeeverifyout)
- **Errors:** `404` as for `GET …/signatures`, also for minutes that are not `signing` or `final`.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/versions

Lists the earlier closed versions of reopened minutes (#756), the latest reopening first, each with its revoked signatures. Signatures belong to exactly one version through a real link: if minutes were closed and reopened several times with unchanged text, the versions and their signatures stay separate. `drawing` is set only for the caller's own signature, otherwise `null`, and always `null` through the MCP server.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeMeetingVersionOut`](modelle.md#committeemeetingversionout); empty as long as the minutes were never reopened
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting or when the module is off.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/versions/{meeting_version_id}/minutes

Reads an earlier version of the minutes as it was then (#756). The answer has the layout of `GET …/minutes`; the header says `status: superseded`, `imported` is `false`, `finalised_at` and `snapshot_sha256` come from the version. Confidential entries are missing without `ausschuss.vertraulich`, also those that became confidential later (#1087); linked projects keep neither title nor state without `organisation.lesen` (as in `GET …/minutes`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMinutesOut`](modelle.md#committeeminutesout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting, for a version of another meeting and when the module is off.

### GET /api/v1/g/{slug}/committee/signing-settings

Reads what the group allows when signing (#756). As long as nothing was set, the defaults apply (`sign_without_drawing: false`, `sign_on_device: true`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off.

### PUT /api/v1/g/{slug}/committee/signing-settings

Sets the settings of the group for signing (#756); the body replaces all settings.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody)
- **Response `200`:** [`CommitteeSigningSettingsBody`](modelle.md#committeesigningsettingsbody) as stored
- **Errors:** `403` without `ausschuss.vorlagen` and always for a call through the MCP server (AI assistant, #602: what is allowed when signing is decided by a person), `404` when the module is off, `422` for a value that is not a boolean.

### GET /api/v1/g/{slug}/committee/reminder-settings

Reads whether and when the people responsible for topics get a reminder by email before a meeting (#842). As long as nothing was set, the defaults apply (`enabled: false`, `days_before: 3`, `hour: 18`). The mail needs the mail relay of the instance (`SMTP_HOST`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off.

### PUT /api/v1/g/{slug}/committee/reminder-settings

Sets the settings of the reminder (#842); the body replaces all settings. From `days_before` days before the day of the meeting at `hour` (local time of the instance) every person responsible for a topic of the agenda (topic and rubric together) gets the reminder, once per meeting and person. When the meeting moves to another day or is reinstated after a cancellation, it goes out once more (#1089). Confidential items and topics appear only for people with `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody)
- **Response `200`:** [`CommitteeReminderSettingsBody`](modelle.md#committeeremindersettingsbody) as stored
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, `422` for `days_before` outside 1 to 14, `hour` outside 0 to 23 or a value that is not a boolean.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/checks

Lists the hints before closing. They never block: `items_without_result` (items without a result, postponed ones excepted), `tasks_without_person` (open tasks without a person) and `no_next_meeting` (no later meeting planned). Confidential items and their tasks count only with `ausschuss.vertraulich`, so the list does not give them away.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeCheckOut`](modelle.md#committeecheckout); empty when all is in order
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/minutes

Reads the minutes in one piece for the app or an assistant. `meeting.quorum` and `meeting.rules` show quorum and rules, each decision carries `majority`, `casting_vote` and `quorate` (#754); in minutes closed before #754 they are `null`. Linked projects (#772) are in `links` (items) and `decision_links` (decisions, new in version 6; empty in earlier snapshots); without `organisation.lesen` `ref_id` is `null`, `label` is `Verknüpftes Projekt` and `status_snapshot` is missing. In the sync call `links` and `decision_links` are the same as here, redacted without `organisation.lesen`. The snapshot has version 6. `birthdays` is empty once the minutes are closed (#1112), filled only before closing and in minutes closed before 2026-12-23. A closed meeting (`signing`, `final`) answers from its snapshot, so later changes of names, rubrics or appointments do not show. Any other meeting returns the same layout from the live data. Confidential items, decisions, tasks and links are missing without `ausschuss.vertraulich`; the numbers of the items count only the visible ones, without a gap. For a general meeting (#755) the minutes hold `meeting.kind`, `meeting.assembly` (periods, day of the invitation, head counts), per decision `kind`, `discharge_body` and `announced`, and the election results in `elections`; in minutes closed earlier they are `null` or empty. `deferred_topics` and `wanted_topics` are checked against the topics as they are today (#795): a topic deleted since is missing, one flagged confidential since is missing without `ausschuss.vertraulich` (also for `…/versions/{id}/minutes`).

Since 2026-12-27 (#1352) a person who is asked to sign reads the closed minutes (`signing`, `final`) without `ausschuss.lesen` too, in the version the page to sign on the web shows too: header, attendance, items, decisions, tasks and elections, with the same `snapshot_sha256` as in [`GET …/signatures`](#get-apiv1gslugcommitteemeetingsmeeting_idsignatures). `appointments`, `birthdays`, `links`, `decision_links`, `deferred_topics` and `wanted_topics` are empty for this person, and so are `meeting.online_url`, `note` of the tasks and, for a general meeting, the names in `attendance` (the head counts are in `meeting.assembly`).

- **Role:** member with `ausschuss.lesen`, or for closed minutes a person from whom a signature is asked (as for `GET …/signatures`, also with `ausschuss.eigene` alone). **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMinutesOut`](modelle.md#committeeminutesout)
- **Errors:** `403` without `ausschuss.lesen` when the caller does not have to sign these minutes or they are not closed (also for an unknown or foreign meeting), `404` with `ausschuss.lesen` for an unknown or foreign meeting.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/agenda.pdf

Prints the agenda of the meeting as a PDF (#599). The response is the file (`application/pdf`), `Content-Disposition: inline` with the file name `2027_05_12_Ausschusssitzung.pdf` (date of the meeting); the version without confidential content is named `2027_05_12_Ausschusssitzung_ohne_Vertrauliches.pdf`. The version without confidential content leaves out confidential items together with their tasks, decisions and documents; the numbering of the items stays without a gap. "Invited" names the people of the attendance list, so no auditors unless somebody adds them there; without a list the members of the committee on the day of the meeting (#1452). The language of the PDF follows the request (`Accept-Language`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters (query):**

  | Name | Type | Default | Meaning |
  |---|---|---|---|
  | `confidential` | boolean | `false` | full version with confidential items; needs `ausschuss.vertraulich` |
  | `hide_empty` | boolean | `false` | leave out rubrics without content |
  | `omit_preparation` | boolean | `false` | leave out the preparation of the items |
  | `signature_lines` | boolean | `false` | has no effect for the agenda |

- **Response `200`:** `application/pdf`
- **Errors:** `403` without `ausschuss.lesen` or with `confidential=true` without `ausschuss.vertraulich`, `404` for an unknown or foreign meeting or a module that is off, `429` at the `committee_pdf` rate limit (30 per 60 seconds and user, shared with the minutes PDF and the web interface).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/minutes.pdf

Prints the minutes of the meeting as a PDF (#599). Response, file name, version without confidential content and language as for `agenda.pdf`. Until the meeting has the status `final`, every page carries the watermark "Entwurf" (draft).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters (query):** `confidential` (default `false`, full version, needs `ausschuss.vertraulich`), `hide_empty` (leave out rubrics without content), `omit_preparation` (leave out the preparation) and `signature_lines` (default `false`, adds lines to sign for the chair and the minute taker).
- **Response `200`:** `application/pdf`
- **Errors:** as for `agenda.pdf`.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/assembly

Reads the preparation of a general meeting (#755): the periods with warnings (`assembly`), what is to be elected on the day of the meeting (`elections_due`: seats whose term ends, and missing seats) and the election results noted so far (`elections`). The warnings block nothing. The motions in `assembly.timeline.motions` include confidential topics only with `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`AssemblyOut`](modelle.md#assemblyout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting and when the module is switched off, `422` for a committee sitting (`kind` `committee`).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/invitation

Reads the invitation to a general meeting (#971) as data and as the finished text: day, time, place, form of publication, deadline for motions, the agenda with the titles of the points and the announced changes of the statute. `text` is the same text as on the page and in the text file, for the gazette or the website. Confidential points and preparation texts are never in it.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`AssemblyInvitationOut`](modelle.md#assemblyinvitationout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting, for a sitting of the committee and when the module is off.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/invitation.pdf

Prints the invitation to a general meeting on the letterhead of the group as a PDF (#971). The response is the file (`application/pdf`); its file name is `filename` of the invitation. The language follows the request (`Accept-Language`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** `application/pdf`
- **Errors:** as for `…/invitation`; also `429` at the rate limit `committee_pdf` (shared with the other committee PDFs and the web interface).

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections

Lists the election results of a meeting in their order.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** list of [`ElectionOut`](modelle.md#electionout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections

Records the result of an election. `office_id` names an office of the group; without an office `office_name` is the name. `seat_id` is the seat of the predecessor the election replaces. At most one person per election is marked as elected (`elected`); candidates are members (`membership_id`) or free-text names (`name`).

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`ElectionInput`](modelle.md#electioninput)
- **Response `201`:** [`ElectionOut`](modelle.md#electionout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting and for an office, seat or member of another group, `409` when the minutes are closed, `422` for a committee sitting or a violated rule (the message names it). For a candidate, `errors` names their place in the list (`candidates.1.membership_id`).

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/prepare

Creates an empty result row for every seat and every missing office the meeting has to elect (`elections_due`). Idempotent: whoever has a row already gets no second one.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** list of [`ElectionOut`](modelle.md#electionout), only the rows created now (empty when nothing is missing)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` when the minutes are closed, `422` for a committee sitting.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Reads an election result.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`ElectionOut`](modelle.md#electionout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown election or one of another meeting or group.

### PATCH /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Changes an election result that was not taken over yet; only the fields sent change, `candidates` replaces the whole list.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`ElectionPatch`](modelle.md#electionpatch)
- **Response `200`:** [`ElectionOut`](modelle.md#electionout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign election and for an office, seat or member of another group, `409` when the minutes are closed, `422` for a result that was taken over (`adopted`) or a violated rule.

### DELETE /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}

Deletes an election result that was not taken over yet.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign election, `409` when the minutes are closed, `422` for a result that was taken over.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/elections/{election_id}/adopt

Takes an accepted result over into the line-up of the offices: a seat is created (`adopted_seat_id`) that replaces the seat of the predecessor. Idempotent: a result taken over before returns the same seat. An AI assistant through the MCP server may not do this, a person does it in Tutti.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`ElectionOut`](modelle.md#electionout) with `adopted` `true`
- **Errors:** `403` without `ausschuss.vorlagen` and for a call through the MCP server, `404` for an unknown or foreign meeting or election, `422` when the meeting has not been held yet, nobody is elected, the elected person has not accepted (`accepted` not `true`), the seat was deleted in the meantime or the term would start in a year that cannot be meant (#1183, for example because the day of the meeting was stored earlier with a typing error). `term_starts_on` of the election helps then.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/documents

Lists the documents, photos and links of a meeting and its items (#599), by creation. Documents of confidential items are missing from the list without `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting or a module that is off.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/documents

Adds a document, photo or link to the meeting or one of its items. Send exactly one of `file` and `url`. A photo is turned upright and written again without metadata (HEIC becomes JPEG), a document is a PDF or an image. The upload counts towards the storage of the account.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** `multipart/form-data`

  | Field | Type | Required | Meaning |
  |---|---|---|---|
  | `file` | file | one of `file`, `url` | At most `MAX_UPLOAD_MB` of the server. The server checks the content, not the name |
  | `kind` | `photo` or `document` | no | [`AttachmentKind`](modelle.md#attachmentkind), default `document`, only for a file |
  | `url` | text | one of `file`, `url` | Address of a link, `http` or `https` |
  | `title` | text | no | Title instead of the file name or address, at most 200 characters |
  | `item_id` | UUID | no | Item of the same meeting the document belongs to; without it: the meeting itself |

- **Response `201`:** [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting and for an item of another group or a confidential one without `ausschuss.vertraulich`, `409` for closed minutes (`signing`, `final`) and with the error code `quota_exceeded` (storage of the account full, see [README, errors](README.md#errors)), `422` for a wrong file (type, content, size), an invalid link, an item of another meeting, too many documents, or when both or neither of `file` and `url` are sent, `429` at the "upload" limit. `errors` names the field, for an item of another meeting `item_id`.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}

Reads the details of a document.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeDocumentOut`](modelle.md#committeedocumentout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign document and for one of a confidential item without `ausschuss.vertraulich`.

### DELETE /api/v1/g/{slug}/committee/documents/{committee_document_id}

Deletes a document or link with its file and preview. The storage of the account is freed.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.schreiben`, `404` as for reading, `409` for closed minutes.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}/file

Downloads the file of a document. The route answers `Range` with `206`, the response may be cached privately for a day (`Cache-Control: private, max-age=86400`).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200` or `206`:** the file with `Content-Type` and file name
- **Errors:** `403` without `ausschuss.lesen`, `404` as for reading, for a link (it has no file) or when the file is missing.

### GET /api/v1/g/{slug}/committee/documents/{committee_document_id}/preview

Downloads the JPEG preview of a document (`inline`), only there when `preview_path` in [`CommitteeDocumentOut`](modelle.md#committeedocumentout) is set. Also answers `Range`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200` or `206`:** `image/jpeg`
- **Errors:** `403` without `ausschuss.lesen`, `404` as for reading or without a preview.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/recipients

Names what a sending would send and who can get it: the people of the line-up with an email address who may read the minutes. The agenda goes to the line-up on the day of the meeting, the minutes to that of today (#1088). `in_committee` tells who of them belongs to the committee; an app should preselect only those (#1452). The response never names addresses.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeRecipientsOut`](modelle.md#committeerecipientsout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` with the error code `mail_not_configured` while no mail server is set up.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/send

Sends the agenda (before and during the meeting) or the minutes (after) by email, one mail per person. Decisions are named with their result, after the closing with their number too. Confidential items are never part of the mail or its PDF attachment, not even with `ausschuss.vertraulich`. The meeting gets a history entry `sent` with the name of the sender, the time and the names of the recipients, never addresses.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeSendInput`](modelle.md#committeesendinput)
- **Response `200`:** [`CommitteeSendOut`](modelle.md#committeesendout)
- **Errors:** `403` always for a call through the MCP server (AI assistant; #602: an assistant sends nothing to the committee), `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting, `409` with the error code `mail_not_configured` while no mail server is set up, `409` with `conflict` for a cancelled meeting, `422` for a person who is no recipient, `502` when the mail server took none of the mails, `429` at the `committee_mail` rate limit (10 per hour and user, shared with the web interface, `Retry-After` gives the seconds).

### GET /api/v1/g/{slug}/committee/appointments

Lists the committee's appointments and invitations by first day and time (#596). Dates over several days and over the turn of the year are included. `hints` compare the dates of this response with each other: `overlap` (same day, times cross or are unknown) and `same_weekend`. `project` names the project only for callers who also have `organisation.lesen`, otherwise it is `null`.

**Breaking change (#1275):** `from` and `to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `status` (text, no): only this status, see [`AppointmentStatus`](modelle.md#appointmentstatus). `starts_on` (date, no): only dates still running on this day or later. `ends_on` (date, no): only dates that start on this day or earlier.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeAppointmentPage`](modelle.md#committeeappointmentpage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/appointments

Creates an own appointment or an invitation. Appointments have no `version`: the last change wins.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeAppointmentInput`](modelle.md#committeeappointmentinput)
- **Response `201`:** [`CommitteeAppointmentOut`](modelle.md#committeeappointmentout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` when the module is off, `422` for a broken rule with a German message: an own appointment that is not `accepted` or `cancelled`, an end before the start, `reply_sent` on an own appointment or an invitation without a decision, a `project_id` that does not exist in the group or is linked without `organisation.lesen`.

### PATCH /api/v1/g/{slug}/committee/appointments/{appointment_id}

Changes an appointment; only the fields sent change. The origin (`origin`) cannot change. A change of status resets `reply_sent` unless it is sent too. An accepted invitation shows under the dates ahead without further steps. `null` empties the optional fields; `title`, `starts_on` and `reply_sent` do not take `null`. `project_id` set to `null` removes the project, setting one needs `organisation.lesen`. Without `organisation.lesen` the link stays as it is and a `project_id` that is sent is silently ignored.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeAppointmentPatch`](modelle.md#committeeappointmentpatch)
- **Response `200`:** [`CommitteeAppointmentOut`](modelle.md#committeeappointmentout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign appointment, `422` for a broken rule or `null` in a field that cannot be empty (the message names the fields).

### DELETE /api/v1/g/{slug}/committee/appointments/{appointment_id}

Deletes an appointment. Closed minutes keep it in their snapshot.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign appointment.

### GET /api/v1/g/{slug}/committee/birthdays

Lists the birthdays by day and name (#596). A birthday is a single day without a year of birth; the age is a free entry. Birthdays have no history of their own; the change log of the group tells only that one was entered, changed or deleted, without a name. A birthday expires one year after its day and is then deleted.

**Breaking change (#1275):** The list comes in pages, `from` and `to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `starts_on` (date, no): only this day or later. `ends_on` (date, no): only this day or earlier.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeBirthdayPage`](modelle.md#committeebirthdaypage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/birthdays

Creates a birthday. It has no `version`: the last change wins.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBirthdayInput`](modelle.md#committeebirthdayinput)
- **Response `201`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` when the module is off, `422` for a broken rule: unknown `member_kind`, age outside 0 to 150, invalid `gift_amount` (negative or too large).

### GET /api/v1/g/{slug}/committee/birthdays/register

Lists the round birthdays of the member records that the committee can take over (#960, #721): only members who gave the consent "Geburtstag", round ages (every tenth, from 70 every fifth). Nothing is stored, the year of birth is never part of the answer.

**Breaking change (#1275):** `from` and `to` are called `starts_on` and `ends_on`.

- **Role:** member with `ausschuss.schreiben` and `mitglieder.lesen`. **Module:** `ausschuss`; the list is empty while `mitglieder` is off.
- **Parameters:** `starts_on` (date, no): first day, default today. `ends_on` (date, no): last day, default a year on; more than three years are cut, with `ends_on` before `starts_on` the list is empty.
- **Response `200`:** list of [`RegisterBirthdayOut`](modelle.md#registerbirthdayout)
- **Errors:** `403` without `ausschuss.schreiben` or without `mitglieder.lesen`, `404` when the module is off or for a foreign group, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/birthdays/from-register

Takes a round birthday of the member records over as a birthday of the committee (#960, #721), where gift, serenade and visitors are kept. The birthday is computed again from the records, only what the list offers can be taken. The year of birth is not copied.

- **Role:** member with `ausschuss.schreiben` and `mitglieder.lesen`. **Module:** `ausschuss`.
- **Body:** [`RegisterBirthdayTake`](modelle.md#registerbirthdaytake)
- **Response `201`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Errors:** `403` without `ausschuss.schreiben` or without `mitglieder.lesen`, `404` when the records offer no such birthday that day, `409` when the committee has a birthday with this name and day already, `422` when the committee refuses a value (e.g. a name of more than 200 characters).

### PATCH /api/v1/g/{slug}/committee/birthdays/{birthday_id}

Changes a birthday; only the fields sent change. `age`, `member_kind`, `gift_amount` and `visitors` take `null` to empty them.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBirthdayPatch`](modelle.md#committeebirthdaypatch)
- **Response `200`:** [`CommitteeBirthdayOut`](modelle.md#committeebirthdayout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign birthday, `422` for a broken rule or `null` in a field that cannot be empty.

### DELETE /api/v1/g/{slug}/committee/birthdays/{birthday_id}

Deletes a birthday. Minutes closed before #1112 (2026-12-23) keep it in their snapshot, later ones hold no birthdays.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign birthday.

### GET /api/v1/g/{slug}/committee/letters

Lists the letters of the committee (#1433), drafts first, then the newest, without their texts. Everybody with `ausschuss.lesen` sees all letters, there are no confidential ones. `project` names the project only for callers who also have `organisation.lesen`, otherwise it is `null`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `status` (text, no): `draft` or `sent`. `project_id` (UUID, no): only letters of this project, without `organisation.lesen` the list is empty then. `q` (text, no): text in subject, letter or name of a recipient.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeLetterPage`](modelle.md#committeeletterpage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/letters

Creates a draft, from a template on request (`letter_template_id`). The server fills in what is missing: subject, salutation, text and closing from the template, the place from the last letter of the group, name and office from the last letter of the caller, today as the day. With `project_id`, `{projekt}`, `{tag}` and `{ort}` are replaced on saving. Letters have no `version`: the last change wins.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeLetterInput`](modelle.md#committeeletterinput)
- **Response `201`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` when the module is off or for a template the group does not have, `422` for a broken rule: no subject, an entry of the address book that does not exist or is listed twice, a `project_id` that does not exist in the group or is linked without `organisation.lesen`.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}

Reads a letter with its texts and recipients. `open_points` names the placeholders without a value; with them the letter cannot be marked as sent.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign letter.

### PATCH /api/v1/g/{slug}/committee/letters/{letter_id}

Changes a draft; only the fields sent change. `recipients` replaces the whole list: an entry with `id` stays the recipient it was, missing ones are removed. `null` empties the optional fields, `subject`, `written_on` and `recipients` do not take it. `project_id` set to `null` removes the project. Without `organisation.lesen` the link stays as it is and a `project_id` that is sent is silently ignored.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeLetterPatch`](modelle.md#committeeletterpatch)
- **Response `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign letter, `409` (`closed`) for one that was sent, `422` for a broken rule.

### DELETE /api/v1/g/{slug}/committee/letters/{letter_id}

Deletes a letter. One that was sent goes with its filed PDF and also needs `ausschuss.freigeben`.

- **Role:** member with `ausschuss.schreiben` (sent letter: also `ausschuss.freigeben`). **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben` or for a sent letter without `ausschuss.freigeben`, `404` for an unknown or foreign letter.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/mark-sent

Marks a letter as sent: the server files the PDF, sets `sent_on` to today and closes the letter. There is no way back, but a copy can be edited. Tutti itself sends nothing.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign letter, `409` (`closed`) when it was sent already, `409` (`quota_exceeded`) when the storage is full, `422` without a text, with a placeholder that has no value or above 150 pages.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/copy

Creates a new draft with the same texts and recipients, dated today. This works for drafts and for sent letters.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `201`:** [`CommitteeLetterOut`](modelle.md#committeeletterout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign letter.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}/events

Returns the history of the letter (log kind `ausschuss.letter`), newest entries first. The same rules and models as `GET /api/v1/g/{slug}/scores/{score_set_id}/events`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout). Event `correction` is a correction; the other events describe what was changed on the object (`data.changes` = `{field: [old, new]}`).
- **Errors:** `404` for an unknown or foreign letter (also when the module is switched off), `403` without `ausschuss.lesen`.

### POST /api/v1/g/{slug}/committee/letters/{letter_id}/events

Adds a correction to the history of the letter (`event` = `correction`). Earlier entries stay unchanged.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput)
- **Response `201`:** [`EventOut`](modelle.md#eventout)
- **Errors:** `404` and `403` as above (`403` without `ausschuss.schreiben`), `422` for an empty note or one consisting only of whitespace ("Bitte eine Notiz angeben.") or more than 2000 characters.

### GET /api/v1/g/{slug}/committee/letters/{letter_id}/pdf

Prints a letter in the design of the group (logo, main colour, heading font, sender and footer), with the address in the window of a DIN envelope. Without `recipient_id` the letters to all recipients follow each other. A draft is drawn anew, a sent letter comes from the files. `Content-Disposition: inline`, `Cache-Control: private, no-store`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `recipient_id` (UUID, no): only the letter to this recipient.
- **Response `200`:** `application/pdf`
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign letter, a recipient it does not have or a missing file, `422` for a draft above 150 pages, `429` at the rate limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/letter-templates

Lists the letter templates by name (#1433).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign.

### POST /api/v1/g/{slug}/committee/letter-templates

Creates a letter template, at most 100 per group.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`LetterTemplateInput`](modelle.md#lettertemplateinput)
- **Response `201`:** [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, `422` for a broken rule.

### PATCH /api/v1/g/{slug}/committee/letter-templates/{letter_template_id}

Changes a letter template; only the fields sent change, `null` empties all but `name`. Letters written from it stay as they are.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`LetterTemplatePatch`](modelle.md#lettertemplatepatch)
- **Response `200`:** [`LetterTemplateOut`](modelle.md#lettertemplateout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign template, `422` for a broken rule.

### DELETE /api/v1/g/{slug}/committee/letter-templates/{letter_template_id}

Deletes a letter template. Letters written from it stay.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.vorlagen`, `404` for an unknown or foreign template.

### GET /api/v1/g/{slug}/committee/letter-settings

Reads sender and footer printed on every letter (#1433). Both are empty while nothing was entered.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign.

### PUT /api/v1/g/{slug}/committee/letter-settings

Sets sender and footer as a whole, a missing field becomes empty. Sent letters keep theirs.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Response `200`:** [`LetterSettingsBody`](modelle.md#lettersettingsbody)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, `422` for a footer with too many lines.

### GET /api/v1/g/{slug}/committee/tasks

Lists the committee's tasks by due day, those without a day last (#597). A task comes out of an agenda item; for an open task without a due day `suggested_due` proposes the day of the next meeting and is never stored. Tasks of confidential items are missing from every list without `ausschuss.vertraulich`. The own tasks of a member without `ausschuss.lesen` are a matter of the personal endpoints. Open tasks of imported meetings (#603, a draft in which a task was reopened) are missing from every list, count and overdue figure, unless the list is limited to their meeting (`meeting_id`).

**Breaking change (#1275):** `person` and `meeting` are called `membership_id` and `meeting_id`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `status` (text, no): only this status, see [`CommitteeTaskStatus`](modelle.md#committeetaskstatus). `overdue` (bool, no, default `false`): only open tasks whose due day lies before today. `membership_id` (UUID, no): only tasks of this membership, also those of the seats it holds today. `name` (text, no): only tasks of a person with this free-text name. `meeting_id` (UUID, no): only tasks that came out of this meeting.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeTaskPage`](modelle.md#committeetaskpage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/tasks

Creates a task at an agenda item, status `open`, `done` at once in an imported meeting (#603; `completed_at` is the day of the meeting at noon UTC, `completed_by` the caller). No mail or notification is ever sent. Without `due_on` the response names the day of the next meeting in `suggested_due`.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTaskInput`](modelle.md#committeetaskinput). `item_id` and `title` are required.
- **Response `201`:** [`CommitteeTaskOut`](modelle.md#committeetaskout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign item or a confidential one without `ausschuss.vertraulich`, `409` when the minutes are closed (new tasks only in open meetings), `422` for a broken rule with a German message: a person that is not exactly one of member, seat or name, a member or seat of another group. For a person, `errors` names their place in the list (`assignees.1.membership_id`).

### PATCH /api/v1/g/{slug}/committee/tasks/{committee_task_id}

Changes a task; only the fields sent change. Also after the meeting is closed, the status, due day (`due_on`), people (`assignees`, replaces the whole list) and note change; the title does not. `status` `done` sets `completed_at`, any other status clears it.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTaskPatch`](modelle.md#committeetaskpatch)
- **Response `200`:** [`CommitteeTaskOut`](modelle.md#committeetaskout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign task or one of a confidential item without `ausschuss.vertraulich`, `409` with `closed` for a new title or item after the minutes are closed, a status other than `done` for a task handed over to a project, and a status other than `done` or `dropped` for a task of a taken-over meeting, `422` for a broken rule, e.g. `null` for `title`, `status` or `assignees` (the message names the fields).

### DELETE /api/v1/g/{slug}/committee/tasks/{committee_task_id}

Deletes a task with its people. Closed minutes keep it in their snapshot.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign task or one of a confidential item without `ausschuss.vertraulich`, `409` when the minutes of the meeting are closed.

### POST /api/v1/g/{slug}/committee/tasks/{committee_task_id}/handover

Hands an open task over to an open project of the organisation (#597). A new task with the same title and due day is created in the organisation; its one person is the first one of the committee task (a member, a free-text name or, for a seat, whoever holds it today). The committee task becomes `done` and carries the reference to the new task in `handover`. There is no reconciliation afterwards: changes to the new task do not come back.

- **Role:** member with `ausschuss.schreiben` and `organisation.schreiben`. **Module:** `ausschuss`; the organisation must be switched on.
- **Body:** `CommitteeTaskHandoverInput` with `project_id` (UUID, required): open project of the organisation in the group.
- **Response `200`:** [`CommitteeTaskOut`](modelle.md#committeetaskout) with `handover` set
- **Errors:** `403` without `ausschuss.schreiben` or without `organisation.schreiben`, `404` for an unknown or foreign task, one of a confidential item without `ausschuss.vertraulich`, while the organisation is off, or for an unknown or foreign project, `409` for a task that is not open (`open` or `in_progress`, `closed`) or was already handed over (`already_done`), and for a finished or cancelled project (`closed`) and for a task of a confidential item (`conflict`).

### GET /api/v1/g/{slug}/committee/mine/tasks

Lists the member's own tasks from meetings (#597): the open ones and those done in the last 14 days, so a mistaken tick can be undone. The response contains only title, due day, day of the meeting, status and note, never the text of the agenda item. A task of a confidential item stays visible to the person responsible.

- **Role:** member with `ausschuss.eigene`; `ausschuss.lesen` is not needed. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeMyTasksOut`](modelle.md#committeemytasksout). With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed (#1064).
- **Errors:** `403` without `ausschuss.eigene`, `404` without membership (app admin, service user) or when the module is off.

### PATCH /api/v1/g/{slug}/committee/mine/tasks/{committee_task_id}

Sets status and note of an own task (#597); only fields sent change, a member can change nothing else here.

- **Role:** member with `ausschuss.eigene`. **Module:** `ausschuss`.
- **Body:** [`CommitteeMyTaskPatch`](modelle.md#committeemytaskpatch)
- **Response `200`:** [`CommitteeMyTaskOut`](modelle.md#committeemytaskout)
- **Errors:** `403` without `ausschuss.eigene`, `404` for the task of another member, of another group or an unknown one, without membership and when the module is off, `409` with `closed` for a dropped task and a task handed over to the organisation that is to be reopened, `422` for `status` `dropped` (the committee sets that), `null` as `status` and a note that is too long.

### GET /api/v1/g/{slug}/committee/mine/signatures

Lists the signatures asked of the member under minutes in `signing` (#756, overview "Wartet auf Unterschrift"): the own lines and, for the keeper of the minutes, the lines of people without an account while the group allows signing on the device. Of the minutes the answer holds only title and day. Always empty for a call through the MCP server: an AI assistant never signs.

- **Role:** member with `ausschuss.eigene`, `ausschuss.lesen` is not needed. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeMySignatureOut`](modelle.md#committeemysignatureout), the latest meeting first. With `ETag`: a request with `If-None-Match` answers `304` without content while nothing has changed (#1064).
- **Errors:** `403` without `ausschuss.eigene`, `404` without membership (app admin, service user) or when the module is off.

### GET /api/v1/g/{slug}/committee/decisions

Searches the decision book, newest first (#597): first the decisions of open minutes (without a number), then by year and number descending. Decisions of confidential items are missing without `ausschuss.vertraulich`, also in `replaces` and `replaced_by`.

**Breaking change (#1275):** `rubric` and `meeting` are called `rubric_id` and `meeting_id`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `q` (text, no): text in the decision or its condition, upper and lower case alike. `year` (number, no, 1900 to 9999): year of the meeting. `rubric_id` (UUID, no): rubric of the section the item is in. `amount_min`, `amount_max` (number, no): smallest and largest amount in euros. `meeting_id` (UUID, no): only this meeting. `numbered` (bool, no, default `false`): only decisions of closed minutes, which have a number.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeDecisionPage`](modelle.md#committeedecisionpage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### GET /api/v1/g/{slug}/committee/decisions.csv

The decision book as a file (CSV, semicolon as separator, UTF-8 with BOM, file name `Beschlussbuch_{slug}.csv`, `Cache-Control: private, no-store`). The same filters and rights as the list apply; decisions of confidential items are missing without `ausschuss.vertraulich`.

**Breaking change (#1275):** `rubric` and `meeting` are called `rubric_id` and `meeting_id`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** as `GET …/committee/decisions`: `q`, `year`, `rubric_id`, `amount_min`, `amount_max`, `meeting_id` and `numbered`. Unlike there, `numbered` defaults to `true`: Without it the file holds only decisions with a number.
- **Response `200`:** `text/csv; charset=utf-8` as a download.
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or the group is foreign, `422` for an invalid parameter.

### POST /api/v1/g/{slug}/committee/items/{committee_item_id}/decisions

Records a decision at an agenda item. The server assigns the number (`YYYY-NNN`, for example `2026-007`) only when the meeting is closed, consecutive and unique per group and year, even when meetings are closed at the same time; until then `number` is `null`. `replaces_ids` names earlier decisions this one replaces or revokes; both sides point at each other (`replaces` and `replaced_by`). `majority` takes the `default_majority` of the rules of the meeting when left out; `casting_vote` records the deciding vote of the chair (`used` without `result` is `422`, not `used` clears `result`). `casting_vote` with `used` only applies to a tie under a simple majority when the rules of the meeting give the chair the deciding vote, and `result` has to match it, otherwise `422`. `quorate` records whether the committee was quorate when the decision was noted; it is counted again only for a new decision and when votes or majority change. It only marks: a decision is never rejected for a missing quorum. `kind` (#755) is `general` (default), `discharge` (with `discharge_body`) or `bylaw_change` (a change of the statute with `bylaw_version_id`, the draft of a version of the regulations); a `bylaw_change` additionally needs `ausschuss.vorlagen`, naming a draft without that right gives `422` as for an unknown draft. `announced` records whether the invitation named the change.

**Breaking change (#1285):** `replaces` is called `replaces_ids` in the request.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeDecisionInput`](modelle.md#committeedecisioninput). `text` is required.
- **Response `201`:** [`CommitteeDecisionOut`](modelle.md#committeedecisionout) with `number` `null`
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign item or earlier decisions of another group or of a confidential item without `ausschuss.vertraulich`, `409` when the minutes are closed, `422` for a broken rule with a German message (e.g. a decision that replaces itself, or a deciding vote `used` without `result`).

### PATCH /api/v1/g/{slug}/committee/decisions/{decision_id}

Changes a decision; only the fields sent change, the number stays. `replaces_ids` (replaces the whole list; links to decisions of confidential items the caller cannot see without `ausschuss.vertraulich` stay) sent alone also works after the meeting is closed; any other field needs open minutes. `kind`, `discharge_body`, `bylaw_version_id` and `announced` (#755) work as when creating. Without `ausschuss.vorlagen`, `bylaw_version_id` may stay as it is or be repeated with the value already set; only another or new draft id is refused (`422`, as for a draft that is not found).

**Breaking change (#1285):** `replaces` is called `replaces_ids` in the request.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeDecisionPatch`](modelle.md#committeedecisionpatch)
- **Response `200`:** [`CommitteeDecisionOut`](modelle.md#committeedecisionout)
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign decision, likewise for an earlier decision of another group or of a confidential item without `ausschuss.vertraulich`, `409` when the minutes are closed and a field other than `replaces_ids` is sent, `422` for a broken rule, `null` for `text`, `result`, `replaces_ids`, `majority` or `casting_vote` (the message names the fields), a `casting_vote` with `used` but no `result` or one that does not fit votes, majority, rules and `result`, or when the decision would replace itself.

### DELETE /api/v1/g/{slug}/committee/decisions/{decision_id}

Deletes a decision. Closed minutes keep it in their snapshot.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign decision or one of a confidential item without `ausschuss.vertraulich`, `409` when the minutes of the meeting are closed or the decision already has a number (revoke or replace it instead of deleting).

### POST /api/v1/g/{slug}/committee/decisions/{decision_id}/adopt-bylaw

Makes the draft of an accepted change of the statute the adopted version (#755). The decision must have `kind` `bylaw_change`, a draft (`bylaw_version_id`), the result `accepted` and reach at least a two-thirds majority; the version counts as adopted on the day of the meeting. Putting it in force is a separate step (`POST …/bylaws/{bylaw_id}/versions/{version_id}/status`). An AI assistant through the MCP server may not do this.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`BylawAdoptedOut`](modelle.md#bylawadoptedout)
- **Errors:** `403` without `ausschuss.vorlagen` and for a call through the MCP server, `404` for an unknown or foreign decision and for a decision of a confidential item without `ausschuss.vertraulich`, `409` when the draft is no longer one (`closed`), has no sections, the assembly has not started or the decision was not accepted (`conflict`), `422` when the decision is no change of the statute, the draft is missing or the majority is not enough.

### GET /api/v1/g/{slug}/committee/topics

Lists the topic store of the group (#598): topics someone suggests for a meeting, or that were deferred from a meeting. Sorted by wanted day, topics without a wish last. Confidential topics are missing without `ausschuss.vertraulich`.

**Breaking change (#1275):** `rubric` is called `rubric_id`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Parameters:** `status` ([`TopicStatus`](modelle.md#topicstatus), no): only this status; without it everything except `done`. `rubric_id` (UUID, no): only topics of this rubric. `wanted_month` (text, no, `YYYY-MM`): only topics noted for this month.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`CommitteeTopicPage`](modelle.md#committeetopicpage)
- **Errors:** `403` without `ausschuss.lesen`, `404` when the module is off or for a foreign group, `422` for an invalid parameter (e.g. `wanted_month` not in the format `YYYY-MM`).

### POST /api/v1/g/{slug}/committee/topics

Puts a topic into the topic store with the status `requested`. The caller is noted as the submitter (`requested_by`); an app admin without membership is not stored. For now only members with `ausschuss.schreiben` can submit topics. With `is_motion` the topic is a motion of a member for a general meeting (#755); `motion_by` names who puts it, `received_on` the day it came in (default today). A motion after the period for motions is flagged as late (`late_motion`) in the preparation of the meeting.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTopicInput`](modelle.md#committeetopicinput). `title` is required.
- **Response `201`:** [`CommitteeTopicOut`](modelle.md#committeetopicout)
- **Errors:** `403` without `ausschuss.schreiben` and for `confidential: true` without `ausschuss.vertraulich`, `404` for a rubric of another group, `422` for a rule that is broken.

### GET /api/v1/g/{slug}/committee/topics/{topic_id}

Reads a topic with its course through the meetings: every item that dealt with the topic, newest meeting first, with decisions and tasks. Confidential items are missing from the course without `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeTopicDetailOut`](modelle.md#committeetopicdetailout)
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign topic and for a confidential one without `ausschuss.vertraulich`.

### PATCH /api/v1/g/{slug}/committee/topics/{topic_id}

Changes a topic; only the fields sent change. `status` may only be `requested` (take a finished topic back) or `done` (settle it); `scheduled` and `deferred` come from the agenda, and a `scheduled` topic cannot be changed by hand (`409`). `is_motion`, `motion_by` and `received_on` (#755) work as when creating. `responsible_ids` (#842) replaces the responsibles of the topic, those of the rubric stay; `effective_responsibles` in the response names both together. `confidential: true` also holds for the items of the topic in all meetings (#1087); `false` opens the topic and its items in closed minutes that were not confidential there, in open minutes they stay confidential.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTopicPatch`](modelle.md#committeetopicpatch)
- **Response `200`:** [`CommitteeTopicOut`](modelle.md#committeetopicout)
- **Errors:** `403` without `ausschuss.schreiben` and for `confidential: true` without `ausschuss.vertraulich`, `404` for an unknown or foreign topic, a confidential one without `ausschuss.vertraulich` and a rubric of another group, `422` for `null` as `title`, `confidential` or `status`, for `null` as `responsible_ids` or a member of another group, for a `status` other than `requested` and `done`, or another broken rule.

### DELETE /api/v1/g/{slug}/committee/topics/{topic_id}

Deletes a topic. Agenda items that dealt with it stay, only without the link.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Response `204`:** no content.
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign topic or a confidential one without `ausschuss.vertraulich`.

### GET /api/v1/g/{slug}/committee/meetings/{meeting_id}/topic-suggestions

Suggests topics for the agenda of a meeting. First the topics wanted for the day or month of the meeting (`reason` `wanted`), then the other waiting ones: `deferred` before `open`, the longest waiting first. Topics wanted for a later month are not suggested yet. Confidential topics appear only with `ausschuss.vertraulich`.

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeTopicSuggestionOut`](modelle.md#committeetopicsuggestionout) in the order to show them
- **Errors:** `403` without `ausschuss.lesen`, `404` for an unknown or foreign meeting.

### POST /api/v1/g/{slug}/committee/meetings/{meeting_id}/topics

Puts topics on the agenda of a planned or running meeting, several at once. Every topic becomes an item at the end of the section of its rubric (`Sonstiges` without one; a section is added if the meeting has none) and then has the status `scheduled`. All or none.

- **Role:** member with `ausschuss.schreiben`. **Module:** `ausschuss`.
- **Body:** [`CommitteeTopicsInput`](modelle.md#committeetopicsinput)
- **Response `201`:** list of [`CommitteeItemOut`](modelle.md#committeeitemout) in the order of the ids
- **Errors:** `403` without `ausschuss.schreiben`, `404` for an unknown or foreign meeting and for a topic of another group or a confidential one without `ausschuss.vertraulich`, `409` when the minutes are closed, `422` when the meeting is neither planned nor running or an id appears twice. `409` with `already_done` when a topic is on an agenda already or done.

### GET /api/v1/g/{slug}/committee/bylaws

Lists the statute and the regulations of the club (rules of procedure, youth regulation, fee regulation …), the statute first (#752). A reader without maintenance rights sees only regulations with at least one version `in_force` or `superseded`; regulations that have only drafts or adopted versions are missing. `draft_version_id` names the draft only with `ausschuss.vorlagen`, otherwise it is `null`.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. Every member has `ausschuss.satzung` (default role “Member”); the other routes of the module stay closed to them. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group.

### POST /api/v1/g/{slug}/committee/bylaws

Creates a regulation without versions.

**Breaking change (#1275):** `sort` is called `position`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawCreate`](modelle.md#committeebylawcreate). `kind` and `title` are required.
- **Response `201`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `422` for an empty title, `409` with `already_exists` when the group has a statute (`kind` = `statute`) already.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Reads a regulation.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group; without `ausschuss.vorlagen` also for a regulation without a version `in_force` or `superseded`.

### PATCH /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Changes title, kind or place of a regulation. Only the fields sent change.

**Breaking change (#1275):** `sort` is called `position`.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawPatch`](modelle.md#committeebylawpatch)
- **Response `200`:** [`CommitteeBylawOut`](modelle.md#committeebylawout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `422` for a `null` sent for `title` or `kind`, an empty title or a second statute.

### DELETE /api/v1/g/{slug}/committee/bylaws/{bylaw_id}

Deletes a regulation together with its drafts. A regulation with adopted, applying or superseded versions stays.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `409` (`in_use`) while a version is `adopted`, `in_force` or `superseded`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/at

The version that applied on a day, with its outline: the newest version `in_force` or `superseded` whose `in_force_from` is not after the day. Drafts and adopted versions never count.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Query:** `day` (date `YYYY-MM-DD`, no): the day, default today.
- **Response `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group; `404` also when no version applied on that day yet. `422` for an invalid date.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions

Lists the versions of a regulation, the newest first, without outline. A reader without maintenance rights sees only `in_force` and `superseded`; drafts and adopted versions (`draft`, `adopted`) need `ausschuss.vorlagen`. `decision_id` names the decision only for a reader with `ausschuss.lesen` who may see that decision (confidential items need `ausschuss.vertraulich`), otherwise `null`.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** list of [`CommitteeBylawVersionOut`](modelle.md#committeebylawversionout)
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group; without `ausschuss.vorlagen` also for a regulation without a public version.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions

Starts a draft as a copy of the version `in_force` (empty when there is none). A regulation has at most one draft.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawVersionCreate`](modelle.md#committeebylawversioncreate), `label` is optional.
- **Response `201`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `409` (`already_exists`) when the regulation has a draft already.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Reads a version with its sections and paragraphs in order.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group; `404` also for a version of another regulation and, without `ausschuss.vorlagen`, for a draft or an adopted version.

### PATCH /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Changes the name and the outline of a draft. `sections` replaces the whole outline: whoever sends it sends every section, what is missing is dropped. With `sections`, `version` is required, the state the app read last. Without `sections` the outline stays.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawVersionPatch`](modelle.md#committeebylawversionpatch)
- **Response `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Errors:** `409` `version_conflict` when somebody changed the outline since this `version`, nothing is stored; `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `409` with `closed` when the version is no draft, `422` when `sections` is sent as `null` or the outline breaks a rule (section number twice, paragraph number twice within a section, empty or too long paragraph, too many sections or paragraphs). `errors` names the place in the outline (`sections.1.paragraphs.0.text`).

### DELETE /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}

Deletes a draft.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `204`:** empty
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `409` with `closed` when the version is no draft.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/parse

Turns pasted text (copied from a PDF or Word file) into the proposal of an outline. It recognises sections (`§ 1 Name`, also `§ 8a`), paragraphs (`(1) …`, `1. …`) and lists (`a) …`, `- …`, kept as a Markdown list inside the paragraph); line breaks in the middle of a sentence and hyphenation are smoothed out. Page numbers and running headers are not guessed, they stay in the text. **Stores nothing**: `PATCH …/versions/{version_id}` with `sections` stores the proposal, corrected if need be.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawParseIn`](modelle.md#committeebylawparsein)
- **Response `200`:** [`CommitteeBylawParseOut`](modelle.md#committeebylawparseout)
- **Errors:** `403` without `ausschuss.vorlagen`, `404` when the module is off, for a non-member and for objects of another group, `409` with `closed` when the version is not a draft, `422` when `text` is longer than 500000 characters.

### POST /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/status

The next step of a version: a draft becomes `adopted`, an adopted version `in_force`. Putting a version in force supersedes the one in force until now (it becomes `superseded`). With an `in_force_from` ahead the earlier one applies until then (#1088): `in_force_version_id`, `GET …/current.pdf`, the search and the pages for members go by today's date, not by the status. The path is `draft` → `adopted` → `in_force` → `superseded`; there is no way back.

- **Role:** member with `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Body:** [`CommitteeBylawStatusIn`](modelle.md#committeebylawstatusin). `adopted` needs `adopted_on`, `in_force` needs `in_force_from`.
- **Response `200`:** [`CommitteeBylawVersionDetailOut`](modelle.md#committeebylawversiondetailout)
- **Errors:** `403` without `ausschuss.vorlagen` and for an AI assistant on the MCP server (adopting and putting in force stay with the member, #602), `404` when the module is off, for a non-member and for objects of another group, `422` for a target other than `adopted` and `in_force`, a step that is not the next, a missing day, a version without sections (cannot be adopted), a day in force that is not after that of the current version, or a `decision_id` that is unknown, belongs to another group or that the caller may not see. Whoever holds `ausschuss.vorlagen` and `ausschuss.lesen` and may see the decision (confidential items need `ausschuss.vertraulich`) may link `decision_id`; without `ausschuss.lesen` the API answers `422` as for an unknown decision. The answer shows it only with `ausschuss.lesen`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff

Compares two versions of the same regulation per section and paragraph. The path names the earlier version, `to_version_id` the later one.

**Breaking change (#1275):** `to` is called `to_version_id`.

- **Role:** Member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Query:** `to_version_id` (UUID, yes): the second version of the same regulation.
- **Response `200`:** [`CommitteeBylawDiffOut`](modelle.md#committeebylawdiffout). The sections come in the order of the version `to_version_id`, removed ones after the one that preceded them. `change` is `added`, `changed`, `removed`, `moved` (same text, other place) or `unchanged`.
- **Errors:** `403` without any of the three permissions, `404` when the module is off, for a non-member and for objects of another group; `404` also when `to_version_id` is no version of this regulation or the caller may not see it (draft, adopted version without `ausschuss.vorlagen`). `422` for a missing or invalid `to_version_id`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/current.pdf

Prints the version of the regulations in force as a PDF (#859, "Aktuelle Fassung"), a stable path without a version id. Content, response, design and language as for [`GET …/versions/{version_id}.pdf`](#get-apiv1gslugcommitteebylawsbylaw_idversionsversion_idpdf) for the version that applies today (`in_force_version_id`).

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** `application/pdf`
- **Errors:** `403` without one of the three permissions, `404` if the module is switched off, for a non-member, for objects of another group and while no version is in force. `429` at the rate limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}.pdf

Prints a version of the regulations as a PDF (#752, #859), in every status and for every kind of regulations. The response is the file (`application/pdf`), `Content-Disposition: inline` with a file name made of the title of the regulations and the name of the version (for example `Satzung_Fassung_2027.pdf`), `Cache-Control: private, no-store`. The PDF carries the design of the group (letterhead, logo, colour, heading font) and the footer "Seite x von y" on every page. It names the status, the day adopted, the body that adopted it (`adopted_by`) and the day it came in force, as far as they are stored. A version that is not in force carries a notice below the title and a watermark on every page. The notice reads "Draft – not adopted" for a draft, "Adopted, but not in force yet" for an adopted version and "Superseded version" for a superseded one; the watermark reads "Draft", "Not in force yet" or "Superseded". Paragraphs, enumerations (a), b), c)) and headings break across pages so that a heading never stands alone at the end of a page. The language of the PDF follows the request (`Accept-Language`).

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** `application/pdf`
- **Errors:** `403` without one of the three permissions, `404` if the module is switched off, for a non-member and for objects of another group; `404` also for a version of another regulation and, without `ausschuss.vorlagen`, for a draft or an adopted version. `429` at the rate limit `committee_pdf` (30 per 60 seconds and user, shared with the meeting PDFs and the web interface).

### GET /api/v1/g/{slug}/committee/bylaws/{bylaw_id}/versions/{version_id}/diff.pdf

Prints the comparison of two versions as a PDF (#752), meant as an attachment of the invitation to the general assembly. Content as in [`GET …/diff`](#get-apiv1gslugcommitteebylawsbylaw_idversionsversion_iddiff), response, group design, watermark and language as for `….pdf`. The file name holds the title of the regulations, "Vergleich" (comparison) and the names of both versions. The path names the earlier version, `to_version_id` the later one.

**Breaking change (#1275):** `to` is called `to_version_id`.

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Query:** `to_version_id` (UUID, yes): the second version of the same regulation.
- **Response `200`:** `application/pdf`
- **Errors:** as for `….pdf`; `404` also if `to_version_id` is not a version of this regulation or the caller may not see it. `422` for a missing or invalid `to_version_id`.

### GET /api/v1/g/{slug}/committee/assemblies

Lists the general meetings for members who read the regulations (#755), the latest first. Without `ausschuss.lesen` only meetings appear whose invitation is published (`published_on` reached) or whose minutes are closed; with `ausschuss.lesen` every one that is not cancelled. Committee sittings never appear here.

**Breaking change (#1275):** The list comes in pages.

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AssemblyPage`](modelle.md#assemblypage)
- **Errors:** `403` without any of these rights, `404` for a non-member and when the module is switched off.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}

Reads a general meeting: the agenda once the invitation is published (before that with `ausschuss.lesen`) and the minutes once they are closed. Confidential items are always missing, even with `ausschuss.vertraulich`. Whoever only reads the regulations (without `ausschuss.lesen`) gets only the course of the meeting from the minutes: `tasks`, `appointments`, `birthdays`, `links`, `deferred_topics` and `wanted_topics` are empty.

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`AssemblyDetailOut`](modelle.md#assemblydetailout)
- **Errors:** `403` without any of these rights, `404` for an unknown or foreign meeting, a committee sitting, a cancelled meeting and for an unpublished meeting without `ausschuss.lesen` (exception: closed minutes), when the module is switched off and for a non-member.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/invitation

Reads the invitation to a general meeting for members who read the regulations (#971). Response as for [`GET …/meetings/{meeting_id}/invitation`](#get-apiv1gslugcommitteemeetingsmeeting_idinvitation). Without `ausschuss.lesen` it is available only once the invitation is published (`published_on` reached).

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** [`AssemblyInvitationOut`](modelle.md#assemblyinvitationout)
- **Errors:** `403` without one of these rights, `404` for an unknown or foreign meeting, a sitting of the committee, a cancelled meeting, an invitation not yet published without `ausschuss.lesen`, when the module is off and for a non-member.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/invitation.pdf

Prints the invitation as a PDF for members who read the regulations (#971). Response as for [`GET …/meetings/{meeting_id}/invitation.pdf`](#get-apiv1gslugcommitteemeetingsmeeting_idinvitationpdf).

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** `application/pdf`
- **Errors:** as for `…/invitation`; also `429` at the rate limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/assemblies/{meeting_id}/minutes.pdf

Prints the closed minutes of a general meeting as a PDF (#971): without confidential points and without the work of the committee (tasks, appointments), with lines to sign for the chair of the meeting and the minute taker.

- **Role:** member with `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`. **Module:** `ausschuss`.
- **Response `200`:** `application/pdf`
- **Errors:** `403` without one of these rights, `404` for an unknown or foreign meeting, a sitting of the committee, while the minutes are not closed (`final`), when the module is off and for a non-member, `429` at the rate limit `committee_pdf`.

### GET /api/v1/g/{slug}/committee/sync

What has changed in the group's committee since the last sync (#601): meetings with sections and attendance, topics, items, decisions, tasks, documents (metadata only, the app loads each file separately through `file_path`), appointments, the readable versions of the regulations and the closed minutes, plus entries that were deleted or that the app may no longer keep. The basis of the app's offline view of the committee. Built like [`GET …/organisation/sync`](#get-apiv1gslugorganisationsync): cursor, full sync without `since`, deltas with `since`. Items and decisions carry `links`, their links to projects of the organization (#772, [`CommitteeProjectLinkOut`](modelle.md#committeeprojectlinkout)); without `organisation.lesen` they are redacted (`Verknüpftes Projekt`, no `project_id`, state or adoption), also in `minutes` (`links`, `decision_links`). When a link is created, changed or deleted, the item or decision comes again in the sync. Meetings additionally carry `assembly`, `published_on`, `voters_present` and `guests`, decisions `kind`, `discharge_body` and `announced` (#755).

- **Role:** member with `ausschuss.lesen`. **Module:** `ausschuss`. If the module is switched off in the group, the server responds with `404`.
- **Query:** `since` = cursor from the previous response (omitted or empty: full sync), `limit` = entries per page, 1 to 1000, default 200 (objects of all kinds and deletions together; the minutes of the meetings on the page come on top).
- **Response `200`:** [`CommitteeSyncOut`](modelle.md#committeesyncout). Meetings come with `rules`, decisions with `majority`, `casting_vote` and `quorate` (#754); the app counts the quorum of an open meeting from the attendance and the rules, for closed ones it is in `minutes`. The kinds are `meeting` (with `sections` and `attendance`), `topic`, `item`, `decision`, `task`, `document`, `appointment` and `bylaw_version`; parents come before their children (meetings and topics before items, items before decisions, tasks and documents). Objects come as plain rows: figures the pages compute (number of an item, overdue, the day a task suggests, hints on appointments) the app derives from the rows it holds. The number of an item follows from the `position` of its section and the `position` of the item (its place among the items the app holds, from 1). `minutes` holds the closed minutes (meeting in state `signing` or `final`) as a whole in the model of `GET …/meetings/{meeting_id}/minutes`, read from the snapshot taken on closing and without confidential entries; the app shows them without further calls. A meeting that is no longer closed (minutes reopened) comes without minutes, the app then drops the ones it holds. Names (`display_name`, `label`) stand as they were at the last change of the object: when a member leaves the group the affected objects come again, but a renamed member or a new holder of a seat is only reflected with the next full sync. A reference to an object the app does not hold (for example `topic_id` of a confidential topic) is ignored. An object appears at most once per page with its current state; if a deletion record and a change of the same object are on one page, the change applies. `has_more` true means: ask again at once with `cursor`.
  - **Confidential objects never enter the sync**, not even for a caller with `ausschuss.vertraulich`; they stay available online. This covers confidential items and topics, the decisions, tasks and documents of a confidential item, and the confidential entries of the minutes. When an item (with its decisions, tasks and documents) or a topic becomes confidential, it appears in `deleted` for everybody and the app deletes it. When it becomes public again it comes as a change. The same holds for a decision, task or document moved to a confidential item, and for an object that became confidential between listing and loading (`deleted`). Birthdays and the history stay online too: in `minutes`, `birthdays` is empty, and `deferred_topics` and `wanted_topics` name only topics that are not confidential today and still exist (the closing state of the online view is unchanged). When an item becomes confidential or public again, the decisions that one of its decisions replaced come again, because their `replaced_by_id` changes.
  - **Full sync** (without `since`): kind by kind, parents before their children, each by `id`, `full` is true on all pages. After the last page (`has_more` false) the app deletes every object of the committee that the full sync did not list.
  - **Delta** (with `since`): entries in the order of their change. `deleted` names deleted objects with their kind. A deleted meeting takes its sections, attendance, items, decisions, tasks, documents and minutes along; an item that became confidential comes with its decisions, tasks and documents one by one.
  - **Rights:** a change of your own rights (role, role permissions, app admin from the sign-in, #1120) invalidates the cursor, and so does a member who joins or leaves the group, a role change of others does not (#1064), the app then does a full sync.
- **Errors:** `410` with the code `cursor_expired` when the cursor is unreadable, comes from the future, is older than the point from which the group still knows deletions (90 days), or the members of the group or your own rights have changed. The app then does a full sync without `since`. `422` for a `limit` out of range. `401` without a valid token. `403` without `ausschuss.lesen`, for example when the member lost the permission: the app then deletes its data of this module for the group. `404` for a non-member and when the module is off.

## Member records

### GET /api/v1/g/{slug}/register

Reports that the group uses the member records and lets clients check whether the module is on and the token may read it. The card index belongs to the club (the account), all groups of the account with the module on show the same one (`scope` = `account`). There is nothing more yet; members and everything else follow with the milestone "Modul: Mitgliederverwaltung" (#708 to #727).

- **Role:** member with `mitglieder.lesen` (standard roles Membership secretary, Committee and Board, not "Member"). **Module:** `mitglieder`.
- **Response `200`:** [`RegisterInfoOut`](modelle.md#registerinfoout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the group has the module off or the token is no member of the group.

### GET /api/v1/g/{slug}/register/values

Reads the value lists of the card index: statuses, areas, functions, qualifications and relations (#710). The lists belong to the club, all groups of the account with the module on show the same ones. Archived entries come with `archived` = `true`, `usage` counts the periods (status, area, function) and relations that use the entry. A relation kind also has `reverse_name` (its name from the other side) and `guardian` (person A is guardian of person B, #716). A status has `meaning`: leaving, retention, figures and honours go by it and not by the name (#1066).

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `kind` = only this list (`status`, `area`, `function`, `qualification`, `relation`), else all.
- **Response `200`:** list of [`RegisterValueOut`](modelle.md#registervalueout), by kind, position and name. A member's first running status in this order is their main status.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member, `422` for an unknown `kind`.

### POST /api/v1/g/{slug}/register/values

Adds an entry at the end of its list. An area may point at a group of the account (`group_id`), a function at a role of a group of the account (`role_id`). Setting or changing `role_id` also needs `gruppe.rollen` in the group of that role (the app admin counts), removing it does not.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`RegisterValueIn`](modelle.md#registervaluein).
- **Response `201`:** [`RegisterValueOut`](modelle.md#registervalueout).
- **Errors:** `403` (also for a role whose group you lack `gruppe.rollen` in, and for any role sent by an AI assistant), `404` when the module is off or for a group or role of another account, `409` when the name is already in the list (ignoring case), `422` for an empty or too long name, a group on an entry that is no area, a role on one that is no function, `reverse_name` and `guardian` on an entry that is no relation kind, `meaning` or `other_club` on one that is no status, or `association_name` on one that is no function (or over 120 characters). `errors` names the field, also for a name that is taken (`name`).

### PUT /api/v1/g/{slug}/register/values/order

Sets the order of a list. The named entries come first in that order, those not named follow in their old order.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`RegisterValueOrder`](modelle.md#registervalueorder).
- **Response `200`:** the whole list as [`RegisterValueOut`](modelle.md#registervalueout) in the new order.
- **Errors:** `403`, `404` when the module is off or for an id that is no entry of this list of the club, `422` for an id named twice. `errors` names the place in the list (`ids.1`).

### PATCH /api/v1/g/{slug}/register/values/{value_id}

Renames an entry, archives it (`archived` = `true`), restores it (`false`) or changes its group and role. Fields left out stay, `null` removes a group or role. Setting or changing `role_id` also needs `gruppe.rollen` in the group of that role (the app admin counts), removing it does not. Periods point at the entry, so the new name applies everywhere at once; an archived entry stays on old periods and is just no longer offered for choosing. When an area points at another group or a function at another role, the memberships and roles of the linked people follow at once (#714, #1071). A new `meaning` counts from now on for figures, honours and retention, but ends nothing that runs beside the status: only entering a leaving does (#1066).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`RegisterValuePatch`](modelle.md#registervaluepatch).
- **Response `200`:** [`RegisterValueOut`](modelle.md#registervalueout).
- **Errors:** `403` (also for a new role without `gruppe.rollen` in its group and when an AI assistant changes or removes the role), `404` for an entry, group or role of another account, `409` for a name the list already has, `422` for an empty or too long name or a link that does not fit the kind (also `reverse_name` or `guardian` on an entry that is no relation kind, `meaning` or `other_club` on one that is no status, or `association_name` on one that is no function).

### DELETE /api/v1/g/{slug}/register/values/{value_id}

Deletes an entry that no period uses. Archive it otherwise.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` for an entry of another account, `409` with the number of uses in `message` while status, area or function periods or relations use the entry.

### GET /api/v1/g/{slug}/register/fields

Lists the custom fields of the card index (#716), such as "Clothing size" or "Driving licence", in their order. The fields belong to the club, all groups of the account with the module on show the same ones. `usage` counts the people with a value in this field. A field with visibility `bearbeiten` is listed only for members with `mitglieder.bearbeiten`. For everybody else it is missing when reading, also as a filter by its id (`404`).

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`FieldOut`](modelle.md#fieldout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### POST /api/v1/g/{slug}/register/fields

Adds a field at the end of the list. For the kind `choice` the options (`choices`) are required, for every other kind they are ignored.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FieldIn`](modelle.md#fieldin).
- **Response `201`:** [`FieldOut`](modelle.md#fieldout).
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off, `409` when the name is already used in the club (ignoring case), `422` for an empty or too long name, a `choice` field without options or too many or too long options, `409` with `limit_reached` when the club already has too many fields. For an option that is too long or named twice `errors` names its place (`choices.1`).

### PUT /api/v1/g/{slug}/register/fields/order

Sets the order of the fields. The named fields come first in that order, those not named follow in their old order.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FieldOrder`](modelle.md#fieldorder).
- **Response `200`:** the whole list as [`FieldOut`](modelle.md#fieldout) in the new order.
- **Errors:** `403`, `404` when the module is off or for an id that is no field of the club, `422` for an id named twice. `errors` names the place in the list (`ids.1`).

### PATCH /api/v1/g/{slug}/register/fields/{field_id}

Renames a field or changes its options and visibility. Fields left out stay. The kind cannot change.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FieldPatch`](modelle.md#fieldpatch).
- **Response `200`:** [`FieldOut`](modelle.md#fieldout).
- **Errors:** `403`, `404` when the module is off or for a field of another club, `409` for a name already used or an option that values still use, `422` for bad input or a `kind` other than the stored one.

### DELETE /api/v1/g/{slug}/register/fields/{field_id}

Deletes a field with all its values.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off or for a field of another club.

### POST /api/v1/g/{slug}/register/import/analyze

Checks member lists of another program, e.g. Commusic, against the member records and reports what `apply` would do (#722). Nothing is changed, the files are not stored.

- **Role:** Member with `mitglieder.einrichten` and `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `files` | yes | all lists at once, sent several times: CSV (UTF-8 or Windows-1252, the separator is detected) or Excel (`.xlsx`, all sheets). The first row holds the headers. At most 20 files with 100 sheets in total, 2,000 rows per file and 5,000 in total |
| `options` | no | JSON object with the choices, see below. Without it only what is certain or was chosen in the last import counts, everything else stays open |

Fields of `options` (all optional, unknown ones answer `422`):

| Field | Type | Meaning |
|---|---|---|
| `columns` | object | Name of the list to `{column index as text: role}`. A list named here is read with exactly these columns |
| `values` | object[] | `{"kind": …, "source": …, "target": …}`: what a name in the lists stands for. `target` is `new`, `skip` or the id from `values[].options`. `kind` = `status` with an empty `source` gives the status to all new people of whom no list says anything about a status, an area or a function |
| `salutations` | object | Salutation in the lists to `keep`, `empty`, `Frau` or `Herr` |
| `people` | object | Key of a question (`questions[].key`) to `new`, `skip` or the key of a candidate |
| `left_out` | text[] | Keys of people (`people[].key`) who are not imported |
| `overwrite` | yes/no | differing data of the lists replace those in Tutti, default `false` |
| `checked` | text | `digest` of the report the user has seen. `apply` answers `409` when it would write something else |

Roles of a column: `number` (member number), `last_name`, `first_name`, `salutation`, `birth_name`, `birth_date`, `birth_place`, `street`, `postal_code`, `city`, `district`, `country`, `occupation`, `remark`, `phone`, `mobile`, `fax`, `email`, `status`, `area`, `function`, `association_name` (what the association calls the function before it, or after it when the list starts with this column), `instrument`, `qualification`, `since` and `until` (first and last day of the value in the column before it), `status_since`, `area_since` and `function_since` (the header names the status, area or function, the cell holds the first day or just “ja”, “x” or “WAHR”). Several `remark` columns are joined. `sheets[].unused` names the columns with content that are not imported: those without a role, `since` or `until` without a value in the column before it, and a second column for the same detail that says something else.

- **Behaviour:**
  - Rows of all lists are merged into one person: by the member number, otherwise by the same name and a matching birth date. A row is put into `questions` and left out without a decision when several people have the name, when there is only a similar spelling, when the name exists with another member number, when the number belongs to somebody else, or when the data of a person of that name were erased. Whoever comes in with `new` and a number that is taken gets the next free one (`warnings`).
  - Existing data win: empty fields are filled, differing ones only reported (`warnings`) or replaced with `overwrite`. Contacts, status, areas, functions, instruments and qualifications are only added. A period that has already ended in Tutti does not come back. A leaving or a death ends everything that runs. When something in Tutti still runs or ends only after that day, it is only taken over with `overwrite`, also when the leaving is in Tutti already and only its day is missing. The same lists a second time therefore change nothing.
  - Without `columns` the choice of the last import decides first, then a header from a fixed list, then the exact name of an existing status, area or function, also followed by “seit”, “ab”, “von” (since) or “bis” (until); case, spaces and punctuation do not count. “Fördernd seit” (supporting since) counts only in the list of Commusic, known by exactly its seven headers. Everything else stays out and is listed in `sheets[].unused`, also a name that is both a status and an area, “Nummer” (number) directly after “Straße” (street), which may be the one of the house, and cells to the right of the headers (`(Spalte 6)`).
  - A name in the cells is only assigned when the value list has exactly this name. Otherwise `values[].target` is empty and the name stays out until it is assigned with `values`. A value is created only with `new`.
  - Below the name of a value only a day and a yes count. “nein”, “FALSCH”, “0” and “-” give nothing. Any other text, also a year alone, gives nothing and is listed in `warnings`. When “Seit” (since) or “Bis” (until) cannot be read, the value stays out. The same holds for a value that has already ended according to “Bis”. When it ends later, it comes in without the end, with a note (“heute”, today, counts as still running).
  - “Austritt”, “Austrittsdatum”, “Ausgetreten am”, “Verstorben am” and “Sterbedatum” (day of leaving or death) stand for the status that means the leaving or the death. They count as well when the name is open or stays out with `skip`.
  - **What has ended does not come in as running.** For each person everything counts that all lists and the card index say: a leaving, a last day, a “nein” (no) or an unclear cell below the name of a value, a status nobody has assigned yet, and a leaving Tutti knows already. Rows with an open question count for everybody they may be about. A status, an area or a function comes in only when nothing of this speaks against it, when its first day is certainly later, or when the leaving comes in as well and ends it. Otherwise `warnings` says what stays out and why. When something began again after a leaving, the leaving stays out, with a note. A leaving after the death, or a death without a day beside a leaving with one, comes in, and `warnings` asks to check both.
  - When the lists have several first days for one value, the earliest one that nothing speaks against comes in and `warnings` names the others too. A value that is in Tutti with another day stays as it is there, with a note.
  - An empty cell never gives a status, an area or a leaving. A new person without a status comes in without one, with a note in `warnings`. When no list says anything about a status, an area or a function, the person counts for the entry in `values` with an empty `source`, whose `target` is `skip` unless chosen.
  - A missing first day stays `null`. A cell that cannot be read is listed in `warnings`, the rest of the row is imported. The same holds for a day the card index does not take, for example with the year 0026: days from the year 1000 are possible, for qualifications from 1900, up to 100 years from today. A missing first or last name and a qualification with a day in the future, which stays out, are listed there too.
  - With very many names Tutti no longer compares all of them for similar spellings, `notices` says so then.
  - Instruments are found through the instrument catalogue and its synonyms, unknown ones stay out until they are assigned. A function linked to a role the caller may not grant stays out with a note (`note`).
  - People whose data were erased after the retention period do not come back (`dropped`, without a member number as a question).
- **Response `200`:** [`RegisterImportResult`](modelle.md#registerimportresult) with `outcome` = `null`.
- **Errors:** `422` for a file that cannot be read (the message names it), too many files or rows and wrong `options`, `403` without one of the two permissions, `404` when the module is off or for a non-member, `429` at the “upload” limit (300 per hour and user, shared with the other uploads). `errors` names the place of the file (`files.1`) or the path into `options` (`options.columns.<sheet>.<column>`).

### POST /api/v1/g/{slug}/register/import/apply

Checks the lists like `analyze` and writes the result in **one transaction**: new values in the value lists, people, contacts, periods and instruments. The history of each person gets the entry `imported`. Tutti remembers columns, assignments and decisions that differ from the suggestion for the next import, but neither what is open nor the answer for the people without any information. Only one import per club writes at a time.

- **Role, body, behaviour:** as for `analyze`. Open questions do not prevent the import, their rows stay out.
- **Response `200`:** [`RegisterImportResult`](modelle.md#registerimportresult), `outcome` states what was written and, in `problems`, what a rule has refused.
- **Errors:** as for `analyze`, plus `409` with `version_conflict` when the member records have changed since the report `checked`. Nothing was written, the app checks again.

### POST /api/v1/g/{slug}/register/import/photos

Imports photos from a ZIP file. Each picture is named after the member number (`12.jpg`), folders in the file do not matter. As with a single photo, a smaller version without metadata is stored.

- **Role:** as for `analyze`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data` with `file` (ZIP, at most 1,000 pictures of 15 MB each) and `replace` (`true` replaces existing photos, default `false`).
- **Response `200`:** [`RegisterPhotoImportResult`](modelle.md#registerphotoimportresult). Pictures without a matching number, unreadable files and a full storage are listed in `problems`, the rest is stored.
- **Errors:** `422` for a file that is no ZIP or holds too many pictures, otherwise as for `analyze`. `errors` names `file`.

### POST /api/v1/g/{slug}/register/import/history/analyze

Checks a workbook with the history of the members and reports what `apply` would do (#1376): periods with their end, honours, qualifications, relations, further master data, fees, and bank data. Nothing is changed, the files are not stored. Sheets and columns are described in [Bringing in members from another program](../mitglieder-import.md).

- **Role:** Member with `mitglieder.einrichten` and `mitglieder.bearbeiten`. Fees and bank data also need `mitglieder.beitraege`, without that right their sheets stay out and `notices` says so. **Module:** `mitglieder`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `files` | yes | the workbook (`.xlsx`) or one CSV file per sheet with the name of the sheet. At most 20 files, 100 sheets, 2,000 rows per sheet, and 5,000 in total |
| `options` | no | JSON object with the choices, see below |

Fields of `options` (all optional, unknown ones answer `422`):

| Field | Type | Meaning |
|---|---|---|
| `names` | object[] | `{"kind": …, "source": …, "target": …}`: what a name in the workbook stands for. `target` is `new`, `skip`, or the id from `names[].options`. `kind` as in [`HistoryNameOut`](modelle.md#historynameout); `instrument` and `relation` cannot be created with `new` |
| `fees_from` | date | first day of the fees whose row has none. Without it they stay out |
| `checked` | text | `digest` of the report the user has seen. `apply` answers `409` when it would write something else |

- **Behaviour:**
  - People are found only by their member number. Rows without a matching person, with another name than in Tutti, or with cells that cannot be read are listed in `dropped`.
  - What Tutti says stays. `change` only fills what is empty: start and remark of a period, days and remark of a qualification, empty master data. `same` is there already. Where something differs, `reason` names the fields (`skip`, or `change` when something else is filled). The same workbook a second time therefore changes nothing.
  - A status that means a leaving or a death stays out when something else runs beside it, and the other way round (`skip` with `reason`), and so does a leaving that would end fees. The import never ends anything silently.
  - Unknown names are set to `new`, unknown instruments and relations are open (`target` empty) and stay out until they are assigned.
  - The note of a person and their IBAN are not in the report, of the IBAN only a hint with the last four digits.
- **Response `200`:** [`RegisterHistoryResult`](modelle.md#registerhistoryresult) with `outcome` = `null`.
- **Errors:** `422` for a file that cannot be read, a workbook without a known sheet, a sheet without a required column, too many rows, and wrong `options`, `403` without one of the two permissions, `404` when the module is off or for a non-member, `429` at the “upload” limit.

### POST /api/v1/g/{slug}/register/import/history/apply

Checks the workbook like `analyze` and writes the result in **one transaction**, with new values, honours, and fee kinds. The history of each person gets the entry `imported`. Only one import per club writes at a time.

- **Role, body, behaviour:** as for `history/analyze`. Open names do not prevent the import, their rows stay out.
- **Response `200`:** [`RegisterHistoryResult`](modelle.md#registerhistoryresult), `outcome` states what was written and, in `problems`, what a rule has refused.
- **Errors:** as for `history/analyze`, plus `409` with `version_conflict` when the member records have changed since the report `checked`. Nothing was written.

### GET /api/v1/g/{slug}/register/people

Lists the people of the card index (#711). The card index belongs to the club, all groups of the account with the module on show the same people. Main status, areas and age refer to the day `on`. `has_photo` says whether a photo of the person is available to the caller (#716). `minor` and `guardian_missing` mark minors without a guardian (#716).

**Breaking change (#1275):** `status`, `area`, `function`, `instrument` and `field` end in `_id`.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `q` = search words, each must appear in first name, last name, birth name, member number, city or a contact (case-insensitive, at most 200 characters); `status_id`, `area_id`, `function_id` = only people who have this value (id from `/register/values`) running on the day `on`; `instrument_id` = only people who play this instrument (catalog id); `field_id` and `field_value` = only people whose custom field (id from `/register/fields`) has the value `field_value` (text, number, `YYYY-MM-DD`, `1`/`0` or the name of a choice; `0` also holds for people without a value, at most 500 characters); `on` = day of the filters, default today; `sort` = `number` (default), `name`, `city`, `age` or `status`, a leading `-` reverses; `page` from 1 (default 1, a page that is too large returns the last one); `per_page` = 10, 25 (default), 50 or 100; `unguarded` = `true` shows only minors without a relation of a kind with `guardian` (default `false`); `incomplete` = only people who lack something (#722): `contacts` without any contact value, `mandate` paying by direct debit without a mandate (needs `mitglieder.beitraege`, else `403`), `any` one of both (without that right only the contacts); `former` = `true` also shows people whose running status on the day `on` means `left` or `deceased`, otherwise they are left out (default `false`, #724); when `status` is set, `former` has no effect and the list shows exactly that status. People with the status "Extern" (outside the club, not a member) are in the list like everyone else and can be filtered with `status`.

- **Query:** `q` = search words, each must appear in first name, last name, birth name, member number, city or a contact (case-insensitive, at most 200 characters); `status`, `area`, `function` = only people who have this value (id from `/register/values`) running on the day `on`; `instrument` = only people who play this instrument (catalog id); `field` and `field_value` = only people whose custom field (id from `/register/fields`) has the value `field_value` (text, number, `YYYY-MM-DD`, `1`/`0` or the name of a choice; `0` also holds for people without a value, at most 500 characters); `on` = day of the filters, default today; `sort` = `number` (default), `name`, `city`, `age` or `status`, a leading `-` reverses; `page` from 1 (default 1, beyond the last page `items` is empty); `per_page` = 1 to 200 (default 50); `unguarded` = `true` shows only minors without a relation of a kind with `guardian` (default `false`); `former` = `true` also shows people whose running status on the day `on` means `left` or `deceased`, otherwise they are left out (default `false`, #724); when `status_id` is set, `former` has no effect and the list shows exactly that status. People with the status "Extern" (outside the club, not a member) are in the list like everyone else and can be filtered with `status_id`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`PersonPageOut`](modelle.md#personpageout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, for a non-member, or for a field in `field_id` that does not exist in the club or that the caller may not see (visibility `bearbeiten` without `mitglieder.bearbeiten` or `mitglieder.einrichten`), `422` for an unknown sort key, a page size outside 1 to 200 or an invalid id or date.

### POST /api/v1/g/{slug}/register/people

Creates a person, optionally with contacts and a first status. Without `member_number` the card index assigns the next free number. If a person with the same first and last name (case-insensitive) and the same birth date already exists, the request answers `409` unless `confirm_duplicate` is `true`. Without a birth date nobody counts as a duplicate.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`PersonIn`](modelle.md#personin).
- **Response `201`:** [`RegisterPersonOut`](modelle.md#registerpersonout) of the new person.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or an `initial_status_id` that is no status of this club, `409` for a taken member number or an unconfirmed duplicate (`already_exists` or `possible_duplicate` with `detail.duplicates` = `[{id, member_number, name}]`), `422` without first and last name, for texts that are too long, a birth date in the future, an invalid contact (empty, too long, unknown kind, email without a valid address) or more than 50 contacts. `errors` names the field, for a contact with its place in the list (`contacts.0.value`), for missing first and last names `first_name`. An archived status is `409` with `archived`.

### GET /api/v1/g/{slug}/register/people/{person_id}

Reads the master sheet of a person (with the time that counts for the honours in `active_years`, #712) with contacts, statuses, areas, functions and instruments. `current`, `age` and `main_status` refer to the day `on`.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `on` = day, default today.
- **Response `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout). `memo` is `null` for everyone without `mitglieder.bearbeiten`. `photo` names the photo the caller gets (`null` without one), `fields` the custom fields of the card index with the person's values (#716); fields with visibility `bearbeiten` only appear for `mitglieder.bearbeiten`. `minor` and `guardian_missing` (a minor without a guardian) come from the birth date and the relations; the relations themselves are `GET …/people/{person_id}/relations`.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, for an unknown person or a person of another club (same answer).

### PATCH /api/v1/g/{slug}/register/people/{person_id}

Changes master data, member number or contacts. Fields left out stay, `null` empties a text or date. `contacts` replaces the whole list of contacts (the order of the list is kept), a list left out keeps them unchanged, `[]` empties it.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`PersonPatch`](modelle.md#personpatch).
- **Response `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a foreign or unknown person, `409` for a taken member number, `422` for an empty member number (`null` or longer than 32 characters), missing first and last name, texts that are too long, a birth date in the future or an invalid contact. `errors` names the field as when creating.

### DELETE /api/v1/g/{slug}/register/people/{person_id}

Deletes a person with contacts, periods and instruments. Only the member number stays in the history, no name and no birth data. Since #1152 what other modules hold about the person is cleared with it, see [`GET …/people/{person_id}/erasure`](#get-apiv1gslugregisterpeopleperson_iderasure).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `remove` (text, repeatable, at most 20, new #1152): findings to delete altogether instead of clearing them, by `key`. Possible is `helpers` (the helper card).
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.bearbeiten` and always for a call through the MCP server (AI assistant, #1078), `404` when the module is off or for a foreign or unknown person, `409` (`in_use`) while the person still has something on loan; the text in `message` names number and module and advises entering a resignation instead (status "Ausgetreten"), `422` for an unknown value in `remove`. `errors` names its place (`remove.1`).

### GET /api/v1/g/{slug}/register/people/{person_id}/erasure

Tells what other modules hold about a person and what happens to it when the person is deleted (`DELETE …/people/{person_id}`) or their data are erased (`POST …/privacy/{person_id}/erase`) (#1152). Changes nothing. All groups of the club count, also with the module off.

- **Role:** member with `mitglieder.bearbeiten` or `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `200`:** [`ErasureCheckOut`](modelle.md#erasurecheckout). With `blocked` = `true` the deletion is refused with `409` until the open loans are back or written off. Loans without a link to the card index that have exactly the same name are listed as a hint (`stays` = `true`), they are not changed.
- **Errors:** `401` without a valid token, `403` without either permission, `404` when the module is off, for a non-member or for a foreign or unknown person.

### GET /api/v1/g/{slug}/register/sync

What changed in the card index since the last sync (#726): new and changed people as whole master sheets, plus the deleted people. The basis of the offline view of the card index in the app. Built like [`GET …/committee/sync`](#get-apiv1gslugcommitteesync): cursor, full sync without `since`, deltas with `since`. The card index belongs to the club and the numbers count at the account: every group of the club with the module on delivers the same people.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`. If the module is off in the group, the server answers `404`.
- **Query:** `since` = cursor from the previous answer (left out or empty: full sync), `limit` = people and deletions per page, 1 to 500, default 100.
- **Response `200`:** [`RegisterSyncOut`](modelle.md#registersyncout).
  - **Master sheet:** Each person comes as a whole [`RegisterPersonOut`](modelle.md#registerpersonout) and replaces the stored state entirely, even if only a part (a contact or a status, say) changed. `memo` and `access_link` are always `null`, even with `mitglieder.bearbeiten`: the app keeps neither note nor access link. Custom fields with visibility `bearbeiten` and the photo of a person who has not shared it come only with `mitglieder.bearbeiten`.
  - **Not part of the sync:** bank data, fees, honours, qualifications and relations; they stay available online.
  - **Reference day:** `age`, `minor`, `main_status`, `current` and `active_years` refer to the day of the answer (`on`). The app recalculates them from birth date and periods when needed.
  - **Full sync** (without `since`): all people, ordered by `id`, `full` is true on every page. After the last page (`has_more` false) the app deletes all people that the full sync did not name. The cursor of the last page turns into deltas and covers what changed during the full sync.
  - **Delta** (with `since`): people and deletions in the order of their change. `deleted` names deleted people with `kind` = `person` and `id`.
  - **Rights:** A change of your own rights (role, role permissions, app admin from the sign-in, #1120) invalidates the cursor, and so does a member who joins or leaves the group, a role change of others does not (#1064), because memo, custom fields and photos depend on the rights of the caller. The cursor belongs to the group it was issued in.
- **Errors:** `410` with the code `cursor_expired` when the cursor is unreadable, from the future, older than the state from which the club still knows deletions (90 days), or the members of the group or your own rights changed. The app then makes a full sync without `since`. `422` for a `limit` out of range. `401` without a valid token. `403` without `mitglieder.lesen`: the app then deletes its card index of this club. `404` for a non-member, a foreign account and when the module is off.

### GET /api/v1/g/{slug}/register/upcoming

What is coming up in the card index, the same as "Demnächst" on the start page (#727): birthdays and anniversaries of the next 14 days, honours falling due this year, proofs that end soon and, by right, mandates, open notices and erasures due. The years of an anniversary count as for the honours: only periods with `counts_for_honours`, earlier memberships included, breaks and the time after leaving left out (#1069). Birthdays appear only for people with the consent "Birthday in lists". Nothing is stored.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Parts by right:** `mandates` (SEPA mandates expiring within 60 days) only with `mitglieder.beitraege`, `open_changes` (open notices "Geänderte Daten") only with `mitglieder.bearbeiten`, `erasures_due` (people whose retention period is over) only with `mitglieder.einrichten`. Without the right the part is empty or `0`, without an error. `qualifications` has at most 8 entries.
- **Response `200`:** [`UpcomingOut`](modelle.md#upcomingout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### GET /api/v1/g/{slug}/register/lists/{list_kind}

Builds one of the lists of the board as a table of text (#727), as the page, the CSV and the PDF show it. The people come from the same filters as the member list. Consents and sharing levels decide what appears: birthdays, milestone birthdays and anniversaries (wedding days too) only of people with the consent "Birthday in lists", the phone list only numbers that may be passed on to the club or the association (never "Nur Vorstand"). The years of membership of the anniversaries count as in [`upcoming`](#get-apiv1gslugregisterupcoming) (#1069). No list contains bank data or the memo (`memo`). Nothing is stored.

**Breaking change (#1275):** `status`, `area`, `function` and `instrument` end in `_id`, `first` and `last` are called `starts_on` and `ends_on`.

**Breaking change (#1285):** In the response `first` and `last` are now called `starts_on` and `ends_on` too.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Path:** `list_kind` = `address` (address list), `phone` (phone list), `birthdays` (birthdays), `round_birthdays` (milestone birthdays of a calendar year, #1438: 50, 60, 70, then every fifth year), `anniversaries` (anniversaries), `areas` (members per area) or `report` (association report).
- **Query, all optional:** `q` (search words, at most 200 characters), `status_id`, `area_id`, `function_id`, `instrument_id` (each the id of an entry of the value list), `on` (reference day of the filters, default today), `starts_on` and `ends_on` (period, only for `birthdays` and `anniversaries`), `year` (calendar year 1900 to 2200, only for `round_birthdays`, the year of `on` by default). Without `starts_on`/`ends_on`, `birthdays` covers today up to 90 days later and `anniversaries` the current year; the period ends two years after `starts_on` at the latest, an `ends_on` before `starts_on` is raised to `starts_on`. The list holds at most 1000 people (`report`: all), `note` names a cut.
- **Response `200`:** [`RegisterListOut`](modelle.md#registerlistout), `starts_on` and `ends_on` name the period that applies, for `round_birthdays` 1 January and 31 December.
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` for an unknown kind, when the module is off or for a non-member, `422` for an invalid date or id, or for a period of `birthdays` or `anniversaries` that does not begin in the years 1900 to 2200, or for a `year` outside them. `errors` names the parameter the period came from: `starts_on` or `year`, without them `on`.

### GET /api/v1/g/{slug}/register/own-lists

Lists the lists the club put together itself (#1439), by name. They belong to the club, every group of the account with the module shows the same ones. A list only remembers columns, filters, order and paper, never people.

When a value a list filters by is deleted, its name stays in the list: `missing` names it and `shows_nobody` is `true` until somebody changes the filter. Without the filter the list would show people it was never meant for. The same holds for a custom field the member may not see, and for the filter for missing mandates without `mitglieder.beitraege`. A column whose field is missing is only left out.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`OwnListOut`](modelle.md#ownlistout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### POST /api/v1/g/{slug}/register/own-lists

Creates a list. Only name and columns are needed. Bank data and the memo (`memo`) are no columns.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`OwnListIn`](modelle.md#ownlistin).
- **Response `201`:** [`OwnListOut`](modelle.md#ownlistout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.bearbeiten` and for `incomplete` = `any` or `mandate` without `mitglieder.beitraege`, `404` when the module is off or for a non-member, `409` for a name already used (`already_exists`, ignoring case) or at 100 lists (`limit_reached`), `422` for input that does not fit. `errors` names the field, for a column its place (`columns.1.label`).

### GET /api/v1/g/{slug}/register/own-lists/{own_list_id}

Reads a list without its people.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** [`OwnListOut`](modelle.md#ownlistout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` for a list of another club, when the module is off or for a non-member.

### GET /api/v1/g/{slug}/register/own-lists/{own_list_id}/table

Fills a list with the people of today, as a table of text like the page, the CSV and the PDF. Contacts only appear when they may be passed on to the club or the association, date of birth and age only with the consent "Birthday in lists". Ordered by `age` or `birthday`, people without the consent come last. `age_from` and `age_to` pick from everybody, `birth_month` only from people with the consent. The list holds at most 1000 people, `note` names a cut.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** [`OwnListTableOut`](modelle.md#ownlisttableout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` for a list of another club, when the module is off or for a non-member.

### PATCH /api/v1/g/{slug}/register/own-lists/{own_list_id}

Changes a list. What is left out stays, also a filter whose value is gone. `null` takes a filter away, `columns` replaces all columns.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`OwnListPatch`](modelle.md#ownlistpatch).
- **Response `200`:** [`OwnListOut`](modelle.md#ownlistout).
- **Errors:** as when creating, also `404` for a list of another club.

### POST /api/v1/g/{slug}/register/own-lists/{own_list_id}/copy

Copies a list as `Kopie von <name>` (`Copy of <name>` in English) to change it into another one. A number follows when that name is taken. Columns whose field is gone are left out.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `201`:** [`OwnListOut`](modelle.md#ownlistout) of the copy.
- **Errors:** `401` without a valid token, `403` without `mitglieder.bearbeiten`, `404` for a list of another club, when the module is off or for a non-member, `409` at 100 lists (`limit_reached`), `422` when no column is left.

### DELETE /api/v1/g/{slug}/register/own-lists/{own_list_id}

Deletes a list. Its people stay.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`** without content.
- **Errors:** `401` without a valid token, `403` without `mitglieder.bearbeiten`, `404` for a list of another club, when the module is off or for a non-member.

### GET /api/v1/g/{slug}/register/privacy

Returns what the page "Datenschutz" shows (#724): the retention periods of the club and the people whose period is over. `left_on_unknown` also names the people whose leaving date is unknown (#1256): no period runs for them, they are never in `due` until the date is entered, an estimated one if need be ([`PATCH …/people/{person_id}/{period_kind}/{period_id}`](#patch-apiv1gslugregisterpeopleperson_idperiod_kindperiod_id)). The deceased without a known date are only there when `deceased_months` is set. Whoever is a member again or was erased already is left out. Nothing is erased.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `200`:** [`PrivacyOut`](modelle.md#privacyout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.einrichten`, `404` when the module is off or for a non-member.

### PUT /api/v1/g/{slug}/register/privacy

Saves the retention periods of the club (#960), the same values as the form "Datenschutz". All three values are replaced; a left-out `deceased_months` means "never", a left-out `keep_chronicle` means `true` (#1071).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`RetentionIn`](modelle.md#retentionin).
- **Response `200`:** [`RetentionOut`](modelle.md#retentionout) with the stored values.
- **Errors:** `401` without a valid token, `403` without `mitglieder.einrichten`, `404` when the module is off or for a non-member, `422` for a number outside its range (`left_months` 1 to 240, `deceased_months` 1 to 600).

### POST /api/v1/g/{slug}/register/privacy/{person_id}/erase

Erases the personal data of a person whose retention period is over (#960), like "Erase data" on the page "Datenschutz". It cannot be undone: contacts, bank data, consents, qualifications with proofs, the photo and the link to the login are removed, if `keep_chronicle` is `false`, the whole person. Who is due is listed in `due` of `GET …/register/privacy`. Whoever gets new data afterwards is due there again: at once when the period since leaving is already over, otherwise after the next leaving (#1067). What other modules hold about the person is cleared as well, see [`GET …/people/{person_id}/erasure`](#get-apiv1gslugregisterpeopleperson_iderasure) (#1152).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Query:** `remove` (text, repeatable, at most 20, new #1152) as for `DELETE …/register/people/{person_id}`.
- **Response `204`** without content.
- **Errors:** `401` without a valid token, `403` without `mitglieder.einrichten` and always for a call through the MCP server (AI assistant, #1078), `404` for a foreign or unknown person, when the module is off or for a non-member, `409` when the period of the person is not over or they still have something on loan (`in_use`), `422` for an unknown value in `remove`. `errors` names its place (`remove.1`).

### GET /api/v1/g/{slug}/register/bank-log

Returns a page of the log "Zugriffe auf Bankdaten" (#928): who viewed, changed, deleted or disclosed bank data, newest entries first. The log holds no bank value.

- **Role:** member with `mitglieder.protokoll`. **Module:** `mitglieder`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`BankLogOut`](modelle.md#banklogout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.protokoll`, `404` when the module is off or for a non-member, `422` for a `page` outside 1 to 100000.

### GET /api/v1/g/{slug}/register/lineup

Counts how many people play which instrument on a day (lineup of the club). People with a running entry for the instrument count.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `on` (ISO date, optional, default today).
- **Response `200`:** [`LineupOut`](modelle.md#lineupout), one row per instrument with a running entry.
- **Errors:** `401` without a valid token, `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member, `422` for an invalid date.

### GET /api/v1/g/{slug}/register/people/{person_id}/events

Returns the history of a person, newest entries first, with the events of every group of the club. For `updated`, `data` holds `[old, new]` per changed field. Protected fields (such as date of birth, contacts, notes and bank data) only say `["", "geändert"]`, and so do the fees (`fees`) without `mitglieder.beitraege`. The page “History” hides the same.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Errors:** `401` without a valid token, `403` without `mitglieder.bearbeiten`, `404` for a foreign or unknown person, when the module is off or for a non-member, `422` for an invalid `page`.

### POST /api/v1/g/{slug}/register/people/{person_id}/events

Adds a correction to the history of a person (#960), like the form "Korrektur" on the sheet. Earlier entries stay unchanged.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Response `201`:** [`EventOut`](modelle.md#eventout), the new entry.
- **Errors:** `401` without a valid token, `403` without `mitglieder.bearbeiten`, `404` for a foreign or unknown person, when the module is off or for a non-member, `422` for a blank note.

### POST /api/v1/g/{slug}/register/people/{person_id}/access-link

Creates a personal access link for a person (#713) and revokes their open one. The person opens `/register/link/<token>`, signs in and confirms who they are; their login is then linked to the person and joins the groups of their areas. The link works once and for 14 days. The token appears only in this answer, Tutti stores only its hash.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `201`:** [`AccessLinkOut`](modelle.md#accesslinkout) with the absolute address (`BASE_URL` plus path) and the expiry.
- **Errors:** `403` without `mitglieder.bearbeiten`, always for a call through the MCP server (AI assistant, #1078), and when a running or future function of the person gives a role and you lack `gruppe.rollen` in its group (an app admin whom Tutti knows only from the token and not from a sign-in in the browser needs that right from a role, because the link would be refused when it is used otherwise, #1263), `404` when the module is off or for a foreign or unknown person, `409` when the person is linked to a login already.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/access-link

Revokes the open access link of a person. Without an open link nothing changes and the answer stays the same.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a foreign or unknown person.

### GET /api/v1/g/{slug}/register/users

Lists the logins a person of the club may be linked to (#713), 50 at most, sorted by name: users without a record in this club, no service accounts, only those without a group or from a group of this club. Suggestions only, never automatic.

**Breaking change (2026-12-23, #1125):** If the installation has several accounts (several clubs), only an app admin sees users without a group, otherwise `PUT …/user` answers them with `404`. The access link is there for them (`POST …/access-link`).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `q` = part of the name (at most 100 characters; the e-mail address is never searched), empty for all.
- **Response `200`:** list of [`UserCandidateOut`](modelle.md#usercandidateout), without e-mail address.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off.

### PUT /api/v1/g/{slug}/register/people/{person_id}/user

Links a login from the candidate list to the person. The login becomes a member (default role) of the groups whose area the person has running; the link appears in the history of the person and the audit log of the group.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`UserLinkIn`](modelle.md#userlinkin).
- **Response `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout) with `linked_user`.
- **Errors:** `403` without `mitglieder.bearbeiten` and when a running or future function of the person gives a role and you lack `gruppe.rollen` in its group (an AI assistant always gets it then), also for your own login when bank data are stored for the person and you hold `mitglieder.beitraege` in no group of the club (#1240), `404` when the module is off, for a foreign or unknown person or a login that is not a candidate (also one of another club), `409` when the person or the login is linked already (the text names nobody), `422` for a service account. `errors` names `user_id` when it is about the login.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/user

Cuts the link. The memberships the member administration created end; the ones made by hand stay. Loans and helper cards of the login go on counting as those of the person in the information file and when their data are erased, except with `wrong_link` (#1152).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `wrong_link` (optional, default `false`): the login never was this person.
- **Response `200`:** [`RegisterPersonOut`](modelle.md#registerpersonout) without a login.
- **Errors:** `403` without `mitglieder.bearbeiten` and for an AI assistant when a running or future function of the person gives a role, `404` when the module is off or for a foreign or unknown person, `409` when the person has no login.

### GET /api/v1/g/{slug}/register/admissions

Lists who has signed in and is not in the group yet (#1375), by name. These are the same users as in `GET …/members/candidates`, here also with the person of the card index the login is linked to already. If the installation has several accounts (several clubs), somebody who waits without a group only appears for app admins or with their exact address in `email` (#1125).

- **Role:** member with `gruppe.verwalten` and `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `email` = only the user with exactly this address (at most 254 characters).
- **Response `200`:** list of [`AdmissionCandidateOut`](modelle.md#admissioncandidateout).
- **Errors:** `403` without one of the permissions and always for a call through the MCP server (AI assistant), `404` when the module is off.

### POST /api/v1/g/{slug}/register/admissions

Takes a signed-in person into the group in one step (#1375): pick a person of the card index (`person_id`) or create one (`person`), area from today, link the login, on request a function from today and further roles. When one part fails, nothing is saved. The membership follows from the area as always (#713). A function with a role gives that role while it runs, the roles in `role_ids` stay until somebody takes them away. Nobody is ever linked by name or address: when the login is linked to nobody yet, the request has to name the person. When the area or the function runs already, its period stays as it is.

- **Role:** member with `gruppe.verwalten` and `mitglieder.bearbeiten`; `role_ids` and a function with a role need `gruppe.rollen` in the group of the role. **Module:** `mitglieder`.
- **Body:** [`AdmissionIn`](modelle.md#admissionin).
- **Response `201`:** [`AdmissionOut`](modelle.md#admissionout).
- **Errors:** `403` without one of the permissions, always for a call through the MCP server, for a role or a function with a role you may not give, and for your own login when bank data are stored for the person and you hold `mitglieder.beitraege` in no group of the club, `404` when the module is off and for a user, person, area, function or role that does not exist or belongs to another club, `409` with `already_exists` for a member of the group and a login that is linked to another person, `409` for a person with another login or a member number that is taken, `409` with `possible_duplicate` when the card index already has the name and no other birth date speaks against it (`person.confirm_duplicate: true` creates anyway), `409` with `archived` for an archived value, `409` with `limit_reached` at the member limit, `422` without a person, with `person_id` and `person` at once, for wrong input, an area that does not lead into this group and a group without an area. `errors` names the field, for a new person with `person.` in front.

### POST /api/v1/g/{slug}/register/people/bulk-periods

Gives many people a status or area (`assign`) or ends it for them (`end`) (#712). The result names for each person `ok` or the reason why it was skipped: people of other clubs and unknown ids show up with the same reason ("Person not found"), and so does someone who holds the value on the day already (`assign`) or for whom it does not run on that day or ends already (`end`). For a leaving people who are entered again after it are skipped too (#1049). With `dry_run` the request changes nothing and only shows what would happen. A status with the meaning `left` or `deceased` also ends the running fee assignments of the person and those the person pays for others on the day before, yesterday at the earliest; what was to begin after today and after the leaving is deleted. `ended_fees` names them per person, in the dry run too (#1224). Without `mitglieder.beitraege` the list stays empty, `ended_fee_count` tells the number.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`BulkPeriodsIn`](modelle.md#bulkperiodsin).
- **Response `200`:** [`BulkPeriodsOut`](modelle.md#bulkperiodsout).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a value of another club, `409` with `archived` for an archived value (`assign`), `422` for more than 500 people or a history other than `status` and `areas`.

### POST /api/v1/g/{slug}/register/people/{person_id}/{period_kind}

Adds a period to a person (#712). `period_kind` is `status`, `areas`, `functions` or `instruments`. For the first three the body names `value_id` (an entry of the value list of the right kind, not archived), for `instruments` `instrument_id` or `instrument_name` (name in the catalog, ignoring case). `valid_from: null` means that nobody knows the start (#722): the period holds from the beginning but does not count for the honours (`active_years.incomplete` in the response). Left out it is today, for an instrument unknown. When the period overlaps another one of the same value it is saved anyway and the response names the overlap in `warnings`. The change is written to the history of the person with the name of the value and the days, a remark only as "changed". A status with the meaning `left` or `deceased` also ends the running fee assignments of the person and those the person pays for others on the day before, yesterday at the earliest; what was to begin after today and after the leaving is deleted. `ended_fees` names them (#1224). Without `mitglieder.beitraege` the list stays empty, `ended_fee_count` tells the number.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `dry_run` (Boolean, default `false`): `true` answers what would happen and saves nothing.
- **Body:** [`PeriodIn`](modelle.md#periodin).
- **Response `201`:** [`PeriodResultOut`](modelle.md#periodresultout).
- **Errors:** `403` without `mitglieder.bearbeiten` and for a function that gives a role and does not end before today, without `gruppe.rollen` in its group (an AI assistant always gets it then), `404` when the module is off, for a foreign or unknown person, a value of another club or kind or an unknown instrument, `409` for a leaving (a status with the meaning `left` or `deceased`) from whose day on another status, an area or a function began already, or that is over while such an entry runs on (#1049, the text names the entry and the days that fit), `409` for a leaving without a day while a status, an area or a function still runs or is planned, `409` with `archived` for an archived value, `422` without a value, for an end before the start, a rank outside 1 to 99 or a remark that is too long.

### POST /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/switch

Switches to a new value (#712): the running period ends the day before `on`, the new one starts on `on` (default today), so there is neither a gap nor an overlap. When no period runs on the cut-off day the switch only adds the new one (`ended` is `null`). When several run, `period_id` names the one that ends. An instrument keeps the rank of the ended one when `rank` is missing.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `dry_run` (Boolean, default `false`): `true` answers what would happen and saves nothing.
- **Body:** [`SwitchIn`](modelle.md#switchin).
- **Response `201`:** [`PeriodResultOut`](modelle.md#periodresultout) with the new period in `period`, the ended one in `ended` and, for a leaving, the ended fees in `ended_fees`.
- **Errors:** as `POST …/{period_kind}`, plus `404` for an unknown `period_id` and `422` when several periods run and none is named, the named one does not run on the cut-off day or the running one only starts on the cut-off day (use `PATCH` or a later day then). `409` with `already_done` when it already has the new value. A refusal changes nothing.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/{period_id}

Changes a period. Fields left out stay, `valid_to: null` reopens the period, `valid_from: null` makes the start unknown. A changed value must not be archived. An overlap is reported as a warning in the response here too. When the status becomes a leaving or the days of one change, the fees end as when adding one (`ended_fees`). What was assigned after the former day of the leaving stays untouched, unless it begins only after the former `valid_to`. When `left` turns into `deceased` or the other way round, that counts as a new leaving, and fees assigned later end, too. Fees that ended with the leaving already stay ended, `kept_ended_fee_count` tells their number.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `dry_run` (Boolean, default `false`): `true` answers what would happen and saves nothing.
- **Body:** [`PeriodPatch`](modelle.md#periodpatch).
- **Response `200`:** [`PeriodResultOut`](modelle.md#periodresultout).
- **Errors:** `403` without `mitglieder.bearbeiten` and for a function that gives a role and does not end before today, without `gruppe.rollen` in its group when it then runs longer or is newly given; ending and shortening works with `mitglieder.bearbeiten` (an AI assistant always gets it for such a function), `404` when the module is off or for a foreign or unknown person or a period that does not belong to this person and history, `409` for a leaving (a status with the meaning `left` or `deceased`) from whose day on another status, an area or a function began already, or that is over while such an entry runs on (#1049, the text names the entry and the days that fit), `422` for an end before the start, a missing start (not for instruments) or a rank outside 1 to 99. An archived new value is `409` with `archived`.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/{period_kind}/{period_id}

Deletes a period. To end a status or area it is better to set its end (`PATCH`) or to switch. Fees that ended with a leaving stay ended when it is deleted; the sheet of the person tells their number before, in `ended_fee_count` of the status (#1224).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.bearbeiten` and for an AI assistant with a function that gives a role and does not end before today, `404` when the module is off or for a foreign or unknown person or an unknown period.

### GET /api/v1/g/{slug}/register/people/{person_id}/relations

Lists the relations of a person (#716), for example "Child: Lena Muster" on the sheet of the parent and "Parent: Anna Muster" on the sheet of the child. Every relation is stored once ("A is `<name>` of B") and appears on both sheets, with the label that fits each side (`label`: the name of the kind or its `reverse_name`). The kinds are the value list `relation` (`/register/values?kind=relation`).

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`RelationOut`](modelle.md#relationout) in the order of the sheet.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off and for an unknown person or one of another club.

### POST /api/v1/g/{slug}/register/people/{person_id}/relations

Adds a relation to the sheet of the person, to a person of the club (`other_id`) or to a new person created in the same step (`new_person`). A new person gets the status "Extern": they are outside the club (for example a parent of a child who plays, or an account holder), do not count as a member, and can be created with a phone number or address as a contact. `label` says what the other person is called on this sheet: `name` (default) calls them by the name of the kind, the other one is then person A of the kind; `reverse` calls them by the `reverse_name`, this person is then person A. A kind without `reverse_name` reads the same on both sides ("Siblings"). If the kind is `guardian`, person A is guardian of person B: as long as B is a minor without a login of their own, A keeps B's data up to date under `…/register/me/people/{id}`. The history of both people notes the relation (only the fact).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`RelationIn`](modelle.md#relationin).
- **Response `201`:** [`RelationOut`](modelle.md#relationout) as the sheet of this person shows it.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off and for a person or relation kind of another club or an unknown one, `409` if the relation exists already (for a kind without a reverse name also in the opposite direction), `422` for the same person on both sides, a missing name or an invalid contact of the new person (`errors` names the field inside `new_person`), and when neither or both of `other_id` and `new_person` are given. An archived kind is `409` with `archived`, more than 100 relations per person `409` with `limit_reached`. `errors` names `other_id` when the relation exists already and `kind_id` for an archived kind.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/relations/{relation_id}

Removes a relation from both sheets. The other person stays in the card index, also one with the status "Extern".

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off, for an unknown person or one of another club, and for a relation that is not one of this person.

### GET /api/v1/g/{slug}/register/me

Reads the own master sheet, "My data" (#715): the entry of the card index that is linked to the account of the token (#713), without the memo (`memo`). It comes with the contacts and their ids (for the routes below), the four consents with their dates and your own bank data (`bank`, #1240): payment method, account holder, SEPA mandate and the IBAN only shortened (`DE•• •••• 3000`). Without stored bank data `bank` is `null`, and always for a minor (a person without a date of birth counts as an adult). The call is not in the access log, which only records who looks at the bank data of others. A missing `DATA_ENCRYPTION_KEY` does not change the answer. A member never sees anybody else's entry.

- **Role:** member with `mitglieder.selbst` (standard role "Member", without `mitglieder.lesen`). **Module:** `mitglieder`.
- **Response `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off and when the account is linked to no entry of the club (also for an app admin without an entry and for service accounts).

### PATCH /api/v1/g/{slug}/register/me

Changes the own address and the own consents. Fields left out stay, `null` empties a text. The change applies at once, the history of the person only names the field ("Address", "Consent photo on the website" …), and the membership secretary gets a notice under "Changed data", also without values. A member cannot change name, birth data, periods, status, functions, memo or bank data: the body refuses every other field with `422`.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`OwnPatch`](modelle.md#ownpatch).
- **Response `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off or without a linked entry, `422` for a field a member may not change or a text that is too long.

### POST /api/v1/g/{slug}/register/me/contacts

Adds a contact to the own entry, with its sharing level (`sharing`). The membership secretary gets a notice "Contact" (and "Sharing" for a level above `intern`).

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`ContactIn`](modelle.md#contactin).
- **Response `201`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off or without a linked entry, `422` for an invalid contact (empty, too long, unknown kind, email without a valid address) or more than 50 contacts.

### PATCH /api/v1/g/{slug}/register/me/contacts/{own_contact_id}

Changes an own contact, for example its sharing level. Fields left out stay. A change of the value, kind, scope or remark makes a notice "Contact", a change of the level a notice "Sharing".

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`OwnContactPatch`](modelle.md#owncontactpatch).
- **Response `200`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off, without a linked entry and for a contact that does not belong to the own entry (same answer as for an unknown one), `422` for an invalid contact or an unknown field.

### DELETE /api/v1/g/{slug}/register/me/contacts/{own_contact_id}

Deletes an own contact. The membership secretary gets a notice "Contact".

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off, without a linked entry and for a foreign or unknown contact.

### GET /api/v1/g/{slug}/register/me/photo

Downloads your own picture (#716): the photo of the card index, else the profile picture of the linked login. The answer is the picture itself, not JSON. Members always see their own photo, also without the consent "Photo in Tutti".

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Request header:** `If-None-Match` with the `ETag` of an earlier answer (optional).
- **Response `200`:** the picture as `image/png`, `image/jpeg` or `image/webp` with `ETag`. If the caller already has the picture (`If-None-Match`), the server responds `304` without content. `photo.version` in [`OwnRegisterOut`](modelle.md#ownregisterout) changes with every new picture.
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off, without a linked record and without a picture.

### POST /api/v1/g/{slug}/register/me/photo

Uploads your own photo and replaces the previous one. The keeper of the member records gets a notice "Photo" under "Changed data" (#715).

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data` with the field `file` (file): PNG, JPEG or WebP, at most 1 MB. The server checks the content, not the name, and shrinks the picture to at most 256 pixels.
- **Response `201`:** [`PhotoOut`](modelle.md#photoout).
- **Errors:**
  - `403` without `mitglieder.selbst`.
  - `404` when the module is off or without a linked record.
  - `409` with error code `quota_exceeded` if the account's storage is full.
  - `422` for an empty, damaged or disallowed file (other format, too large).
  - `429` above the "upload" limit (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/me/photo

Removes your own photo from the card index. The profile picture of the login applies again afterwards. The keeper of the member records gets a notice "Photo".

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off, without a linked record and without an own photo in the card index.

### GET /api/v1/g/{slug}/register/me/people

Lists the entries the caller keeps up to date themselves (#716): their own and the minor children without a login of their own of whom they are guardian (a relation of a kind with `guardian`, person A is the caller). The sheet of a child is `GET …/register/me/people/{person_id}`.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `200`:** list of [`MaintainedOut`](modelle.md#maintainedout), the own entry first, then the children by name.
- **Errors:** `403` without `mitglieder.selbst`, `404` when the module is off or without a linked record.

### GET /api/v1/g/{slug}/register/me/people/{person_id}

Reads the master sheet of the child. Like `GET …/register/me` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in. `bank` is always `null` here, even when bank data are stored for the child: the account usually belongs to one parent, but two may open the sheet (#1240).

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### PATCH /api/v1/g/{slug}/register/me/people/{person_id}

Changes address and consents of the child. Like `PATCH …/register/me` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`OwnPatch`](modelle.md#ownpatch).
- **Response `200`:** [`OwnRegisterOut`](modelle.md#ownregisterout).
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### POST /api/v1/g/{slug}/register/me/people/{person_id}/contacts

Adds a contact to the child. Like `POST …/register/me/contacts` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`ContactIn`](modelle.md#contactin).
- **Response `201`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### PATCH /api/v1/g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}

Changes a contact of the child. Like `PATCH …/register/me/contacts/{own_contact_id}` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Body:** [`OwnContactPatch`](modelle.md#owncontactpatch).
- **Response `200`:** [`OwnContactOut`](modelle.md#owncontactout).
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### DELETE /api/v1/g/{slug}/register/me/people/{person_id}/contacts/{own_contact_id}

Deletes a contact of the child. Like `DELETE …/register/me/contacts/{own_contact_id}` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### GET /api/v1/g/{slug}/register/me/people/{person_id}/photo

Downloads the picture of the child (an image, not JSON; `ETag` and `If-None-Match` as at `/me/photo`). Like `GET …/register/me/photo` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `200`:** the picture.
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### POST /api/v1/g/{slug}/register/me/people/{person_id}/photo

Uploads the photo of the child (`multipart/form-data`, field `file`, PNG, JPEG or WebP, at most 1 MB; `409` with `quota_exceeded`, `422`, `429` as at `/me/photo`). Like `POST …/register/me/photo` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `201`:** [`PhotoOut`](modelle.md#photoout).
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### DELETE /api/v1/g/{slug}/register/me/people/{person_id}/photo

Removes the photo of the child. Like `DELETE …/register/me/photo` (same role, body, response, errors and notices "Changed data" for the keeper of the member records), but for a minor child without a login of their own of whom the caller is guardian (a relation of a kind with `guardian`, see `GET …/register/me/people`). For anybody else (adults, a child with no relation to the caller, an unknown or foreign id) the route answers `404`, even before the body is checked. The access ends by itself when the child turns 18 or logs in.

- **Role:** member with `mitglieder.selbst`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** In addition to the errors of the route below `/me`: `404` for every person the caller does not maintain.

### PUT /api/v1/g/{slug}/register/people/{person_id}/consents

Sets consents of a person, for example after a consent on paper (#715). The change is in the history of the person with the date and the name of the membership secretary; there is no notice "Changed data" for it. Consents left out stay, a value that holds already changes nothing. The consents are read with the master sheet.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`ConsentChanges`](modelle.md#consentchanges).
- **Response `200`:** list of [`ConsentOut`](modelle.md#consentout), all four consents after the change.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a foreign or unknown person, `422` for an unknown field.

### PUT /api/v1/g/{slug}/register/people/{person_id}/fields

Sets the values of the custom fields of a person (#716). All values are checked before one is stored. Fields left out stay, `null` or empty text removes a value. A number may be sent as number or text, a yes/no as bool, `1`/`0` or `ja`/`nein`.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`FieldValuesIn`](modelle.md#fieldvaluesin).
- **Response `200`:** list of [`FieldValueOut`](modelle.md#fieldvalueout), all fields of the club with the person's values after the change.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off, for a person of another club or an unknown one, or for a field of another club, `422` for a value that does not fit the kind of its field (no number, no date, a year that cannot be meant, not an option, too long). `detail.errors` names the field as `values.<field_id>`.

### GET /api/v1/g/{slug}/register/people/{person_id}/photo

Downloads the picture of a person (#716). The answer is the picture itself, not JSON. Others get the photo of the card index only with the consent "Photo in Tutti" (`photo_tutti`); members with `mitglieder.bearbeiten` always get it. If the person has no photo of their own, the profile picture of the linked login applies. `PersonRowOut.has_photo` and `RegisterPersonOut.photo` show whether a picture is available to the caller.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Request header:** `If-None-Match` with the `ETag` of an earlier answer (optional).
- **Response `200`:** the picture as `image/png`, `image/jpeg` or `image/webp` with `ETag`. If the caller already has the picture (`If-None-Match`), the server responds `304` without content.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, for a person of another club or an unknown one, without a picture, and for a photo the caller may not see (same answer as without a picture).

### POST /api/v1/g/{slug}/register/people/{person_id}/photo

Uploads the photo of a person and replaces the previous one.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data` with the field `file` (file): PNG, JPEG or WebP, at most 1 MB. The server checks the content, not the name, and shrinks the picture to at most 256 pixels.
- **Response `201`:** [`PhotoOut`](modelle.md#photoout).
- **Errors:**
  - `403` without `mitglieder.bearbeiten`.
  - `404` when the module is off or for a person of another club or an unknown one.
  - `409` with error code `quota_exceeded` if the account's storage is full.
  - `422` for an empty, damaged or disallowed file (other format, too large).
  - `429` above the "upload" limit (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/photo

Removes the photo of a person from the card index. The profile picture of the login stays.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off, for a person of another club or an unknown one, and without an own photo in the card index.

### GET /api/v1/g/{slug}/register/honour-catalog

Lists the honour catalogue of the club (#717) in its order, archived honours included. The catalogue belongs to the club, every group of the account with the module shows the same. `usage` counts the people who hold the honour (planned or awarded).

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`HonourOut`](modelle.md#honourout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### POST /api/v1/g/{slug}/register/honour-catalog

Adds an honour at the end of the catalogue. The rule is the basis (`basis`) and the years (`years`): `active_years` counts the status periods that count for honours, `member_years` all status periods of a member, `function_years` the periods of the functions of `office_value_ids` together (#1454; `function_value_id` names a single one, any function counts when left out), `supporting_years` the years as a supporting or honorary member, `total_years` active and supporting years together (with at least `min_active_years` active ones), `conditions` asks for one of up to five conditions (`conditions`, #1441), `none` is an honour without a rule that never falls due. A condition names years of membership and, if wanted, years in office, counted in the functions of `office_value_ids`; `years` and `max_years_after_end` stay empty then. `grants_honorary` marks the honorary membership. `max_years_after_end` sets a limit after the end of the counted time. With `own_club_only` statuses that stand for the time in another club (`other_club` of the value lists, #1440) do not count. When an honour falls due is described at [`GET …/honours/due`](#get-apiv1gslugregisterhonoursdue).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`HonourIn`](modelle.md#honourin).
- **Response `201`:** [`HonourOut`](modelle.md#honourout).
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off, `409` when the name is already used in the club (ignoring case), `422` for an empty or too long name, years without a rule, a rule without years, a function or a minimum of active years with another basis, a limit without a rule, `own_club_only` with `none` or `function_years`, conditions with another basis than `conditions`, `office_value_ids` with another one than `function_years` and `conditions`, a `function_value_id` that does not go with `office_value_ids`, no or more than five conditions, years in office without a chosen function, a function named twice or a value that is no function of the club (`errors` names the place, for example `conditions.1.office_years`), `409` with `limit_reached` when the catalogue is full.

### POST /api/v1/g/{slug}/register/honour-catalog/defaults

Adds the usual steps: the association pin in bronze (10 active years), silver (20), gold (30), gold with diamond (40) and platin (50) and the club pin for 25 and 40 years of membership, under neutral names. Names that exist already (ignoring case) are skipped, a second call creates nothing.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `201`:** list of [`HonourOut`](modelle.md#honourout), only the new ones, empty when all were there.
- **Errors:** `403`, `404` when the module is off, `409` with `limit_reached` when the catalogue would be full.

### PUT /api/v1/g/{slug}/register/honour-catalog/order

Sets the order of the catalogue. The honours named come first in this order, those not named follow in their old order.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`HonourOrder`](modelle.md#honourorder).
- **Response `200`:** the whole catalogue as [`HonourOut`](modelle.md#honourout) in the new order.
- **Errors:** `403`, `404` when the module is off or for an id that is no honour of the club, `422` for an id named twice. `errors` names the place in the list (`ids.1`).

### PATCH /api/v1/g/{slug}/register/honour-catalog/{honour_id}

Changes an honour of the catalogue, also archives it with `archived`. Fields left out stay. People who hold the honour keep it. With a new basis the parts that do not go with it are dropped: with `none` and `conditions` the years and the limit, with any other than `conditions` the conditions, with every change the functions, with any other than `total_years` the minimum of active years. With `function_years`, `office_value_ids` or a `function_value_id` replaces the whole choice; `function_value_id: null` alone leaves a choice of several functions (#1454).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`HonourPatch`](modelle.md#honourpatch).
- **Response `200`:** [`HonourOut`](modelle.md#honourout).
- **Errors:** `403`, `404` when the module is off or for an honour of another club, `409` for a name already used, `422` for invalid input (see `POST`).

### DELETE /api/v1/g/{slug}/register/honour-catalog/{honour_id}

Deletes an honour nobody holds. Archive it otherwise.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off or for an honour of another club, `409` with the number of uses in `message` while people hold the honour.

### GET /api/v1/g/{slug}/register/honour-settings

Reads the rules of the club that stand above the single honour (#1440, #1442). Both are off until the club turns them on.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** [`HonourSettingsOut`](modelle.md#honoursettingsout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### PATCH /api/v1/g/{slug}/register/honour-settings

Changes the rules of the club. Awarded and planned honours stay, only the ones falling due are computed anew.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`HonourSettingsPatch`](modelle.md#honoursettingspatch).
- **Response `200`:** [`HonourSettingsOut`](modelle.md#honoursettingsout), what is stored.
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off or for a non-member, `422` for an unknown field or `null`.

### GET /api/v1/g/{slug}/register/people/{person_id}/honours

Lists the honours of a person (#717): the awarded ones first, the most recent on top, then the planned ones.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`PersonHonourOut`](modelle.md#personhonourout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a person of another club or an unknown one.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours

Enters an honour of the catalogue for a person, planned for a year (`planned`, `year` required) or awarded on a day (`awarded`, `awarded_on` required, not in the future). The change appears in the history of the person (honour and time, nothing more).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`PersonHonourIn`](modelle.md#personhonourin).
- **Response `201`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a person or honour of another club, `409` when the person holds the honour already or it is archived, `422` for a missing year or date, a date in the future or texts that are too long.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}

Changes an honour of a person, also from planned to awarded (with a date) and back. When planned again the date is dropped and the year stays. The honour itself cannot be swapped, delete the entry and enter a new one.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`PersonHonourPatch`](modelle.md#personhonourpatch).
- **Response `200`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Errors:** `403`, `404` when the module is off or for a person of another club, an unknown one or an unknown entry, `422` for a missing year or date.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}

Removes an honour of a person with its certificate. The storage of the account gets the bytes back.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off or for a person of another club, an unknown one or an unknown entry.

### GET /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Downloads the certificate of an honour (#717). The answer is the file itself, not JSON, as a download with its name.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** the file as `application/pdf` or `image/jpeg`, `image/png`, `image/webp`.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, for a person of another club or an unknown one or entry, and without a stored certificate.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Uploads the certificate of an honour and replaces the previous one. The file lies in the file store below the folder of the person and counts in the storage of the account.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data` with the field `file` (file): a PDF or a picture (JPEG, PNG, WebP, HEIC), at most 10 MB. The server checks the content, not the name; pictures are turned upright and written again without metadata.
- **Response `201`:** [`PersonHonourOut`](modelle.md#personhonourout).
- **Errors:**
  - `403` without `mitglieder.bearbeiten`.
  - `404` when the module is off or for a person of another club, an unknown one or an unknown entry.
  - `409` with error code `quota_exceeded` when the storage of the account is full.
  - `422` for an empty, damaged, too large or not allowed file.
  - `429` over the "upload" limit (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/certificate

Removes the certificate of an honour, the honour stays.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off, for a person of another club or an unknown one or entry, and without a stored certificate.

### GET /api/v1/g/{slug}/register/honours/honorary

Lists who still lacks the status "honorary member" (#1441): members who have an honour with `grants_honorary`, planned or awarded, and never had a status with the meaning `honorary` in the own club. Tutti never enters the status by itself, `POST …/honorary-status` does after the decision.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** [`HonoraryListOut`](modelle.md#honorarylistout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a non-member.

### POST /api/v1/g/{slug}/register/people/{person_id}/honours/{honour_entry_id}/honorary-status

Makes a person an honorary member (#1441): the status begins on the day `on`, the statuses in `end_period_ids` end the day before. Without `end_period_ids` a supporting status ends and an active one runs on. The new status counts for honours when a status that runs on does, or the supporting one it replaces. When a later leaving or the death is entered, it ends the day before (`period.valid_to`). The changes are in the history of the person.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Query:** `dry_run` = `true` shows the outcome and saves nothing (default `false`).
- **Body:** [`HonoraryStatusIn`](modelle.md#honorarystatusin).
- **Response `201`:** [`HonoraryStatusOut`](modelle.md#honorarystatusout).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a person or honour of another club or an unknown one, `409` when the honour is no honorary membership, the club has no status for it or the person is an honorary member already (`already_done`), `422` for a day on which the person is no member or on which a period to end only begins (`on`), a status with another meaning (`value_id`) or a period that does not run on that day (`end_period_ids.0`).

### GET /api/v1/g/{slug}/register/honours/due

Lists the honours falling due in a year (#717). The day of reckoning is 31 December of the year. A person reaches an honour with a rule when the days its basis counts make full calendar years (so joining on 1 January 2017 makes 10 years at the end of 2026; every period without a gap counts its own calendar years, the days left over from several periods are added up) of at least the `years` of the honour. Active years count the status periods with `counts_for_honours`, years of membership all status periods of a member (without the meanings `left`, `deceased`, `external`, `helper`, `guest`), function years the periods of the chosen functions of the honour together (any function without a choice, #1454), `function_names` tells which ones they come from; overlaps count once, gaps not at all. Only people who still have a status that does not mean `left` or `deceased` on that day or who left in that year are named, never people with the status "Verstorben" by that day. An honour the person holds already (awarded or planned, for any year) is not under `due`, neither is a lower step when a higher one of the same series (same issuer, basis and choice of functions) was awarded. The honours planned for the year are under `planned`.

Supporting years (`supporting_years`) and the whole membership (`total_years`, #1404) are for people who are a supporting or honorary member and not active on the day of reckoning (on their last day when they left in the year). Supporting years count the periods with the meaning `supporting`, whatever `counts_for_honours` says, and those with `honorary` as far as the person was not active at the same time. The whole membership adds the active years and asks for at least `min_active_years` of them. Of both only the highest step reached is listed, and per issuer only the whole membership when both are reached; an awarded step of the whole membership also covers the supporting steps up to the same number of years. With `max_years_after_end` an honour is left out when its counted time ended more than so many years before the day of reckoning. This matters for active years and function years: with the other bases the time of the people listed still runs on that day or ended in that year. Whoever wants no further honours (`no_honours` in [RegisterPersonOut](modelle.md#registerpersonout), #1410) is never listed as falling due, honours planned for them stay in the answer.

Years in another club (statuses with `other_club`, #1440) count like the own ones, except for honours with `own_club_only`. Only people who are in the own club are named, and `joined` is the day they joined it. Two rules of the club ([`GET …/honour-settings`](#get-apiv1gslugregisterhonour-settings)) take more honours out of `due`: with `active_covers_supporting` an awarded honour for active years stands for the steps `supporting_years` and `total_years` of the same issuer up to the same number of years. With `honorary_ends_club_honours` nobody gets a further honour of the issuer `verein` who is an honorary member on the day of reckoning or has the status entered for later (#1442); one that is planned already stays under `planned`, with `honorary_member` = `true`.

An honour with the basis `conditions` (#1441) is reached by whoever meets one of its conditions on the day of reckoning; `condition` names the first one met. Years of membership count as with `member_years`, years in office are the periods of the card index in the functions of `offices`, two offices at the same time count once. Offices of the committee module do not count. The card index does not know whether an office was in a former club: if it is in there, it counts, also with `own_club_only`. An honour with `grants_honorary` does not fall due for people who are honorary members on the day of reckoning or have the status entered for later.

**Breaking change (#1275):** `years_exact` is text instead of a number.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `year` = the year, 1900 to 2200 (default: this year).
- **Response `200`:** [`HonourDueListOut`](modelle.md#honourduelistout), `due` in catalogue order and by name.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, `422` for a year out of range.

### GET /api/v1/g/{slug}/register/honours/due.csv

Downloads the order list of a year as CSV (semicolon, UTF-8 with byte order mark): the honours falling due and the ones planned for the year, so it stays complete after people were marked as planned. The answer is the file, not JSON. Columns: member number, name, date of birth, honour, issuer, years, joined, note. The note is filled when a start is not known and the years are therefore too low, and names the condition met for an honour with several conditions. The date of birth is only filled for people who consented to "Birthday in lists" (`birthday`), otherwise the cell stays empty.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `year` as for `GET …/honours/due`.
- **Response `200`:** the file as `text/csv`, file name `honours-<year>.csv`.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, `422` for a year out of range.

### POST /api/v1/g/{slug}/register/honours/plan

Marks the selected people as "planned" for a year. Every pair must fall due in that year. All pairs are checked first, a refusal changes nothing.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`HonourPlanIn`](modelle.md#honourplanin).
- **Response `201`:** list of [`PersonHonourOut`](modelle.md#personhonourout), the new entries.
- **Errors:** `403`, `404` when the module is off or for a person or honour of another club, `409` for a pair that does not fall due in the year (the text names person and honour), `422` for an empty, doubled or too large selection. `errors` names the place in the selection (`items.1`), for an empty or too large one `items`.

### POST /api/v1/g/{slug}/register/honours/award

Enters the selected honours as awarded in one step. A pair that was planned turns into the awarded entry (the year stays), a pair that falls due in the year is created as awarded. All pairs are checked first, a refusal changes nothing.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`HonourAwardIn`](modelle.md#honourawardin).
- **Response `200`:** list of [`PersonHonourOut`](modelle.md#personhonourout), the awarded entries.
- **Errors:** `403`, `404` when the module is off or for a person or honour of another club, `409` for a pair that is neither planned nor due in the year, `422` for an empty, doubled or too large selection or a date in the future. `errors` names the place in the selection (`items.1`), for an empty or too large one `items`.

### POST /api/v1/g/{slug}/register/honours/unplan

Removes planned honours again.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`HonourUnplanIn`](modelle.md#honourunplanin).
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off or for an entry of another club, `409` for an entry that is awarded already (remove it with `DELETE` on the sheet), `422` for an empty, doubled or too large list. `errors` names the place in the list (`entry_ids.1`), for an empty or too large one `entry_ids`.

### POST /api/v1/g/{slug}/register/honours/topic

Notes the honours of a year (falling due and planned) as a topic "Ehrungen <year>" for the committee (#960). Whoever holds the right for confidential items of the committee (`ausschuss.vertraulich`) makes a confidential topic with the day of joining, everyone else an open one with name, honour and years. Through the MCP server the topic is always open, because an assistant never holds this right. Every call makes a new topic.

- **Role:** member with `mitglieder.lesen` and `ausschuss.schreiben`. **Module:** `mitglieder` and `ausschuss`.
- **Body:** [`HonourTopicIn`](modelle.md#honourtopicin).
- **Response `201`:** [`HonourTopicOut`](modelle.md#honourtopicout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, without the committee module or without `ausschuss.schreiben`, `422` for a year out of range or a value the committee refuses.

### GET /api/v1/g/{slug}/register/qualifications

Lists the qualifications of the whole club (#718), the ones ending soonest first, entries without an end last. The `state` of an entry is `valid`, `expiring` (the end lies within the next 60 days), `expired` or `superseded` (a later entry of the same qualification of the same person replaced it, it never warns). `expiring` and `expired` are judged on the leading entry per person and qualification: the one without an end, else the one ending last. With `state=expiring` or `state=expired` people whose running status means `left` or `deceased` are left out. `state=expiring` is the list of proofs the start page shows.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Query:** `kind_value_id` (only this qualification), `state` (`valid`, `expiring`, `expired` or `superseded`), `q` (part of the name or member number, ignoring case).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`QualificationPage`](modelle.md#qualificationpage).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a qualification of another club, `422` for an unknown `state`.

### GET /api/v1/g/{slug}/register/people/{person_id}/qualifications

Lists the qualifications of a person in the order of the value list, the newest first within a qualification.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`QualificationOut`](modelle.md#qualificationout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a foreign or unknown person.

### POST /api/v1/g/{slug}/register/people/{person_id}/qualifications

Enters a qualification for a person (#718): a badge, a course or a card from the value list `qualification` with the day it was earned and optionally the last day it counts. A person may hold the same qualification several times (a renewed course). The extended certificate of good conduct is entered with the day of inspection and no file; its content is never stored.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`QualificationIn`](modelle.md#qualificationin).
- **Response `201`:** [`QualificationOut`](modelle.md#qualificationout).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for a foreign person or qualification, `409` for an archived qualification, `422` for a day in the future, an end before the day it was earned or texts that are too long.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}

Changes the days or the remark of a qualification of a person. Fields left out stay, `valid_to: null` removes the end. The qualification itself cannot be swapped, delete and enter it again.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** [`QualificationPatch`](modelle.md#qualificationpatch).
- **Response `200`:** [`QualificationOut`](modelle.md#qualificationout).
- **Errors:** `403`, `404` when the module is off or for a foreign or unknown person or entry, `422` for a day in the future or an end before the day it was earned.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}

Removes a qualification of a person with its proof. The storage of the account gets the bytes back.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off or for a foreign or unknown person or entry.

### GET /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Downloads the proof of a qualification (#718). The answer is the file itself, not JSON, as a download with its name.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** the file as `application/pdf` or `image/jpeg`, `image/png`, `image/webp`.
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off, for a foreign or unknown person or entry and without a stored proof.

### POST /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Uploads the proof of a qualification and replaces the previous one. The file lies in the file store below the folder of the person and counts in the storage of the account.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Body:** `multipart/form-data` with the field `file` (file): a PDF or a picture (JPEG, PNG, WebP, HEIC), at most 10 MB. The server checks the content, not the name; pictures are turned upright and written again without metadata.
- **Response `201`:** [`QualificationOut`](modelle.md#qualificationout).
- **Errors:**
  - `403` without `mitglieder.bearbeiten`.
  - `404` when the module is off or for a foreign or unknown person or entry.
  - `409` with error code `quota_exceeded` when the storage of the account is full.
  - `422` for an empty, damaged, too large or disallowed file.
  - `429` over the limit "upload" (`Retry-After`).

### DELETE /api/v1/g/{slug}/register/people/{person_id}/qualifications/{qualification_entry_id}/proof

Removes the proof of a qualification, the entry stays.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off, for a foreign or unknown person or entry and without a stored proof.

### GET /api/v1/g/{slug}/register/people/{person_id}/teacher

Reads the teacher data of a person (#718). Without stored data all fields are empty and `exists` is `false`. The hourly rate shows only for a member with `mitglieder.beitraege`, otherwise `hourly_rate` is `null` and `hourly_rate_visible` is `false`.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** [`TeacherOut`](modelle.md#teacherout).
- **Errors:** `403` without `mitglieder.lesen`, `404` when the module is off or for a foreign or unknown person.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/teacher

Creates or changes the teacher data of a person. Fields left out stay, `null` clears a number. The hourly rate (it belongs to the fees) is set only by a member with `mitglieder.beitraege`. The history of the person names instruments, students and weekly hours and notes only that the hourly rate changed, never its value.

- **Role:** member with `mitglieder.bearbeiten`; `hourly_rate` also needs `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`TeacherPatch`](modelle.md#teacherpatch).
- **Response `200`:** [`TeacherOut`](modelle.md#teacherout).
- **Errors:** `403` without `mitglieder.bearbeiten` and for `hourly_rate` without `mitglieder.beitraege`, `404` when the module is off or for a foreign or unknown person, `422` for negative, too large or too precise numbers.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/teacher

Removes the teacher data of a person. A row that carries an hourly rate needs `mitglieder.beitraege` (otherwise `403`).

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403`, `404` when the module is off, for a foreign or unknown person and for a person without teacher data.

### GET /api/v1/g/{slug}/register/fee-kinds

Lists the fee kinds of the club (#719), archived ones included, in the order of the list. `in_use` counts the fees of people that use the kind. `legal_entity` says who the fee is paid to: the club itself or a further legal entity with books of its own (#1391).

- **Role:** member with `mitglieder.beitraege` or `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `200`:** list of [`FeeKindOut`](modelle.md#feekindout).
- **Errors:** `403` with neither right (also with `mitglieder.lesen` alone), `404` when the module is off.

### POST /api/v1/g/{slug}/register/fee-kinds

Creates a fee kind at the end of the list. The name is unique in the club. With `books_id` the fee goes to a further legal entity (#1391).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FeeKindIn`](modelle.md#feekindin).
- **Response `201`:** [`FeeKindOut`](modelle.md#feekindout).
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off or for books the club does not have, `409` for a taken name, `422` for an empty name, an amount outside 0 to 99999.99, an unknown rhythm or a due date out of range.

### PATCH /api/v1/g/{slug}/register/fee-kinds/{fee_kind_id}

Changes a fee kind. Fields left out stay, `suggest_max_age: null` and `suggest_status_id: null` remove the suggestion. An archived kind can no longer be assigned, existing fees stay.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FeeKindPatch`](modelle.md#feekindpatch).
- **Response `200`:** [`FeeKindOut`](modelle.md#feekindout).
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off or for a kind, a status or books of another club, `409` for a taken name and for another legal entity once somebody has the fee or a run used it, `422` for invalid values.

### DELETE /api/v1/g/{slug}/register/fee-kinds/{fee_kind_id}

Deletes a fee kind that no person uses.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.einrichten`, `404` when the module is off or for a kind of another club, `409` while the kind is assigned (archive it with `archived` instead).

### GET /api/v1/g/{slug}/register/fee-settings

Reads the settings of the fees (#719, #720): the creditor identifier of the club, the account the direct debits are credited to (only `has_iban`, `iban_hint` and `account_holder`) and whether the bank data are unlocked. `legal_entities` has the same for each legal entity, the club itself included (#1391). `data_encryption_available` is `false` while `DATA_ENCRYPTION_KEY` is not set.

- **Role:** member with `mitglieder.beitraege` or `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Response `200`:** [`FeeSettingsOut`](modelle.md#feesettingsout).
- **Errors:** `403` with neither right, `404` when the module is off.

### PATCH /api/v1/g/{slug}/register/fee-settings

Changes the creditor identifier and the account of the club for direct debits. Fields left out stay. In the creditor identifier spaces are removed and letters upper-cased, an empty value removes it. The IBAN is stored encrypted and never returned, `null` removes it. With `books_id` the data of a further legal entity change (#1391). `honorary_exempt` sets that honorary members pay it no fee (#1409).

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`FeeSettingsPatch`](modelle.md#feesettingspatch).
- **Response `200`:** [`FeeSettingsOut`](modelle.md#feesettingsout).
- **Errors:** `403` without `mitglieder.einrichten` and for an AI assistant that sends `iban`, `404` when the module is off or for books the club does not have, `409` (`data_locked`) for an IBAN without `DATA_ENCRYPTION_KEY`, `422` for a creditor identifier that does not have the shape `DE98ZZZ09999999999` or a wrong IBAN.

### GET /api/v1/g/{slug}/register/joining-forms

Reads the declaration of joining on paper (#1429) of every legal entity: its texts with the placeholders `{verein}` (name) and `{beitrag}` (fees), whether the page with the SEPA direct debit mandate belongs to it, and in `own` which fields differ from the built-in form. First the club itself, then the others by name.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** list of [`JoiningFormOut`](modelle.md#joiningformout).
- **Errors:** `403` without `mitglieder.lesen`, `404` with the module switched off.

### PATCH /api/v1/g/{slug}/register/joining-forms/{books_id}

Changes the declaration of joining of a legal entity. `books_id` is in the list, for the club itself it is the id of the account. Fields left out stay, an emptied text leaves its part out, `use_built_in` brings the built-in value back. A text like the built-in one does not count as an own one.

- **Role:** member with `mitglieder.einrichten`. **Module:** `mitglieder`.
- **Body:** [`JoiningFormPatch`](modelle.md#joiningformpatch).
- **Response `200`:** [`JoiningFormOut`](modelle.md#joiningformout).
- **Errors:** `403` without `mitglieder.einrichten`, `404` with the module switched off or for books the club does not have, `422` for a text that is too long or a link without `http://` or `https://`.

### GET /api/v1/g/{slug}/register/joining-forms/{books_id}/form.pdf

Draws the blank form to print in the print design of the group: page 1 with the details of the person and the signature, page 2 with the SEPA direct debit mandate, the creditor identifier and the fees from the fee kinds. It never holds data of a person and is not stored.

- **Role:** member with `mitglieder.lesen`. **Module:** `mitglieder`.
- **Response `200`:** the PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`.
- **Errors:** `403` without `mitglieder.lesen`, `404` with the module switched off or for books the club does not have, `429` above the `slips` limit (30 per 60 seconds and user).

### GET /api/v1/g/{slug}/register/people/{person_id}/fees

Lists the fees of a person (#719), the running ones first. `amount` is what is charged per payment: 0 when exempt and for honorary members who pay no fee (`honorary_exempt`), else the own amount or the one of the kind. Only members with `mitglieder.beitraege` see fees, `mitglieder.lesen` alone is not enough.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** list of [`PersonFeeOut`](modelle.md#personfeeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a foreign or unknown person.

### POST /api/v1/g/{slug}/register/people/{person_id}/fees

Assigns a fee kind to a person, from a day and optionally until a day. With `exempt` the person is exempt, `amount` overrides the amount of the kind, `payer_person_id` names who pays for a family kind. The change appears in the history of the person.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`PersonFeeIn`](modelle.md#personfeein).
- **Response `201`:** [`PersonFeeOut`](modelle.md#personfeeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a foreign person, fee kind or payer, `409` for an archived kind, `422` for an end before the start, an amount out of range, a remark that is too long or a payer who is the person or whose data were erased.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/fees/{fee_id}

Changes a fee of a person. Fields left out stay, `valid_to: null` removes the end, `amount: null` takes the amount of the kind, `payer_person_id: null` removes the payer.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`PersonFeePatch`](modelle.md#personfeepatch).
- **Response `200`:** [`PersonFeeOut`](modelle.md#personfeeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a foreign or unknown person, fee, kind or payer, `422` as for `POST`. Whoever pays already may stay, even when their data were erased since.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/fees/{fee_id}

Removes a fee of a person.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a foreign or unknown person or fee.

### GET /api/v1/g/{slug}/register/people/{person_id}/bank

Reads the bank data of a person (#719). No route returns the IBAN, only `has_iban` and `iban_hint` (country and last four digits, for example `DE•• •••• 3000`). Without stored data `exists` is `false` and the other fields are empty. `mandate_state` is `expired` when the mandate was not used for 36 months, and `iban_changed` when it belongs to an earlier IBAN. The mandate fields are the mandate for the club itself, `mandates` has those for further legal entities (#1391). When bank data are stored, the call writes an entry to the access log (#724; the same user and person only once within ten minutes), never with a value.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** [`BankOut`](modelle.md#bankout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a foreign or unknown person.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/bank

Creates or changes the bank data of a person. Fields left out stay. A new `iban` is checked and stored encrypted, `iban: null` removes it. When `mandate_date` is set and there is no reference, the server makes one from the member number. Another IBAN needs a new mandate: `mandate_state` is `iban_changed` then, and no fee run collects until `mandate_reference` or `mandate_date` gets a new value. Emptying the day and entering the same one again does not renew the mandate. The new mandate counts as unused. Another IBAN also ends the mandates for further legal entities, each is renewed on its own (#1391). The history names the change, never the IBAN. When the request changes nothing, the access log holds it as a look (#1068), because the answer names the bank data.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`BankPatch`](modelle.md#bankpatch).
- **Response `200`:** [`BankOut`](modelle.md#bankout).
- **Errors:** `403` without `mitglieder.beitraege` and for an AI assistant that sends `iban`, `404` when the module is off or for a foreign or unknown person or an account holder of another club, `409` when setting or removing the IBAN while `DATA_ENCRYPTION_KEY` is not set and for a taken mandate reference, `422` for an invalid IBAN, BIC, payment method, mandate reference or date.

### DELETE /api/v1/g/{slug}/register/people/{person_id}/bank

Removes all bank data of a person, the IBAN and the mandates for further legal entities included.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege` and always for a call through the MCP server (AI assistant, #1078), `404` when the module is off, for a foreign or unknown person and for a person without bank data.

### PATCH /api/v1/g/{slug}/register/people/{person_id}/bank/mandates/{books_id}

Stores the SEPA mandate a person gave to a legal entity of the club, for example the friends' association (#1391). Fields left out stay. `books_id` comes from `mandates` of the bank data, the id of the account means the mandate for the club itself. The mandate is for the account of the person, the route takes no IBAN. A fee run only collects with the mandate for its own legal entity. Reference, expiry and renewal work as for the bank data. When the request changes nothing, the access log holds it as a look.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`MandateFieldsPatch`](modelle.md#mandatefieldspatch).
- **Response `200`:** [`BankOut`](modelle.md#bankout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off, for a foreign or unknown person or for books the club does not have, `409` for a mandate reference the legal entity has given out already, `422` for an invalid mandate reference or date.

### GET /api/v1/g/{slug}/register/fee-runs

Lists the fee runs of the club (#720), the newest first. A run is a `draft` until a person closes it, then `closed` and final, or `cancelled` once it was taken back. No answer about the collection holds an IBAN, not even a shortened one, only the file does.

**Breaking change (#1285):** `due_from` and `due_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`FeeRunsOut`](modelle.md#feerunsout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off.

### POST /api/v1/g/{slug}/register/fee-runs

Prepares a fee run as a draft: which fee kinds, which due days (`starts_on` to `ends_on`, a year at most) and when the bank debits. Nothing is charged before it is closed. A run collects for one legal entity, with its creditor identifier, account and mandates (#1391).

**Breaking change (#1285):** `due_from` and `due_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeRunIn`](modelle.md#feerunin).
- **Response `201`:** [`FeeRunOut`](modelle.md#feerunout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a fee kind of another club, `422` for fee kinds of different legal entities, days in the wrong order, more than a year, or a collection before the last due day, before the first possible day, more than 90 days ahead, at a weekend or on a bank holiday.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Reads a fee run. Numbers and sums are only in it once it is closed, for a draft `…/preview` works them out.

**Breaking change (#1285):** `due_from` and `due_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club.

### PATCH /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Changes a draft. Fields left out stay, `fee_kind_ids` replaces all fee kinds.

**Breaking change (#1285):** `due_from` and `due_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeRunPatch`](modelle.md#feerunpatch).
- **Response `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club, `409` (`closed`) once the run is closed, `422` as with `POST`.

### DELETE /api/v1/g/{slug}/register/fee-runs/{fee_run_id}

Deletes a draft. A closed run stays as a record.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club, `409` (`closed`) once the run is closed.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/preview

Works out what a draft would charge and collect now: one position per payer with its charges, what is left out and what stands in the way of closing it. Charges of earlier runs that are still to be collected are in it with a `fee_charge_id`. The `fingerprint` belongs to exactly this preview and is sent along when closing.

**Breaking change (#1285):** In the `items` of a position `period_from` and `period_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** [`FeeRunPreviewOut`](modelle.md#feerunpreviewout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club, `409` (`closed`) once the run is closed.

### PUT /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}

Takes a payer out of a draft: the run neither charges nor collects anything of theirs. A second call changes nothing.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club, `409` (`closed`) once the run is closed.

### DELETE /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/exclusions/{person_id}

Takes a payer back into the draft.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club, `409` (`closed`) once the run is closed.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/close

Closes a run for good: it charges the fees, writes a direct debit for every payer who pays by direct debit and makes the file for the bank. What the file collects counts as paid from the day of the debit on, everything else stays open. When the club keeps its books in Tutti, a proposal for the sum of the direct debits appears there. A request sent twice is refused the second time.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeRunCloseIn`](modelle.md#feerunclosein).
- **Response `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Errors:** `403` without `mitglieder.beitraege` and always for an AI assistant (MCP), `404` when the module is off or for an unknown run or one of another club, `409`: `closed` when it is closed already, `version_conflict` when something changed since the preview (load it again and show it), `creditor_id_changed` when the preview warns of it and `confirm_creditor_id` is missing, `data_locked` without the right key, else `conflict` with the reason from `blockers`.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/cancel

Takes back a closed run whose file the bank did **not** carry out (never submitted or refused). Its charges go, those of earlier runs are open again, the mandates are as before, the file is deleted. If the bank did carry the file out, a new run would collect the same again. From the day of the debit (`collect_on`) on, a run with direct debits therefore asks for `confirm_not_collected`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body (optional):** [`FeeRunCancelIn`](modelle.md#feeruncancelin).
- **Response `200`:** [`FeeRunOut`](modelle.md#feerunout).
- **Errors:** `403` without `mitglieder.beitraege` and always for an AI assistant (MCP), `404` when the module is off or for an unknown run or one of another club, `409` when it is not closed, `already_done` when a debit came back or the collection is booked, `collection_due` when the day of the debit has come and `confirm_not_collected` is missing.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/file

Downloads the file for the bank (`pain.008.001.08`, SEPA core direct debit), the same bytes every time. It holds the IBANs of all payers, so the download is in the access log for each of them (`collect`). `Cache-Control: no-store`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** the file (`application/xml`).
- **Errors:** `403` without `mitglieder.beitraege` and always for an AI assistant (MCP), `404` when the module is off or for an unknown run or one of another club, `409`: `nothing_to_download` for a draft, a run taken back, one without a direct debit and after moving the account, `data_locked` without the right key.

### GET /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/debits

Lists the direct debits of a run by the name of the payer, none for a draft.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** list of [`FeeDebitOut`](modelle.md#feedebitout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown run or one of another club.

### POST /api/v1/g/{slug}/register/fee-runs/{fee_run_id}/debits/{fee_debit_id}/return

Writes down that the bank gave a direct debit back: its charges are open again. With `collect_again` the next run collects them once more, with `charge_fee` the payer also owes the fee of the bank. The bank reports some returns before the day of the debit already, they are taken from the day the run was closed on. Before the day of the debit the route asks for `confirm_refused`, because the file still holds the debit and the next run could collect twice otherwise.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeDebitReturnIn`](modelle.md#feedebitreturnin).
- **Response `200`:** [`FeeDebitOut`](modelle.md#feedebitout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off, for a run of another club or a debit of another run, `409`: `already_done` when it came back already, `collection_ahead` when the day of the debit is still ahead and `confirm_refused` is missing, `422` for a day before the run was closed or in the future.

### GET /api/v1/g/{slug}/register/fee-charges

Lists what members owe, paid or no longer have to pay, by payer and due day. Charges come from closing a run and from the fee of a returned debit. `amount` is the sum of all matches, not only of the page.

**Breaking change (#1285):** `period_from` and `period_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Parameters:** `status` (`open`, `paid` or `waived`), `fee_run_id` (what this run charged or collected), `q` (part of a name or a member number, at most 100 characters), `books_id` (what is owed to the legal entity with these books, #1391).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`FeeChargesOut`](modelle.md#feechargesout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off.

### GET /api/v1/g/{slug}/register/fee-charges/bank-matches

Suggests credits from the bank statements of the accounting that fit open charges (amount and name or member number in the purpose, the last twelve months). Nothing is written down, `POST …/payments` with `bank_transaction_id` does that. The list is empty when the club keeps no books in Tutti or the member may not read them (`buchhaltung.lesen` in the leading group).

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** list of [`FeeMatchOut`](modelle.md#feematchout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off.

### POST /api/v1/g/{slug}/register/fee-charges/payments

Writes down that open charges were paid by transfer or in cash. With `bank_transaction_id` the day comes from the transaction, which pays nothing else afterwards.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeePaymentIn`](modelle.md#feepaymentin).
- **Response `201`:** list of [`FeeChargeOut`](modelle.md#feechargeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for a charge or transaction of another club, `409` when a charge is paid or waived already or the transaction paid something else, `422` without a day, for a day in the future, `direct_debit` as the way of paying or a transaction of another amount. For a charge that is paid or waived `errors` names its place (`fee_charge_ids.1`), otherwise the field.

### PATCH /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}

Decides whether the next run collects an open charge by direct debit.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeChargePatch`](modelle.md#feechargepatch).
- **Response `200`:** [`FeeChargeOut`](modelle.md#feechargeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown charge or one of another club, `409` when it is paid or waived or the payer does not pay by direct debit. In the last case `errors` names `to_collect`.

### DELETE /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/payment

Opens a charge again whose payment was written down by mistake. One that was collected only opens through its return.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown charge or one of another club, `409` when it is not paid or was collected.

### POST /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/waiver

Waives an open charge (#1225): the club does without the money, the charge counts as settled, and no run collects it or charges the period again. When the preview of a draft holds it already it drops out there, and the preview has to be looked at again before closing. One that was collected can only be waived after its return. The history of the payer says that it was waived, not why.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Body:** [`FeeWaiverIn`](modelle.md#feewaiverin).
- **Response `201`:** [`FeeChargeOut`](modelle.md#feechargeout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown charge or one of another club, `409` `already_done` when it is paid, collected or waived already, `422` without a reason or for one that is too long.

### DELETE /api/v1/g/{slug}/register/fee-charges/{fee_charge_id}/waiver

Takes the waiver back: the charge is open again, the reason is deleted. It is only collected once `to_collect` is set again.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `204`:** no content.
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown charge or one of another club, `409` when it is not waived.

### GET /api/v1/g/{slug}/register/people/{person_id}/fee-account

Reads the fee account of a person: per calendar year what they paid, still owe and what the club waived, the latest first. What others pay for the person (family fee) is in `charges` but does not count in the sums.

**Breaking change (#1285):** In `charges` `period_from` and `period_to` are called `starts_on` and `ends_on`.

- **Role:** member with `mitglieder.beitraege`. **Module:** `mitglieder`.
- **Response `200`:** list of [`FeeAccountYearOut`](modelle.md#feeaccountyearout).
- **Errors:** `403` without `mitglieder.beitraege`, `404` when the module is off or for an unknown person or one of another club.

### GET /api/v1/g/{slug}/register/changes

Lists the open notices "Changed data" (#715): what members changed in their own details, the oldest first. A notice names the person and the part (`address`, `contact`, `sharing`, `consent`, `photo`), never the values. Several changes of the same part before it is ticked off make one notice with the time of the last.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ChangeNoticePage`](modelle.md#changenoticepage).
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off.

### POST /api/v1/g/{slug}/register/changes/{notice_id}/done

Ticks a notice off as done. A notice that is done already stays as it is; a later change of the same part opens a new one.

- **Role:** member with `mitglieder.bearbeiten`. **Module:** `mitglieder`.
- **Response `200`:** [`ChangeNoticeOut`](modelle.md#changenoticeout) with `done_at`.
- **Errors:** `403` without `mitglieder.bearbeiten`, `404` when the module is off or for an unknown notice or one of another club.

## Accounting

### GET /api/v1/g/{slug}/accounting

Reports that the group leads the accounting and lets clients check whether the module is on and the token may read it. The accounting belongs to the club (the account, `scope` = `account`) and runs in the leading group only. When the account keeps books for several legal entities (`several_entities`, #1390), `legal_entity` says whose books these are, apps then show the name above the accounting. The handover to the tax adviser follows with the milestone "Modul: Buchhaltung" (#691 to #707).

- **Role:** member with `buchhaltung.lesen` (standard roles Treasurer, Auditor and Board). **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingInfoOut`](modelle.md#accountinginfoout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the group has the module off (also because another group of the account leads it) or the token is no member of the group.

### GET /api/v1/g/{slug}/accounting/setup/settings

Reads the general settings of the books (#693): start of the fiscal year, non-profit status, tax office, numbers at DATEV, chart of accounts and the VAT status of today.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingSettingsOut`](modelle.md#accountingsettingsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### PATCH /api/v1/g/{slug}/accounting/setup/settings

Changes the general settings. A new start month only applies to the next fiscal year that is added, a short year fills the time before. A new amount for the second approval (`second_approval_from`) is written into the audit log.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`AccountingSettingsPatch`](modelle.md#accountingsettingspatch).
- **Response `200`:** [`AccountingSettingsOut`](modelle.md#accountingsettingsout).
- **Errors:** `403` without `buchhaltung.einrichten` and for an AI assistant that sends `second_approval_from`, `404` when the module is off, `409` for a new length of the account numbers while there are ledger accounts, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/setup/checklist

Tells which steps of the setup are done. The start page shows the same list until `complete` is true.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingChecklistOut`](modelle.md#accountingchecklistout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/setup/vat-periods

Reads the history of the VAT status, the newest entry first. Without an entry the club counts as a small business. What counts is the day of the service, without it the date of the receipt, without both the booking date.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/vat-periods

Sets the status from a day on; an entry for that day is replaced. Existing bookings stay, `entries_against_status` counts those that no longer fit. Every change is in the audit log.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`VatPeriodIn`](modelle.md#vatperiodin).
- **Response `201`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` (`closed`) when the day is locked, `422` for an unknown status.

### DELETE /api/v1/g/{slug}/accounting/setup/vat-periods/{vat_period_id}

Removes an entry, the status before it applies again. Answers the new history.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `200`:** [`VatPeriodsOut`](modelle.md#vatperiodsout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for an entry of another club, `409` (`closed`) when its first day is locked.

### GET /api/v1/g/{slug}/accounting/setup/tax-keys

Lists the tax keys with the rates of a day and whether the VAT status of that day allows them. For a small business only VAT charged and input tax (`output_*`, `input_*`) have `available: false`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `day` (date, day of the service, today without it).
- **Response `200`:** [`TaxKeysOut`](modelle.md#taxkeysout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/setup/ledger-accounts

Lists the chart of accounts by number, archived ones included, with the number of booking lines.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/ledger-accounts

Adds a ledger account.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`LedgerAccountIn`](modelle.md#ledgeraccountin).
- **Response `201`:** [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` for a taken number, `422` for a number of the wrong length or a tax key that does not fit the kind.

### POST /api/v1/g/{slug}/accounting/setup/ledger-accounts/load-chart

Takes over the shipped excerpt of the chart SKR 42 for clubs. Existing numbers stay unchanged, a second call only adds what is missing. Only the first time it also sets the accounts for proposals. While the club has no account groups, those of the excerpt (#701) come with it and accounts without a group are put into them.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`ChartIn`](modelle.md#chartin).
- **Response `200`:** [`ChartOut`](modelle.md#chartout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` when the length of the account numbers does not fit the chart.

### PATCH /api/v1/g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}

Changes a ledger account. `sphere: null` and `default_tax_key: null` remove the suggestion, `ledger_group_id: null` takes the account out of its account group. An archived one is no longer offered, its bookings stay.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`LedgerAccountPatch`](modelle.md#ledgeraccountpatch).
- **Response `200`:** [`LedgerAccountOut`](modelle.md#ledgeraccountout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for an account of another club, `409` for a taken number, for a new number once there are bookings on it, for a new kind while the account is in use, and for archiving while a money account that is not archived has it, `422` for invalid values and for an account group of the other side.

### DELETE /api/v1/g/{slug}/accounting/setup/ledger-accounts/{ledger_account_id}

Deletes a ledger account nothing uses.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for an account of another club, `409` while it is in use (archive it with `archived` instead).

### GET /api/v1/g/{slug}/accounting/setup/ledger-groups

Lists the account groups (#701), those for income first, each side in its order. They bundle ledger accounts for the budget and the reports.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/ledger-groups

Adds an account group as the last one of its side. Ledger accounts join it with their `ledger_group_id`.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`LedgerGroupIn`](modelle.md#ledgergroupin).
- **Response `201`:** [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` for a name this side already has and from 100 account groups on, `422` for invalid values.

### PATCH /api/v1/g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}

Renames an account group or moves it to another place, the others move on. Income or expenses is fixed.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`LedgerGroupPatch`](modelle.md#ledgergrouppatch).
- **Response `200`:** [`LedgerGroupOut`](modelle.md#ledgergroupout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for an account group of another club, `409` for a taken name, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/setup/ledger-groups/{ledger_group_id}

Deletes an account group. Its ledger accounts stay without a group.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for an account group of another club, `409` while there are planned amounts for it.

### GET /api/v1/g/{slug}/accounting/setup/proposal-accounts

Reads which ledger account the proposals of other modules get, one row per occasion.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`ProposalAccountOut`](modelle.md#proposalaccountout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### PATCH /api/v1/g/{slug}/accounting/setup/proposal-accounts

Changes the accounts for proposals. Only the occasions named change.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`ProposalAccountsPatch`](modelle.md#proposalaccountspatch).
- **Response `200`:** list of [`ProposalAccountOut`](modelle.md#proposalaccountout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `422` for an archived account, one of the kind `money` or one of another club. `errors` names the topic (`accounts.repair`).

### GET /api/v1/g/{slug}/accounting/setup/money-accounts

Lists the money accounts by name, archived ones included. Of an IBAN only the hint is returned.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/money-accounts

Adds a money account. It needs a ledger account of the kind `money` of its own.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`MoneyAccountIn`](modelle.md#moneyaccountin).
- **Response `201`:** [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Errors:** `403` without `buchhaltung.einrichten` and for an IBAN from an AI assistant, `404` when the module is off, `409` for a ledger account that already has a money account and for an IBAN without `DATA_ENCRYPTION_KEY`, `422` for an invalid IBAN, an IBAN with another kind than `bank` or a wrong ledger account.

### PATCH /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}

Changes a money account. `iban: null` or another kind than `bank` removes it.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`MoneyAccountPatch`](modelle.md#moneyaccountpatch).
- **Response `200`:** [`MoneyAccountOut`](modelle.md#moneyaccountout).
- **Errors:** `403` without `buchhaltung.einrichten` and for an IBAN from an AI assistant or when it changes the kind of an account with an IBAN so that the IBAN would go (#1124), `404` when the module is off or for a money account of another club, `409` for another ledger account once there are bookings or when it has another money account, and for an IBAN without `DATA_ENCRYPTION_KEY`, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}

Deletes a money account without bookings together with its opening balances.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten` and for an AI assistant when the account has an IBAN (#1124), `404` when the module is off or for a money account of another club, `409` once there are bookings on it or a statement was uploaded to it, a recurring booking uses it or an opening balance of it is locked (archive it instead).

### GET /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Reads which columns the CSV files of a money account have (#696). `null` while only the known layouts are read: CSV-CAMT of German banks and the activity report of PayPal in German.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`CsvMappingOut`](modelle.md#csvmappingout) or `null`.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a money account of another club.

### PUT /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Says what the columns of the CSV files of a money account mean. From then on `POST …/accounting/bank-imports` reads every file with it that has all the named columns. Case, umlauts, blanks and punctuation of the names do not matter.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CsvMappingIn`](modelle.md#csvmappingin).
- **Response `200`:** [`CsvMappingOut`](modelle.md#csvmappingout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a money account of another club, `422` without a column for the date, or unless either `amount` or `amount_in`/`amount_out` is given.

### DELETE /api/v1/g/{slug}/accounting/setup/money-accounts/{money_account_id}/csv-mapping

Forgets the columns again, from then on only the known layouts are read.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a money account of another club.

### GET /api/v1/g/{slug}/accounting/setup/cost-centers

Lists the cost centers: groups, projects, custom ones, each by name, archived ones included. Every group of the club has one by itself, a project gets it with [`PUT …/cost-center`](#put-apiv1gslugorganisationprojectsproject_idcost-center).

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`CostCenterOut`](modelle.md#costcenterout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/cost-centers

Adds a custom cost center.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`CostCenterIn`](modelle.md#costcenterin).
- **Response `201`:** [`CostCenterOut`](modelle.md#costcenterout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` for a taken code, `422` for a code with characters that are not allowed.

### PATCH /api/v1/g/{slug}/accounting/setup/cost-centers/{cost_center_id}

Changes name, code or whether it is archived. With a name of its own it no longer follows its group or project when that is renamed.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`CostCenterPatch`](modelle.md#costcenterpatch).
- **Response `200`:** [`CostCenterOut`](modelle.md#costcenterout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a cost center of another club, `409` for a taken code, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/setup/cost-centers/{cost_center_id}

Deletes a cost center without bookings that stands for no group and no project.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a cost center of another club, `409` while `deletable` is false (archive it instead).

### GET /api/v1/g/{slug}/accounting/setup/recurring-entries

Lists the recurring entries (#1004), for example rent or insurance: by their next date, paused and ended ones last. On every date a draft is made, nothing is ever booked by itself. `obstacle` gives the reason when the date has come and no draft could be made (period locked, no open fiscal year, account archived). The date then waits until the reason is gone or somebody skips it.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`RecurringEntryOut`](modelle.md#recurringentryout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/recurring-entries

Adds a recurring entry. When the first date is today or has passed, the drafts that are due are made at once, otherwise in the nightly maintenance run.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`RecurringEntryIn`](modelle.md#recurringentryin).
- **Response `201`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout), after a draft already with the next date.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` for a locked date, `422` when a money account, ledger account or cost center is missing or belongs to another club, a tax key does not fit, the details of the transfer are wrong, the end lies before the first date or that date is more than ten years away. If one of them is archived, it is `409` with `archived`. For a line, `errors` names its place in the list (`lines.1.ledger_account_id`).

### GET /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Reads a recurring entry.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`RecurringEntryOut`](modelle.md#recurringentryout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a recurring entry of another club.

### PATCH /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Changes, pauses or ends a recurring entry. Drafts made before stay as they are. With `paused` = `false` it goes on with the next date from today, dates that passed during the pause are left out. The same applies when an ended one gets a new end.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`RecurringEntryPatch`](modelle.md#recurringentrypatch).
- **Response `200`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a recurring entry of another club, `409` for a new date in a locked period, `422` when a money account, ledger account or cost center is missing or belongs to another club, a tax key does not fit, the details of the transfer are wrong or the date is more than ten years away. If one of them is archived, it is `409` with `archived`.

### DELETE /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}

Deletes a recurring entry. Drafts and entries made from it stay and only lose the reference.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a recurring entry of another club.

### POST /api/v1/g/{slug}/accounting/setup/recurring-entries/{recurring_entry_id}/skip

Skips the next date: no draft is made for it, afterwards it goes on as usual.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`SkipIn`](modelle.md#skipin).
- **Response `200`:** [`RecurringEntrySavedOut`](modelle.md#recurringentrysavedout) with the date after it.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a recurring entry of another club, `409` when it has ended or its next date is another one by now.

### GET /api/v1/g/{slug}/accounting/setup/bank-rules

Lists the bank rules (#696). A rule says to which ledger account and cost center transactions of an IBAN or with a text belong. It only fills in the form of a new entry, nothing is ever booked by itself.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`BankRuleOut`](modelle.md#bankruleout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/bank-rules

Adds a rule, from a transaction (`transaction_id`) or by itself. When there is one for the same direction, IBAN and text already, that one is changed. With an IBAN and a text both have to fit.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`BankRuleIn`](modelle.md#bankrulein).
- **Response `201`:** [`BankRuleOut`](modelle.md#bankruleout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a transaction of another club, `409` for an IBAN without `DATA_ENCRYPTION_KEY` and from 500 rules on, `422` without an IBAN and a text, with `iban` and `transaction_id` together, for a text with fewer than 3 letters or digits, an invalid IBAN, the direction `transfer`, and when the ledger account or cost center does not exist or belongs to another club. If one of them is archived, it is `409` with `archived`.

### PATCH /api/v1/g/{slug}/accounting/setup/bank-rules/{bank_rule_id}

Changes a rule. Entries made with it stay. Without `iban` the stored one stays, `null` removes it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`BankRulePatch`](modelle.md#bankrulepatch).
- **Response `200`:** [`BankRuleOut`](modelle.md#bankruleout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a rule of another club, `409` for an IBAN without `DATA_ENCRYPTION_KEY`, `422` as when adding one.

### DELETE /api/v1/g/{slug}/accounting/setup/bank-rules/{bank_rule_id}

Deletes a rule. Entries made with it stay.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a rule of another club.

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years

Lists the fiscal years, the newest first.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`FiscalYearOut`](modelle.md#fiscalyearout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years

Adds a fiscal year directly after the last or directly before the first one. There is never a gap between the years.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`FiscalYearIn`](modelle.md#fiscalyearin).
- **Response `201`:** [`FiscalYearOut`](modelle.md#fiscalyearout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off, `409` when the year exists or there would be a gap, `422` for a year outside 2000 to 2100.

### DELETE /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}

Deletes the first or last fiscal year with its opening balances and its budget while there are no bookings in it.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a fiscal year of another club, `409` with bookings, for a closed year and for one between two others.

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances

Reads what was on each money account at the start of the year, with the closing balance of the previous year as a suggestion.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`OpeningBalanceOut`](modelle.md#openingbalanceout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a fiscal year of another club.

### PUT /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/opening-balances

Sets the opening balances of the money accounts named, the others stay.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`OpeningBalancesIn`](modelle.md#openingbalancesin).
- **Response `200`:** list of [`OpeningBalanceOut`](modelle.md#openingbalanceout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a fiscal year of another club, `409` for a closed year, `422` for an unknown money account or an invalid amount. `errors` names the field with its place in the list (`balances.1.amount`).

### GET /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget

Reads the budget of a fiscal year (#701): the planned amounts by cost center with their sums.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`BudgetPlanOut`](modelle.md#budgetplanout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a fiscal year of another club.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget

Adds a planned amount for a ledger account or an account group, at most one per cost center. The amount is for the whole year.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`BudgetLineIn`](modelle.md#budgetlinein).
- **Response `201`:** [`BudgetLineOut`](modelle.md#budgetlineout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a fiscal year of another club, `409` for a closed year, when there is a planned amount for it already and from 1000 planned amounts in the year on, `422` when both or neither of ledger account and account group are named, for an unknown or archived target and for an invalid amount.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/budget/take-over

Takes the previous year over as the start of the budget: its planned amounts or what was booked there, rounded to whole euros. Existing planned amounts stay, and what they already cover (the group of an account or an account of the group in the same cost center) is not added. Cost centers of projects are left out because a project happens only once.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`TakeOverIn`](modelle.md#takeoverin).
- **Response `200`:** [`TakenOverOut`](modelle.md#takenoverout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a fiscal year of another club, `409` for a closed year, without a previous year, when there is nothing to take over and with more than 1000 planned amounts, `422` for invalid values.

### PATCH /api/v1/g/{slug}/accounting/setup/budget-lines/{budget_line_id}

Changes a planned amount. For `ledger_account_id`, `ledger_group_id` and `cost_center_id` `null` is a value: to go from a ledger account to an account group, send `ledger_account_id: null` with it.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`BudgetLinePatch`](modelle.md#budgetlinepatch).
- **Response `200`:** [`BudgetLineOut`](modelle.md#budgetlineout).
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a planned amount of another club, `409` for a closed year and when there is a planned amount for it already, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/setup/budget-lines/{budget_line_id}

Deletes a planned amount.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten`, `404` when the module is off or for a planned amount of another club, `409` for a closed year.

### GET /api/v1/g/{slug}/accounting/setup/donations

Reads what the donation receipts say about the club (#700) and what is missing. Tax number and tax office are part of the general settings.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### PATCH /api/v1/g/{slug}/accounting/setup/donations

Changes these settings. Issued receipts stay as they are.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** [`DonationSettingsPatch`](modelle.md#donationsettingspatch).
- **Response `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Errors:** `403` without `buchhaltung.einrichten` and for an AI assistant that changes `machine_reported_on` or `signer`, `404` when the module is off, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/setup/donations/signature

Sends the picture of the signature, only to who may change it.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `200`:** the picture as PNG.
- **Errors:** `403` without `buchhaltung.einrichten` and always for an AI assistant, `404` when the module is off and without a picture.

### PUT /api/v1/g/{slug}/accounting/setup/donations/signature

Stores the picture of the signature instead of the former one. It is only printed once the tax office was told about receipts without a signature by hand, and only on receipts for nothing but gifts of money.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Body:** form (multipart) with `file`, PNG or JPEG up to 2 MB.
- **Response `200`:** [`DonationSettingsOut`](modelle.md#donationsettingsout).
- **Errors:** `403` without `buchhaltung.einrichten` and always for an AI assistant, `404` when the module is off, `422` when it is no usable picture, `429` for too many uploads.

### DELETE /api/v1/g/{slug}/accounting/setup/donations/signature

Deletes the picture of the signature. New receipts are signed by hand then.

- **Role:** member with `buchhaltung.einrichten`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.einrichten` and always for an AI assistant, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/setup/donations/sample

Sends a specimen with the settings of the club, marked "MUSTER". The stored signature is only on it for who holds `buchhaltung.einrichten`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `kind` ([`DonationReceiptKind`](modelle.md#donationreceiptkind), `money` when left out).
- **Response `200`:** the PDF to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `409` while something is missing, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/import/analyze

Checks a workbook with the books of another program and reports what `apply` would do (#1377): accounts, cost centers, fiscal years, opening balances, and bookings. Nothing is changed, the file is not stored. Sheets and columns are described in [Bringing in the books of another program](../buchhaltung-import.md).

- **Role:** Member with `buchhaltung.einrichten` and `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** `multipart/form-data`

| Field | Required | Meaning |
|---|---|---|
| `file` | yes | the workbook (`.xlsx`), at most 20,000 rows |
| `options` | no | JSON object with the choices, see below |

Fields of `options` (all optional, unknown ones answer `422`):

| Field | Type | Meaning |
|---|---|---|
| `program` | text | name of the other program, at most 50 characters. Every booking names it as the reason why it has no receipt |
| `targets` | object[] | `{"kind": …, "source": …, "target": …}`: what an account or cost center of the workbook stands for. `kind` and `source` as in [`BooksChoiceOut`](modelle.md#bookschoiceout), `target` is `new`, the id from `choices[].options`, or `skip` for a cost center |
| `archive` | boolean? | whether new ledger accounts and cost centers are archived afterwards. `null` (default) does it when the club has a chart of accounts already |
| `accept_differences` | boolean | whether to import although balances do not fit (`differences`). Default `false` |
| `checked` | text | `digest` of the report the user has seen. `apply` answers `409` when it would write something else |

- **Behaviour:**
  - Only fiscal years without bookings that are neither closed nor locked are filled. Missing years are created, also those in between.
  - If the club has money accounts already, each money account of the workbook without the same name is open (`target` empty) until a choice comes along. Two cannot be the same one. Ledger accounts and cost centers without the same name are set to `new`.
  - `differences` names each opening and closing balance of the workbook that does not follow from the bookings.
  - Everything that cannot be read or booked is listed in `problems` and prevents the import.
- **Response `200`:** [`AccountingImportResult`](modelle.md#accountingimportresult) with `outcome` = `null`.
- **Errors:** `422` for a file that cannot be read, a workbook without bookings or money accounts, a sheet without a required column, too many rows, and wrong `options`, `403` without one of the two permissions, `404` when the module is off or for a non-member, `429` at the “upload” limit.

### POST /api/v1/g/{slug}/accounting/import/apply

Checks the workbook like `analyze` and writes everything in **one transaction** or nothing. The bookings are booked afterwards and get numbers in the order of the workbook, `document_number` is the document number of the other program. Their history holds the event `taken_over`, the audit log `booked` for each booking and `books_imported` once.

- **Role, body, behaviour:** as for `analyze`.
- **Response `200`:** [`AccountingImportResult`](modelle.md#accountingimportresult), `outcome` states what was written. Everything else describes the state before.
- **Errors:** as for `analyze`, plus `409` with `version_conflict` when the books have changed since the report `checked`, and `409` with `conflict` as long as something is open (`ready` = `false`). Nothing was written.

### GET /api/v1/g/{slug}/accounting/sync

What has changed in the books since the last sync (#706), for the app of the treasurer: fiscal years with opening balances and budget (#1064), account groups, ledger accounts, money accounts, cost centers, receipts (only what is known about them, the file comes from `GET …/documents/{accounting_document_id}/file`), entries with their lines, proposals and the expense claims of the club, plus what was deleted. Bank data is never in the response, neither an IBAN nor its last digits nor the account holder. Bank transactions, donors, donations, settings and the audit stay online. The flow is described in [Syncing the books offline](ablaeufe.md#syncing-the-books-offline).

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Query:** `since` = cursor from the previous response (omitted or empty: full sync), `limit` = entries per page, 1 to 1000, default 200 (objects of all kinds and deletions together).
- **Response `200`:** [`AccountingSyncOut`](modelle.md#accountingsyncout). The objects come as they are stored and name each other by id. The app works out sums, balances and states such as "reversed" itself, so they do not go stale between two syncs.
  - **Full sync** (without `since`): kind by kind in the order of the fields, each by `id`, `full` is true on all pages.
  - **Delta** (with `since`): entries in the order of their change, each with its current state. An entry of the books also comes back when a line or a receipt is added or removed, a proposal comes with its lines, and a fiscal year also comes back when an opening balance or the budget changes, and a receipt also when an entry, a proposal, a statement or a donation starts or stops naming it (`waiting`, #1461).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for who is no member of the group, `410` with error code `cursor_expired` when the cursor is unreadable, belongs to another club or to the sync of the own claims, is older than 90 days or the members of the group or your own permissions have changed, `422` for a `limit` out of range.

### GET /api/v1/g/{slug}/accounting/overview

Reads the start page (#694, #705): balances of the money accounts, income and expenses of the current fiscal year, what is left of the budget (#701), how far the tax limit is (#703) and what there is to do. Every item of `tasks` names the page whose list shows exactly these. A kind without any is missing. A balance is that of today, entries with a later date are apart in `upcoming` (#1060).

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingOverviewOut`](modelle.md#accountingoverviewout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/search

Searches the entries, receipts and donations of all years at once (#705), the newest of each kind first. The list of a kind has the rest with the same `q`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `q` (required, text of 1 to 100 characters: text, name, number of an entry, an invoice or a donation receipt, or an amount; `~50` also finds amounts nearby, five percent and at least one euro up and down), `limit` (number 1 to 50, default 10, hits of each kind).
- **Response `200`:** [`AccountingSearchOut`](modelle.md#accountingsearchout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/reports/budget

Compares plan and actual of a fiscal year per cost center (#701). The plan is always for the whole year, `starts_on` and `ends_on` only narrow down the actual amounts. Drafts do not count, transitory items stand on their own. With `buchhaltung.budget` alone only the sums per cost center are returned, `rows` is empty then and `detailed` is `false`.

- **Role:** member with `buchhaltung.lesen` or `buchhaltung.budget`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the current fiscal year, else the newest), `starts_on` and `ends_on` (date of the payment, within the year, only with `buchhaltung.lesen`), `cost_center_id` (UUID or `none` for bookings without a cost center).
- **Response `200`:** [`BudgetReportOut`](modelle.md#budgetreportout).
- **Errors:** `403` without `buchhaltung.lesen` and `buchhaltung.budget` and for a period without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year or cost center of another club, `409` while there is no fiscal year, `422` for a period outside the year.

### GET /api/v1/g/{slug}/accounting/reports/budget/export

Returns the same comparison as a file, with `buchhaltung.budget` alone one row per cost center and side.

- **Role:** member with `buchhaltung.lesen` or `buchhaltung.budget`. **Module:** `buchhaltung`.
- **Parameters:** `format` (`xlsx` or `csv`, `xlsx` when left out), plus `fiscal_year_id`, `starts_on`, `ends_on` and `cost_center_id` as above.
- **Response `200`:** the file to save.
- **Errors:** `403` without `buchhaltung.lesen` and `buchhaltung.budget` and for a period without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year or cost center of another club, `409` while there is no fiscal year, `422` for a period outside the year or an unknown format, `429` above the limit `export`.

### GET /api/v1/g/{slug}/accounting/reports/annual

Reads the annual report of a fiscal year for the general assembly (#703): balances of the money accounts at the start and the end, income and expenses by account group beside the previous year, and the cost centers. Only booked entries count, gross. The report always closes: `opening` plus `result` plus `transit` is `closing`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the current fiscal year, else the newest).
- **Response `200`:** [`AnnualReportOut`](modelle.md#annualreportout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year of another club, `409` while there is no fiscal year.

### GET /api/v1/g/{slug}/accounting/reports/annual/export

Returns the annual report as a file, the PDF in the print design of the group.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the current fiscal year, else the newest), `format` (`pdf`, `csv` or `xlsx`, `pdf` when left out), `cost_centers` (`true` for the cost centers, otherwise they are missing).
- **Response `200`:** the file to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year of another club, `409` while there is no fiscal year, `422` for an unknown format, `429` above the limit `export`.

### GET /api/v1/g/{slug}/accounting/reports/spheres

Reads income and expenses of a fiscal year by the four tax areas (#703). The area of the line of the entry counts, not the usual one of its ledger account. For a nonprofit club it says how close the commercial business is to the tax limit of § 64 Abs. 3 AO (`commercial_limit`): a hint, no tax assessment.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the current fiscal year, else the newest).
- **Response `200`:** [`SphereReportOut`](modelle.md#spherereportout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year of another club, `409` while there is no fiscal year.

### GET /api/v1/g/{slug}/accounting/reports/spheres/export

Returns income and expenses by area as a file.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the current fiscal year, else the newest), `format` (`pdf`, `csv` or `xlsx`, `pdf` when left out).
- **Response `200`:** the file to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for a fiscal year of another club, `409` while there is no fiscal year, `422` for an unknown format, `429` above the limit `export`.

### GET /api/v1/g/{slug}/accounting/entries

Lists the entries (journal), the newest first, with the sums of all matches. Every filter narrows it down.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `q` (text, at most 100 characters: text of the entry, who paid or got the money, a number like `2027-0042` or `42`, or an amount, with `~50` also amounts nearby), `starts_on` and `ends_on` (date, day of the payment), `money_account_id` (also as the target of a transfer), `ledger_account_id`, `cost_center_id`, `sphere` ([`Sphere`](modelle.md#sphere)), `without_sphere` (boolean, only lines without a tax area), `direction` ([`EntryDirection`](modelle.md#entrydirection)), `status` ([`EntryStatus`](modelle.md#entrystatus)), `without_document` (boolean, only without a receipt), `changeable` (boolean, only what can still be changed, also by adding a receipt: neither locked nor reversed nor a reversal), `tax_misfit` (boolean, only entries whose tax key does not fit the VAT status of their day).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AccountingEntriesOut`](modelle.md#accountingentriesout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/entries

Creates a draft, with `book: true` a booked entry right away. A draft may be incomplete, for example without lines. For `book` the rules of [`POST …/book`](#post-apiv1gslugaccountingentriesaccounting_entry_idbook) apply as well. With `bank_transaction_ids` the entry is made from open transactions of the bank and assigned to them, with `proposal_id` from a proposal of another module (#697). The receipt of the proposal only joins when it is in `document_ids`. Send the version the values come from as `proposal_version`: when the purchase has changed since, the entry is made all the same and the proposal is `changed` right away. Through an AI assistant it is always a draft (#707).

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingEntryIn`](modelle.md#accountingentryin).
- **Response `201`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Errors:** `403` without `buchhaltung.buchen` and with `book` through an AI assistant, `404` when the module is off or for a transaction or proposal of another club, `409` with `book` when there is no open fiscal year for the day, and when a transaction is assigned or the proposal done already, `422` when the transactions do not add up to the amount, a money account, ledger account, cost center or receipt does not exist or belongs to another club, a tax key does not fit the ledger account or the VAT status, or the details of a transfer are wrong. If one of them is archived, it is `409` with `archived`. `errors` names the field, for a line with its place in the list (`lines.1.tax_key`). If all lines together do not add up to the amount, it is `lines`.

### GET /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Reads an entry with its split and receipts.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for an entry of another club.

### PATCH /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Changes a draft or a booked entry as long as it is not locked. A booked one must still be complete afterwards, number and fiscal year stay. Every change is in the history.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingEntryPatch`](modelle.md#accountingentrypatch).
- **Response `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for an entry of another club, `409` for another `version`, a locked or reversed entry, a reversal, a locked day, a closed fiscal year, a date in another fiscal year, or another amount, another direction or another money account while the entry is assigned to a transaction of the bank, `422` when a money account, ledger account, cost center or receipt does not exist or belongs to another club, a tax key does not fit the ledger account or the VAT status, or the details of a transfer are wrong. If one of them is archived, it is `409` with `archived`.

### DELETE /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}

Deletes a draft, its receipts stay in the inbox, its transactions of the bank are open again. A booked entry is never deleted.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Parameters:** `version` (number, optional: version the client saw).
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for an entry of another club, `409` for a booked entry, another `version` and while a donation belongs to it.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/book

Books a draft: checks it completely and gives it the next number of its fiscal year, without gaps. Without a receipt a reason is required, for a transfer as well.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`BookIn`](modelle.md#bookin).
- **Response `200`:** [`AccountingEntryOut`](modelle.md#accountingentryout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for an entry of another club, `409` for an entry that is already booked, another `version` or when there is no open fiscal year for the day, `422` without lines, for a split that does not add up to the amount, without a sphere in a line (except for ledger accounts of the kinds `transit` and `tax`) or without a receipt and a reason. `errors` only names `no_document_reason`. What is wrong with the stored entry is said by `message`.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/reverse

Takes a booked entry back, also a locked one (#695): a new entry with the opposite amounts, the same lines and the same receipts cancels it out, its text names number and reason. The reversed entry does not change any more, its transactions of the bank are open again for the right entry. A reversal cannot be taken back, the right entry is entered anew. Proposals of other modules the entry was made from are open again afterwards (#697): the right entry names one of them with its current `proposal_version`, `POST …/accounting/proposals/{accounting_proposal_id}/link` links the others.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ReverseIn`](modelle.md#reversein).
- **Response `201`:** [`AccountingEntryOut`](modelle.md#accountingentryout), the reversal.
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant (#707), `404` when the module is off or for an entry of another club, `409` for a draft, a reversal, an entry that is already reversed, another `version`, a locked day or a day without an open fiscal year, `422` without a reason or for a day before the entry.

### GET /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/events

Returns the history of an entry (kind `buchhaltung.entry`), newest first, with the old and new value of every change.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for an entry of another club, `422` for an invalid `page`.

### POST /api/v1/g/{slug}/accounting/entries/{accounting_entry_id}/events

Adds a correction to the history of an entry (`event` = `correction`). Earlier events and the entry itself stay unchanged.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Response `201`:** [`EventOut`](modelle.md#eventout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for an entry of another club, `422` for an empty note or more than 2000 characters.

### GET /api/v1/g/{slug}/accounting/money-accounts/{money_account_id}/ledger

Reads the ledger of a money account: what is booked on it in a fiscal year, the oldest entry first, with the balance after it. 200 entries per page.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `fiscal_year_id` (UUID, without it the year of today, else the newest one).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`MoneyLedgerOut`](modelle.md#moneyledgerout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, for a money account or fiscal year of another club and as long as there is no fiscal year.

### GET /api/v1/g/{slug}/accounting/documents

Lists the receipts, the newest first. `unlinked=true` shows the inbox: uploaded, but not part of an entry yet. Uploaded statements (#696) are not in the inbox.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `q` (text, at most 100 characters: file name, issuer or amount, with `~50` also amounts nearby), `kind` ([`AccountingDocumentKind`](modelle.md#accountingdocumentkind)), `unlinked` (boolean, only without an entry), `damaged` (boolean, only receipts whose file was missing or changed at a check).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AccountingDocumentsOut`](modelle.md#accountingdocumentsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/documents

Uploads a receipt. It waits in the inbox until an entry names it in `document_ids`. The file is kept in the file storage and counts to the storage of the account.

**Breaking change (#1285):** `duplicate_of` is called `duplicate_of_id`.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB; the server checks the content, not the name) and optionally `kind` ([`AccountingDocumentKind`](modelle.md#accountingdocumentkind), default `invoice`), `document_date` (date), `amount` (decimal greater than 0) and `issuer` (text, at most 200 characters).
- **Response `201`:** [`UploadedDocumentOut`](modelle.md#uploadeddocumentout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` with the error code `quota_exceeded` when the storage of the account is full, `422` for an empty or too large file or another file type, `429` for too many uploads.

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Reads a receipt with the entries it belongs to.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingDocumentOut`](modelle.md#accountingdocumentout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a receipt of another club.

### PATCH /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Changes what is known about a receipt. The file itself can never be replaced.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingDocumentPatch`](modelle.md#accountingdocumentpatch).
- **Response `200`:** [`AccountingDocumentOut`](modelle.md#accountingdocumentout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a receipt of another club, `409` when an entry with the receipt is locked, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/documents/{accounting_document_id}

Deletes a receipt with its file. A draft only loses the link.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a receipt of another club, `409` when it belongs to a booked entry or is an uploaded statement (then `DELETE …/bank-imports/{bank_import_id}`).

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/file

Sends the file of a receipt, with `Range` in parts as `206`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `download` (boolean, default `false`): `true` sends the file to save instead of to show; a statement is always sent to save.
- **Response `200`:** the file as `application/pdf`, `image/jpeg` or `image/png`, a statement as `application/xml`, `application/zip` or `text/csv`.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, for a receipt of another club or when the file is missing.

### GET /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/events

Returns the history of a receipt (kind `buchhaltung.document`), newest first.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a receipt of another club, `422` for an invalid `page`.

### POST /api/v1/g/{slug}/accounting/documents/{accounting_document_id}/events

Adds a correction to the history of a receipt (`event` = `correction`). Earlier events stay unchanged.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Response `201`:** [`EventOut`](modelle.md#eventout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a receipt of another club, `422` for an empty note or more than 2000 characters.

### GET /api/v1/g/{slug}/accounting/bank

Compares every money account except the cash boxes with its statements (#696): open transactions, balance of the bank, balance of the books on the same day and what explains the difference.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`BankMoneyOut`](modelle.md#bankmoneyout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/bank-transactions

Lists the transactions of the uploaded statements, the newest first. An open transaction comes with up to five suggestions: entries and proposals of other modules over exactly its amount, rated by day, name and invoice number. Nothing is ever assigned by itself.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `q` (text, at most 100 characters: name, purpose, reference or an amount, with `~50` also amounts nearby), `money_account_id`, `status` ([`BankTransactionStatus`](modelle.md#banktransactionstatus)), `starts_on` and `ends_on` (date, booking day), `import_id` (only those of one statement).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`BankTransactionsOut`](modelle.md#banktransactionsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}

Reads a transaction with its entries or, while it is open, with suggestions and the bank rule that fits. [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) with `bank_transaction_ids` makes an entry from it.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a transaction of another club.

### GET /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/candidates

Lists what can be assigned to an open transaction by hand, whatever the amount: at most 100 entries on its money account without a transaction and 100 further open transactions, up to 60 days before and after. For an assigned transaction both lists are empty.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`BankCandidatesOut`](modelle.md#bankcandidatesout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a transaction of another club.

### POST /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match

Assigns a transaction to one or more entries, with `transaction_ids` also several transactions together (collective debit, instalments). Both sides have to add up to the same amount. Drafts are allowed. Amount, direction and money account of the entries can only be changed again once the assignment is released.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`BankMatchIn`](modelle.md#bankmatchin).
- **Response `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a transaction of another club, `409` when one of the transactions is assigned already, `422` when the amounts differ, the transactions belong to different money accounts or an entry does not fit (of another club, on another money account, reversed, has a transaction already). `errors` names `entry_ids` or `transaction_ids`, for unequal amounts `entry_ids`.

### DELETE /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/match

Releases an assignment as a whole, also for the other transactions in it. The entries stay as they are.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`BankTransactionDetailOut`](modelle.md#banktransactiondetailout), open again.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a transaction of another club, `409` for an open transaction.

### POST /api/v1/g/{slug}/accounting/bank-transactions/{bank_transaction_id}/donation

Books an open credit of the bank as a donation: entry, assignment and donation in one step (#700). Through an AI assistant the entry stays a draft (#707), the donation is `unbooked` until somebody books it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonatedTransactionIn`](modelle.md#donatedtransactionin).
- **Response `201`:** [`DonationOut`](modelle.md#donationout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a transaction of another club, `409` when the transaction is no open credit any more, `422` without a fitting ledger account or fiscal year.

### GET /api/v1/g/{slug}/accounting/bank-imports

Lists the uploaded statements, the newest first.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `money_account_id`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`BankImportsOut`](modelle.md#bankimportsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/bank-imports

Uploads a statement. Transactions that an earlier statement brought already are recognised and left out, also when the same days come once as CAMT and once as CSV. The file is kept as a receipt of the kind `bank_statement`. Nothing is booked.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: CAMT.053 as XML or as ZIP with XML files, or CSV, at most 10 MB and 5000 transactions) and `money_account_id` (UUID, required: money account, no cash box).
- **Response `201`:** [`BankImportOut`](modelle.md#bankimportout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a money account of another club, `409` for a file that was uploaded before, and with the error code `quota_exceeded` when the storage of the account is full, `422` for a file that is no statement, belongs to another IBAN or has unknown columns (then `PUT …/csv-mapping`), for a cash box, `409` with `archived` for an archived money account, `429` for too many uploads.

### GET /api/v1/g/{slug}/accounting/bank-imports/{bank_import_id}

Reads a statement. `GET …/accounting/documents/{accounting_document_id}/file` with its `document_id` sends the file.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`BankImportOut`](modelle.md#bankimportout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a statement of another club.

### DELETE /api/v1/g/{slug}/accounting/bank-imports/{bank_import_id}

Deletes a statement with its transactions and its file while none of them is assigned.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a statement of another club, `409` when one of its transactions is assigned or a statement uploaded later overlaps with it.

### GET /api/v1/g/{slug}/accounting/proposals

Lists what waits to be booked (#697): purchases of sheet music and inventory, finished repairs and closed cash registers of events (#698) of all groups of the club, and approved expense claims (#699). Changed ones come first, then the newest purchases. Nothing is ever booked by itself: [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) with `proposal_id` and `proposal_version` makes an entry from one.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `status` ([`ProposalTab`](modelle.md#proposaltab), all without it).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ProposalsOut`](modelle.md#proposalsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/proposals/catch-up

Proposes the purchases, repairs and cash reports of a period that have no proposal yet, for example those from before the accounting was introduced. The day of the purchase counts. Purchases outside the open fiscal years are left out. Proposals of the period that are there are compared with their purchase in case that failed when it was saved: `updated` and `removed` name what changes. One call makes at most 500 proposals, the oldest first: when `left` is above 0, send the same body again.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CatchUpIn`](modelle.md#catchupin).
- **Response `200`:** [`CatchUpOut`](modelle.md#catchupout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `422` when the end is before the start.

### GET /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}

Reads a proposal with receipt, split and, while it is open, the transactions of the bank that have its amount.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a proposal of another club.

### GET /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/candidates

Lists the entries an open proposal may be part of already: at most 100 from 30 days before to 90 days after the purchase, those over the same amount first. The list is empty once it is done.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** list of [`ProposalEntryOut`](modelle.md#proposalentryout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a proposal of another club.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/reject

Rejects an open proposal. It stays rejected, even when the purchase changes afterwards.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ProposalRejectIn`](modelle.md#proposalrejectin).
- **Response `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a proposal of another club, `409` when the proposal is not open any more or has changed since `version`, `422` without a reason or with more than 200 characters.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/reopen

Takes a rejection back. The proposal is open again and has the state the purchase has today.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a proposal of another club, `409` when it is not rejected.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/confirm

Confirms that somebody has seen the change after booking. The entry stays as it is, the proposal is `accepted` again. With `attach_document` the new receipt of the purchase joins the entry.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ProposalConfirmIn`](modelle.md#proposalconfirmin).
- **Response `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a proposal of another club, `409` when it is not `changed` or has changed since `version`, and with `attach_document` when the entry takes no receipt any more.

### POST /api/v1/g/{slug}/accounting/proposals/{accounting_proposal_id}/link

Links an open proposal with an entry that is there already, for example when one invoice covers several purchases. The amounts may differ. Only for an expense claim the entry has to hold enough, together with the other claims it already pays. The receipt of the purchase joins the entry while it still takes one.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ProposalLinkIn`](modelle.md#proposallinkin).
- **Response `200`:** [`ProposalOut`](modelle.md#proposalout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a proposal of another club, `409` when the proposal is not open any more or has changed since `version`, `422` when the club does not have the entry, it is reversed or the money goes the other way or is not enough for the claim.

### GET /api/v1/g/{slug}/accounting/my-expenses

Lists the own expense claims (#699), the newest first. Every member holds the permission, the right to read the books is not needed. A claim goes through the states of [`ExpenseStatus`](modelle.md#expensestatus).

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`MyExpensesOut`](modelle.md#myexpensesout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/my-expenses

Hands in a claim with its receipt. It gets a running number (`AL-00017`) that is never given again, not even after the claim was deleted, and waits for the treasurer, who gets a mail once a day. The receipt counts towards the storage of the account.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB), `amount` (decimal greater than 0, required), `spent_on` (day on the receipt, today at the latest, required), `purpose` (text, 1 to 200 characters, required), `cost_center_id` (UUID), `iban` (text, empty takes the remembered one), `account_holder` (text, at most 70 characters, empty takes the name of the member), `donate` (boolean, the member does without the money), `remember` (boolean, keep IBAN and account holder for the next time) and `client_id` (UUID, chosen by the app, so sending again creates nothing twice).
- **Response `201`:** [`MyExpenseOut`](modelle.md#myexpenseout). `200` with the existing claim when the member has already handed in one with this `client_id`; nothing changes then, even when other values are sent.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group, `409` with error code `quota_exceeded` when the storage of the account is full, with `client_id_taken` when the `client_id` belongs to the claim of somebody else, and for an IBAN without `DATA_ENCRYPTION_KEY`, `422` for invalid values, an empty or too large file or another file type, `429` for too many uploads.

### GET /api/v1/g/{slug}/accounting/my-expenses/sync

What has changed in the own claims since the last sync (#706), so the app shows them with their state offline. It hears nothing of the claims of others, not even for who may read the whole books. Bank data is missing, only `GET …/my-expenses/{accounting_expense_claim_id}` answers it. The flow is described in [Handing in a claim, also without a network](ablaeufe.md#handing-in-a-claim-also-without-a-network).

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Query:** `since` and `limit` as in [`GET …/accounting/sync`](#get-apiv1gslugaccountingsync). The cursor is good for this route only.
- **Response `200`:** [`MyExpensesSyncOut`](modelle.md#myexpensessyncout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group, `410` with error code `cursor_expired` as there, `422` for a `limit` out of range.

### GET /api/v1/g/{slug}/accounting/my-expenses/cost-centers

Lists what a claim can be for: groups and projects with a cost center. Projects the member does not see and free cost centers are missing.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `200`:** [`ExpenseCentersOut`](modelle.md#expensecentersout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group.

### GET /api/v1/g/{slug}/accounting/my-expenses/payout-details

Reads the bank data the server keeps for the next claim, the IBAN masked.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `200`:** [`PayoutDetailsOut`](modelle.md#payoutdetailsout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/payout-details

Forgets the remembered bank data. Claims that were handed in keep theirs.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts

Lists the own drafts of expense claims (#707), the last changed first. A draft may be incomplete, also without a receipt. Only the member sees it; neither the treasurer nor the sync nor an export knows it.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `200`:** [`MyExpenseDraftsOut`](modelle.md#myexpensedraftsout), at most 50 entries.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group.

### POST /api/v1/g/{slug}/accounting/my-expenses/drafts

Creates a draft. The receipt follows with `PUT …/file`. Bank data only belong to handing it in.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** [`ExpenseDraftIn`](modelle.md#expensedraftin).
- **Response `201`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off or for who is no member of the group, `409` with 50 drafts already, `422` for invalid values or a day in the future.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Reads an own draft.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else.

### PATCH /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Changes a draft. Fields left out stay.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** [`ExpenseDraftPatch`](modelle.md#expensedraftpatch).
- **Response `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else, `409` when the draft has changed since `version`, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}

Deletes a draft with its receipt.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else.

### GET /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file

Sends the receipt of a draft, with `Range` as `206` in parts.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Parameters:** `download` (boolean, default `false`): `true` sends the file to be saved instead of shown.
- **Response `200`:** the file as `application/pdf`, `image/jpeg` or `image/png`.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else or without a receipt.

### PUT /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/file

Adds the receipt or replaces it.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB) and `version` (number, state the client saw).
- **Response `200`:** [`MyExpenseDraftOut`](modelle.md#myexpensedraftout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else, `409` with the error code `quota_exceeded` when the storage of the account is full, or when the draft has changed since `version`, `422` for an empty or too large file or another file type, `429` for too many uploads.

### POST /api/v1/g/{slug}/accounting/my-expenses/drafts/{accounting_expense_draft_id}/submit

Hands a draft in: it becomes an expense claim with the same receipt and leaves the drafts. Without a receipt this does not work. The id of the draft is the `client_id` of the claim afterwards, so a second call returns the same claim.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** [`ExpenseDraftSubmitIn`](modelle.md#expensedraftsubmitin). Without `iban` the remembered bank data count.
- **Response `201`:** [`MyExpenseOut`](modelle.md#myexpenseout), `200` with the same claim when the draft was handed in already.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a draft of somebody else, `409` when the draft has changed since `version` or for an IBAN without `DATA_ENCRYPTION_KEY`, `422` when receipt, amount, day or purpose are missing or the IBAN is invalid. The server refuses bank data from an AI assistant with `403`.

### GET /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Reads an own claim.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a claim of somebody else.

### PATCH /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Changes a claim while nobody has approved it. In `question` it needs an `answer`, it is `submitted` again then.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** [`MyExpensePatch`](modelle.md#myexpensepatch).
- **Response `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a claim of somebody else, `409` when the claim changed since `version` or has moved on, `422` for invalid values or without an answer to a question. The server refuses bank data from an AI assistant with `403`.

### DELETE /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}

Deletes a claim with its receipt while nobody has approved it, or once it is rejected.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a claim of somebody else, `409` when it is approved already.

### GET /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file

Sends the receipt, with `Range` in parts as `206`.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Parameters:** `download` (boolean, default `false`): `true` sends the file to save instead of to show.
- **Response `200`:** the file as `application/pdf`, `image/jpeg` or `image/png`.
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a claim of somebody else.

### PUT /api/v1/g/{slug}/accounting/my-expenses/{accounting_expense_claim_id}/file

Replaces the receipt while nobody has approved the claim. An open question stays open.

- **Role:** member with `buchhaltung.auslagen` (in every standard role). **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB) and `version` (number, the version the client saw).
- **Response `200`:** [`MyExpenseOut`](modelle.md#myexpenseout).
- **Errors:** `403` without `buchhaltung.auslagen`, `404` when the module is off, for who is no member of the group or for a claim of somebody else, `409` with error code `quota_exceeded` when the storage of the account is full, when the claim changed since `version` or is approved already, `422` for an empty or too large file or another file type, `429` for too many uploads.

### GET /api/v1/g/{slug}/accounting/expense-sheet.pdf

Draws the blank sheet for expenses on paper (#1429) in the print design of the group, with the name of the legal entity whose books the group keeps, room for the receipt and the details the form of the app asks for as well. Hint and footer are settings of the books. The treasurer enters the completed sheet with `POST …/accounting/expenses`.

- **Role:** member with `buchhaltung.auslagen`, `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben`. **Module:** `buchhaltung`.
- **Response `200`:** the PDF (`application/pdf`), `Content-Disposition: inline`, `Cache-Control: private, no-store`.
- **Errors:** `403` without any of the four permissions, `404` with the module switched off, `429` above the `slips` limit (30 per 60 seconds and user).

### GET /api/v1/g/{slug}/accounting/expenses

Lists the claims of the club (#699). What waits for something is listed oldest first, else newest first. Whoever only holds `buchhaltung.freigeben` sees just what waits for the second approval, and no bank data.

- **Role:** member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben`. **Module:** `buchhaltung`.
- **Parameters:** `tab` ([`ExpenseTab`](modelle.md#expensetab), default `all`), `q` (text, at most 100 characters: member, purpose or number).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`ExpensesOut`](modelle.md#expensesout).
- **Errors:** `403` without any of the three permissions, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/expenses

Enters a claim for a member who brings the receipt on paper. The member can be of any group of the club.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB), `user_id` (UUID of the member, required), `amount` (decimal greater than 0, required), `spent_on` (day on the receipt, today at the latest, required), `purpose` (text, 1 to 200 characters, required), `cost_center_id` (UUID), `iban` (text, empty takes the remembered one), `account_holder` (text, at most 70 characters, empty takes the name of the member), `donate` (boolean, the member does without the money).
- **Response `201`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` with error code `quota_exceeded` when the storage of the account is full, and for an IBAN without `DATA_ENCRYPTION_KEY`, `422` for invalid values, an empty or too large file or another file type, `429` for too many uploads.

### GET /api/v1/g/{slug}/accounting/expenses/members

Lists who a claim can be entered for: the members of all groups of the club by name.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`ExpenseMembersOut`](modelle.md#expensemembersout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}

Reads a claim. Only who holds `buchhaltung.buchen` gets the full IBAN, never an AI assistant.

- **Role:** member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben`. **Module:** `buchhaltung`.
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without any of the three permissions, `404` when the module is off or for a claim one does not see.

### PATCH /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}

Corrects a claim while it is not approved.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpensePatch`](modelle.md#expensepatch).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, `422` for invalid values. The server refuses bank data from an AI assistant with `403`.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file

Sends the receipt, with `Range` in parts as `206`.

- **Role:** member with `buchhaltung.lesen`, `buchhaltung.buchen` or `buchhaltung.freigeben`. **Module:** `buchhaltung`.
- **Parameters:** `download` (boolean, default `false`): `true` sends the file to save instead of to show.
- **Response `200`:** the file as `application/pdf`, `image/jpeg` or `image/png`.
- **Errors:** `403` without any of the three permissions, `404` when the module is off or for a claim one does not see.

### PUT /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/file

Replaces the receipt while the claim is not approved.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** `multipart/form-data` with `file` (file, required: PDF, JPEG or PNG, at most 10 MB) and `version` (number, the version the client saw).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` with error code `quota_exceeded` when the storage of the account is full, when the claim changed since `version` or is approved already, `422` for an empty or too large file or another file type, `429` for too many uploads.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/ask

Asks the member. The claim is in `question` until they answer, and they get a mail.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpenseQuestionIn`](modelle.md#expensequestionin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, `422` without a question.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve

Approves a claim and says what it is booked on. From `second_approval_from` of the settings on it then waits for a second person (`second_approval`), else for its money (`approved`). When the member does without the money it is `donated` and done.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpenseApproveIn`](modelle.md#expenseapprovein).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, or when the member does without the money and their user account is gone (no donation would come of it), `422` for a ledger account that is no expense or asset, or an unknown cost center.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/approve-second

Gives the second approval. It cannot be who approved first or who gets the money. With this permission alone one does not see the claim afterwards, the answer shows it once more.

- **Role:** member with `buchhaltung.freigeben`, no AI assistant. **Module:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.freigeben` and for an AI assistant, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, or when the member does without the money and their user account is gone (no donation would come of it) or for the same person.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-back

Takes the approval back while the claim is in no payment file and not booked. It is `submitted` again.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/reject

Rejects a claim before it is approved. The member gets the reason by mail, the bank data is deleted. Whoever only holds `buchhaltung.freigeben` rejects just what waits for the second approval.

- **Role:** member with `buchhaltung.buchen` or `buchhaltung.freigeben`. **Module:** `buchhaltung`.
- **Body:** [`ExpenseRejectIn`](modelle.md#expenserejectin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without either permission, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, `422` without a reason.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/pay

Records that the money was transferred by hand. It makes a draft of an entry, the claim is `reimbursed`. When the debit is in an imported statement already, [`POST …/accounting/entries`](#post-apiv1gslugaccountingentries) with `proposal_id` and `bank_transaction_ids` makes the entry instead.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpensePayIn`](modelle.md#expensepayin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on, `422` for an unknown money account, a day in the future or without an open fiscal year.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/take-out

Takes a claim out of its payment file, for example because the bank refused the transfer. It is `approved` again. The payment file then has a new `reference` and a new `created_at` (#1261), without any claim left it is gone.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpenseVersionIn`](modelle.md#expenseversionin).
- **Response `200`:** [`ExpenseOut`](modelle.md#expenseout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `409` when the claim changed since `version` or has moved on.

### GET /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events

Returns the history of a claim (kind `buchhaltung.expense`), newest first. It never holds an IBAN.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `event` (text, at most 32 characters, only this event).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a claim one does not see, `422` for an invalid `page`.

### POST /api/v1/g/{slug}/accounting/expenses/{accounting_expense_claim_id}/events

Adds a correction to the history of a claim (`event` = `correction`). Earlier events and the claim itself stay unchanged.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Response `201`:** [`EventOut`](modelle.md#eventout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a claim one does not see, `422` for an empty note or more than 2000 characters.

### GET /api/v1/g/{slug}/accounting/expense-payments

Lists the payment files whose claims are still on their way, the oldest first.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`ExpensePaymentsOut`](modelle.md#expensepaymentsout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/expense-payments

Puts approved claims into a payment file (SEPA, `pain.001.001.09`) for the online banking, they are `handed_over` then. Tutti itself transfers nothing. The next imported statement finds the debit and books the claims as reimbursed.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpensePaymentIn`](modelle.md#expensepaymentin).
- **Response `201`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` when a claim is not `approved` any more or has no IBAN, or the IBANs cannot be read, `422` for a money account without an IBAN or a day outside the next 15. For an expense, `errors` names `expense_ids`.

### GET /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}

Reads a payment file: account, day, number and sum.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a payment file of another club.

### GET /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/file

Sends the file for the bank. It holds the bank data of the members and is made anew every time, the server does not store it. Downloading it again gives the same file: name and IBAN of the club stay those of the day it was made, also when the money account changes afterwards (#1060). Only when a claim is taken out it is another file with a new id (`MsgId`, `PmtInfId`, e.g. `TUTTI-260520-ABCDEFGH-2`) and time (#1261).

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** the file as `application/xml` to save.
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off or for a payment file of another club, `409` as soon as one of its claims is not on its way any more (the file is carried out then), or when an IBAN is missing or cannot be read.

### POST /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}/book

Records that the bank has carried the file out, for clubs that import no statements. Every claim gets a draft of an entry.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`ExpensePaymentBookIn`](modelle.md#expensepaymentbookin).
- **Response `200`:** [`ExpensePaymentOut`](modelle.md#expensepaymentout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a payment file of another club, `409` when nothing in it is on its way any more, `422` for a day in the future or without an open fiscal year.

### DELETE /api/v1/g/{slug}/accounting/expense-payments/{accounting_expense_payment_id}

Gives a payment file up, its claims are `approved` again, reimbursed ones stay reimbursed. When the payment file remains because of them, it then has a new `reference` and a new `created_at` (#1261), else it is gone. Only when it was not released at the bank, else the money would be sent twice.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a payment file of another club.

### GET /api/v1/g/{slug}/accounting/donors

Lists who gave something to the club (#700) by name, with number and sum of the donations.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `q` (name, city or email address).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`DonorsOut`](modelle.md#donorsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/donors

Enters a donor, with name and address or linked to a person of the member register. Linking needs the right to read the register.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonorIn`](modelle.md#donorin).
- **Response `201`:** [`DonorOut`](modelle.md#donorout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` when the person is a donor already, `422` without name and person or for invalid values.

### GET /api/v1/g/{slug}/accounting/donors/people

Lists the people of the register who are no donor yet.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `200`:** [`DonorPeopleOut`](modelle.md#donorpeopleout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off.

### GET /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Reads a donor.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`DonorOut`](modelle.md#donorout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a donor of another club.

### PATCH /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Changes a donor. Receipts issued before keep the former name and address.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonorPatch`](modelle.md#donorpatch).
- **Response `200`:** [`DonorOut`](modelle.md#donorout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donor of another club, `409` when it changed since `version`, `422` for invalid values.

### DELETE /api/v1/g/{slug}/accounting/donors/{accounting_donor_id}

Deletes a donor without donations and receipts.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donor of another club, `409` while there are donations or receipts.

### GET /api/v1/g/{slug}/accounting/donations

Lists the donations with their sum, the newest first. Money can only be confirmed once it is booked.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `year` (calendar year), `state` ([`DonationState`](modelle.md#donationstate)), `kind` ([`DonationKind`](modelle.md#donationkind)), `donor_id`, `entry_id`, `q` (donor, purpose, thing, number of the donation receipt or an amount, with `~50` also amounts nearby).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`DonationsOut`](modelle.md#donationsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/donations

Enters a donation. For a credit of the bank that is not booked yet there is `POST …/bank-transactions/{bank_transaction_id}/donation`. A waived expense becomes a donation by itself once the treasurer approves the claim.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationIn`](modelle.md#donationin).
- **Response `201`:** [`DonationOut`](modelle.md#donationout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off, `409` when the entry does not fit or does not hold enough any more, `422` for invalid values, also when the money came in in another year than `donated_on` and more than 31 days away from it. The nearest of `booked_on`, `service_date` and `document_date` of the entry counts.

### GET /api/v1/g/{slug}/accounting/donations/entries

Lists income on ledger accounts for donations that is not fully used by donations yet.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `donation_id` (only entries that hold enough for this donation; its own is always there).
- **Response `200`:** [`DonationEntriesOut`](modelle.md#donationentriesout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a donation of another club, `422` for an invalid id.

### GET /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Reads a donation.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`DonationOut`](modelle.md#donationout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a donation of another club.

### PATCH /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Changes a donation without a valid receipt. With one the receipt has to be cancelled first.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationPatch`](modelle.md#donationpatch).
- **Response `200`:** [`DonationOut`](modelle.md#donationout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donation of another club, `409` when it is confirmed or changed since `version`, `422` for invalid values, also when the money came in in another year than `donated_on` and more than 31 days away from it. The nearest of `booked_on`, `service_date` and `document_date` of the entry counts.

### DELETE /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}

Deletes a donation that was never confirmed. Its entry stays.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donation of another club, `409` when there is a receipt, also a cancelled one.

### PUT /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/entry

Says with which entry the money is booked, also for a confirmed donation, e.g. after its entry was corrected.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationEntryIn`](modelle.md#donationentryin).
- **Response `200`:** [`DonationOut`](modelle.md#donationout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donation of another club, `409` when the entry does not fit or the donation changed since `version`, `422` for invalid values, also when the money came in in another year than `donated_on` and more than 31 days away from it. The nearest of `booked_on`, `service_date` and `document_date` of the entry counts.

### POST /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/receipt

Issues the receipt for one donation. It gets the next number in the year of the donation, the PDF counts for the storage of the account. An AI assistant cannot do it, the club is liable for wrong receipts.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Response `201`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off or for a donation of another club, `409` while something is missing at the club, the donor or the donation (`blocked` says what), and with error code `quota_exceeded` when the storage is full.

### GET /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/events

History of the donation: created, changed, confirmed, cancelled, sent.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `event` (only this kind).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`EventPageOut`](modelle.md#eventpageout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a donation of another club, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/donations/{accounting_donation_id}/events

Adds a correction to the history.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`CorrectionInput`](modelle.md#correctioninput).
- **Response `201`:** [`EventOut`](modelle.md#eventout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off or for a donation of another club, `422` for an empty note or more than 2000 characters.

### GET /api/v1/g/{slug}/accounting/donation-receipts

Lists the donation receipts (#700), with the cancelled ones.

**Breaking change (#1285):** `period_start` and `period_end` are called `starts_on` and `ends_on`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `year` (year of the donations), `donor_id`, `q` (donor or number).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`DonationReceiptsOut`](modelle.md#donationreceiptsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/donation-receipts

Issues what is missing for a year: a collective receipt for every donor with several donations of money, else a single one, and one for each thing. What cannot be confirmed is in `skipped` with the reason. An AI assistant cannot do it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationReceiptsIn`](modelle.md#donationreceiptsin).
- **Response `201`:** [`DonationReceiptsIssuedOut`](modelle.md#donationreceiptsissuedout).
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off, `409` while the club may not confirm anything, and with error code `quota_exceeded` when the storage is full, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/donation-receipts/file

Sends all valid receipts of a year in one PDF, for printing.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `year` (required).
- **Response `200`:** the PDF to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and when there is none for the year, `409` when a file is missing or was changed, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/donation-receipts/mail

Sends all receipts of a year that were not sent yet and are valid without a signature by hand. An AI assistant cannot do it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationReceiptsMailIn`](modelle.md#donationreceiptsmailin).
- **Response `200`:** [`DonationReceiptsMailedOut`](modelle.md#donationreceiptsmailedout).
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off, `409` without a mail relay, `422` for invalid values.

### GET /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}

Reads a receipt.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a receipt of another club.

### GET /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/file

Sends the PDF exactly as it was issued.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** the PDF to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a receipt of another club, `409` when the file is missing or was changed.

### POST /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/cancel

Cancels a receipt. It stays with its number, its donations can be changed and confirmed again. The original has to be asked back. An AI assistant cannot do it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationReceiptCancelIn`](modelle.md#donationreceiptcancelin).
- **Response `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off or for a receipt of another club, `409` when it is cancelled already, `422` without a reason.

### POST /api/v1/g/{slug}/accounting/donation-receipts/{accounting_donation_receipt_id}/mail

Sends a receipt by mail, also again. Only possible when it is valid without a signature by hand. An AI assistant cannot do it.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`DonationReceiptMailIn`](modelle.md#donationreceiptmailin).
- **Response `200`:** [`DonationReceiptOut`](modelle.md#donationreceiptout).
- **Errors:** `403` without `buchhaltung.buchen` and for an AI assistant, `404` when the module is off or for a receipt of another club, `409` when it is cancelled, needs a signature or there is no mail relay, `422` without a valid email address.

### GET /api/v1/g/{slug}/accounting/locking

Reads up to which day the books are locked (#695), which months are open, what can be done to the fiscal years and what the last check found. Locked means: up to this day nothing can be entered, changed or deleted any more, not even directly in the database.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`LockingOut`](modelle.md#lockingout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/locking

Locks everything up to a day for good, as a rule up to the end of a month. The server compares the receipts of the period with their checksums. There is no way back, afterwards a reversal corrects mistakes. An assistant (MCP) may not do this.

- **Role:** member with `buchhaltung.festschreiben`. **Module:** `buchhaltung`.
- **Body:** [`LockIn`](modelle.md#lockin).
- **Response `200`:** [`LockedOut`](modelle.md#lockedout).
- **Errors:** `403` without `buchhaltung.festschreiben` or for an assistant, `404` when the module is off, `409` when the day is locked already or in no fiscal year, there are still drafts up to it, the file of a receipt is missing or changed, an opening balance is missing or is not the closing balance of the year before, `422` for today or a day in the future.

### POST /api/v1/g/{slug}/accounting/integrity

Checks that the audit log and the locked entries are unchanged, on request also the files of the receipts of a fiscal year. Tutti does the same every night (without the files). Nothing in the books changes, only the result is stored.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Body:** [`IntegrityIn`](modelle.md#integrityin).
- **Response `200`:** [`IntegrityOut`](modelle.md#integrityout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off or for a fiscal year of another club, `429` after ten checks in ten minutes.

### GET /api/v1/g/{slug}/accounting/audits

Lists the audits of the club (#704), the open questions to the treasurer and, for somebody with `buchhaltung.pruefen`, who can audit.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingAuditsOut`](modelle.md#accountingauditsout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off.

### POST /api/v1/g/{slug}/accounting/audits

Starts an audit of a fiscal year or a part of it. The period must not end in the future and has to hold booked entries. The auditors are one or two people out of `candidates`.

- **Role:** member with `buchhaltung.pruefen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingAuditIn`](modelle.md#accountingauditin).
- **Response `201`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Errors:** `403` without `buchhaltung.pruefen`, `404` when the module is off and for a fiscal year of another club, `409` when an audit of a part of the period is going on or nothing is booked in it, `422` for a period outside the fiscal year or in the future and for a person who cannot audit. For a person, `errors` names `auditor_ids`.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}

Reads an audit with its samples, questions and objections. While it is open, `check` tells what stands out in the books of the period: missing numbers, entries without a receipt, reversals, later changes, the money accounts beside the bank statement and the check of the audit log.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for an audit of another club.

### DELETE /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}

Deletes an open audit with all its marks. The audit log of the books keeps that it existed. Its auditors may delete it, and who started it while nothing is noted. When none of its auditors can go on, everybody with `buchhaltung.pruefen` may. An assistant (MCP) may not.

- **Role:** member with `buchhaltung.pruefen`. **Module:** `buchhaltung`.
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.pruefen` or for somebody who is not an auditor of this audit or may enter bookings by now, `404` when the module is off and for an audit of another club, `409` once it is closed.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/samples

Draws a sample: a number of random entries, or all from an amount on. The seed of a random draw is stored, so it can be repeated. A sample cannot be taken back.

- **Role:** member with `buchhaltung.pruefen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingAuditSampleIn`](modelle.md#accountingauditsamplein).
- **Response `201`:** [`AccountingAuditSampleOut`](modelle.md#accountingauditsampleout), its entries are at `GET …/entries?show=sample`.
- **Errors:** `403` without `buchhaltung.pruefen` or for somebody who is not an auditor of this audit or may enter bookings by now, `404` when the module is off and for an audit of another club, `409` once it is closed, `422` when both values are missing or given or no entry is that large.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries

Lists the booked entries of the period by number with what the auditors noted, 50 per page.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `show` ([`AuditShow`](modelle.md#auditshow), default `all`).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AccountingAuditEntriesOut`](modelle.md#accountingauditentriesout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for an audit of another club, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/mark

Notes what an auditor thinks of an entry. The entry itself does not change. An assistant (MCP) may only send `question`, and only while the entry is neither checked nor objected to.

- **Role:** member with `buchhaltung.pruefen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingAuditMarkIn`](modelle.md#accountingauditmarkin).
- **Response `200`:** [`AccountingAuditMarkOut`](modelle.md#accountingauditmarkout), `null` when nothing is left after taking it back.
- **Errors:** `403` without `buchhaltung.pruefen` or for somebody who is not an auditor of this audit or may enter bookings by now and for an assistant, `404` when the module is off and for an audit of another club or an unknown entry, `409` once it is closed, for an entry outside the period, when it was changed or something else was noted meanwhile, `422` without a text for `question` and `finding` and for `answered`.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/entries/{accounting_entry_id}/answer

Answers an open question of the auditors. Question and answer are printed in the audit report.

- **Role:** member with `buchhaltung.buchen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingAuditAnswerIn`](modelle.md#accountingauditanswerin).
- **Response `200`:** [`AccountingAuditMarkOut`](modelle.md#accountingauditmarkout).
- **Errors:** `403` without `buchhaltung.buchen`, `404` when the module is off and for an audit of another club or an unknown entry, `409` once it is closed, when no question is open or something else was noted meanwhile, `422` without a text.

### POST /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/close

Closes an audit with the audit report. Nobody can change it afterwards, not even the app admin; a new audit stays possible. An assistant (MCP) may not do this.

- **Role:** member with `buchhaltung.pruefen`. **Module:** `buchhaltung`.
- **Body:** [`AccountingAuditCloseIn`](modelle.md#accountingauditclosein).
- **Response `200`:** [`AccountingAuditDetailOut`](modelle.md#accountingauditdetailout).
- **Errors:** `403` without `buchhaltung.pruefen` or for somebody who is not an auditor of this audit or may enter bookings by now and for an assistant, `404` when the module is off and for an audit of another club, `409` once it is closed, while no entry was checked or when something was noted meanwhile, `409` with `quota_exceeded` when no storage is left, `422` for `no_discharge` without findings.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/report

Returns the audit report as a PDF. While the audit is open it is a preview with the figures of now, afterwards always the same file.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** PDF to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for an audit of another club, `409` when the stored file is missing or was changed, `429` above the limit `export`.

### GET /api/v1/g/{slug}/accounting/audits/{accounting_audit_id}/receipts

Returns all receipts of the period as a ZIP, named by the number of the entry, with the list `_belege.csv`.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Response `200`:** ZIP to save.
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off and for an audit of another club, `429` above the limit `books_check` (shared with the check of the books).

### GET /api/v1/g/{slug}/accounting/audit-log

Reads the audit log of the books, the newest row first, 50 per page: who booked, changed, reversed, locked or closed what. Drafts are not part of it. Every row carries a checksum over itself and the row before, none can be changed or deleted.

- **Role:** member with `buchhaltung.lesen`. **Module:** `buchhaltung`.
- **Parameters:** `object_id` (UUID, only rows about this entry, receipt or fiscal year).
- **Pages:** `page` and `per_page`, see [Conventions](README.md#conventions)
- **Response `200`:** [`AuditLogOut`](modelle.md#auditlogout).
- **Errors:** `403` without `buchhaltung.lesen`, `404` when the module is off, `422` for invalid values.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/close

Closes a fiscal year for good. Its closing balances become the opening balances of the next one, which is added when needed. An assistant (MCP) may not do this.

- **Role:** member with `buchhaltung.festschreiben`. **Module:** `buchhaltung`.
- **Response `200`:** [`LockingOut`](modelle.md#lockingout).
- **Errors:** `403` without `buchhaltung.festschreiben` or for an assistant, `404` when the module is off or for a fiscal year of another club, `409` when it is closed already or not locked to its last day, the year before is still open or the next one starts with other balances.

### POST /api/v1/g/{slug}/accounting/setup/fiscal-years/{fiscal_year_id}/delete-expired

Deletes the oldest fiscal year with its entries, receipts, statements, history and old rows of the audit log once its retention period is over (ten years after the end of the calendar year). A receipt that a later year still needs stays. An assistant (MCP) may not do this.

- **Role:** member with `buchhaltung.festschreiben`. **Module:** `buchhaltung`.
- **Body:** [`ExpiredYearIn`](modelle.md#expiredyearin).
- **Response `204`:** no content.
- **Errors:** `403` without `buchhaltung.festschreiben` or for an assistant, `404` when the module is off or for a fiscal year of another club, `409` while the period is running, when it is not the oldest one, not closed, or a reversal of it is not locked yet, `422` for a wrong name.
