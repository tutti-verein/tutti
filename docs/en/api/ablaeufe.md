# Flows

Typical flows for the app, each with the calls in the right order. Details on every call are in [endpunkte.md](endpunkte.md), the basics in the [README](README.md).

## Adding a server and signing in

The app has no fixed server. Every installation is its own server (self-hosted); the app distinguishes them only by their address.

1. The user enters the address (`https://noten.example.org`) or scans a QR code that contains it. The app adds a missing `https://` and removes a path or a trailing `/`. The setup code on the profile page of the web interface contains `<BASE_URL>/app` (public page with instructions, image at `/app/qr.svg`) and is treated like an entered address: The path `/app` is dropped, continue with `GET /api/v1/server`. If the app already knows the server, it creates nothing new and only switches to that server if needed.
2. `GET <adresse>/api/v1/server` without a token. If the server does not respond with `200` and a valid [`ServerInfo`](modelle.md#serverinfo), there is no Tutti there or the API is off (`404`). If `v1` is not in `api_versions`, the app does not match the server.
3. Load the discovery document from `discovery_url`. Its `issuer` must equal `ServerInfo.issuer`, otherwise the app aborts.
4. Sign in with authorization code and PKCE: `authorization_endpoint` from the discovery, `client_id` and `scopes` from `ServerInfo` (always take the scopes from there, never hard-code them in the app; they differ by provider), redirect to the app's fixed scheme (`tutti://oauth`, hard-coded in the app; `ServerInfo.app_redirect_uri` returns the same value; if it differs, the app shows a notice instead of starting the sign-in). The operator must register this URI at the identity provider as the redirect URI of the app client, otherwise the provider rejects the sign-in. Authelia is ruled out for the apps because it only permits `http`/`https` as redirect URI. Redeem the code at the `token_endpoint`.
5. `GET /api/v1/ping` with the access token checks the sign-in; then continue with “Getting started and navigation”. If it responds `401`, the audience does not match: The operator must set `OIDC_API_AUDIENCE` to the `aud` of the tokens of their provider.

The app stores per server the address, `ServerInfo`, and the tokens in the keychain and queries `GET /server` anew on every start, because client or features may change. Signing out ends the session at the provider via the `end_session_endpoint` of the discovery, if there is one.

**http and certificates:** The app connects only via `https://` with a valid certificate issued by a trusted authority (for example Let's Encrypt via the reverse proxy). A self-signed certificate only works if the device trusts the authority (install a profile on the device). The app allows `http://` only for addresses on the local network (`localhost`, private IP addresses, `.local`) and warns that tokens are transmitted unencrypted. The same applies to the provider; its `issuer` must be reachable from the app.

## Signing in to the demo

A demo installation (`DEMO_MODE`) does not sign in at the identity provider. The data is fictitious and is reset every night (`DEMO_RESET_HOUR`); uploads are limited.

1. Read `GET /api/v1/server` (steps 1 and 2 above). If `features` contains the value `demo`, this flow follows instead of steps 3 and 4.
2. `GET /api/v1/demo/users` shows the users with `name`, `label`, and `description` for selection.
3. `POST /api/v1/demo/token` with `{"user": "<key>"}` returns the token. The app sends it as usual as `Authorization: Bearer`, and continues with `GET /api/v1/ping` and “Getting started and navigation”.
4. There is no refresh. After `expires_in` (12 hours) or on `401`, the app obtains a new token with step 3, without showing the selection again. Signing out only deletes the token; there is no session at the provider.

After the nightly reset a token remains valid until it expires, but the data is back to its initial state. Without `demo` in `features`, the app never calls the demo endpoints.

## Getting started and navigation

1. Sign in at the identity provider (authorization code with PKCE), store the access token in the keychain.
2. Call `GET /api/v1/me`. If the server responds with `401`, the token is invalid or expired: obtain a new token, retry once, otherwise sign in again. If it responds with `503` (with `Retry-After`), the server cannot reach its sign-in service right now: The token stays in the keychain, the app waits `Retry-After` seconds and repeats the same call. If it responds with `404`, the API is not switched on on this server.
3. Build the group selection from `groups`. Per group, `role` and `modules` determine what the app shows: Without the module `noten` there is no sheet music and no setlists, without `import` no import wizard, and the music librarian functions appear only with `role` = `editor`.
4. Adopt the accent color (`accent`) and profile picture (`avatar_url`); the sheet music list shows `score_columns`.

The app queries `GET /me` on every start and again after returning from the background. Roles and modules can change.

## Searching sheet music and downloading a part

1. `GET /g/{slug}/scores?q=…` for the search, paginated with `page` and `per_page`. While typing, loading the first page is enough.
2. `GET /g/{slug}/scores/{score_set_id}` for the parts. `files[].own` marks the user's own parts; the app shows them first.
3. `GET /g/{slug}/scores/{score_set_id}/files/{file_id}` downloads the PDF; `ScoreFileOut.filename` is the name to save it under.

### Instrumentation and status

1. If `ScoreSetDetail.lineup` has entries, the score set has an instrumentation: The `status` then comes from the parts and cannot be set by hand. `lineup[].missing_parts` names what is missing (`missing` only the numbers of those); the app can display it next to the status. Since #282, parts carry tuning and designation (`tuning`, `part`, for example `Klarinette in B 2`); `part_number` is derived from them and is `null` for `Solo` or `1+2`. Older clients that only know `part_number`, `part_count`, and `missing` continue to work.
2. The music librarian sets the instrumentation with `PUT …/lineup`, or with `POST …/lineup/from-files` from the existing parts. An empty list removes the instrumentation.
3. The app reloads the score set after every change to parts (upload, delete, import); the status changes by itself in the process.

### Correcting a misassigned part

1. The music librarian selects the file in `ScoreSetDetail.files` and sends `PATCH …/files/{file_id}` with the changed fields (`instrument_id`, `tuning`, `part`). `instrument_id` = `null` turns it into Other. The PDF does not need to be uploaded again.
2. The response is the updated `ScoreFileOut`. If the score set has an instrumentation, the `status` changes with it; the app reloads the score set.
3. The offline sync delivers the change with the next `GET /changes`; the file's checksum stays the same.

## Offline folder for a performance

The app downloads in advance the member's parts for a setlist.

1. `GET /g/{slug}/setlists` and choose the desired setlist (`GET /g/{slug}/setlists/{setlist_id}` for details).
2. `GET /g/{slug}/folder/{setlist_id}` returns the pieces with the member's own parts. The app clearly shows pieces in `missing` (“Part missing”), and a member without instruments (`has_instruments` false) gets the hint to enter them in the web interface in the profile.
3. Either download each part individually via its `download_path` (robust, resumable, the app keeps the pieces separate) or the whole folder with `GET /g/{slug}/folder/{setlist_id}/download?format=pdf` (or `zip`) in one go.
4. The app remembers `id` and `size_bytes` per file. If the setlist changes, it calls `/folder/{setlist_id}` again and downloads only new or changed files (new `id`).
5. For forScore, the app downloads `GET /g/{slug}/folder/{setlist_id}/forscore` (`.4ss`) and opens the file in forScore. `pdfs=false` returns only the rows if the PDFs are already on the device. A music librarian uses `part` (key from `…/parts`) to choose the folder of a different part.

## Offline sync

The app keeps score sets and setlists of a group up to date offline and downloads only what has changed.

1. **First sync:** `GET /g/{slug}/changes` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. All pages have `full` true. After the last page, the app removes whatever did not appear in any page and stores the last `cursor`.
2. **Later:** `GET /g/{slug}/changes?since=<cursor>`, again page by page until `has_more` is false. Score sets and setlists in the response replace the stored state entirely; the app removes entries in `deleted`. It stores the cursor after every page it has applied; an interrupted sync resumes there.
3. **Files:** For each score set, all files always arrive with `sha256`. The app stores PDFs under their checksum and downloads only checksums it does not have yet, via `download_path`. It may delete files that no score set names anymore. `sha256` and `size_bytes` describe the stored file and thus the download, as long as the app downloads without `metadata` (default): It may check the checksum of the downloaded file against it. If it wants PDFs with title, composer, and keywords (for example for forScore), it downloads with `?metadata=true`. The copy then has a different checksum and possibly a different size; the app does not check it against `sha256` and uses `sha256` only as a key for unchanged files. It resumes large files with `Range: bytes=<start>-` if a connection drops (response `206`).
4. **Cursor too old:** If the server responds `410` with `code` = `cursor_expired` (no sync for more than 90 days, server reset), the app starts again at step 1.

A sync is worthwhile at startup, after returning from the background, and before a performance. If something changes during a sync, it arrives at the latest with the next sync. `GET /server` lists the value `changes` in `features` if the server supports the sync.

## Editing a setlist (music librarian)

1. Create with `POST /g/{slug}/setlists`, if needed directly with `entries`. The piece search field uses `GET /g/{slug}/scores?q=…`; the `id` of the hit is the `score_set_id` of the entry.
2. Save with `PUT /g/{slug}/setlists/{setlist_id}`: The app sends details and **the whole list** of entries in the order in which it shows them. This makes reordering, adding, and removing a single call and never half-saved.
3. After the performance `POST …/played`. The setlist is then read-only (`409` on `PUT`) but shows the state as it was then. For corrections `POST …/reopen`.
4. `GET …/gema.csv` returns the music sequence for GEMA.

## Import wizard

Only for music librarians and only if the group has switched on the module `import`.

1. **Upload:** `POST /g/{slug}/imports` with one or more PDFs (field `files`). Response: one job per file with `status` = `queued`. If the parts should go into an existing score set, also send `target_score_set_id` (for example from “Import parts” on the score set); the review then offers it first. A forScore setlist export (`.4ss`) takes the same route; `noten.schreiben` is additionally required: It creates a planned setlist and one job per PDF (`source` = `forscore`, `setlist_id`).
2. **Wait:** `GET /g/{slug}/imports/{job_id}` every two to three seconds as long as `status` is `queued` or `running`; `progress` and `message` show the state. On `failed`, `message` gives the reason; the job can then only be removed with `DELETE`.
3. **Review:** On `done`, load `GET …/review` and show the parts found:
   - Page previews via `GET …/pages/{page}/preview.png`
   - Highlight parts with `uncertain` (additionally mark `vision_suggested`)
   - Make instrument and number editable (selection from `instruments`), assign pages to a part or discard them, discard parts
   - Prefill title, composer, and arranger with the suggestions, offer `target_score_sets` and `suggested_piece_id` as the target selection (“add to existing score set”, “to existing piece”, “new piece”), plus a search across all score sets of the group (`GET /g/{slug}/scores?q=…`) so that a score set that the recognition did not suggest can also be chosen
   - For `forscore`, show the details from forScore (key, time signature, tempo, duration, genre, keywords, difficulty). `suggested_piece_id` and `target_score_sets` are fresh on every call; the review of the next part finds the piece of the first
   - On a correction, offer the music librarian “Remember as synonym”, prefilled with the first line of `header_text`
4. **Confirm:** `POST …/confirm` with everything that applies after the review. On `201` the score set is created (`score_set_id`) and the job deleted. On `400` the app shows `detail` and the music librarian corrects; nothing was saved and the job remains.
5. **Cancel:** `DELETE …/{job_id}` discards the job; until then nothing is saved.

A job stays around until it is confirmed or deleted. The app shows open jobs via `GET /g/{slug}/imports`.

## Importing stock from a spreadsheet

Only for music librarians, module `noten`.

1. **Check:** `POST /g/{slug}/stock-import` with the file and **without** `dry_run` (the default is check) and without `mapping`. The response names `headers`, the guessed assignment in `mapping`, and per row the action.
2. **Show and correct the mapping:** The app compares the columns (`headers`) with the fields and lets the user change the mapping. After every change, send the same file again with `mapping` (JSON, field to column index) and still without `dry_run`. The file must be sent along again each time; the server does not keep it.
3. **Show the report:** Show rows with `error` and `skip` with their `messages`; `importable` states how many score sets would be created.
4. **Create:** After confirmation by the music librarian, the same request with `dry_run=false`. `created` gives the number of new score sets; rows with errors stay out. On `409`, an archive number was taken in the meantime, nothing is created, and the app checks again.

## Reconciling a forScore backup with the stock

Only for music librarians (`noten.schreiben`), module `noten`. No score sets are created and the PDFs of an export are not adopted: The reconciliation fills in details of existing pieces and creates setlists as drafts (status `geplant`, type concert).

1. **Read the file:** `POST /g/{slug}/forscore-sync/read` with the `.4sb` or `.4ss` (field `file`). The response contains `source` (the content as JSON), the `libraries`, and suggestions for `library` and `setlists`. The app shows the libraries and setlists for selection.
2. **Dry run:** `POST /g/{slug}/forscore-sync` with `source` (unchanged from step 1), the chosen `library`, and the indexes in `setlists`. `dry_run` is `true` by default; nothing is written. The report gives per work the status (`matched`, `uncertain`, `missing`), candidates, and the fields in `changes`.
3. **Decide:** The app shows the works and lets the user choose per work. The answers go into the next call as `decisions` with the `key` of the work: omit `score_set_id` = automatic assignment, `null` = assign to no score set, a UUID = this score set. `take` names the fields for which forScore's value replaces a differing value in Tutti. Empty fields are always filled. Then dry run again until the report is right.
4. **Write:** the same call with `dry_run: false`. `pieces_changed` gives the changed pieces, `created_setlist_ids` the new draft setlists. Works without a score set remain untouched.

The second call needs only JSON and therefore also works via `call_api` of the MCP server. The MCP server does not transfer the file itself; it goes only via `…/read`. A `400` with `detail` means: not a forScore file, too large, broken `source`, unknown library or setlist, score set of another group. The import wizard rejects `.4sb` without PDFs and refers to this flow.

## Importing inventory from a workbook

Only with `inventar.schreiben`, module `inventar`. Loans are included only with the additional `inventar.ausgeben`.

1. **Check:** `POST /g/{slug}/inventory/import/analyze` with the file (`file`) and without `plan`. The response names per sheet the guessed role and column mapping (`sheets`).
2. **Correct the plan:** The app shows sheets and columns and lets the user change role and mapping. After every change, send the same file again with `plan` (JSON) to `analyze`; the file must be sent along again each time. On `400` the file or the plan is faulty; `detail` gives the reason.
3. **Show the report:** `items` with `action`, `errors`, and `warnings`, `loans`, `maintenance` (rows of the maintenance sheet, entries per item in `items[].maintenance`), `new_categories`. Items with `error` stay out, as do loan and maintenance rows with `error`.
4. **Write:** After confirmation, the same file and the same plan to `POST …/inventory/import/apply`. `outcome` states what was created. On `409` the inventory changed in the meantime, nothing was written, and the app checks again (step 1).

## Recording maintenance

Only with `inventar.schreiben`, module `inventar`, only for items of the own group (shared ones respond with `404`).

1. **Show what is due:** `GET /g/{slug}/inventory/maintenance` returns overdue and due items (`urgency`) and those that are only in repair.
2. **Show entries:** `GET …/inventory/items/{item_id}/maintenance` lists the item's entries.
3. **Record:** `POST …/inventory/items/{item_id}/maintenance`. For completed maintenance or an inspection, send `status` = `done` with `done_on`, optionally `provider`, `cost`, and `next_due_on` (agreed next date). A repair begins with `open`; the item then counts as `in_repair`. On `422` the app shows the `detail`.
4. **Complete:** `PATCH …/inventory/maintenance/{maintenance_id}` with `status` = `done` and `done_on`. Afterwards the item's `last_checked_on` is up to date, `next_check_on` is recalculated, and the repair is ended. The app reloads the item.

## Photos and receipts on an item

Everyone with `inventar.lesen` sees photos; documents (manual, invoice, inspection report) and all changes only whoever may write to the item (`inventar.schreiben` in the item's `permissions`, level `write` when shared). Module `inventar`.

1. **Display:** `ItemOut.attachments` already contains the attachments the member may see. The app shows the cover image (`is_cover`) in lists via `preview_url`, the full image via `file_url` (both with bearer token, `Range` possible, `Cache-Control: private, max-age=86400`). `sha256` shows whether a cached file is still valid.
2. **Upload a photo:** `POST …/inventory/items/{item_id}/attachments` as `multipart/form-data` with `file` and `kind` = `photo`. The app sends the photo as it is (including HEIC): The server rotates it upright, removes EXIF and GPS, downsizes to at most 4000 pixels, and turns HEIC into JPEG. The first photo becomes the cover image. Upload several photos one after another, one file per call.
3. **Purchase receipt:** Upload the invoice as `kind` = `document` with `purchase_receipt` = `true` (PDF or image). An earlier receipt loses the marking. The purchase data in `purchase` shows it via `receipt_filename`, `receipt_content_type`, `receipt_size_bytes`, and `receipt_attachment_id`. Mark or unmark afterwards with `PATCH …/attachments/{attachment_id}` and `purchase_receipt`.
4. **Arrange:** `PATCH` with `title`, `position`, `is_cover` = `true` (different cover image), or `maintenance_id` (assign the attachment to a maintenance entry, only in the primary group, `403` when shared). `DELETE` removes an attachment; for a cover image the next photo takes over.
5. **Errors:** `409` with `code` = `quota_exceeded` (storage full, the app points this out), `422` with `detail` (file unreadable or not allowed, 50 attachments reached), `429` above the “upload” limit (`Retry-After`).
6. **Offline:** Every change to an attachment gives the item a new change number, so it returns with its current `attachments` in the next `GET …/inventory/changes`. The app downloads the files themselves on demand via `file_url`. Uploading and changing work only online.

## Syncing inventory offline

The app keeps the items that the group sees (own and shared, including retired) and the group's categories available offline, for scanning and checking without a network. It needs `inventar.lesen`, module `inventar`. The flow corresponds to the [offline sync](#offline-sync) of sheet music.

1. **Full sync:** `GET /g/{slug}/inventory/changes` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. The pages have `full` true: first the categories, then all items by `id`.
2. **Clean up:** After the last page (`full` true, `has_more` false), the app deletes everything local that the full sync did not name and stores the last `cursor`.
3. **Deltas:** `GET …/inventory/changes?since=<cursor>`, again page by page until `has_more` is false. Items and categories in the response replace the stored state entirely. The app stores the cursor after every page it has applied; an interrupted sync resumes there.
4. **Deleted:** The app removes entries in `deleted`. They mean “gone for this group”: deleted, moved to another group, or no longer shared (also because it moved to a category without sharing); for categories, deleted. The app does not distinguish the reasons. `loan.overdue` depends on the date and goes stale without a change; offline the app derives it from `issued_until`.
5. **When an item comes back:** when it is changed, issued, or taken back, receives maintenance, a part joins or leaves its set, or its category is renamed.
6. **Cursor too old or invalid:** If the server responds `410` with `code` = `cursor_expired` (no sync for more than 90 days, sharing, module switch, account change, or name of a partner group changed, group permissions changed, cursor unreadable), the app starts again at step 1.

Writing stays online with the existing routes (items, issue, maintenance, and so on); the app reloads the item afterwards or waits for the next sync. `permissions` and `purchase` of the items follow the permissions at the time of the sync; if the group's permissions change, `410` arrives. A sync is worthwhile at startup, after returning from the background, and before a stocktaking or an issue by scan.

## Stocktaking

Only with `inventar.schreiben`, module `inventar`, only for own items in use (shared ones are never counted).

1. **Start:** `POST /g/{slug}/inventory/counts` with `area` and/or `location` (both optional). The response contains the list of entries. On `422` (unknown area, nothing to count) the app shows the `detail`.
2. **Scan:** Per label `POST …/inventory/counts/{count_id}/scan` with the inventory number or the scanned text of the QR code (address or code; the server resolves it). `outcome` `found`, `added`, or `already` updates the entry; for `quantity`, the app asks for the quantity. On `422` the number is not an own item in use.
3. **Record quantities and condition:** `PATCH …/counts/{count_id}/entries/{count_entry_id}` with `counted_quantity` (0 for missing, `null` takes it back), `condition` (only for found entries, otherwise `422`), `note`. Entries that were not scanned can be marked as missing this way.
4. **Finish:** `POST …/counts/{count_id}/finish`, optionally with `adopt_quantities`. `last_checked_on` advances to today only for found items without an inspection interval; a stocktaking does not replace a safety inspection. The condition is written for all found items. Afterwards all changes are `409`; the app reloads the stocktaking.
5. **Retire what is missing:** `POST …/counts/{count_id}/retire` (empty for all missing entries). Items that have meanwhile been retired, moved, or deleted are no longer missing entries (with their id the route responds with `422`). Items in `problems` (for example issued) remain in use; the app shows their `message`.

An open stocktaking can be discarded with `DELETE …/counts/{count_id}`.

## Issuing clothing in the right size

Only with `inventar.ausgeben` (the numbers `free` and `issued` are missing otherwise), module `inventar`.

1. **Show stock:** `GET /g/{slug}/inventory/sizes?area=clothing` returns per category, designation, and size `total`, `free`, `issued`, and `in_repair`. The category's sizes (`size_options`) determine the order.
2. **Choose items:** `GET …/inventory/items?area=clothing&name=Uniformjacke&size=52&status=available` lists the not-issued pieces of this item in this size (`category_id` narrows to the category). `status=available` only means “not issued”: Pieces in repair (`ItemOut.in_repair`) are also in the list; the app better chooses another. Items shared read-only (`permissions` without `inventar.ausgeben`) and stock (quantity above 1) are also in it but cannot be issued.
3. **Issue:** `POST …/inventory/items/{item_id}/loans` for the chosen piece, see [Inventory: Issuing](endpunkte.md#inventory-issuing). On `422` the app shows the `detail`; on `409` the piece has meanwhile been issued and the app reloads the list.

## Issuing and taking back a set

A set is a main item with parts (for example a drum kit with cymbals and stands), module `inventar`.

1. **Recognize a set:** `ItemOut.part_ids` on the main item names the parts (as far as the group sees them); `ItemOut.parent_id` on the part names the main item.
2. **Form or dissolve a set:** `PATCH …/inventory/items/{item_id}` with `parent_id` on the part puts it into the set, `null` removes it. Only the primary group may do this (`403` otherwise). On `409` the part is already in another set; on `422` the app shows the `detail`.
   - **Search candidates:** `GET …/inventory/items/{item_id}/part-candidates?q=…` on the main item lists the items that can become a part (filters `area`, `category_id`, pages as in the item list). The list is empty if the item itself cannot be a main item.
   - **Add several:** The app lets the user tick hits and sends `POST …/inventory/items/{item_id}/parts` with `item_ids`. All or nothing: on `422` with `detail.problems` it shows the `label` and `error` per `item_id`, nothing changes, and the selection stays for correction. On success the response is the main item with the new `part_ids`.
   - **Assign when creating:** `POST …/inventory/items` with `parent_id` creates the new item directly as a part. If the set refuses it, the answer is `422` and nothing is created.
3. **Issue:** `POST …/inventory/items/{item_id}/loans` with `with_parts: true` on the main item. The response `ItemLoanOut` contains in `parts` the loans of the parts issued with it. What could not be issued is listed with the reason in `skipped`; the app shows it, and the remaining parts are out anyway.
4. **Take back:** `POST …/inventory/loans/{item_loan_id}/return` with `with_parts: true` on the main piece also takes back the open parts that went to the same recipient. A part can also be taken back individually via its own loan.

## Confirming receipt

The member confirms receipt and loan terms of the items issued to them. Only with `inventar.eigene`, module `inventar`. The confirmation is not an electronic signature in the legal sense.

1. **Read:** `GET /g/{slug}/inventory/mine` returns the items. What has `confirmed_at` = `null` is open.
2. **Show the terms:** The app shows `terms.text` (designation `terms.label`) and lets the user confirm. Without `terms`, the member only confirms receipt.
3. **Confirm:** `POST /g/{slug}/inventory/mine/confirm` with `items` (`item_id` and `terms_digest` as read). All or nothing; `200` returns the updated entries with `confirmed_at` and `confirmed_terms`.
4. **On `409` `terms_changed`:** The terms have changed. The app rereads `GET …/inventory/mine`, shows the new text, and sends again. On `404` an item is no longer openly issued to the member (for example taken back); the app reloads the list.

## Reporting damage or loss

The member reports damage or loss of an item issued to them. Only with `inventar.eigene`, module `inventar`.

1. **Read:** `GET /g/{slug}/inventory/mine` returns the items; `reports` the member's own reports with their state.
2. **Report:** `POST /g/{slug}/inventory/mine/{item_id}/reports` as `multipart/form-data` with `kind` (`damage` or `loss`), `description`, and optionally a photo in `photo`. `201` returns the report (`MyReportOut`).
3. **Follow the state:** Whoever looks after the inventory processes the entry like any repair. The app sees the state (`status`, `done_on`) with the next `GET …/inventory/mine`, never costs or company.
4. **Errors:** On `404` the item is no longer openly issued to the member; the app reloads the list. On `409` `quota_exceeded` it reports again without a photo, on `409` `too_many_reports` it shows `message` (too many open reports on this item, or report again without a photo), on `429` later.

## Issuing by scan

On the issue date, the inventory manager issues many items to one recipient or takes them back: The app scans label by label and sends the list once. Only with `inventar.ausgeben`, module `inventar`.

1. **Scan:** The text of a label is the item's short link (`short_link_url`, see [Scanning a QR code](#scanning-a-qr-code)) or, without a readable QR code, the typed inventory number. There is no route that resolves several scans at once; the app resolves each itself.
2. **Resolve the short link:** `GET /api/v1/links/{code}` returns for `kind` = `inventar.item` the `object_id` (the `item_id`) and `group`. If `group` does not belong to the chosen group, it is an item of another group and does not go into the list. A short link resolves only for members of the item's main group (otherwise `404`). The short link of a shared item is therefore not resolved by the partner group; it finds the item via the inventory number on the label.
3. **Resolve the number:** `GET /g/{slug}/inventory/items/by-number/{inventory_number}` returns `ItemOut` with `id`. `404`: no item with that number, `409`: several groups share an item with this number, and the app asks to scan the QR code.
4. **Keep the list:** The app shows every hit with `ItemOut` (number, name, `issued`, `quantity`, `retired_on`) and rejects the impossible already while scanning (already issued when issuing, not issued when taking back). An item scanned twice appears only once in the list.
5. **Submit:** `POST /g/{slug}/inventory/loans/batch` with `action` `issue` (and `recipient`, optionally `due_on`) or `return` (per item `condition` and `note`). With `with_parts: true`, the parts of sets go along (see [Issuing and taking back a set](#issuing-and-taking-back-a-set)).
6. **Result:** `201` means everything is saved: `loans` has the loans in the order of the list (a part issued with its main item appears in `parts`), `skipped` names parts that were not issued. On `422` nothing is saved: `detail.problems` names per item (`item_id`, `label`, `error`) the reason; the app marks these rows, and the user removes them or fixes the cause and sends again. A `422` without `problems` is an input error (for example missing recipient). Until it succeeds the list lives only in the app; there is no draft on the server.

## Issuing stock in part

Stock is an item with `quantity` above 1 (for example ten ties), module `inventar`, permission `inventar.ausgeben`. It is issued in parts to several recipients at the same time.

1. **Recognize what is free:** `ItemOut.free_quantity` names the free units across all groups, `issued_quantity` those that are out, `loans` the open issues of the own group, each with `quantity`. `loan` is always `null` for stock.
2. **Issue:** `POST …/inventory/items/{item_id}/loans` with `quantity` (default 1), several at once with `quantity` per row in `…/inventory/loans/batch` or `…/loans/batch`. Each issue is its own loan (`LoanOut.stock` = `true`). The server checks the quantity under a row lock: `422` “Es sind nur noch N <Einheit> frei.” if too many, `409` “Alle Einheiten sind schon ausgegeben.” if nothing is free anymore. The app shows the text and lets the user change the quantity.
3. **Take back in part:** `POST …/inventory/loans/{item_loan_id}/return` (or `…/loans/{loan_id}/return`) with `quantity`. The response is the new, closed loan with the units that came back; the loan under the id from the path stays open with the remaining quantity. Without `quantity`, all units of the loan come back.
4. **Write off as lost:** `POST …/inventory/loans/{item_loan_id}/write-off` (or `…/loans/{loan_id}/write-off`) with `quantity` and `note`. The units close as `written_off` = `true`, and the item's quantity decreases (at least one unit remains, otherwise `422`). The rest stays open. Afterwards `free_quantity` is correct again.
5. **Change the quantity:** `PATCH …/inventory/items/{item_id}` rejects a `quantity` below the issued units with `422` on the field `quantity`. Step 4 writes off lost units, not the quantity change.

Stock is never part of a set. A single piece accepts only quantity 1 (`422` otherwise).

## Issuing several objects at once

The lender issues several items or score sets of one kind to a recipient with one slip. Only with the kind's lending permission (`inventar.ausgeben` or `noten.ausleihen`), module of the kind switched on.

1. **Select:** The app collects the objects of a kind (`kind`) and per object optionally the condition (`condition`). The recipient is a member (`membership_id`, unambiguous even with identical names) or a name (`recipient`).
2. **Submit:** `POST /g/{slug}/loans/batch`, at most 200 objects, optionally `due_on`, `note`, and `with_parts: true` for the parts of sets.
3. **Result:** `201` means at least one object is issued. `loans` and `parts` are the new loans, `skipped` names per skipped object `object_id`, `label`, and `reason`. The app shows them. Once the reason is fixed, it sends the skipped objects again.
4. **Errors:** `422` with text in `detail` means wrong shared data (recipient, date, membership), `422` with `detail.skipped` if nothing could be issued; the app then marks the rows. In both cases nothing is saved. Unlike [Issuing by scan](#issuing-by-scan) (`inventory/loans/batch`, all or nothing), a single impossible object does not become an error.

## Checking off tasks

For members to whom tasks in the Organization module are assigned (permission `organisation.eigene`, reading the plan not needed):

1. **Load:** `GET /g/{slug}/organisation/mine` returns `open` (open and in progress, the next due first) and `recently_done` (last 14 days). `404` means: module off or no membership in the group (also for an app admin without membership).
2. **Set status:** `POST …/mine/{task_id}/status` with `open`, `in_progress`, or `done`. The response is the task in its new state; the app replaces it in the list. `dropped` responds with `422` (“Diesen Status setzen die Organisatoren.”), someone else's task with `404`.
3. **Note:** `POST …/mine/{task_id}/notes` with `note` (`201`, the response is the task with all notes). The server sends no notifications.

Organizers (`organisation.schreiben`) check off with `POST /g/{slug}/organisation/tasks/{task_id}/done`, which may also be repeated.

## Drawing a project's schedule

For the Gantt chart in the Organization module (#446, `organisation.lesen`): `GET /g/{slug}/organisation/projects/{project_id}/timeline` returns everything the app needs. The app draws the chart itself: `rows` in the order delivered as bars from `starts_on` to `ends_on` (milestones as a diamond), colored by `state`, `dependencies` as arrows (red when `violated`), the axis from `first_day` to `last_day` in the unit `scale`, plus markers for `today` and the event days. Rows without a day have `null` and get no bar. Someone else's project responds with `404`.

## Checking off a checklist on the event day

For checklists of a project in the Organization module (#447):

1. **Load:** Organizers (`organisation.lesen`) fetch `GET /g/{slug}/organisation/projects/{project_id}/checklists`, each list with `items`, `checked`, and `total`. Items with `at_time` come in time order, items without at the end.
2. **Check off:** `POST …/checklist-items/{checklist_item_id}/check` with `{"checked": true}` (`organisation.schreiben`). The response is the item with `checked_at` and `checked_by_name`. A check that is already set keeps its time and person; `{"checked": false}` takes it back.
3. **Own items:** Members with only `organisation.eigene` find their items in `checklist_items` of `GET …/organisation/mine` and check off with `POST …/mine/checklist-items/{checklist_item_id}/check`. Other people's items and items without membership respond with `404`, items of a completed or cancelled project with `422`.
4. **New day:** `POST …/checklists/{checklist_id}/reset` deletes all checks; the items remain. The project's history records this as a single entry `reset` with the list and the number of removed checks.
5. **Checked off without a network:** The app keeps the lists via the [offline sync of planning](#syncing-planning-offline). Checks that it sets or takes back without a network are remembered and sent later one by one via the same routes. The most recently sent state applies; there is no reconciliation of states. Every change of a check is in the project's history (`checked` or `unchecked` with list and item), so it can be traced who set or removed a check and when. Afterwards the app reloads the changes with `GET …/organisation/changes`.

## Syncing planning offline

The app keeps the group's planning for the event day available offline (#451): projects, work packages, tasks, milestones, checklists with their items, notes, the list of documents, and the shift plan (days, areas, shifts, slots, leads, first and last). It needs `organisation.lesen`, module `organisation`, and `organisation_changes` in the server's `features`. The shift plan arrives only with names, without the phone, email, and notes of the helper directory. Helper directory, contacts, and bring list stay online. The flow corresponds to [inventory](#syncing-inventory-offline).

1. **Full sync:** `GET /g/{slug}/organisation/changes` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. The pages have `full` true.
2. **Clean up:** After the last page (`full` true, `has_more` false), the app deletes everything local of the planning that the full sync did not name and stores the last `cursor`.
3. **Deltas:** `GET …/organisation/changes?since=<cursor>`, page by page until `has_more` is false. Objects in the response replace the stored state entirely, including `depends_on`. The app stores the cursor after every page it has applied.
4. **Deleted:** The app removes entries in `deleted`. With a project it removes everything that was in it, with a checklist its items; these are not listed individually in `deleted`. Rows of the shift plan are always listed individually in `deleted`, even if a day, an area, a shift, or a project takes them along.
5. **Derived numbers:** Progress, state of a milestone, overdue tasks, conflicts in the schedule, and the occupied slots of a shift are calculated by the app from the rows and today's date, so they do not go stale between two syncs.
6. **Cursor too old or invalid:** `410` with `code` = `cursor_expired` (no sync for more than 90 days, group permissions changed, cursor unreadable): start again at step 1.

Writing stays online with the existing routes. What the app changes without a network (above all checks in checklists and the state of tasks), it sends later via these routes, changes to a shift with its `version` (stale: `409`); the most recently sent state applies, and the history of the project or task records every change (see [Checking off a checklist on the event day](#checking-off-a-checklist-on-the-event-day)).

## Noting feedback, also without a network

Participants note during the event what went well or badly (#620), also where there is no network. Whoever has `organisation.lesen`, or is assigned in the project with `organisation.eigene`, may note it, module `organisation`.

1. **Noting:** The app gives every entry its own `client_id` (UUID) and remembers the moment of capture as `noted_at`. Online it sends `POST …/projects/{project_id}/feedback` at once, without a network it puts the entry in a queue.
2. **Sending:** As soon as a network is back, the app sends each queued entry with `client_id` and `noted_at`. `201` means created. `200` means the entry was already there (for example because the first response got lost), the app takes the response and removes it from the queue. On `409` with `client_id_taken` the `client_id` belongs to another project or author: the app picks a new `client_id` and sends the entry again.
3. **Photos:** The app attaches photos only once the entry exists: `POST …/feedback/{feedback_id}/photo`. On `409` with `quota_exceeded` the account's storage is full, on an error it retries later. The files of a photo come from `file_url` and `preview_url` in `photos` of the entry (`GET …/feedback/{feedback_id}/photos/{photo_id}/file` and `…/preview`); they work with `organisation.eigene` alone.
4. **Sync:** `GET …/organisation/changes` brings the account its own entries in `feedback`, their photos in `documents` (with `feedback_id`, only for accounts with `organisation.lesen`; the photos of other people's entries come only for those who evaluate) and deleted entries in `deleted` with `kind` = `feedback`. Entries of other members never come, not even for those who evaluate. Evaluation (status, merging, change of a template) stays online. After the lead of a project changes, the feedback photos are correct only after a full sync (without `cursor`): the new lead does not get the photos of other people's entries before, the former lead keeps those already loaded.
5. **Evaluating:** Whoever has `organisation.feedback` or leads the project reads all entries with `GET …/projects/{project_id}/feedback`, sets `status`, merges duplicates with `POST …/feedback/merge` and prepares the change of a template with `POST …/feedback/{feedback_id}/apply-to-template` (`confirm: false` only shows the preview). Only whoever also has `organisation.vorlagen` may confirm (`confirm: true`).

## Uploading a document to a project

For photos and documents in the Organization module (#449, `organisation.schreiben`):

1. **Send:** `POST /g/{slug}/organisation/projects/{project_id}/documents` as `multipart/form-data` with `file`, `kind` (`photo` or `document`), and on request `title` and `task_id`. The app sends several files one after another; each is its own document (at most 200 per project).
2. **Response:** `201` with [`DocumentOut`](modelle.md#documentout). Photos come back without metadata and upright (HEIC as JPEG); `size_bytes` and `sha256` apply to the stored file, not to the one sent.
3. **Display:** `preview_url` (if set) for the list, `file_url` for the full file, both with token and `Range`. `preview_url` is `null` if there is no preview.
4. **Errors:** `409` with `quota_exceeded` means the account's storage is full; the app shows the notice and offers nothing further. `422` with text in `detail` is a rejected file (type, content, size), a task of another project, or the limit of 200 files. `429` at the “upload” limit, send again later.

## Review and notes of a project

For the close-out of a project in the Organization module (#449):

1. **Read the review:** `GET …/projects/{project_id}/review` always responds with `200`; without a review, `text` is `null`.
2. **Write the review:** `PUT …/projects/{project_id}/review` with `{"text": "# Was gut lief\n\nDie Kasse stimmte."}` replaces it. An empty `text` removes it. The text is plain text with `# ` headings and blank lines as paragraphs; the app renders it itself. It stays on the project so that “Plan next time” (#448) can carry it into the follow-up project.
3. **Notes:** `GET|POST …/projects/{project_id}/notes` and `GET|PATCH|DELETE …/notes/{note_id}`. Without `noted_on`, today's date applies; the list is sorted by day, newest first.

## Contacts of a project

For suppliers, authorities, and helpers (#449):

1. **List of the group:** `GET /g/{slug}/organisation/contacts?q=…` (members with `organisation.lesen`). `details` says whether `phone`, `email`, and `note` are filled for the caller; without `organisation.helfer` they are `null`, and the app then hides the fields.
2. **Create and change:** `POST` and `PATCH …/contacts`, `DELETE …/contacts/{contact_id}` only with `organisation.helfer`, otherwise `403`. The app shows the buttons only with the permission.
3. **Link to a project:** `POST …/projects/{project_id}/contacts` with `contact_id` and `role` (`organisation.schreiben`), `PATCH|DELETE …/contact-links/{contact_link_id}` changes the role or removes the link.
4. **Deleted contact:** The link remains with `role`; `contact_id` and `contact` are `null`. The app shows “Contact deleted”.

## Printing info sheets for helpers

For events with a shift plan (#607). Setting up and printing for others requires `organisation.schichten`, the own sheet `organisation.eigene`.

1. **Set up:** `GET …/projects/{project_id}/info-sheet` reads texts and switches (`own: false` means the group's texts), `PUT` stores them. Place and hint per area are set at `…/shift-areas`.
2. **Print for everybody:** `GET …/projects/{project_id}/info-sheets.pdf` returns the sheets by last name, with `person_id`, `day`, or `area_id` only a part. `format=a5` (default) puts two on A4 landscape, `a4` one per page. `duplex` is on by default. The app downloads the file and hands it to the share dialog.
3. **Own sheet:** `GET …/mine/info-sheet.pdf` (optionally `project_id`), `404` when the member has nothing to do.

## Printing slips of the bring list

For cakes and the like with a slip to hand in (#608). Setting up templates needs `organisation.vorlagen`, printing `organisation.helfer`.

1. **Template:** `GET …/bring-slip-templates` lists them, `POST …/bring-slip-templates/example` creates the template "Kuchen", `POST` a custom one. The picture comes with `PUT …/{slip_template_id}/image`.
2. **Link a category:** `PATCH …/bring-categories/{bring_category_id}` with `slip_template_id`, `drop_off_place` and `drop_off_from`.
3. **Print:** `GET …/projects/{project_id}/bring-slips.pdf` with `day`, `category_id` or `pledge_id` and optionally `blank`, `format`, `duplex`. On the first print every commitment gets its `slip_numbers`, which stay the same afterwards. The app downloads the file and hands it to the share dialog.

## Templates and recurring events

For events that return every year (#448). The routes need `organisation.vorlagen`, creating a project additionally `organisation.schreiben`; the app hides the buttons without the permission.

1. **Save as a template:** `GET …/projects/{project_id}/people` returns the people with `person_key`. The app lets the user enter a function per person and sends them in `roles` to `POST …/projects/{project_id}/template`. With `template_id` it replaces an existing template. States, checks, and done days stay behind in the project.
2. **Preview:** `GET …/templates/{template_id}/preview?anchor=2027-06-12` shows the entries with their new days and per function the person who most often held it last. Nothing is written.
3. **Create a project:** `POST …/templates/{template_id}/projects` with `name`, `anchor`, and optionally `people` and `lead`. What is missing takes the suggestion. The app sends along the people changed in the preview. The project carries `origin_template_id` and, as `origin_project_id`, the template's last project.
4. **Plan next time without a template:** `POST …/projects/{project_id}/copy` with `name` and a new `anchor` copies the project to the new day; contacts and the info sheet (texts, switches, contact, places of the areas) come along, states and checks do not. A template takes over texts and switches, never the contact.
5. **Shift:** `POST …/projects/{project_id}/shift` with `anchor` (new day) or `days` (number, not 0). All days of the project move along; the history names the event `shifted`.

## Subscribing to the calendar

Tasks, shifts and event days in the calendar of the phone (#604). The app offers it when `GET /server` lists the key `calendar_feed` in `features`.

1. **Read the state:** `GET /me/calendar` shows whether a link exists (`exists`), when a calendar last fetched it, and the selectable `kinds`. If `kinds` is empty there is nothing to subscribe to for the user, and the app hides the subscription.
2. **Subscribe:** `POST /me/calendar` (optionally with `kinds`) creates the link. The app hands `webcal_url` to the system; iOS and macOS open their calendar app with it and set up the subscription. Google Calendar cannot do `webcal://`: there the user copies `url` (https) and pastes it in the browser under "Other calendars" > "From URL"; the app offers "Copy link" for this.
3. **Link only now:** The server stores only a hash, later responses never contain the link. The app does not store it and shows it only in this session. If the user needs it again, it calls `POST` again: that makes the old link invalid at once, and the subscription must be set up anew. The app warns beforehand.
4. **Change the choice:** `PUT /me/calendar/kinds` with `kinds`. The link stays; the calendar picks up the choice at its next refresh (Google often only after hours).
5. **Stop:** `DELETE /me/calendar` deletes the link. The user removes the subscription in the calendar themselves; until then the calendar fetches into the void (`404`).

The calendar is read only: ticking off and changing still happen in Tutti only.

## Exporting an account

For owners of an account (`GET /accounts`):

1. `POST /accounts/{account_id}/exports` starts the export; the response is `202` with `state` = `queued`.
2. The app queries `GET /accounts/{account_id}/exports` every few seconds until the job is `done` or `failed` (`error` gives the reason).
3. On `done`, `GET …/exports/{export_id}/download` downloads the ZIP. It is available for seven days (`expires_at`); afterwards the server responds `404` and the app starts a new export.

The ZIP contains `export.json` (everything the import needs, format `tutti-account-export`, version 3, per group with the inventory under `modules.inventar` and the planning under `modules.organisation`), CSV tables under `metadata/` (including `inventar.csv` and `organisation.csv`), and the PDFs under `files/<gruppe>/<notensatz>/`. The import into another installation runs via the administration on the web.

## Scanning a QR code

Folders and score sets carry a QR code with a short link (`short_link_url` from `GET /server`, e.g. `https://noten.example.org/l/{code}`). Labels for them are created with `POST /g/{slug}/scores/labels`. Inventory items likewise carry a short link; their labels are created with `POST /g/{slug}/inventory/labels`.

0. **Recognize the kind:** If the path of the scanned address is exactly `/app`, it is a setup code (see [Adding a server and signing in](#adding-a-server-and-signing-in)). If it begins with `/l/`, it is a short link (`/l/{code}`); continue with step 1.
1. **Recognize the link:** If the scanned text matches the `short_link_url` of a server the app knows, it is a short link of that server. If the address belongs to no known server, the app offers “Add a server” (see [Adding a server and signing in](#adding-a-server-and-signing-in)).
2. **Resolve:** `GET /api/v1/links/{code}` with the token of that server. `404` means: code unknown, not a member, module off, or object deleted (indistinguishable). `403` means: no permission for the kind. `429`: wait briefly (`Retry-After`).
3. **Open:** Load the object with `api_path` (for score sets `GET /g/{slug}/scores/{id}`, for `kind` `inventar.item` `GET /g/{slug}/inventory/items/{id}`; an item that is only shared from another main group yields `404`). If the app is offline, it looks up `object_id` in the stock of the last sync (see [Offline sync](#offline-sync)) and opens the score set from there.

**Scanner in the app:** The app reads the setup code (`<BASE_URL>/app`) and short links (`/l/{code}`) on labels with its own QR scanner, which should be quickly reachable because labels are scanned often. For `/app` it adopts the server address (without path) and starts the sign-in (add a server or switch to the known server). For `/l/{code}` it continues with the flow from step 2. There are no Universal Links (iOS) and App Links (Android); the server serves neither `/.well-known/apple-app-site-association` nor `/.well-known/assetlinks.json`: The systems open only links of domains that are fixed when the app is built, and every instance has its own domain. The system camera opens both in the browser. There `/l/{code}` requires a sign-in and redirects to the score set, and `/app` shows the public setup instructions. If the operator has not set `OIDC_API_AUDIENCE` (app access off), `/app` and the profile page show only the notice “not switched on”; there is then no setup QR code.

## Error handling in the app

- `401`: Renew the token and repeat exactly once, then sign in again.
- `503` with `Retry-After`: The server's sign-in service is unreachable. Do not discard the token and do not sign out; repeat with the same token after `Retry-After` (30 seconds), and show the cache in the meantime.
- `403`: The function belongs to the music librarian. The app should not offer it to a member at all (`role`); if `403` arrives anyway, the role has changed: reload `GET /me`.
- `404`: For a path that the app previously had from the server's response, this means: The object was deleted, the module switched off, or the membership no longer exists. Reload `GET /me` and refresh the view.
- `409`: Reload the state (setlist played? job not yet finished?) and show `detail` to the user.
- `400` and `422`: Show `detail` to the user, keep the input.
