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
3. Build the group selection from `groups`. Per group, `permissions` and `modules` determine what the app shows: Without the module `noten` there is no sheet music and no setlists, without `import` no import wizard, and the music librarian functions appear only with `noten.schreiben`.
4. Adopt the accent color (`accent`) and profile picture (`avatar_path`); the sheet music list shows `score_columns`.

The app queries `GET /me` on every start and again after returning from the background. Roles and modules can change.

## Searching sheet music and downloading a part

1. `GET /g/{slug}/scores?q=…` for the search, paginated with `page` and `per_page`. While typing, loading the first page is enough.
2. `GET /g/{slug}/scores/{score_set_id}` for the parts. `files[].own` marks the user's own parts; the app shows them first.
3. `GET /g/{slug}/scores/{score_set_id}/files/{file_id}` downloads the PDF; `ScoreFileOut.filename` is the name to save it under.

### Instrumentation and status

1. If `ScoreSetDetail.lineup` has entries, the score set has an instrumentation: The `status` then comes from the parts and cannot be set by hand. `lineup[].missing_parts` names what is missing; the app can display it next to the status. Since #282, parts carry tuning and designation (`tuning`, `part`, for example `Klarinette in B 2`).
2. The music librarian sets the instrumentation with `PUT …/lineup`, or with `POST …/lineup/from-files` from the existing parts. An empty list removes the instrumentation.
3. The app reloads the score set after every change to parts (upload, delete, import); the status changes by itself in the process.

### Correcting a misassigned part

1. The music librarian selects the file in `ScoreSetDetail.files` and sends `PATCH …/files/{file_id}` with the changed fields (`instrument_id`, `tuning`, `part`). `instrument_id` = `null` turns it into Other. The PDF does not need to be uploaded again.
2. The response is the updated `ScoreFileOut`. If the score set has an instrumentation, the `status` changes with it; the app reloads the score set.
3. The offline sync delivers the change with the next `GET /sync`; the file's checksum stays the same.

## Offline folder for a performance

The app downloads in advance the member's parts for a setlist.

1. `GET /g/{slug}/setlists` and choose the desired setlist (`GET /g/{slug}/setlists/{setlist_id}` for details).
2. `GET /g/{slug}/folder/{setlist_id}` returns the pieces with the member's own parts. The app clearly shows pieces in `missing` (“Part missing”), and a member without instruments (`has_instruments` false) gets the hint to enter them in the web interface in the profile.
3. Either download each part individually via its `download_path` (robust, resumable, the app keeps the pieces separate) or the whole folder with `GET /g/{slug}/folder/{setlist_id}/download?format=pdf` (or `zip`) in one go.
4. The app remembers `id` and `size_bytes` per file. If the setlist changes, it calls `/folder/{setlist_id}` again and downloads only new or changed files (new `id`).
5. For forScore, the app downloads `GET /g/{slug}/folder/{setlist_id}/forscore` (`.4ss`) and opens the file in forScore. `pdfs=false` returns only the rows if the PDFs are already on the device. A music librarian uses `part` (key from `…/parts`) to choose the folder of a different part.

## Offline sync

The app keeps score sets and setlists of a group up to date offline and downloads only what has changed.

1. **First sync:** `GET /g/{slug}/sync` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. All pages have `full` true. After the last page, the app removes whatever did not appear in any page and stores the last `cursor`.
2. **Later:** `GET /g/{slug}/sync?since=<cursor>`, again page by page until `has_more` is false. Score sets and setlists in the response replace the stored state entirely; the app removes entries in `deleted`. It stores the cursor after every page it has applied; an interrupted sync resumes there.
3. **Files:** For each score set, all files always arrive with `sha256`. The app stores PDFs under their checksum and downloads only checksums it does not have yet, via `download_path`. It may delete files that no score set names anymore. `sha256` and `size_bytes` describe the stored file and thus the download, as long as the app downloads without `metadata` (default): It may check the checksum of the downloaded file against it. If it wants PDFs with title, composer, and keywords (for example for forScore), it downloads with `?metadata=true`. The copy then has a different checksum and possibly a different size; the app does not check it against `sha256` and uses `sha256` only as a key for unchanged files. It resumes large files with `Range: bytes=<start>-` if a connection drops (response `206`).
4. **Cursor too old:** If the server responds `410` with `code` = `cursor_expired` (no sync for more than 90 days, server reset, own rights in the group or own instruments changed, once after some server updates), the app starts again at step 1. It does not download PDFs again whose checksum it already has.

**Not included** are the comments, the line-up, and the history of a score set. The app reads them with `GET /g/{slug}/scores/{score_set_id}` when the piece is opened; without a network they are missing.

A sync is worthwhile at startup, after returning from the background, and before a performance. If something changes during a sync, it arrives at the latest with the next sync. `GET /server` lists the value `score_sync` in `features` if the server supports the sync.

## Editing a setlist (music librarian)

1. Create with `POST /g/{slug}/setlists`, if needed directly with `entries`. The piece search field uses `GET /g/{slug}/scores?q=…`; the `id` of the hit is the `score_set_id` of the entry.
2. Save with `PUT /g/{slug}/setlists/{setlist_id}`: The app sends details and **the whole list** of entries in the order in which it shows them. This makes reordering, adding, and removing a single call and never half-saved. The app always sends the `version` of the setlist it edits, without it the server answers `422`. `409` means: Somebody else has saved since. The app keeps the input, loads the setlist again and asks whether to replace the other state.
3. After the performance `POST …/played`. The setlist is then read-only (`409` on `PUT`) but shows the state as it was then. Only the recordings (`recordings`) can still be changed: `PUT …/recordings` with the whole list (or `PUT` with the unchanged details and without `entries`). For corrections `POST …/reopen`.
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
4. **Confirm:** `POST …/confirm` with everything that applies after the review. On `201` the score set is created (`score_set_id`) and the job deleted. The lineup is brought up to date: a new score set gets it from the parts; an existing one with a lineup (`target_score_set_id`) gains new lines and the parts the new files bring, existing lines stay as they are or only grow (gaps are not filled), and a set without a lineup stays without one. On `422` or `409` (archive number taken) the app shows `message` and the music librarian corrects; nothing was saved and the job remains.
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
4. **Write:** the same call with `dry_run: false` and `seen` from the last report. A value somebody changed since then stays as it is and carries `changed` in the response. `pieces_changed` gives the changed pieces, `created_setlist_ids` the new draft setlists. Works without a score set remain untouched.

The second call needs only JSON and therefore also works via `call_api` of the MCP server. The MCP server does not transfer the file itself; it goes only via `…/read`. A `422` means: not a forScore file, too large, broken `source`, unknown library or setlist, score set of another group. The import wizard rejects `.4sb` without PDFs and refers to this flow.

## Importing inventory from a workbook

Only with `inventar.schreiben`, module `inventar`. Loans are included only with the additional `inventar.ausgeben`.

1. **Check:** `POST /g/{slug}/inventory/import/analyze` with the file (`file`) and without `plan`. The response names per sheet the guessed role and column mapping (`sheets`).
2. **Correct the plan:** The app shows sheets and columns and lets the user change role and mapping. After every change, send the same file again with `plan` (JSON) to `analyze`; the file must be sent along again each time. On `422` the file or the plan is faulty; `message` gives the reason.
3. **Show the report:** `items` with `action`, `errors`, and `warnings`, `loans`, `maintenance` (rows of the maintenance sheet, entries per item in `items[].maintenance`), `new_categories`. Items with `error` stay out, as do loan and maintenance rows with `error`.
4. **Write:** After confirmation, the same file and the same plan to `POST …/inventory/import/apply`. `outcome` states what was created. On `409` the inventory changed in the meantime, nothing was written, and the app checks again (step 1).

## Recording maintenance

Only with `inventar.schreiben`, module `inventar`, only for items of the own group (shared ones respond with `404`).

1. **Show what is due:** `GET /g/{slug}/inventory/maintenance` returns overdue and due items (`urgency`) and those that are only in repair.
2. **Show entries:** `GET …/inventory/items/{item_id}/maintenance` lists the item's entries.
3. **Record:** `POST …/inventory/items/{item_id}/maintenance`. For completed maintenance or an inspection, send `status` = `done` with `done_on`, optionally `provider`, `cost`, and `next_due_on` (agreed next date). A repair begins with `open`; the item then counts as `in_repair`. On `422` the app shows the `message`.
4. **Complete:** `PATCH …/inventory/maintenance/{maintenance_id}` with `status` = `done` and `done_on`. Afterwards the item's `last_checked_on` is up to date, `next_check_on` is recalculated, and the repair is ended. The app reloads the item.

## Photos and receipts on an item

Everyone with `inventar.lesen` sees photos; documents (manual, invoice, inspection report) and all changes only whoever may write to the item (`inventar.schreiben` in the item's `permissions`, level `write` when shared). Module `inventar`.

1. **Display:** `ItemOut.attachments` already contains the attachments the member may see. The app shows the cover image (`is_cover`) in lists via `preview_path`, the full image via `file_path` (both with bearer token, `Range` possible, `Cache-Control: private, max-age=86400`). `sha256` shows whether a cached file is still valid.
2. **Upload a photo:** `POST …/inventory/items/{item_id}/attachments` as `multipart/form-data` with `file` and `kind` = `photo`. The app sends the photo as it is (including HEIC): The server rotates it upright, removes EXIF and GPS, downsizes to at most 4000 pixels, and turns HEIC into JPEG. The first photo becomes the cover image. Upload several photos one after another, one file per call.
3. **Purchase receipt:** Upload the invoice as `kind` = `document` with `purchase_receipt` = `true` (PDF or image). An earlier receipt loses the marking. The purchase data in `purchase` shows it via `receipt_filename`, `receipt_content_type`, `receipt_size_bytes`, and `receipt_attachment_id`. Mark or unmark afterwards with `PATCH …/attachments/{attachment_id}` and `purchase_receipt`.
4. **Arrange:** `PATCH` with `title`, `position`, `is_cover` = `true` (different cover image), or `maintenance_id` (assign the attachment to a maintenance entry, only in the primary group, `403` when shared). `DELETE` removes an attachment; for a cover image the next photo takes over.
5. **Errors:** `409` with `code` = `quota_exceeded` (storage full, the app points this out) or `limit_reached` (50 attachments reached), `422` with `message` (file unreadable or not allowed), `429` above the “upload” limit (`Retry-After`).
6. **Offline:** Every change to an attachment gives the item a new change number, so it returns with its current `attachments` in the next `GET …/inventory/sync`. The app downloads the files themselves on demand via `file_path`. Uploading and changing work only online.

## Syncing inventory offline

The app keeps the items that the group sees (own and shared, including retired) and the group's categories available offline, for scanning and checking without a network. It needs `inventar.lesen`, module `inventar`. The flow corresponds to the [offline sync](#offline-sync) of sheet music.

1. **Full sync:** `GET /g/{slug}/inventory/sync` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. The pages have `full` true: first the categories, then all items by `id`.
2. **Clean up:** After the last page (`full` true, `has_more` false), the app deletes everything local that the full sync did not name and stores the last `cursor`.
3. **Deltas:** `GET …/inventory/sync?since=<cursor>`, again page by page until `has_more` is false. Items and categories in the response replace the stored state entirely. The app stores the cursor after every page it has applied; an interrupted sync resumes there.
4. **Deleted:** The app removes entries in `deleted`. They mean “gone for this group”: deleted, moved to another group, or no longer shared (also because it moved to a category without sharing); for categories, deleted. The app does not distinguish the reasons. `loan.overdue` depends on the date and goes stale without a change; offline the app derives it from `issued_until`.
5. **When an item comes back:** when it is changed, issued, or taken back, receives maintenance, a part joins or leaves its set, or its category is renamed.
6. **Cursor too old or invalid:** If the server responds `410` with `code` = `cursor_expired` (no sync for more than 90 days, sharing, module switch, account change, or name of a partner group changed, members of the group or own permissions changed, cursor unreadable), the app starts again at step 1.

Writing stays online with the existing routes (items, issue, maintenance, and so on); the app reloads the item afterwards or waits for the next sync. `permissions` and `purchase` of the items follow the permissions at the time of the sync; if the group's permissions change, `410` arrives. A sync is worthwhile at startup, after returning from the background, and before a stocktaking or an issue by scan.

## Stocktaking

Only with `inventar.schreiben`, module `inventar`, only for own items in use (shared ones are never counted).

1. **Start:** `POST /g/{slug}/inventory/counts` with `area` and/or `location` (both optional). The response tells how far it is, the app loads the entries page by page with `GET …/counts/{count_id}/entries` (with `state` only the open or missing ones). On `422` (unknown area, nothing to count) the app shows the `message`.
2. **Scan:** Per label `POST …/inventory/counts/{count_id}/scan` with the inventory number or the scanned text of the QR code (address or code; the server resolves it). `outcome` `found`, `added`, or `already` updates the entry; for `quantity`, the app asks for the quantity. On `422` the number is not an own item in use.
3. **Record quantities and condition:** `PATCH …/counts/{count_id}/entries/{count_entry_id}` with `counted_quantity` (0 for missing, `null` takes it back), `condition` (only for found entries, otherwise `422`), `note`. Entries that were not scanned can be marked as missing this way.
4. **Finish:** `POST …/counts/{count_id}/finish`, optionally with `adopt_quantities`. `last_checked_on` advances to today only for found items without an inspection interval; a stocktaking does not replace a safety inspection. The condition is written for all found items. Afterwards all changes are `409`; the app reloads the stocktaking.
5. **Retire what is missing:** `POST …/counts/{count_id}/retire` (empty for all missing entries). Items that have meanwhile been retired, moved, or deleted are no longer missing entries (with their id the route responds with `422`). Items in `problems` (for example issued) remain in use; the app shows their `message`.

An open stocktaking can be discarded with `DELETE …/counts/{count_id}`.

## Issuing clothing in the right size

Only with `inventar.ausgeben` (the numbers `free` and `issued` are missing otherwise), module `inventar`.

1. **Show stock:** `GET /g/{slug}/inventory/sizes?area=clothing` returns per category, designation, and size `total`, `free`, `issued`, and `in_repair`. The category's sizes (`size_options`) determine the order.
2. **Choose items:** `GET …/inventory/items?area=clothing&name=Uniformjacke&size=52&status=available` lists the not-issued pieces of this item in this size (`category_id` narrows to the category). `status=available` only means “not issued”: Pieces in repair (`ItemOut.in_repair`) are also in the list; the app better chooses another. Items shared read-only (`permissions` without `inventar.ausgeben`) and stock (quantity above 1) are also in it but cannot be issued.
3. **Issue:** `POST …/inventory/items/{item_id}/loans` for the chosen piece, see [Inventory: Issuing](endpunkte.md#inventory-issuing). On `422` the app shows the `message`; on `409` the piece has meanwhile been issued and the app reloads the list.

## Issuing and taking back a set

A set is a main item with parts (for example a drum kit with cymbals and stands), module `inventar`.

1. **Recognize a set:** `ItemOut.part_ids` on the main item names the parts (as far as the group sees them); `ItemOut.parent_id` on the part names the main item.
2. **Form or dissolve a set:** `PATCH …/inventory/items/{item_id}` with `parent_id` on the part puts it into the set, `null` removes it. Only the primary group may do this (`403` otherwise). On `409` the part is already in another set; on `422` the app shows the `message`.
   - **Search candidates:** `GET …/inventory/items/{item_id}/part-candidates?q=…` on the main item lists the items that can become a part (filters `area`, `category_id`, pages as in the item list). The list is empty if the item itself cannot be a main item.
   - **Add several:** The app lets the user tick hits and sends `POST …/inventory/items/{item_id}/parts` with `item_ids`. All or nothing: on `422` with `detail.problems` it shows the `label` and `error` per `object_id`, nothing changes, and the selection stays for correction. On success the response is the main item with the new `part_ids`.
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
6. **Result:** `201` means everything is saved: `loans` has the loans in the order of the list (a part issued with its main item appears in `parts`), `skipped` names parts that were not issued. On `422` nothing is saved: `detail.problems` names per item (`object_id`, `label`, `error`) the reason; the app marks these rows, and the user removes them or fixes the cause and sends again. A `422` without `problems` is an input error (for example missing recipient). Until it succeeds the list lives only in the app; there is no draft on the server.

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
3. **Result:** `201` means all sent objects are issued. `loans` and `parts` are the new loans, `skipped` names parts of sets that could not go along.
4. **Errors:** `422` without `problems` means wrong shared data (recipient, date, membership), `422` with `detail.problems` if at least one object cannot be issued. In both cases nothing is saved, as with [Issuing by scan](#issuing-by-scan). The app marks the named rows (`object_id`, `error`) and offers to send again without them. If `reserved` is `true`, the user may set the reservation aside with `override_reservation: true`.

## Checking off tasks

For members to whom tasks in the Organization module are assigned (permission `organisation.eigene`, reading the plan not needed):

1. **Load:** `GET /g/{slug}/organisation/mine` returns `open` (open and in progress, the next due first) and `recently_done` (last 14 days). `404` means: module off or no membership in the group (also for an app admin without membership).
2. **Set status:** `POST …/mine/{task_id}/status` with `open`, `in_progress`, or `done`. The response is the task in its new state; the app replaces it in the list. `dropped` responds with `422` (“Diesen Status setzen die Organisatoren.”), someone else's task with `404`.
3. **Note:** `POST …/mine/{task_id}/notes` with `note` (`201`, the response is the task with all notes). The server sends no notifications.

Organizers (`organisation.schreiben`) check off with `POST /g/{slug}/organisation/tasks/{task_id}/done`, which may also be repeated.

## Drawing a project's schedule

For the Gantt chart in the Organization module (#446, `organisation.lesen`): `GET /g/{slug}/organisation/projects/{project_id}/timeline` returns everything the app needs. The app draws the chart itself: `rows` in the order delivered as bars from `starts_on` to `ends_on` (milestones as a diamond), colored by `state`, `dependencies` as arrows (red when `violated`), the axis from `starts_on` to `ends_on` of the response itself in the unit `scale`, plus markers for `today` and the event days. Rows without a day have `null` and get no bar. Someone else's project responds with `404`.

## Checking off a checklist on the event day

For checklists of a project in the Organization module (#447):

1. **Load:** Organizers (`organisation.lesen`) fetch `GET /g/{slug}/organisation/projects/{project_id}/checklists`, each list with `items`, `checked`, and `total`. `items` comes in the order of the list (`position`, for the same place `title`), and the app keeps it instead of sorting by `at_time`: the server puts a new item with a time, and one whose time changed, among the items with a time, and a new item without a time at the end. Items moved by hand stay where they are. From the [offline sync](#syncing-planning-offline) the app sorts the items of a list itself by `position`, then `title`.
2. **Check off:** `POST …/checklist-items/{checklist_item_id}/check` with `{"checked": true}` (`organisation.schreiben`). The response is the item with `checked_at` and `checked_by_name`. A check that is already set keeps its time and person; `{"checked": false}` takes it back.
3. **Own items:** Members with only `organisation.eigene` find their items in `checklist_items` of `GET …/organisation/mine` and check off with `POST …/mine/checklist-items/{checklist_item_id}/check`. Other people's items and items without membership respond with `404`, items of a completed or cancelled project with `409` (`closed`).
4. **New day:** `POST …/checklists/{checklist_id}/reset` deletes all checks; the items remain. The project's history records this as a single entry `reset` with the list and the number of removed checks.
5. **Checked off without a network:** The app keeps the lists via the [offline sync of planning](#syncing-planning-offline). Checks that it sets or takes back without a network are remembered and sent later one by one via the same routes. The most recently sent state applies; there is no reconciliation of states. Every change of a check is in the project's history (`checked` or `unchecked` with list and item), so it can be traced who set or removed a check and when. Afterwards the app reloads the changes with `GET …/organisation/sync`.

## Syncing planning offline

The app keeps the group's planning for the event day available offline (#451): projects, work packages, tasks, milestones, checklists with their items, notes, the list of documents, the shift plan (days, areas, shifts, slots, leads, first and last), and the cash registers the member may see. It needs `organisation.lesen`, module `organisation`, and `organisation_sync` in the server's `features`. The shift plan arrives only with names, without the phone, email, and notes of the helper directory. Helper directory, contacts, and bring list stay online. The flow corresponds to [inventory](#syncing-inventory-offline).

1. **Full sync:** `GET /g/{slug}/organisation/sync` without `since`. As long as `has_more` is true, continue immediately with `since=<cursor>`. The pages have `full` true.
2. **Clean up:** After the last page (`full` true, `has_more` false), the app deletes everything local of the planning that the full sync did not name and stores the last `cursor`.
3. **Deltas:** `GET …/organisation/sync?since=<cursor>`, page by page until `has_more` is false. Objects in the response replace the stored state entirely, including `depends_on`. The app stores the cursor after every page it has applied.
4. **Deleted:** The app removes entries in `deleted`. With a project it removes everything that was in it, with a checklist its items; these are not listed individually in `deleted`. Rows of the shift plan are always listed individually in `deleted`, even if a day, an area, a shift, or a project takes them along.
5. **Derived numbers:** Progress, state of a milestone, overdue tasks, conflicts in the schedule, and the occupied slots of a shift are calculated by the app from the rows and today's date, so they do not go stale between two syncs.
6. **Cursor too old or invalid:** `410` with `code` = `cursor_expired` (no sync for more than 90 days, members, modules or club of the group or own permissions changed, cursor unreadable): start again at step 1.

Writing stays online with the existing routes. What the app changes without a network (above all checks in checklists and the state of tasks), it sends later via these routes, changes to a shift with its `version` (stale: `409`); the most recently sent state applies, and the history of the project or task records every change (see [Checking off a checklist on the event day](#checking-off-a-checklist-on-the-event-day)).

## Noting feedback, also without a network

Participants note during the event what went well or badly (#620), also where there is no network. Whoever has `organisation.lesen`, or is assigned in the project with `organisation.eigene`, may note it, module `organisation`.

1. **Noting:** The app gives every entry its own `client_id` (UUID) and remembers the moment of capture as `noted_at`. Online it sends `POST …/projects/{project_id}/feedback` at once, without a network it puts the entry in a queue.
2. **Sending:** As soon as a network is back, the app sends each queued entry with `client_id` and `noted_at`. `201` means created. `200` means the entry was already there (for example because the first response got lost), the app takes the response and removes it from the queue. On `409` with `client_id_taken` the `client_id` belongs to another project or author: the app picks a new `client_id` and sends the entry again.
3. **Photos:** The app attaches photos only once the entry exists: `POST …/feedback/{feedback_id}/photo`. On `409` with `quota_exceeded` the account's storage is full, on an error it retries later. The files of a photo come from `file_path` and `preview_path` in `photos` of the entry (`GET …/feedback/{feedback_id}/photos/{photo_id}/file` and `…/preview`); they work with `organisation.eigene` alone.
4. **Sync:** `GET …/organisation/sync` brings the account its own entries in `feedback`, their photos in `documents` (with `feedback_id`, only for accounts with `organisation.lesen`; the photos of other people's entries come only for those who evaluate) and deleted entries in `deleted` with `kind` = `feedback`. Entries of other members never come, not even for those who evaluate. Evaluation (status, merging, change of a template) stays online. After the lead of a project changes, the feedback photos are correct only after a full sync (without `cursor`): the new lead does not get the photos of other people's entries before, the former lead keeps those already loaded.
5. **Evaluating:** Whoever has `organisation.feedback` or leads the project reads all entries with `GET …/projects/{project_id}/feedback`, sets `status`, merges duplicates with `POST …/feedback/merge` and prepares the change of a template with `POST …/feedback/{feedback_id}/apply-to-template` (`confirm: false` only shows the preview). Only whoever also has `organisation.vorlagen` may confirm (`confirm: true`).

## Uploading a document to a project

For photos and documents in the Organization module (#449, `organisation.schreiben`):

1. **Send:** `POST /g/{slug}/organisation/projects/{project_id}/documents` as `multipart/form-data` with `file`, `kind` (`photo` or `document`), and on request `title` and `task_id`. The app sends several files one after another; each is its own document (at most 200 per project).
2. **Response:** `201` with [`DocumentOut`](modelle.md#documentout). Photos come back without metadata and upright (HEIC as JPEG); `size_bytes` and `sha256` apply to the stored file, not to the one sent.
3. **Display:** `preview_path` (if set) for the list, `file_path` for the full file, both with token and `Range`. `preview_path` is `null` if there is no preview.
4. **Errors:** `409` with `quota_exceeded` means the account's storage is full; the app shows the notice and offers nothing further. `409` with `limit_reached` is the limit of 200 files. `422` with text in `message` is a rejected file (type, content, size) or a task of another project. `429` at the “upload” limit, send again later.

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
2. **Link a category:** `PATCH …/bring-categories/{bring_category_id}` with `slip_template_id`, `drop_off_place` and `drop_off_time`.
3. **Print:** `GET …/projects/{project_id}/bring-slips.pdf` with `day`, `category_id` or `pledge_ids` and optionally `blank`, `format`, `duplex`. On the first print every commitment gets its `slip_numbers`, which stay the same afterwards. The app downloads the file and hands it to the share dialog.

## Templates and recurring events

For events that return every year (#448). The routes need `organisation.vorlagen`, creating a project additionally `organisation.schreiben`; the app hides the buttons without the permission.

1. **Save as a template:** `GET …/projects/{project_id}/people` returns the people with `person_key`. The app lets the user enter a function per person and sends them in `roles` to `POST …/projects/{project_id}/template`. With `template_id` it replaces an existing template. States, checks, and done days stay behind in the project.
2. **Preview:** `GET …/templates/{template_id}/preview?anchor=2027-06-12` shows the entries with their new days and per function the person who most often held it last. Nothing is written.
3. **Create a project:** `POST …/templates/{template_id}/projects` with `name`, `anchor`, and optionally `people` and `lead`. What is missing takes the suggestion. The app sends along the people changed in the preview. The project carries `origin_template_id` and, as `origin_project_id`, the template's last project.
4. **Plan next time without a template:** `POST …/projects/{project_id}/copy` with `name` and a new `anchor` copies the project to the new day; contacts and the info sheet (texts, switches, contact, places of the areas) come along, states and checks do not. A template takes over texts and switches, never the contact.
5. **Shift:** `POST …/projects/{project_id}/shift` with `anchor` (new day) or `days` (number, not 0), at most 3660 days at once. All days of the project move along; the history names the event `shifted`.

## Setting up the committee

Once per group, before the first meeting is created (#593). All routes need `ausschuss.vorlagen` and the module `ausschuss`; in the app they sit in the administration.

1. **Rubrics:** `POST …/committee/rubrics/defaults` creates the usual rubrics (board, music, youth, …) and adds only what is missing. Own ones come with `POST …/committee/rubrics` and `name`, `PUT …/committee/rubrics/order` sorts them. A rubric in use can only be archived.
2. **Template:** `POST …/committee/templates` with `name`, `title`, `location`, times and `sections` (per rubric the building blocks and a text preset). The first template is the default, `is_default` sets another one. `POST …/templates/{committee_template_id}/copy` copies it.
3. **Line-up:** `POST …/committee/seats` per person with `membership_id` (or a free `name`), `function` and `short_name`. New meetings take their attendee list from it, without people who only hold an office outside the committee (auditing) and, once the group has offices, without seats that have no office. The line-up grants no rights: whoever should read the minutes needs a role with `ausschuss.lesen`. `PATCH …/seats/{seat_id}` with `ends_on` lets somebody step down.

## Planning a meeting

Before the meeting (#594). The setup (rubrics, template, line-up) comes first, see [Setting up the committee](#setting-up-the-committee). Reading needs `ausschuss.lesen`, all planning `ausschuss.schreiben`, deleting a meeting `ausschuss.freigeben`, saving a template `ausschuss.vorlagen`; the module `ausschuss` must be on, otherwise `404`.

1. **Create:** `POST …/committee/meetings` with `day`, optionally `template_id` (otherwise the default template). Title, place and times come from the template where they are left out, the rubrics become sections, the members of the committee on that day become the attendance with status `expected`. Without a title and without a template the server answers `422`.
2. **Items:** `POST …/meetings/{meeting_id}/items` with `section_id` and `title` (the preparation starts with the preset of the template). Changing and deleting go through `PATCH` and `DELETE …/items/{committee_item_id}` and carry the `version` of the item: if somebody changed it meanwhile, the server answers `409`; the app reloads the meeting and shows both states.
3. **Order:** `PUT …/meetings/{meeting_id}/order` with `section_ids` and `item_ids` (the items of each section in order) sorts everything in one call, an item listed under another section moves there.
4. **Taking over open items:** `GET …/meetings/{meeting_id}/carry-over` shows the open items of the meeting before, `POST` with `item_ids` takes the chosen ones into the section of the same rubric.
5. **Own attendance:** `PUT …/meetings/{meeting_id}/attendance/me` with `present`, `online` or `excused`. Whoever is not in the committee on the day and not on the list gets `422`; a meeting that is neither planned nor running answers `409`. `ausschuss.lesen` is enough for this.
6. **Cancelling and template:** `POST …/cancel` cancels a planned or running meeting, `POST …/reinstate` sets it again. `POST …/save-as-template` with `name` saves the structure (without items and people) as a new template.
7. **Rules:** The meeting has copied the rules of the template. While it is `planned`, `PATCH …/meetings/{meeting_id}` with `rules` changes them for this meeting only (#1449, needs `ausschuss.vorlagen`), after that the server answers `409`.

**Confidentiality:** Items with `confidential: true` are missing entirely without `ausschuss.vertraulich`, also in the counts (`items`) and in the numbering (`number`); their ids answer `404`. Only `GET …/meetings/{meeting_id}/signatures` says with `confidential_left_out` that some are missing from closed minutes. Marking an item confidential needs the right (`403`). An AI assistant through the [MCP server](../mcp.md) never holds `ausschuss.vertraulich`, even if the member does (#602): everything here applies to it as without the right, for `call_api` too; no header and no parameter of the request switches that on or off. Closed minutes (`signing`, `final`) and a newer version of an item answer `409`.

## Keeping the minutes

During and after the meeting (#595). Writing needs `ausschuss.schreiben`, closing and reopening also `ausschuss.freigeben`, reading `ausschuss.lesen`; the module `ausschuss` must be on, otherwise `404`.

1. **Start:** `POST …/meetings/{meeting_id}/status` with `status: running`. Going back to `planned` works while the meeting is running.
2. **Attendance:** `PUT …/meetings/{meeting_id}/attendances` with `entries` replaces the whole list (members by `membership_id`, guests by `name`, each with a `status`). Whoever is missing is removed.
3. **Editing items:** `PATCH …/items/{committee_item_id}` with `version`, `result` and `outcome` (`open`, `done`, `deferred`). `deferred` puts the item into the topic store. On a `409` for another version (`version_conflict`) `detail` holds, besides `message`, `current` (the item of the server) and `submitted` (the caller's own fields): the app shows both states, the user decides and sends again with the new `version`.
4. **For review:** `status: review`; going back to `running` works.
5. **Check:** `GET …/meetings/{meeting_id}/checks` names items without a result, tasks without a person and a missing next meeting. The hints never block closing.
6. **Close:** `status: final` (with `ausschuss.freigeben`), optionally with `next_meeting` (`day`, `template_id`). The server writes the snapshot, locks the minutes (changes then answer `409`) and plans the next meeting. If a person is named on the meeting for the chair or the keeper of the minutes, the result is `status: signing`, otherwise `final`.
7. **Sign (only in `signing`, #756):** `GET …/meetings/{meeting_id}/signatures` lists the required lines (`required`, with `can_sign`), the checksum `snapshot_sha256`, the signatures given, whether a confirmation without a drawing is accepted (`sign_without_drawing`) and whether confidential items are missing for the caller (`confidential_left_out`, say so before the signature then, #1360); `GET …/meetings/{meeting_id}/minutes` returns the text for it, which a person without `ausschuss.lesen` reads too when they have to sign (#1352); `GET …/committee/mine/signatures` shows what is asked of a member ("Wartet auf Unterschrift"). `POST …/meetings/{meeting_id}/signatures` with `role`, `kind` (`drawn` with `svg`, or `confirmed` where the group allows it) and the `snapshot_sha256` seen gives the own signature (`201`); only for oneself, the keeper of the minutes signs for a person without an account on their device (`on_device`). After the last signature the minutes are `final`. `409` for another status, an already signed line or an outdated checksum (reload the minutes then), `403` for other people's lines and always for the MCP server. The routes `…/signatures` and `…/verify` answer `404` while the minutes are not `signing` or `final` (also `POST` in `review`, not `409`). The API returns the drawing (`drawing`) only for the caller's own signature. `GET …/verify` checks the checksums (also the one over the fields of each signature), the settings of the group are under `…/committee/signing-settings` (with `ausschuss.lesen`).
8. **Reopen:** `status: review` with `reason` (required, `ausschuss.freigeben`) opens closed minutes (`signing` or `final`) again and revokes all signatures. The earlier version stays readable under `…/meetings/{meeting_id}/versions` and `…/versions/{version_id}/minutes` (header status `superseded`).
9. **Read:** `GET …/meetings/{meeting_id}/minutes` returns the minutes in one piece. A closed meeting answers from the snapshot, an open one from the live data. Confidential items are missing without `ausschuss.vertraulich`.

### Taking over old minutes

Minutes that predate the app (#603) are filed as a taken-over meeting (`imported: true`). Writing needs `ausschuss.schreiben`, closing `ausschuss.freigeben`; the `ausschuss` module must be on, otherwise `404`.

1. **Simple way:** `POST …/committee/meetings/import` (multipart) with `day` (not in the future), `title` and `file` (PDF or image), optionally `confidential`. With `ausschuss.freigeben` the meeting is `final` at once, otherwise a draft (`planned`). The original is attached to the meeting as a document; `confidential: true` needs `ausschuss.vertraulich` (`403`), a full storage answers `409` (`quota_exceeded`).
2. **With content:** `POST …/committee/meetings` with `imported: true` creates the meeting without an expected line-up and without the default template directly in status `review` (a draft, the minutes are writable at once; `planned` and `running` are blocked); items, tasks and decisions use the usual routes.
3. **Closing:** `POST …/meetings/{meeting_id}/import-close` (`ausschuss.freigeben`) sets the meeting from `review` to `final`, without mail and without signature. Open tasks count as done (dated to the day of the meeting; a task of a taken-over meeting cannot be reopened, `409`), decisions are numbered in the year of the meeting in the order of closing. `status: final` on a taken-over meeting answers `409`, as does a meeting that was not taken over or is closed or cancelled already. An AI assistant always gets `403` for `import-close`.

## Appointments and birthdays of the committee

For the blocks of a meeting (#596). Reading needs `ausschuss.lesen`, writing `ausschuss.schreiben`; the module `ausschuss` must be on, otherwise `404`.

1. **Appointments:** `POST …/committee/appointments` with `title` and `starts_on`. An own appointment (`origin: own`) is `accepted` or `cancelled`. An invitation (`origin: invitation`) starts as `open` and becomes `polling`, `accepted`, `declined` or `cancelled`. `PATCH …/appointments/{appointment_id}` changes it, a change of status resets `reply_sent`. There is no `version`: the last change wins.
2. **Project:** `project_id` links a project of the organisation, `project` in the response names it. Both need `organisation.lesen`; without the right `project` is always `null` and `project_id` answers `422`.
3. **Hints:** `hints` of the list show collisions (`overlap`) and appointments on the same weekend (`same_weekend`) among the appointments of the response. The filters `status`, `starts_on`, `ends_on` shrink the response and with it the hints.
4. **Birthdays:** `POST …/committee/birthdays` with `name` and `day`; `member_kind` is `active`, `supporting` or `honorary`, `gift_amount` an amount in euros. A birthday is deleted one year after its day, there is no history of its own.
5. **In the meeting:** If a section has the block `appointments` or `birthdays`, `GET …/meetings/{meeting_id}` returns their content per section in `appointments` and `birthdays`. A closed meeting shows the appointments as they were when it was closed, `birthdays` is empty then (#1112).

## Letters to other clubs

For invitations and letters in the design of the group (#1433). Reading needs `ausschuss.lesen`, writing `ausschuss.schreiben`; the module `ausschuss` must be on, otherwise `404`.

1. **Addresses:** `POST /g/{slug}/addresses` fills the address book of the group, `GET /g/{slug}/addresses?q=` searches it. It belongs to the core, the treasurer uses it, too (#1435).
2. **Draft:** `POST …/committee/letters` with `subject` or `letter_template_id`, plus `project_id` and `recipients`. A recipient is an entry of the address book (`address_id`) or has data of its own (`name` and more). A recipient from the address book follows it while the letter is a draft.
3. **View and change:** `GET …/letters/{letter_id}/pdf` shows the PDF, `PATCH …/letters/{letter_id}` changes the draft. `open_points` names placeholders without a value.
4. **Send:** Tutti sends nothing. The app shares the PDF, with `recipient_id` per recipient, through the system of the device. After that `POST …/letters/{letter_id}/mark-sent` files the PDF and closes the letter, any change then answers `409`.
5. **Use again:** `POST …/letters/{letter_id}/copy` creates a new draft.

## Creating a task from the minutes and checking it off

For tasks that come out of a meeting (#597). Reading needs `ausschuss.lesen`, writing `ausschuss.schreiben`; the module `ausschuss` must be switched on, otherwise `404`.

1. **Create:** `POST …/committee/tasks` with `item_id` (item of the meeting), `title` and optionally `due_on`, `note` and `assignees`. A person is exactly one member (`membership_id`), one seat of the line-up (`seat_id`, the task belongs to whoever holds it) or one free-text name (`name`); `tentative: true` writes `Max?` into the minutes. New tasks exist only while the minutes are open (`409`).
2. **Due day:** Without `due_on` the response shows the day of the next meeting in `suggested_due`. The value is only a suggestion; the app sends it as `due_on` if the user agrees.
3. **Check off:** `PATCH …/tasks/{committee_task_id}` with `status: done`. The server sets `completed_at`, any other status clears it. Status, due day, people and note stay changeable after the meeting is closed, the title does not, and deleting is then no longer possible (both `409`).
4. **Overview:** `GET …/committee/tasks` with the filters `status`, `overdue`, `membership_id`, `name` and `meeting_id`. Tasks of confidential items are missing without `ausschuss.vertraulich`, their ids answer `404`.

## Handing a task over to the organisation

A task from the minutes becomes a task of a project (#597). This needs `ausschuss.schreiben` and `organisation.schreiben`; if the organisation is switched off, the server answers `404`.

1. **Hand over:** `POST …/committee/tasks/{committee_task_id}/handover` with the `project_id` of an open project. The task must be open (`open` or `in_progress`), must not be handed over yet and must not belong to a confidential item; the project must not be finished or cancelled (each `409`). Without `organisation.schreiben` the server answers `403`.
2. **Result:** A task with title, due day and the first person of the committee task is created in the organisation. The committee task becomes `done` and carries `handover` with `kind`, `id`, `label` and `path`; `label` and `path` are `null` without `organisation.lesen`, while the organisation is off or after the new task was deleted. There is no later reconciliation.

## All my tasks

One list of the member's own open tasks across all modules (#597). `GET …/mine/tasks` combines the tasks of the organisation (`organisation.eigene`) and of the committee (`ausschuss.eigene`), sorted by due day, those without a day last. The list only reads: the app opens the task through `path` (page of the web app) or works on it with the endpoints of the module (`GET|PATCH …/committee/mine/tasks`, see "Organization: My Tasks" for the organisation). If no module of the group gives the member tasks, the server answers `404`.

## Start page "For me"

The start page of a group shows the member their own things (#1365).

1. **Show:** `GET …/mine/blocks` returns the blocks in the member's order, at most 5 entries per block and the number of all in `total`. The app leaves out blocks with `total` = `0`; when none is left, it shows an empty state.
2. **Open:** an entry names the object for the endpoints of the module with `module` and `id`, and the page of the web app with `path`. The whole list comes from the endpoint of the module, e.g. `GET …/mine/tasks`.
3. **Customize:** the edit mode loads hidden blocks too with `include_hidden=true` and saves order and selection as a whole with `PUT …/mine/blocks/preferences`. `DELETE …/mine/blocks/preferences` restores the default.
4. **What may I open:** that is still the job of `GET …/overview`, with one tile per permitted page.

Whoever is not a member (app admin, service user) gets `404` and needs a start page of their own without these blocks.

## Decision book

All decisions of the meetings of a group, searchable (#597). Reading needs `ausschuss.lesen`, writing `ausschuss.schreiben`; the module `ausschuss` must be switched on, otherwise `404`.

1. **Record:** `POST …/committee/items/{committee_item_id}/decisions` with `text`, `result` (`accepted`, `rejected`), optionally votes, `amount`, `condition`. While the minutes are open, `number` is `null`; editing and deleting work only with open minutes (`409`).
2. **Number:** When the meeting is closed the server assigns `YYYY-NNN` (e.g. `2026-007`), consecutive per group and year and without duplicates even when closings happen at the same time. The number stays, also on reopening.
3. **Replace:** `replaces_ids` names earlier decisions the new one replaces or revokes. Both sides point at each other (`replaces`, `replaced_by`). `PATCH …/decisions/{decision_id}` with only `replaces_ids` also works after closing.
4. **Search:** `GET …/committee/decisions` with `q`, `year`, `rubric_id`, `amount_min`, `amount_max`, `meeting_id`, `numbered`. Open minutes come first, then the newest number first.
5. **Export:** `GET …/committee/decisions.csv` with the same filters; semicolon, UTF-8 with BOM, by default only numbered decisions (`numbered=true`). Decisions of confidential items are missing from list and file without `ausschuss.vertraulich`.

## Topic store

Collecting, suggesting and taking up topics (#598). Reading needs `ausschuss.lesen`, submitting and taking up `ausschuss.schreiben` (`403`); the module `ausschuss` must be on, otherwise `404`. Only those with `ausschuss.vertraulich` see confidential topics (otherwise `404`, they are missing from lists), and only with it can a topic be flagged confidential (`403`).

1. **Submit:** `POST …/committee/topics` with `title` and optionally `description`, `rubric_id`, `wanted_for` (day of the meeting or a day, by convention the first, of the wanted month) and `confidential`. The topic has the status `requested`; without `status`, `GET …/committee/topics` lists everything except `done`, with `wanted_month=YYYY-MM` only those noted for the month.
2. **Suggestions:** `GET …/committee/meetings/{meeting_id}/topic-suggestions` names the topics that fit the meeting: first those wanted for its day or month (`reason` `wanted`), then `deferred` before `open`.
3. **Take up:** `POST …/committee/meetings/{meeting_id}/topics` with `topic_ids` turns every topic into an item in the section of its rubric; the topic then has the status `scheduled`. Only for a planned or running meeting and open minutes (otherwise `409`), all or none.
4. **Course:** `GET …/committee/topics/{topic_id}` returns in `history` every item that dealt with the topic, with decisions and tasks. `PATCH` sets `status` only to `requested` or `done`; `DELETE` removes the topic, the items stay.
5. **Deferred:** When an item gets `outcome: deferred` (`PATCH …/items/{committee_item_id}`), the topic with the status `deferred` is created right then and shows up in the suggestions of the next meeting; closing the meeting only backs this up (items without a topic, outcomes set around the flow) and changes nothing that a later meeting already dealt with. The minutes list such topics in `deferred_topics` and the wanted ones in `wanted_topics`.

## Preparing a meeting

What the app shows and allows a member before the meeting (#601). Reading needs `ausschuss.lesen`, which also covers one's own attendance; submitting topics needs `ausschuss.schreiben`. The module `ausschuss` must be in `modules` of `GET /me`, the rights are in `permissions` of the group.

1. **Meeting and agenda:** `GET …/committee/meetings` (upcoming first) and `GET …/committee/meetings/{meeting_id}` with sections, items, preparation and attendance. Offline the same comes from the [committee sync](#syncing-the-committee-offline).
2. **Report attendance:** `PUT …/committee/meetings/{meeting_id}/attendance/me` with `present`, `online` or `excused`. Someone who is neither in the committee that day nor on the list gets `422`. Without a network the app keeps the answer and sends it later; the last one sent wins.
3. **Submit a topic:** `POST …/committee/topics` with `title` and optionally `description`, `rubric_id` and `wanted_for`. `confidential: true` needs `ausschuss.vertraulich` (`403`). The topic gets the state `requested` and shows up in the suggestions of the meeting (`GET …/meetings/{meeting_id}/topic-suggestions`).
4. **Own tasks:** `GET …/committee/mine/tasks` shows the open and recently done tasks, see [Ticking off a task](#ticking-off-a-task).
5. **Documents:** `GET …/committee/meetings/{meeting_id}/documents` lists the documents and links, `file_path` loads the file on its own. Files and anything confidential are only available online.

## Taking the minutes

Users keep the minutes in the web app; the first version of the apps only reads them (#601). The routes are ready for a later view for taking minutes and correspond to [Keeping the minutes](#keeping-the-minutes). Writing needs `ausschuss.schreiben`, closing needs `ausschuss.freigeben`.

1. **Reading:** `GET …/committee/meetings/{meeting_id}/minutes`. A closed meeting answers from the snapshot, and the [sync](#syncing-the-committee-offline) also delivers closed minutes as a whole.
2. **Result of an item:** `PATCH …/committee/items/{committee_item_id}` with `result` and `version`, the `version` the app saw last. If somebody has changed the item meanwhile, the server answers `409`; `current` holds the state of the server, `submitted` the own fields. The app shows both, the user decides and sends again with the new `version`. Offline there is no merging of states, so the app writes results only online.
3. **Decisions and tasks:** `POST …/committee/items/{committee_item_id}/decisions` and `POST …/committee/tasks`, both only while the minutes are open (`409`). The server gives the number `YYYY-NNN` when the meeting is closed.
4. **Closing:** `POST …/committee/meetings/{meeting_id}/status` with `final`, only with `ausschuss.freigeben`. The result is `signing` when a signature is asked (see [Keeping the minutes](#keeping-the-minutes)), otherwise `final`. Afterwards every change answers `409`.

## Ticking off a task

For tasks that a meeting assigned to the member (#601). The routes need `ausschuss.eigene`, `ausschuss.lesen` is not needed.

1. **Loading:** `GET …/committee/mine/tasks` with `open` and `recently_done` (the last 14 days). Tasks of confidential items come without the text of the item, except for an AI assistant through the MCP server: it does not get them (`404` for their id).
2. **Ticking off:** `PATCH …/committee/mine/tasks/{committee_task_id}` with `{"status": "done"}`; `in_progress` and `open` take the tick back or show the state, `note` keeps a note. The member does not set `dropped` (`422`). The task of another member answers `404`.
3. **Offline:** The app keeps the change and sends it later through the same route. The last state sent wins, sending it twice does no harm. Afterwards it fetches the [sync](#syncing-the-committee-offline) again.
4. **All tasks:** `GET …/mine/tasks` combines the tasks of all modules, see [All my tasks](#all-my-tasks).

## Amending the statute

A regulation of the club from the change to the comparison (#752). Reading needs `ausschuss.satzung`, `ausschuss.lesen` or `ausschuss.vorlagen`, all writing `ausschuss.vorlagen`; the module `ausschuss` must be on, else `404`.

1. **Create a draft:** `POST …/committee/bylaws/{bylaw_id}/versions` (for a new regulation first `POST …/committee/bylaws` with `kind` and `title`). The draft is a copy of the version `in_force`; a regulation has only one (`409` with `already_exists` for a second).
2. **Replace the outline:** `PATCH …/versions/{version_id}` with `sections` and the `version` you read (`409` when somebody changed the outline meanwhile). The app always sends the whole outline, not only the changed sections. A draft can be changed as often as needed or discarded with `DELETE`.
   Instead of typing the outline, the app pastes the copied text: `POST …/versions/{version_id}/parse` with `text` returns `sections`, `warnings` and `ignored` but stores nothing. After the review, `sections` goes back unchanged or corrected by `PATCH`.
3. **Adopt:** `POST …/versions/{version_id}/status` with `status` = `adopted`, `adopted_on` and optionally `adopted_by` (e.g. “general assembly”) and `decision_id` (decision of the committee). After that the version can no longer be changed. An AI assistant (MCP) gets `403` here; adopting and putting in force stay with the member.
4. **Put in force:** the same route with `status` = `in_force` and `in_force_from`. The version in force until now becomes `superseded`; the day must be after the day it came into force. It may lie ahead, until then the earlier version applies.
5. **Compare:** `GET …/versions/{version_id}/diff?to_version_id=<other version>` shows `added`, `changed`, `removed`, `moved` or `unchanged` per section and paragraph. `GET …/bylaws/{bylaw_id}/at?day=<day>` returns the version that applied on a day.

Members without `ausschuss.vorlagen` see only versions `in_force` and `superseded`; drafts and adopted versions answer `404` for them.

## Syncing the committee offline

The app keeps the committee of the group available offline (#601): meetings with rubrics and attendance, topics, items, decisions, tasks, the list of documents, appointments and the closed minutes as a whole. It needs `ausschuss.lesen`, the module `ausschuss` and `committee_sync` in the `features` of the server. The flow corresponds to the [planning](#syncing-planning-offline).

1. **Full sync:** `GET /g/{slug}/committee/sync` without `since`. While `has_more` is true, continue at once with `since=<cursor>`. After the last page the app deletes everything local of the committee that the full sync did not name, and stores the last `cursor`.
2. **Delta:** `GET …/committee/sync?since=<cursor>`, page by page until `has_more` is false. Objects in the answer replace the stored state entirely, `deleted` removes them. A deleted meeting takes its items, decisions, tasks, documents and minutes along. `minutes` replaces the minutes held; if it is missing for a meeting that is no longer closed, the app drops them.
3. **`410` with `cursor_expired`:** The cursor is too old (90 days), unreadable, or the members, the modules or the club of the group or your own rights changed. The app starts again with the full sync.
4. **`403`:** The member lost `ausschuss.lesen`. The app deletes all local data of the committee of this group together with the cursor and no longer shows the module. The same applies to `404` when the module is switched off or the membership has ended.
5. **Confidential never offline:** Confidential items and topics, their decisions, tasks and documents and the confidential entries of the minutes never come with the sync, not even with `ausschuss.vertraulich`. When an item becomes confidential (or a decision, task or document is moved to a confidential item) it appears in `deleted` and the app deletes it; closed minutes that name it come again without it (#1087). Birthdays and links are missing from the minutes of the sync. Those who may read them fetch them only online (`GET …/committee/meetings/{meeting_id}`, `…/minutes`) and do not store them on the device.
6. **Files only online:** The sync names documents with their details only; the app loads the file through `file_path`, one by one and only with a network.
7. **Derived values:** The app computes the number of an item, overdue tasks and the hints on appointments from the rows and today's date.

Writing stays online with the existing routes: the app may queue ticking off tasks, submitting topics and reporting attendance without a network and send them later, see [Ticking off a task](#ticking-off-a-task) and [Preparing a meeting](#preparing-a-meeting).

## Syncing the card index offline

The app keeps the card index of the club offline (#726): the people as whole master sheets. Bank data, fees, honours, qualifications and relations are not part of it and stay online. The flow is the same as for the committee.

1. **Full sync:** `GET /g/{slug}/register/sync` without `since`. While `has_more` is true, continue at once with `since=<cursor>`. After the last page the app deletes all local people that the full sync did not name, and stores the last `cursor`.
2. **Delta:** `GET …/register/sync?since=<cursor>`, page by page until `has_more` is false. Each person in the answer replaces the stored state entirely, `deleted` removes people.
3. **`410` with `cursor_expired`:** The cursor is too old (90 days), unreadable, from the future, or the members, the modules or the club of the group or your own rights changed. The app starts again with the full sync.
4. **`403` or `404`:** If `mitglieder.lesen` is missing or the module is off in the group, the app deletes the local card index together with the cursor and no longer shows it. The cursor has to go too: if the member gets the same right back, it would be valid again and deliver only the changes since then.
5. **One club, one card index:** The card index belongs to the club. If the app has several groups of the same club with the module, it keeps the card index only once; the cursor, however, belongs to the group it was issued in.
6. **Not offline:** `memo` and `access_link` never come (always `null`). Fields with visibility `bearbeiten` and photos of people who have not shared them only with `mitglieder.bearbeiten`. The app loads photos one by one via `GET …/people/{person_id}/photo`.
7. **Derived values:** `age`, `minor`, `main_status`, `current` and `active_years` refer to the day of the answer; the app recalculates them itself when needed. `guardian_missing` arrives anew with the delta when a relation to a guardian is added or removed; on the 18th birthday it ends without a new delivery, so the app reads it only together with `minor`.
8. **Profile pictures:** When the profile picture of the linked login changes, the person arrives in the delta with a new `photo`, unless the card index has a photo of its own. The delta does not follow a new name of the login or of an instrument.

## Syncing the books offline

The app of the treasurer keeps the books of the club offline (#706): master data, receipts, entries, proposals and the expense claims. It needs `buchhaltung.lesen`, module `buchhaltung`, and `accounting_sync` in the server's `features`. Accounting runs in exactly one group of the club, so the app keeps it once per club.

1. **Full sync:** `GET /g/{slug}/accounting/sync` without `since`. While `has_more` is true, continue at once with `since=<cursor>`. After the last page the app deletes everything local of the books that the full sync did not name, and stores the last `cursor`.
2. **Delta:** `GET …/accounting/sync?since=<cursor>`, page by page until `has_more` is false. Each object replaces the stored state entirely, including the lines and `document_ids` of an entry. `deleted` removes objects. The app stores the cursor after every page it has applied.
3. **Order:** An object can name one that comes on a later page only. The app therefore checks references after the last page.
4. **Receipts:** The sync names only what is known about them. The app loads the file one by one via `GET …/accounting/documents/{accounting_document_id}/file`, best when it is opened or on Wi-Fi. `sha256` tells it whether it has the file already. `waiting` says whether the receipt still waits for an entry, also for receipts of donated things, which are not part of the sync themselves. For receipts loaded before this field existed, the app syncs in full once.
5. **Derived numbers:** The app works out balances, sums, what is left of the budget and "reversed" from the entries. Drafts do not count. Opening balances (`opening_balances`) and the budget (`budget_lines`) are part of the fiscal year, when one of them changes, the whole year comes again. Online, `GET …/accounting/overview` answers the finished figures. The balance there is that of today, entries with a later date are apart in `upcoming`.
6. **`410` with `cursor_expired`:** start again at step 1 (no sync for 90 days, members, modules or club of the group or own permissions changed, cursor unreadable).
7. **`403` or `404`:** If `buchhaltung.lesen` is missing or the module is off in the group, the app deletes the books with the loaded receipts and the cursor and no longer shows them.

**Decisions are made online only:** The app sends the approval of a claim (`POST …/accounting/expenses/{accounting_expense_claim_id}/approve`) and the booking of a proposal (`POST …/accounting/entries` with `proposal_id` and `proposal_version`) at once, with the `version` from the sync. A `409` means somebody was faster; the app fetches a delta and shows the new state. When only the purchase behind a proposal has changed, it is booked and the proposal is `changed` afterwards. It puts none of this into a queue without a network, otherwise it would decide on an old state. Locking is possible on the web only.

**On the device:** The books are confidential. The app stores them encrypted, keeps them out of the backup of the device and deletes them on logout. Bank data never comes with the sync and is not stored either when the app reads it online.

## Handing in a claim, also without a network

Every member with `buchhaltung.auslagen` hands in claims with a photo of the receipt (#699, #706), also where there is no network.

1. **Capture:** The app chooses its own `client_id` (UUID) and stores amount, day, purpose and the photo. Without a network it puts the claim into a queue and shows it as "not sent yet".
2. **Send:** `POST …/accounting/my-expenses` with `client_id`. `201` means handed in. `200` means the claim was already there (the first answer got lost), the app takes over the answer. Both remove it from the queue.
3. **Errors:** For `409` with `client_id_taken` the app chooses a new `client_id` and sends again. For `409` with `quota_exceeded` and for `429` it tries again later. For `422` it shows the message and lets the member change the claim.
4. **Bank details:** The app leaves the IBAN empty when the server remembers one (`GET …/my-expenses/payout-details`). It keeps a newly entered one only until the claim is sent.
5. **Sync:** `GET …/accounting/my-expenses/sync` delivers the own claims with their state, in the same flow as [Syncing the books offline](#syncing-the-books-offline), with a cursor of its own. The app finds its entry again by `client_id`.
6. **Changing and deleting** is possible online while nobody has approved it (`can_change` and `can_delete` in the answer of the online routes). A change sends `version` along.

**Drafts (#707):** Who does not have everything yet creates a draft online (`POST …/my-expenses/drafts`), an AI assistant may do so for the member too. The app lists them with `GET …/my-expenses/drafts`, `missing` names what is not there. Typically the member only takes a photo of the receipt there (`PUT …/file`) and hands it in (`POST …/submit`). When the answer gets lost, the app sends it again and gets the same claim with `200`. Drafts do not come with the sync, and Tutti deletes them one year after the last change (`deleted_on`).

## Counting a cash register, also without a network

At a festival the cash register is often counted where there is no network (#698, #706).

1. **Load before:** With `organisation.lesen` the registers come in `cash_registers` with [`GET …/organisation/sync`](#syncing-planning-offline). Who is only responsible for a register (`organisation.eigene`) loads it with `GET …/organisation/cash-registers` and `GET …/cash-registers/{cash_register_id}` while there is still a network.
2. **Count:** The app works out the sum from the numbers of notes and coins, chooses a `client_id` and remembers the moment as `counted_at`. It keeps what was paid in cash out of the register in the same way.
3. **Send:** `POST …/counts` and `POST …/expenses` in the order they were captured. `201` means entered, `200` means it was already there. Both answers contain the whole register. The app then sends the receipt of an expense with `PUT …/expenses/{cash_expense_id}/receipt`; it finds the id by `client_id` in the answer.
4. **When it does not fit:** `409` (`already_exists` or `closed`) comes for example when somebody else has entered the float or the final count meanwhile or has closed the register. The app does not discard the count then but shows it next to the state of the server and lets the member decide. For `409` with `client_id_taken` it chooses a new `client_id`.
5. **Confirming and closing** is possible online only: who confirms should see the figures of everybody.

## Subscribing to the calendar

Tasks, shifts, event days and committee meetings in the calendar of the phone (#604). The app offers it when `GET /server` lists the key `calendar_feed` in `features`.

1. **Read the state:** `GET /me/calendar` shows whether a link exists (`exists`), when a calendar last fetched it, and the selectable `kinds`. If `kinds` is empty there is nothing to subscribe to for the user, and the app hides the subscription.
2. **Subscribe:** `POST /me/calendar` (optionally with `kinds`) creates the link. The app hands `webcal_url` to the system; iOS and macOS open their calendar app with it and set up the subscription. Google Calendar cannot do `webcal://`: there the user copies `url` (https) and pastes it in the browser under "Other calendars" > "From URL"; the app offers "Copy link" for this.
3. **Link only now:** The server stores only a hash, later responses never contain the link. The app does not store it and shows it only in this session. If the user needs it again, it calls `POST` again: that makes the old link invalid at once, and the subscription must be set up anew. The app warns beforehand.
4. **Change the choice:** `PUT /me/calendar/kinds` with `kinds`. The link stays; the calendar picks up the choice at its next refresh (Google often only after hours).
5. **Stop:** `DELETE /me/calendar` deletes the link. The user removes the subscription in the calendar themselves; until then the calendar fetches into the void (`404`).

The calendar is read only: ticking off and changing still happen in Tutti only.

## Exporting an account

For owners of an account (`GET /accounts`):

1. `POST /accounts/{account_id}/exports` starts the export; the response is `202` with `status` = `queued`.
2. The app queries `GET /accounts/{account_id}/exports` every few seconds until the job is `done` or `failed` (`error` gives the reason).
3. On `done`, `GET …/exports/{export_id}/download` downloads the ZIP. It is available for seven days (`expires_at`); afterwards the server responds `404` and the app starts a new export.

The ZIP contains `export.json` (everything the import needs, format `tutti-account-export`, version 3, per group with the inventory under `modules.inventar` the planning under `modules.organisation` and the committee under `modules.ausschuss`), CSV tables under `metadata/` (including `inventar.csv`, `organisation.csv`, `ausschuss.csv` and `ausschuss-beschluesse.csv` with number, result and replacements of all decisions), and the PDFs under `files/<gruppe>/<notensatz>/`. The books are in the archive once per account, in `files/<gruppe>/buchhaltung/buchhaltung.json` of the leading group, with their receipts, donation receipts and audit reports beside them. The member records are in it once per account as well, in `files/<gruppe>/mitglieder/mitglieder.json` of the first group, with photos, certificates and proofs beside them. The export also contains the confidential items of the committee and the IBANs of the books and of the members in clear text, so it stays reserved for the owners of the account; the deletion records of the sync are not part of it. The import into another installation runs via the administration on the web.

## Exporting a part of the group

For members with the setup and read permission of a part (#924):

1. `GET /g/{slug}/export` names the parts the member may export (`key`, `name`). If the list is empty, the app hides the export.
2. `POST /g/{slug}/export/{module}` with the `key` starts the export; the response is `202` with `status` = `queued`. If one is already running for this part, the server answers `409`.
3. The app queries `GET /g/{slug}/export/{module}` every few seconds until the job is `done` or `failed` (`error` gives the reason).
4. On `done`, `GET …/export/{module}/{module_export_id}/download` downloads the ZIP. It is available for seven days (`expires_at`); afterwards the server responds `404` and the app starts a new export.

The ZIP contains only what the member may read. Exports that someone with more permissions started do not appear in their list.

## Scanning a QR code

Folders and score sets carry a QR code with a short link (`short_link_url` from `GET /server`, e.g. `https://noten.example.org/l/{code}`). Labels for them are created with `POST /g/{slug}/scores/labels`. Inventory items likewise carry a short link; their labels are created with `POST /g/{slug}/inventory/labels`.

0. **Recognize the kind:** If the path of the scanned address is exactly `/app`, it is a setup code (see [Adding a server and signing in](#adding-a-server-and-signing-in)). If it begins with `/l/`, it is a short link (`/l/{code}`); continue with step 1.
1. **Recognize the link:** If the scanned text matches the `short_link_url` of a server the app knows, it is a short link of that server. If the address belongs to no known server, the app offers “Add a server” (see [Adding a server and signing in](#adding-a-server-and-signing-in)).
2. **Resolve:** `GET /api/v1/links/{code}` with the token of that server. `404` means: code unknown, not a member, module off, or object deleted (indistinguishable). `403` means: no permission for the kind. `429`: wait briefly (`Retry-After`).
3. **Open:** Load the object with `api_path` (for score sets `GET /g/{slug}/scores/{id}`, for `kind` `inventar.item` `GET /g/{slug}/inventory/items/{id}`; an item that is only shared from another main group yields `404`).
4. **Without a network:** Step 2 is not possible then. The app looks up the code from the address as `short_code` in the stock of the last sync, for score sets in `score_sets` (see [Offline sync](#offline-sync)), for items in `items` (see [Syncing inventory offline](#syncing-inventory-offline)), and opens the object from there. It compares the code in uppercase. If it does not find it, it needs the connection: the code was created after the last sync, or the object is not part of the app's stock.

**Scanner in the app:** The app reads the setup code (`<BASE_URL>/app`) and short links (`/l/{code}`) on labels with its own QR scanner, which should be quickly reachable because labels are scanned often. For `/app` it adopts the server address (without path) and starts the sign-in (add a server or switch to the known server). For `/l/{code}` it continues with the flow from step 2. There are no Universal Links (iOS) and App Links (Android); the server serves neither `/.well-known/apple-app-site-association` nor `/.well-known/assetlinks.json`: The systems open only links of domains that are fixed when the app is built, and every instance has its own domain. The system camera opens both in the browser. There `/l/{code}` requires a sign-in and redirects to the score set, and `/app` shows the public setup instructions. If the operator has not set `OIDC_API_AUDIENCE` (app access off), `/app` and the profile page show only the notice “not switched on”; there is then no setup QR code.

## Error handling in the app

- `401`: Renew the token and repeat exactly once, then sign in again.
- `503` with `Retry-After`: The server's sign-in service is unreachable. Do not discard the token and do not sign out; repeat with the same token after `Retry-After` (30 seconds), and show the cache in the meantime.
- `403`: The function belongs to the music librarian. The app should not offer it to a member at all (`permissions`); if `403` arrives anyway, the rights have changed: reload `GET /me`.
- `404`: For a path that the app previously had from the server's response, this means: The object was deleted, the module switched off, or the membership no longer exists. Reload `GET /me` and refresh the view.
- `409`: Reload the state (setlist played? job not yet finished?) and show `message` to the user.
- `422`: Show `message` to the user, keep the input.
